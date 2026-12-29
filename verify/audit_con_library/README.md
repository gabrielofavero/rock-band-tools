# Audit CON metadata and charts

Double-click `audit_con_metadata_and_charts.pyw` on Windows, select a DLC folder, and choose where to save `audit_dlcs.csv`. Use Python 3.10 or later with Tkinter and install the MIDI reader with `python -m pip install mido`. The audit reads embedded `songs.dta` and MIDI charts from Xbox 360 CON, LIVE, and PIRS packages, including extensionless files and multi-song packs. It searches subfolders, skipping dot-prefixed paths and `bkp` directories. The report is the only output. Onyx is used when installed and a package needs an extraction retry.

To run without the dialogs, use the following command from the repository root. Omit `--output` to save the report in the DLC folder. Add `--metadata-only` to skip chart checks and run without mido.

```powershell
python verify/audit_con_library/audit_con_metadata_and_charts.pyw --dir 'D:\Games\Rock Band DLCs' --output audit_dlcs.csv
```

| Issue | What the CSV shows |
| --- | --- |
| `missing_metadata` | One row per unset field in a song. The audit checks title, artist, album, genre, release year, song ID, game origin, and internal song path. Early Rock Band metadata can use a numeric `context` identifier in place of `song_id`. |
| `artist_spelling` | Every affected song when artist names differ in capitalization, spacing, punctuation, or accents. `preferred_artist` is a suggestion when the recognized release tags or export credits agree on one spelling. |
| `possible_duplicate` | One row per pair with both files and song keys. Matching accounts for punctuation, accents, spacing, `ft` versus `feat`, and feature credits placed in the artist or title. Titles of at least ten normalized characters can also match by a single typo. Distinct featured artists and numbered parts stay separate. |
| `duplicate_difficulty` | One row per lower difficulty that matches a higher tier's playable note placements, sustains where applicable, and recognized difficulty-specific markers. `matching_difficulty` shows the highest match. Simple charts can legitimately match. |
| `same_note_placements` | A lower tier shares note starts and lanes with a higher tier, with differences in releases or difficulty-specific markers. This finding is informational. |
| `missing_difficulty` | One row per difficulty with no playable notes on an instrument that has notes at another difficulty. |
| `single_instrument_chart` | One row per song with playable MIDI notes on exactly one instrument. Vocals and harmonies count together, as do standard and 2x drums or 17-fret and 22-fret versions of a Pro instrument. |
| `no_playable_chart` | The MIDI could be read, but no recognized instrument has playable notes. |
| `unreadable_chart` | Songs whose MIDI chart could not be read. |
| `unreadable_package`, `unsupported_package`, `scan_error` | Packages and paths the audit could not read, including PS3 PKGs. |

Difficulty checks cover guitar, bass, keys, drums, rhythm and co-op guitar, Pro Keys, Pro Guitar, and Pro Bass. Vocals and harmonies share one chart across difficulties. The comparison includes note releases on sustained instruments, force-HOPO and strum markers on five-fret guitar and bass, Pro Keys range shifts, and frets and note types on Pro Guitar and Pro Bass. It ignores drum-gem release times and shared markers such as overdrive.

`match_basis` identifies comparisons that used a filename as a fallback for a single song. For example, `Artist - Song (2)` can be compared with an embedded title of `Song`. Relative paths are based on the selected folder. The CSV uses UTF-8 with a BOM for Excel and prefixes values that look like formulas with an apostrophe.

For the same artist, titles with the same base title are also flagged when they have recognized version suffixes in parentheses, brackets, or after a spaced dash. For example, `Song Name`, `Song Name (RB3)`, and `Song Name - Live` can all match. The `details` column calls out these matches for edition review. The report retains both original titles.
