"""Silent, synthetic format/safety checks. No game, audio, DLL, or build required."""

import ast
import json
from pathlib import Path
import struct
import tempfile
import types
import unittest
import zipfile

from profile_reader import (
    Array, Reader, RevisionStream, bounded_range, load_readers,
    plain, read_dtb, validate_reader_ast,
)
from rb4_xbox_save_to_ps4 import atomic_write, common_fields, find_xbox_profile
from readable_export import typed_node, write_json


class FormatTests(unittest.TestCase):
    def test_truncated_primitive_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Truncated'):
            Reader(b'\x01\x02').ReadInt32LE()

    def test_negative_string_length_is_rejected(self):
        with self.assertRaises(ValueError):
            Reader(struct.pack('<i', -1)).ReadLengthUTF8()

    def test_record_revision_and_end_are_checked(self):
        reader = Reader(b'\x7a' + struct.pack('<i', 25) + b'\x7b')
        RevisionStream(reader, 25, 25).FinishReading()
        self.assertEqual(reader.stack, [])
        with self.assertRaisesRegex(ValueError, 'Unsupported version'):
            RevisionStream(Reader(b'\x7a' + struct.pack('<i', 26)), 25, 25)
        with self.assertRaisesRegex(ValueError, 'record end'):
            RevisionStream(Reader(b'\x7a' + struct.pack('<i', 25) + b'!'), 25, 25).FinishReading()

    def test_collection_sizes_and_indices_are_bounded(self):
        for count in (-1, 1000001):
            with self.assertRaises(ValueError):
                bounded_range(count)
        array = Array([2, 4])
        with self.assertRaises(ValueError):
            array[2, 0] = 10
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            plain(array)

    def test_character_color_tree_keeps_float_bits(self):
        # Version-1 DTB containing one color node, itself containing one float.
        header = b'\x01' + struct.pack('<Hi', 1, 1)
        color = struct.pack('<iHi', 0x15, 1, 1)
        scalar = struct.pack('<i', 1) + bytes.fromhex('0000803f')
        reader = Reader(header + color + scalar)
        tree = read_dtb(reader)
        self.assertEqual(reader.Position, len(header + color + scalar))
        node = typed_node(tree[0])
        self.assertEqual(node['type'], 'color')
        self.assertEqual(node['children'][0]['value'], 1.0)
        self.assertEqual(node['children'][0]['raw_little_endian_hex'], '0000803f')

    def test_tuple_and_json_character_trees_compare_equally(self):
        source = types.SimpleNamespace(mCharacters=[(0, '01000000'), (16, [(5, 'Bibs')])])
        normalized = plain(source, positions=False)
        self.assertEqual(json.loads(json.dumps(normalized)), normalized)

    def test_common_comparison_detects_score_changes(self):
        left = types.SimpleNamespace(
            mAchPersistentData=types.SimpleNamespace(IsPlayStation=False),
            mQuickplaySongData={123: 500},
        )
        right = types.SimpleNamespace(
            mSystemOptions=types.SimpleNamespace(),
            mAchPersistentData=types.SimpleNamespace(IsPlayStation=True, mUnknown1=0, mUnknown2=0, mUnknown3=0),
            mQuickplaySongData={123: 500},
        )
        self.assertEqual(common_fields(left), common_fields(right))
        right.mQuickplaySongData[123] = 501
        self.assertNotEqual(common_fields(left), common_fields(right))

    def test_nonfinite_character_float_exports_as_valid_json(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'node.json'
            write_json(target, typed_node((1, '0000c07f')))
            node = json.loads(target.read_text(encoding='utf-8'))
            self.assertEqual(node['value'], 'NaN')
            self.assertEqual(node['raw_little_endian_hex'], '0000c07f')


class SchemaTests(unittest.TestCase):
    def test_schema_cannot_import_or_access_python_internals(self):
        for program in (
            'import os',
            'def read_RBProfile(stream):\n return stream.__class__',
            'def read_RBProfile(stream):\n return open("file")',
            'def read_RBProfile(stream):\n stream.Dispose()',
        ):
            with self.subTest(program=program), self.assertRaises(ValueError):
                validate_reader_ast(ast.parse(program))

    def test_supplied_schema_subset_can_read_a_record(self):
        source = '''public static RBProfile ReadFromStream(Stream stream)
        {
            RBProfile profile = new();
            RevisionStream rev = new RevisionStream(stream, 25, 25);
            profile.mTotalSongPlays = rev.ReadInt32LE();
            rev.FinishReading();
            return profile;
        }'''
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / 'schema.zip'
            with zipfile.ZipFile(archive, 'w') as output:
                output.writestr('davesave/Saves/RB4/Test.cs', source)
            readers, hashes = load_readers(archive)
            reader = Reader(b'\x7a' + struct.pack('<ii', 25, 1367) + b'\x7b')
            result = readers['read_RBProfile'](reader)
            self.assertEqual(result.mTotalSongPlays, 1367)
            self.assertEqual(len(hashes), 1)


class FileTests(unittest.TestCase):
    def test_ambiguous_xbox_exports_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('one', 'two'):
                path = root / name / 'reconstructed/rb_profile.bin/data'
                path.parent.mkdir(parents=True)
                path.write_bytes(b'example')
            with self.assertRaisesRegex(ValueError, 'found 2'):
                find_xbox_profile(root)

    def test_atomic_install_leaves_no_staging_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'rb_profile.bin'
            target.write_bytes(b'old')
            atomic_write(target, b'verified candidate')
            self.assertEqual(target.read_bytes(), b'verified candidate')
            self.assertEqual(list(root.iterdir()), [target])


if __name__ == '__main__':
    unittest.main()
