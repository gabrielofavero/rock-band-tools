"""Normalize compressed Rock Band venue archives for ForgeTool."""

import struct
import zlib


MILO_A = 0xCABEDEAF
MILO_B = 0xCBBEDEAF
MILO_C = 0xCCBEDEAF
MILO_D = 0xCDBEDEAF
RAW_BLOCK = 0x01000000
HEADER = struct.Struct("<4I")


def normalize_milo(path):
    """Rewrite a compressed MILO as MILO_A without changing its payload."""
    data = path.read_bytes()
    kind = int.from_bytes(data[:4], "little")
    if kind not in (MILO_B, MILO_C, MILO_D):
        return False

    try:
        _, offset, count, largest = HEADER.unpack_from(data)
        if not count or not HEADER.size + 4 * count <= offset <= len(data):
            raise ValueError("Invalid block table.")
        sizes = struct.unpack_from(f"<{count}I", data, HEADER.size)
        if kind == MILO_D and all(size & RAW_BLOCK for size in sizes):
            return False

        blocks = []
        for size in sizes:
            raw = kind == MILO_D and size & RAW_BLOCK
            if kind == MILO_D:
                size &= ~RAW_BLOCK
            end = offset + size
            if end > len(data):
                raise ValueError("Truncated block.")
            block = data[offset:end]
            offset = end
            if not raw:
                expected = None
                if kind == MILO_D:
                    expected = struct.unpack_from("<I", block)[0]
                    block = block[4:]
                window = 16 + zlib.MAX_WBITS if kind == MILO_C else -zlib.MAX_WBITS
                inflater = zlib.decompressobj(window)
                block = inflater.decompress(block, largest + 1)
                if not inflater.eof or (expected is not None and len(block) != expected):
                    raise ValueError("Incomplete compressed block or wrong decompressed size.")
            if len(block) > largest:
                raise ValueError("Block exceeds the declared maximum size.")
            blocks.append(block)
    except (ValueError, struct.error, zlib.error) as exc:
        raise ValueError(f"Cannot decompress {path.name}: {exc}") from exc

    lengths = [len(block) for block in blocks]
    header = HEADER.pack(MILO_A, HEADER.size + 4 * count, count, max(lengths))
    path.write_bytes(header + struct.pack(f"<{count}I", *lengths) + b"".join(blocks))
    return True
