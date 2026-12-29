"""Extract song properties and store them in a CON package's NTFS metadata stream."""

from __future__ import annotations

from collections import defaultdict
import ctypes
from ctypes import wintypes
import hashlib
from html.parser import HTMLParser
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from verify.compare_dlc_libraries import _rank_duplicate_cons as comparator
from shared.tool_paths import executable_default


FORMAT_ID = "{521D977D-6168-4A40-B70D-435986300763}"
STREAM = ":RockBand.CON.Metadata"
RECORD_START = "\nRockBand.CON.Metadata.1\n"
RECORD_END = "End.RockBand.CON.Metadata\n"
MAX_RECORD = 256 * 1024
EXPLORER_EXTENSIONS = {".con", ".rb3con"}
CATALOG_URL = "https://www.harmonixmusic.com/rock-band-legacy-songs/"
ERRORS = (comparator.PackageError, OSError, ValueError, EOFError, KeyError,
          struct.error, subprocess.SubprocessError)
SCALAR = comparator.MIXER["scalar"]
FIELDS = comparator.MIXER["fields"]
DTA_TOKENS = re.compile(comparator.MIXER["TOKEN"].pattern.encode("ascii"))
CUSTOM_ORIGIN = "Custom Songs"
CUSTOM_ORIGIN_TAG = "customs"

# Property IDs are shared with Explorer and must stay stable across releases.
PROPERTIES = {
    2: ("Title", "Song Title"),
    3: ("Artist", "Song Artist"),
    4: ("Album", "Song Album"),
    5: ("Genre", "Song Genre"),
    6: ("Duration", "Song Duration"),
    7: ("Origin", "Game Origin"),
    8: ("Multitrack", "Multitrack"),
    9: ("MasterRecording", "Master Recording"),
    10: ("SongID", "Song ID"),
    11: ("AlbumArt", "Album Art"),
    12: ("Guitar", "Guitar Chart"),
    13: ("Bass", "Bass Chart"),
    14: ("Drums", "Drums Chart"),
    15: ("Keys", "Keys Chart"),
    16: ("Vocals", "Vocals Chart"),
    17: ("ProGuitar", "Pro Guitar Chart"),
    18: ("ProBass", "Pro Bass Chart"),
    19: ("ProKeys", "Pro Keys Chart"),
    20: ("RhythmGuitar", "Rhythm Guitar Chart"),
    21: ("CoopGuitar", "Co-op Guitar Chart"),
    22: ("Harmony2", "Harmony 2 Chart"),
    23: ("Harmony3", "Harmony 3 Chart"),
    24: ("GuitarStem", "Guitar Stem"),
    25: ("BassStem", "Bass Stem"),
    26: ("DrumsStem", "Drums Stem"),
    27: ("KeysStem", "Keys Stem"),
    28: ("VocalsStem", "Vocals Stem"),
    29: ("RhythmGuitarStem", "Rhythm Guitar Stem"),
    100: ("AlbumTrack", "Album Track Number"),
    101: ("ReleaseYear", "Release Year"),
    102: ("VocalParts", "Vocal Parts"),
    103: ("AudioChannels", "Audio Channels"),
    104: ("SampleRate", "Audio Sample Rate"),
    105: ("BandRank", "Band Rank"),
    106: ("GuitarRank", "Guitar Rank"),
    107: ("BassRank", "Bass Rank"),
    108: ("DrumsRank", "Drums Rank"),
    109: ("KeysRank", "Keys Rank"),
    110: ("VocalsRank", "Vocals Rank"),
    111: ("ProGuitarRank", "Pro Guitar Rank"),
    112: ("ProBassRank", "Pro Bass Rank"),
    113: ("ProKeysRank", "Pro Keys Rank"),
    114: ("RhythmGuitarRank", "Rhythm Guitar Rank"),
    115: ("CoopGuitarRank", "Co-op Guitar Rank"),
    116: ("SongCount", "Package Song Count"),
}
CHARTS = dict(zip(range(12, 24), (
    "Guitar", "Bass", "Drums", "Keys", "Vocals", "Pro Guitar", "Pro Bass",
    "Pro Keys", "Rhythm Guitar", "Co-op Guitar", "Harmony 2", "Harmony 3",
)))
STEMS = dict(zip(range(24, 30), ("guitar", "bass", "drums", "keys", "vocals", "rhythm")))
RANKS = dict(zip(range(105, 116), (
    "band", "guitar", "bass", "drum", "keys", "vocals", "real_guitar",
    "real_bass", "real_keys", "rhythm", "guitar_coop",
)))
OTHER_CHART_FAMILIES = {
    "Pro Guitar": "guitar", "Pro Bass": "bass", "Pro Keys": "keys",
    "Harmony 2": "vocals", "Harmony 3": "vocals",
    "Rhythm Guitar": "rhythm", "Co-op Guitar": "guitarcoop",
}
ORIGIN_ALIASES = {
    "dlc": "Rock Band DLC", "rbdlc": "Rock Band DLC", "rockbanddlc": "Rock Band DLC",
    "rbn": "Rock Band Network", "rbn1": "Rock Band Network", "rbn2": "Rock Band Network 2",
    "rockbandnetwork": "Rock Band Network", "blitz": "Rock Band Blitz",
    "rockbandblitz": "Rock Band Blitz", "lego": "LEGO Rock Band", "legorb": "LEGO Rock Band",
    "legorockband": "LEGO Rock Band", "greenday": "Green Day: Rock Band",
    "greendayrockband": "Green Day: Rock Band", "beatles": "The Beatles: Rock Band",
    "beatlesrockband": "The Beatles: Rock Band", "stagetour": "Stage Tour",
    "rbtpacdc": "AC/DC Live: Rock Band Track Pack",
    "ghwt": "Guitar Hero World Tour", "ghwtdlc": "Guitar Hero World Tour DLC",
    "ghm": "Guitar Hero: Metallica", "ghmdlc": "Guitar Hero: Metallica DLC",
    "ghsh": "Guitar Hero Smash Hits", "ghvh": "Guitar Hero: Van Halen",
    "gh5": "Guitar Hero 5", "gh5dlc": "Guitar Hero 5 DLC", "bandhero": "Band Hero",
    "ghwor": "Guitar Hero: Warriors of Rock", "ghwordlc": "Guitar Hero: Warriors of Rock DLC",
    "fnfestival": "Fortnite Festival", "fortnitefestival": "Fortnite Festival",
    "fortnitefestivalexport": "Fortnite Festival", "redoctanegames": "Stage Tour",
}


