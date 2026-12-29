"""Compare incoming Rock Band CONs with the copies in a DLC library."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import dataclass, field
from itertools import chain
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unicodedata

ROOT = Path(__file__).resolve().parents[2]
if sys.path[0] != str(ROOT):
    sys.path.insert(0, str(ROOT))

from shared import stfs
from shared.rock_band_difficulty import MIDI_PARTS, chart_findings, chart_signatures, parse_midi
from shared.tool_paths import executable_default

MIXER = runpy.run_path(str(ROOT / "convert" / "con_stems_to_mp3" / "mix_con_stems_to_mp3.pyw"))
PackageError = MIXER["MixError"]
PACKAGE_SUFFIXES = {".con", ".rb3con", ".live", ".pirs"}
OFFICIAL_SOURCE = re.compile(
    r"(?:rb[1-4](?:dlc|disc|export)?|rbdlc|rockband(?:[1-4](?:dlc|disc|export)?|dlc|blitz|network)?"
    r"|rbn[12]?|lego(?:rockband)?|greenday(?:rockband)?|beatles(?:rockband)?|blitz"
    r"|guitarhero(?:[1-6]|worldtour|metallica|vanhalen|smashhits|warriorsofrock)?"
    r"|gh(?:[1-6]|wt|m|sh|vh|wor)|stagetour|fnfestival|fortnitefestival)"
)
FEATURING = re.compile(r"\b(?:feat\.?|ft\.?|featuring)\s+", re.I)


@dataclass
class Song:
    artist: str
    title: str
    source: str
    credit: str
    metadata: dict
    audio_map: dict
    base: str
    key: str = ""

    @property
    def identity(self):
        artist = canonical(FEATURING.split(self.artist, maxsplit=1)[0])
        title = re.sub(r"\s*[\[(](?:feat\.?|ft\.?|featuring)\s+[^)\]]+[)\]]", "", self.title, flags=re.I)
        return artist, canonical(title)


@dataclass
class Package:
    path: Path
    songs: list[Song] = field(default_factory=list)
    error: str = ""


@dataclass
class Inspection:
    official: bool | None
    source: str
    stems: tuple[str, ...] | None = None
    parts: frozenset[str] | None = None
    notes: list[str] = field(default_factory=list)
    missing_difficulties: bool | None = None


@dataclass
class Decision:
    action: str
    incoming: str
    library: str
    song: str
    reason: str
    new: Inspection | None = None
    old: Inspection | None = None
    details: str = ""


def canonical(value):
    return "".join(char for char in unicodedata.normalize("NFKD", value.casefold()) if char.isalnum())


def package_name(path):
    return (path.stem if path.suffix.casefold() in PACKAGE_SUFFIXES else path.name).casefold()


def run_tool(command):
    return subprocess.run(
        command, capture_output=True, stdin=subprocess.DEVNULL, check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout


def error_text(exc):
    if isinstance(exc, subprocess.CalledProcessError):
        detail = (exc.stderr or exc.stdout or b"").decode("utf-8", errors="replace").strip()
        return detail.splitlines()[-1] if detail else str(exc)
    return str(exc)


class PackageFiles:
    """Read only requested STFS entries, with Onyx for layouts the fast reader cannot handle."""

    def __init__(self, path, onyx, scratch):
        self.path = path
        self.onyx = onyx
        self.scratch = scratch
        self.extracted = None
        self.listing = None

    def read(self, name, size=None):
        if self.extracted is not None:
            with self.extracted[name].open("rb") as source:
                return source.read(size) if size is not None else source.read()
        if self.listing is None:
            self.listing = stfs.list_entries(self.path)
        entries, start, hash_offset = self.listing
        entry = next((entry for entry in entries if entry["path"].casefold() == name), None)
        if entry is None:
            raise PackageError(f"Missing {name} in package")
        remaining = entry["size"] if size is None else min(entry["size"], size)
        block = entry["startclust"]
        chunks = []
        while remaining:
            address = start + block * 4096 + stfs.get_cluster(block, hash_offset)
            length = min(remaining, (170 - block % 170) * 4096)
            chunks.append((address, length))
            remaining -= length
            block += (length + 4095) // 4096
        if not chunks:
            return b""
        origin = chunks[0][0]
        end = sum(chunks[-1])
        with self.path.open("rb") as source:
            source.seek(origin)
            data = source.read(end - origin)
        if len(data) != end - origin:
            raise PackageError(f"Truncated {name}")
        return b"".join(data[address - origin:address - origin + length] for address, length in chunks)

    def extract(self):
        if self.extracted is not None:
            return
        if not self.onyx:
            raise PackageError("Onyx is required to retry extraction")
        destination = self.scratch / "extracted"
        run_tool([self.onyx, "extract", str(self.path), "--to", str(destination)])
        self.extracted = {item.relative_to(destination).as_posix().casefold(): item
                          for item in destination.rglob("*") if item.is_file()}

    def checked(self, inspect):
        try:
            return inspect()
        except (ValueError, OSError, EOFError, KeyError, struct.error, subprocess.SubprocessError, PackageError):
            if self.extracted is not None or self.onyx is None:
                raise
            self.extract()
            return inspect()


def read_songs(files, *, allow_incomplete=False):
    raw = files.read("songs/songs.dta")
    forms = MIXER["parse_dta_bytes"](raw)
    scalar = MIXER["scalar"]
    songs = []
    credit = re.search(r"(?im)^\s*;Song authored by ([^\r\n]+)", stfs.decode_text(raw))
    for form in forms:
        if not isinstance(form, list) or not form or not isinstance(form[0], str):
            continue
        metadata = MIXER["fields"](form[1:])
        if "song" not in metadata and not (
            allow_incomplete and {"name", "artist", "song_id"}.intersection(metadata)
        ):
            continue
        audio_map = MIXER["fields"](metadata.get("song", []))
        base = scalar(audio_map, "name").replace("\\", "/").casefold()
        title = scalar(metadata, "name")
        if not allow_incomplete and (not base or not title):
            raise PackageError("songs.dta has a song with no title or file path")
        songs.append(Song(
            scalar(metadata, "artist"), title, scalar(metadata, "game_origin"),
            scalar(metadata, "author") or (credit[1].strip() if credit else ""),
            metadata, audio_map, base, form[0],
        ))
    if not songs:
        raise PackageError("songs.dta contains no playable song entries")
    return songs


def read_package(path, onyx):
    try:
        with path.open("rb") as source:
            if source.read(4) not in stfs.MAGICS:
                return Package(path, error="Not an Xbox 360 STFS package") if path.suffix.casefold() in PACKAGE_SUFFIXES else None
        with TemporaryDirectory(prefix="con-compare-") as scratch:
            files = PackageFiles(path, onyx, Path(scratch))
            return Package(path, files.checked(lambda: read_songs(files)))
    except (ValueError, OSError, EOFError, KeyError, struct.error, subprocess.SubprocessError, PackageError) as exc:
        return Package(path, error=error_text(exc))


def source_info(song):
    tag = canonical(song.source)
    credit = canonical(song.credit)
    if OFFICIAL_SOURCE.fullmatch(tag):
        return True, song.source
    if credit == "fortnitefestivalexport":
        return True, "Fortnite Festival (export credit)"
    if credit == "redoctanegames":
        return True, "Stage Tour (RedOctane Games credit)"
    if tag in {"custom", "customs", "c3customs", "ifdef"} or (credit and credit != "unknownauthor"):
        return False, f"Community chart ({song.credit or song.source})"
    return None, f"Unverified ({song.source or 'no source tag'})"


def chart_parts(files, song, mido):
    return playable_parts(parse_midi(files.read(song.base + ".mid"), mido), song)


def playable_parts(midi, song):
    ranks = MIXER["fields"](song.metadata.get("rank", []))
    scalar = MIXER["scalar"]
    harmony_parts = scalar(song.audio_map, "vocal_parts") or scalar(song.metadata, "vocal_parts")
    playable = set()
    for track in midi.tracks:
        chart = MIDI_PARTS.get(track.name.upper())
        if chart is None:
            continue
        part, rank_key, valid_pitches = chart
        rank = scalar(ranks, rank_key)
        if rank.lstrip("-").isdigit() and int(rank) <= 0:
            continue
        if part.startswith("Harmony ") and harmony_parts.isdigit() and int(part[-1]) > int(harmony_parts):
            continue
        if any(message.type == "note_on" and message.velocity and message.note in valid_pitches for message in track):
            playable.add(part)
    if not playable:
        raise PackageError("MIDI has no recognizable playable notes")
    return frozenset(playable)


def inspect_chart(files, song, mido):
    midi = parse_midi(files.read(song.base + ".mid"), mido)
    parts = playable_parts(midi, song)
    missing_difficulties = any(row["issue"] == "missing_difficulty"
                               for row in chart_findings(*chart_signatures(midi)))
    return parts, missing_difficulties


def vorbis_channels(header):
    identification = header.find(b"\x01vorbis")
    if not header.startswith(b"OggS") or identification < 0 or len(header) <= identification + 11:
        raise PackageError("The MOGG has no readable Vorbis identification header")
    count = header[identification + 11]
    if not count:
        raise PackageError("The Vorbis stream has no audio channels")
    return count


def sample_stems(ogg, song, count, groups, ffmpeg, ffprobe, np):
    order = list(MIXER["VORBIS_INDEXES"].get(count, range(count)))
    length = MIXER["scalar"](song.metadata, "song_length")
    seconds = int(length) / 1000 if length.isdigit() else 0
    if seconds <= 0:
        probe = run_tool([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(ogg)])
        seconds = float(json.loads(probe)["format"]["duration"])
    covariance = np.zeros((count, count))
    peak = np.zeros(count)
    decoded = False
    stems = ()
    for fraction in (0.38, 0.62, 0.12, 0.82):
        data = run_tool([
            ffmpeg, "-nostdin", "-v", "error", "-xerror", "-ss", str(seconds * fraction),
            "-guess_layout_max", "0", "-c:a", "vorbis", "-i", str(ogg),
            "-t", "7", "-map", "0:a:0", "-f", "f32le", "pipe:1",
        ])
        if not data:
            continue
        samples = np.frombuffer(data, "<f4").reshape(-1, count)[::8, order].astype(np.float64)
        covariance += samples.T @ samples
        peak = np.maximum(peak, np.max(np.abs(samples), axis=0))
        decoded = True
        active = set(np.flatnonzero(peak > 0.0001))
        music = {name: channels & active for name, channels in groups.items() if channels & active}
        norm = np.sqrt(np.outer(covariance.diagonal(), covariance.diagonal()))
        similarity = np.divide(np.abs(covariance), norm, out=np.zeros_like(norm), where=norm > 0)
        independent = []
        for name, channels in music.items():
            if name == "backing":
                continue
            others = set().union(*(group for key, group in music.items() if key != name))
            if others and any(all(similarity[i, j] < 0.995 for j in others) for i in channels):
                independent.append(name)
        stems = tuple(sorted(independent))
        if len(stems) == len(groups) - ("backing" in groups):
            break
    if not decoded or not np.isfinite(peak).all():
        raise PackageError("No usable audio decoded from the sampled sections")
    return stems


def read_vorbis_source(files, song, *, scratch=None):
    """Locate the Ogg stream and read its identification header."""
    name = song.base + ".mogg"
    header = files.read(name, 8)
    version, offset = struct.unpack("<II", header)
    scratch = files.scratch if scratch is None else scratch
    ogg = scratch / "audio.ogg"
    if version == 10:
        if offset < 20:
            raise PackageError("Invalid unencrypted MOGG header")
        prefix = files.read(name, offset + 256)[offset:]
    else:
        if not files.onyx:
            raise PackageError("Onyx is required to inspect encrypted MOGG audio")
        encrypted = scratch / "audio.mogg"
        encrypted.write_bytes(files.read(name))
        MIXER["unwrap_mogg"](files.onyx, encrypted, ogg)
        with ogg.open("rb") as source:
            prefix = source.read(256)
    return name, ogg, offset if version == 10 else None, prefix


def inspect_audio_stems(files, song, vorbis, ffmpeg, ffprobe, np, *, verify_mix=False):
    name, ogg, offset, prefix = vorbis
    count = vorbis_channels(prefix)
    groups, _ = MIXER["channel_map"](song.audio_map, count)
    music = {key: channels for key, channels in groups.items() if key != "crowd" and channels}
    if len(music) < 2 and not verify_mix:
        return ()
    if offset is not None:
        ogg.write_bytes(files.read(name)[offset:])
    return sample_stems(ogg, song, count, music, ffmpeg, ffprobe, np)


def audio_stems(files, song, ffmpeg, ffprobe, np):
    vorbis = read_vorbis_source(files, song)
    return inspect_audio_stems(files, song, vorbis, ffmpeg, ffprobe, np)


def inspect_song(pair, onyx, ffmpeg, ffprobe, np, mido):
    package, song = pair
    official, source = source_info(song)
    result = Inspection(official, source)
    with TemporaryDirectory(prefix="con-compare-") as scratch:
        files = PackageFiles(package.path, onyx, Path(scratch))
        errors = (ValueError, OSError, EOFError, KeyError, struct.error, subprocess.SubprocessError, PackageError)
        try:
            result.parts, result.missing_difficulties = files.checked(lambda: inspect_chart(files, song, mido))
        except errors as exc:
            result.notes.append(f"MIDI: {error_text(exc)}")
        try:
            result.stems = files.checked(lambda: audio_stems(files, song, ffmpeg, ffprobe, np))
        except errors as exc:
            result.notes.append(f"Stems: {error_text(exc)}")
    return result


def compare_quality(first, second):
    """Return 1 for first, -1 for second, 0 for a tie, or None for missing evidence."""
    if first.missing_difficulties is None or second.missing_difficulties is None:
        return None, "Difficulty coverage could not be determined for both copies."
    if first.missing_difficulties != second.missing_difficulties:
        return (-1 if first.missing_difficulties else 1), "has all difficulties for its charted instruments."
    if first.stems is None or second.stems is None:
        return None, "Independent instrument audio could not be determined for both copies."
    if bool(first.stems) != bool(second.stems):
        return (1 if first.stems else -1), "has independent instrument audio."
    if first.parts is None or second.parts is None:
        return None, "Playable MIDI parts could not be determined for both copies."
    first_count, second_count = len(first.parts), len(second.parts)
    if first_count != second_count:
        high, low = max(first_count, second_count), min(first_count, second_count)
        return (1 if first_count > second_count else -1), f"has more playable parts ({high} versus {low})."
    if first.official is None or second.official is None:
        return None, "Official game provenance could not be determined for both copies."
    if first.official != second.official:
        source = first.source if first.official else second.source
        return (1 if first.official else -1), f"has an official game source ({source})."
    return 0, "Both copies tie on difficulty coverage, instrument stems, number of playable parts, and official game source. Keep the library copy."


def explain(new, old):
    preference, reason = compare_quality(new, old)
    if preference == 1:
        return "Replace", f"Incoming copy {reason}"
    if preference == -1:
        return "Keep", f"Library copy {reason}"
    if preference == 0:
        return "Keep", reason
    if (new.missing_difficulties is None or old.missing_difficulties is None
            or new.stems is None or old.stems is None or new.parts is None or old.parts is None):
        return "Review", reason
    if new.official is True:
        return "Review", "Incoming source is official and the library source could not be verified."
    return "Keep", "The audio and playable-part count are tied, and the incoming source has no verified advantage."


def make_inspector(explicit_onyx=None):
    """Find tools shared by the comparator CLI and the renamer."""
    try:
        import mido
        import numpy as np
    except ImportError as exc:
        raise PackageError(f"{exc}. Install dependencies with python -m pip install mido numpy.") from exc
    ffmpeg, ffprobe = (shutil.which(executable_default(tool)) for tool in ("FFMPEG", "FFPROBE"))
    if not ffmpeg or not ffprobe:
        raise PackageError("Install FFmpeg and place ffmpeg and ffprobe on PATH.")
    try:
        onyx = MIXER["find_onyx"](explicit_onyx)
    except PackageError:
        if explicit_onyx:
            raise
        onyx = None

    def inspect(pair):
        return inspect_song(pair, onyx, ffmpeg, ffprobe, np, mido)

    return onyx, inspect


def display_song(song):
    return f"{song.artist} - {song.title}" if song.artist else song.title


def same_song(first, second):
    return all(first.identity) and first.identity == second.identity


def libraries_for(song, packages):
    return [(package, candidate) for package in packages for candidate in package.songs
            if same_song(song, candidate)]


def read_paths(pool, paths, onyx):
    return {path: package for path, package in zip(paths, pool.map(lambda p: read_package(p, onyx), paths))
            if package is not None}


def package_paths(directory):
    with os.scandir(directory) as entries:
        return sorted((Path(entry.path) for entry in entries if entry.is_file()), key=package_name)


def compare(incoming_dir, library_dir, pool, onyx, inspect, log):
    incoming_paths = package_paths(incoming_dir)
    library_paths = package_paths(library_dir)
    names = defaultdict(list)
    for path in library_paths:
        names[package_name(path)].append(path)

    log(f"Reading {len(incoming_paths)} incoming files.")
    incoming = read_paths(pool, incoming_paths, onyx)
    named_paths = list(dict.fromkeys(
        path for p in incoming_paths if p in incoming for path in names[package_name(p)]
    ))
    log(f"Checking song metadata in {len(named_paths)} matching library filenames.")
    named = read_paths(pool, named_paths, onyx)
    decisions = []
    pairs = []
    unresolved = []
    counts = Counter(song.identity for package in incoming.values() for song in package.songs)
    for package in incoming.values():
        path = package.path
        if package.error:
            decisions.append(Decision("Review", path.name, "", "", f"Incoming package: {package.error}"))
            continue
        if len(package.songs) != 1:
            decisions.append(Decision("Review", path.name, "", "",
                                      f"Incoming package contains {len(package.songs)} songs."))
            continue
        song = package.songs[0]
        if counts[song.identity] > 1:
            decisions.append(Decision("Review", path.name, "", display_song(song),
                                      "More than one incoming package contains this song."))
            continue
        if not all(song.identity):
            decisions.append(Decision("Review", path.name, "", display_song(song),
                                      "Incoming song metadata lacks an artist or title."))
            continue
        candidates = [named[p] for p in names[package_name(path)] if p in named]
        matches = libraries_for(song, candidates)
        if not matches:
            unresolved.append((package, song, candidates))
        else:
            pairs.append((package, song, matches))

    if unresolved:
        other_paths = sorted(set(library_paths).difference(named_paths), key=package_name)
        log(f"Searching {len(other_paths)} other library files for {len(unresolved)} songs.")
        library = {**named, **read_paths(pool, other_paths, onyx)}
        unreadable = sum(bool(package.error) for package in library.values())
        for package, song, candidates in unresolved:
            matches = libraries_for(song, library.values())
            if matches:
                pairs.append((package, song, matches))
                continue
            if candidates:
                reason = "The library filename matches, but its song could not be confirmed as the same."
                details = " | ".join(p.error or ", ".join(map(display_song, p.songs)) for p in candidates)
                decisions.append(Decision("Review", package.path.name, ", ".join(p.path.name for p in candidates),
                                          display_song(song), reason, details=details))
            else:
                reason = "No matching song was found in the readable library packages."
                details = f"{unreadable} library packages could not be read." if unreadable else ""
                decisions.append(Decision("No match", package.path.name, "", display_song(song), reason,
                                          details=details))

    comparisons = []
    for package, song, matches in pairs:
        names_found = ", ".join(dict.fromkeys(old.path.name for old, _ in matches))
        if len(matches) > 1:
            decisions.append(Decision("Review", package.path.name, names_found, display_song(song),
                                      "Several library matches were found."))
        elif len(matches[0][0].songs) > 1:
            decisions.append(Decision("Review", package.path.name, names_found, display_song(song),
                                      "The matching library package also contains other songs."))
        else:
            comparisons.append(((package, song), matches[0]))

    log(f"Analyzing MIDI and independent audio for {len(comparisons)} pairs.")
    checks = pool.map(inspect, chain.from_iterable(comparisons))
    for index, ((package, song), (library, old_song)) in enumerate(comparisons, start=1):
        new, old = next(checks), next(checks)
        action, reason = explain(new, old)
        details = version_details(song, old_song)
        decisions.append(Decision(action, package.path.name, library.path.name, display_song(song),
                                  reason, new, old, details))
        if index % 10 == 0 or index == len(comparisons):
            log(f"Compared {index}/{len(comparisons)} pairs.")
    order = {"Replace": 0, "Review": 1, "Keep": 2, "No match": 3}
    return sorted(decisions, key=lambda row: (order[row.action], row.incoming.casefold()))


def version_details(new_song, old_song):
    details = []
    if new_song.title.casefold() != old_song.title.casefold():
        details.append(f"Library title: {old_song.title}")
    scalar = MIXER["scalar"]
    new_ms = scalar(new_song.metadata, "song_length")
    old_ms = scalar(old_song.metadata, "song_length")
    if new_ms.isdigit() and old_ms.isdigit() and abs(int(new_ms) - int(old_ms)) >= 6000:
        details.append(f"Metadata duration: incoming {int(new_ms) / 1000:.1f}s, library {int(old_ms) / 1000:.1f}s")
    return " | ".join(details)


def format_items(items, empty="None detected"):
    if items is None:
        return "Unverified"
    return ", ".join(sorted(items)) or empty


def details_for(row):
    details = [row.details] if row.details else []
    if row.new is not None and row.old is not None:
        if row.new.parts is not None and row.old.parts is not None:
            added = row.new.parts - row.old.parts
            lost = row.old.parts - row.new.parts
            if added:
                details.append(f"Incoming adds {format_items(added)}")
            if lost:
                details.append(f"Library has {format_items(lost)} that incoming lacks")
        details.extend(f"Incoming {note}" for note in row.new.notes)
        details.extend(f"Library {note}" for note in row.old.notes)
    return " | ".join(details)


def csv_row(row):
    values = [row.action, row.incoming, row.library, row.song, row.reason, details_for(row)]
    for item in (row.new, row.old):
        values.extend((item.source, format_items(item.stems), format_items(item.parts)) if item else ("", "", ""))
    # Prevent Excel and similar readers from evaluating filenames or metadata as formulas.
    return ["'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value for value in values]


def write_csv(path, decisions):
    with path.open("x", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(("Decision", "Incoming file", "Library file", "Song", "Reason", "Details",
                         "Incoming source", "Incoming stems", "Incoming playable parts",
                         "Library source", "Library stems", "Library playable parts"))
        writer.writerows(map(csv_row, decisions))


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog=f"{Path(sys.argv[0]).name} rank-duplicates",
        description=__doc__,
    )
    parser.add_argument("incoming", type=Path, help="folder containing candidate replacements")
    parser.add_argument("library", type=Path, help="folder containing current DLCs")
    parser.add_argument("--csv", type=Path, help="write a new CSV with decisions and evidence")
    parser.add_argument("--onyx", help="path to Onyx CLI, for encrypted audio and extraction fallback")
    parser.add_argument("--jobs", type=int, default=8, help="parallel file inspections (default: 8)")
    args = parser.parse_args(argv)
    if not args.incoming.is_dir() or not args.library.is_dir():
        parser.error("both input paths must be directories")
    if args.incoming.samefile(args.library):
        parser.error("incoming and library must be separate directories")
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    if args.csv is not None:
        destination = args.csv.resolve()
        if destination.exists():
            parser.error(f"report already exists: {destination}")
        if any(destination.is_relative_to(folder.resolve()) for folder in (args.incoming, args.library)):
            parser.error("save the CSV outside the DLC folders")
        if not destination.parent.is_dir():
            parser.error(f"report folder does not exist: {destination.parent}")

    try:
        onyx, inspect = make_inspector(args.onyx)
    except PackageError as exc:
        parser.exit(2, f"{exc}\n")

    def log(message):
        print(message, file=sys.stderr, flush=True)

    try:
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            decisions = compare(args.incoming.resolve(), args.library.resolve(), pool, onyx, inspect, log)
        if args.csv is not None:
            write_csv(args.csv, decisions)
    except OSError as exc:
        parser.exit(1, f"{exc}\n")

    for row in decisions:
        print(f"{row.action:8} {row.incoming} — {row.reason}")
        if row.library and row.library != row.incoming:
            print(f"         Library file: {row.library}")
        details = details_for(row)
        if details:
            print(f"         {details}")
    counts = Counter(row.action for row in decisions)
    print(f"\nCompared {len(decisions)} incoming packages")
    print(", ".join(f"{counts[action]} {action.lower()}" for action in ("Replace", "Keep", "Review", "No match")))
    if args.csv is not None:
        print(f"CSV report: {args.csv.resolve()}")


if __name__ == "__main__":
    main()
