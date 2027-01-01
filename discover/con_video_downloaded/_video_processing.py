"""Align user-supplied video against the CON's audio timeline."""

import struct
import subprocess

from verify.compare_dlc_libraries._rank_duplicate_cons import (
    MIXER, PackageError, PackageFiles, read_vorbis_source, vorbis_channels,
)

SAMPLE_RATE = 11025
HOP = 220
WINDOW = 1024


def ffmpeg_run(ffmpeg, *arguments):
    command = [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-xerror", *arguments]
    result = subprocess.run(command, capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.decode("utf-8", errors="replace").strip() or "FFmpeg failed")
    return result.stdout


def read_mono(ffmpeg, path, np, *, input_options=(), pan=""):
    filters = f"{pan}aresample={SAMPLE_RATE}:first_pts=0"
    data = ffmpeg_run(ffmpeg, *input_options, "-i", str(path), "-map", "0:a:0",
                      "-vn", "-af", filters, "-ac", "1", "-f", "f32le", "pipe:1")
    return np.frombuffer(data, "<f4")


def read_con_mono(ffmpeg, package_path, song, onyx, scratch, np):
    files = PackageFiles(package_path, onyx, scratch)

    def read():
        name, ogg, offset, prefix = read_vorbis_source(files, song)
        count = vorbis_channels(prefix)
        groups, _ = MIXER["channel_map"](song.audio_map, count)
        selected = set().union(*(channels for group, channels in groups.items() if group != "crowd"))
        weights = MIXER["mix_weights"](song.audio_map, count, selected, np).sum(axis=1)
        if not weights.any():
            raise ValueError("The CON has no playable audio channels to match")
        # A uniform gain change does not affect the match. Leave headroom for the downmix.
        weights /= weights.sum()
        terms = "+".join(f"{gain:.9f}*c{channel}" for channel, gain in enumerate(weights) if gain)
        if offset is not None:
            ogg.write_bytes(files.read(name)[offset:])
        return ogg, f"pan=mono|c0={terms},"

    try:
        ogg, pan = files.checked(read)
    except (EOFError, KeyError, struct.error, PackageError, MIXER["MixError"]) as exc:
        raise ValueError(str(exc)) from exc
    return read_mono(ffmpeg, ogg, np, input_options=("-guess_layout_max", "0", "-c:a", "vorbis"), pan=pan)


def audio_features(samples, np):
    """Measure changes in normalized log energy across frequency bands."""
    if len(samples) < WINDOW or not np.isfinite(samples).all():
        raise ValueError("No usable audio to match")
    frames = np.lib.stride_tricks.sliding_window_view(samples, WINDOW)[::HOP]
    bins = np.searchsorted(np.fft.rfftfreq(WINDOW, 1 / SAMPLE_RATE),
                           [55, 100, 180, 320, 560, 1000, 1800, 3200, 5400])
    energy = np.empty((len(frames), len(bins) - 1))
    taper = np.hanning(WINDOW)
    for start in range(0, len(frames), 1024):
        spectrum = np.abs(np.fft.rfft(frames[start:start + 1024] * taper)) ** 2
        energy[start:start + len(spectrum)] = np.add.reduceat(spectrum, bins, axis=1)[:, :-1]
    floor = max(float(np.max(energy)) * 1e-7, 1e-10)
    log_energy = np.log(np.maximum(energy, floor))
    return np.maximum(np.diff(log_energy, axis=0), 0)


def estimate_offset(reference, video, np):
    """Return seconds to trim from the video, or a negative offset to pad."""
    reference = audio_features(reference, np)
    video = audio_features(video, np)
    frames_per_second = SAMPLE_RATE / HOP
    window = min(round(10 * frames_per_second), len(reference) // 5)
    if window < round(2 * frames_per_second) or len(video) < window:
        raise ValueError("Audio is too short for sync verification")

    # Each score compares one reference section with every possible video position.
    # Subtract and normalize local energy so loud dialogue alone cannot win a match.
    cumulative = np.vstack((np.zeros(video.shape[1]), np.cumsum(video, axis=0)))
    sums = cumulative[window:] - cumulative[:-window]
    power = np.concatenate(([0.0], np.cumsum(np.sum(video ** 2, axis=1))))
    norms = np.sqrt(np.maximum(power[window:] - power[:-window] - (sums ** 2).sum(axis=1) / window, 0))
    fft_size = 1 << (len(video) + window - 2).bit_length()
    video_fft = np.fft.rfft(video, n=fft_size, axis=0)
    offsets = []
    scores = []
    sections = []
    for section, fraction in enumerate((0.08, 0.28, 0.48, 0.68, 0.88)):
        start = round(fraction * (len(reference) - window))
        query = reference[start:start + window].copy()
        query -= query.mean(axis=0)
        scale = float(np.linalg.norm(query))
        if scale < 1e-6:
            continue
        query_fft = np.fft.rfft(query[::-1], n=fft_size, axis=0)
        dots = np.fft.irfft((video_fft * query_fft).sum(axis=1), n=fft_size)[window - 1:len(video)]
        similarity = np.divide(dots, norms * scale, out=np.zeros_like(dots), where=norms > 1e-6)
        best = int(np.argmax(similarity))
        radius = round(0.25 * frames_per_second)
        alternatives = np.concatenate((similarity[:max(best - radius, 0)], similarity[best + radius + 1:]))
        score = float(similarity[best])
        if score >= 0.55 and score - np.max(alternatives, initial=0) >= 0.06:
            offsets.append((best - start) / frames_per_second)
            scores.append(score)
            sections.append(section)

    if len(offsets) < 3 or sections[0] > 1 or sections[-1] < 3:
        raise ValueError(f"Could not verify sync across the song ({len(offsets)}/5 confident sections)")
    if max(offsets) - min(offsets) > 0.06:
        positions = ", ".join(f"{offset:+.3f}s" for offset in offsets)
        raise ValueError(f"Video timing changes across the song ({positions}); review for edits or drift")
    return float(np.median(offsets)), len(offsets), min(scores)


def render_video(ffmpeg, source, output, max_height, offset=None):
    filters = []
    if offset is not None:
        # Match the audio's container-relative timeline, including a delayed first video frame.
        filters.append("fps=fps=source_fps:start_time=0")
        if offset > 0:
            filters.extend((f"trim=start={offset:.6f}", "setpts=PTS-STARTPTS"))
        elif offset < 0:
            filters.append(f"tpad=start_duration={-offset:.6f}:color=black")
    if max_height:
        max_width = max_height * 16 // 9
        filters.append(f"scale=w='min({max_width},iw)':h='min({max_height},ih)'"
                       ":force_original_aspect_ratio=decrease:force_divisible_by=2")
    else:
        filters.append("pad=ceil(iw/2)*2:ceil(ih/2)*2")
    audio = ["-an"] if offset is not None else ["-map", "0:a:0?", "-c:a", "aac", "-b:a", "128k"]
    ffmpeg_run(ffmpeg, "-i", str(source), "-map", "0:V:0", "-vf", ",".join(filters), *audio,
               "-c:v", "libx264", "-crf", "22", "-preset", "fast", "-pix_fmt", "yuv420p",
               "-movflags", "+faststart", str(output))
