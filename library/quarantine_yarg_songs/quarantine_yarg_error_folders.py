#!/usr/bin/env python3
"""quarantine_yarg_error_folders.py

Moves the "bad" YARG song folders listed in a text report (the kind produced
by YARG's song checker) into a single "badsongs" folder that sits next to them,
so they stop showing up in the song list without being deleted.

The report contains one song folder per entry with its error(s) underneath;
only the folder path lines are used:

    D:\\Games\\YARG Songs\\Paul McCartney - Beautiful Night - far_beautifulnightv4
    Mogg file uses unsupported encryption

Each entry is moved like this:

    D:\\Games\\YARG Songs\\Paul McCartney - Beautiful Night - far_beautifulnightv4
        ->  D:\\Games\\YARG Songs\\badsongs\\Paul McCartney - Beautiful Night - far_beautifulnightv4

Usage:
    python quarantine_yarg_error_folders.py badsongs.txt [--dry-run]
"""

import argparse
import re
import shutil
import sys
from pathlib import Path

BADSONGS_DIRNAME = 'badsongs'

# Song folder lines are absolute Windows paths like "D:\...". Everything else
# in the report (the "Total Errors:" header, error descriptions, blank lines)
# is skipped.
_DRIVE_PATH_RE = re.compile(r'^[A-Za-z]:[\\/]')


def looks_like_path(line):
    """True when a report line is a (Windows) folder path, not an error line."""
    return bool(_DRIVE_PATH_RE.match(line))


def collect_song_dirs(report):
    """Return (existing song dirs, listed-but-missing paths) from the report."""
    text = report.read_text(encoding='utf-8-sig', errors='replace')
    song_dirs, missing = [], []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or not looks_like_path(line):
            continue
        path = Path(line)
        (song_dirs if path.is_dir() else missing).append(path)
    return song_dirs, missing


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Move the song folders listed in a bad-songs report into "
                    "a 'badsongs' folder next to them.")
    parser.add_argument('report', metavar='REPORT',
                        help='text file listing the bad song folders')
    parser.add_argument('--dry-run', action='store_true',
                        help='show what would be moved without moving anything')
    args = parser.parse_args(argv)

    report = Path(args.report)
    if not report.is_file():
        print(f'Report file not found: {report}')
        return 2

    song_dirs, missing = collect_song_dirs(report)
    if not song_dirs:
        print(f'No song folders found in {report.name}.')
        return 1

    print(f'Found {len(song_dirs)} song folder(s) to move from '
          f'\'{report.name}\'.' + ('  (dry run)' if args.dry_run else ''))
    print()

    moved = skipped = already = 0
    for song in song_dirs:
        parent = song.parent
        badsongs_dir = parent / BADSONGS_DIRNAME

        if parent.name == BADSONGS_DIRNAME:
            already += 1
            print(f'[already] {song.name}  (already inside a badsongs folder)')
            continue

        destination = badsongs_dir / song.name
        if destination.exists():
            skipped += 1
            print(f'[skip]    {song.name}  (destination already exists: '
                  f'{destination})')
            continue

        if args.dry_run:
            print(f'[move]    {song.name}\n'
                  f'          -> {destination}')
            moved += 1
            continue

        badsongs_dir.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(song), str(destination))
        except OSError as exc:
            skipped += 1
            print(f'[error]   {song.name}: {exc}')
            continue
        moved += 1
        print(f'[moved]   {song.name}\n'
              f'          -> {destination}')

    print()
    print(f'{"Would move" if args.dry_run else "Moved"} {moved} folder(s).')
    if skipped:
        print(f'Skipped {skipped} folder(s) (see messages above).')
    if already:
        print(f'{already} folder(s) were already in a badsongs folder.')
    for m in missing:
        print(f'[warn]    listed folder not found: {m}')

    return 0


if __name__ == '__main__':
    sys.exit(main())
