"""Convert a single Clone Hero song ZIP to a Rock Band 3 Xbox 360 CON."""

import argparse
import os
from pathlib import Path, PureWindowsPath
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from shared.onyx import set_rb3_target


def extract_song(archive, folder):
    with ZipFile(archive) as source:
        files = [item for item in source.infolist()
                 if not item.is_dir() and "__MACOSX" not in item.filename.split("/")]
        song_inis = [item for item in files
                     if item.filename.rsplit("/", 1)[-1].casefold() == "song.ini"]
        if len(song_inis) != 1:
            raise ValueError(f"Expected one song.ini in the ZIP, found {len(song_inis)}.")
        song_dir = song_inis[0].filename.rpartition("/")[0]
        members = {}
        for item in files:
            parent, _, name = item.filename.rpartition("/")
            if parent != song_dir:
                continue
            key = name.casefold()
            if (not name or name.endswith((".", " ")) or PureWindowsPath(name).is_reserved()
                    or any(c in '<>:"\\|?*' or ord(c) < 32 for c in name)
                    or stat.S_ISLNK(item.external_attr >> 16)):
                raise ValueError(f"Unsupported ZIP member: {item.filename}")
            if key in members:
                raise ValueError(f"Duplicate filename in song folder: {name}")
            members[key] = name, item
        if not {"notes.mid", "notes.chart"} & members.keys():
            raise ValueError("The ZIP must contain notes.mid or notes.chart beside song.ini.")
        folder.mkdir()
        for key, (name, item) in members.items():
            if key in {"song.ini", "notes.mid", "notes.chart"}:
                name = key
            with source.open(item) as incoming, (folder / name).open("xb") as outgoing:
                shutil.copyfileobj(incoming, outgoing)


def run_onyx(onyx, *args):
    result = subprocess.run([onyx, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
    if result.returncode:
        raise ValueError(f"Onyx {args[0]} failed ({result.returncode}):\n{result.stdout.strip()}")


def convert(archive, output, onyx, yaml):
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"Output already exists: {output}")
    scratch = ROOT / "_work"
    scratch.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="clone-hero-zip-", dir=scratch) as temp:
        work = Path(temp)
        source = work / "source"
        project = work / "project"
        package = work / "song_rb3con"
        extract_song(archive, source)
        run_onyx(onyx, "import", str(source / "song.ini"), "--to", str(project))
        config = project / "song.yml"
        set_rb3_target(config, yaml)
        run_onyx(onyx, "build", str(config), "--target", "rb3", "--to", str(package))
        with package.open("rb") as stream:
            if stream.read(4) != b"CON ":
                raise ValueError("Onyx did not produce a CON package.")
        verified = work / "verified"
        run_onyx(onyx, "extract", str(package), "--to", str(verified))
        songs = verified / "songs"
        if not all(any(path.is_file() and path.stat().st_size for path in songs.glob(pattern))
                   for pattern in ("songs.dta", "*/*.mid", "*/*.mogg")):
            raise ValueError("The CON is missing song metadata, MIDI, or MOGG audio.")
        output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".clone-hero-con-", dir=output.parent) as staging:
            staged = Path(staging) / package.name
            shutil.copyfile(package, staged)
            if os.name == "nt":
                staged.rename(output)
            else:
                os.link(staged, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="ZIP containing one Clone Hero song")
    parser.add_argument("--output", type=Path, help="destination (defaults to ZIP stem plus _rb3con)")
    parser.add_argument("--onyx", help="path to the Onyx executable")
    args = parser.parse_args()
    try:
        import yaml
    except ImportError:
        parser.exit(1, "Install PyYAML with python -m pip install PyYAML.\n")
    configured = args.onyx or os.environ.get("ONYX")
    default_install = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "OnyxToolkit" / "onyx.exe"
    onyx = shutil.which(configured) if configured else shutil.which("onyx") or shutil.which(str(default_install))
    if not onyx:
        parser.exit(1, "Onyx CLI not found. Install it or provide --onyx PATH.\n")
    archive = args.archive.absolute()
    output = args.output.absolute() if args.output else archive.with_name(f"{archive.stem}_rb3con")
    try:
        convert(archive, output, onyx, yaml)
    except (OSError, BadZipFile, RuntimeError, ValueError, yaml.YAMLError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Wrote {output}")


if __name__ == "__main__":
    main()
