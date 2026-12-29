"""Regenerate copied Rock Band difficulty tiers on separate Xbox 360 CONs."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import hashlib
from io import BytesIO
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from verify.compare_dlc_libraries import _rank_duplicate_cons as comparator
from shared.onyx import set_rb3_target
from shared.rock_band_difficulty import DIFFICULTIES, chart_findings, chart_signatures


TRACKS = {
    "Guitar": "PART GUITAR",
    "Bass": "PART BASS",
    "Drums": "PART DRUMS",
    "Keys": "PART KEYS",
    "Pro Keys": "PART REAL_KEYS",
}


def csv_value(value):
    # The auditor prefixes cells that Excel could interpret as formulas.
    if value.startswith("'") and value[1:].lstrip().startswith(("=", "+", "-", "@")):
        return value[1:]
    return value


def read_targets(report, selected_files, instrument):
    targets = defaultdict(lambda: defaultdict(dict))
    with report.open(encoding="utf-8-sig", newline="") as source:
        rows = csv.DictReader(source)
        fields = {"issue", "file", "song_key", "instrument", "difficulty", "matching_difficulty"}
        if not fields.issubset(rows.fieldnames or ()):
            raise ValueError("Expected an audit CSV with difficulty findings.")
        for row in rows:
            if row["issue"] != "duplicate_difficulty":
                continue
            file = Path(csv_value(row["file"]))
            if selected_files and file not in selected_files:
                continue
            if instrument and row["instrument"] != instrument:
                continue
            if not file.parts or file.anchor or ".." in file.parts:
                raise ValueError(f"Invalid relative package path in CSV: {file}")
            key = csv_value(row["song_key"])
            tier = (row["instrument"], row["difficulty"])
            targets[file][key][tier] = row["matching_difficulty"]
    return targets


def midi_track(midi, instrument, difficulty):
    name = TRACKS[instrument]
    if instrument == "Pro Keys":
        name += "_" + "EMHX"[DIFFICULTIES.index(difficulty)]
    tracks = [track for track in midi.tracks if track.name.upper() == name]
    if len(tracks) != 1:
        raise ValueError(f"Expected one MIDI track named {name}, found {len(tracks)}.")
    return tracks[0]


def is_tier_note(msg, instrument, difficulty):
    if msg.type not in ("note_on", "note_off"):
        return False
    if instrument == "Pro Keys":
        # Each tier has its own track, including its range shifts.
        return msg.note in (0, 2, 4, 5, 7, 9) or 48 <= msg.note <= 72
    start = 60 + 12 * DIFFICULTIES.index(difficulty)
    lanes = 7 if instrument in ("Guitar", "Bass") else 5
    return start <= msg.note < start + lanes


def absolute_events(track):
    tick = 0
    for msg in track:
        tick += msg.time
        yield tick, msg


def replace_tier(track, instrument, difficulty, new_events=()):
    events = [(tick, msg) for tick, msg in absolute_events(track)
              if not is_tier_note(msg, instrument, difficulty)]
    end_tick, end = events[-1] if events else (0, None)
    if end is not None and end.type == "end_of_track":
        events.pop()
    events.extend(new_events)
    events.sort(key=lambda event: event[0])
    if end is not None and end.type == "end_of_track":
        events.append((max(end_tick, events[-1][0] if events else 0), end))
    track.clear()
    previous = 0
    for tick, msg in events:
        track.append(msg.copy(time=tick - previous))
        previous = tick


def serialize(midi):
    buffer = BytesIO()
    midi.save(file=buffer)
    return buffer.getvalue()


def clear_duplicates(midi, requested):
    charts, articulation = chart_signatures(midi)
    duplicates = {(row["instrument"], row["difficulty"]): row["matching_difficulty"]
                  for row in chart_findings(charts, articulation) if row["issue"] == "duplicate_difficulty"}
    eligible = {}
    unresolved = []
    for (instrument, difficulty), higher in requested.items():
        if duplicates.get((instrument, difficulty)) != higher:
            unresolved.append((instrument, difficulty, "The audit row no longer matches a confirmed duplicate."))
            continue
        tier = DIFFICULTIES.index(difficulty)
        if not charts[instrument][tier + 1] or not charts[instrument][-1]:
            unresolved.append((instrument, difficulty, "Needs Expert and a populated tier immediately above it."))
            continue
        eligible[instrument, difficulty] = higher
    for instrument, difficulty in eligible:
        replace_tier(midi_track(midi, instrument, difficulty), instrument, difficulty)
    return eligible, unresolved


def aligned_reduction(original, donor, instrument, difficulty, reference, generated, requested):
    original_charts, original_articulation = reference
    donor_charts, donor_articulation = generated
    original_tiers, original_controls = original_charts[instrument], original_articulation[instrument]
    donor_tiers, donor_controls = donor_charts[instrument], donor_articulation[instrument]
    def scale(tick):
        mapped, remainder = divmod(tick * original.ticks_per_beat, donor.ticks_per_beat)
        if remainder:
            raise ValueError("Onyx changed the MIDI resolution and the notes cannot align exactly.")
        return mapped

    def matching_offset(original_notes, donor_notes):
        if not original_notes or len(original_notes) != len(donor_notes):
            return None
        try:
            offset = min(note[0] for note in original_notes) - scale(min(note[0] for note in donor_notes))
            aligned = {(scale(tick) + offset, *note) for tick, *note in donor_notes}
        except ValueError:
            return None
        if aligned == original_notes:
            return offset
        return None

    tier = DIFFICULTIES.index(difficulty)
    higher_tiers = [i for i in range(tier + 1, len(DIFFICULTIES))
                    if (instrument, DIFFICULTIES[i]) not in requested]
    offsets = {offset for i in higher_tiers
               if (offset := matching_offset(original_tiers[i], donor_tiers[i])) is not None}
    use_shared_grid = not offsets
    if use_shared_grid:
        # Onyx may adjust the target instrument while leaving other Expert charts aligned.
        offsets = {
            offset for part, tiers in original_charts.items()
            if part != instrument and part in donor_charts and len({note[0] for note in tiers[-1]}) > 1
            if (offset := matching_offset(tiers[-1], donor_charts[part][-1])) is not None
        }
    if not offsets:
        raise ValueError("No unchanged note placements could anchor the Onyx MIDI.")
    if len(offsets) != 1:
        raise ValueError("Untouched higher tiers disagree on the Onyx MIDI offset.")
    offset = offsets.pop()

    reduced = {(scale(tick) + offset, *note) for tick, *note in donor_tiers[tier]}
    if use_shared_grid and not any(
        {note[0] for note in reduced} <= {note[0] for note in original_tiers[i]} for i in higher_tiers
    ):
        raise ValueError("Onyx placed reduced notes outside the original instrument's higher-tier timing grid.")
    controls = Counter({(scale(tick) + offset, *event): count
                        for (tick, *event), count in donor_controls[tier].items()})
    higher = zip(original_tiers[tier + 1:], original_controls[tier + 1:])
    if not reduced or any(reduced == notes and controls == markers for notes, markers in higher):
        raise ValueError("Onyx did not produce a distinct reduction.")

    events = [(scale(tick) + offset, msg)
              for tick, msg in absolute_events(midi_track(donor, instrument, difficulty))
              if is_tier_note(msg, instrument, difficulty)]
    if any(tick < 0 for tick, _ in events):
        raise ValueError("Onyx generated events before the original chart starts.")
    replace_tier(midi_track(original, instrument, difficulty), instrument, difficulty, events)
    original_tiers[tier] = reduced
    original_controls[tier] = controls


def transplant(original, donor, requested):
    original_charts, original_controls = chart_signatures(original)
    donor_charts, donor_controls = chart_signatures(donor)
    repaired = []
    unresolved = []
    for instrument, difficulty in sorted(requested, key=lambda pair: -DIFFICULTIES.index(pair[1])):
        try:
            if instrument not in donor_charts:
                raise ValueError("Onyx did not produce this instrument's chart.")
            aligned_reduction(original, donor, instrument, difficulty,
                              (original_charts, original_controls), (donor_charts, donor_controls), requested)
        except ValueError as exc:
            unresolved.append((instrument, difficulty, str(exc)))
        else:
            repaired.append((instrument, difficulty))
    return (serialize(original) if repaired else None), repaired, unresolved


def generate_reduction(onyx, source, work, index, song, raw, prepared, requested, mido, yaml):
    work.mkdir()
    project = work / "project"
    imported = comparator.run_tool([onyx, "import", str(source), "--index", str(index), "--to", str(project)])
    if f"[{song.base}]" not in imported.decode("utf-8", errors="replace").casefold().replace("\\", "/"):
        raise ValueError(f"Onyx did not confirm importing the expected song path {song.base}.")
    config = project / "song.yml"
    set_rb3_target(config, yaml)
    (project / "notes.mid").write_bytes(serialize(prepared))
    # Onyx applies reductions before Magma, audio processing, and CON packaging.
    donor = "gen/target/rb3/magma/notes.mid"
    comparator.run_tool([onyx, "debug", str(config), donor])
    # Onyx resolves the logical gen/ path into a versioned cache directory.
    outputs = list(project.glob("gen*/target/rb3/magma/notes.mid"))
    if len(outputs) != 1:
        raise ValueError(f"Expected one Onyx intermediate MIDI, found {len(outputs)}.")
    return transplant(mido.MidiFile(file=BytesIO(raw)), mido.MidiFile(outputs[0]), requested)


def failure_text(exc):
    if not isinstance(exc, subprocess.CalledProcessError):
        return comparator.error_text(exc) or type(exc).__name__
    command = exc.cmd[1] if isinstance(exc.cmd, (list, tuple)) and len(exc.cmd) > 1 else "CLI"
    logs = []
    for stream in (exc.stdout, exc.stderr):
        if stream:
            log = stream.decode("utf-8", errors="replace") if isinstance(stream, bytes) else stream
            log = log.strip()
            if log and log not in logs:
                logs.append(log)
    return "\n".join([f"Onyx {command} exited with code {exc.returncode}.", *logs])


def contents(folder):
    hashes = {}
    for path in folder.rglob("*"):
        if path.is_file():
            digest = hashlib.sha256()
            with path.open("rb") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(chunk)
            hashes[path.relative_to(folder)] = digest.hexdigest()
    return hashes


def publish_copy(package, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    staged = None
    try:
        with NamedTemporaryFile(prefix=".con-downchart-", dir=destination.parent, delete=False) as output:
            staged = Path(output.name)
            with package.open("rb") as source:
                shutil.copyfileobj(source, output, length=1024 * 1024)
        if os.name == "nt":
            staged.rename(destination)
        else:
            os.link(staged, destination)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def repair_package(source, requested, destination, onyx, mido, yaml):
    with TemporaryDirectory(prefix="con-downchart-") as temp:
        work = Path(temp)
        if destination is not None:
            # Keep Onyx's multiple reads and temporary files on the scratch drive.
            snapshot = work / "source" / source.name
            snapshot.parent.mkdir()
            shutil.copyfile(source, snapshot)
            source = snapshot
        files = comparator.PackageFiles(source, onyx, work)
        songs = files.checked(lambda: comparator.read_songs(files, allow_incomplete=True))
        updated = {}
        repaired = []
        unresolved = []
        for key, tiers in requested.items():
            matches = [(index, song) for index, song in enumerate(songs) if song.key == key]
            if len(matches) != 1:
                raise ValueError(f"The song key {key} no longer identifies one song.")
            index, song = matches[0]
            if not song.base or sum(other.base == song.base for other in songs) != 1:
                raise ValueError(f"The internal MIDI path is missing or shared by multiple songs for {key}.")
            name = song.base + ".mid"
            raw = files.checked(lambda: files.read(name))
            prepared = mido.MidiFile(file=BytesIO(raw))
            eligible, skipped = clear_duplicates(prepared, tiers)
            unresolved.extend((key, instrument, difficulty, reason)
                              for instrument, difficulty, reason in skipped)
            if destination is None:
                repaired.extend((key, instrument, difficulty) for instrument, difficulty in eligible)
            elif eligible:
                midi, changed, unchanged = generate_reduction(
                    onyx, source, work / f"song-{index}", index, song, raw, prepared, eligible, mido, yaml
                )
                repaired.extend((key, instrument, difficulty) for instrument, difficulty in changed)
                unresolved.extend((key, instrument, difficulty, reason)
                                  for instrument, difficulty, reason in unchanged)
                if midi is not None:
                    updated[name] = midi
        if destination is None or not updated:
            return repaired, unresolved

        files.extract()
        for name, midi in updated.items():
            files.extracted[name].write_bytes(midi)
        unpacked = work / "extracted"
        repacked = work / "repacked.con"
        comparator.run_tool([onyx, "stfs", str(unpacked), "--to", str(repacked)])
        with repacked.open("rb") as candidate:
            if candidate.read(4) != b"CON ":
                raise ValueError("Onyx repack did not produce an Xbox 360 CON.")
        verified = work / "verified"
        comparator.run_tool([onyx, "extract", str(repacked), "--to", str(verified)])
        if contents(unpacked) != contents(verified):
            raise ValueError("Onyx repack did not preserve the package contents.")
        publish_copy(repacked, destination)
        return repaired, unresolved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", required=True, type=Path, help="DLC library audited in the CSV")
    parser.add_argument("--report", default=ROOT / "audit_dlcs.csv", type=Path,
                        help="CSV from the DLC auditor (defaults to audit_dlcs.csv at the repo root)")
    parser.add_argument("--file", action="append", type=Path, help="relative package filename (repeatable)")
    parser.add_argument("--instrument", choices=TRACKS, help="repair only this instrument")
    parser.add_argument("--onyx", help="path to the Onyx executable")
    parser.add_argument("--jobs", type=int, default=1, help="packages to process in parallel (default: 1)")
    parser.add_argument("--build", type=Path, metavar="OUTPUT_DIR",
                        help="generate reductions and write Xbox 360 CON copies into OUTPUT_DIR")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be at least 1.")
    try:
        import mido
        import yaml
    except ImportError:
        parser.exit(1, "Install dependencies with python -m pip install mido PyYAML.\n")
    library = args.dir.resolve()
    if not library.is_dir():
        parser.error(f"DLC folder does not exist: {library}")
    output = args.build.resolve() if args.build else None
    if output is not None and output.is_relative_to(library):
        parser.error("Choose a build output directory outside the DLC library.")
    try:
        targets = read_targets(args.report, args.file, args.instrument)
        onyx = comparator.MIXER["find_onyx"](args.onyx) if output is not None or args.onyx else None
    except (OSError, ValueError, comparator.PackageError) as exc:
        parser.exit(1, f"{exc}\n")
    if not targets:
        parser.exit(1, "No matching duplicate difficulty findings.\n")

    def process(path, songs):
        messages = []
        skipped = 0
        supported = {}
        for key, tiers in songs.items():
            selected = {}
            for (instrument, difficulty), higher in tiers.items():
                if instrument not in TRACKS:
                    skipped += 1
                    messages.append(f"Skipped {path} [{key}] {instrument} {difficulty}: no supported Onyx reduction.")
                else:
                    selected[instrument, difficulty] = higher
            if selected:
                supported[key] = selected
        if not supported:
            return 0, skipped, 0, 0, 0, messages
        try:
            destination = output / path if output is not None else None
            if destination is not None:
                if not destination.resolve().is_relative_to(output):
                    raise ValueError(f"Output resolves outside its directory: {destination}")
                if destination.exists() or destination.is_symlink():
                    messages.append(f"Skipped {path}: output already exists at {destination}")
                    return 0, skipped, 0, 0, 1, messages
            repaired, unresolved = repair_package(library / path, supported, destination, onyx, mido, yaml)
            for key, instrument, difficulty, reason in unresolved:
                messages.append(f"Unchanged {path} [{key}] {instrument} {difficulty}: {reason}")
            if repaired:
                label = "Wrote" if destination is not None else "Ready"
                tiers_text = ", ".join(f"{instrument} {difficulty}" for _, instrument, difficulty in repaired)
                messages.append(f"{label} {destination or path}: {tiers_text}")
            return int(bool(repaired)), skipped, len(unresolved), 0, 0, messages
        except (OSError, ValueError, KeyError, IndexError, EOFError, struct.error, subprocess.SubprocessError,
                comparator.PackageError, mido.KeySignatureError, yaml.YAMLError) as exc:
            messages.append(f"Failed {path}: {failure_text(exc)}")
            return 0, skipped, 0, 1, 0, messages

    ready = skipped = failed = unresolved_count = existing_count = 0
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(process, path, songs) for path, songs in targets.items()]
        for future in as_completed(futures):
            built, unsupported, unresolved, failures, existing, messages = future.result()
            ready += built
            skipped += unsupported
            unresolved_count += unresolved
            failed += failures
            existing_count += existing
            for message in messages:
                print(message, file=sys.stderr if message.startswith("Failed ") else sys.stdout, flush=True)
    label = "built" if output is not None else "ready (dry run)"
    print(f"{ready:,} packages {label}, {skipped:,} unsupported tiers, {unresolved_count:,} unchanged tiers, "
          f"{existing_count:,} existing outputs, {failed:,} failed packages.")
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
