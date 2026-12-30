"""Convert Xbox 360 Rock Band songs to Rock Band 4 PC add-ons."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from time import sleep

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from shared.dta import fields, parse_dta_bytes, scalar
from shared.stfs import MAGICS
from shared.tool_paths import executable_default

TITLE_ID = "CUSA02084"
CONTENT_PREFIX = f"UP8802-{TITLE_ID}_00-"
ADDON_ID = r"[A-Z0-9]{16}"
SONG_EXTENSIONS = ("lipsync_ps4", "mogg", "mogg.dta", "moggsong", "rbmid_ps4", "rbsong", "songdta_ps4")
SOURCE_NAMES = {
    "rb1_dlc": "Rock Band 1 & 2 DLC",
    "rb2_dlc": "Rock Band 1 & 2 DLC",
    "rb3_dlc": "Rock Band 3 DLC",
    "rb4_dlc": "Rock Band 4 DLC",
    "rb1": "Rock Band",
    "rb2": "Rock Band 2",
    "rb3": "Rock Band 3",
    "lego": "LEGO Rock Band",
    "greenday": "Green Day Rock Band",
    "rbn": "Rock Band Network",
    "legacy_rbn": "Rock Band Network",
    "rbvr": "Rock Band VR",
    "ghwtdlc": "Guitar Hero World Tour DLC",
    "fnfestival": "Fortnite Festival",
    "ugc": "Customs",
    "ugc_plus": "Customs",
    "c3customs": "Customs",
}
FOLDER_PUBLISH_LOCK = Lock()


class ToolError(RuntimeError):
    pass


def run_tool(executable, work, *arguments):
    temp = work / "temp"
    temp.mkdir()
    result = subprocess.run(
        [executable, *arguments], cwd=work, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        encoding="utf-8", errors="replace",
        env={**os.environ, "TEMP": str(temp), "TMP": str(temp), "GHC_CHARENC": "UTF-8"},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise ToolError(
            f"{executable.name} {arguments[0]} exited with {result.returncode}.\n"
            f"{result.stdout.strip()}"
        )
    return result.stdout.strip()


def read_magic(path):
    with path.open("rb") as stream:
        return stream.read(4)


def inspect_con(onyx, source, work):
    work.mkdir()
    unpacked = work / "unpacked"
    run_tool(onyx, work, "extract", source, "--to", unpacked)
    songs = unpacked / "songs"
    audio = sorted(songs.rglob("*.mogg"))
    if not (songs / "songs.dta").is_file() or not audio:
        raise ValueError("The package needs songs/songs.dta and MOGG audio.")
    for mogg in audio:
        if read_magic(mogg) != b"\x0a\0\0\0":
            raise ValueError(f"Unsupported or protected MOGG audio in {mogg.relative_to(songs)}. "
                             "Provide a CON with readable, unencrypted audio.")
    return len(audio), songs / "songs.dta"


def embedded_origins(dta):
    songs = fields(parse_dta_bytes(dta.read_bytes()))
    return [scalar(info, "game_origin").strip().casefold()
            for body in songs.values() if "song" in (info := fields(body))]


def common_origin(dta):
    # RB4PC uses rb1_dlc for the DLC from both Rock Band 1 and Rock Band 2.
    origins = {"rb1_dlc" if origin == "rb2_dlc" else origin for origin in embedded_origins(dta)}
    if len(origins) == 1:
        origin = origins.pop()
        if re.fullmatch(r"[a-z0-9]+(?:_[a-z0-9]+)*", origin) and len(origin) <= 17:
            return origin
    return ""


def rb3_target(config):
    try:
        import yaml
    except ImportError as exc:
        raise ToolError("Install PyYAML with python -m pip install PyYAML to stage a song.") from exc

    text = config.read_text(encoding="utf-8-sig")
    try:
        project = yaml.compose(text)
    except yaml.YAMLError as exc:
        raise ToolError(f"Onyx produced invalid song YAML.\n{exc}") from exc
    if not isinstance(project, yaml.MappingNode):
        raise ToolError("Onyx did not import a song project.")
    targets = next((value for key, value in project.value if key.value == "targets"), None)
    if not isinstance(targets, yaml.MappingNode):
        raise ToolError("Onyx did not import any build targets.")
    choices = {key.value: value for key, value in targets.value}
    for name in ("rb3", "rb3-2x"):
        target = choices.get(name)
        if not isinstance(target, yaml.MappingNode) or target.flow_style:
            continue
        # Keep the imported song ID and other target options, and avoid YAML scalar coercion.
        for key, value in target.value:
            if key.value == "magma":
                text = text[:value.start_mark.index] + "false" + text[value.end_mark.index:]
                break
        else:
            start = target.start_mark.index
            text = text[:start] + "magma: false\n" + " " * target.start_mark.column + text[start:]
        config.write_text(text, encoding="utf-8")
        return name
    raise ValueError("Onyx did not import an RB3 target.")


def stage_con(onyx, source, work, pkg_origin=""):
    project = work / "project"
    imported = work / "import"
    imported.mkdir()
    run_tool(onyx, imported, "import", source, "--to", project)
    target = rb3_target(project / "song.yml")
    build = work / "build"
    build.mkdir()
    staged = work / "staged_rb3con"
    run_tool(onyx, build, "build", project / "song.yml", "--target", target, "--to", staged)
    if read_magic(staged) != b"CON ":
        raise ToolError("Onyx did not produce an RB3 CON.")
    song_count, dta = inspect_con(onyx, staged, work / "check-stage")
    if song_count != 1:
        raise ToolError("The staged RB3 CON must contain one song.")
    if pkg_origin and embedded_origins(dta) != [pkg_origin]:
        # con2pkg reads the CON's DTA. Update only Onyx's generated, single-song copy.
        field = b"('game_origin' '" + pkg_origin.encode("ascii") + b"')"
        updated, changed = re.subn(rb"\(\s*'?game_origin'?\s+[^()\r\n]+\)", field, dta.read_bytes())
        if changed != 1:
            raise ToolError("Could not restore the source in Onyx's staged songs.dta.")
        dta.write_bytes(updated)
        repack = work / "repack"
        repack.mkdir()
        staged = work / "staged_origin_rb3con"
        run_tool(onyx, repack, "stfs", dta.parent.parent, "--to", staged)
        if read_magic(staged) != b"CON ":
            raise ToolError("Onyx did not repack the staged CON with its original source.")
    return staged


def forge_pkg(forge, source, work):
    work.mkdir()
    output = work / "pkg"
    output.mkdir()
    log = run_tool(forge, work, "con2pkg", source, output)
    packages = list(output.glob("*.pkg"))
    if len(packages) != 1:
        raise ToolError(f"ForgeTool produced {len(packages)} PKGs. Expected one.\n{log}")
    package = packages[0]
    with package.open("rb") as stream:
        header = stream.read(0x70)
    content_id = header[0x40:0x70].rstrip(b"\0")
    body_offset = int.from_bytes(header[0x20:0x28], "big")
    body_size = int.from_bytes(header[0x28:0x30], "big")
    if (header[:4] != b"\x7fCNT" or not re.fullmatch(CONTENT_PREFIX + ADDON_ID, package.stem)
            or content_id != package.stem.encode("ascii")
            or body_offset < len(header) or not body_size
            or body_offset + body_size > package.stat().st_size):
        raise ToolError(f"ForgeTool produced an invalid RB4 add-on header in {package.name}.")
    return package


def rb4_song_origin(song):
    with (song / f"{song.name}.songdta_ps4").open("rb") as stream:
        stream.seek(10)
        return stream.read(18).split(b"\0", 1)[0].decode("ascii", errors="replace").casefold()


def forge_folder(forge, source, work, origin):
    work.mkdir()
    output = work / "addons"
    output.mkdir()
    override = ("--origin", origin) if origin else ()
    log = run_tool(forge, work, "con2folder", "--16-char-id", *override, source, output)
    addons = [path for path in output.iterdir() if path.is_dir()]
    if len(addons) != 1:
        raise ToolError(f"ForgeTool produced {len(addons)} add-on folders. Expected one.\n{log}")
    addon = addons[0]
    sfo = addon / "sce_sys" / "param.sfo"
    metadata = sfo.read_bytes() if sfo.is_file() else b""
    content_id = (CONTENT_PREFIX + addon.name).encode("utf-8")
    if (not re.fullmatch(ADDON_ID, addon.name) or not metadata.startswith(b"\0PSF")
            or content_id + b"\0" not in metadata):
        raise ToolError(f"ForgeTool produced an invalid RB4 add-on folder: {addon.name}.")
    songs = addon / "songs"
    song_folders = [path for path in songs.iterdir() if path.is_dir()] if songs.is_dir() else []
    if not song_folders:
        raise ToolError(f"ForgeTool produced no songs in {addon.name}.")
    for song in song_folders:
        for extension in SONG_EXTENSIONS:
            asset = song / f"{song.name}.{extension}"
            if not asset.is_file() or not asset.stat().st_size:
                raise ToolError(f"ForgeTool produced no usable {asset.name} in {addon.name}.")
        if origin and rb4_song_origin(song) != origin:
            raise ToolError(f"ForgeTool did not preserve the source of {song.name}.")
    return addon


def addon_output(root):
    if root.name.upper() == TITLE_ID or root.parent.name.upper() == TITLE_ID:
        return root
    return root / TITLE_ID


def source_folder(addon):
    # The launcher groups an add-on by the first song's game_origin.
    song = next(iter(sorted(path for path in (addon / "songs").iterdir() if path.is_dir())))
    origin = rb4_song_origin(song)
    if not re.fullmatch(r"[a-z0-9_]+", origin):
        return "Customs"
    return SOURCE_NAMES.get(origin, origin.replace("_", " ").strip().title()) or "Customs"


def rename_export(staged, destination):
    # Windows can briefly hold a newly copied file open while scanning it.
    delays = (0.05, 0.1, 0.2, 0.4, 0.8)
    for delay in delays:
        try:
            staged.rename(destination)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            sleep(delay)
    staged.rename(destination)


def publish(built, output, export_format):
    if export_format == "folder":
        title_root = output
        if output.name.upper() == TITLE_ID:
            output /= source_folder(built)
        else:
            title_root = output.parent
    output.mkdir(parents=True, exist_ok=True)
    destination = output / built.name
    # Stage on the destination filesystem so the game can only see complete add-ons.
    with TemporaryDirectory(prefix=".rb4-publish-", dir=output) as temp:
        staged = Path(temp) / "export"
        try:
            if export_format == "folder":
                shutil.copytree(built, staged)
                with FOLDER_PUBLISH_LOCK:
                    locations = [title_root / built.name]
                    locations.extend(group / built.name for group in title_root.iterdir() if group.is_dir())
                    for location in locations:
                        if location.exists() or location.is_symlink():
                            raise ToolError(f"Add-on already exists: {location}")
                    rename_export(staged, destination)
            else:
                shutil.copyfile(built, staged)
                if os.name == "nt":
                    rename_export(staged, destination)
                else:
                    os.link(staged, destination)
        except FileExistsError as exc:
            raise ToolError(f"Output already exists: {destination}") from exc
    return destination


def convert(source, output, onyx, forge, export_format):
    forge_addon = forge_folder if export_format == "folder" else forge_pkg
    # Onyx's generated RB3 asset paths can exceed Windows path limits under addcont.
    with TemporaryDirectory(prefix="rb4-") as folder:
        work = Path(folder)
        original = work / "input_rb3con"
        shutil.copyfile(source, original)
        magic = read_magic(original)
        if magic not in MAGICS:
            raise ValueError("Expected an Xbox 360 CON, LIVE, or PIRS package.")
        song_count, dta = inspect_con(onyx, original, work / "check-input")
        origin = common_origin(dta)
        forge_options = (origin,) if export_format == "folder" else ()
        try:
            if export_format == "pkg" and magic != b"CON ":
                raise ToolError("ForgeTool's PKG command requires CON input.")
            built = forge_addon(forge, original, work / "direct", *forge_options)
            method = "direct"
        except ToolError as direct_error:
            if song_count != 1:
                raise ToolError(f"{direct_error}\nOnyx staging requires a single-song package.") from direct_error
            try:
                staged = stage_con(onyx, original, work, pkg_origin=origin if export_format == "pkg" else "")
                built = forge_addon(forge, staged, work / "retry", *forge_options)
            except (OSError, ValueError, ToolError) as stage_error:
                raise ToolError(f"Direct conversion failed.\n{direct_error}\n"
                                f"Onyx staging or retry failed.\n{stage_error}") from stage_error
            method = "Onyx-staged"
        return publish(built, output, export_format), method, song_count


def source_files(inputs, limit):
    sources = {}
    for path in inputs:
        path = path.expanduser().resolve(strict=True)
        if path.is_dir():
            children = sorted(path.iterdir(), key=lambda item: (item.name.casefold(), item.name))
            for child in children:
                if child.is_file() and read_magic(child) in MAGICS:
                    sources[child.resolve()] = None
                    if len(sources) == limit:
                        return list(sources)
        elif path.is_file():
            sources[path] = None
            if len(sources) == limit:
                return list(sources)
        else:
            raise ValueError(f"Expected a file or folder at {path}")
    return list(sources)


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("Enter a positive integer.")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path, help="STFS files or folders to scan, including extensionless CONs")
    parser.add_argument("-o", "--output-dir", required=True, type=Path, help="addcont root for folders, or a PKG destination")
    parser.add_argument("--format", choices=("folder", "pkg"), default="folder", help="export layout (default: folder)")
    parser.add_argument("--rb4pc", type=Path, help="RB4PC folder containing ForgeTool and Onyx")
    parser.add_argument("--forgetool", help="path to the ForgeTool executable")
    parser.add_argument("--onyx", help="path to the Onyx CLI")
    parser.add_argument("--limit", type=positive, help="maximum input packages to attempt")
    parser.add_argument("--jobs", type=positive, default=1, help="parallel conversions (default: 1)")
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="backslashreplace")

    local = Path(__file__).resolve().parent
    rb4pc = args.rb4pc.expanduser() if args.rb4pc else None
    bundled_onyx = sorted((rb4pc / "onyx").glob("**/onyx.exe")) if rb4pc else []
    onyx = shutil.which(args.onyx or (str(bundled_onyx[0]) if bundled_onyx else executable_default("ONYX", local)))
    bundled_forge = str(rb4pc / "forgetool" / "ForgeTool.exe") if rb4pc else ""
    forge = shutil.which(args.forgetool or bundled_forge or executable_default("FORGETOOL", local))
    if not onyx or not forge:
        missing = ", ".join(name for name, path in (("Onyx", onyx), ("ForgeTool", forge)) if not path)
        parser.error(f"{missing} not found. Set --rb4pc or pass the executable paths.")
    onyx, forge = Path(onyx).resolve(), Path(forge).resolve()
    try:
        sources = source_files(args.inputs, args.limit)
        if not sources:
            raise ValueError("No Xbox 360 song packages found.")
        output = args.output_dir.expanduser().resolve()
        if args.format == "folder":
            output = addon_output(output)
        output.mkdir(parents=True, exist_ok=True)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")

    successes = staged_count = songs = 0
    output_label = "add-on folder" if args.format == "folder" else "PKG"
    print(f"Converting {len(sources)} package(s) to {output_label}s in {output}", flush=True)
    with ThreadPoolExecutor(max_workers=args.jobs) as executor:
        pending = {
            executor.submit(convert, source, output, onyx, forge, args.format): source
            for source in sources
        }
        for number, result in enumerate(as_completed(pending), 1):
            source = pending[result]
            status = f"[{number}/{len(sources)}] {source.name}"
            try:
                destination, method, song_count = result.result()
            except (OSError, ValueError, ToolError) as exc:
                print(f"{status} | FAILED\n{exc}", flush=True)
                continue
            successes += 1
            staged_count += method == "Onyx-staged"
            songs += song_count
            name = f"{destination.parent.name}/{destination.name}" if args.format == "folder" else destination.name
            print(f"{status} | {method} | {name}", flush=True)
    failed = len(sources) - successes
    print(f"{successes} {output_label}(s), {songs} song(s), {staged_count} Onyx-staged, {failed} failed.", flush=True)
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
