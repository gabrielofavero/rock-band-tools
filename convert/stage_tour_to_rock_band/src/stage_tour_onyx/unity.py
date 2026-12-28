"""Read TextAsset payloads from the Windows build's Unity resources."""

import struct
from hashlib import md5
from pathlib import Path


def read_text_assets(path: Path, wanted: set[bytes]) -> dict[bytes, bytes]:
    """Find the serialized TextAssets identified by the archive."""
    assets = {}
    with path.open("rb") as file:
        header = file.read(48)
        if len(header) != 48 or struct.unpack_from(">I", header, 8)[0] != 22:
            raise ValueError("Expected Unity serialized file version 22")
        if header[16] != 0:
            raise ValueError("Expected little-endian Unity resources")
        metadata_size, file_size, data_offset = struct.unpack_from(">IQQ", header, 20)
        if not 48 + metadata_size <= data_offset <= file_size <= path.stat().st_size:
            raise ValueError("Invalid Unity resource bounds")
        metadata = header + file.read(metadata_size)
        if len(metadata) != 48 + metadata_size:
            raise ValueError("Truncated Unity resource metadata")
        offset = metadata.index(0, 48) + 5  # Unity version string and target platform
        if metadata[offset]:
            raise ValueError("Expected Unity resources with stripped type trees")
        offset += 1

        def read(layout):
            nonlocal offset
            value = layout.unpack_from(metadata, offset)
            offset += layout.size
            return value

        u32 = struct.Struct("<I")
        type_header = struct.Struct("<IBh")
        object_header = struct.Struct("<qQII")
        types = []
        for _ in range(read(u32)[0]):
            class_id, _, _ = read(type_header)
            types.append(class_id)
            offset += 32 if class_id == 114 else 16

        object_count = read(u32)[0]
        for _ in range(object_count):
            offset = (offset + 3) & ~3
            _, relative_offset, size, type_index = read(object_header)
            if type_index >= len(types):
                raise ValueError("Invalid Unity object type index")
            if types[type_index] != 49:  # TextAsset
                continue
            start = data_offset + relative_offset
            if start + size > file_size or size < 8:
                raise ValueError("Invalid Unity TextAsset bounds")
            file.seek(start)
            body = file.read(size)
            name_length = u32.unpack_from(body)[0]
            payload_offset = (4 + name_length + 3) & ~3
            payload_size = u32.unpack_from(body, payload_offset)[0]
            payload = body[payload_offset + 4:payload_offset + 4 + payload_size]
            if len(payload) != payload_size:
                raise ValueError("Truncated Unity TextAsset payload")
            digest = md5(payload, usedforsecurity=False).digest()
            if digest in wanted:
                assets[digest] = payload
                if assets.keys() >= wanted:
                    break
    return assets
