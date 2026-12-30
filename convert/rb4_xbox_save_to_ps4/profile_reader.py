"""Read revision-25 profiles using a restricted subset of supplied davesave schemas.

No upstream source or generated reader is bundled with this module.
"""
import ast
import hashlib
import math
import re
import struct
import types
import zipfile

MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_ITEMS = 1000000


class Array:
    def __init__(self, dims):
        if not dims or len(dims) > 2 or any(not 0 <= n <= MAX_ITEMS for n in dims):
            raise ValueError(f'Invalid array size: {dims}')
        self.dims = dims
        self.Length = dims[0]
        self.data = {}

    def __setitem__(self, key, value):
        indices = key if isinstance(key, tuple) else (key,)
        if len(indices) != len(self.dims) or any(
            not 0 <= index < size for index, size in zip(indices, self.dims)
        ):
            raise ValueError(f'Array index out of bounds: {key}')
        self.data[key] = value

    def __getitem__(self, key):
        return self.data[key]


class Reader:
    def __init__(self, data):
        self.data = data
        self.Position = 0
        self.stack = []

    def take(self, n):
        if n < 0 or self.Position + n > len(self.data):
            raise ValueError(f'Truncated read at {self.Position}, size {n}')
        result = self.data[self.Position:self.Position+n]
        self.Position += n
        return result

    def ReadUInt8(self):
        return self.take(1)[0]

    def ReadInt32LE(self):
        return struct.unpack('<i', self.take(4))[0]

    def ReadUInt32LE(self):
        return struct.unpack('<I', self.take(4))[0]

    def ReadFloat(self):
        return struct.unpack('<f', self.take(4))[0]

    def ReadLengthUTF8(self):
        return self.take(self.ReadInt32LE()).decode('utf-8')

    def Read(self, array, offset, count):
        for i, b in enumerate(self.take(count), offset):
            array[i] = b

    def FinishReading(self):
        where = self.Position
        if self.ReadUInt8() != 0x7b:
            raise ValueError(f'Invalid record end at {where}; nesting {self.stack}')
        self.stack.pop()


def RevisionStream(reader, minimum, current, big=False):
    if big:
        raise ValueError('Only little-endian RB4 records are supported')
    start = reader.Position
    if reader.ReadUInt8() != 0x7a:
        raise ValueError(f'Invalid record opening at {start}')
    version = reader.ReadInt32LE()
    if not minimum <= version <= current:
        raise ValueError(f'Unsupported version {version} at {start}, expected {minimum}..{current}')
    reader.stack.append((start,version))
    return reader


def read_dtb(reader):
    """Consume unwrapped DTB character trees; never evaluate script nodes."""
    start = reader.Position
    if reader.ReadUInt8() != 1:
        raise ValueError('Unsupported embedded character representation')
    roots = struct.unpack('<H', reader.take(2))[0]
    reader.Position = start+1
    roots2 = reader.ReadUInt32LE()
    reader.Position = start+3
    if roots == 0:
        version = 2
        reader.Position = start+5
        roots = reader.ReadUInt32LE()
        reader.take(2)
    elif roots == roots2:
        version = 3
        reader.Position = start+5
        roots = struct.unpack('<H', reader.take(2))[0]
        reader.take(2)
    else:
        version = 1
        reader.take(4)

    def children(count, depth=0):
        if depth > 64 or count > 100000:
            raise ValueError('DTB nesting or size limit exceeded')
        result = []
        remaining = count
        while remaining:
            remaining -= 1
            kind = reader.ReadInt32LE()
            if kind in (0,1,6,8,9,0x24):
                result.append((kind, reader.take(4).hex()))
            elif kind in (2,5,0x12,7,0x21,0x22,0x23,0x25):
                result.append((kind, reader.ReadLengthUTF8()))
            elif kind in (0x10,0x11,0x13,0x15):
                if version == 2:
                    reader.take(4)
                    size = reader.ReadUInt32LE()
                    reader.take(2)
                elif version == 3:
                    reader.take(4)
                    size = struct.unpack('<H',reader.take(2))[0]
                    reader.take(2)
                else:
                    size = struct.unpack('<H',reader.take(2))[0]
                    reader.take(4)
                result.append((kind,children(size,depth+1)))
            elif kind == 0x20:
                if remaining < 1:
                    raise ValueError('DTB define is missing its value')
                name = reader.ReadLengthUTF8()
                result.append((kind, (name, children(1, depth+1))))
                remaining -= 1
            else:
                raise ValueError(f'Unsupported DTB type {kind} at {reader.Position-4}')
        return result
    return children(roots)


