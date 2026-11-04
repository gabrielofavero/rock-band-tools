# search_rythmverse

Find RhythmVerse download links for every song in your Spotify playlist exports.

The script reads your playlists, skips everything you have already downloaded,
groups the rest into as few searches as possible, and writes a `results.json`
with all the download links it found. Every run is recorded in
`search-history.json`, so repeat runs only search what is actually new.

## Requirements

- Python 3.8+ (standard library only, nothing to install)

## Setup

1. **Playlists** — drop your [Spotify CSV exports](https://exportify.net/) into `playlists/`
   (`Track Name` + `Artist Name(s)` columns, like Spotify's export). Files are
   read with `utf-8-sig`, `utf-8` and `latin-1`, so the BOM is handled.
2. **Downloads (optional)** — point `downloads_dir` at the folder holding the
   songs you already own. Names must be `Artist - Song`. Use *rename_rb_files.pyw* for that

   ```json
   { "downloads_dir": "F:\\Games\\Rock Band DLCs\\360 (CON)\\Singles" }
   ```

   `config.json` is **gitignored** because it holds an absolute path; copy
   `config.example.json` when setting up a new machine.
3. **Config** — `config.json` next to the script is loaded automatically.

## Usage

```powershell
# See the plan without touching the network
python search_rhythmverse.py --dry-run

# Real run (asks for confirmation first)
python search_rhythmverse.py

# Test with a handful of queries
python search_rhythmverse.py --limit 10 --verbose

# Unattended, cap the run at 500 requests
python search_rhythmverse.py --yes --max-requests 500
```

### Flags

| Flag                                              | Meaning                                                                                                          |
| ------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `--config PATH`                                 | Use a different config file                                                                                      |
| `--downloads-dir PATH`                          | Override the downloads folder                                                                                    |
| `--playlists-dir PATH`                          | Override the playlists folder                                                                                    |
| `--output-dir PATH`                             | Where `results.json` / `search-history.json` go                                                              |
| `--results-file NAME` / `--history-file NAME` | Rename the output files                                                                                          |
| `--history-mode new\|new-and-missing\|all`        | Skip the interactive question                                                                                    |
| `--limit N`                                     | Only run the first N queries                                                                                     |
| `--max-requests N`                              | Hard cap on API requests for this run                                                                            |
| `--instruments LIST`                            | Comma-separated `instrument[]` values, e.g. `guitar,vocals`; `none` sends no filter                        |
| `--require-instruments LIST`                    | Instruments a chart must actually HAVE to be kept, e.g. `guitar,bass,drums,vocals`; `none` keeps every chart |
| `--loose-titles`                                | Also accept hits whose title merely starts like the playlist title (old behaviour)                               |
| `--yes` / `-y`                                | Skip the confirmation prompt                                                                                     |
| `--dry-run`                                     | Print the plan and stop                                                                                          |
| `--fresh`                                       | Ignore an existing `results.json`                                                                              |
| `--verbose` / `-v`                            | Print every match per query                                                                                      |

## How the search pool is built

Every value goes through the same normalisation: **lowercase**, drop `(...)`
segments, then drop everything after a `" - "` separator.

| Input                             | Normalised          |
| --------------------------------- | ------------------- |
| `ACDC - Highway to Hell (Live)` | `highway to hell` |
| `Gasoline - Orchestral`         | `gasoline`        |
| `Countin' Stars - 2023 Version` | `countin' stars`  |

1. All tracks from every CSV are collected, then de-duplicated by
   `artist + name` (so songs appearing in both playlists count once).
2. Anything already in `downloads_dir` is dropped. That check is deliberately
   loose (punctuation and `The`/`&` differences are ignored) so `ACDC` matches
   `AC/DC` and `The Regrettes` matches `Regrettes`.
3. The remainder becomes the pool.

## How queries are planned

The API only searches by a single free-text string, so the pool is grouped:

- **Artists with 2+ pool songs** become one `artist` query that pages until the
  results run out. Paging stops early once every song in the group has matched.
- **Everything else** (single-song artists) becomes a `name` query.

The script prints the exact number of queries and asks for confirmation before
any request is made. Real request counts can be higher than the query count
because artist searches paginate (100 results per page, up to 40 pages).

If an artist query matches nothing at all, each song of that group is retried
once by name (disable with `"fallback_to_name_search": false`).

A hit is accepted when its title normalises to exactly the same string. Looser
prefix matches are only accepted when the hit's artist also lines up with the
playlist artist, which keeps obvious false positives out.

Titles are compared as words, not characters, and they may differ in three ways:

| Playlist title                     | Accepted hit title        | Why                                                                 |
| ---------------------------------- | ------------------------- | ------------------------------------------------------------------- |
| `Semi-Charmed Life`              | `Semi-Charmed Life '09` | the hit only *adds* version markers (`live`, `remix`, digits) |
| `Chapter 13/Non-Musical Silence` | `Chapter 13`            | multi-track rows are also matched part by part                      |
| `I'm a Mess (with YUNGBLUD)`     | `I'm a Mess`            | punctuation and `(...)` segments are normalised away              |

A hit whose title is **shorter** than the playlist title but is not a
`/`-separated part of it is rejected. That used to be accepted, and is how
`Hayloft` got downloaded for `Hayloft II` and `Saturday` for `Saturday Night's Alright For Fighting`. Loose matches that *are* accepted are marked in
`results.json` (`"match": "loose"`) and show a ⚠ in `downloads.html`. Set
`"allow_loose_title_matching": true` (or pass `--loose-titles`) to get the old,
more forgiving behaviour back.

## History modes

On a second run you are asked what to search:

1. **Only songs never searched before** — anything in the history is skipped.
2. **Never searched + previously not found** *(default)* — retries songs that
   had no result last time, which is useful after new charts get uploaded.
3. **Everything** — re-search the whole pool.

History is never replaced, only grown: existing entries keep their position and
get refreshed in place, new songs are appended. `results.json` is merged the same
way, so links found in earlier runs are still there (use `--fresh` to start over).

## Output

`results.json` — one entry per **found** song (misses are omitted):

```json
[
  {
    "name": "Be Kind",
    "artist": "Marshmello and Halsey",
    "match": "exact",
    "download_urls": [
      {
        "download_url": "https://rhythmverse.co/download_file/7-alex-montes/0c783e139c3d4ffe991364784c711134/Marshmello and Halsey - Be Kind.zip",
        "gameformat": "rv",
        "upload_date": "2026-08-29 07:11:31",
        "parts": { "guitar": 1, "bass": 2, "drums": 4, "vocals": 4, "keys": 0 },
        "match": "exact"
      }
    ]
  }
]
```

`parts` is the chart difficulty RhythmVerse reports for each instrument, with
`0` meaning **not charted** — it is what the "Parts" column and the
`--require-instruments` check use. `match` is `exact` when a title matched word
for word, or `loose` when it only matched after adding version words.

Only songs with at least one link are written — a song that was searched but not
found is skipped entirely, so every entry is actionable. Those misses are still
recorded in `search-history.json` with `"found": false` (which is what the
"never searched + previously not found" mode retries).

`download_url` is absolute — relative API paths get the `https://rhythmverse.co`
prefix, absolute ones (Google Drive, MediaFire, dingorb, …) are kept as-is.
`gameformat` is `file.gameformat` and `upload_date` is `file.upload_date`; either is
`null` if the API did not provide it.

`search-history.json`:

```json
[{ "artist": "Halsey", "name": "Colors", "found": true }]
```

## Browse and download

`downloads.html` turns `results.json` into a browsable download list: a sortable
table (song / artist / uploaded date), search across song, artist, host and URL,
format and host filters, a **Parts** column (G guitar, B bass, D drums, V vocals —
`+` charted, `−` missing, red when a part is missing), a ⚠ badge plus a
"Loose matches only" filter for hits whose title only matched approximately, and
a "mark as downloaded" checkbox per song that is remembered by the browser so you
can hide what you already grabbed. Every source link opens in a new tab, `copy`
copies the raw URL, and "Copy URLs" / "Copy list" export everything currently
visible (URLs or TSV).

Browsers do not let a `file://` page read local JSON, so serve the folder:

```powershell
cd search_rhythmverse
python -m http.server 8000
# then open http://localhost:8000/downloads.html
```

Or double-click `view_results.pyw`, which serves the folder on a free port and
opens the page for you. If the JSON still cannot be fetched, the page offers a
file picker / drag-and-drop fallback.

## Validate what you downloaded

`validate_downloads.py` audits a folder of downloaded packages against your own\ndata. It opens every file, reads the `songs.dta` inside it (STFS `CON`/`LIVE`/\n`PIRS` and PS3 `PKG`, quoted RB3 *and* unquoted RB1/RB2 dialect) and answers\nthree questions per package:\n\n1. **Is it on the playlists?** — matched with the same rules the searcher uses;\n   songs that match nothing are reported (with a hint when the artist or a\n   similar title *is* on a playlist, e.g. `Saturday` vs `Saturday Night's\n   Alright For Fighting`).\n2. **Do you already own it?** — compared against the file names in\n   `downloads_dir`.\n3. **Does it have every instrument?** — guitar, bass, drums and vocals must all be\n   charted inside the package (`rank` table, `tracks` list as fallback).\n\n``powershell\n# Report only (writes validation-report.csv next to the packages)\npython validate_downloads.py --dir \"D:\\Downloads\\New RB DLC\"\n\n# Move the failures into <dir>/_invalid/<reason>/\npython validate_downloads.py --dir \"D:\\Downloads\\New RB DLC\" --move\n``\n\n| Flag | Meaning |\n| --- | --- |\n| `--dir PATH` | Folder holding the downloaded packages (required) |\n| `--owned PATH` | Existing library folder (default: `downloads_dir` from `config.json`) |\n| `--playlists-dir PATH` | Folder with the playlist CSVs (default: `playlists`) |\n| `--instruments LIST` | Instruments every package must have (default: `guitar,bass,drums,vocals`) |\n| `--move` | Move invalid packages into `_invalid/<reason>/` |\n| `--invalid-name NAME` | Name of that folder (default: `_invalid`) |\n| `--report-name NAME` | CSV report written inside `--dir` (default: `validation-report.csv`) |\n| `--verbose` / `-v` | Print every package as it is checked |\n\nReasons are reported with a folder/priority order of `unreadable` →\n`already_owned` → `not_on_playlists` → `incomplete_instruments`; a package is\nplaced in the folder of its first matching reason but every reason is listed in\nthe report. A package that passes but whose title only matched after adding\nversion words is listed separately under *loose matches* so you can double-check\nit.\n\n## When the API misbehaves

RhythmVerse sometimes answers `HTTP 200` with `{"status": "error"}` — usually because
it is throttling. The script treats that as retryable rather than fatal:

1. The request is retried up to `max_retries` times with exponential backoff.
2. Pacing self-adjusts: each failure doubles the gap between requests (capped by
   `max_request_delay_seconds`), and it eases back to `request_delay_seconds` after
   20 clean requests in a row.
3. If a query still fails, it is **skipped and the run continues**. Pages that already
   succeeded are kept, so partial matches are not thrown away.
4. Skipped songs are deliberately **not** written to `search-history.json`. They stay
   "new" for the next run, so re-running retries exactly those and nothing else.
5. Backstop: `max_consecutive_failures` (default 25) stops the run if the API stays
   down that long. Set it to `0` to never stop on its own.

The end-of-run summary reports how many queries were skipped and lists the songs that
were left unsearched.

## Notes

- This uses RhythmVerse's public search endpoint, which this project does not control.
  Requests are sent as `application/x-www-form-urlencoded` POSTs with a `0.8s` delay
  by default.
- Page sizes above 250 are capped server-side, so `records_per_page` defaults to
  100. Exhausted searches come back as `returned: 0` with `songs: false`; the
  script handles that.
- `instruments` defaults to `["guitar", "vocals"]`, matching the form fields the
  RhythmVerse search UI sends. **That is a filter, not a requirement** — it measurably
  removes results (`halsey`: 30 hits without it, 8 with it; `the regrettes`: 5 → 4).
  The active filter is printed on every run. Use `--instruments none` (or
  `"instruments": []`) to search every instrument and maximise recall.
- `require_instruments` is the requirement half: with
  `"require_instruments": ["guitar", "bass", "drums", "vocals"]` a hit is only kept
  when its chart has all four parts (RhythmVerse's per-instrument difficulty, `0`
  = not charted). It catches keys/bass-only dance charts and instrumental charts
  before they are downloaded, but the metadata is only as good as the uploader's
  — validate the downloaded packages with `validate_downloads.py` before adding
  them to your library.
- A song missing from `results.json` usually just does not exist on RhythmVerse.
  Check the "Not found" list printed at the end of a run.
