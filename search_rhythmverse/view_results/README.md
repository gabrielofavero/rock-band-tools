# View RhythmVerse Results

`downloads.html` turns `results.json` into a browsable download list: a sortable
table (song / artist / uploaded date), search across song, artist, host and URL,
format and host filters, a **Parts** column (G guitar, B bass, D drums, V vocals —
`+` charted, `−` missing, red when a part is missing), a ⚠ badge plus a
"Loose matches only" filter for hits whose title only matched approximately, and
a "mark as downloaded" checkbox per song that is remembered by the browser so you
can hide what you already grabbed. Every source link opens in a new tab, `copy`
copies the raw URL, and "Copy URLs" / "Copy list" export everything currently
visible (URLs or TSV).

## Usage

Double-click `view_results.pyw` on Windows or run it from this folder with Python 3.

```powershell
python view_results.pyw
```

The viewer serves the shared RhythmVerse folder on localhost and opens `downloads.html` in your browser. It loads `../results.json` automatically when present. Use the page's file picker to load results from a different location. Pass `--port PORT` to choose the preferred port or `--no-browser` to skip opening a browser tab.
