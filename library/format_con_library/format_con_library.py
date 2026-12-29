"""Rename, audit, repair, and tag Xbox 360 Rock Band CON packages."""

import argparse
from collections import defaultdict
import os
from pathlib import Path
import runpy
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from library.add_con_explorer_metadata import _con_metadata as metadata
from repair.regenerate_con_difficulties.regenerate_con_difficulties import (
    TRACKS, failure_text, repair_package,
)
from verify.compare_dlc_libraries import _rank_duplicate_cons as comparator


def con_names(folder):
    for path in sorted(folder.iterdir(), key=lambda item: item.name.casefold()):
        if path.name.startswith(".") or path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as stream:
            if stream.read(4) == b"CON ":
                yield path.name


def chart_issues(songs):
    reasons = []
    targets = defaultdict(dict)
    for song, findings in songs:
        label = song.title or song.key
        for row in findings:
            issue = row["issue"]
            tier = row.get("instrument", ""), row.get("difficulty", "")
            if issue == "duplicate_difficulty" and tier[0] in TRACKS:
                targets[song.key][tier] = row["matching_difficulty"]
            elif issue in {"single_instrument_chart", "no_playable_chart", "unreadable_chart",
                           "missing_difficulty", "duplicate_difficulty"}:
                part = " ".join(value for value in tier if value)
                reasons.append(f"{label}: {issue.replace('_', ' ')}"
                               + (f" ({part})" if part else "")
                               + (f". {row['details']}" if row.get("details") else ""))
    return reasons, targets


def quarantine(source, bad, reasons, renamer):
    bad.mkdir(exist_ok=True)
    report = bad / "bad.txt"
    if report.is_symlink():
        raise ValueError(f"Expected a regular report file at {report}")
    old = report.read_text(encoding="utf-8") if report.exists() else ""
    destination = renamer["unique_backup_path"](bad, source.name, {os.path.normcase(report.name)})
    line = f"{destination.name}\t{' | '.join(reasons)}".replace("\r", " ").replace("\n", " ")
    staged = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=bad, delete=False) as pending:
            staged = Path(pending.name)
            pending.write(old.rstrip("\n") + "\n" if old else "")
            pending.write(line + "\n")
        renamer["_apply_collision"]([(source, destination)])
        try:
            staged.replace(report)
        except OSError:
            renamer["_apply_collision"]([(destination, source)])
            raise
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
    return destination


