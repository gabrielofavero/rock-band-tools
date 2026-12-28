# RhythmVerse Tools

Export your Spotify playlists as CSVs from [Exportify](https://exportify.net/)
and put them in `discover/rhythmverse/playlists/`. The search reads the
`Track Name` and `Artist Name(s)` columns. Run the commands below from the
repository root with Python 3.

## Find charts

```powershell
# Preview the search without making requests
python .\discover\rhythmverse\find_rhythmverse_charts.py --dry-run

# Search for full-band charts and skip songs in your library
python .\discover\rhythmverse\find_rhythmverse_charts.py `
  --downloads-dir "D:\Games\Rock Band DLCs" `
  --require-instruments guitar,bass,drums,vocals
```

The search deduplicates playlist tracks and saves matching links in
`discover/rhythmverse/results.json`. It downloads no packages. It searches all
formats and records the format for each link when available. Use the viewer's
format filter to narrow the list.

`--require-instruments` saves links only when the chart reports every listed
part. Leave it out to allow partial charts.

Library matching uses `Artist - Song` file or folder names without opening
packages. For persistent settings, copy [config.example.json](config.example.json)
to `discover/rhythmverse/config.json` and set `downloads_dir`. Use `downloads_dirs`
for additional folders and `downloads_recursive: true` to include subfolders.

- `--playlists-dir PATH` and `--output-dir PATH` override the default folders.
- `--history-mode new|new-and-missing|all` controls what to search again.
  The default retries previously unmatched songs and searches new ones.
- Titles shorter than three characters use a credited artist as the search term.
  The search checks the title in the returned results. Songs with no search term
  of at least three characters are reported without recording a miss.
- When `results.json` already contains matches, choose whether to replace it
  with matches from this run or merge with saved matches. Use `--fresh` or
  `--merge-results` to choose without a prompt. `--yes` keeps the merge behavior
  unless you also pass `--fresh`.
- Replacing results keeps the search history. Use `--fresh --history-mode all`
  to rebuild results from the current search pool.
- New records in both JSON files include `fetched_at` in UTC. A completed miss
  updates the timestamp in search history. Older records may lack a timestamp.
- If you're missing expected results, add `--instruments none` to broaden the
  search. Any required parts still apply.

Run any script with `--help` for its full CLI reference.

## Browse links

```powershell
python .\discover\rhythmverse\browse_rhythmverse_chart_links.pyw
```

The viewer opens in your browser and loads the default `results.json`. You can
also pick a different results file. Filter by format or host, check chart parts,
and open or copy download links.

## Validate downloaded packages

```powershell
python .\discover\rhythmverse\validate_downloaded_dlc_against_playlists.py --dir "D:\Downloads\New RB DLC"
```

The validator reads package metadata and checks for playlist matches, songs
already in your library, and charted instruments. It requires guitar, bass,
drums, and vocals by default. Use `--instruments LIST` to change the required
parts or `--owned PATH` to override the library folder. It writes
`validation-report.csv` in the supplied folder. Add `--move` to move failing
packages into `_invalid/`.