def origin_label(source):
    tag = comparator.canonical(source)
    if tag in ORIGIN_ALIASES:
        return ORIGIN_ALIASES[tag]
    match = re.fullmatch(r"(?:rb|rockband)([1-4])(dlc|disc|export)?", tag)
    if match:
        number, kind = match.groups()
        game = "Rock Band" if number == "1" else f"Rock Band {number}"
        return f"{game} DLC" if kind == "dlc" else game
    return source if comparator.OFFICIAL_SOURCE.fullmatch(tag) else ""


class CatalogParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.cell = None
        self.row = []
        self.origins = defaultdict(set)

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        elif tag == "td":
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag == "td" and self.cell is not None:
            self.row.append("".join(self.cell).strip())
            self.cell = None
        elif tag == "tr" and len(self.row) == 4:
            title, artist, _, source = self.row
            origin = origin_label(source)
            if title and artist and origin:
                self.origins[catalog_key(artist, title)].add(origin)


def catalog_key(artist, title):
    return comparator.canonical(artist), comparator.canonical(title)


def load_catalog():
    parser = CatalogParser()
    with urlopen(CATALOG_URL, timeout=12) as response:
        parser.feed(response.read().decode("utf-8-sig"))
    parser.close()
    if not parser.origins:
        raise ValueError("The Harmonix catalog returned no recognized songs.")
    return {key: next(iter(origins)) for key, origins in parser.origins.items()
            if len(origins) == 1}


