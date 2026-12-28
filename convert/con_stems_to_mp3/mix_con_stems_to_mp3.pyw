"""Mix Rock Band 3 CON stems into a tagged MP3 using Onyx and FFmpeg."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from threading import Thread


@dataclass(frozen=True)
class Preset:
    title: str
    album: str
    stem: str
    isolate: bool = False


PRESETS = {
    "drumless": Preset("Drumless Track", "Drumless Tracks", "drums"),
    "isolated-drums": Preset("Isolated Drums", "Isolated Drums", "drums", True),
    "isolated-vocals": Preset("Isolated Vocals", "Isolated Vocals", "vocals", True),
    "karaoke": Preset("Karaoke", "Karaoke", "vocals"),
}
INSTRUMENT_NAMES = {"drum": "drums", "vocal": "vocals", "key": "keys"}
STEMS = ("drums", "bass", "guitar", "vocals", "keys", "rhythm", "backing", "crowd")
TAG_FIELDS = {
    "name": "title",
    "artist": "artist",
    "album_name": "album",
    "album_artist": "album_artist",
    "album_track_number": "track",
    "album_disc_number": "disc",
    "genre": "genre",
    "year_released": "date",
    "composer": "composer",
}
TOKEN = re.compile(r"""\s+|;[^\r\n]*|[()]|"(?:\\.|[^"\\])*"|'[^']*'|[^\s();"'\x00]+""")

