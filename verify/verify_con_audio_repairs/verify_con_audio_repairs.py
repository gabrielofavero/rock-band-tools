#!/usr/bin/env python3
"""Verify packages rewritten by fix_con_audio_for_yarg.py against their backups.

For every entry marked "fixed" in the fix log it unpacks both the backup (the
original CON) and the current file, then checks that:

  * both contain the same file list,
  * every file except the .mogg is byte-for-byte identical,
  * the .mogg is now an unencrypted MOGG (0x0A / 0xF0).

Usage
-----
    python verify_con_audio_repairs.py                    # verify every fixed package
    python verify_con_audio_repairs.py --sample 20        # spot-check 20 spread over the list
    python verify_con_audio_repairs.py --log other-log.jsonl
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from repair.fix_con_audio_for_yarg.fix_con_audio_for_yarg import (  # noqa: E402
    Config,
    SUPPORTED_MOGG_VERSIONS,
    read_mogg_version,
    resolve_onyx,
    run_onyx,
)


def extract(cfg: Config, con: Path, dest: Path) -> bool:
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    return run_onyx(cfg, "extract", str(con), "--to", str(dest)).returncode == 0


def tree(root: Path) -> dict[str, Path]:
    return {f.relative_to(root).as_posix(): f for f in sorted(root.rglob("*")) if f.is_file()}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify repacked Rock Band CONs against their backups.")
    ap.add_argument("--work-dir", default=None, help="folder used with --work-dir when fixing (default: ./_work)")
    ap.add_argument("--log", default=None, help="fix log to verify (default: <work-dir>/fix-log.jsonl)")
    ap.add_argument("--sample", type=int, default=0, help="verify N evenly spaced packages (0 = all)")
    ap.add_argument("--onyx", help="path to the Onyx command-line executable")
    args = ap.parse_args(argv)

    work_dir = Path(args.work_dir).expanduser().resolve() if args.work_dir else Path(__file__).resolve().parents[2] / "_work"
    log_path = Path(args.log).expanduser().resolve() if args.log else work_dir / "fix-log.jsonl"
    if not log_path.is_file():
        print(f"fix log not found: {log_path}", flush=True)
        return 2

    cfg = Config(onyx=resolve_onyx(args.onyx), dlc_dir=work_dir, work_dir=work_dir)

    entries = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    fixed = [Path(e["file"]) for e in entries if e.get("status") == "fixed"]
    if args.sample and args.sample < len(fixed):
        step = max(1, len(fixed) // args.sample)
        fixed = fixed[::step][: args.sample]

    tmp = work_dir / "verify"
    problems = 0
    for i, con in enumerate(fixed, 1):
        backup = cfg.backup_dir / con.name
        if not backup.is_file():
            print(f"[{i}/{len(fixed)}] NO BACKUP  {con.name}", flush=True)
            problems += 1
            continue
        original_dir, fixed_dir = tmp / "original", tmp / "fixed"
        if not (extract(cfg, backup, original_dir) and extract(cfg, con, fixed_dir)):
            print(f"[{i}/{len(fixed)}] EXTRACT FAIL  {con.name}", flush=True)
            problems += 1
            continue
        original, current = tree(original_dir), tree(fixed_dir)
        issues: list[str] = []
        if set(original) != set(current):
            issues.append(f"file list differs: {sorted(set(original) ^ set(current))}")
        for rel in set(original) & set(current):
            if rel.lower().endswith(".mogg"):
                version = read_mogg_version(current[rel])
                if version not in SUPPORTED_MOGG_VERSIONS:
                    issues.append(f"{rel} still 0x{version:02X}")
            elif sha256(original[rel]) != sha256(current[rel]):
                issues.append(f"{rel} content changed")
        if issues:
            problems += 1
            print(f"[{i}/{len(fixed)}] PROBLEM  {con.name}: {'; '.join(issues)}", flush=True)
        else:
            print(f"[{i}/{len(fixed)}] ok       {con.name}", flush=True)

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"checked {len(fixed)} packages, {problems} problems", flush=True)
    return 0 if problems == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
