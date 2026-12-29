# Fix CON audio for YARG

Double-click `fix_con_audio_for_yarg.pyw` and select your DLC folder. Select a YARG error report to limit the run to flagged packages. Clear **Scan without repairing** to apply repairs.

YARG can only decode MOGG versions `0x0A` (unencrypted) and `0xF0` (its own).
Many older customs use `0x0B` (Rock Band 1/2-era) or `0x0C`/`0x0D` (Rock Band
3-era), which YARG reports as:

```
Mogg file uses unsupported encryption
```

This tool rewrites each affected CON **in place** using the
[Onyx](https://github.com/mtolly/onyx) command-line toolkit:

1. `onyx extract` — unpack the CON
2. `onyx unwrap` — decrypt the `.mogg` to plain Ogg Vorbis
3. `onyx mogg` — re-wrap it as an unencrypted MOGG (`0x0A`, audio is **not**
   re-encoded)
4. `onyx stfs` — repack the CON

The original package is copied to a backup folder before it is replaced, so a
rolled-back song is just a copy away. Everything else inside the package
(`.mid`, `songs.dta`, art, `.milo_xbox`, …) is left untouched.

## Setup

Download the **command-line** build of Onyx from its
[releases page](https://github.com/mtolly/onyx/releases)
(`onyx-command-line-*-windows-x64.zip`) and point the tool at `onyx.exe` with
`--onyx PATH`, the `ONYX` environment variable, or an `onyx` on `PATH`. The
graphical Onyx build is a GUI-subsystem executable and produces no console
output, so it cannot be used here.

## Usage

Run the examples from this folder with Python 3 on Windows.

```
# Fix only the packages YARG reported in its badsongs.txt
python fix_con_audio_for_yarg.py --dlc-dir "<path to DLC folder>" --badsongs badsongs.txt

# Report which packages are encrypted, without changing anything
python fix_con_audio_for_yarg.py --dlc-dir "<path to DLC folder>" --all --scan-only

# Fix every package in the folder, no backups
python fix_con_audio_for_yarg.py --dlc-dir "<path to DLC folder>" --all --no-backup
```

| Option | Description |
| --- | --- |
| `--dlc-dir PATH` | Folder containing the CON packages (required) |
| `--badsongs PATH` | YARG `badsongs.txt`; only the packages listed there are processed |
| `--all` | Process every file directly inside `--dlc-dir` |
| `--scan-only` | Report MOGG versions only; nothing is modified |
| `--onyx PATH` | Path to the Onyx command-line executable |
| `--work-dir PATH` | Staging / backup / log folder (default: `_work/` at the repository root) |
| `--no-backup` | Do not keep copies of the original packages |
| `--limit N`, `--start N` | Process a slice of the list (handy for testing) |

`badsongs.txt` lines look like `<package path> - <internal song name>`; the
tool strips trailing ` - …` segments until it finds the real file.

Progress is printed per package (`fixed` / `skipped` / `ok` / `encrypted` /
`failed`) and appended as JSON lines to `_work/fix-log.jsonl`. If anything
fails, the original package is left exactly as it was.

> Unencrypted MOGGs are standard for Rock Band 3 customs, but a decrypted
> `0x0A` MOGG will **not** play on stock Rock Band 1/2. This tool targets YARG
> (and RB3-family games).

Use the verification tool to compare repaired packages with their backups. [Verify CON audio repairs](../../verify/verify_con_audio_repairs/README.md)
