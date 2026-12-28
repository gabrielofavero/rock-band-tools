"""Convert the band tracks in a Stage Tour chart to MIDI."""

from __future__ import annotations

import re
import struct
from bisect import bisect_right
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

_STSG_VERSION = 0x018DD169
_STCT_VERSION = 0x018E6AED
_DIFFICULTY_BASES = (60, 72, 84, 96)
_STRUM = 0
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _song_chunk(data: bytes, record_offset: int) -> bytes:
    if len(data) < 56 or struct.unpack_from("<4sI", data) != (b"STSG", _STSG_VERSION):
        raise ValueError("Unsupported STSG song container")
    offset, size = struct.unpack_from("<QQ", data, record_offset)
    if not size:
        return b""
    if offset < 56 or offset + size > len(data):
        raise ValueError("Invalid STSG song asset bounds")
    return data[offset:offset + size]


def write_cover(data: bytes, output: Path) -> None:
    cover = _song_chunk(data, 8)
    if cover:
        if not cover.startswith(_PNG_SIGNATURE):
            raise ValueError("Unsupported STSG cover image format")
        with output.open("xb") as file:
            file.write(cover)


class Reader(BytesIO):
    def take(self, size: int) -> bytes:
        data = self.read(size)
        if len(data) != size:
            raise ValueError("Truncated Stage Tour chart")
        return data

    def byte(self) -> int:
        return self.take(1)[0]

    def uint(self) -> int:
        return struct.unpack("<I", self.take(4))[0]

    def varint(self) -> int:
        value = 0
        for shift in range(0, 35, 7):
            byte = self.byte()
            value |= (byte & 0x7F) << shift
            if byte < 128 and value <= 0xFFFFFFFF:
                return value
        raise ValueError("Invalid variable-length chart value")

    def time_value_pairs(self, read_value):
        time = 0
        for _ in range(self.uint()):
            time += self.varint()
            yield time, read_value()

    def spans(self, typed: bool = False):
        end = 0
        for _ in range(self.uint()):
            start = end + self.varint()
            end = start + self.varint()
            yield start, end, self.byte() if typed else 0


@dataclass(frozen=True)
class Note:
    start: int
    duration: int
    mask: int
    kind: int


@dataclass(frozen=True)
class FretTrack:
    power: list[tuple[int, int]]
    difficulties: list[list[Note]]


@dataclass(frozen=True)
class DrumTrack:
    power: list[tuple[int, int, int]]
    difficulties: list[list[tuple[int, int]]]


@dataclass(frozen=True)
class VocalTrack:
    phrases: list[tuple[int, int, int]]
    lyrics: dict[int, str]
    pitches: list[tuple[int, int]]
    percussion: list[int]
    sound_only: list[int]


@dataclass(frozen=True)
class Chart:
    ppqn: int
    tempos: dict[int, int]
    signatures: list[tuple[int, bytes]]
    sections: list[tuple[int, str]]
    lead: FretTrack
    groove: FretTrack
    drums: DrumTrack
    vocals: VocalTrack

    @classmethod
    def parse(cls, data: bytes) -> "Chart":
        source = Reader(_song_chunk(data, 24))
        if source.take(4) != b"STct" or source.uint() != _STCT_VERSION:
            raise ValueError("Unsupported STct chart version")
        ppqn = source.uint()
        if not 1 <= ppqn <= 0x7FFF:
            raise ValueError("Invalid chart ticks per quarter note")
        source.take(8)  # Compiled chart end time in microseconds

        def chunk() -> Reader:
            if source.take(4) != b"STtk":
                raise ValueError("Expected an STtk chart track")
            return Reader(source.take(source.uint()))

        sync = chunk()
        tempos = dict(sync.time_value_pairs(sync.uint))
        signatures = list(sync.time_value_pairs(lambda: sync.take(2)))
        if sync.read(1) or any(not 1 <= tempo <= 0xFFFFFF for tempo in tempos.values()):
            raise ValueError("Invalid sync track")
        tempos.setdefault(0, 500_000)
        chunk()  # Compiled beat markers
        section_track = chunk()
        sections = list(section_track.time_value_pairs(
            lambda: section_track.take(section_track.varint()).decode("utf-8")
        ))
        if section_track.read(1):
            raise ValueError("Unexpected practice section data")
        chunk()  # Stage and gameplay cues
        return cls(
            ppqn, tempos, signatures, sections,
            _read_fret_track(chunk()), _read_fret_track(chunk()), _read_drums(chunk()), _read_vocals(chunk()),
        )


def _read_fret_track(source: Reader) -> FretTrack:
    if not source.getbuffer():
        return FretTrack([], [[] for _ in _DIFFICULTY_BASES])
    power = [(start, end - start) for start, end, _ in source.spans()]
    for _ in range(3):
        list(source.spans())
    for _ in range(2):
        list(source.time_value_pairs(source.byte))

    difficulties = []
    for _ in _DIFFICULTY_BASES:
        time = 0
        notes = []
        for _ in range(source.uint()):
            time += source.varint()
            flags = source.byte()
            duration = source.varint()
            mask, kind = flags & 0x3F, flags >> 6
            if not mask or kind == 3:
                raise ValueError("Invalid five-fret note")
            notes.append(Note(time, duration, mask, kind))
        difficulties.append(notes)
    if source.read(1):
        raise ValueError("Unexpected trailing five-fret data")
    return FretTrack(power, difficulties)


