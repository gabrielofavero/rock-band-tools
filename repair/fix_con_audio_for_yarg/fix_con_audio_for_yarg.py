#!/usr/bin/env python3
"""Decrypt encrypted MOGG audio inside Rock Band CON packages so YARG can load them.

YARG only supports MOGG versions 0x0A (unencrypted) and 0xF0 (its own). Rock
Band 1/2-era customs use 0x0B, and some RB3-era customs use 0x0C/0x0D; YARG
rejects all of them with:

    Mogg file uses unsupported encryption

This tool rewrites each affected CON in place:

    1. onyx extract   unpack the CON
    2. onyx unwrap    decrypt the .mogg to plain Ogg Vorbis
    3. onyx mogg      re-wrap it as an unencrypted MOGG (0x0A, no re-encode)
    4. onyx stfs      repack the CON

The original CON is copied to a backup folder before it is replaced.

Requires the Onyx *command-line* build (the graphical build is a GUI-subsystem
executable and prints nothing to a console on Windows):
https://github.com/mtolly/onyx/releases -> onyx-command-line-*-windows-x64.zip

Examples
--------
    # Fix only the songs listed in YARG's badsongs.txt
    python fix_con_audio_for_yarg.py --dlc-dir "<dlc folder>" --badsongs badsongs.txt

    # Report which packages are encrypted, without changing anything
    python fix_con_audio_for_yarg.py --dlc-dir "<dlc folder>" --all --scan-only

    # Fix everything in the folder and keep no backups
    python fix_con_audio_for_yarg.py --dlc-dir "<dlc folder>" --all --no-backup

Onyx can be provided with --onyx, the ONYX environment variable, an `onyx` on
PATH, or the default install location (C:\\Program Files\\OnyxToolkit\\onyx.exe).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from shared.tool_paths import executable_default

SUPPORTED_MOGG_VERSIONS = {0x0A, 0xF0}

DEFAULT_ONYX_INSTALL = Path(r"C:\Program Files\OnyxToolkit\onyx.exe")


@dataclass
class Config:
    onyx: Path
    dlc_dir: Path
    work_dir: Path
    backup: bool = True
    log_path: Path = field(init=False)

    def __post_init__(self) -> None:
        self.stage_dir = self.work_dir / "stage"
        self.backup_dir = self.work_dir / "backup"
        self.log_path = self.work_dir / "fix-log.jsonl"


def resolve_onyx(explicit: str | None) -> Path:
    candidates = [Path(explicit)] if explicit else []
    configured = executable_default("ONYX")
    if configured:
        candidates.append(Path(configured))
    if shutil.which("onyx"):
        candidates.append(Path(shutil.which("onyx")))
    candidates.append(DEFAULT_ONYX_INSTALL)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise SystemExit(
        "Onyx CLI not found. Download the 'command-line' build from "
        "https://github.com/mtolly/onyx/releases and pass it with --onyx PATH "
        "or set the ONYX environment variable."
    )


def run_onyx(cfg: Config, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(cfg.onyx), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def read_mogg_version(path: Path) -> int:
    with open(path, "rb") as f:
        return int.from_bytes(f.read(4), "little")


def map_logged_path(line: str, dlc_dir: Path) -> Path | None:
    """YARG logs '<con path> - <internal song name>'. Strip trailing ' - '
    segments until an existing file is found."""
    prefix = str(dlc_dir) + os.sep
    if not line.startswith(prefix):
        return None
    candidate = line[len(prefix):]
    while True:
        full = dlc_dir / candidate
        if full.is_file():
            return full
        index = candidate.rfind(" - ")
        if index < 1:
            return None
        candidate = candidate[:index]


def collect_targets(cfg: Config, badsongs: Path | None, scan_all: bool) -> list[Path]:
    if badsongs is None or scan_all:
        return sorted(p for p in cfg.dlc_dir.iterdir() if p.is_file())

    files: list[Path] = []
    seen: set[Path] = set()
    for line in badsongs.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        path = map_logged_path(line, cfg.dlc_dir)
        if path is None:
            if line.startswith(str(cfg.dlc_dir)):
                print(f"[warn] could not map: {line}", flush=True)
            continue
        if path not in seen:
            seen.add(path)
            files.append(path)
    return files


def fix_one(cfg: Config, con: Path, index: int, scan_only: bool) -> dict:
    started = time.time()
    stage = cfg.stage_dir / f"{index:04d}"
    result: dict = {"file": str(con), "status": "unknown", "detail": "", "versions": []}

    if stage.exists():
        shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)

    try:
        proc = run_onyx(cfg, "extract", str(con), "--to", str(stage))
        if proc.returncode != 0:
            result.update(status="failed", detail=f"extract: {proc.stdout}{proc.stderr}")
            return result

        moggs = sorted(stage.rglob("*.mogg"))
        if not moggs:
            result.update(status="skipped", detail="no .mogg found")
            return result

        versions = {m: read_mogg_version(m) for m in moggs}
        result["versions"] = [f"{m.name}=0x{v:02X}" for m, v in versions.items()]
        todo = [m for m, v in versions.items() if v not in SUPPORTED_MOGG_VERSIONS]

        if scan_only:
            result.update(status="encrypted" if todo else "ok", detail="")
            return result
        if not todo:
            result.update(status="skipped", detail="mogg already unencrypted")
            return result

        for mogg in todo:
            ogg = mogg.with_suffix(".decrypted.ogg")
            proc = run_onyx(cfg, "unwrap", str(mogg), "--to", str(ogg))
            if proc.returncode != 0 or not ogg.exists():
                result.update(status="failed", detail=f"unwrap {mogg.name}: {proc.stdout}{proc.stderr}")
                return result
            proc = run_onyx(cfg, "mogg", str(ogg), "--to", str(mogg))
            if proc.returncode != 0:
                result.update(status="failed", detail=f"mogg {mogg.name}: {proc.stdout}{proc.stderr}")
                return result
            new_version = read_mogg_version(mogg)
            if new_version not in SUPPORTED_MOGG_VERSIONS:
                result.update(status="failed", detail=f"{mogg.name} still 0x{new_version:02X} after rewrap")
                return result
            ogg.unlink(missing_ok=True)

        out_con = cfg.stage_dir / f"{index:04d}.con"
        out_con.unlink(missing_ok=True)
        proc = run_onyx(cfg, "stfs", str(stage), "--to", str(out_con))
        if proc.returncode != 0 or not out_con.is_file():
            result.update(status="failed", detail=f"stfs: {proc.stdout}{proc.stderr}")
            return result
        with open(out_con, "rb") as f:
            if f.read(4) != b"CON ":
                result.update(status="failed", detail="repacked file is not an STFS CON")
                return result

        if cfg.backup:
            cfg.backup_dir.mkdir(parents=True, exist_ok=True)
            backup = cfg.backup_dir / con.name
            if not backup.exists():
                shutil.copy2(con, backup)

        os.replace(out_con, con)
        result.update(status="fixed", detail="")
        return result
    except Exception:
        result.update(status="failed", detail=traceback.format_exc())
        return result
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        result["seconds"] = round(time.time() - started, 1)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Decrypt encrypted MOGG audio in Rock Band CONs (for YARG).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("Examples")[-1].replace("--------", "").strip(),
    )
    ap.add_argument("--dlc-dir", required=True, help="folder containing the CON packages")
    ap.add_argument("--badsongs", help="YARG badsongs.txt listing the failing packages")
    ap.add_argument("--all", action="store_true", help="process every package in --dlc-dir")
    ap.add_argument("--scan-only", action="store_true", help="report versions, change nothing")
    ap.add_argument("--onyx", help="path to the Onyx command-line executable")
    ap.add_argument("--work-dir", default=None, help="staging/backup/log folder (default: ./_work)")
    ap.add_argument("--no-backup", action="store_true", help="do not copy originals to the backup folder")
    ap.add_argument("--limit", type=int, default=None, help="process at most N packages")
    ap.add_argument("--start", type=int, default=0, help="skip the first N packages")
    args = ap.parse_args(argv)

    dlc_dir = Path(args.dlc_dir).expanduser().resolve()
    if not dlc_dir.is_dir():
        print(f"DLC folder not found: {dlc_dir}", flush=True)
        return 2
    work_dir = Path(args.work_dir).expanduser().resolve() if args.work_dir else Path(__file__).resolve().parents[2] / "_work"
    cfg = Config(
        onyx=resolve_onyx(args.onyx),
        dlc_dir=dlc_dir,
        work_dir=work_dir,
        backup=not args.no_backup,
    )
    cfg.stage_dir.mkdir(parents=True, exist_ok=True)
    if args.scan_only:
        cfg.log_path = work_dir / "scan-log.jsonl"

    badsongs = Path(args.badsongs).expanduser().resolve() if args.badsongs else None
    targets = collect_targets(cfg, badsongs, args.all)
    total = len(targets)
    print(f"{total} CON files queued (onyx: {cfg.onyx})", flush=True)

    counts: dict[str, int] = {}
    for index, con in enumerate(targets):
        if index < args.start:
            continue
        if args.limit is not None and index >= args.start + args.limit:
            break
        result = fix_one(cfg, con, index, args.scan_only)
        counts[result["status"]] = counts.get(result["status"], 0) + 1
        with open(cfg.log_path, "a", encoding="utf-8") as log:
            log.write(json.dumps(result, ensure_ascii=False) + "\n")
        print(
            f"[{index + 1}/{total}] {result['status']:<9} {con.name}  "
            f"({result.get('seconds')}s) {' '.join(result['versions'])} {result['detail'][:200]}",
            flush=True,
        )

    print(f"Done. {counts}", flush=True)
    return 0 if counts.get("failed", 0) == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