def nonnegative(value):
    return int(value) if re.fullmatch(r"[0-9]{1,10}", value) and int(value) <= 0xffffffff else None


def yes_no(flag):
    return "Yes" if flag else "No"


def duration(ms):
    seconds = (ms + 500) // 1000
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}"


def multitrack(parts, stems):
    if stems is None:
        return None
    if not stems:
        return "No"
    if parts is None:
        return None
    expected = {OTHER_CHART_FAMILIES.get(part, part.casefold()) for part in parts}
    return "Yes" if expected <= set(stems) else "Partial"


def has_album_art(files, song):
    folder, _, name = song.base.rpartition("/")
    prefix = f"{folder}/gen/{name}_keep."
    possible = {prefix + ext for ext in ("png_xbox", "png", "jpg", "jpeg")}
    if files.extracted is not None:
        return bool(possible.intersection(files.extracted))
    entries, _, _ = files.listing
    return any(entry["path"].casefold() in possible for entry in entries if not entry["is_dir"])


class Analyzer:
    def __init__(self, catalog=None, *, inspect_charts=True, inspect_audio=True):
        self.catalog = {} if catalog is None else catalog
        self.inspect_charts = inspect_charts
        self.inspect_audio = inspect_audio
        self.ffmpeg = shutil.which(executable_default("FFMPEG"))
        self.ffprobe = shutil.which(executable_default("FFPROBE"))
        try:
            self.onyx = comparator.MIXER["find_onyx"](None)
        except comparator.PackageError:
            self.onyx = None
        try:
            import mido
        except ImportError:
            mido = None
        try:
            import numpy
        except ImportError:
            numpy = None
        self.mido = mido
        self.numpy = numpy

    def read(self, path, scratch):
        return self.inspect(comparator.PackageFiles(path, self.onyx, scratch))[1]

    def inspect(self, files):
        songs = files.checked(lambda: comparator.read_songs(files))
        return songs, [self.read_song(files, song) for song in songs]

    def read_song(self, files, song):
        notes = []
        info = song.metadata
        ranks = FIELDS(info.get("rank", []))
        length = nonnegative(SCALAR(info, "song_length"))
        vocal_parts = SCALAR(song.audio_map, "vocal_parts") or SCALAR(info, "vocal_parts")
        credit = comparator.canonical(song.credit)
        origin = origin_label(song.source)
        if not origin and credit in {"fortnitefestivalexport", "redoctanegames"}:
            origin = ORIGIN_ALIASES[credit]
        origin = origin or self.catalog.get(catalog_key(song.artist, song.title))
        master = SCALAR(info, "master").casefold()
        row = {
            2: song.title, 3: song.artist, 4: SCALAR(info, "album_name"),
            5: SCALAR(info, "genre").replace("_", " ").title(),
            6: duration(length) if length is not None else None, 7: origin,
            9: yes_no(master in {"1", "true"}) if master in {"0", "1", "true", "false"} else None,
            10: SCALAR(info, "song_id"), 11: yes_no(has_album_art(files, song)),
            100: nonnegative(SCALAR(info, "album_track_number")),
            101: nonnegative(SCALAR(info, "year_released")),
            102: nonnegative(vocal_parts),
        }
        row.update({pid: nonnegative(SCALAR(ranks, key)) for pid, key in RANKS.items()})
        parts = stems = None
        if self.inspect_charts and self.mido:
            try:
                parts = files.checked(lambda: comparator.chart_parts(files, song, self.mido))
                row.update({pid: yes_no(part in parts) for pid, part in CHARTS.items()})
            except ERRORS as exc:
                notes.append(f"Chart: {comparator.error_text(exc)}")
        elif self.inspect_charts:
            notes.append("Chart: install mido to verify playable parts.")

        def audio():
            with TemporaryDirectory(dir=files.scratch, prefix="audio-") as directory:
                vorbis = comparator.read_vorbis_source(files, song, scratch=Path(directory))
                header = vorbis[3]
                row[103] = comparator.vorbis_channels(header)
                position = header.index(b"\x01vorbis")
                row[104], = struct.unpack_from("<I", header, position + 12)
                if self.numpy and self.ffmpeg and self.ffprobe:
                    return comparator.inspect_audio_stems(
                        files, song, vorbis, self.ffmpeg, self.ffprobe, self.numpy, verify_mix=True,
                    )
            return None

        if self.inspect_audio:
            try:
                stems = files.checked(audio)
                if stems is not None:
                    row.update({pid: yes_no(stem in stems) for pid, stem in STEMS.items()})
                else:
                    notes.append("Audio: install NumPy and FFmpeg to verify multitrack.")
            except ERRORS as exc:
                notes.append(f"Audio: {comparator.error_text(exc)}")
        row[8] = multitrack(parts, stems)
        return {pid: value for pid, value in row.items() if value is not None and value != ""}, notes