# For each Vorbis index, give its position in FFmpeg's native decoder output.
# This is the inverse of ff_vorbis_channel_layout_offsets in FFmpeg.
# Audio with more than eight channels is left in Vorbis order.
VORBIS_INDEXES = {
    3: (0, 2, 1),
    5: (0, 2, 1, 3, 4),
    6: (0, 2, 1, 4, 5, 3),
    7: (0, 2, 1, 5, 6, 4, 3),
    8: (0, 2, 1, 6, 7, 4, 5, 3),
}
SAMPLE_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)
MPEG1_BITRATES = (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
MPEG2_BITRATES = (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)


class MixError(Exception):
    pass


TOOL_OPTIONS = {}
if os.name == "nt" and sys.stdout is None:
    TOOL_OPTIONS = {"creationflags": subprocess.CREATE_NO_WINDOW, "stdin": subprocess.DEVNULL}


def parse_dta(path):
    return parse_dta_bytes(path.read_bytes())


def parse_dta_bytes(data):
    try:
        source = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        source = data.decode("cp1252", errors="replace")

    stack = [[]]
    pos = 0
    source = source.rstrip("\x00")
    while pos < len(source):
        match = TOKEN.match(source, pos)
        if match is None:
            raise MixError(f"Invalid songs.dta token at character {pos}.")
        token = match[0]
        pos = match.end()
        if token[0].isspace() or token.startswith(";"):
            continue
        if token == "(":
            form = []
            stack[-1].append(form)
            stack.append(form)
        elif token == ")":
            if len(stack) == 1:
                raise MixError("Unexpected closing parenthesis in songs.dta.")
            stack.pop()
        elif token.startswith('"'):
            stack[-1].append(re.sub(r'\\(["\\])', r'\1', token[1:-1]))
        else:
            stack[-1].append(token.strip("'") if token.startswith("'") else token)
    if len(stack) != 1:
        raise MixError("Unclosed form in songs.dta.")
    return stack[0]


def fields(forms):
    return {
        form[0].casefold(): form[1:]
        for form in forms
        if isinstance(form, list) and form and isinstance(form[0], str)
    }


def scalar(mapping, key):
    values = mapping.get(key, [])
    return values[0] if values and isinstance(values[0], str) else ""


def flatten(values):
    for value in values:
        if isinstance(value, list):
            yield from flatten(value)
        else:
            yield value


def select_song(files, song_selector):
    dta = files.get("songs/songs.dta")
    if dta is None:
        raise MixError("The package has no songs/songs.dta.")
    songs = {}
    for song_id, body in fields(parse_dta(dta)).items():
        info = fields(body)
        if "song" in info:
            songs[song_id] = info
    if not songs:
        raise MixError("No playable songs found in songs.dta.")
    if song_selector is not None:
        query = song_selector.casefold()
        matches = [
            info for key, info in songs.items()
            if query in (key, scalar(info, "song_id").casefold(), scalar(info, "name").casefold())
        ]
        if len(matches) == 1:
            return matches[0]
        reason = f"--song {song_selector!r} did not identify a unique song."
    elif len(songs) == 1:
        return next(iter(songs.values()))
    else:
        reason = "This package contains several songs."
    choices = ", ".join(f"{key} ({scalar(info, 'name')})" for key, info in songs.items())
    raise MixError(f"{reason} Use --song with one of these keys: {choices}.")


def run_tool(action, command):
    result = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", **TOOL_OPTIONS)
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise MixError(f"{action} failed. {detail or f'Exit status {result.returncode}.'}")
    return result.stdout


def find_onyx(explicit):
    configured = explicit or os.environ.get("ONYX")
    default_install = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "OnyxToolkit" / "onyx.exe"
    candidates = [configured] if configured else ["onyx", str(default_install)]
    for candidate in candidates:
        executable = shutil.which(candidate)
        if executable:
            return executable
    raise MixError("Onyx CLI not found. Install it or provide --onyx PATH.")


def unwrap_mogg(onyx, mogg, ogg):
    with mogg.open("rb") as source:
        header = source.read(8)
        if len(header) != 8:
            raise MixError("The MOGG header is truncated.")
        version, offset = struct.unpack("<II", header)
        if version == 0x0A:
            if not 20 <= offset <= mogg.stat().st_size - 4:
                raise MixError("The MOGG has an invalid Ogg offset.")
            source.seek(offset)
            if source.read(4) != b"OggS":
                raise MixError("The unencrypted MOGG has no Ogg stream at its data offset.")
            source.seek(offset)
            with ogg.open("wb") as target:
                shutil.copyfileobj(source, target)
            return
    run_tool("Unwrapping the MOGG", [onyx, "unwrap", str(mogg), "--to", str(ogg)])


def get_audio_format(ffprobe, ogg):
    output = run_tool("Reading Vorbis audio", [
        ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries",
        "stream=codec_name,channels,sample_rate", "-of", "json", str(ogg),
    ])
    streams = json.loads(output).get("streams", [])
    if not streams or streams[0].get("codec_name") != "vorbis":
        raise MixError("Onyx did not produce a Vorbis audio stream.")
    return int(streams[0]["channels"]), int(streams[0]["sample_rate"])


def channel_map(song, count):
    def indexes(values):
        try:
            result = {int(value) for value in flatten(values)}
        except ValueError as exc:
            raise MixError("songs.dta has an invalid audio channel index.") from exc
        if result - set(range(count)):
            raise MixError(f"songs.dta refers to channels outside the {count}-channel MOGG.")
        return result

    track_forms = song.get("tracks", [])
    if len(track_forms) == 1 and isinstance(track_forms[0], list) and (
        not track_forms[0] or isinstance(track_forms[0][0], list)
    ):
        track_forms = track_forms[0]
    groups = {
        INSTRUMENT_NAMES.get(name, name): indexes(values)
        for name, values in fields(track_forms).items()
    }
    crowd = groups.pop("crowd", set()) | indexes(song.get("crowd_channels", []))
    backing = groups.pop("backing", set())
    if any(name not in STEMS and channels for name, channels in groups.items()):
        raise MixError("songs.dta uses an unknown instrument channel assignment.")
    owners = Counter(channel for channels in groups.values() for channel in channels)
    backing |= set(range(count)) - owners.keys() - crowd
    shared = {channel for channel, owners_count in owners.items() if owners_count > 1} - crowd
    backing |= shared
    available = {name: channels - backing - crowd for name, channels in groups.items()}
    return {**available, "backing": backing - crowd, "crowd": crowd}, groups


def mix_weights(song, count, selected, np):
    def values(field, default):
        if field not in song:
            return default
        numbers = [float(value) for value in flatten(song[field])]
        if len(numbers) != count or not all(math.isfinite(number) for number in numbers):
            raise MixError(f"songs.dta {field} must contain {count} finite values.")
        return numbers

    default_pans = [(-1, 1)[index % 2] for index in range(count)] if count % 2 == 0 else [0] * count
    pans = values("pans", default_pans)
    levels = values("vols", [0] * count)
    weights = np.zeros((count, 2), dtype=np.float32)
    decoder_indexes = VORBIS_INDEXES.get(count, range(count))
    for index in selected:
        pan = pans[index]
        if not -1 <= pan <= 1:
            raise MixError(f"Audio channel {index} has a pan outside -1 to 1.")
        angle = (pan + 1) * math.pi / 4
        gain = 10 ** (levels[index] / 20)
        weights[decoder_indexes[index]] = gain * math.cos(angle), gain * math.sin(angle)
    return weights


def render_pcm(ffmpeg, ogg, pcm, weights, np):
    count = len(weights)
    channels_peak = np.zeros(count)
    cross_products = np.zeros((count, count))
    frames = 0
    mix_peak = 0.0
    command = [
        ffmpeg, "-nostdin", "-v", "error", "-xerror", "-guess_layout_max", "0",
        "-c:a", "vorbis", "-i", str(ogg), "-map", "0:a:0", "-f", "f32le", "pipe:1",
    ]
    with tempfile.TemporaryFile() as errors, pcm.open("wb") as rendered:
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors, **TOOL_OPTIONS) as proc:
            try:
                while data := proc.stdout.read(16384 * count * 4):
                    samples = np.frombuffer(data, "<f4").reshape(-1, count)
                    frames += len(samples)
                    channels_peak = np.maximum(channels_peak, np.max(np.abs(samples), axis=0))
                    # Detect repeated material across groups, including level changes.
                    subset = samples[::4].astype(np.float64)
                    cross_products += subset.T @ subset
                    stereo = samples @ weights
                    mix_peak = max(mix_peak, float(np.max(np.abs(stereo))))
                    rendered.write(stereo.astype("<f4", copy=False).tobytes())
            except BaseException:
                proc.kill()
                raise
            if proc.wait():
                errors.seek(0)
                detail = errors.read().decode("utf-8", errors="replace").strip()
                raise MixError(f"Could not decode the MOGG audio. {detail}")
    if not frames or not np.isfinite(channels_peak).all() or not math.isfinite(mix_peak):
        raise MixError("The MOGG contains no usable PCM audio.")
    order = list(VORBIS_INDEXES.get(count, range(count)))
    active = set(np.flatnonzero(channels_peak[order] > 0.0001))
    energy = np.sqrt(cross_products.diagonal())
    scale = np.outer(energy, energy)
    similarity = np.divide(np.abs(cross_products), scale, out=np.zeros_like(scale), where=scale > 0)
    return frames, mix_peak, active, similarity[np.ix_(order, order)]


