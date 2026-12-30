"""Read Rock Band song DTA forms and fields."""

import re

TOKEN = re.compile(r"""\s+|;[^\r\n]*|[()]|"(?:\\.|[^"\\])*"|'[^']*'|[^\s();"'\x00]+""")


class DtaError(ValueError):
    pass


def parse_dta_bytes(data):
    try:
        source = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        source = data.decode("cp1252", errors="replace")

    stack = [[]]
    pos = 0
    source = source.rstrip("\x00")
    while pos < len(source):
        match = TOKEN.match(source, pos)
        if match is None:
            raise DtaError(f"Invalid songs.dta token at character {pos}.")
        token = match[0]
        pos = match.end()
        if token[0].isspace() or token.startswith(";"):
            continue
        if token == "(":
            form = []
            stack[-1].append(form)
            stack.append(form)
        elif token == ")":
            if len(stack) == 1:
                raise DtaError("Unexpected closing parenthesis in songs.dta.")
            stack.pop()
        elif token.startswith('"'):
            stack[-1].append(re.sub(r'\\(["\\])', r'\1', token[1:-1]))
        else:
            stack[-1].append(token.strip("'") if token.startswith("'") else token)
    if len(stack) != 1:
        raise DtaError("Unclosed form in songs.dta.")
    return stack[0]


def fields(forms):
    return {
        form[0].casefold(): form[1:]
        for form in forms
        if isinstance(form, list) and form and isinstance(form[0], str)
    }


def scalar(mapping, key):
    values = mapping.get(key, [])
    return values[0] if values and isinstance(values[0], str) else ""