def is_package(path):
    with path.open("rb") as source:
        return source.read(4) in comparator.stfs.MAGICS


def serialize(rows):
    count = {116: len(rows)}
    package = {**rows[0], **count} if len(rows) == 1 else count
    sections = [package] if len(rows) == 1 else [package, *rows]
    def lines(row):
        for pid, value in sorted(row.items()):
            cleaned = re.sub(r"[\r\n\t\x00]+", " ", str(value))
            yield f"{pid}\t{cleaned}"

    text = "\n\n".join("\n".join(lines(row)) for row in sections)
    record = (RECORD_START + text + "\n" + RECORD_END).encode("utf-8")
    if len(record) > MAX_RECORD:
        raise ValueError("Metadata exceeds the supported size for one package.")
    return record


def read_last_record(path):
    try:
        with open(str(path) + STREAM, "rb") as source:
            size = source.seek(0, os.SEEK_END)
            source.seek(max(0, size - 2 * MAX_RECORD))
            tail = source.read()
    except FileNotFoundError:
        return b""
    end_marker = ("\n" + RECORD_END).encode("utf-8")
    start_marker = RECORD_START.encode("utf-8")
    end = tail.rfind(end_marker)
    if end < 0:
        return b""
    start = tail.rfind(start_marker, 0, end)
    return tail[start:end + len(end_marker)] if start >= 0 else b""


def read_saved_songs(path):
    record = read_last_record(path)
    if not record:
        return []
    text = record.decode("utf-8").removeprefix(RECORD_START).removesuffix(RECORD_END).rstrip("\n")
    sections = []
    for section in text.split("\n\n"):
        row = {}
        for line in section.split("\n"):
            prop, value = line.split("\t", 1)
            row[int(prop)] = value
        sections.append(row)
    count = int(sections[0][116])
    songs = sections if count == 1 else sections[1:]
    if count < 1 or len(songs) != count:
        raise ValueError("Saved metadata has an invalid song count.")
    return songs


def save_metadata(path, rows, *, notify=True):
    record = serialize(rows)
    if record == read_last_record(path):
        return
    # An append-only handle writes a complete record in one call without truncating
    # the previous edition if an update is interrupted.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.WriteFile.argtypes = [
        wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID,
    ]
    kernel.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateFileW(str(path) + STREAM, 0x0004, 7, None, 4, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        written = wintypes.DWORD()
        if not kernel.WriteFile(handle, record, len(record), ctypes.byref(written), None):
            raise ctypes.WinError(ctypes.get_last_error())
        if written.value != len(record):
            raise OSError("Could not write the complete metadata record.")
        if not kernel.FlushFileBuffers(handle):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)
    if notify:
        notify_explorer(path)


def notify_explorer(path):
    notify = ctypes.windll.shell32.SHChangeNotify
    notify.argtypes = [wintypes.LONG, wintypes.UINT, wintypes.LPCWSTR, wintypes.LPCWSTR]
    notify(0x00002000, 0x0005, str(path), None)


def package_snapshot(path):
    info = path.stat()
    return info.st_ino, info.st_size, info.st_mtime_ns


def check_snapshot(path, snapshot, original_record):
    if package_snapshot(path) != snapshot:
        raise OSError("The package changed during analysis. Run the scan again.")
    if read_last_record(path) != original_record:
        raise OSError("Windows metadata changed during analysis. Run the scan again.")


