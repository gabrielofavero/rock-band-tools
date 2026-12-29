"""Command line entry point."""

import argparse
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from io import TextIOWrapper
from pathlib import Path

from dotenv import dotenv_values

from .archive import Archive, Song
from .chart import write_cover, write_notes
from .con_package import build_con, repair_con_vocals
from .metadata import rb3_song_id, write_metadata


def _find_onyx(executable: str | None) -> str:
    if executable is not None:
        found = shutil.which(executable)
        if found is None:
            raise ValueError(f"Onyx CLI executable not found: {executable}")
        return found
    install = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "OnyxToolkit" / "onyx.exe"
    found = shutil.which("onyx") or shutil.which(str(install))
    if found is None:
        raise ValueError("Install the Onyx CLI or pass --onyx with the executable path.")
    return found


def _export(archive: Archive, song: Song, destination: Path, *, onyx: str | None = None) -> None:
    from .audio import decode_bank

    destination = destination.absolute()
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"Export path already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Magma strips dot-prefixed directories from the project path on Windows.
    temp_parent = destination.parent if onyx is None else None
    with tempfile.TemporaryDirectory(prefix="stage-tour-", dir=temp_parent) as temp:
        work_dir = Path(temp)
        output = work_dir / "song"
        output.mkdir()
        chart, bank = archive.read_song(song)
        playable = write_notes(chart, output / "notes.mid")
        if onyx is not None and not playable:
            raise ValueError("The chart has no supported playable parts for an RB3 CON.")
        write_cover(chart, output / "album.png")
        dll = archive.game_data / "Plugins" / "x86_64" / "fmodstudio.dll"
        decode_bank(bank, dll, work_dir, output)
        (output / "chart.stsg").write_bytes(chart)
        write_metadata(song, output, playable)
        if onyx is None:
            output.rename(destination)
        else:
            build_con(onyx, output / "song.yml", destination)


def _select_song(archive: Archive) -> Song:
    if not sys.stdin.isatty():
        raise ValueError("Pass a song ID or title when running export without a terminal.")
    songs = sorted(archive.songs.values(), key=lambda song: (song.title.casefold(), song.artist.casefold()))
    while True:
        query = input("Search by title, artist, or ID (Enter to browse): ").strip().casefold()
        matches = [
            song for song in songs
            if query in f"{song.title} {song.artist} {song.id}".casefold()
        ]
        if not matches:
            print("No matching songs.")
            continue
        for index, song in enumerate(matches, 1):
            print(f"{index:3}. {song.title} — {song.artist}")
        choice = input("Song number (Enter to search again): ").strip()
        if choice.isascii() and choice.isdecimal() and len(choice) <= len(str(len(matches))):
            index = int(choice)
            if 1 <= index <= len(matches):
                return matches[index - 1]
        if choice:
            print("Choose a number from the list.")


def main(argv: list[str] | None = None) -> int:
    if isinstance(sys.stdout, TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="stage-tour", description="List and export Stage Tour song assets.")
    configured_onyx = os.environ.get("ONYX")
    parser.add_argument(
        "--game-dir", type=Path, help="Override STAGE_TOUR_GAME_DIR for this invocation"
    )
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("list", help="List all song IDs, titles, and artists in songs.pac")
    export = subcommands.add_parser("export", help="Export an Onyx project or build an RB3 CON")
    export.add_argument("song", nargs="?", help="Song ID, exact title, or artist - title. Omit to open the picker.")
    export.add_argument("--format", choices=("onyx", "rb3con"), default="onyx", help="Output format (default: onyx)")
    export.add_argument(
        "--output", "-o", type=Path,
        help="Destination folder or CON file (default: exports/<song-id> or exports/<song-id>.rb3con)",
    )
    export.add_argument("--onyx", default=configured_onyx, help="Onyx CLI executable or path for RB3 CON output")
    convert = subcommands.add_parser("convert-chart", help="Generate notes.mid in an existing export")
    convert.add_argument("folder", type=Path, help="Export folder containing chart.stsg")
    build = subcommands.add_parser("build-con", help="Build a Stage Tour RB3 CON from an existing Onyx project")
    build.add_argument("project", type=Path, help="Onyx song.yml")
    build.add_argument("--output", "-o", type=Path, required=True, help="CON output path")
    build.add_argument("--onyx", default=configured_onyx or "onyx", help="Onyx CLI executable or path")
    repair = subcommands.add_parser("repair-con-vocals", help="Repack existing CONs with vocal glides restored")
    repair.add_argument("packages", type=Path, nargs="+", help="CON files or a folder containing CON files")
    repair.add_argument("--output", "-o", type=Path, required=True, help="Folder for repaired CON copies")
    repair.add_argument("--onyx", default=configured_onyx or "onyx", help="Onyx CLI executable or path")
    args = parser.parse_args(argv)

    try:
        if args.command == "build-con":
            build_con(args.onyx, args.project, args.output)
            print(f"Wrote {args.output}")
            return 0
        if args.command == "convert-chart":
            output = args.folder / "notes.mid"
            if not write_notes((args.folder / "chart.stsg").read_bytes(), output):
                raise ValueError("The chart has no supported playable parts.")
            print(f"Wrote {output}")
            return 0
        game_dir = args.game_dir
        if game_dir is None:
            config = os.environ.get("STAGE_TOUR_GAME_DIR") or dotenv_values(".env").get("STAGE_TOUR_GAME_DIR")
            if not config:
                raise ValueError("Set STAGE_TOUR_GAME_DIR in .env or pass --game-dir.")
            game_dir = Path(config)
        archive = Archive(game_dir.expanduser())
        if args.command == "repair-con-vocals":
            packages = [
                package for path in args.packages
                for package in (sorted(path.iterdir()) if path.is_dir() else [path])
                if not package.is_dir()
            ]
            if not packages:
                raise ValueError("No CON files found")
            args.output.mkdir(parents=True, exist_ok=True)
            songs_by_id = {rb3_song_id(song): song for song in archive.songs.values()}
            repaired = slides = failed = 0
            for index, package in enumerate(packages, 1):
                try:
                    count = repair_con_vocals(args.onyx, package, args.output / package.name, archive, songs_by_id)
                except (OSError, ValueError, struct.error, subprocess.CalledProcessError) as error:
                    failed += 1
                    print(f"[{index}/{len(packages)}] FAILED {package.name}: {error}", file=sys.stderr, flush=True)
                    continue
                slides += count
                repaired += bool(count)
                print(f"[{index}/{len(packages)}] {package.name}: {count} glides repaired", flush=True)
            print(f"Repaired {slides} vocal glides in {repaired} CONs. {failed} failed.")
            return int(failed > 0)
        if args.command == "list":
            print("ID\tTITLE\tARTIST")
            for song in archive.songs.values():
                print(f"{song.id}\t{song.title}\t{song.artist}")
        else:
            song = archive.find(args.song) if args.song is not None else _select_song(archive)
            destination = args.output or Path("exports") / song.id
            onyx = None
            if args.format == "rb3con":
                destination = args.output or Path("exports") / f"{song.id}.rb3con"
                onyx = _find_onyx(args.onyx)
            _export(archive, song, destination, onyx=onyx)
            print(f"Exported {song.artist} - {song.title} to {destination}")
    except (EOFError, KeyboardInterrupt):
        print("\nExport cancelled.", file=sys.stderr)
        return 130
    except (OSError, RuntimeError, ValueError, KeyError, struct.error, subprocess.CalledProcessError) as error:
        print(f"stage-tour: {error}", file=sys.stderr)
        return 1
    return 0