def select_stems(args, preset, groups):
    include = set(groups) - {"crowd"}
    exclude = args.discard or set()
    required = set()
    if args.keep:
        include = required = args.keep
    if preset:
        required = {preset.stem}
        if preset.isolate:
            include = required
        else:
            exclude = exclude | required
    selected = include - exclude
    return selected, required


def check_stems(groups, declared, selected, required, removed, active, similarity):
    music = {
        name: channels & active
        for name, channels in groups.items()
        if name != "crowd" and channels & active
    }
    if len(music) < 2:
        raise MixError("No usable multitracks. The MOGG has fewer than two active music groups.")

    def independent(name):
        other_channels = set().union(
            *(channels for other, channels in music.items() if other != name)
        )
        channels = groups.get(name, set()) & active
        return any(
            all(similarity[channel, other] < 0.995 for other in other_channels)
            for channel in channels
        )

    if not any(independent(name) for name in music if name != "backing"):
        raise MixError("No usable multitracks. The instrument channels repeat the same audio.")
    for name in sorted(required):
        if not independent(name):
            raise MixError(f"No independently usable {name} stem was found.")
    for name in sorted(removed | required):
        shared = declared.get(name, set()) - groups.get(name, set())
        if shared & active:
            raise MixError(f"The {name} share audio channels with another track and cannot be controlled separately.")
    if not any(groups[name] & active for name in selected):
        raise MixError("The selected stems contain no audible audio.")


