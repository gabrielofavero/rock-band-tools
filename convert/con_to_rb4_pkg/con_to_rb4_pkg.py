"""Convert Xbox 360 Rock Band songs to Rock Band 4 PC add-ons."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from filecmp import cmp
from hashlib import file_digest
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

from convert.con_to_rb4_pkg.milo import normalize_milo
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


class AddonConflict(ToolError):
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


MOGG_HEADER = b"\x0a\0\0\0"
BINK_ENCRYPTED_HEADER = b"KIBE"
BINK_HEADER_PREFIX = b"BIK"
# Set to False to reject encrypted MOGG audio and Bink video instead of decrypting
# them with Onyx. Useful for reimplementations that do not want to implement
# decryption: packages with encrypted media will then fail instead of converting.
ATTEMPT_ONYX_DECRYPTION = True
# Onyx decrypts MOGG versions 0x0B through 0x11 (RB1 through RB4-family formats).
ONYX_ENCRYPTED_MOGG_VERSIONS = frozenset(range(0x0B, 0x12))


def read_magic(path):
    with path.open("rb") as stream:
        return stream.read(4)


def mogg_version(header):
    return f"version 0x{int.from_bytes(header, 'little'):02X}" if len(header) == 4 else "truncated header"


def unpack_con(onyx, source, work):
    work.mkdir()
    unpacked = work / "unpacked"
    run_tool(onyx, work, "extract", source, "--to", unpacked)
    songs = unpacked / "songs"
    audio = sorted(songs.rglob("*.mogg"))
    if not (songs / "songs.dta").is_file() or not audio:
        raise ValueError("The package needs songs/songs.dta and MOGG audio.")
    return unpacked, audio, songs / "songs.dta"


def inspect_con(onyx, source, work):
    _, audio, dta = unpack_con(onyx, source, work)
    for mogg in audio:
        header = read_magic(mogg)
        if header != MOGG_HEADER:
            raise ValueError(f"Unsupported or protected MOGG audio ({mogg_version(header)}) in "
                             f"{mogg.relative_to(dta.parent)}. "
                             "Provide a CON with readable, unencrypted audio.")
    return len(audio), dta


def normalize_con_encryption(onyx, source, work):
    """Return a CON whose encrypted media ForgeTool can convert, decrypting it with Onyx."""
    unpacked, audio, dta = unpack_con(onyx, source, work)
    encrypted_moggs = []
    for mogg in audio:
        header = read_magic(mogg)
        if header == MOGG_HEADER:
            continue
        if len(header) != 4:
            raise ValueError(f"Unsupported or protected MOGG audio (truncated header) in "
                             f"{mogg.relative_to(dta.parent)}.")
        relative = mogg.relative_to(dta.parent)
        version = int.from_bytes(header, "little")
        if version not in ONYX_ENCRYPTED_MOGG_VERSIONS:
            raise ValueError(f"Unsupported or protected MOGG audio ({mogg_version(header)}) in {relative}. "
                             "Onyx can decrypt MOGG versions 0x0B through 0x11.")
        if not ATTEMPT_ONYX_DECRYPTION:
            raise ValueError(f"Encrypted MOGG audio ({mogg_version(header)}) in {relative} requires "
                             "decryption, but ATTEMPT_ONYX_DECRYPTION is disabled.")
        encrypted_moggs.append((mogg, relative, header))
    binks = []
    for bink in sorted(dta.parent.rglob("*.bik")):
        if read_magic(bink) != BINK_ENCRYPTED_HEADER:
            continue
        relative = bink.relative_to(dta.parent)
        if not ATTEMPT_ONYX_DECRYPTION:
            raise ValueError(f"Encrypted Bink video in {relative} requires decryption, "
                             "but ATTEMPT_ONYX_DECRYPTION is disabled.")
        binks.append((bink, relative))
    if not encrypted_moggs and not binks:
        return source, len(audio), dta, False
    for index, (mogg, relative, header) in enumerate(encrypted_moggs):
        ogg = work / f"audio-{index}.ogg"
        converted = work / f"audio-{index}.mogg"
        unwrap_work = work / f"unwrap-{index}"
        unwrap_work.mkdir()
        mogg_work = work / f"mogg-{index}"
        mogg_work.mkdir()
        try:
            run_tool(onyx, unwrap_work, "unwrap", mogg, "--to", ogg)
        except ToolError as unwrap_error:
            # Old C3 CON Tools packages can contain a bad keymask; Onyx can repair it.
            fix_work = work / f"fix-{index}"
            fix_work.mkdir()
            retry_work = work / f"unwrap-retry-{index}"
            retry_work.mkdir()
            try:
                run_tool(onyx, fix_work, "fix-mogg", mogg)
                run_tool(onyx, retry_work, "unwrap", mogg, "--to", ogg)
            except ToolError:
                raise ValueError(
                    f"Unsupported or protected MOGG audio ({mogg_version(header)}) in {relative}. "
                    f"Onyx could not normalize the audio.\n{unwrap_error}"
                ) from unwrap_error
        try:
            run_tool(onyx, mogg_work, "mogg", ogg, "--to", converted)
        except ToolError as exc:
            raise ValueError(
                f"Unsupported or protected MOGG audio ({mogg_version(header)}) in {relative}. "
                f"Onyx could not normalize the audio.\n{exc}"
            ) from exc
        output_header = read_magic(converted) if converted.is_file() else b""
        if output_header != MOGG_HEADER:
            raise ToolError(f"Onyx produced an unusable MOGG ({mogg_version(output_header)}) for {relative}.")
        converted.replace(mogg)
    for index, (bink, relative) in enumerate(binks):
        decrypted = work / f"video-{index}.bik"
        unwrap_work = work / f"unwrap-video-{index}"
        unwrap_work.mkdir()
        try:
            run_tool(onyx, unwrap_work, "unwrap", bink, "--to", decrypted)
        except ToolError as exc:
            raise ValueError(f"Onyx could not decrypt the Bink video in {relative}.\n{exc}") from exc
        if not decrypted.is_file() or read_magic(decrypted)[:3] != BINK_HEADER_PREFIX:
            raise ToolError(f"Onyx produced an unusable Bink video for {relative}.")
        decrypted.replace(bink)
    repack = work / "repack"
    repack.mkdir()
    repaired = work / "workable.con"
    run_tool(onyx, repack, "stfs", unpacked, "--to", repaired)
    if not repaired.is_file() or read_magic(repaired) != b"CON ":
        raise ToolError("Onyx did not repack the normalized CON.")
    return repaired, len(audio), dta, True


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


def forge_extracted(forge, source, work, output, origin, expected_songs, export_format):
    powershell = shutil.which("powershell.exe") or shutil.which("pwsh")
    if not powershell:
        raise ToolError("PowerShell is required to convert extracted songs with LibForge.")
    script = Path(__file__).with_name("forge_extracted_folder.ps1").resolve()
    override = ("-Origin", origin) if origin else ()
    expected = ("-ExpectedSongs", str(expected_songs)) if expected_songs is not None else ()
    return run_tool(Path(powershell), work, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                    "-File", script, forge.parent, source, output, "-Format", export_format, *override, *expected)


def forge_pkg(forge, source, work, origin="", *, expected_songs=None):
    work.mkdir()
    output = work / "pkg"
    output.mkdir()
    if source.is_dir():
        log = forge_extracted(forge, source, work, output, origin, expected_songs, "pkg")
    else:
        log = run_tool(forge, work, "con2pkg", source, output)
        if re.search(r"^Skipped song ", log, re.MULTILINE):
            raise ToolError(f"ForgeTool skipped songs while building the PKG.\n{log}")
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


def forge_folder(forge, source, work, origin, *, expected_songs=None):
    work.mkdir()
    output = work / "addons"
    output.mkdir()
    if source.is_dir():
        log = forge_extracted(forge, source, work, output, origin, expected_songs, "folder")
    else:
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
    if expected_songs is not None and len(song_folders) != expected_songs:
        raise ToolError(f"ForgeTool produced {len(song_folders)} of {expected_songs} songs in {addon.name}.\n{log}")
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


def same_addon(built, existing):
    if not existing.is_dir():
        return False
    built_files = {path.relative_to(built) for path in built.rglob("*") if path.is_file()}
    existing_files = {path.relative_to(existing) for path in existing.rglob("*") if path.is_file()}
    return built_files == existing_files and all(
        cmp(built / path, existing / path, shallow=False) for path in built_files
    )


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
                            if same_addon(staged, location):
                                return location, False
                            raise AddonConflict(f"Add-on ID is already in use: {location}")
                    rename_export(staged, destination)
            else:
                shutil.copyfile(built, staged)
                if os.name == "nt":
                    rename_export(staged, destination)
                else:
                    os.link(staged, destination)
        except FileExistsError as exc:
            raise ToolError(f"Output already exists: {destination}") from exc
    return destination, True


def rename_extracted_song(source, dta):
    audio, = dta.parent.rglob("*.mogg")
    old = audio.stem
    song_dir = audio.parent
    if song_dir.name != old or song_dir.parent != dta.parent or not old.isascii():
        raise ToolError(f"Cannot rename the extracted song at {audio.relative_to(dta.parent)}.")
    with source.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    new = f"c{digest[:12]}_{old[:16]}"
    original_path = f"songs/{old}/{old}".encode("ascii")
    updated_path = f"songs/{new}/{new}".encode("ascii")
    data = dta.read_bytes()
    if original_path not in data:
        raise ToolError(f"Cannot find the song path in songs.dta for {old}.")
    for asset in song_dir.rglob("*"):
        if asset.is_file() and asset.name.startswith((old + ".", old + "_")):
            asset.rename(asset.with_name(new + asset.name[len(old):]))
    song_dir.rename(song_dir.with_name(new))
    dta.write_bytes(data.replace(original_path, updated_path))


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
        original, song_count, dta, media_decrypted = normalize_con_encryption(onyx, original, work / "check-input")
        magic = read_magic(original)
        origin = common_origin(dta)
        forge_options = (origin,) if export_format == "folder" else ()
        validation = {"expected_songs": song_count}
        method = "Onyx-decrypted" if media_decrypted else "direct"
        try:
            if export_format == "pkg" and magic != b"CON ":
                raise ToolError("ForgeTool's PKG command requires CON input.")
            built = forge_addon(forge, original, work / "direct", *forge_options, **validation)
        except ToolError as direct_error:
            built = None
            failure = str(direct_error)
            try:
                normalized = sum(normalize_milo(path) for path in dta.parent.rglob("*.milo_xbox"))
                if normalized:
                    built = forge_addon(forge, dta.parent, work / "normalized", origin, **validation)
                    method = "MILO-normalized"
            except (OSError, ValueError, ToolError) as milo_error:
                failure += f"\nMILO normalization or retry failed.\n{milo_error}"
            if built is None:
                if song_count != 1:
                    raise ToolError(f"{failure}\nOnyx staging requires a single-song package.") from direct_error
                try:
                    staged = stage_con(onyx, original, work, pkg_origin=origin if export_format == "pkg" else "")
                    built = forge_addon(forge, staged, work / "retry", *forge_options, **validation)
                    if export_format == "folder":
                        dta = work / "check-stage" / "unpacked" / "songs" / "songs.dta"
                except (OSError, ValueError, ToolError) as stage_error:
                    raise ToolError(f"Direct conversion failed.\n{failure}\n"
                                    f"Onyx staging or retry failed.\n{stage_error}") from stage_error
                method = "Onyx-staged"

        try:
            destination, published = publish(built, output, export_format)
        except AddonConflict as conflict:
            if song_count != 1:
                raise
            try:
                rename_extracted_song(original, dta)
                built = forge_folder(forge, dta.parent, work / "renamed", origin, **validation)
                destination, published = publish(built, output, export_format)
            except (OSError, ValueError, ToolError) as exc:
                raise ToolError(f"{conflict}\nCould not export the song with a distinct ID.\n{exc}") from exc
            method += ", distinct ID"
        return destination, method if published else "already exported", song_count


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

    successes = staged_count = milo_count = decrypted_count = existing_count = songs = 0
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
            decrypted_count += method.startswith("Onyx-decrypted")
            staged_count += method.startswith("Onyx-staged")
            milo_count += method.startswith("MILO-normalized")
            existing_count += method == "already exported"
            songs += song_count if method != "already exported" else 0
            name = f"{destination.parent.name}/{destination.name}" if args.format == "folder" else destination.name
            print(f"{status} | {method} | {name}", flush=True)
    failed = len(sources) - successes
    print(f"{successes - existing_count} {output_label}(s), {songs} song(s), {decrypted_count} Onyx-decrypted, "
          f"{staged_count} Onyx-staged, {milo_count} MILO-normalized, {existing_count} already exported, "
          f"{failed} failed.", flush=True)
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
