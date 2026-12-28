#!/usr/bin/env python3
"""validate_downloaded_dlc_against_playlists.py - audit a folder of downloaded Rock Band packages.

Every package in the target folder is opened, its ``songs.dta`` is read, and the
song is checked against three questions:

1. **Is it on the playlists?**  The song must match a row of the Spotify CSV
   exports in ``playlists/`` (using the exact same matching rules the search
   script uses to accept a hit).
2. **Do we already own it?**  The song is compared against the file names in
   your existing library folder (``downloads_dir`` in ``config.json``).
3. **Does it have every instrument?**  Guitar, bass, drums and vocals must all
   be charted inside the package (``rank`` table, falling back to ``tracks``).

Packages that fail are reported; with ``--move`` they are moved into
``<target>/_invalid/<reason>/`` and a CSV report is written alongside, so a bad
download can never silently end up in the library.

Usage
-----
    # Report only
    python validate_downloaded_dlc_against_playlists.py --dir "D:\\Downloads\\New RB DLC"

    # Move the failures into <dir>/_invalid/<reason>/
    python validate_downloaded_dlc_against_playlists.py --dir "D:\\Downloads\\New RB DLC" --move
"""

from __future__ import annotations

import argparse
import csv
import importlib.machinery
import importlib.util
import json
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]

# Which DTA ``rank`` / ``tracks`` keys count for each required instrument.
INSTRUMENT_ALIASES: dict[str, tuple[str, ...]] = {
    "guitar": ("guitar",),
    "bass": ("bass",),
    "drums": ("drum", "drums"),
    "vocals": ("vocals", "vocal"),
}

# What to do with a failing package, first match wins.
REASON_ORDER = ("unreadable", "already_owned", "not_on_playlists", "incomplete_instruments")
REASON_LABELS = {
    "unreadable": "not a readable song package (no STFS/PKG header or no songs.dta)",
    "already_owned": "already in your existing library",
    "not_on_playlists": "not found in any playlist CSV",
    "incomplete_instruments": "missing one or more required instruments",
}