def mp3_settings(ogg, frames, source_rate, selected_channels, active):
    sample_rate = max((rate for rate in SAMPLE_RATES if rate <= source_rate), default=SAMPLE_RATES[0])
    # Vorbis has a single bit budget. Estimate the share carried by the kept,
    # active channels and select the highest supported CBR within that estimate.
    source_kbps = ogg.stat().st_size * 8 * source_rate / frames / 1000
    kept_kbps = source_kbps * len(selected_channels & active) / len(active)
    rates = MPEG1_BITRATES if sample_rate >= 32000 else MPEG2_BITRATES
    if sample_rate < 16000:
        rates = rates[:8]
    bitrate = max((rate for rate in rates if rate <= kept_kbps), default=rates[0])
    return sample_rate, bitrate


def make_tags(info, args, preset):
    tags = {tag: scalar(info, key) for key, tag in TAG_FIELDS.items()}
    tags = {key: value for key, value in tags.items() if value}
    if "genre" in tags:
        tags["genre"] = tags["genre"].replace("_", " ")
    if preset:
        if args.preset_tag == "album":
            tags["album"] = preset.album
        if args.preset_tag == "name":
            tags["title"] = f"{tags.get('title', args.package.stem)} - {preset.title}"
        if args.remove_track_number is None:
            tags.pop("track", None)
        tags.pop("disc", None)
    for key, value in args.tag:
        if value:
            tags[key] = value
        else:
            tags.pop(key, None)
    if args.remove_track_number:
        tags.pop("track", None)
    return tags


def default_output(tags, package, preset):
    title = tags.get("title", package.name)
    if preset and not title.endswith(f" - {preset.title}"):
        title += f" - {preset.title}"
    name = " - ".join(filter(None, (tags.get("artist"), title)))
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    if not name or name.partition(".")[0].upper() in {
        "CON", "PRN", "AUX", "NUL", *(f"{kind}{i}" for kind in ("COM", "LPT") for i in range(10)),
    }:
        name = f"Mix - {name}"
    return Path(f"{name}.mp3")


def cover_image(files, base, override, onyx, ffmpeg, temporary):
    decoded = temporary / "cover.png"
    if override is not None:
        run_tool("Reading cover image", [
            ffmpeg, "-nostdin", "-v", "error", "-i", str(override.resolve()),
            "-map", "0:v:0", "-frames:v", "1", "-update", "1", str(decoded),
        ])
        if not decoded.is_file():
            raise MixError("The cover override contains no readable image.")
        return decoded
    folder, _, name = base.rpartition("/")
    for suffix in (".png_xbox", ".png", ".jpg", ".jpeg"):
        cover = files.get(f"{folder}/gen/{name}_keep{suffix}")
        if cover is None:
            continue
        if suffix != ".png_xbox":
            return cover
        run_tool("Decoding cover art", [onyx, "unwrap", str(cover), "--to", str(decoded)])
        return decoded
    return None