def expression(text):
    assignment = re.fullmatch(r'(\w+) = (.+\?.+)',text)
    if assignment:
        return assignment[1]+' = '+expression(assignment[2])
    text = re.sub(r'\bnew Dictionary<.*?>\(.*?\)', '{}', text)
    text = re.sub(r'\bnew\s+\w+\[([^\]]+)\]', r'Array([\1])', text)
    text = re.sub(r'\bnew(?:\s+\w+)?\(\)', 'NS()', text)
    text = re.sub(r'\bnew RevisionStream\(', 'RevisionStream(', text)
    text = re.sub(r'\b(\w+)\.ReadFromStream\(', r'read_\1(', text)
    text = text.replace('DtxCS.DTX.FromDtb(', 'read_dtb(')
    text = re.sub(r'\bfalse\b','False',text)
    text = re.sub(r'\btrue\b','True',text)
    text = re.sub(r'\bnull\b','None',text)
    match = re.fullmatch(r'(.*?)\s*\?\s*(.*?)\s*:\s*(.*)',text)
    if match:
        cond,a,b=match.groups()
        text=f'({a} if {cond} else {b})'
    return text


def translate(body):
    lines=[line.split('//')[0].strip() for line in body.splitlines()]
    lines=[line for line in lines if line]

    def statement(i,depth):
        line=lines[i]
        indent='    '*depth
        if line=='{':
            output=[]; i+=1
            while lines[i]!='}':
                emitted,i=statement(i,depth); output+=emitted
            return output,i+1
        if line.startswith('for '):
            match=re.fullmatch(r'for \(int (\w+) = 0; \1 < (.*); \1\+\+\)',line)
            if not match: raise ValueError(line)
            var,end=match.groups()
            output=[f'{indent}for {var} in range({expression(end)}):']
            emitted,i=statement(i+1,depth+1)
            return output+emitted,i
        if line.startswith('if '):
            output=[f'{indent}if {expression(line[4:-1])}:']
            emitted,i=statement(i+1,depth+1)
            return output+emitted,i
        if line.startswith('throw '):
            return [f'{indent}raise ValueError({line!r})'],i+1
        line=line.rstrip(';')
        line=re.sub(r'^\w+(?:\[\])? (\w+) = ',r'\1 = ',line)
        if line.startswith('return '):
            obj=line[7:]
            return [f'{indent}{obj}._end = stream.Position',f'{indent}return {obj}'],i+1
        text=expression(line)
        output=[indent+text]
        if text.endswith(' = NS()'):
            output.append(f'{indent}{text.split(" = ")[0]}._start = stream.Position')
        return output,i+1

    output=[]; i=0
    while i<len(lines):
        emitted,i=statement(i,1); output+=emitted
    return '\n'.join(output)


READ_METHODS = {
    'FinishReading', 'Read', 'ReadFloat', 'ReadInt32LE', 'ReadLengthUTF8',
    'ReadUInt32LE', 'ReadUInt8',
}
ATTRIBUTES = READ_METHODS | {
    'Position', 'Length', 'IsPlayStation', '_start', '_end',
    'digest', 'leaderboardRevs', 'scoreChecksums',
}
AST_NODES = {
    ast.Module, ast.FunctionDef, ast.arguments, ast.arg, ast.Assign, ast.For,
    ast.If, ast.Raise, ast.Return, ast.Expr, ast.Name, ast.Attribute, ast.Call,
    ast.Subscript, ast.Compare, ast.NotEq, ast.IfExp, ast.List, ast.Tuple,
    ast.Dict, ast.Constant, ast.Load, ast.Store,
}


def bounded_range(count):
    if not isinstance(count, int) or not 0 <= count <= MAX_ITEMS:
        raise ValueError(f'Invalid collection count: {count}')
    return range(count)


