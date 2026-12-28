# CON DLC Auditor

Double-click `con_dlc_auditor.pyw` on Windows, select a DLC folder, and choose where to save `audit_dlcs.csv`. Use Python 3.10 or later with Tkinter. The audit reads embedded `songs.dta` from Xbox 360 CON, LIVE, and PIRS packages, including extensionless files and multi-song packs. It searches subfolders, skipping dot-prefixed paths and `bkp` directories. The report is the only output. Onyx is used when installed and a package needs an extraction retry.

To run without the dialogs, use the following command from the repository root. Omit `--output` to save the report in the DLC folder.

```powershell
python con_dlc_auditor/con_dlc_auditor.pyw --dir 'D:\Games\Rock Band DLCs' --output audit_dlcs.csv
```

| Issue | What the CSV shows |
| --- | --- |
| `missing_metadata` | One row per unset field in a song. The audit checks title, artist, album, genre, release year, song ID, game origin, and internal song path. Early Rock Band metadata can use a numeric `context` identifier in place of `song_id`. |
| `artist_spelling` | Every affected song when artist names differ in capitalization, spacing, punctuation, or accents. `preferred_artist` is a suggestion when the recognized release tags or export credits agree on one spelling. |
| `possible_duplicate` | One row per pair with both files and song keys. Matching accounts for punctuation, accents, spacing, `ft` versus `feat`, and feature credits placed in the artist or title. Titles of at least ten normalized characters can also match by a single typo. Distinct featured artists and numbered parts stay separate. |
| `unreadable_package`, `unsupported_package`, `scan_error` | Packages and paths the audit could not read, including PS3 PKGs. |

`match_basis` identifies comparisons that used a filename as a fallback for a single song. For example, `Artist - Song (2)` can be compared with an embedded title of `Song`. Relative paths are based on the selected folder. The CSV uses UTF-8 with a BOM for Excel and prefixes values that look like formulas with an apostrophe.

For the same artist, titles with the same base title are also flagged when they have recognized version suffixes in parentheses, brackets, or after a spaced dash. For example, `Song Name`, `Song Name (RB3)`, and `Song Name - Live` can all match. The `details` column calls out these matches for edition review. The report retains both original titles.