def format_library(folder, *, dry_run, onyx, mido, yaml):
    renamer = runpy.run_path(str(ROOT / "library/rename_dlc_by_artist_and_title/rename_dlc_by_artist_and_title.pyw"))
    auditor = runpy.run_path(str(ROOT / "verify/audit_con_library/audit_con_metadata_and_charts.pyw"))
    for name in ("bad", "bkp"):
        destination = folder / name
        if os.path.lexists(destination) and (not destination.is_dir() or destination.resolve() != destination):
            raise ValueError(f"Expected a regular folder at {destination}")

    selected = list(con_names(folder))
    if not selected:
        print("No Xbox 360 CON packages found.")
        return 0
    analyzer = metadata.Analyzer()
    analyzer.onyx = onyx
    bad_count = repaired_count = tagged_count = 0
    bad = folder / "bad"

    with TemporaryDirectory(prefix=".con-formatter-", dir=folder if not dry_run else None) as work:
        scratch = Path(work)
        if not dry_run:
            probe = scratch / "metadata-probe"
            probe.touch()
            metadata.save_metadata(probe, [{2: "CON formatter"}], notify=False)
            probe.unlink()
        files, rename_errors = renamer["rename_files"](
            folder, dry_run, False, selected=selected, onyx_path=onyx,
        )
        errors = len(rename_errors)
        failed_renames = {name for name, _ in rename_errors}
        for name, source in sorted(files.items()):
            if name in failed_renames:
                continue
            print(f"\n[Audit] {name}", flush=True)
            try:
                snapshot = metadata.package_snapshot(source)
                songs, issue, detail = auditor["inspect_package"](
                    source, scratch, onyx, mido, strict_tool_errors=True,
                )
                if issue or songs is None:
                    raise ValueError(detail or "Package changed during inspection.")
                reasons, targets = chart_issues(songs)
                if targets and not reasons:
                    if dry_run:
                        count = sum(len(tiers) for tiers in targets.values())
                        print(f"  Would attempt to repair {count} duplicate difficulties, then re-audit.")
                        continue
                    candidate = scratch / "repaired.con"
                    candidate.unlink(missing_ok=True)
                    changed, unresolved = repair_package(source, targets, candidate, onyx, mido, yaml)
                    if changed:
                        fixed, issue, detail = auditor["inspect_package"](
                            candidate, scratch, onyx, mido, strict_tool_errors=True,
                        )
                        if issue or fixed is None:
                            raise ValueError(f"Could not re-audit repaired copy. {detail}")
                        reasons, remaining = chart_issues(fixed)
                        targets = remaining
                    reasons.extend(
                        f"{key}: {instrument} {difficulty}: {reason}"
                        for key, instrument, difficulty, reason in unresolved
                        if (instrument, difficulty) in targets.get(key, {})
                    )
                    if targets and not reasons:
                        reasons.append("Duplicate difficulties remain after repair.")
                    if not reasons:
                        if metadata.package_snapshot(source) != snapshot:
                            raise ValueError("Original package changed during repair.")
                        backup = renamer["unique_backup_path"](folder / "bkp", source.name, set())
                        backup.parent.mkdir(exist_ok=True)
                        # Keep the original NTFS file, including its alternate data streams.
                        os.link(source, backup)
                        candidate.replace(source)
                        repaired_count += 1
                        print(f"  Repaired chart. Original backed up to {backup.relative_to(folder)}.")
                if reasons:
                    if dry_run:
                        print(f"  Would move to bad/: {' | '.join(reasons)}")
                    else:
                        if metadata.package_snapshot(source) != snapshot:
                            raise ValueError("Package changed during audit.")
                        destination = quarantine(source, bad, reasons, renamer)
                        print(f"  Moved to {destination.relative_to(folder)}. See bad/bad.txt.")
                    bad_count += 1
                    continue
                if dry_run:
                    print("  Would add Explorer metadata.")
                else:
                    _, results = metadata.add_metadata(source, analyzer, custom_package=False)
                    for _, notes in results:
                        for note in notes:
                            print(f"  Metadata note: {note}")
                    print("  Saved Explorer metadata.")
                    tagged_count += 1
            except (*auditor["ERRORS"], IndexError) as exc:
                errors += 1
                print(f"  Needs review: {failure_text(exc)}", file=sys.stderr, flush=True)
    if dry_run:
        print(f"\nPreview finished. {bad_count} packages would move to bad/. {errors} errors.")
    else:
        print(f"\nFinished. {repaired_count} repaired, {bad_count} moved to bad/, "
              f"{tagged_count} tagged, {errors} errors.")
    return int(bool(errors))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", required=True, type=Path, help="folder containing CON packages")
    parser.add_argument("--dry-run", action="store_true", help="preview without changing the library")
    parser.add_argument("--onyx", help="path to the Onyx CLI")
    args = parser.parse_args(argv)
    folder = args.dir.expanduser().resolve()
    if not folder.is_dir():
        parser.error(f"Folder not found: {folder}")
    if not args.dry_run and sys.platform != "win32":
        parser.error("Applying changes requires Windows and a volume that supports NTFS metadata streams.")
    try:
        import mido
        yaml = None
        if not args.dry_run:
            import yaml
    except ImportError:
        parser.exit(2, "Install the formatter dependencies with python -m pip install mido PyYAML.\n")
    try:
        onyx = comparator.MIXER["find_onyx"](args.onyx)
    except comparator.PackageError as exc:
        if args.onyx or not args.dry_run:
            parser.exit(2, f"{exc}\n")
        onyx = None
    try:
        return format_library(folder, dry_run=args.dry_run, onyx=onyx, mido=mido, yaml=yaml)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