def validate_reader_ast(tree):
    """Accept read-only schema operations, never arbitrary Python or C# source."""
    if not all(isinstance(node, ast.FunctionDef) for node in tree.body):
        raise ValueError('Schema must contain only reader definitions')
    functions = {node.name for node in tree.body}
    if len(functions) != len(tree.body):
        raise ValueError('Duplicate schema readers')
    if not all(re.fullmatch(r'read_(?:RB|Hx|System|Spotlight)\w+', name) for name in functions):
        raise ValueError('Unexpected schema reader name')
    calls = functions | {'NS', 'Array', 'RevisionStream', 'ValueError', 'range', 'read_dtb'}
    for node in ast.walk(tree):
        if type(node) not in AST_NODES:
            raise ValueError(f'Unsupported schema operation: {type(node).__name__}')
        if isinstance(node, ast.FunctionDef) and (
            node.decorator_list or node.returns or node.args.vararg or node.args.kwarg
            or node.args.kwonlyargs or node.args.posonlyargs
        ):
            raise ValueError('Unsupported schema function signature')
        if isinstance(node, ast.Name) and '__' in node.id:
            raise ValueError('Private Python names are not schema fields')
        if isinstance(node, ast.Attribute) and not (
            re.fullmatch(r'm[A-Z]\w*', node.attr) or node.attr in ATTRIBUTES
        ):
            raise ValueError(f'Unsupported schema attribute: {node.attr}')
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                if node.func.id not in calls:
                    raise ValueError(f'Unsupported schema call: {node.func.id}')
            elif isinstance(node.func, ast.Attribute):
                if not (
                    isinstance(node.func.value, ast.Name)
                    and node.func.value.id in {'stream', 'rev'}
                    and node.func.attr in READ_METHODS
                ):
                    raise ValueError('Only stream-reading methods may be invoked')
            else:
                raise ValueError('Unsupported callable in schema')


def load_readers(archive_path):
    """Translate only the simple ReadFromStream subset of a local davesave ZIP.

    The result is AST-checked and runs with no Python builtins, imports, file
    access, or process access. Upstream writing/cryptography code is not loaded.
    """
    namespace = {
        '__builtins__': {}, 'NS': types.SimpleNamespace, 'Array': Array,
        'RevisionStream': RevisionStream, 'read_dtb': read_dtb,
        'ValueError': ValueError, 'range': bounded_range,
    }
    generated = []
    source_hashes = {}
    with zipfile.ZipFile(archive_path) as archive:
        for name in archive.namelist():
            if not name.endswith('.cs') or '/Saves/' not in name or '/Amp2016/' in name:
                continue
            info = archive.getinfo(name)
            if info.file_size > MAX_FILE_BYTES:
                raise ValueError('Oversized schema source')
            raw = archive.read(name)
            source_hashes[name] = hashlib.sha256(raw).hexdigest()
            source = raw.decode('utf-8-sig')
            for match in re.finditer(
                r'public static (\w+) ReadFromStream\(Stream stream([^)]*)\)\s*\{', source
            ):
                cls, args = match.groups()
                pos = end = match.end()
                depth = 1
                while depth and end < len(source):
                    if source[end] == '{':
                        depth += 1
                    if source[end] == '}':
                        depth -= 1
                    end += 1
                if depth:
                    raise ValueError('Unbalanced reader source')
                args = args.replace('bool ', '').replace('false', 'False')
                generated.append(f'def read_{cls}(stream{args}):\n{translate(source[pos:end-1])}\n')
    program = '\n'.join(generated)
    tree = ast.parse(program)
    validate_reader_ast(tree)
    exec(compile(tree, '<restricted davesave read schemas>', 'exec'), namespace)
    if 'read_RBProfile' not in namespace:
        raise ValueError('No supported RB4 profile schema in the supplied ZIP')
    return namespace, source_hashes


def plain(obj, positions=True):
    if isinstance(obj, types.SimpleNamespace):
        return {
            key: plain(value, positions) for key, value in vars(obj).items()
            if positions or key not in ('_start', '_end')
        }
    if isinstance(obj, Array):
        if len(obj.data) != math.prod(obj.dims):
            raise ValueError('Incomplete array in parsed profile')
        return {str(key): plain(value, positions) for key, value in obj.data.items()}
    if isinstance(obj, dict):
        return {str(key): plain(value, positions) for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [plain(value, positions) for value in obj]
    return obj


def parse_profile(data, is_ps4, readers):
    if len(data) > MAX_FILE_BYTES:
        raise ValueError('Profile exceeds the supported 16 MiB size limit')
    reader = Reader(data)
    try:
        profile = readers['read_RBProfile'](reader, is_ps4)
    except Exception as error:
        raise ValueError(
            f'Profile parsing failed at byte {reader.Position}; '
            f'records {reader.stack}: {error}'
        ) from error
    if reader.stack:
        raise ValueError('Unclosed profile records')
    plain(profile)  # Check all allocated arrays were completely populated.
    return profile