def empty_origin(values):
    return not values or (len(values) == 1 and isinstance(values[0], str) and not values[0].strip())


def fill_dta_origins(data, keys):
    """Edit only top-level game_origin fields, preserving encoding, comments, and other fields."""
    try:
        data.decode("utf-8-sig")
        encoding = "utf-8"
    except UnicodeDecodeError:
        encoding = "cp1252"
    offset = 3 if data.startswith(b"\xef\xbb\xbf") else 0
    newline = b"\r\n" if b"\r\n" in data else b"\n"
    value = CUSTOM_ORIGIN_TAG.encode("ascii")
    edits = {}
    depth = 0
    for token in DTA_TOKENS.finditer(data.rstrip(b"\x00"), offset):
        atom = token[0]
        if atom.isspace() or atom.startswith(b";"):
            continue
        if atom == b"(":
            depth += 1
            if depth == 1:
                key, origins = None, []
            elif depth == 2:
                field = []
        elif atom == b")":
            if depth == 2 and field and field[0][0].strip(b"'").lower() == b"game_origin":
                origins.append((field, token.start()))
            elif depth == 1 and key in keys:
                if key in edits or len(origins) > 1:
                    raise ValueError(f"Ambiguous game_origin for {key}.")
                if origins:
                    tokens, end = origins[0]
                    if len(tokens) == 1:
                        edits[key] = (end, end, b" " + value)
                    elif len(tokens) == 2 and not tokens[1][0].strip(b"'\"").strip():
                        edits[key] = (*tokens[1].span(), value)
                    else:
                        raise ValueError(f"The embedded origin for {key} is already set.")
                else:
                    end = token.start()
                    edits[key] = (end, end, newline + b"   (game_origin " + value + b")" + newline)
            depth -= 1
        elif depth == 1 and key is None:
            key = atom.strip(b"'\"").decode(encoding, errors="replace")
        elif depth == 2:
            field.append(token)

    if edits.keys() != keys:
        raise ValueError("Could not identify every song that needs an embedded origin.")
    for start, end, value in sorted(edits.values(), reverse=True):
        data = data[:start] + value + data[end:]
    return data


def file_hashes(directory):
    hashes = {}
    for file in directory.rglob("*"):
        if file.is_file():
            digest = hashlib.sha256()
            with file.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            hashes[file.relative_to(directory)] = digest.digest()
    return hashes


def repack_custom_origins(files, songs, keys):
    if not files.onyx:
        raise ValueError("Onyx is required to write the embedded origin.")
    with files.path.open("rb") as source:
        if source.read(4) != b"CON ":
            raise ValueError("Embedded origins can only be written to CON packages.")

    files.extract()
    unpacked = files.scratch / "extracted"
    dta = files.extracted["songs/songs.dta"]
    dta.write_bytes(fill_dta_origins(dta.read_bytes(), keys))
    repacked = files.scratch / "updated.con"
    comparator.run_tool([files.onyx, "stfs", str(unpacked), "--to", str(repacked)])
    with repacked.open("rb") as source:
        if source.read(4) != b"CON ":
            raise ValueError("Onyx did not produce a CON package.")

    verification = files.scratch / "verification"
    verification.mkdir()
    verified = comparator.PackageFiles(repacked, files.onyx, verification)
    verified.extract()
    if file_hashes(unpacked) != file_hashes(verification / "extracted"):
        raise ValueError("The Onyx repack changed package contents.")
    expected = []
    for song in songs:
        fields = song.metadata.copy()
        if song.key in keys:
            fields["game_origin"] = [CUSTOM_ORIGIN_TAG]
        expected.append((song.key, fields))
    if [(song.key, song.metadata) for song in comparator.read_songs(verified)] != expected:
        raise ValueError("The repacked song info did not match the requested changes.")
    return repacked


