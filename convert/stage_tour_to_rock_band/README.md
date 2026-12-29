# Convert Stage Tour songs to Rock Band

Lists songs from a local Stage Tour installation and exports them as Onyx projects or Xbox 360 Rock Band 3 CONs.

After setup, double-click `stage_tour_to_rock_band.pyw`. Choose a song to export, or switch tabs to convert an existing chart, build a CON, or repair vocals. The launcher uses the local `.venv` when present and looks for `.env` in this folder.

**Tested only on the Windows Store (Xbox PC) build of Stage Tour, version 1.1.0.0 (x64).**

## Setup

Run these commands from this folder in PowerShell with 64-bit Python 3.11 or later.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
Copy-Item .env.example .env
```

Set `STAGE_TOUR_GAME_DIR` in `.env` to the game directory containing `ProjectRebirth_Data`. An environment variable of the same name takes precedence over `.env`. Use `--game-dir` before the subcommand to override both for a single run.

If you already have an editable install in the former `stage_tour_song_converter` directory, its virtual environment and exports are still there. To reuse the existing environment without reinstalling, run the following from `convert/stage_tour_to_rock_band`.

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
..\..\stage_tour_song_converter\.venv\Scripts\python.exe -m stage_tour_onyx --help
```

Use the same `python.exe -m stage_tour_onyx` command prefix for the examples below and pass the path to your previous exports when needed.

## Usage

```powershell
.\.venv\Scripts\stage-tour.exe list
.\.venv\Scripts\stage-tour.exe export
.\.venv\Scripts\stage-tour.exe export "Do Me Like That"
.\.venv\Scripts\stage-tour.exe export theparadox_domelikethat --output exports/paradox
.\.venv\Scripts\stage-tour.exe convert-chart exports/theparadox_domelikethat
```

`list` shows every record in the local archive, including hidden and calibration entries. Run `export` by itself to search by partial title, artist, or ID and then select a song by number. For scripts, pass a song ID, an exact title, or `Artist - Title` directly. The default destination is `exports/<song-id>`. Choose a new destination for each export.

The default export uses the FMOD library installed with Stage Tour. It saves WAV stems, cover art when available, source metadata, and the original chart. Songs with supported playable parts also get `notes.mid` and `song.yml`. Open `song.yml` in Onyx to build the RB3 target, or use `song.ini` for a Clone Hero-style import. Run `convert-chart` to regenerate the MIDI for an existing export.

Use `--format rb3con` to build an Xbox 360 Rock Band 3 CON directly. This requires the Onyx CLI on PATH or in the standard Windows OnyxToolkit installation directory. Pass `--onyx` to select another executable. The default destination is `exports/<song-id>.rb3con`; pass `--output` to choose a file path.

```powershell
.\.venv\Scripts\stage-tour.exe export theparadox_domelikethat --format rb3con
```

Use `build-con` to build a CON from a previously exported project. Both commands set the package's song source to `Stage Tour`.

```powershell
.\.venv\Scripts\stage-tour.exe build-con exports/theparadox_domelikethat/song.yml --output exports/theparadox_domelikethat_rb3con
```

Use `repair-con-vocals` to restore vocal pitch glides in existing Stage Tour CONs.
Pass a CON file or a folder of CONs. The command reads the original Stage Tour chart
and writes a verified copy of each changed package to the output folder, keeping the
packaged audio and other assets.

```powershell
.\.venv\Scripts\stage-tour.exe repair-con-vocals "path\to\Stage Tour CONs" --output exports/repaired
```
