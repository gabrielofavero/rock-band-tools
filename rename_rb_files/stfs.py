"""Shared readers for Xbox 360 STFS Rock Band packages."""

import os
import struct

MAGICS = (b'CON ', b'LIVE', b'PIRS')


def decode_text(raw):
    """Decode a package text blob, preserving accented characters.

    Rock Band songs.dta files aren't always UTF-8 - many are single-byte
    Windows-1252. Try strict UTF-8 first so real Unicode survives; on any
    failure (or when the result is full of U+FFFD replacement chars from a
    masked bad decode) fall back to Windows-1252, which maps every byte 1:1
    and never drops characters like ï (0xEF) or ¡ (0xA1).
    """
    try:
        text = raw.decode('utf-8')
        if '\ufffd' not in text:
            return text
    except UnicodeDecodeError:
        pass
    return raw.decode('cp1252', errors='replace')


def _parse_stfs_header(path):
    """Return (magic, data_start, hash_offset, file_table)."""
    with open(path, 'rb') as f:
        fsize = os.path.getsize(path)
        magic = f.read(4)
        if magic not in MAGICS:
            raise ValueError(f"Not a LIVE/PIRS/CON file: {magic}")
        if fsize < 0xD000:
            raise ValueError(f"File too small: {fsize} bytes")

        f.seek(0xC032)
        pathind = struct.unpack(">H", f.read(2))[0]
        start = 0xC000 if pathind == 0xFFFF else 0xD000
        offset = 0x1000 if start == 0xC000 else 0x2000

        f.seek(start + 0x2F)
        firstclust = struct.unpack("<H", f.read(2))[0]
        max_ft_blocks = max(firstclust, 16)

        f.seek(start)
        ft_data = f.read(0x1000 * max_ft_blocks)

    return magic, start, offset, ft_data


def get_cluster(startclust, offset):
    """Real starting cluster offset (wxPirs algorithm)."""
    rst = 0
    while startclust >= 170:
        startclust //= 170
        rst += (startclust + 1) * offset
    return rst


def list_entries(path):
    """List file entries in the STFS package."""
    _, start, offset, ft_data = _parse_stfs_header(path)
    paths = {0xFFFF: ""}
    entries = []

    for i in range(len(ft_data) // 64):
        cur = ft_data[i * 64:(i + 1) * 64]
        namelen_flags = cur[40]
        name_len = namelen_flags & 0x3F
        is_dir = bool(namelen_flags & 0x80)

        if name_len == 0:
            break
        if name_len < 1 or name_len > 40:
            continue

        outname = cur[0:name_len].decode('ascii', errors='replace')
        startclust = struct.unpack("<H", cur[47:49])[0] + (cur[49] << 16)
        pathind = struct.unpack(">H", cur[50:52])[0]
        filelen = struct.unpack(">I", cur[52:56])[0]
        parent = paths.get(pathind, "")

        if is_dir:
            paths[i] = parent + outname + "/"
        else:
            entries.append({
                "name": outname, "path": parent + outname, "size": filelen,
                "startclust": startclust, "is_dir": False,
            })

    return entries, start, offset


def read_entry_bytes(path, entry, start, offset):
    """Read one file entry's bytes from the package."""
    adstart = entry["startclust"] * 0x1000 + start
    remaining = entry["size"]
    data = bytearray()
    cur_clust = entry["startclust"]

    with open(path, 'rb') as f:
        while remaining > 0:
            realstart = adstart + get_cluster(cur_clust, offset)
            f.seek(realstart)
            chunk = f.read(min(0x1000, remaining))
            if not chunk:
                break
            data.extend(chunk)
            cur_clust += 1
            adstart += 0x1000
            remaining -= len(chunk)

    return bytes(data[:entry["size"]])
