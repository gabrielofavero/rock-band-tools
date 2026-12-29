#!/usr/bin/env python3
"""Search RhythmVerse for the songs in your Spotify CSV playlists.

Flow
----
1. Read the configured download folder(s) and every CSV in the playlists folder.
2. Normalise each "Artist - Song" pair (lowercase, drop "(...)" and "- suffix").
3. Build a search pool: playlist songs, de-duplicated, minus what you already own.
4. Plan the queries: group songs by artist where possible and use artist searches
   for titles too short to query directly.
5. Ask for confirmation, then hit the public search API.
6. Write ``results.json`` (name / artist / download links) and grow
   ``search-history.json``.

Only the Python standard library is required.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

RHYTHMVERSE_BASE = "https://rhythmverse.co"
DEFAULT_API_URL = f"{RHYTHMVERSE_BASE}/api/all/songfiles/search/live"
MIN_SEARCH_TEXT_LENGTH = 3
SCRIPT_DIR = Path(__file__).resolve().parent

DEFAULT_CONFIG: dict[str, Any] = {
    # --- inputs -----------------------------------------------------------
    "downloads_dir": None,          # e.g. "F:\\Games\\Rock Band DLCs\\360 (CON)\\Singles"
    "downloads_dirs": [],           # same thing, but a list
    "downloads_recursive": False,
    "playlists_dir": "playlists",
    # --- outputs ----------------------------------------------------------
    "output_dir": ".",
    "results_file": "results.json",
    "history_file": "search-history.json",
    # --- search API -------------------------------------------------------
    "api_url": DEFAULT_API_URL,
    "data_type": "full",
    "records_per_page": 100,
    "max_pages_per_query": 40,
    "instruments": ["guitar", "vocals"],  # sent as instrument[]; [] = send no filter
    # Instruments a chart must actually HAVE before its links are recorded. The
    # ``instruments`` filter above only narrows the search - RhythmVerse happily
    # returns guitar-less dance/keys charts for a guitar search - so this is the
    # real "full band only" switch. An empty list allows partial charts.
    "require_instruments": ["guitar", "bass", "drums", "vocals"],
    "sort_by": "update_date",
    "sort_order": "DESC",
    "request_delay_seconds": 0.8,
    "request_timeout_seconds": 30,
    "max_retries": 3,
    "max_request_delay_seconds": 15.0,  # pacing ceiling after repeated API errors
    "max_consecutive_failures": 25,     # 0 = never give up, however long it takes
    "user_agent": "download-songs-from-csv/1.0",
    # --- behaviour --------------------------------------------------------
    "min_artist_group_size": 2,     # artists with >= N songs are searched by artist
    "early_stop_when_found": True,  # stop paging once every song in the group matched
    "fallback_to_name_search": True,  # artist search empty -> retry each song by name
    # Require the hit's artist to line up with the playlist artist. Turning this
    # off accepts any hit whose title matches, which pulls in same-titled songs
    # by unrelated artists.
    "require_artist_match": True,
    # Accept hits whose title merely *starts* like the playlist title (the old
    # behaviour, which also accepted shorter titles and so let "Hayloft" answer
    # "Hayloft II"). It trades precision for recall - leave it off unless you are
    # hunting for a song you know exists under a slightly different name.
    "allow_loose_title_matching": False,
}

# --------------------------------------------------------------------------
# Text normalisation
# --------------------------------------------------------------------------

_BRACKETS_RE = re.compile(r"[\(\[]([^\(\)\[\]]*)[\)\]]")
_DASH_SUFFIX_RE = re.compile(r"\s+[-\u2013\u2014]\s+.*$", re.DOTALL)
_WHITESPACE_RE = re.compile(r"\s+")
_NON_ALNUM_RE = re.compile(r"[^0-9a-z]+")
_TOKEN_SPLIT_RE = re.compile(r"[^0-9a-z]+")
_PHP_STRING_RE = re.compile(r's:\d+:"([^"]*)"')
_EXTENSION_RE = re.compile(
    r"\.(zip|rar|7z|con|rb3con|rb3|xbox|sng|mogg|nsp)$", re.IGNORECASE
)
_PACK_SUFFIX_RE = re.compile(r"[_\-\s]+(?:v\d+|rb3con|rb3|xbox|con)$", re.IGNORECASE)

# Words a longer hit title may add without turning it into a different song.
_VERSION_TOKENS = frozenset({
    "album", "acoustic", "bonus", "cover", "deluxe", "demo", "edit", "extended",
    "instrumental", "live", "mix", "mono", "original", "ost", "radio", "remake",
    "remaster", "remastered", "remix", "reprise", "session", "sessions", "single",
    "soundtrack", "stereo", "version",
})

# RhythmVerse chart difficulty per instrument; "0" means "not charted".
CHART_PARTS: dict[str, str] = {
    "guitar": "diff_guitar",
    "bass": "diff_bass",
    "drums": "diff_drums",
    "vocals": "diff_vocals",
    "keys": "diff_keys",
    "rhythm": "diff_rhythm",
    "proguitar": "diff_proguitar",
    "probass": "diff_probass",
    "prokeys": "diff_prokeys",
}


def normalize(value: Any) -> str:
    """Lowercase, drop ``(...)`` segments and everything after a ``" - "`` separator."""
    text = str(value or "").strip()
    if not text:
        return ""
    text = text.lower()
    # Drop bracketed segments, e.g. "Highway to Hell (Live)" -> "Highway to Hell".
    text = _BRACKETS_RE.sub(" ", text)
    # Drop "- Orchestral"-style suffixes, e.g. "Gasoline - Orchestral" -> "Gasoline".
    stripped = _DASH_SUFFIX_RE.sub("", text).strip()
    if stripped:
        text = stripped
    text = _WHITESPACE_RE.sub(" ", text).strip()
    # Tidy punctuation that would otherwise end up as its own token.
    text = text.strip(" -_.,!?:;'\"")
    return text


def loose_key(value: Any) -> str:
    """Aggressive key used for "do I already own this?" comparisons."""
    return _NON_ALNUM_RE.sub("", normalize(value))


def tokens(value: Any) -> tuple[str, ...]:
    """Alphanumeric word tokens of the normalised value."""
    return tuple(token for token in _TOKEN_SPLIT_RE.split(normalize(value)) if token)


def tokens_match(pool_tokens: tuple[str, ...], result_tokens: tuple[str, ...]) -> bool:
    """Is a hit's title safe to accept for a playlist title?

    Only two shapes are accepted:

    * the same words (punctuation and spacing are already normalised away), or
    * the hit carries the playlist title *plus version markers only*
      (``Semi-Charmed Life`` -> ``Semi-Charmed Life '09``).

    A hit that is **shorter** than the playlist title is rejected on purpose -
    that is the shape of the classic false positive, where ``Hayloft`` answers a
    search for ``Hayloft II`` and ``Saturday`` answers ``Saturday Night's Alright
    For Fighting``. Both used to be downloaded as if they were the right song.
    Multi-track playlist rows (``Chapter 13/Non-Musical Silence``) are handled by
    matching each slash-separated part separately, see ``title_variants``.
    """
    if not pool_tokens or not result_tokens:
        return False
    if pool_tokens == result_tokens:
        return True
    if len(result_tokens) <= len(pool_tokens):
        return False
    if tuple(result_tokens[: len(pool_tokens)]) != tuple(pool_tokens):
        return False
    return all(
        token.isdigit() or token in _VERSION_TOKENS
        for token in result_tokens[len(pool_tokens):]
    )


def title_variants(name: str) -> tuple[tuple[str, ...], ...]:
    """Token variants of a title: the whole thing plus every '/'-separated part.

    Spotify rows sometimes pack two tracks into one title ("Chapter 13/Non-Musical
    Silence"), so the individual parts have to be matchable as well. Splitting is
    only used for the extra variants - the full title is always tried first.
    """
    variants = [tokens(name)]
    if "/" in name:
        for part in name.split("/"):
            variant = tokens(part)
            if variant and variant not in variants:
                variants.append(variant)
    return tuple(variant for variant in variants if variant)


def split_artists(value: Any) -> list[str]:
    """Split a Spotify "Artist Name(s)" cell into individual artists."""
    text = str(value or "").strip()
    if not text:
        return []
    return [part.strip() for part in text.split(";") if part.strip()]


def display_artist(value: Any) -> str:
    artists = split_artists(value)
    return "; ".join(artists) if artists else str(value or "").strip()


def strip_file_decorations(name: str) -> str:
    """Remove extensions / pack suffixes from a download file name."""
    text = name.strip()
    for _ in range(2):
        new_text = _EXTENSION_RE.sub("", text)
        if new_text == text:
            break
        text = new_text
    new_text = _PACK_SUFFIX_RE.sub("", text)
    return new_text.strip() or text


def parse_php_gameformats(value: Any) -> str | None:
    """Pull the first game format out of a PHP-serialised ``gameformats`` string."""
    if not isinstance(value, str) or not value:
        return None
    found = _PHP_STRING_RE.findall(value)
    return found[0] if found else None


def _int_or_zero(value: Any) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0


def parse_parts(song: Any) -> dict[str, int]:
    """Chart difficulty per instrument for one API hit (0 = not charted).

    The per-file values win over the song-level ones, because a song can have
    several uploads with different instrument coverage.
    """
    if not isinstance(song, dict):
        return {}
    data = song.get("data") if isinstance(song.get("data"), dict) else {}
    file_info = song.get("file") if isinstance(song.get("file"), dict) else {}
    parts: dict[str, int] = {}
    for name, key in CHART_PARTS.items():
        value = file_info.get(key)
        if value in (None, ""):
            value = data.get(key)
        parts[name] = _int_or_zero(value)
    return parts


# --------------------------------------------------------------------------
# Models
# --------------------------------------------------------------------------


@dataclass
class Song:
    """A song we still have to look for."""

    name: str
    artist: str
    norm_name: str
    norm_artist: str
    search_artist: str
    tokens: tuple[str, ...] = ()
    variants: tuple[tuple[str, ...], ...] = ()
    artists_loose: list[str] = field(default_factory=list)
    artists_tokens: list[tuple[str, ...]] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)

    @property
    def key(self) -> tuple[str, str]:
        return (self.norm_artist, self.norm_name)


@dataclass
class OwnedSong:
    """A song file/dir that is already in one of the download folders."""

    artist: str
    name: str
    loose_artist: str
    loose_name: str
    path: str


@dataclass
class Query:
    text: str
    kind: str  # "artist" | "name"
    songs: list[Song]


@dataclass
class SearchResult:
    title: str
    artist: str
    url: str
    gameformat: str | None
    norm_title: str = ""
    result_tokens: tuple[str, ...] = ()
    loose_artist: str = ""
    artist_tokens: tuple[str, ...] = ()
    upload_date: str | None = None
    parts: dict[str, int] = field(default_factory=dict)

    def missing_parts(self, required: Sequence[str]) -> list[str]:
        """Required instruments this hit's chart does not have."""
        return [name for name in required if self.parts.get(name, 0) <= 0]


class Budget:
    """Simple request budget so ``--max-requests`` can stop a long run."""

    def __init__(self, limit: int | None = None) -> None:
        self.limit = limit
        self.used = 0

    @property
    def exhausted(self) -> bool:
        return self.limit is not None and self.used >= self.limit

    def take(self) -> bool:
        if self.exhausted:
            return False
        self.used += 1
        return True


# --------------------------------------------------------------------------
# Console helpers
# --------------------------------------------------------------------------


def configure_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def prompt_yes_no(question: str, *, default: bool = False, assume_yes: bool = False) -> bool:
    if assume_yes:
        print(f"{question} -> yes (--yes)")
        return True
    suffix = " [Y/n] " if default else " [y/N] "
    while True:
        try:
            answer = input(question + suffix).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return default
        if not answer:
            return default
        if answer in {"y", "yes"}:
            return True
        if answer in {"n", "no"}:
            return False
        print("  Please answer y or n.")


def prompt_choice(
    question: str,
    options: Sequence[tuple[str, str]],
    *,
    default: str,
    assume_default: bool = False,
) -> str:
    if assume_default:
        print(f"{question} -> {default} (non-interactive)")
        return default
    print(question)
    for index, (key, label) in enumerate(options, start=1):
        marker = "  (default)" if key == default else ""
        print(f"  {index}) {label}{marker}")
    valid_keys = {key.lower() for key, _ in options}
    while True:
        try:
            answer = input(f"Choice [1-{len(options)}]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return default
        if not answer:
            return default
        if answer in valid_keys:
            return answer
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return options[int(answer) - 1][0]
        print("  Please enter one of the listed numbers.")


# --------------------------------------------------------------------------
# Configuration / inputs
# --------------------------------------------------------------------------


def resolve_path(value: str | None, base: Path) -> Path | None:
    if not value:
        return None
    path = Path(str(value)).expanduser()
    if not path.is_absolute():
        path = (base / path).resolve()
    return path


def load_config(config_arg: str | None, explicit: bool, *, quiet=False) -> tuple[dict[str, Any], Path | None]:
    config_path = resolve_path(config_arg, Path.cwd()) if config_arg else SCRIPT_DIR / "config.json"
    config = dict(DEFAULT_CONFIG)
    base_dir = SCRIPT_DIR
    if config_path and config_path.is_file():
        try:
            raw = json.loads(config_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SystemExit(f"Could not read config {config_path}: {exc}")
        if not isinstance(raw, dict):
            raise SystemExit(f"Config {config_path} must contain a JSON object.")
        config.update(raw)
        base_dir = config_path.parent
    elif explicit:
        raise SystemExit(f"Config file not found: {config_path}")
    elif not quiet:
        print(f"No config.json found, using built-in defaults ({config_path}).")
    config["__base_dir"] = base_dir
    config["__config_path"] = config_path
    return config, config_path


def apply_cli_overrides(config: dict[str, Any], args: argparse.Namespace) -> None:
    if args.downloads_dir:
        config["downloads_dir"] = args.downloads_dir
    if args.playlists_dir:
        config["playlists_dir"] = args.playlists_dir
    if args.output_dir:
        config["output_dir"] = args.output_dir
    if args.records:
        config["records_per_page"] = args.records
    if args.delay is not None:
        config["request_delay_seconds"] = args.delay
    if args.api_url:
        config["api_url"] = args.api_url
    if args.results_file:
        config["results_file"] = args.results_file
    if args.history_file:
        config["history_file"] = args.history_file
    if args.instruments is not None:
        raw = args.instruments.strip()
        if raw.lower() in {"", "none", "any", "all"}:
            config["instruments"] = []
        else:
            config["instruments"] = [
                part.strip() for part in raw.split(",") if part.strip()
            ]
    if args.require_instruments is not None:
        raw = args.require_instruments.strip()
        if raw.lower() in {"", "none", "any", "all"}:
            config["require_instruments"] = []
        else:
            config["require_instruments"] = [
                part.strip() for part in raw.split(",") if part.strip()
            ]
    if args.loose_titles:
        config["allow_loose_title_matching"] = True
    if args.require_instruments is not None:
        raw = args.require_instruments.strip()
        if raw.lower() in {"", "none", "any", "all"}:
            config["require_instruments"] = []
        else:
            config["require_instruments"] = [
                part.strip() for part in raw.split(",") if part.strip()
            ]
    if args.loose_titles:
        config["allow_loose_title_matching"] = True


def csv_song_columns(header: Sequence[str]) -> tuple[str | None, str | None]:
    name_col = artist_col = None
    for column in header:
        lowered = (column or "").strip().lower()
        if name_col is None and ("track name" in lowered or lowered in {"title", "name", "song"}):
            name_col = column
        if artist_col is None and "artist" in lowered:
            artist_col = column
    return name_col, artist_col


def read_playlist_csv(path: Path) -> list[tuple[str, str]]:
    """Return ``[(track_name, artist_string), ...]`` for one Spotify export."""
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with path.open("r", encoding=encoding, newline="") as handle:
                reader = csv.DictReader(handle)
                header = reader.fieldnames or []
                name_col, artist_col = csv_song_columns(header)
                rows: list[tuple[str, str]] = []
                for row in reader:
                    if name_col and artist_col:
                        name = row.get(name_col) or ""
                        artist = row.get(artist_col) or ""
                    else:  # positional fallback for a bare Spotify export
                        values = list(row.values())
                        name = values[2] if len(values) > 2 else ""
                        artist = values[4] if len(values) > 4 else ""
                    name = str(name).strip()
                    artist = str(artist).strip()
                    if name:
                        rows.append((name, artist))
                return rows
        except UnicodeDecodeError:
            continue
        except OSError as exc:
            raise SystemExit(f"Could not read playlist {path}: {exc}")
    return []


def load_playlists(config: dict[str, Any]) -> tuple[list[tuple[str, str, str]], list[Path]]:
    base_dir: Path = config["__base_dir"]
    playlists_dir = resolve_path(config.get("playlists_dir") or "playlists", base_dir)
    if not playlists_dir or not playlists_dir.is_dir():
        raise SystemExit(f"Playlists folder not found: {playlists_dir}")
    csv_files = sorted(
        path for path in playlists_dir.iterdir()
        if path.is_file() and path.suffix.lower() == ".csv"
    )
    if not csv_files:
        raise SystemExit(f"No .csv files found in {playlists_dir}")
    tracks: list[tuple[str, str, str]] = []
    for csv_path in csv_files:
        for name, artist in read_playlist_csv(csv_path):
            tracks.append((name, artist, csv_path.name))
    return tracks, csv_files


def load_owned_songs(config: dict[str, Any]) -> tuple[list[OwnedSong], list[str]]:
    """Read the download folders and parse "Artist - Song" names."""
    base_dir: Path = config["__base_dir"]
    raw_dirs = config.get("downloads_dirs") or []
    if isinstance(raw_dirs, str):
        raw_dirs = [raw_dirs]
    if config.get("downloads_dir"):
        raw_dirs = [config["downloads_dir"], *raw_dirs]
    recursive = bool(config.get("downloads_recursive"))

    owned: list[OwnedSong] = []
    warnings: list[str] = []
    for entry in raw_dirs:
        folder = resolve_path(entry, base_dir)
        if not folder:
            continue
        if not folder.is_dir():
            warnings.append(f"Downloads folder not found (skipped): {folder}")
            continue
        iterator: Iterable[Path] = folder.rglob("*") if recursive else folder.iterdir()
        for path in iterator:
            if path.name.startswith("."):
                continue
            label = strip_file_decorations(path.stem if path.is_file() else path.name)
            if not label:
                continue
            if " - " in label:
                artist_part, _, name_part = label.partition(" - ")
            else:
                artist_part, name_part = "", label
            artist_part = artist_part.strip()
            name_part = name_part.strip()
            if not name_part:
                continue
            owned.append(
                OwnedSong(
                    artist=artist_part,
                    name=name_part,
                    loose_artist=loose_key(artist_part),
                    loose_name=loose_key(name_part),
                    path=str(path),
                )
            )
    return owned, warnings


def already_owned(song: Song, owned_index: dict[str, list[str]], owned_pairs: set[tuple[str, str]]) -> bool:
    loose_artist = loose_key(song.artist)
    loose_name = loose_key(song.name)
    if not loose_name:
        return False
    if (loose_artist, loose_name) in owned_pairs:
        return True
    for artist_key in owned_index.get(loose_name, ()):
        if not artist_key:
            return True  # file name had no "Artist - " prefix
        if (
            artist_key == loose_artist
            or artist_key in loose_artist
            or loose_artist in artist_key
        ):
            return True
    return False


def build_pool(
    tracks: Sequence[tuple[str, str, str]],
    owned: Sequence[OwnedSong],
) -> tuple[list[Song], int, int, int]:
    """De-duplicate the playlist and drop everything already downloaded."""
    owned_pairs = {(item.loose_artist, item.loose_name) for item in owned}
    owned_index: dict[str, list[str]] = defaultdict(list)
    for item in owned:
        owned_index[item.loose_name].append(item.loose_artist)

    pool: "OrderedDict[tuple[str, str], Song]" = OrderedDict()
    duplicates = 0
    skipped_owned = 0
    for name, artist_cell, source in tracks:
        artists = split_artists(artist_cell)
        artist_display = display_artist(artist_cell)
        primary = artists[0] if artists else ""
        norm_name = normalize(name)
        if not norm_name:
            continue
        norm_artist = normalize(artist_display)
        song = Song(
            name=name.strip(),
            artist=artist_display,
            norm_name=norm_name,
            norm_artist=norm_artist,
            search_artist=normalize(primary),
            tokens=tokens(name),
            variants=title_variants(name),
            artists_loose=[loose_key(artist) for artist in artists],
            artists_tokens=[tokens(artist) for artist in artists],
            sources=[source],
        )
        existing = pool.get(song.key)
        if existing is not None:
            duplicates += 1
            if source not in existing.sources:
                existing.sources.append(source)
            continue
        if already_owned(song, owned_index, owned_pairs):
            skipped_owned += 1
            continue
        pool[song.key] = song
    return list(pool.values()), duplicates, skipped_owned, len(owned)


def song_key_from(artist: Any, name: Any) -> tuple[str, str]:
    return (normalize(artist), normalize(name))


# --------------------------------------------------------------------------
# History / results persistence
# --------------------------------------------------------------------------


def load_json_file(path: Path, expected: type) -> Any:
    if not path.is_file():
        return expected()
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"! Could not read {path} ({exc}); starting fresh.")
        return expected()
    return data if isinstance(data, expected) else expected()


def write_json_file(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.parent / (path.name + ".tmp")
    temp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(path)


def history_status(history: Sequence[dict], pool: Sequence[Song]) -> tuple[int, int, int]:
    known = {song_key_from(entry.get("artist"), entry.get("name")) for entry in history}
    found_before = {
        song_key_from(entry.get("artist"), entry.get("name"))
        for entry in history
        if entry.get("found")
    }
    n_known = sum(1 for song in pool if song.key in known)
    n_found = sum(1 for song in pool if song.key in found_before)
    return n_known, n_found, len(known)


def filter_by_history(
    pool: Sequence[Song],
    history: Sequence[dict],
    mode: str,
) -> list[Song]:
    if mode == "all":
        return list(pool)
    found_before = {
        song_key_from(entry.get("artist"), entry.get("name"))
        for entry in history
        if entry.get("found")
    }
    known = {song_key_from(entry.get("artist"), entry.get("name")) for entry in history}
    if mode == "new-and-missing":
        return [song for song in pool if song.key not in found_before]
    return [song for song in pool if song.key not in known]


# --------------------------------------------------------------------------
# Planning
# --------------------------------------------------------------------------


def build_plan(songs: Sequence[Song], min_group: int) -> tuple[list[Query], list[Song]]:
    groups: "OrderedDict[str, list[Song]]" = OrderedDict()
    name_queries: list[Query] = []
    unsearchable: list[Song] = []
    for song in songs:
        artist = song.search_artist
        if len(artist) < MIN_SEARCH_TEXT_LENGTH and len(song.norm_name) < MIN_SEARCH_TEXT_LENGTH:
            credits = map(normalize, split_artists(song.artist))
            artist = next((credit for credit in credits if len(credit) >= MIN_SEARCH_TEXT_LENGTH), "")
        if len(artist) >= MIN_SEARCH_TEXT_LENGTH:
            groups.setdefault(artist, []).append(song)
        elif len(song.norm_name) >= MIN_SEARCH_TEXT_LENGTH:
            name_queries.append(Query(text=song.norm_name, kind="name", songs=[song]))
        else:
            unsearchable.append(song)

    artist_queries: list[Query] = []
    for artist_key in sorted(groups):
        members = groups[artist_key]
        if len(members) >= max(2, min_group) or any(
            len(song.norm_name) < MIN_SEARCH_TEXT_LENGTH for song in members
        ):
            artist_queries.append(Query(text=artist_key, kind="artist", songs=members))
        else:
            for song in members:
                name_queries.append(Query(text=song.norm_name, kind="name", songs=[song]))

    name_queries.sort(key=lambda query: query.text)
    return artist_queries + name_queries, unsearchable


# --------------------------------------------------------------------------
# API client
# --------------------------------------------------------------------------


class ApiError(RuntimeError):
    """A request that failed even after every retry was used up."""


class _Retryable(RuntimeError):
    """Internal marker: this failure is worth retrying."""


_RETRYABLE_HTTP_CODES = {408, 425, 429, 500, 502, 503, 504}


def _api_message(payload: dict[str, Any]) -> str:
    """Append any human-readable message the API sent alongside an error."""
    for key in ("message", "error", "errors", "detail", "data"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return f": {value.strip()[:200]}"
    return ""


class RhythmVerseClient:
    def __init__(self, config: dict[str, Any]) -> None:
        self.url = str(config.get("api_url") or DEFAULT_API_URL)
        self.data_type = str(config.get("data_type") or "full")
        self.records_per_page = max(1, int(config.get("records_per_page") or 100))
        self.max_pages = max(1, int(config.get("max_pages_per_query") or 40))
        self.delay = max(0.0, float(config.get("request_delay_seconds") or 0.0))
        self.base_delay = self.delay
        self.max_delay = max(
            self.delay, float(config.get("max_request_delay_seconds") or 15.0)
        )
        self.timeout = max(5.0, float(config.get("request_timeout_seconds") or 30))
        self.max_retries = max(1, int(config.get("max_retries") or 3))
        self.user_agent = str(config.get("user_agent") or "download-songs-from-csv/1.0")
        instruments = config.get("instruments") or []
        self.instruments = [instruments] if isinstance(instruments, str) else list(instruments)
        self.sort_by = config.get("sort_by")
        self.sort_order = config.get("sort_order")
        self._last_request_at = 0.0
        self._success_streak = 0

    # -- low level ---------------------------------------------------------
    def _form_body(self, text: str, page: int) -> bytes:
        form: list[tuple[str, str]] = [
            ("text", text),
            ("data_type", self.data_type),
            ("page", str(page)),
            ("records", str(self.records_per_page)),
        ]
        for instrument in self.instruments:
            if instrument:
                form.append(("instrument[]", str(instrument)))
        if self.sort_by:
            form.append(("sort[0][sort_by]", str(self.sort_by)))
            form.append(("sort[0][sort_order]", str(self.sort_order or "DESC")))
        return urllib.parse.urlencode(form).encode("utf-8")

    def _throttle(self) -> None:
        if self.delay <= 0:
            return
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < self.delay:
            time.sleep(self.delay - elapsed)

    def _post(self, text: str, page: int) -> dict[str, Any]:
        body = self._form_body(text, page)
        headers = {
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Accept": "application/json, text/plain, */*",
            "User-Agent": self.user_agent,
            "X-Requested-With": "XMLHttpRequest",
        }
        last_error = "unknown error"
        for attempt in range(1, self.max_retries + 1):
            try:
                payload = self._attempt(body, headers, text)
            except _Retryable as exc:
                last_error = str(exc)
                self._note_failure()
                if attempt < self.max_retries:
                    wait = self._backoff_seconds(attempt)
                    print(f"! {last_error} (attempt {attempt}/{self.max_retries}); "
                          f"retrying in {wait:.1f}s (pacing {self.delay:.1f}s)")
                    time.sleep(wait)
                    continue
                raise ApiError(last_error) from exc
            self._note_success()
            return payload
        raise ApiError(f"Request for {text!r} failed: {last_error}")

    def _attempt(self, body: bytes, headers: dict[str, str], text: str) -> dict[str, Any]:
        """One raw request. Raises ``_Retryable`` when a retry may help."""
        self._throttle()
        request = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            self._last_request_at = time.monotonic()
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:200]
            except Exception:  # noqa: BLE001
                pass
            message = f"HTTP {exc.code} for {text!r} {detail}".strip()
            if exc.code in _RETRYABLE_HTTP_CODES:
                raise _Retryable(message) from exc
            raise ApiError(message) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            self._last_request_at = time.monotonic()
            raise _Retryable(f"network error for {text!r} ({exc})") from exc
        self._last_request_at = time.monotonic()

        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise _Retryable(f"non-JSON response for {text!r}: {raw[:160]!r}") from exc
        if not isinstance(payload, dict):
            raise _Retryable(f"unexpected response for {text!r}")
        status = payload.get("status")
        if status not in (None, "success"):
            # The API answers HTTP 200 with status "error" when it is unhappy
            # (usually rate limiting), so that has to be retryable as well.
            raise _Retryable(f"API status {status!r} for {text!r}{_api_message(payload)}")
        return payload

    def _backoff_seconds(self, attempt: int) -> float:
        return min(self.delay * (2 ** attempt) + 1.0, 60.0)

    def _note_failure(self) -> None:
        """Slow down after a failure instead of hammering a struggling API."""
        self._success_streak = 0
        self.delay = min(max(self.delay, 0.2) * 2.0, self.max_delay)

    def _note_success(self) -> None:
        self._success_streak += 1
        if self._success_streak >= 20 and self.delay > self.base_delay:
            self.delay = max(self.base_delay, self.delay / 2.0)
            self._success_streak = 0

    # -- high level --------------------------------------------------------
    @staticmethod
    def _to_result(song: Any) -> SearchResult | None:
        if not isinstance(song, dict):
            return None
        file_info = song.get("file") if isinstance(song.get("file"), dict) else {}
        data_info = song.get("data") if isinstance(song.get("data"), dict) else {}
        title = file_info.get("file_title") or data_info.get("title") or ""
        artist = file_info.get("file_artist") or data_info.get("artist") or ""
        url = file_info.get("download_url") or ""
        if not isinstance(url, str) or not url:
            return None
        if url.startswith("/"):
            url = RHYTHMVERSE_BASE + url
        elif not url.lower().startswith(("http://", "https://")):
            url = f"{RHYTHMVERSE_BASE}/{url.lstrip('/')}"
        gameformat = file_info.get("gameformat") or data_info.get("gameformat")
        if not gameformat:
            gameformat = parse_php_gameformats(data_info.get("gameformats"))
        upload_date = file_info.get("upload_date") or data_info.get("upload_date")
        return SearchResult(
            title=str(title),
            artist=str(artist),
            url=url,
            gameformat=str(gameformat) if gameformat else None,
            norm_title=normalize(title),
            result_tokens=tokens(title),
            loose_artist=loose_key(artist),
            artist_tokens=tokens(artist),
            upload_date=str(upload_date) if upload_date else None,
            parts=parse_parts(song),
        )

    def fetch_page(self, text: str, page: int) -> tuple[list[SearchResult], int]:
        """Return ``(results, returned_count)`` for one API page."""
        payload = self._post(text, page)
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        records = data.get("records") if isinstance(data.get("records"), dict) else {}
        raw_songs = data.get("songs")
        if not isinstance(raw_songs, list):
            # The API answers with ``false`` once a search is exhausted.
            return [], int(records.get("returned") or 0)
        results = [result for result in (self._to_result(song) for song in raw_songs) if result]
        return results, int(records.get("returned") or len(raw_songs))


def contains_word_run(shorter: Sequence[str], longer: Sequence[str]) -> bool:
    """True when ``shorter`` appears as a contiguous run of whole words in ``longer``.

    Comparing word runs instead of raw substrings keeps ``monday`` from matching
    ``almostmonday`` while still accepting the useful cases (``regrettes`` inside
    ``the regrettes``, ``halsey`` inside ``marshmello and halsey``).
    """
    if not shorter or len(shorter) > len(longer):
        return False
    span = len(shorter)
    return any(longer[start:start + span] == shorter for start in range(len(longer) - span + 1))


def artists_related(song: Song, result: SearchResult) -> bool:
    """True when the search hit's artist lines up with any artist of the song."""
    result_key = result.loose_artist
    if not result_key or not song.artists_loose:
        return True  # no artist information to contradict
    result_tokens = result.artist_tokens or tokens(result.artist)
    for artist_key, artist_tokens in zip(song.artists_loose, song.artists_tokens):
        if not artist_key:
            return True
        if artist_key == result_key:  # AC/DC vs ACDC, The Regrettes vs the-regrettes
            return True
        if contains_word_run(artist_tokens, result_tokens) or contains_word_run(
            result_tokens, artist_tokens
        ):
            return True
    return False


def title_match_kind(song: Song, result: SearchResult, *, loose: bool = False) -> str:
    """How well an API hit matches the song: ``"exact"``, ``"loose"`` or ``""``.

    ``exact`` covers equal titles (and equal ``/``-separated parts of a
    multi-track row); ``loose`` covers a hit that only adds version markers.
    ``""`` means the title does not describe the same song.
    """
    if not song.norm_name:
        return ""
    variants = song.variants or (song.tokens or tokens(song.name),)
    result_tokens = result.result_tokens or tokens(result.title)
    if not result_tokens:
        return ""
    if song.norm_name == result.norm_title:
        return "exact"
    if any(variant == result_tokens for variant in variants):
        return "exact"
    if loose and any(tokens_match(variant, result_tokens) for variant in variants):
        return "loose"
    return ""


def titles_match(song: Song, result: SearchResult, *, require_artist: bool = True,
                 loose: bool = False) -> bool:
    """Does an API hit belong to this song?"""
    kind = title_match_kind(song, result, loose=loose)
    if not kind:
        return False
    if not require_artist:
        return True
    # A matching title is not proof on its own: RhythmVerse has plenty of songs
    # that share a name, so "Sunburn" by another artist is not the song being
    # looked for.
    return artists_related(song, result)


def _dedupe_links(links: list[dict[str, str | None]]) -> list[dict[str, str | None]]:
    deduped: list[dict[str, str | None]] = []
    seen: set[str] = set()
    for link in links:
        url = str(link.get("download_url") or "")
        if url and url not in seen:
            seen.add(url)
            deduped.append(link)
    return deduped


@dataclass
class QueryOutcome:
    """Everything one planned query produced."""

    hits: dict[int, list[dict[str, str | None]]] = field(default_factory=dict)
    requests: int = 0
    returned_total: int = 0
    truncated: bool = False
    failed: bool = False
    error: str = ""
    skipped_parts: int = 0  # hits dropped because a required instrument was missing
    loose_hits: int = 0     # hits accepted on a "version marker only" title match

    @property
    def matched(self) -> int:
        return sum(1 for links in self.hits.values() if links)


def collect_hits(
    client: RhythmVerseClient,
    query: Query,
    *,
    budget: Budget,
    early_stop: bool,
    require_artist: bool = True,
    require_parts: Sequence[str] = (),
    loose_titles: bool = False,
) -> QueryOutcome:
    """Page through one query, collecting matched links per song index.

    This never raises: a page that exhausts its retries is recorded on the outcome
    so the caller can skip the query while keeping whatever earlier pages matched.
    """
    outcome = QueryOutcome(hits={index: [] for index in range(len(query.songs))})
    seen: dict[int, set[str]] = defaultdict(set)

    page = 1
    while page <= client.max_pages:
        if not budget.take():
            outcome.truncated = True
            break
        try:
            results, returned = client.fetch_page(query.text, page)
        except ApiError as exc:
            outcome.failed = True
            outcome.error = str(exc)
            break
        outcome.requests += 1
        outcome.returned_total += returned
        for index, song in enumerate(query.songs):
            for result in results:
                kind = title_match_kind(song, result, loose=loose_titles)
                if not kind:
                    continue
                if require_artist and not artists_related(song, result):
                    continue
                if require_parts and result.missing_parts(require_parts):
                    # The chart exists, the instrument does not: skip the link so a
                    # partial chart never reaches results.json (or your console).
                    outcome.skipped_parts += 1
                    continue
                if result.url in seen[index]:
                    continue
                if kind == "loose":
                    outcome.loose_hits += 1
                seen[index].add(result.url)
                outcome.hits[index].append(
                    {
                        "download_url": result.url,
                        "gameformat": result.gameformat,
                        "upload_date": result.upload_date,
                        "parts": dict(result.parts) or None,
                        "match": kind,
                    }
                )
        if returned < client.records_per_page:
            # The API answers with returned=0 / songs=false once a search is exhausted.
            break
        if early_stop and outcome.matched == len(query.songs):
            break
        page += 1
    return outcome


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Search RhythmVerse for songs from Spotify CSV playlists.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--config", help="Path to config.json (default: in the shared RhythmVerse folder).")
    parser.add_argument("--downloads-dir", help="Folder with already downloaded songs.")
    parser.add_argument("--playlists-dir", help="Folder with the playlist CSV exports.")
    parser.add_argument("--output-dir", help="Folder for results.json / search-history.json.")
    parser.add_argument("--results-file", help="Results file name (inside --output-dir).")
    parser.add_argument("--history-file", help="History file name (inside --output-dir).")
    parser.add_argument("--history-mode", choices=["new", "new-and-missing", "all"],
                        help="Which songs to search. Skips the interactive question.")
    parser.add_argument("--api-url", help="Override the search endpoint.")
    parser.add_argument("--records", type=int, help="Results per page (max useful: 250).")
    parser.add_argument("--delay", type=float, help="Seconds to wait between requests.")
    parser.add_argument("--instruments",
                        help="Comma-separated instrument filter, e.g. \"guitar,vocals\". "
                             "Use \"none\" to search every instrument.")
    parser.add_argument("--require-instruments",
                        help="Comma-separated instruments a chart must HAVE to be kept, "
                             "e.g. \"guitar,bass,drums,vocals\". Use \"none\" to keep every chart.")
    parser.add_argument("--loose-titles", action="store_true",
                        help="Also accept hits whose title merely starts like the playlist title.")
    parser.add_argument("--limit", type=int, help="Only run the first N queries (for testing).")
    parser.add_argument("--max-requests", type=int, help="Hard cap on API requests for this run.")
    parser.add_argument("--yes", "-y", action="store_true", help="Skip the confirmation prompt.")
    parser.add_argument("--dry-run", action="store_true", help="Only build and print the plan.")
    results_mode = parser.add_mutually_exclusive_group()
    results_mode.add_argument("--fresh", action="store_true",
                              help="Replace results.json with matches from this run.")
    results_mode.add_argument("--merge-results", action="store_true",
                              help="Keep earlier matches in results.json without prompting.")
    parser.add_argument("--verbose", "-v", action="store_true", help="Print every query.")
    return parser.parse_args(argv)


def resolve_output_path(config: dict[str, Any], key: str, default_name: str) -> Path:
    base_dir: Path = config["__base_dir"]
    output_dir = resolve_path(config.get("output_dir") or ".", base_dir) or base_dir
    return output_dir / str(config.get(key) or default_name)


def describe_plan(queries: Sequence[Query]) -> str:
    artist_queries = sum(1 for query in queries if query.kind == "artist")
    name_queries = len(queries) - artist_queries
    return f"{artist_queries} artist queries + {name_queries} name queries = {len(queries)} queries"


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    configure_stdout()
    config, config_path = load_config(args.config, explicit=bool(args.config))
    apply_cli_overrides(config, args)
    require_artist = bool(config.get("require_artist_match", True))
    require_parts = tuple(
        str(item) for item in (config.get("require_instruments") or []) if item
    )
    loose_titles = bool(config.get("allow_loose_title_matching", False))

    print("RhythmVerse song finder")
    print("=======================")
    if config_path:
        print(f"Config    : {config_path}")

    tracks, csv_files = load_playlists(config)
    owned, warnings = load_owned_songs(config)
    for warning in warnings:
        print(f"! {warning}")

    pool_all, duplicates, skipped_owned, owned_total = build_pool(tracks, owned)
    print(f"Playlists : {len(csv_files)} CSV file(s), {len(tracks)} tracks")
    if owned_total:
        print(f"Downloads : {owned_total} files/folders already in your collection")
    else:
        print("Downloads : none configured (set \"downloads_dir\" to skip songs you own)")

    results_path = resolve_output_path(config, "results_file", "results.json")
    history_path = resolve_output_path(config, "history_file", "search-history.json")
    history = load_json_file(history_path, list)
    history = [entry for entry in history if isinstance(entry, dict)]

    print(
        f"Pool      : {len(pool_all)} songs to look for "
        f"({duplicates} duplicate(s) removed, {skipped_owned} already owned)"
    )
    if not pool_all:
        print("\nNothing to search - everything in your playlists is already downloaded.")
        return 0

    known_count, found_before_count, history_total = history_status(history, pool_all)
    mode = "all"
    if history_total:
        print(f"History   : {history_total} searched song(s) on record "
              f"({known_count} in today's pool, {found_before_count} of them found)")
    if args.history_mode:
        mode = args.history_mode
    elif history_total and known_count:
        new_count = len(pool_all) - known_count
        missing_count = len(pool_all) - found_before_count
        mode = prompt_choice(
            "\nSome of these songs are already in the search history. What should we search?",
            [
                ("new", f"Only songs never searched before ({new_count})"),
                ("new-and-missing",
                 f"Never searched + previously not found ({missing_count})"),
                ("all", f"Everything ({len(pool_all)})"),
                ("cancel", "Cancel"),
            ],
            default="new-and-missing",
            assume_default=args.yes,
        )
        if mode == "cancel":
            print("Cancelled.")
            return 0

    pool = filter_by_history(pool_all, history, mode)
    if not pool:
        print("\nNothing left to search for this history mode.")
        return 0

    queries, unsearchable = build_plan(pool, int(config.get("min_artist_group_size") or 2))
    if unsearchable:
        print(f"! {len(unsearchable)} song(s) skipped because neither the title nor a credited "
              f"artist has {MIN_SEARCH_TEXT_LENGTH} search characters:")
        for song in unsearchable:
            print(f"    {song.artist or '(no artist)'} - {song.name}")
    if not queries:
        return 0

    print(f"\nPool      : {len(pool)} song(s) selected "
          f"(history mode: {mode if history_total else 'fresh'})")

    if args.limit:
        queries_preview = queries[: args.limit]
        print(f"Limit     : only the first {len(queries_preview)} query/queries will run")
    else:
        queries_preview = queries

    print(f"Plan      : {describe_plan(queries_preview)} (at least {len(queries_preview)} requests)")
    if int(config.get("records_per_page") or 0):
        print(f"            {config['records_per_page']} results per page, "
              f"up to {config.get('max_pages_per_query')} pages per query")
    instruments = config.get("instruments") or []
    if instruments:
        print(f"Filter    : instrument[] = {', '.join(str(item) for item in instruments)} "
              f"(use --instruments none to search every instrument)")
    else:
        print("Filter    : none - every instrument is searched")
    if require_parts:
        print(f"Require   : hits must be charted for {', '.join(require_parts)} "
              f"(others are skipped)")
    else:
        print("Require   : no instrument is required - partial charts are kept")
    if require_artist:
        print("Matching  : a hit must match both the title AND the artist")
    else:
        print("Matching  : title only - same-titled songs by other artists WILL match "
              "(\"require_artist_match\": false)")
    if loose_titles:
        print("Titles    : loose - a hit may drop words from the playlist title")
    else:
        print("Titles    : exact (a hit may only add version words like \"live\"/\"remix\")")

    if args.dry_run:
        print("\n--dry-run, printing the first 25 planned queries:")
        for index, query in enumerate(queries_preview[:25], start=1):
            songs = ", ".join(song.name for song in query.songs[:3])
            print(f"  {index:>4}. [{query.kind:<6}] {query.text!r} -> {songs}")
        print("\nDry run finished, no requests were made.")
        return 0

    results_existing = load_json_file(results_path, list)
    replace_results = args.fresh
    if results_existing and not (args.fresh or args.merge_results or args.yes):
        results_mode = prompt_choice(
            "\nHow should we save results.json?",
            [
                ("replace", "Replace it with matches from this run"),
                ("merge", f"Merge with the {len(results_existing)} saved song(s)"),
                ("cancel", "Cancel"),
            ],
            default="cancel",
        )
        if results_mode == "cancel":
            print("Cancelled.")
            return 0
        replace_results = results_mode == "replace"
    if replace_results:
        print("Results   : replace with matches from this run")
        results_existing = []
    elif results_existing:
        print("Results   : merge with previous matches")

    print("\nNote: artist searches page until the results run out, so the real request "
          "count can be higher than the query count.")
    if config.get("fallback_to_name_search", True):
        print(f"Note: an artist search that matches nothing is retried by title for titles "
              f"with at least {MIN_SEARCH_TEXT_LENGTH} characters.")
    if not prompt_yes_no(
        f"At least {len(queries_preview)} queries will be attempted. Do you wish to continue?",
        default=True,
        assume_yes=args.yes,
    ):
        print("Cancelled.")
        return 0

    results_index: "OrderedDict[tuple[str, str], dict[str, Any]]" = OrderedDict()
    for entry in results_existing:
        if isinstance(entry, dict) and entry.get("name"):
            results_index[song_key_from(entry.get("artist"), entry.get("name"))] = entry

    history_index: "OrderedDict[tuple[str, str], dict[str, Any]]" = OrderedDict()
    for entry in history:
        history_index[song_key_from(entry.get("artist"), entry.get("name"))] = {
            **entry,
            "artist": str(entry.get("artist") or ""),
            "name": str(entry.get("name") or ""),
            "found": bool(entry.get("found")),
        }

    client = RhythmVerseClient(config)
    budget = Budget(args.max_requests)
    early_stop = bool(config.get("early_stop_when_found", True))
    fallback = bool(config.get("fallback_to_name_search", True))

    found_songs = 0
    missing: list[Song] = []
    unsearched: list[Song] = []
    link_total = 0
    queries_done = 0
    failed_queries = 0
    consecutive_failures = 0
    skipped_parts = 0
    loose_hits = 0
    loose_songs: list[str] = []
    max_consecutive = int(config.get("max_consecutive_failures") or 0)
    interrupted = False

    def persist() -> None:
        if not replace_results or queries_done or found_songs:
            write_json_file(results_path, list(results_index.values()))
        write_json_file(history_path, list(history_index.values()))

    try:
        for index, query in enumerate(queries_preview, start=1):
            if budget.exhausted:
                print(f"! Request budget of {budget.limit} reached; stopping.")
                break
            outcome = collect_hits(
                client,
                query,
                budget=budget,
                early_stop=early_stop,
                require_artist=require_artist,
                require_parts=require_parts,
                loose_titles=loose_titles,
            )
            skipped_parts += outcome.skipped_parts
            loose_hits += outcome.loose_hits

            if (
                fallback
                and query.kind == "artist"
                and outcome.matched == 0
                and not outcome.truncated
                and not outcome.failed
                and len(query.songs) > 1
            ):
                name_fallbacks = [
                    (position, song) for position, song in enumerate(query.songs)
                    if len(song.norm_name) >= MIN_SEARCH_TEXT_LENGTH
                ]
                if args.verbose and name_fallbacks:
                    print(f"      artist search {query.text!r} matched nothing; "
                          "retrying eligible titles")
                for position, song in name_fallbacks:
                    if budget.exhausted:
                        outcome.truncated = True
                        break
                    sub = collect_hits(
                        client,
                        Query(text=song.norm_name, kind="name", songs=[song]),
                        budget=budget,
                        early_stop=early_stop,
                        require_artist=require_artist,
                        require_parts=require_parts,
                        loose_titles=loose_titles,
                    )
                    outcome.requests += sub.requests
                    outcome.returned_total += sub.returned_total
                    outcome.truncated = outcome.truncated or sub.truncated
                    outcome.failed = outcome.failed or sub.failed
                    if sub.error and not outcome.error:
                        outcome.error = sub.error
                    outcome.hits[position].extend(sub.hits[0])
                    outcome.hits[position] = _dedupe_links(outcome.hits[position])

            if outcome.failed:
                failed_queries += 1
                consecutive_failures += 1
            else:
                consecutive_failures = 0

            fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            for position, song in enumerate(query.songs):
                links = outcome.hits.get(position, [])
                if links:
                    # Songs without a single link are left out of results.json.
                    results_index[song.key] = {
                        "name": song.name,
                        "artist": song.artist,
                        "fetched_at": fetched_at,
                        "match": "exact" if any(
                            link.get("match") == "exact" for link in links
                        ) else "loose",
                        "download_urls": links,
                    }
                    if all(link.get("match") == "loose" for link in links):
                        loose_songs.append(f"{song.artist} - {song.name}")
                    history_index[song.key] = {
                        "artist": song.artist,
                        "name": song.name,
                        "found": True,
                        "fetched_at": fetched_at,
                    }
                    found_songs += 1
                    link_total += len(links)
                elif outcome.failed or outcome.truncated:
                    # Never record a miss for a search that did not finish. Leaving the
                    # song out of the history means a later run picks it up again.
                    unsearched.append(song)
                else:
                    history_index[song.key] = {
                        "artist": song.artist,
                        "name": song.name,
                        "found": False,
                        "fetched_at": fetched_at,
                    }
                    missing.append(song)
                    # A completed miss invalidates links saved by an earlier run.
                    results_index.pop(song.key, None)

            if outcome.failed:
                reason = f": {outcome.error}" if outcome.error else ""
                print(f"[{index:>4}/{len(queries_preview)}] xx {query.kind:<6} "
                      f"{query.text!r} -> skipped after {client.max_retries} attempt(s){reason}")
                if outcome.matched:
                    print(f"        kept match(es) for {outcome.matched} song(s) from the "
                          f"page(s) that did succeed")
                persist()
                if max_consecutive and consecutive_failures >= max_consecutive:
                    print(f"! {consecutive_failures} queries in a row failed; stopping. "
                          f"They were left out of the history, so re-running retries them.")
                    break
                continue

            queries_done += 1
            flag = "ok " if outcome.matched == len(query.songs) else "(!)"
            print(
                f"[{index:>4}/{len(queries_preview)}] {flag} {query.kind:<6} "
                f"{query.text!r} -> {outcome.matched}/{len(query.songs)} song(s), "
                f"{outcome.requests} request(s)"
            )
            if args.verbose:
                for position, song in enumerate(query.songs):
                    links = outcome.hits.get(position, [])
                    sample = links[0]["download_url"] if links else "-"
                    print(f"        {song.artist} - {song.name} :: {len(links)} link(s) {sample}")

            persist()

            if outcome.truncated and budget.exhausted:
                print(f"! Request budget of {budget.limit} reached; stopping.")
                break
    except KeyboardInterrupt:
        interrupted = True
        print("\n! Interrupted - keeping the results collected so far.")
    except ApiError as exc:
        interrupted = True
        print(f"\n! {exc}")
        print("! Stopping early - keeping the results collected so far.")

    persist()

    print("\nSummary")
    print("-------")
    print(f"Queries run   : {queries_done}/{len(queries_preview)}")
    if failed_queries:
        print(f"Queries skipped: {failed_queries} (repeated API errors)")
    print(f"API requests  : {budget.used}")
    print(f"Songs found   : {found_songs}/{len(pool)}")
    print(f"Download links: {link_total}")
    if skipped_parts:
        print(f"Skipped links : {skipped_parts} (chart missing "
              f"{', '.join(require_parts)})")
    if loose_hits:
        print(f"Loose titles  : {loose_hits} hit(s) accepted after adding version words only")
    if loose_songs:
        preview = ", ".join(loose_songs[:10])
        print(f"\nOnly loosely matched ({len(loose_songs)}): {preview}"
              + (" ..." if len(loose_songs) > 10 else ""))
        print("Check those titles before downloading - the chart may be a different version.")
    print(f"Results file  : {results_path}")
    print(f"History file  : {history_path} ({len(history_index)} entries)")
    if unsearched:
        preview = ", ".join(f"{song.artist} - {song.name}" for song in unsearched[:10])
        print(f"\nNot searched ({len(unsearched)}): {preview}"
              + (" ..." if len(unsearched) > 10 else ""))
        print("These searches did not finish, so their history was left as it was.")
    if missing:
        preview = ", ".join(f"{song.artist} - {song.name}" for song in missing[:15])
        print(f"\nNot found ({len(missing)}): {preview}"
              + (" ..." if len(missing) > 15 else ""))
        print("Tip: songs missing from RhythmVerse simply do not exist there yet.")
    if interrupted:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