def _read_drums(source: Reader) -> DrumTrack:
    if not source.getbuffer():
        return DrumTrack([], [[] for _ in _DIFFICULTY_BASES])
    power = list(source.spans())
    for _ in range(7):
        list(source.spans())
    list(source.time_value_pairs(lambda: source.take(5)))  # Animation cues
    for _ in range(2):
        list(source.time_value_pairs(source.byte))
    difficulties = []
    for _ in _DIFFICULTY_BASES:
        notes = list(source.time_value_pairs(lambda: source.take(2)))
        # The lane mask contains the four standard difficulties. The separate
        # modifier byte also carries Expert+ and performance-specific flags.
        difficulties.append([(time, lanes) for time, (lanes, _) in notes])
    list(source.time_value_pairs(source.byte))
    if source.read(1):
        raise ValueError("Unexpected trailing drum data")
    return DrumTrack(power, difficulties)


def _read_vocals(source: Reader) -> VocalTrack:
    if not source.getbuffer():
        return VocalTrack([], {}, [], [], [])
    phrases = list(source.spans(typed=True))
    list(source.spans())  # Auxiliary scoring windows
    list(source.spans())
    list(source.time_value_pairs(lambda: None))
    list(source.spans())
    list(source.spans())
    source.uint()  # Vocal range adjustment
    lyrics = dict(source.time_value_pairs(lambda: source.take(source.varint()).decode("utf-8")))
    pitches = list(source.time_value_pairs(source.byte))
    percussion = [time for time, _ in source.time_value_pairs(lambda: None)]
    sound_only = [time for time, _ in source.time_value_pairs(lambda: None)]
    # The final records contain mix and camera cues.
    for _ in range(source.uint()):
        source.take(17)
    if source.read(1):
        raise ValueError("Unexpected trailing vocal data")
    return VocalTrack(phrases, lyrics, pitches, percussion, sound_only)


def _note_span(events, pitch: int, start: int, end: int) -> None:
    if end > start:
        events.extend(((start, bytes((0x90, pitch, 96))), (end, bytes((0x80, pitch, 0)))))


