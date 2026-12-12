"""Write source metadata and the corresponding Onyx project."""

import json
import math
import wave
from pathlib import Path
from zlib import crc32

from .archive import Song

_AUTHOR = "RedOctane Games"
SONG_SOURCE = "Stage Tour"
_GENRES = {
    "alt": "alternative",
    "alternative": "alternative",
    "blues": "blues",
    "doom": "metal",
    "emo": "emo",
    "funk": "rbsoulfunk",
    "glam": "glam",
    "grunge": "grunge",
    "hard rock": "rock",
    "heavy metal": "metal",
    "hip hop": "hiphoprap",
    "indie": "indierock",
    "industrial": "industrial",
    "jazz": "jazz",
    "k-rock": "rock",
    "melodeath": "metal",
    "metal": "metal",
    "metalcore": "metal",
    "new wave": "newwave",
    "nu metal": "numetal",
    "pop": "poprock",
    "post-punk": "punk",
    "power metal": "metal",
    "prog": "prog",
    "psychedelic": "rock",
    "punk": "punk",
    "r&b": "rbsoulfunk",
    "rap rock": "rock",
    "rock": "rock",
    "rockabilly": "rock",
    "ska": "ska",
    "synthwave": "electronic",
    "thrash": "metal",
}
_SOURCE_PARTS = {"guitar": "LeadGuitar", "bass": "RhythmGuitar", "drums": "ProDrums", "vocal": "Vocals"}
_AUDIO_FILES = {
    "guitar": "guitar.wav",
    "bass": "bass.wav",
    "drums": "drums.wav",
    "vocal": "vocals.wav",
}


def _genre(value: str | list[str] | None) -> str | None:
    tags = [value] if isinstance(value, str) else value or []
    for tag in tags:
        genre = _GENRES.get(tag.casefold().strip())
        if genre is not None:
            return genre
    return None


def _tier(difficulty: dict, part: str) -> int | None:
    values = difficulty.get(_SOURCE_PARTS[part], {})
    rating = values.get("Expert", values).get("Rating")
    if rating is None or rating <= 0:
        return None
    # Stage Tour's continuous score and RB3's seven browser tiers use different scales.
    return min(7, math.ceil(rating / 2))


def _write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _preview_seconds(milliseconds: int) -> float:
    # Onyx truncates back to milliseconds, so avoid landing below the source boundary.
    seconds = milliseconds / 1000
    return math.nextafter(seconds, math.inf) if milliseconds else 0


def rb3_song_id(song: Song) -> int:
    # Derive the numeric ID from the archive key so metadata changes do not affect it.
    return 1_000_000_000 + crc32(f"stage-tour:{song.id}".encode("utf-8")) % 1_000_000_000


def write_metadata(song: Song, output: Path, playable_parts: tuple[str, ...]) -> None:
    details = song.metadata["Song"]
    timing = song.metadata["Chart"]
    genre = _genre(details.get("Genre"))
    tiers = {part: _tier(song.metadata.get("Difficulty", {}), part) for part in playable_parts}
    fields = {
        "name": song.title,
        "artist": song.artist,
        "charter": _AUTHOR,
        "source": SONG_SOURCE,
        "album": details.get("Album"),
        "year": details.get("Year"),
        "track": details.get("AlbumTrack"),
        "genre": genre,
        "song_length": details.get("SongLength"),
        "preview_start_time": timing.get("PreviewStart"),
        "pro_drums": "true" if "drums" in playable_parts else None,
        **{f"diff_{'vocals' if part == 'vocal' else part}": tier - 1
           for part, tier in tiers.items() if tier is not None},
    }
    lines = ["[song]"]
    for name, value in fields.items():
        if value not in (None, ""):
            lines.append(f"{name} = {' '.join(str(value).splitlines())}")
    (output / "song.ini").write_text("\n".join(lines) + "\n", encoding="utf-8")
    _write_json(output / "stage-tour.json", {"id": song.id, "metadata": song.metadata})
    if playable_parts:
        _write_onyx_project(song, output, tiers, genre)


def _write_onyx_project(song: Song, output: Path, tiers: dict[str, int | None], genre: str | None) -> None:
    details = song.metadata["Song"]
    timing = song.metadata["Chart"]
    metadata = {
        "title": song.title,
        "artist": song.artist,
        "author": _AUTHOR,
        "album": details.get("Album"),
        "year": details.get("Year"),
        "track-number": details.get("AlbumTrack"),
        "genre": genre,
        "cover": details.get("Cover"),
    }
    if (output / "album.png").is_file():
        metadata["file-album-art"] = "album.png"
    start, end = timing.get("PreviewStart"), timing.get("PreviewEnd")
    if start is not None and start >= 0:
        metadata["preview-start"] = _preview_seconds(start)
        if end is not None and end > start:
            metadata["preview-end"] = _preview_seconds(end)

    parts = {}
    for part, tier in tiers.items():
        name, mode = {
            "guitar": ("grybo", {"fix-freeform": False}),
            "bass": ("grybo", {"fix-freeform": False}),
            "drums": ("drums", {"mode": "pro", "kicks": 1}),
            "vocal": ("vocal", {}),
        }[part]
        if tier is not None:
            mode["difficulty"] = {"tier": tier}
        parts[part] = {name: mode}
    gender = (details.get("VocalGender") or "").casefold()
    if gender in ("male", "female"):
        parts.setdefault("vocal", {"vocal": {}})["vocal"]["gender"] = gender

    audio = {}
    for name in ("song.wav", *_AUDIO_FILES.values()):
        path = output / name
        if path.is_file():
            with wave.open(str(path), "rb") as wav:
                audio[name] = {"file-path": name, "channels": wav.getnchannels()}
    plan = {"parts": {part: path for part, path in _AUDIO_FILES.items() if path in audio}}
    if "song.wav" in audio:
        plan["song"] = "song.wav"

    project = {
        "metadata": {name: value for name, value in metadata.items() if value not in (None, "")},
        "audio": audio,
        "parts": parts,
        "plans": {"stage-tour": plan},
        "targets": {"rb3": {"game": "rb3", "song-id": rb3_song_id(song), "encoding": "utf8"}},
    }
    # JSON is a YAML subset accepted by Onyx, so a YAML emitter is unnecessary.
    _write_json(output / "song.yml", project)