def encode_mp3(ffmpeg, pcm, cover, output, tags, source_rate, sample_rate, bitrate, peak, *, replace_existing=False):
    command = [
        ffmpeg, "-nostdin", "-v", "error", "-f", "f32le", "-ar", str(source_rate),
        "-ac", "2", "-i", str(pcm),
    ]
    if cover is not None:
        command += ["-i", str(cover)]
    command += ["-map", "0:a:0", "-map_metadata", "-1", "-id3v2_version", "3"]
    if cover is not None:
        command += [
            "-map", "1:v:0", "-c:v", "copy", "-disposition:v", "attached_pic",
            "-metadata:s:v:0", "title=Album cover", "-metadata:s:v:0", "comment=Cover (Front)",
        ]
    command += [
        "-af", f"volume={min(1.0, 10 ** (-1 / 20) / peak):.12g}",
        "-c:a", "libmp3lame", "-ar", str(sample_rate), "-b:a", f"{bitrate}k",
    ]
    for key, value in tags.items():
        command += ["-metadata", f"{key}={value}"]
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".con-mixer-", dir=output.parent) as stage:
        staged = Path(stage) / "mix.mp3"
        run_tool("Encoding MP3", [*command, str(staged)])
        # Publish only after encoding succeeds, using a no-clobber operation by default.
        if replace_existing:
            staged.replace(output)
        elif os.name == "nt":
            staged.rename(output)
        else:
            os.link(staged, output)


def mix_package(args, np, *, output_dir=Path("."), include_preset=True, replace_existing=False):
    package = args.package.resolve()
    if not replace_existing and args.output is not None and args.output.exists():
        raise MixError(f"Output already exists: {args.output.absolute()}")
    with package.open("rb") as stream:
        if stream.read(4) not in (b"CON ", b"LIVE", b"PIRS"):
            raise MixError("The input is not an Xbox 360 CON/STFS package.")
    onyx = find_onyx(args.onyx)
    ffmpeg, ffprobe = (shutil.which(tool) for tool in ("ffmpeg", "ffprobe"))
    if not ffmpeg or not ffprobe:
        raise MixError("FFmpeg and FFprobe must both be on PATH.")
    if args.cover is not None and not args.cover.is_file():
        raise MixError(f"Cover image not found: {args.cover}")
    preset = PRESETS.get(args.preset)
    with tempfile.TemporaryDirectory(prefix="con-mixer-") as work:
        temporary = Path(work)
        extracted = temporary / "con"
        run_tool("Extracting the CON", [onyx, "extract", str(package), "--to", str(extracted)])
        files = {
            file.relative_to(extracted).as_posix().casefold(): file
            for file in extracted.rglob("*") if file.is_file()
        }
        info = select_song(files, args.song)
        song = fields(info["song"])
        base = scalar(song, "name").replace("\\", "/").casefold()
        mogg = files.get(f"{base}.mogg")
        if mogg is None:
            raise MixError("Could not find the song's MOGG at the path in songs.dta.")
        tags = make_tags(info, args, preset)
        filename_preset = preset if include_preset else None
        output = (args.output or output_dir / default_output(tags, args.package, filename_preset)).absolute()
        if not replace_existing and output.exists():
            raise MixError(f"Output already exists: {output}")
        if replace_existing and output.resolve() == package:
            raise MixError(f"The output path matches the source package: {output}")
        ogg = temporary / "audio.ogg"
        unwrap_mogg(onyx, mogg, ogg)
        count, source_rate = get_audio_format(ffprobe, ogg)
        groups, declared = channel_map(song, count)
        selected, required = select_stems(args, preset, groups)
        selected_channels = set().union(*(groups.get(name, set()) for name in selected))
        pcm = temporary / "mix.f32"
        weights = mix_weights(song, count, selected_channels, np)
        frames, peak, active, similarity = render_pcm(ffmpeg, ogg, pcm, weights, np)
        removed = args.discard or set()
        ranks = fields(info.get("rank", []))
        charted = {
            INSTRUMENT_NAMES.get(name, name)
            for name in ranks if scalar(ranks, name) not in ("", "0", "-1")
        }
        assigned = {name for name, channels in declared.items() if channels}
        required = required | (removed & (charted | assigned))
        check_stems(groups, declared, selected, required, removed, active, similarity)
        if peak <= 0.0001:
            raise MixError("The selected audio is silent after applying the song's channel levels.")
        sample_rate, bitrate = mp3_settings(ogg, frames, source_rate, selected_channels, active)
        cover = cover_image(files, base, args.cover, onyx, ffmpeg, temporary)
        encode_mp3(
            ffmpeg, pcm, cover, output, tags, source_rate, sample_rate, bitrate, peak,
            replace_existing=replace_existing,
        )
    return output, bitrate