def _drum_events(track: DrumTrack, timing: TempoMap) -> list[tuple[int, bytes]]:
    # RB drums share the standard colored gems and use 110–112 to mark toms.
    toms = {}
    events = []
    blip = max(1, timing.ppqn // 48)
    for base, notes in zip(_DIFFICULTY_BASES, track.difficulties, strict=True):
        gems = set()
        for time, mask in notes:
            start = timing.tick(time)
            gems.update((start, pad) for pad in range(2) if mask & (1 << pad))
            for pad in range(2, 5):
                tom = bool(mask & (1 << pad))
                cymbal = bool(mask & (1 << (pad + 3)))
                if tom or cymbal:
                    gems.add((start, pad))
                    # Tom markers are shared between difficulties. Expert wins
                    # where the source assigns the same color differently.
                    toms[start, pad] = tom
        for start, pad in sorted(gems):
            _note_span(events, base + pad, start, start + blip)
    for (start, pad), tom in toms.items():
        if tom:
            _note_span(events, 108 + pad, start, start + 1)
    for start, end, _ in track.power:
        _note_span(events, 116, timing.tick(start), timing.tick(end))
    return events


def _vocal_events(track: VocalTrack, timing: TempoMap) -> list[tuple[int, bytes]]:
    events = []
    phrases = [(timing.tick(start), timing.tick(end), kind) for start, end, kind in track.phrases]
    for index, (start, end, kind) in enumerate(phrases):
        # Magma rejects phrases shorter than one beat. Use spare time before the next phrase.
        minimum_end = start + timing.ppqn
        if index + 1 < len(phrases):
            minimum_end = min(minimum_end, phrases[index + 1][0])
        phrases[index] = (start, max(end, minimum_end), kind)
    phrase_ends = {end for _, end, _ in phrases}
    for (time_on, flags), (time_off, _) in zip(track.pitches, track.pitches[1:]):
        # A pitch event without a lyric marks the beginning of a glide.
        # Leave a gap there so the next note's "+" lyric connects the pitches.
        if not flags & 128 or time_on not in track.lyrics or time_off <= time_on:
            continue
        start = timing.tick(time_on)
        end = timing.tick(time_off)
        # Magma treats the endpoint of a phrase as outside the phrase.
        end = max(start + 1, end - (end in phrase_ends))
        pitch = flags & 127
        lyric = track.lyrics[time_on] or "+"
        if not pitch:
            lyric = lyric.rstrip("#") + "#"
        events.append((start, _meta(5, lyric.encode("latin-1", errors="replace"))))
        _note_span(events, pitch or 60, start, end)
    for start, end, kind in phrases:
        _note_span(events, 105, start, end)
        if kind == 1:
            _note_span(events, 116, start, end)
    for note, hits in ((96, track.percussion), (97, track.sound_only)):
        for time in hits:
            start = timing.tick(time)
            _note_span(events, note, start, start + 1)
    return events


class TempoMap:
    def __init__(self, chart: Chart):
        self.ppqn = chart.ppqn
        self.ticks = sorted(chart.tempos)
        self.tempos = [chart.tempos[tick] for tick in self.ticks]
        self.scaled_times = [0]
        for start, end, tempo in zip(self.ticks, self.ticks[1:], self.tempos):
            self.scaled_times.append(self.scaled_times[-1] + (end - start) * tempo)

    def tick(self, microseconds: int) -> int:
        time = microseconds * self.ppqn
        index = bisect_right(self.scaled_times, time) - 1
        tempo = self.tempos[index]
        return self.ticks[index] + (time - self.scaled_times[index] + tempo // 2) // tempo


def _vlq(value: int) -> bytes:
    if not 0 <= value <= 0x0FFFFFFF:
        raise ValueError("MIDI delta or message length exceeds its variable-length field")
    result = [value & 127]
    value >>= 7
    while value:
        result.append(128 | (value & 127))
        value >>= 7
    return bytes(reversed(result))


def _meta(kind: int, data: bytes) -> bytes:
    return bytes((255, kind)) + _vlq(len(data)) + data


def _midi_track(name: str, events: list[tuple[int, bytes]]) -> bytes:
    data = bytearray(b"\0" + _meta(3, name.encode("ascii")))
    previous = 0
    # Note-offs sort before note-ons at the same time.
    for tick, message in sorted(events):
        data.extend(_vlq(tick - previous) + message)
        previous = tick
    data.extend(b"\0\xff/\0")
    return struct.pack(">4sI", b"MTrk", len(data)) + data


def _instrument(track: FretTrack, timing: TempoMap) -> list[tuple[int, bytes]]:
    spans: dict[int, dict[int, int]] = {}

    def add(pitch: int, start: int, end: int) -> None:
        intervals = spans.setdefault(pitch, {})
        intervals[start] = max(intervals.get(start, 0), end)

    short_note = max(1, timing.ppqn // 48)
    for base, difficulty in zip(_DIFFICULTY_BASES, track.difficulties, strict=True):
        for note in difficulty:
            start = timing.tick(note.start)
            end = timing.tick(note.start + note.duration) if note.duration else start + short_note
            end = max(start + 1, end)
            for lane in range(6):
                if note.mask & (1 << lane):
                    # Onyx's Clone Hero MIDI input convention encodes opens at base - 1.
                    add(base + lane - 1, start, end)
            # The RB3 path uses forced HOPOs for tap notes as well as HOPOs.
            add(base + (6 if note.kind == _STRUM else 5), start, start + 1)

    for start_us, duration in track.power:
        start = timing.tick(start_us)
        add(116, start, max(start + 1, timing.tick(start_us + duration)))

    events = []
    for pitch, spans_by_start in spans.items():
        starts = sorted(spans_by_start)
        for index, start in enumerate(starts):
            end = spans_by_start[start]
            if index + 1 < len(starts):
                end = min(end, starts[index + 1])
            events.extend(((start, bytes((0x90, pitch, 96))), (end, bytes((0x80, pitch, 0)))))
    return events


def write_notes(data: bytes, output: Path) -> tuple[str, ...]:
    """Write the five-fret tracks and return the playable Onyx part names."""
    chart = Chart.parse(data)
    timing = TempoMap(chart)
    instruments = {
        part: _midi_track(name, _instrument(track, timing))
        for part, name, track in (
            ("guitar", "PART GUITAR", chart.lead),
            ("bass", "PART BASS", chart.groove),
        )
        if any(track.difficulties)
    }
    if any(chart.drums.difficulties):
        instruments["drums"] = _midi_track("PART DRUMS", _drum_events(chart.drums, timing))
    if chart.vocals.pitches or chart.vocals.percussion:
        instruments["vocal"] = _midi_track("PART VOCALS", _vocal_events(chart.vocals, timing))
    if not instruments:
        return ()
    sync = [(tick, _meta(0x51, tempo.to_bytes(3, "big"))) for tick, tempo in chart.tempos.items()]
    sync.extend((tick, _meta(0x58, signature + b"\x18\x08")) for tick, signature in chart.signatures)
    events = []
    for time, section in chart.sections:
        name = re.sub(r"[^a-z0-9]+", "_", section.casefold()).strip("_")
        if name:
            events.append((timing.tick(time), _meta(1, f"[prc_{name}]".encode("ascii"))))
    tracks = [_midi_track("TEMPO", sync), _midi_track("EVENTS", events), *instruments.values()]
    midi = struct.pack(">4sIHHH", b"MThd", 6, 1, len(tracks), chart.ppqn) + b"".join(tracks)
    with output.open("xb") as file:
        file.write(midi)
    return tuple(instruments)
