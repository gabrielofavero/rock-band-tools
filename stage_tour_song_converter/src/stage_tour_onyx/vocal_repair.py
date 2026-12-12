"""Remove the extra notes that older exports placed over vocal glides."""

import struct
from collections import Counter, defaultdict
from io import BytesIO

from .chart import Chart, TempoMap, _meta, _vlq, _vocal_events

_TRACK_HEADER = struct.Struct(">4sI")
_CONTINUATION = _meta(5, b"+")
_VOCALS = _meta(3, b"PART VOCALS")


def _read(stream: BytesIO, size: int) -> bytes:
    data = stream.read(size)
    if len(data) != size:
        raise ValueError("Truncated MIDI data")
    return data


def _read_vlq(stream: BytesIO) -> int:
    value = 0
    for _ in range(4):
        byte = _read(stream, 1)[0]
        value = (value << 7) | (byte & 127)
        if byte < 128:
            return value
    raise ValueError("Invalid MIDI variable-length value")


def _event(stream: BytesIO, running_status: int) -> tuple[bytes, int]:
    status = _read(stream, 1)[0]
    if status < 128:
        stream.seek(-1, 1)
        if not running_status:
            raise ValueError("Missing MIDI running status")
        status = running_status
    if status == 255:
        kind = _read(stream, 1)[0]
        return _meta(kind, _read(stream, _read_vlq(stream))), 0
    if status in (240, 247):
        data = _read(stream, _read_vlq(stream))
        return bytes((status,)) + _vlq(len(data)) + data, 0
    if not 128 <= status < 240:
        raise ValueError(f"Invalid MIDI status {status:#x}")
    length = 1 if status >> 4 in (12, 13) else 2
    return bytes((status,)) + _read(stream, length), status


def _events(track: bytes) -> list[tuple[int, bytes]]:
    stream = BytesIO(track)
    events = []
    time = running_status = 0
    while stream.tell() < len(track):
        time += _read_vlq(stream)
        message, running_status = _event(stream, running_status)
        events.append((time, message))
    return events


def _note(message: bytes, pitch: int, *, on: bool) -> bool:
    status = message[0] >> 4
    if status not in (8, 9) or message[1] != pitch:
        return False
    return (status == 9 and message[2] != 0) == on


def _repair_track(track: list[tuple[int, bytes]], chart: Chart, ppqn: int) -> tuple[bytes, int]:
    timing = TempoMap(chart)

    def scale(tick: int) -> int:
        return (tick * ppqn + chart.ppqn // 2) // chart.ppqn

    events_at = defaultdict(list)
    lyric_times = defaultdict(list)
    for index, (time, message) in enumerate(track):
        events_at[time].append(index)
        if message.startswith(b"\xff\x05") and message != _CONTINUATION:
            lyric_times[message].append(time)

    source_times = defaultdict(list)
    for time, message in _vocal_events(chart.vocals, timing):
        if message.startswith(b"\xff\x05") and message != _CONTINUATION:
            source_times[message].append(scale(time))
    # Onyx can prepend beats before the first playable note.
    offsets = Counter(
        lyric_times[lyric][0] - times[0] for lyric, times in source_times.items()
        if len(times) == 1 and len(lyric_times[lyric]) == 1
    )
    offset = offsets.most_common(1)[0][0] if offsets else 0

    removed = set()
    slides = 0
    for (time, flags), (following, target) in zip(chart.vocals.pitches, chart.vocals.pitches[1:]):
        if not flags & 128 or time in chart.vocals.lyrics or following <= time:
            continue
        start, end = scale(timing.tick(time)) + offset, scale(timing.tick(following)) + offset
        pitch = flags & 127
        on = [i for i in events_at[start] if _note(track[i][1], pitch, on=True)]
        off = [i for i in events_at[end] if _note(track[i][1], pitch, on=False)]
        lyric = [i for i in events_at[start] if track[i][1] == _CONTINUATION]
        previous_ends = any(_note(track[i][1], pitch, on=False) for i in events_at[start])
        next_begins = any(
            _note(track[i][1], target & 127, on=True) for i in events_at[end]
        )
        next_continues = any(track[i][1] == _CONTINUATION for i in events_at[end])
        if not (previous_ends and next_begins and next_continues):
            raise ValueError(f"Could not match the source vocal glide at MIDI tick {start}")
        if not on and not lyric:
            continue  # This glide is already fixed.
        if len(on) != 1 or len(off) != 1 or len(lyric) != 1:
            raise ValueError(f"Unexpected vocal events at MIDI tick {start}")
        removed.update((*on, *off, *lyric))
        slides += 1

    data = bytearray()
    previous = 0
    for index, (time, message) in enumerate(track):
        if index not in removed:
            data.extend(_vlq(time - previous) + message)
            previous = time
    return bytes(data), slides


def repair_vocal_midi(midi: bytes, chart: Chart) -> tuple[bytes, int]:
    stream = BytesIO(midi)
    magic, size = _TRACK_HEADER.unpack(_read(stream, _TRACK_HEADER.size))
    if magic != b"MThd" or size != 6:
        raise ValueError("Unexpected MIDI header")
    format_type, count, ppqn = struct.unpack(">HHH", _read(stream, size))
    if format_type != 1 or not 1 <= ppqn <= 0x7FFF:
        raise ValueError("Expected a format 1 MIDI with ticks per quarter note")
    updated = bytearray(midi[:stream.tell()])
    slides = 0
    found_vocals = False
    for _ in range(count):
        magic, length = _TRACK_HEADER.unpack(_read(stream, _TRACK_HEADER.size))
        if magic != b"MTrk":
            raise ValueError("Expected an MTrk chunk")
        data = _read(stream, length)
        if data.startswith(b"\0" + _VOCALS):
            if found_vocals:
                raise ValueError("Found multiple PART VOCALS tracks")
            found_vocals = True
            data, slides = _repair_track(_events(data), chart, ppqn)
        updated.extend(_TRACK_HEADER.pack(magic, len(data)) + data)
    if stream.read(1):
        raise ValueError("Unexpected data after MIDI tracks")
    if not found_vocals and any(
        flags & 128 and time not in chart.vocals.lyrics for time, flags in chart.vocals.pitches
    ):
        raise ValueError("MIDI is missing the PART VOCALS track")
    return (bytes(updated) if slides else midi), slides