def stem_list(value):
    names = [name.strip().casefold() for name in value.split(",")]
    names = {INSTRUMENT_NAMES.get(name, name) for name in names}
    if names - set(STEMS):
        raise argparse.ArgumentTypeError(f"Use comma-separated stems from {', '.join(STEMS)}.")
    return names


def tag_override(value):
    key, separator, text = value.partition("=")
    if not separator or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*", key):
        raise argparse.ArgumentTypeError("Use KEY=VALUE, such as album=Practice Mixes.")
    return key.lower(), text


def cli_main(argv=None):
    parser = argparse.ArgumentParser(
        description="Mix RB3CON stems into a tagged MP3. Requires Onyx CLI, FFmpeg, FFprobe and NumPy.",
        epilog=f"Stems: {', '.join(STEMS)}. Crowd is excluded unless explicitly kept. "
        "Presets omit track and disc numbers by default. "
        "MP3 bitrate is capped at 320 kbps and estimated from the selected channels' share of the Vorbis stream.",
    )
    parser.add_argument("package", type=Path, help="Xbox 360 CON package (extension optional)")
    parser.add_argument("-o", "--output", type=Path, help="output .mp3 path")
    parser.add_argument("--song", help="song key, ID, or title for a multi-song package")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preset", choices=PRESETS, help="use a built-in stem mix")
    mode.add_argument("--keep", type=stem_list, help="comma-separated stems to keep")
    parser.add_argument("--discard", type=stem_list, help="comma-separated stems to exclude")
    parser.add_argument(
        "--preset-tag", "--force-type", choices=("album", "name", "none"),
        help="put the preset label in the album, append it to the title, or omit it (default: album)",
    )
    track = parser.add_mutually_exclusive_group()
    track.add_argument("--remove-track-number", action="store_true", default=None, help="omit the track number tag")
    track.add_argument("--keep-track-number", dest="remove_track_number", action="store_false", help="retain the original track number")
    parser.add_argument(
        "--tag", action="append", type=tag_override, default=[], metavar="KEY=VALUE",
        help="override an MP3 tag. Repeat the option or use KEY= to remove a tag",
    )
    parser.add_argument("--cover", type=Path, help="override embedded album art with an image")
    parser.add_argument("--onyx", help="path to the Onyx command-line executable")
    args = parser.parse_args(argv)
    if args.preset_tag and not args.preset:
        parser.error("--preset-tag requires --preset")
    args.preset_tag = args.preset_tag or "album"
    if args.output is not None and args.output.suffix.lower() != ".mp3":
        parser.error("--output must end in .mp3")
    if args.keep and args.discard and args.keep & args.discard:
        parser.error("--keep and --discard overlap")
    preset = PRESETS.get(args.preset)
    if preset and preset.isolate and preset.stem in (args.discard or set()):
        parser.error("--discard includes the stem this preset isolates")
    try:
        import numpy as np
    except ImportError:
        parser.exit(1, "Error: NumPy is required. Install it with python -m pip install numpy.\n")
    try:
        output, bitrate = mix_package(args, np)
    except (MixError, OSError, ValueError, OverflowError) as exc:
        parser.exit(1, f"Error: {exc}\n")
    print(f"Created {output} ({bitrate} kbps).")
    return 0


MIX_CHOICES = {"Manual": None, **{preset.title: key for key, preset in PRESETS.items()}}


def export_batch(packages, output_dir, preset, keep, discard, events, *, include_preset, replace_existing):
    try:
        import numpy as np
    except ImportError:
        events.put(("NumPy is required. Install it with python -m pip install numpy.", "Export stopped"))
        return

    succeeded = 0
    for index, package in enumerate(packages, start=1):
        progress = f"Mixing {index} of {len(packages)}"
        events.put((f"{progress}: {package}", None))
        args = argparse.Namespace(
            package=package, output=None, song=None, preset=preset, keep=keep, discard=discard,
            preset_tag="album", remove_track_number=None, tag=[], cover=None, onyx=None,
        )
        try:
            output, bitrate = mix_package(
                args, np, output_dir=output_dir or package.parent,
                include_preset=include_preset, replace_existing=replace_existing,
            )
        except Exception as exc:
            events.put((f"Failed: {exc}", None))
        else:
            succeeded += 1
            events.put((f"Created {output} ({bitrate} kbps)", None))
    summary = f"Created {succeeded} of {len(packages)} MP3s"
    events.put((summary, summary))


