"""Edit Onyx Rock Band 3 CON contents without rebuilding the song."""

import hashlib
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

from .archive import Archive, Song
from .chart import Chart
from .metadata import SONG_SOURCE
from .vocal_repair import repair_vocal_midi

_SOURCE = b"'" + SONG_SOURCE.encode("ascii") + b"'"
_ORIGIN = re.compile(
    rb"(?m)^([ \t]*\((?:'game_origin'|game_origin)\s+)"
    rb"(?:'[^']*'|\"[^\"]*\"|[^\s()]+)(\s*\))"
)
_SONG_START = re.compile(rb"(?m)^\([ \t]*(?:\r?\n[ \t]+)?(?:'[^']+'|[^\s()]+)[ \t]*\r?\n")
_SONG_ID = re.compile(rb"\((?:'song_id'|song_id)\s+(\d+)\s*\)")


def _run_onyx(onyx: str, *args: str) -> None:
    # Give the Windows GUI build a pipe for CLI output.
    result = subprocess.run(
        [onyx, *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
    )
    if result.stdout:
        print(result.stdout, end="", file=sys.stderr if result.returncode else sys.stdout, flush=True)
    result.check_returncode()


def _set_source(dta: bytes) -> bytes:
    updated, count = _ORIGIN.subn(lambda match: match[1] + _SOURCE + match[2], dta)
    if count:
        return updated
    # Onyx writes one top-level form per song. Only insert when its location is unambiguous.
    songs = list(_SONG_START.finditer(dta))
    if len(songs) != 1:
        raise ValueError("Could not locate a song entry for the missing game_origin")
    start = songs[0].end()
    newline = b"\r\n" if dta[:start].endswith(b"\r\n") else b"\n"
    return dta[:start] + b"   ('game_origin' " + _SOURCE + b")" + newline + dta[start:]


def _contents(folder: Path) -> dict[Path, str]:
    hashes = {}
    for path in folder.rglob("*"):
        if path.is_file():
            with path.open("rb") as stream:
                hashes[path.relative_to(folder)] = hashlib.file_digest(stream, "sha256").hexdigest()
    return hashes


def _update_con(
    onyx: str, package: Path, edit: Callable[[Path], int], destination: Path | None = None,
) -> int:
    package = package.absolute()
    output = destination.absolute() if destination is not None else package
    if destination is not None and (output.exists() or output.is_symlink()):
        raise ValueError(f"CON already exists: {output}")
    with package.open("rb") as stream:
        if stream.read(4) != b"CON ":
            raise ValueError(f"Invalid CON header in {package}")
    with TemporaryDirectory(prefix=".stage-tour-con-", dir=output.parent) as temp:
        work = Path(temp)
        unpacked = work / "unpacked"
        _run_onyx(onyx, "extract", str(package), "--to", str(unpacked))
        songs = unpacked / "songs"
        if not any(songs.rglob("*.mid")) or not any(songs.rglob("*.mogg")):
            raise ValueError("CON is missing MIDI or MOGG audio")
        changes = edit(songs)
        if not changes:
            return 0

        repacked = work / "repacked.con"
        _run_onyx(onyx, "stfs", str(unpacked), "--to", str(repacked))
        with repacked.open("rb") as stream:
            if stream.read(4) != b"CON ":
                raise ValueError("Onyx repack did not produce a CON")
        verified = work / "verified"
        _run_onyx(onyx, "extract", str(repacked), "--to", str(verified))
        if _contents(unpacked) != _contents(verified):
            raise ValueError("Onyx repack changed the package contents")
        if destination is None:
            repacked.replace(package)
        else:
            repacked.rename(output)
        return changes


def set_con_source(onyx: str, package: Path) -> bool:
    """Update the package only after verifying the repack matches the edited contents."""
    def edit(songs: Path) -> int:
        metadata = songs / "songs.dta"
        original = metadata.read_bytes()
        updated = _set_source(original)
        if original == updated:
            return 0
        metadata.write_bytes(updated)
        return 1

    return bool(_update_con(onyx, package, edit))


def repair_con_vocals(
    onyx: str, package: Path, destination: Path, archive: Archive, songs_by_id: dict[int, Song],
) -> int:
    """Write a repaired copy if the package contains vocal glides to fix."""
    def edit(songs: Path) -> int:
        song_ids = _SONG_ID.findall((songs / "songs.dta").read_bytes())
        midis = list(songs.rglob("*.mid"))
        if len(song_ids) != 1 or len(midis) != 1 or int(song_ids[0]) not in songs_by_id:
            raise ValueError("Could not identify a single Stage Tour song in the CON")
        chart = Chart.parse(archive.read_chart(songs_by_id[int(song_ids[0])]))
        midi = midis[0]
        updated, slides = repair_vocal_midi(midi.read_bytes(), chart)
        if slides:
            midi.write_bytes(updated)
        return slides

    return _update_con(onyx, package, edit, destination)


def build_con(onyx: str, project: Path, destination: Path) -> None:
    """Build an RB3 project, then publish the verified, source-tagged CON."""
    destination = destination.absolute()
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"CON already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".stage-tour-build-", dir=destination.parent) as temp:
        built = Path(temp) / "song_rb3con"
        _run_onyx(onyx, "build", str(project.absolute()), "--target", "rb3", "--to", str(built))
        set_con_source(onyx, built)
        built.rename(destination)