# ---------------------------------------------------------------------------
# Module loading (reuse the other tools instead of copying their logic)
# ---------------------------------------------------------------------------
def _load_module(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    # dataclasses (used by the search script) looks the module up in
    # sys.modules, so register it before executing.
    sys.modules[name] = module
    loader.exec_module(module)
    return module


def load_rv():
    """The search script (normalisation + matching rules)."""
    return _load_module("search_rhythmverse", SCRIPT_DIR / "find_rhythmverse_charts.py")


def load_rbrename():
    """The renamer (STFS / PS3 PKG readers)."""
    return _load_module("rename_rb_files", REPO_ROOT / "library" / "rename_dlc_by_artist_and_title" / "rename_dlc_by_artist_and_title.pyw")


# ---------------------------------------------------------------------------
# Package metadata
# ---------------------------------------------------------------------------
def _block_after(text: str, key: str) -> str:
    """Return the parenthesised block that follows ``key`` (balanced parens).

    Two DTA dialects exist: RB3-style custom packages quote everything
    (``('rank' ('drum' 151))``) while the official RB1/RB2-era packages do not
    (``(rank (drum 286))``), so the quotes are optional here.
    """
    match = re.search(r"\(\s*'?" + re.escape(key) + r"'?\s*[\(\r\n]", text)
    if not match:
        return ""
    open_index = text.index("(", match.start())
    depth = 0
    for index in range(open_index, len(text)):
        char = text[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return text[open_index:index + 1]
    return text[open_index:]


def _dta_string(text: str, key: str) -> str:
    match = re.search(r"\(\s*'?" + re.escape(key) + r"'?\s+\"([^\"]*)\"", text)
    return match.group(1).strip() if match else ""


def _dta_int(text: str, key: str) -> int | None:
    match = re.search(r"\(\s*'?" + re.escape(key) + r"'?\s+(-?\d+)\s*\)", text)
    return int(match.group(1)) if match else None


@dataclass
class Package:
    """Everything the validator knows about one downloaded file."""

    path: Path
    kind: str = "unknown"                      # stfs | pkg | unknown
    artist: str = ""
    title: str = ""
    ranks: dict[str, int] = field(default_factory=dict)
    tracks: list[str] = field(default_factory=list)
    vocal_parts: int | None = None
    has_mid: bool = False
    has_mogg: bool = False
    error: str = ""

    @property
    def label(self) -> str:
        if self.artist and self.title:
            return f"{self.artist} - {self.title}"
        return self.artist or self.title or self.path.name

    def instrument_available(self, instrument: str) -> bool:
        """Is ``instrument`` charted in this package?"""
        keys = INSTRUMENT_ALIASES[instrument]
        ranked = [self.ranks[key] for key in keys if key in self.ranks]
        if ranked:
            return any(value > 0 for value in ranked)
        return any(key in self.tracks for key in keys)

    def parts_report(self, required: list[str]) -> dict[str, bool]:
        parts = {name: self.instrument_available(name) for name in required}
        # vocal_parts == 0 means the package declares no vocal chart at all.
        if "vocals" in parts and parts["vocals"] and self.vocal_parts == 0:
            parts["vocals"] = False
        return parts

    def missing_parts(self, required: list[str]) -> list[str]:
        return [name for name, ok in self.parts_report(required).items() if not ok]

    def parts_string(self, required: list[str]) -> str:
        return " ".join(
            f"{name[:1].upper()}{'+' if ok else '-'}"
            for name, ok in self.parts_report(required).items()
        )


def parse_dta(text: str) -> dict:
    """Pull the interesting bits out of a Rock Band ``songs.dta``.

    Works with both dialects: quoted RB3 keys (``('drum' 151)``) and unquoted
    official RB1/RB2-era keys (``(drum 286)``).
    """
    ranks = {}
    for key, value in re.findall(
        r"\(\s*'?([a-z_]+)'?\s+(-?\d+)\s*\)", _block_after(text, "rank")
    ):
        ranks[key] = int(value)
    tracks = [
        key
        for key in re.findall(r"\(\s*'?([a-z_]+)'?\s*\(", _block_after(text, "tracks"))
        if key != "tracks"
    ]
    return {
        "artist": _dta_string(text, "artist"),
        "title": _dta_string(text, "name"),
        "ranks": ranks,
        "tracks": tracks,
        "vocal_parts": _dta_int(text, "vocal_parts"),
    }


def read_package(rbrename, path: Path) -> Package:
    """Open one downloaded file and read its song metadata."""
    package = Package(path=path)
    try:
        with path.open("rb") as handle:
            magic = handle.read(4)
    except OSError as exc:
        package.error = f"cannot read file: {exc}"
        return package

    if magic in rbrename.MAGICS:
        package.kind = "stfs"
    elif magic == rbrename.PKG_MAGIC:
        package.kind = "pkg"
    else:
        package.error = f"unrecognised header {magic!r} (not a CON/LIVE/PIRS/PKG)"
        return package

    try:
        if package.kind == "stfs":
            entries, start, offset = rbrename._list_entries(str(path))
            names = [entry["name"] for entry in entries]
            package.has_mid = any(name.lower().endswith(".mid") for name in names)
            package.has_mogg = any(name.lower().endswith(".mogg") for name in names)
            for entry in entries:
                if entry["name"].lower() != "songs.dta":
                    continue
                raw = rbrename._read_entry_bytes(str(path), entry, start, offset)
                text = rbrename._decode_text(raw)
                break
            else:
                package.error = "no songs.dta inside the package"
                return package
        else:
            header = rbrename._read_pkg_header(str(path))
            if header is None:
                package.error = "unreadable PS3 PKG header"
                return package
            entries = rbrename._pkg_list_entries(str(path), header)
            names = [entry["name"] for entry in entries]
            package.has_mid = any(name.lower().endswith(".mid") for name in names)
            package.has_mogg = any(name.lower().endswith(".mogg") for name in names)
            for entry in entries:
                if not entry["name"].lower().endswith("songs.dta"):
                    continue
                with path.open("rb") as handle:
                    raw = rbrename._pkg_crypt_slice(
                        handle, header["qa_digest"], header["data_off"],
                        entry["foff"], entry["size"],
                    )
                text = rbrename._decode_text(raw)
                break
            else:
                package.error = "no songs.dta inside the package"
                return package
    except Exception as exc:  # noqa: BLE001 - a broken file must not stop the run
        package.error = f"{type(exc).__name__}: {exc}"
        return package

    info = parse_dta(text)
    package.artist = info["artist"]
    package.title = info["title"]
    package.ranks = info["ranks"]
    package.tracks = info["tracks"]
    package.vocal_parts = info["vocal_parts"]

    if not package.title:
        # Fall back to the file name, which the downloader/re-namer produced.
        package.title = path.name
    return package


# ---------------------------------------------------------------------------
# Playlist / library matching
# ---------------------------------------------------------------------------
def load_playlist_rows(rv, playlists_dir: Path) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    for csv_path in sorted(playlists_dir.glob("*.csv")):
        for name, artist in rv.read_playlist_csv(csv_path):
            rows.append((name, artist, csv_path.name))
    return rows


def build_songs(rv, rows):
    """Turn CSV rows into ``Song`` objects, using the searcher's own builder.

    Reusing ``build_pool`` keeps the validator in lock-step with the rules the
    search itself applies (title variants, normalisation, artists).
    """
    songs, _duplicates, _skipped, _owned = rv.build_pool(rows, [])
    return songs


def as_search_result(rv, package: Package):
    """Wrap a package as the ``SearchResult`` the matcher expects."""
    title = package.title
    artist = package.artist
    return rv.SearchResult(
        title=title,
        artist=artist,
        url="",
        gameformat=None,
        norm_title=rv.normalize(title),
        result_tokens=rv.tokens(title),
        loose_artist=rv.loose_key(artist),
        artist_tokens=rv.tokens(artist),
    )


def match_songs(rv, package: Package, songs) -> list:
    """Every playlist song this package satisfies (same rules as the search).

    Loose matches are included - the searcher accepts a hit that only adds
    version words unless ``allow_loose_title_matching`` is turned off - and they
    are reported separately so they can be double-checked.
    """
    result = as_search_result(rv, package)
    return [song for song in songs if rv.titles_match(song, result, loose=True)]


def load_owned(rv, owned_dir: Path) -> tuple[list, list[str]]:
    """Read the existing library (``Artist - Song`` file names) — same reader as
    the search script uses to decide what you already own."""
    return rv.load_owned_songs(
        {"__base_dir": SCRIPT_DIR, "downloads_dir": str(owned_dir)}
    )


def owned_match(rv, package: Package, owned) -> str:
    """Name of the library file that already holds this song ("" when none).

    Mirrors the searcher's ``already_owned`` rule, so a file whose name has no
    ``Artist - `` prefix still counts.
    """
    loose_name = rv.loose_key(package.title)
    loose_artist = rv.loose_key(package.artist)
    if not loose_name:
        return ""
    for item in owned:
        if item.loose_name != loose_name:
            continue
        if (
            not item.loose_artist
            or item.loose_artist == loose_artist
            or item.loose_artist in loose_artist
            or loose_artist in item.loose_artist
        ):
            return Path(item.path).name
    return ""


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------
@dataclass
class Verdict:
    package: Package
    parts: dict[str, bool]
    missing: list[str]
    playlist_match: str
    owned_file: str
    reasons: list[str]
    same_title: str = ""
    same_artist: str = ""
    near_miss: list[str] = field(default_factory=list)
    exact_title: bool = True

    @property
    def ok(self) -> bool:
        return not self.reasons

    @property
    def primary_reason(self) -> str:
        for reason in REASON_ORDER:
            if reason in self.reasons:
                return reason
        return ""


def build_playlist_index(rv, songs):
    """Pre-computed loose keys, so the nearest-match lookup stays fast."""
    return [
        (song, rv.loose_key(song.name), tuple(song.artists_loose)) for song in songs
    ]


def explain_miss(rv, package: Package, index) -> tuple[list[str], str, str]:
    """Explain a miss.

    Returns ``(near_miss, same_title, same_artist)``:

    * ``near_miss`` - playlist rows by the same artist whose title is a prefix of
      this title or the other way round. Those are the rows the *old* loose title
      rule would have matched, which is exactly how "Saturday" got downloaded for
      "Saturday Night's Alright For Fighting".
    * ``same_title`` - a playlist row with this exact title under another artist.
    * ``same_artist`` - any other playlist row by this artist.
    """
    title_key = rv.loose_key(package.title)
    artist_key = rv.loose_key(package.artist)
    variants = rv.title_variants(package.title) or (rv.tokens(package.title),)
    near_miss: list[str] = []
    same_title = same_artist = ""
    for song, song_title_key, artist_keys in index:
        if not same_title and title_key and song_title_key == title_key:
            same_title = f"{song.artist} - {song.name}"
        if artist_key and artist_key in artist_keys:
            if not same_artist:
                same_artist = f"{song.artist} - {song.name}"
            song_tokens = song.tokens or rv.tokens(song.name)
            for variant in variants:
                if not variant or not song_tokens:
                    continue
                shorter, longer = sorted((variant, song_tokens), key=len)
                if longer[: len(shorter)] == shorter and len(shorter) >= 1:
                    label = f"{song.artist} - {song.name}"
                    if label not in near_miss:
                        near_miss.append(label)
                    break
    return near_miss[:5], same_title, same_artist


def unique_destination(directory: Path, filename: str) -> Path:
    target = directory / filename
    if not target.exists():
        return target
    stem, suffix = Path(filename).stem, Path(filename).suffix
    counter = 2
    while True:
        candidate = directory / f"{stem} ({counter}){suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def iter_packages(target: Path, skip: set[str]) -> list[Path]:
    """Top-level files that could be song packages, minus our own bookkeeping."""
    return sorted(
        path for path in target.iterdir()
        if path.is_file() and path.name not in skip and not path.name.startswith("_")
    )


def run(args: argparse.Namespace) -> int:
    rv = load_rv()
    rbrename = load_rbrename()

    target = Path(args.dir).expanduser().resolve()
    if not target.is_dir():
        raise SystemExit(f"Target folder not found: {target}")

    config_path = SCRIPT_DIR / "config.json"
    config = rv.DEFAULT_CONFIG | {"__base_dir": SCRIPT_DIR}
    if config_path.is_file():
        config.update(json.loads(config_path.read_text(encoding="utf-8-sig")))

    playlists_dir = Path(args.playlists_dir or config.get("playlists_dir") or "playlists")
    if not playlists_dir.is_absolute():
        playlists_dir = (SCRIPT_DIR / playlists_dir).resolve()
    owned_dir = Path(args.owned or config.get("downloads_dir") or "").expanduser()
    required = [part.strip() for part in args.instruments.split(",") if part.strip()]
    for instrument in required:
        if instrument not in INSTRUMENT_ALIASES:
            raise SystemExit(
                f"Unknown instrument {instrument!r}; "
                f"expected one of {', '.join(INSTRUMENT_ALIASES)}"
            )
    min_instruments = args.min_instruments or len(required)
    if not 1 <= min_instruments <= len(required):
        raise SystemExit(
            f"--min-instruments must be between 1 and {len(required)} "
            f"(the number of instruments in --instruments)"
        )

    rows = load_playlist_rows(rv, playlists_dir)
    owned, warnings = load_owned(rv, owned_dir)
    for warning in warnings:
        print(f"! {warning}")
    playlist_songs = build_songs(rv, rows)
    distinct = {(song.norm_artist, song.norm_name) for song in playlist_songs}

    print(f"Playlists      : {playlists_dir} ({len(rows)} rows, {len(distinct)} distinct songs)")
    print(f"Existing library: {owned_dir} ({len(owned)} files)")
    print(f"Instruments    : {', '.join(required)}"
          + (f" (at least {min_instruments} required)"
             if min_instruments < len(required) else " (all required)"))
    print(f"Target folder  : {target}")
    print()

    files = iter_packages(target, {args.report_name})
    playlist_index = build_playlist_index(rv, playlist_songs)
    verdicts: list[Verdict] = []
    for position, path in enumerate(files, start=1):
        package = read_package(rbrename, path)
        parts = package.parts_report(required)
        missing = [name for name, ok in parts.items() if not ok]
        present = len(required) - len(missing)
        reasons: list[str] = []
        if package.error or package.kind == "unknown":
            reasons.append("unreadable")
        matches = match_songs(rv, package, playlist_songs) if not package.error else []
        playlist_match = f"{matches[0].artist} - {matches[0].name} ({matches[0].sources[0]})" if matches else ""
        # "exact" = the titles are the same words; "loose" = the hit only added
        # version words, so the chart may be a different take on the song.
        result = as_search_result(rv, package)
        exact_title = any(
            rv.title_match_kind(song, result) == "exact" for song in matches
        )
        same_title = same_artist = ""
        near_miss: list[str] = []
        if not package.error and not matches:
            reasons.append("not_on_playlists")
            near_miss, same_title, same_artist = explain_miss(rv, package, playlist_index)
        owned_file = owned_match(rv, package, owned) if not package.error else ""
        if owned_file:
            reasons.append("already_owned")
        if not package.error and present < min_instruments:
            reasons.append("incomplete_instruments")
        verdicts.append(
            Verdict(
                package=package,
                parts=parts,
                missing=missing,
                playlist_match=playlist_match,
                owned_file=owned_file,
                reasons=reasons,
                same_title=same_title,
                same_artist=same_artist,
                near_miss=near_miss,
                exact_title=exact_title,
            )
        )
        if args.verbose:
            status = "ok  " if not reasons else "BAD "
            print(f"[{position:>4}/{len(files)}] {status}{package.parts_string(required)} "
                  f"{package.label}"
                  + (f"  <-- {', '.join(reasons)}" if reasons else ""))
    print()

    bad = [verdict for verdict in verdicts if not verdict.ok]
    print("=" * 78)
    print(f"Checked {len(verdicts)} package(s): {len(verdicts) - len(bad)} valid, {len(bad)} invalid")
    print("=" * 78)

    for reason in REASON_ORDER:
        group = [verdict for verdict in verdicts if reason in verdict.reasons]
        if not group:
            continue
        label = REASON_LABELS[reason]
        if reason == "incomplete_instruments" and min_instruments < len(required):
            label = f"fewer than {min_instruments} of {', '.join(required)}"
        print(f"\n{reason} ({len(group)}) - {label}")
        for verdict in group:
            extra = []
            if verdict.package.error:
                extra.append(verdict.package.error)
            if reason != "already_owned" and verdict.owned_file:
                extra.append(f"owned: {verdict.owned_file}")
            if reason != "not_on_playlists" and verdict.playlist_match:
                extra.append(f"playlist: {verdict.playlist_match}")
            if reason != "incomplete_instruments" and verdict.missing:
                extra.append(f"missing: {', '.join(verdict.missing)}")
            if reason == "incomplete_instruments":
                extra.append(f"has {len(required) - len(verdict.missing)}/{len(required)} instruments")
            if verdict.near_miss:
                extra.append("maybe: " + " | ".join(verdict.near_miss))
            elif verdict.same_title:
                extra.append(f"title exists as: {verdict.same_title}")
            elif verdict.same_artist:
                extra.append(f"artist is on the playlist: {verdict.same_artist}")
            suffix = f"  [{'; '.join(extra)}]" if extra else ""
            print(f"  {verdict.package.parts_string(required)}  {verdict.package.label}{suffix}")

    loose = [
        verdict for verdict in verdicts
        if verdict.ok and not verdict.exact_title
    ]
    if loose:
        print(f"\nloose matches ({len(loose)}) - accepted, but the package title only "
              f"matches the playlist title after adding version words (double-check these):")
        for verdict in loose:
            print(f"  {verdict.package.parts_string(required)}  {verdict.package.label}"
                  f"  [playlist: {verdict.playlist_match}]")

    report_path = target / (args.report_name)
    with report_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "file", "size", "kind", "artist", "title", "parts", "missing_parts",
            "reasons", "playlist_match", "owned_file", "same_title", "same_artist",
            "near_miss", "has_mid", "has_mogg", "error",
        ])
        for verdict in verdicts:
            package = verdict.package
            writer.writerow([
                package.path.name,
                package.path.stat().st_size,
                package.kind,
                package.artist,
                package.title,
                package.parts_string(required),
                " ".join(verdict.missing),
                " ".join(reason for reason in REASON_ORDER if reason in verdict.reasons),
                verdict.playlist_match,
                verdict.owned_file,
                verdict.same_title,
                verdict.same_artist,
                " | ".join(verdict.near_miss),
                package.has_mid,
                package.has_mogg,
                package.error,
            ])
    print(f"\nReport: {report_path}")

    if not args.move:
        if bad:
            print("Re-run with --move to send the invalid packages to "
                  f"{target / args.invalid_name}/<reason>/")
        return 1 if bad else 0

    invalid_root = target / args.invalid_name
    moved = 0
    for verdict in bad:
        destination_dir = invalid_root / verdict.primary_reason
        destination_dir.mkdir(parents=True, exist_ok=True)
        destination = unique_destination(destination_dir, verdict.package.path.name)
        shutil.move(str(verdict.package.path), str(destination))
        moved += 1
        if args.verbose:
            print(f"  moved {verdict.package.path.name} -> "
                  f"{destination.relative_to(target)}")
    print(f"Moved {moved} invalid package(s) into {invalid_root}")
    return 1 if bad else 0


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validate downloaded Rock Band packages against the playlists, "
                    "your existing library and the instrument filter.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--dir", required=True, help="Folder holding the downloaded packages.")
    parser.add_argument("--owned", help="Existing library folder (default: config.json downloads_dir).")
    parser.add_argument("--playlists-dir", help="Folder with the playlist CSVs.")
    parser.add_argument("--instruments", default="guitar,bass,drums,vocals",
                        help="Comma-separated instruments to look for in every package.")
    parser.add_argument("--min-instruments", type=int,
                        help="How many of --instruments a package must actually have to "
                             "count as valid (default: all of them, e.g. 3 to keep "
                             "charts that are only missing one part).")
    parser.add_argument("--move", action="store_true",
                        help="Move the invalid packages below --invalid-name.")
    parser.add_argument("--invalid-name", default="_invalid",
                        help="Name of the folder the invalid packages are moved into.")
    parser.add_argument("--report-name", default="validation-report.csv",
                        help="Name of the CSV report written inside --dir.")
    parser.add_argument("--verbose", "-v", action="store_true", help="Print every package as it is checked.")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    return run(parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