class MixerWindow:
    def __init__(self, root):
        import tkinter as tk
        from tkinter import ttk
        from tkinter.scrolledtext import ScrolledText

        self.root = root
        self.events = Queue()
        self.running = False
        self.mix = tk.StringVar(value="Manual")
        self.stem_action = tk.StringVar(value="Exclude selected stems")
        self.stems = {stem: tk.BooleanVar() for stem in STEMS}
        self.destination = tk.StringVar(value="source")
        self.folder = tk.StringVar()
        self.include_preset = tk.BooleanVar(value=False)
        self.replace_existing = tk.BooleanVar(value=False)
        self.status = tk.StringVar(value="Ready")

        root.title("CON Mixer")
        root.minsize(620, 560)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)

        main = ttk.Frame(root, padding=12)
        main.grid(sticky="nsew")
        main.columnconfigure(0, weight=1)
        main.rowconfigure(0, weight=1)
        main.rowconfigure(4, weight=1)

        songs = ttk.LabelFrame(main, text="Song packages", padding=8)
        songs.grid(row=0, sticky="nsew")
        songs.columnconfigure(0, weight=1)
        songs.rowconfigure(0, weight=1)
        self.packages = tk.Listbox(songs, height=5, width=65, selectmode="extended", exportselection=False)
        self.packages.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(songs, orient="vertical", command=self.packages.yview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(songs, orient="horizontal", command=self.packages.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        self.packages.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        song_buttons = ttk.Frame(songs)
        song_buttons.grid(row=2, column=0, sticky="w", pady=(6, 0))
        ttk.Button(song_buttons, text="Add songs…", command=self.add_songs).pack(side="left", padx=(0, 6))
        ttk.Button(song_buttons, text="Remove selected", command=self.remove_songs).pack(side="left")

        mix = ttk.LabelFrame(main, text="Mix", padding=8)
        mix.grid(row=1, sticky="ew", pady=(8, 0))
        mix_picker = ttk.Combobox(mix, textvariable=self.mix, values=tuple(MIX_CHOICES), state="readonly")
        mix_picker.grid(row=0, column=0, sticky="w")
        mix_picker.bind("<<ComboboxSelected>>", self.update_mix)
        self.manual = ttk.Frame(mix)
        self.manual.grid(row=1, column=0, sticky="w", pady=(6, 0))
        for column, action in enumerate(("Exclude selected stems", "Keep only selected stems")):
            ttk.Radiobutton(self.manual, text=action, variable=self.stem_action, value=action).grid(
                row=0, column=column * 2, columnspan=2, sticky="w", padx=(0, 12),
            )
        for index, (stem, selected) in enumerate(self.stems.items()):
            row, column = divmod(index, 4)
            ttk.Checkbutton(self.manual, text=stem.title(), variable=selected).grid(
                row=row + 1, column=column, sticky="w",
            )

        output = ttk.LabelFrame(main, text="MP3 output", padding=8)
        output.grid(row=2, sticky="ew", pady=(8, 0))
        output.columnconfigure(0, weight=1)
        ttk.Radiobutton(
            output, text="Same folder as each song package", variable=self.destination,
            value="source", command=self.update_destination,
        ).grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(
            output, text="Choose a folder for all MP3s", variable=self.destination,
            value="folder", command=self.update_destination,
        ).grid(row=1, column=0, sticky="w")
        self.folder_entry = ttk.Entry(output, textvariable=self.folder)
        self.folder_entry.grid(row=2, column=0, sticky="ew", padx=(0, 6))
        self.browse = ttk.Button(output, text="Browse…", command=self.choose_folder)
        self.browse.grid(row=2, column=1, sticky="e")
        ttk.Checkbutton(output, text="Include preset in filename", variable=self.include_preset).grid(
            row=3, column=0, sticky="w", pady=(6, 0),
        )
        ttk.Checkbutton(output, text="Replace existing MP3s", variable=self.replace_existing).grid(
            row=4, column=0, sticky="w",
        )
        self.update_destination()

        actions = ttk.Frame(main)
        actions.grid(row=3, sticky="ew", pady=8)
        self.export = ttk.Button(actions, text="Export MP3s", command=self.start_export)
        self.export.pack(side="left")
        ttk.Label(actions, textvariable=self.status).pack(side="left", padx=8)
        self.log = ScrolledText(main, height=7, width=60, wrap="word", state="disabled")
        self.log.grid(row=4, sticky="nsew")

    def add_songs(self):
        from tkinter import filedialog

        paths = filedialog.askopenfilenames(
            parent=self.root, title="Select song packages",
            filetypes=(("All files (including extensionless packages)", "*"), ("RB3 CON packages", "*.rb3con")),
        )
        existing = {Path(path) for path in self.packages.get(0, "end")}
        for path in paths:
            package = Path(path)
            if package not in existing:
                self.packages.insert("end", str(package))
                existing.add(package)

    def remove_songs(self):
        for index in reversed(self.packages.curselection()):
            self.packages.delete(index)

    def update_mix(self, _event):
        if self.mix.get() == "Manual":
            self.manual.grid()
        else:
            self.manual.grid_remove()

    def update_destination(self):
        state = "normal" if self.destination.get() == "folder" else "disabled"
        self.folder_entry.configure(state=state)
        self.browse.configure(state=state)

    def choose_folder(self):
        from tkinter import filedialog

        path = filedialog.askdirectory(parent=self.root, title="Choose the MP3 output folder")
        if path:
            self.folder.set(path)

    def start_export(self):
        from tkinter import messagebox

        packages = [Path(path) for path in self.packages.get(0, "end")]
        if not packages:
            messagebox.showerror("No song packages", "Add at least one song package.", parent=self.root)
            return

        output_dir = None
        if self.destination.get() == "folder":
            folder = self.folder.get().strip()
            if not folder:
                messagebox.showerror("No output folder", "Choose an output folder.", parent=self.root)
                return
            output_dir = Path(folder).expanduser().absolute()

        preset = MIX_CHOICES[self.mix.get()]
        keep = discard = None
        if preset is None:
            selected = {stem for stem, checked in self.stems.items() if checked.get()}
            if self.stem_action.get() == "Keep only selected stems":
                if not selected:
                    messagebox.showerror("No stems selected", "Choose at least one stem to keep.", parent=self.root)
                    return
                keep = selected
            else:
                discard = selected

        self.running = True
        self.export.state(["disabled"])
        self.status.set("Exporting…")
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        Thread(
            target=export_batch, args=(packages, output_dir, preset, keep, discard, self.events),
            kwargs={"include_preset": self.include_preset.get(), "replace_existing": self.replace_existing.get()},
        ).start()
        self.root.after(100, self.read_events)

    def read_events(self):
        self.log.configure(state="normal")
        try:
            while True:
                message, summary = self.events.get_nowait()
                self.log.insert("end", message + "\n")
                if summary is not None:
                    self.status.set(summary)
                    self.running = False
                    self.export.state(["!disabled"])
        except Empty:
            pass
        self.log.see("end")
        self.log.configure(state="disabled")
        if self.running:
            self.root.after(100, self.read_events)

    def close(self):
        from tkinter import messagebox

        if self.running:
            messagebox.showinfo("Export in progress", "Wait for the export to finish before closing.", parent=self.root)
        else:
            self.root.destroy()


def gui_main():
    import tkinter as tk

    root = tk.Tk()
    MixerWindow(root)
    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        raise SystemExit(cli_main())
    gui_main()
