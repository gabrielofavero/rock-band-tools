"""Find music-video links and pair user-supplied MP4s with RB3 CON packages."""

from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unicodedata

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from verify.compare_dlc_libraries._rank_duplicate_cons import read_package
from shared.tool_paths import executable_default
from discover.con_video_downloaded._video_processing import estimate_offset, read_con_mono, read_mono, render_video

HISTORY_NAME = ".con-video-history.sqlite3"
CON_EXTENSIONS = {".con", ".rb3con"}
OTHER_VERSIONS = ("live", "cover", "reaction", "karaoke", "remix", "instrumental",
                  "nightcore", "sped up", "slowed")


def choose_folder():
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    try:
        selected = filedialog.askdirectory(title="Select the folder containing RB3 CONs", mustexist=True)
        return Path(selected) if selected else None
    finally:
        root.destroy()


def normalize(value):
    value = unicodedata.normalize("NFKD", value.casefold())
    value = "".join(char for char in value if not unicodedata.combining(char))
    return " ".join(re.findall(r"[^\W_]+", value))


def contains(value, phrase):
    return bool(phrase) and f" {phrase} " in f" {value} "


def candidate_score(entry, artist, title):
    name = normalize(entry.get("title") or "")
    channel = normalize(entry.get("channel") or entry.get("uploader") or "")
    if not contains(name, title):
        return None
    artist_key = artist.replace(" ", "")
    channel_key = channel.replace(" ", "")
    official_channel = channel_key in (artist_key, artist_key + "vevo", artist_key + "official")
    topic_channel = channel_key == artist_key + "topic"
    name_without_title = f" {name} ".replace(f" {title} ", " ", 1).strip()
    if not (official_channel or topic_channel or contains(channel, artist)
            or contains(name_without_title, artist)):
        return None
    if any(contains(name, word) and not contains(f"{artist} {title}", word)
           for word in OTHER_VERSIONS):
        return None
    score = 20 * official_channel - 15 * topic_channel
    if contains(name, "official music video") or contains(name, "official video"):
        score += 25
    if contains(name, "lyric") or contains(name, "lyrics"):
        score -= 10
    return score


