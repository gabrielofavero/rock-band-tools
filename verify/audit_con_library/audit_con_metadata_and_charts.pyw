"""Audit Rock Band DLC metadata and charts and write the findings to a CSV."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import asdict, dataclass
from itertools import combinations
import os
from pathlib import Path
from queue import Empty, Queue
import re
import struct
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Thread

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from verify.compare_dlc_libraries import _rank_duplicate_cons as comparator
from shared.rock_band_difficulty import MIDI_PARTS, VOCAL_PITCHES, chart_findings, chart_signatures, parse_midi


SCALAR = comparator.MIXER["scalar"]
ERRORS = (comparator.PackageError, ValueError, OSError, EOFError, KeyError,
          struct.error, subprocess.SubprocessError)
FEATURING = r"(?:feat(?:uring)?|ft)(?:\.\s*|\s+)"
BRACKETED_GUEST = re.compile(rf"[\[(]\s*{FEATURING}([^\])]+)[\])]", re.I)
TRAILING_GUEST = re.compile(rf"(?<!\w){FEATURING}([^\[(]+)", re.I)
EDITION_SUFFIX = re.compile(
    r"(?:\(([^()]+)\)|\[([^\[\]]+)\]|\s[-–—]\s((?:(?!\s[-–—]\s)[^()\[\]])+))\s*$"
)
EDITION_WORD = re.compile(
    r"\b(?:live|acoustic|demo|remix|edit|version|remaster(?:ed)?|cover|instrumental|"
    r"re[- ]?record(?:ed|ing)|unplugged|karaoke|pedal|2x|rb[1-4])\b", re.I,
)
NUMBERED_SECTION = re.compile(
    r"\b(?:act|part|pt\.?|chapter|volume|vol\.?|disc|side|movement|episode|no\.?)"
    r"\s+([ivxlcdm]+|\d+)\b", re.I,
)
FILENAME_SEPARATOR = re.compile(r"\s+[-–—]\s*|\s*[-–—]\s+")
FILENAME_COPY = re.compile(r" \((?:[2-9]|[1-9]\d+)\)$")
PKG_MAGIC = b"\x7fPKG"
TRACK_FIELDS = ("file", "song_key", "artist", "title", "song_id", "source")
CSV_FIELDS = ("issue", *TRACK_FIELDS, "field", "preferred_artist", "match_basis",
              *("related_" + field for field in TRACK_FIELDS), "details",
              "instrument", "difficulty", "matching_difficulty")


@dataclass(frozen=True)
class Track:
    file: str
    song_key: str = ""
    artist: str = ""
    title: str = ""
    song_id: str = ""
    source: str = ""


@dataclass(frozen=True)
class Match:
    track: Track
    title: str
    base_title: str
    guests: frozenset[str]
    editions: tuple[str, ...]
    numbers: tuple[str, ...]
    basis: str


def artist_key(artist):
    return comparator.canonical(artist.replace("&", " and ").replace("+", " plus "))


def split_credit(text):
    guests = set()

    def collect(match):
        guest = artist_key(match[1])
        if guest:
            guests.add(guest)
        return " "

    base = TRAILING_GUEST.sub(collect, BRACKETED_GUEST.sub(collect, text))
    return base.strip(" \t-–—"), guests


def missing(value, placeholders=()):
    return value.strip().casefold() in ("", *placeholders)


ARTIST_PLACEHOLDERS = ("unknown artist", "unknown", "n/a", "none", "-")


def required_fields(song, track):
    legacy_id = (SCALAR(song.metadata, "format") in ("", "2", "3")
                 and re.fullmatch(r"[1-9][0-9]*", SCALAR(song.metadata, "context")))
    return {
        "name": missing(track.title),
        "artist": missing(track.artist, ARTIST_PLACEHOLDERS),
        "album_name": missing(SCALAR(song.metadata, "album_name"), ("unknown album", "unknown", "n/a", "-")),
        "genre": missing(SCALAR(song.metadata, "genre"), ("unknown", "n/a", "-")),
        "year_released": missing(SCALAR(song.metadata, "year_released"), ("0", "0000", "unknown", "n/a", "-")),
        "song_id": not legacy_id and missing(track.song_id, ("0", "n/a", "-")),
        "game_origin": missing(track.source, ("unknown", "n/a", "-")),
        "song.name": missing(song.base),
    }


def filename_parts(path):
    path = Path(path)
    name = path.stem if path.suffix.casefold() in comparator.PACKAGE_SUFFIXES | {".pkg"} else path.name
    parts = FILENAME_SEPARATOR.split(name, maxsplit=1)
    if len(parts) == 2:
        artist, title = parts
        return artist.strip(), FILENAME_COPY.sub("", title).strip()
    return "", ""


def split_editions(title):
    editions = []
    while suffix := EDITION_SUFFIX.search(title):
        label = next(group for group in suffix.groups() if group is not None)
        base = title[:suffix.start()].rstrip()
        if not (EDITION_WORD.search(label) and comparator.canonical(base)) or NUMBERED_SECTION.search(label):
            break
        editions.append(comparator.canonical(label))
        title = base
    return comparator.canonical(title), tuple(editions)


def duplicate_key(track, *, use_filename):
    artist, title = track.artist, track.title
    basis = "songs.dta"
    if missing(artist, ARTIST_PLACEHOLDERS) or missing(title):
        if not use_filename:
            return None
        file_artist, file_title = filename_parts(track.file)
        artist = file_artist if missing(artist, ARTIST_PLACEHOLDERS) else artist
        title = file_title if missing(title) else title
        basis = "filename"
    artist, artist_guests = split_credit(artist)
    title, title_guests = split_credit(title)
    artist = artist_key(artist)
    normalized = comparator.canonical(title)
    if not artist or not normalized:
        return None

    base_title, editions = split_editions(title)
    numbers = tuple(re.findall(r"\d+", normalized) + NUMBERED_SECTION.findall(title.casefold()))
    return artist, Match(track, normalized, base_title, frozenset(artist_guests | title_guests),
                         editions, numbers, basis)


def one_edit_apart(first, second):
    if len(first) > len(second):
        first, second = second, first
    if len(first) == len(second):
        changed = [index for index, (a, b) in enumerate(zip(first, second)) if a != b]
        if len(changed) == 1:
            return True
        if len(changed) == 2:
            start, end = changed
            return end == start + 1 and first[start:end + 1] == second[start:end + 1][::-1]
    if len(second) == len(first) + 1:
        index = next((i for i, (a, b) in enumerate(zip(first, second)) if a != b), len(first))
        return first[index:] == second[index + 1:]
    return False


def duplicate_reason(first, second):
    if first.guests and second.guests and first.guests != second.guests:
        return ""
    if first.title == second.title:
        reason = "Same artist and title after normalizing punctuation, spacing, case and feature credits."
    elif first.base_title == second.base_title and (first.editions or second.editions):
        reason = "Same artist and base title after excluding version suffixes. Review the editions."
    elif (first.editions == second.editions and min(len(first.title), len(second.title)) >= 10
          and first.numbers == second.numbers
          and one_edit_apart(first.title, second.title)):
        reason = "Same artist and titles differ by one edit after normalization."
    else:
        return ""
    if bool(first.guests) != bool(second.guests):
        reason += " Only one entry includes a featured-artist credit."
    return reason


def finding(issue, track, **extra):
    return {"issue": issue, **asdict(track), **extra}


def artist_findings(groups):
    for tracks in groups.values():
        names = {name for _, name, _ in tracks}
        if len(names) < 2:
            continue
        official = {name for _, name, source in tracks if source}
        preferred = next(iter(official)) if len(official) == 1 else ""
        details = "Spellings: " + ", ".join(repr(name) for name in sorted(names, key=lambda name: (name.casefold(), name)))
        if preferred:
            sources = ", ".join(sorted({source for _, name, source in tracks if source and name == preferred}))
            details += f". Release evidence for the suggested spelling: {sources}."
        elif official:
            details += ". Release sources use several spellings."
        for track, _, _ in tracks:
            yield finding("artist_spelling", track, field="artist", preferred_artist=preferred, details=details)


def duplicate_findings(groups):
    for matches in groups.values():
        for first, second in combinations(matches, 2):
            reason = duplicate_reason(first, second)
            if reason:
                related = {"related_" + field: value for field, value in asdict(second.track).items()}
                basis = f"{first.basis} / {second.basis}"
                yield finding("possible_duplicate", first.track, match_basis=basis, details=reason, **related)


def inspect_package(path, scratch, onyx, mido, *, strict_tool_errors=False):
    try:
        with path.open("rb") as package:
            magic = package.read(4)
        if magic not in comparator.stfs.MAGICS:
            if magic == PKG_MAGIC or path.suffix.casefold() == ".pkg":
                return [], "unsupported_package", "PS3 PKG metadata requires a separate reader."
            if path.suffix.casefold() in comparator.PACKAGE_SUFFIXES:
                return [], "unreadable_package", "File does not have an Xbox 360 STFS header."
            return None, "", ""

        if onyx is None:
            files = comparator.PackageFiles(path, None, scratch)
            return inspect_songs(files, mido, strict_tool_errors=strict_tool_errors), "", ""
        with TemporaryDirectory(dir=scratch) as retry:
            files = comparator.PackageFiles(path, onyx, Path(retry))
            return inspect_songs(files, mido, strict_tool_errors=strict_tool_errors), "", ""
    except ERRORS as exc:
        return [], "unreadable_package", comparator.error_text(exc)


def inspect_songs(files, mido, *, strict_tool_errors=False):
    songs = files.checked(lambda: comparator.read_songs(files, allow_incomplete=True))
    inspected = []
    for song in songs:
        findings = []
        if mido is not None:
            try:
                if not song.base:
                    raise ValueError("No internal song path in songs.dta.")
                midi = files.checked(lambda: parse_midi(files.read(song.base + ".mid"), mido))
                findings = list(song_chart_findings(midi))
            except ERRORS as exc:
                if strict_tool_errors and isinstance(exc, (PermissionError, subprocess.SubprocessError)):
                    raise
                findings = [{"issue": "unreadable_chart", "details": comparator.error_text(exc)}]
        inspected.append((song, findings))
    return inspected


def song_chart_findings(midi):
    charts, articulation = chart_signatures(midi)
    instruments = {instrument.split(" (", 1)[0] for instrument, tiers in charts.items() if any(tiers)}
    for track in midi.tracks:
        part = MIDI_PARTS.get(track.name.upper())
        if part is not None and part[2] is VOCAL_PITCHES and any(
            msg.type == "note_on" and msg.velocity and msg.note in VOCAL_PITCHES for msg in track
        ):
            instruments.add("Vocals")
            break
    if not instruments:
        yield {"issue": "no_playable_chart", "details": "No instrument has playable notes."}
    elif len(instruments) == 1:
        yield {"issue": "single_instrument_chart", "instrument": next(iter(instruments)),
               "details": "Only one instrument has playable notes."}
    yield from chart_findings(charts, articulation)


def audit(folder, progress=None, *, metadata_only=False):
    mido = None
    if not metadata_only:
        try:
            import mido
        except ImportError as exc:
            raise ValueError("Install mido for chart checks with python -m pip install mido.") from exc

    artists = defaultdict(list)
    matches = defaultdict(list)
    results = []
    packages = tracks = 0

    def scan_error(exc):
        path = Path(exc.filename) if exc.filename else folder
        results.append(finding("scan_error", Track(str(path.relative_to(folder))), details=str(exc)))

    paths = []
    for directory, subdirs, filenames in os.walk(folder, onerror=scan_error):
        subdirs[:] = sorted(name for name in subdirs if not name.startswith(".") and name.casefold() != "bkp")
        paths.extend(Path(directory, name) for name in sorted(filenames, key=str.casefold) if not name.startswith("."))

    try:
        onyx = comparator.MIXER["find_onyx"](None)
    except comparator.PackageError:
        onyx = None

    with TemporaryDirectory(prefix="con-dlc-audit-") as scratch, ThreadPoolExecutor(max_workers=8) as pool:
        inspected = pool.map(lambda path: inspect_package(path, Path(scratch), onyx, mido), paths)
        for done, (path, (songs, issue, detail)) in enumerate(zip(paths, inspected), 1):
            if progress and (done % 25 == 0 or done == len(paths)):
                progress(done, len(paths))
            if songs is None:
                continue
            packages += 1
            tracks += len(songs)
            file = path.relative_to(folder).as_posix()
            candidates = []
            if issue:
                track = Track(file)
                results.append(finding(issue, track, details=detail))
                candidates.append(track)
            for song, chart_rows in songs:
                track = Track(file, song.key, song.artist, song.title, SCALAR(song.metadata, "song_id"), song.source)
                results.extend(finding(track=track, **row) for row in chart_rows)
                gaps = required_fields(song, track)
                for field, absent in gaps.items():
                    if absent:
                        results.append(finding("missing_metadata", track, field=field, details="Blank or unset in songs.dta."))
                if not gaps["artist"]:
                    name, guests = split_credit(track.artist)
                    key = artist_key(name)
                    if key:
                        official, source = comparator.source_info(song)
                        # Keep artist credit spellings intact when there is no featured artist.
                        name = name if guests else track.artist
                        artists[key].append((track, name, source if official else ""))
                candidates.append(track)
            for track in candidates:
                match = duplicate_key(track, use_filename=len(candidates) == 1)
                if match:
                    artist, song_match = match
                    matches[artist].append(song_match)

    results.extend(artist_findings(artists))
    results.extend(duplicate_findings(matches))
    return results, packages, tracks


def write_csv(path, results):
    if path.suffix.casefold() != ".csv":
        raise ValueError("Choose a report path ending in .csv.")
    if path.is_file():
        with path.open("rb") as existing:
            if existing.read(4) in (*comparator.stfs.MAGICS, PKG_MAGIC):
                raise ValueError("The report path points to a DLC package.")

    temporary = None
    try:
        with NamedTemporaryFile(mode="w", newline="", encoding="utf-8-sig", dir=path.parent,
                                suffix=".tmp", delete=False) as output:
            temporary = Path(output.name)
            writer = csv.DictWriter(output, fieldnames=CSV_FIELDS)
            writer.writeheader()
            for result in results:
                writer.writerow({key: "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value
                                 for key, value in result.items()})
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def summary(output, results, packages, tracks):
    counts = Counter(row["issue"].replace("_", " ") for row in results)
    breakdown = "\n".join(f"{label.capitalize()}: {count:,}" for label, count in sorted(counts.items()))
    return (f"Scanned {packages:,} packages and read {tracks:,} song entries.\n"
            f"Found {len(results):,} issues.\n{breakdown}\n\nReport saved to {output}")


def gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.withdraw()
    root.title("CON DLC Auditor")
    folder = filedialog.askdirectory(parent=root, title="Select a Rock Band DLC folder", mustexist=True)
    if not folder:
        root.destroy()
        return 0
    destination = filedialog.asksaveasfilename(
        parent=root, title="Save DLC audit report", initialdir=folder, initialfile="audit_dlcs.csv",
        defaultextension=".csv", filetypes=[("CSV reports", "*.csv")],
    )
    if not destination:
        root.destroy()
        return 0

    output = Path(destination)
    events = Queue()
    status = ttk.Label(root, text="Finding DLC files…", padding=16)
    status.pack()

    def run():
        try:
            report = audit(Path(folder), lambda done, total: events.put(("progress", (done, total))))
            events.put(("report", report))
        except Exception as exc:
            events.put(("error", str(exc)))

    def poll():
        try:
            while True:
                event, value = events.get_nowait()
                if event == "progress":
                    done, total = value
                    status.configure(text=f"Checked {done:,} of {total:,} files…")
                    continue
                if event == "report":
                    try:
                        write_csv(output, value[0])
                        messagebox.showinfo(root.title(), summary(output, *value), parent=root)
                    except (OSError, ValueError) as exc:
                        messagebox.showerror(root.title(), str(exc), parent=root)
                else:
                    messagebox.showerror(root.title(), value, parent=root)
                root.destroy()
                return
        except Empty:
            root.after(100, poll)

    root.deiconify()
    root.resizable(False, False)
    Thread(target=run, daemon=True).start()
    root.after(100, poll)
    root.mainloop()
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, help="DLC folder to audit without a folder picker")
    parser.add_argument("--output", type=Path, help="CSV destination (default: audit_dlcs.csv in the DLC folder)")
    parser.add_argument("--metadata-only", action="store_true", help="skip MIDI chart checks")
    args = parser.parse_args()
    if args.dir is None:
        if args.output is not None:
            parser.error("--output requires --dir")
        if args.metadata_only:
            parser.error("--metadata-only requires --dir")
        return gui()
    if not args.dir.is_dir():
        parser.error(f"DLC folder does not exist: {args.dir}")
    output = args.output or args.dir / "audit_dlcs.csv"
    try:
        report = audit(args.dir, metadata_only=args.metadata_only)
        write_csv(output, report[0])
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(summary(output, *report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
