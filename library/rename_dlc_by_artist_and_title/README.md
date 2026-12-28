# Rename DLC by artist and song title

Renames Rock Band DLC song packages to their real in-game display names
(`Artist - Song`) instead of the cryptic file names they ship with.

It reads the actual title from each package header (or from the `songs.dta`
inside the package when needed), sanitizes it for use as a filename, and
renames the file. Colliding copies (e.g. `Song (2)`) are resolved by keeping
the best duplicate and moving the rest to a `bkp/` folder.

## Supported formats

| Format | Extension | Source of the name |
| --- | --- | --- |
| Xbox 360 STFS (`CON`, `LIVE`, `PIRS`) | none | STFS header `DisplayName[0]`, then `songs.dta` / `ArcadeInfo.xml`, then ASCII header scan |
| PS3 PKG | `.pkg` | `songs.dta` (decrypted via the pypkg stream cipher), then content ID |

## Usage

Run the examples from this folder with Python 3.10 or later on Windows and tkinter.

**Double-click `rename_dlc_by_artist_and_title.pyw`** to run it. A folder picker opens so
you can choose which directory to process. All output is shown in a scrollable
log window. The `bkp/` folder (if any duplicates need to be backed up) is
created inside the directory you select.

You can also run it from a terminal:

```
python rename_dlc_by_artist_and_title.pyw [--dir PATH] [--dry-run] [--no-collisions]
```

| Option | Description |
| --- | --- |
| `--dir PATH` | Process a specific directory (skips the folder picker) |
| `--dry-run` | Preview renames, collision winners and backups without modifying files |
| `--no-collisions` | Skip the collision-resolution step |

> **Tip:** run with `--dry-run` first to preview what the tool will do.

## How renaming works

1. Every file in the selected directory is inspected by its magic bytes:
   STFS packages (`CON `, `LIVE`, `PIRS`) and PS3 PKGs (`\x7fPKG`) are
   recognized; anything else is left alone.
2. The real display name is extracted from the package header, falling back to
   parsing `songs.dta` inside the package if needed.
3. The name is sanitized (illegal filename characters and periods are
   stripped) and the file is renamed. PS3 PKGs keep their `.pkg` extension.

> Accented / special characters are preserved (`Naïve`, `¡Viva la Gloria!`):
> `songs.dta` is decoded as UTF-8 with a Windows-1252 fallback, and a mangled
> STFS header is ignored in favor of the accented title inside the package.

## How collisions are resolved

The renamer groups copies such as `Name` and `Name (2)` by filename and format.
For Xbox 360 packages, the [duplicate ranking tool](../../verify/compare_dlc_libraries/DUPLICATE_RANKING.md) verifies
that each package contains the same single song and ranks the copies in this order.

1. All difficulties for the copy's charted instruments. If both copies lack any difficulty or both have full coverage, move to the next check.
2. Independent instrument audio
3. More playable parts, including extra harmony voices and keys
4. An official game source

If those checks tie, the larger file wins. On equal size, the most recently
modified file wins. On a complete tie, the clean filename wins if present.
PS3 PKG collisions use the size, modification time and filename rules.

The chosen copy takes the clean filename, and the other copies move to `bkp/`.
When Xbox quality cannot be determined or when a package bundles other songs,
the renamer logs the reason and leaves the copies available for review.

For Xbox collision checks, install `mido` and `numpy` with
`python -m pip install mido numpy` and put `ffmpeg` and `ffprobe` on your PATH.
The Onyx CLI is used for encrypted audio and packages that need extraction.
The duplicate ranking instructions describe how Onyx is located.