def install_repacked(path, repacked, rows, snapshot, original_record):
    target = path.resolve(strict=True)
    with TemporaryDirectory(prefix=".con-metadata-", dir=target.parent) as directory:
        staging = Path(directory)
        replacement = staging / "updated.con"
        backup = staging.with_suffix(".bak")
        shutil.copyfile(repacked, replacement)
        original_metadata = str(target) + STREAM
        try:
            original_stream = open(original_metadata, "rb")
        except FileNotFoundError:
            pass
        else:
            with original_stream, open(str(replacement) + STREAM, "wb") as staged_stream:
                shutil.copyfileobj(original_stream, staged_stream)
        save_metadata(replacement, rows, notify=False)
        check_snapshot(target, snapshot, original_record)
        replace = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
        replace.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                            wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID]
        replace.restype = wintypes.BOOL
        if not replace(str(target), str(replacement), str(backup), 0, None, None):
            error = ctypes.WinError(ctypes.get_last_error())
            if backup.exists():
                try:
                    backup.rename(target)
                except OSError as exc:
                    raise OSError(f"Package replacement failed. Original saved at {backup}.") from exc
            raise error
        backup.unlink()
    notify_explorer(path)


def preserve_saved_origins(path, results):
    try:
        saved = read_saved_songs(path)
    except (ValueError, KeyError):
        return
    if len(saved) != len(results):
        return
    for old, (row, _) in zip(saved, results):
        same_song = all(old.get(pid, "") == row.get(pid, "") for pid in (2, 3, 10))
        if same_song and old.get(7):
            row.setdefault(7, old[7])


def add_metadata(path, analyzer, add_extension=False, *, custom_metadata=True, custom_package=True):
    snapshot = package_snapshot(path)
    original_record = read_last_record(path)
    with TemporaryDirectory(prefix="con-metadata-") as directory:
        files = comparator.PackageFiles(path, analyzer.onyx, Path(directory))
        songs, results = analyzer.inspect(files)
        preserve_saved_origins(path, results)
        keys = {song.key for song, (row, _) in zip(songs, results)
                if row.get(7) in (None, CUSTOM_ORIGIN) and empty_origin(song.metadata.get("game_origin"))}
        if custom_metadata:
            for row, _ in results:
                row.setdefault(7, CUSTOM_ORIGIN)
        rows = [row for row, _ in results]
        installed = False
        if custom_package and keys:
            try:
                repacked = repack_custom_origins(files, songs, keys)
                install_repacked(path, repacked, rows, snapshot, original_record)
            except ERRORS as exc:
                results[0][1].append(f"Could not write the embedded origin. {comparator.error_text(exc)}")
            else:
                installed = True
        if not installed:
            check_snapshot(path, snapshot, original_record)
            save_metadata(path, rows)
    if add_extension and not path.suffix:
        target = path.with_name(path.name + ".rb3con")
        try:
            path.rename(target)
        except OSError as exc:
            results[0][1].append(f"Metadata saved; extension could not be added: {exc}")
        else:
            path = target
            notify_explorer(path)
    return path, results


def write_schema(path):
    root = ET.Element("schema", {
        "xmlns": "http://schemas.microsoft.com/windows/2006/propertydescription",
        "schemaVersion": "1.0",
    })
    descriptions = ET.SubElement(root, "propertyDescriptionList", {"publisher": "Rock Band Tools", "product": "CON Metadata"})
    for pid, (name, label) in PROPERTIES.items():
        prop = ET.SubElement(descriptions, "propertyDescription", {
            "name": f"RockBandTools.CON.{name}", "formatID": FORMAT_ID, "propID": str(pid),
        })
        ET.SubElement(prop, "searchInfo", {"isColumn": "true"})
        ET.SubElement(prop, "labelInfo", {"label": label})
        ET.SubElement(prop, "typeInfo", {"type": "UInt32" if pid >= 100 else "String",
                                         "isViewable": "true", "canBePurged": "false"})
    tree = ET.ElementTree(root)
    ET.indent(tree)
    tree.write(path, encoding="utf-8", xml_declaration=True)


if __name__ == "__main__":
    write_schema(Path(sys.argv[1]))
