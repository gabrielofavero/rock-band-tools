"""Identify playable Rock Band MIDI notes by instrument and difficulty."""

from collections import Counter
from io import BytesIO

DIFFICULTIES = ("Easy", "Medium", "Hard", "Expert")
GEMS = {base + lane for base in (60, 72, 84, 96) for lane in range(-1, 6)}
STRINGS = {base + string for base in (24, 48, 72, 96) for string in range(6)}
VOCAL_PITCHES = set(range(36, 85))
MIDI_PARTS = {
    "PART GUITAR": ("Guitar", "guitar", GEMS),
    "PART BASS": ("Bass", "bass", GEMS),
    "PART DRUMS": ("Drums", "drum", GEMS),
    "PART DRUMS_2X": ("Drums", "drum", GEMS),
    "PART KEYS": ("Keys", "keys", GEMS),
    "PART REAL_GUITAR": ("Pro Guitar", "real_guitar", STRINGS),
    "PART REAL_GUITAR_22": ("Pro Guitar", "real_guitar", STRINGS),
    "PART REAL_BASS": ("Pro Bass", "real_bass", STRINGS),
    "PART REAL_BASS_22": ("Pro Bass", "real_bass", STRINGS),
    "PART RHYTHM": ("Rhythm Guitar", "rhythm", GEMS),
    "PART GUITAR COOP": ("Co-op Guitar", "guitar_coop", GEMS),
    "PART VOCALS": ("Vocals", "vocals", VOCAL_PITCHES),
    "HARM1": ("Vocals", "vocals", VOCAL_PITCHES),
    "HARM2": ("Harmony 2", "vocals", VOCAL_PITCHES),
    "HARM3": ("Harmony 3", "vocals", VOCAL_PITCHES),
}
STANDARD_GEMS = {60 + 12 * tier + lane: (tier, lane) for tier in range(4) for lane in range(5)}
PRO_STRINGS = {24 + 24 * tier + string: (tier, string) for tier in range(4) for string in range(6)}
PRO_KEYS_TIERS = {f"PART REAL_KEYS_{suffix}": tier for tier, suffix in enumerate("EMHX")}
for track_name in PRO_KEYS_TIERS:
    MIDI_PARTS[track_name] = ("Pro Keys", "real_keys", set(range(48, 73)))
PRO_KEYS_SHIFTS = {0, 2, 4, 5, 7, 9}
FRET_MARKERS = {60 + 12 * tier + marker: (tier, marker) for tier in range(4) for marker in (5, 6)}
PRO_STRING_MARKERS = {24 + 24 * tier + marker: (tier, marker) for tier in range(4) for marker in range(6, 11)}


def parse_midi(raw, mido):
    try:
        return mido.MidiFile(file=BytesIO(raw))
    except (EOFError, IndexError) as exc:
        raise ValueError("MIDI data ended inside a header or event.") from exc
    except mido.KeySignatureError as exc:
        raise ValueError(str(exc)) from exc


def chart_difficulties(raw, mido):
    return chart_signatures(parse_midi(raw, mido))


def chart_signatures(midi):
    charts = {}
    articulation = {}
    for track in midi.tracks:
        name = track.name.upper()
        part = MIDI_PARTS.get(name)
        if part is None:
            continue
        instrument, _, pitches = part
        pro_keys_tier = PRO_KEYS_TIERS.get(name)
        if name == "PART DRUMS_2X":
            instrument = "Drums (2x)"
        elif pitches is STRINGS:
            frets = 22 if name.endswith("_22") else 17
            instrument = f"{instrument} ({frets}-fret)"
        elif pitches is not GEMS and pro_keys_tier is None:
            continue

        tiers = charts.setdefault(instrument, [set() for _ in DIFFICULTIES])
        controls = articulation.setdefault(instrument, [Counter() for _ in DIFFICULTIES])
        is_drums = name in ("PART DRUMS", "PART DRUMS_2X")
        tick = 0
        for msg in track:
            tick += msg.time
            if msg.type not in ("note_on", "note_off"):
                continue
            start = msg.type == "note_on" and bool(msg.velocity)
            if pro_keys_tier is not None:
                if start and msg.note in PRO_KEYS_SHIFTS:
                    controls[pro_keys_tier][tick, "shift", msg.note] += 1
                if msg.note not in pitches:
                    continue
                tier, lane = pro_keys_tier, msg.note
            elif pitches is STRINGS:
                if msg.note in PRO_STRING_MARKERS:
                    tier, marker = PRO_STRING_MARKERS[msg.note]
                    controls[tier][tick, "marker", marker, start, msg.channel] += 1
                if msg.note not in PRO_STRINGS or msg.channel not in (0, 2, 3, 4, 5, 6):
                    continue
                tier, lane = PRO_STRINGS[msg.note]
                if start:
                    tiers[tier].add((tick, lane, msg.velocity, msg.channel))
                else:
                    controls[tier][tick, "end", lane, msg.channel] += 1
                continue
            elif msg.note in STANDARD_GEMS:
                tier, lane = STANDARD_GEMS[msg.note]
            else:
                if not is_drums and name != "PART KEYS" and msg.note in FRET_MARKERS:
                    tier, marker = FRET_MARKERS[msg.note]
                    controls[tier][tick, "marker", marker, start] += 1
                continue
            if start:
                tiers[tier].add((tick, lane))
            elif not is_drums:
                controls[tier][tick, "end", lane] += 1
    return charts, articulation


def chart_findings(charts, articulation):
    for instrument, tiers in charts.items():
        if not any(tiers):
            continue
        for tier, (difficulty, notes) in enumerate(zip(DIFFICULTIES, tiers)):
            fields = {"instrument": instrument, "difficulty": difficulty}
            if not notes:
                yield {"issue": "missing_difficulty", **fields, "details": "No playable notes."}
                continue
            matches = [higher for higher in range(len(tiers) - 1, tier, -1) if notes == tiers[higher]]
            if not matches:
                continue
            controls = articulation[instrument]
            identical = next((higher for higher in matches if controls[tier] == controls[higher]), None)
            if identical is not None:
                issue = "duplicate_difficulty"
                higher = identical
                details = f"Same playable notes and articulation ({len(notes):,} notes)."
            else:
                issue = "same_note_placements"
                higher = matches[0]
                details = f"Same note starts and lanes ({len(notes):,} notes), with different releases or modifiers."
            yield {"issue": issue, **fields, "matching_difficulty": DIFFICULTIES[higher], "details": details}