def search_video(executable, artist, title):
    result = subprocess.run(
        [executable, "--ignore-config", "--no-plugin-dirs", "--flat-playlist",
         "--skip-download", "--dump-single-json", "--",
         f"ytsearch15:{artist} {title} official music video"],
        check=True, capture_output=True, encoding="utf-8", errors="replace", timeout=90,
    )
    document = json.loads(result.stdout)
    entries = document.get("entries") if isinstance(document, dict) else None
    if not isinstance(entries, list):
        raise ValueError("yt-dlp returned no search result list")
    artist, title = normalize(artist), normalize(title)
    candidates = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        video_id = entry.get("id")
        if not isinstance(video_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            continue
        score = candidate_score(entry, artist, title)
        if score is not None:
            candidates.append((score, entry["title"], f"https://www.youtube.com/watch?v={video_id}"))
    if not candidates:
        if "WARNING:" in result.stderr or any(entry is None for entry in entries):
            raise ValueError(result.stderr.strip() or "YouTube returned an incomplete search result")
        return "", ""
    _, name, url = max(candidates, key=lambda item: item[0])
    return name, url


def con_sidecars(root):
    """Yield CON paths and their expected video names, including extensionless CONs."""
    def report_walk_error(exc):
        print(f"Warning: {exc}", file=sys.stderr)

    for directory, subdirs, files in os.walk(root, onerror=report_walk_error):
        subdirs.sort(key=str.casefold)
        files.sort(key=str.casefold)
        mp4_names = {name.casefold() for name in files if name.casefold().endswith(".mp4")}
        expected = defaultdict(list)
        for name in files:
            path = Path(directory, name)
            if path.suffix.casefold() in (".mp4", ".sqlite3", ".ini", ".ogg", ".mogg", ".mid"):
                continue
            try:
                with path.open("rb") as source:
                    if source.read(4) != b"CON ":
                        continue
            except OSError as exc:
                print(f"Warning: {path}: {exc}", file=sys.stderr)
                continue
            stem = path.stem if path.suffix.casefold() in CON_EXTENSIONS else path.name
            expected[(stem + ".mp4").casefold()].append((path, path.with_name(stem + ".mp4")))
        for name, packages in expected.items():
            if len(packages) > 1 and name not in mp4_names:
                print(f"Warning: multiple CONs share the sidecar name {packages[0][1]}", file=sys.stderr)
                continue
            for path, sidecar in packages:
                yield path, sidecar, name in mp4_names


def local_video_index(folder):
    videos = defaultdict(list)
    if folder:
        for path in folder.rglob("*"):
            if path.suffix.casefold() == ".mp4" and path.is_file():
                videos[normalize(path.stem)].append(path)
    return videos


def pair_video(source, sidecar, package_path, song, args):
    """Publish a complete sidecar without replacing an existing file."""
    with TemporaryDirectory(prefix=".con-video-", dir=sidecar.parent) as work:
        scratch = Path(work)
        temporary = scratch / "video.mp4"
        offset = None
        if args.sync:
            import numpy as np

            reference = read_con_mono(args.ffmpeg, package_path, song, args.onyx, scratch, np)
            video = read_mono(args.ffmpeg, source, np)
            offset, matched, score = estimate_offset(reference, video, np)
            print(f"[sync] {package_path.name}: {offset:+.3f}s "
                  f"({matched}/5 sections, lowest match score {score:.2f})", flush=True)
        if args.sync or args.max_height:
            render_video(args.ffmpeg, source, temporary, args.max_height, offset)
        else:
            shutil.copyfile(source, temporary)
        if os.name == "nt":
            temporary.rename(sidecar)
        else:
            os.link(temporary, sidecar)


def open_history(root):
    database = sqlite3.connect(root / HISTORY_NAME)
    database.execute("""
        CREATE TABLE IF NOT EXISTS history (
            path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
            artist TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL,
            video_title TEXT NOT NULL, url TEXT NOT NULL, checked_at TEXT NOT NULL
        )
    """)
    return database


def record(database, identity, artist, title, status, video_title="", url=""):
    with database:
        database.execute("""
            INSERT INTO history VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(path) DO UPDATE SET size=excluded.size, mtime_ns=excluded.mtime_ns,
                artist=excluded.artist, title=excluded.title, status=excluded.status,
                video_title=excluded.video_title, url=excluded.url, checked_at=excluded.checked_at
        """, (*identity, artist, title, status, video_title, url, datetime.now(timezone.utc).isoformat()))


def choose_mode(mode, jobs):
    known = sum(job[-1] is not None for job in jobs)
    if mode or not known or not sys.stdin.isatty():
        return mode or "new"
    missing = sum(job[-1] is not None and job[-1][0] == "missing" for job in jobs)
    print(f"1. Just new ({len(jobs) - known})")
    print(f"2. New and previously not found ({len(jobs) - known + missing})")
    while True:
        answer = input("Search [1/2, Enter for 1, q to cancel]: ").strip().lower()
        if answer in ("", "1", "2", "q"):
            return {"": "new", "1": "new", "2": "new-and-missing", "q": "cancel"}[answer]


def run(root, args, database):
    jobs = []
    counts = defaultdict(int)
    for path, sidecar, paired in con_sidecars(root):
        if paired:
            counts["existing"] += 1
            continue
        try:
            stat = path.stat()
        except OSError as exc:
            print(f"Warning: {path}: {exc}", file=sys.stderr)
            counts["errors"] += 1
            continue
        identity = (os.path.normcase(path.relative_to(root).as_posix()), stat.st_size, stat.st_mtime_ns)
        previous = database.execute(
            "SELECT status, video_title, url FROM history WHERE path=? AND size=? AND mtime_ns=?", identity
        ).fetchone()
        jobs.append((path, sidecar, identity, previous))

    print(f"Found {counts['existing']} existing MP4 pairs and {len(jobs)} CONs without a sidecar.")
    mode = choose_mode(args.history_mode, jobs) if not args.local_only else "new"
    if mode == "cancel":
        return 0
    videos = local_video_index(args.videos_dir)
    executable = args.yt_dlp or shutil.which("yt-dlp")
    if not executable and not args.local_only and any(
        previous is None or (mode == "new-and-missing" and previous[0] == "missing")
        for _, _, _, previous in jobs
    ):
        print("Set --yt-dlp to the executable or add yt-dlp to PATH to search for video links.",
              file=sys.stderr)
        if not videos:
            return 1

    for path, sidecar, identity, previous in jobs:
        retry = previous is None or (mode == "new-and-missing" and previous[0] == "missing")
        if not videos and (args.local_only or not retry):
            if previous and previous[2]:
                print(f"[previous match] {path.name}: {previous[1]} · {previous[2]}")
            counts["skipped"] += 1
            continue
        try:
            package = read_package(path, args.onyx)
            if package is None or package.error:
                raise ValueError(package.error if package else "CON package no longer readable")
            if len(package.songs) != 1:
                raise ValueError("one MP4 sidecar is ambiguous for a multi-song package")
            song = package.songs[0]
            if not normalize(song.artist) or not normalize(song.title):
                raise ValueError("songs.dta needs both an artist and a title")
            key = sidecar.stem.casefold()
            local = [video for video in videos.get(normalize(sidecar.stem), [])
                     if video.stem.casefold() == key]
            local = local or videos.get(normalize(f"{song.artist} {song.title}"), [])
            if len(local) > 1:
                raise ValueError("multiple local MP4s match; keep one or pair it manually")
            if local:
                try:
                    pair_video(local[0], sidecar, path, song, args)
                except FileExistsError:
                    if not sidecar.is_file():
                        raise
                    counts["existing"] += 1
                    continue
                record(database, identity, song.artist, song.title, "paired")
                print(f"[paired] {sidecar}")
                counts["paired"] += 1
            elif args.local_only or not retry:
                if previous and previous[2]:
                    print(f"[previous match] {path.name}: {previous[1]} · {previous[2]}")
                counts["skipped"] += 1
            elif not executable:
                counts["errors"] += 1
            else:
                name, url = search_video(executable, song.artist, song.title)
                status = "found" if url else "missing"
                record(database, identity, song.artist, song.title, status, name, url)
                detail = f" · {name} · {url}" if url else ""
                print(f"[{status}] {song.artist} - {song.title}{detail}")
                counts[status] += 1
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            detail = getattr(exc, "stderr", "") or str(exc)
            print(f"[error] {path}: {detail.strip()}", file=sys.stderr)
            counts["errors"] += 1

    print(f"Paired {counts['paired']}; links found {counts['found']}; not found {counts['missing']}; "
          f"skipped {counts['skipped']}; errors {counts['errors']}.")
    return int(bool(counts["errors"]))


def load_tool_paths():
    return {key: executable_default(key, Path(__file__).resolve().parent) for key in ("YT_DLP", "ONYX", "FFMPEG")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", nargs="?", type=Path, help="CON library folder (opens a picker if omitted)")
    parser.add_argument("--videos-dir", type=Path, help="Folder of local MP4s to pair")
    parser.add_argument("--local-only", action="store_true", help="Pair local videos without an online search")
    parser.add_argument("--max-height", type=int, choices=(480, 720, 1080, 1440, 2160),
                        help="Compress local MP4s to fit within this 16:9 resolution cap")
    parser.add_argument("--sync", action="store_true",
                        help="Align local MP4s to CON audio and export silent backgrounds")
    parser.add_argument("--history-mode", choices=("new", "new-and-missing"))
    parser.add_argument("--yt-dlp", help="Path to yt-dlp when it is outside PATH")
    parser.add_argument("--onyx", help="Onyx executable for CONs that need fallback extraction")
    parser.add_argument("--ffmpeg", help="FFmpeg executable for compression and sync")
    args = parser.parse_args()
    if args.local_only and not args.videos_dir:
        parser.error("--local-only requires --videos-dir")
    if (args.sync or args.max_height) and not args.videos_dir:
        parser.error("--sync and --max-height require --videos-dir")
    if args.videos_dir and not args.videos_dir.is_dir():
        parser.error(f"Local video folder does not exist: {args.videos_dir}")
    try:
        paths = load_tool_paths()
        args.yt_dlp = args.yt_dlp or paths["YT_DLP"]
        args.onyx = args.onyx or paths["ONYX"] or None
        args.ffmpeg = args.ffmpeg or paths["FFMPEG"]
        if (args.sync or args.max_height) and not args.ffmpeg:
            parser.error("Set --ffmpeg to the executable or add ffmpeg to PATH")
        if args.sync:
            try:
                import numpy
            except ImportError:
                parser.error("Install NumPy for --sync with python -m pip install numpy")
        selected = args.folder or choose_folder()
        if selected is None:
            return 0
        root = selected.resolve(strict=True)
        if not root.is_dir():
            raise ValueError(f"Expected a CON folder: {root}")
        with closing(open_history(root)) as database:
            return run(root, args, database)
    except KeyboardInterrupt:
        print("\nCancelled. Completed work is in the folder history.")
        return 130
    except (OSError, ValueError, sqlite3.Error, EOFError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
