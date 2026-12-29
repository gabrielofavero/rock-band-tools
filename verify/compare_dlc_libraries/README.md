# Compare DLC libraries

Double-click `compare_dlc_libraries.pyw` to compare PS3 PKG and Xbox 360 CON filenames. Click **Rank duplicate CONs** to compare chart and audio quality across two Xbox 360 DLC folders. The terminal command is `rank-duplicates`. [Duplicate ranking instructions](DUPLICATE_RANKING.md)

## Compare PKG and CON filenames

Compares a folder of PS3 `.pkg` song packages against a folder of Xbox 360
`.con` packages and shows which files exist in one but not the other. The
comparison ignores file extensions and is case-insensitive (matching how
Windows treats file names).

## What it does

- Scans the top-level files of the two folders you pick (PKG dir and CON dir).
- Logs a full breakdown:
  - Files present **only in the PKG folder**
  - Files present **only in the CON folder**
  - How many files are present in **both**
  - **Count mismatches** — the same stem, but a different number of files on
    each side
  - **Ambiguous stems** — multiple files in one folder sharing the same stem
    (which would make the comparison ambiguous)

## Usage

Run the examples from this folder with Python 3 on Windows and tkinter.

**Double-click `compare_dlc_libraries.pyw`** to open the GUI: type or browse to the
two folders, then hit **Compare**. Results appear in the log window.

You can also run it entirely from a terminal:

```
python compare_dlc_libraries.pyw --pkg PATH --con PATH
```

| Option | Description |
| --- | --- |
| `--pkg PATH` | PKG directory (skips that folder picker) |
| `--con PATH` | CON directory (skips that folder picker) |

When both `--pkg` and `--con` are given, the comparison prints to the
terminal; otherwise the GUI opens so you can pick the folders.
