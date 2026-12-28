# Mix CON audio stems to MP3

`mix_con_stems_to_mp3.pyw` mixes audio stems from an Xbox 360 Rock Band 3 CON package into a stereo MP3. It accepts files with or without an `.rb3con` extension.

## Setup

- Install Python 3.10 or later and run `python -m pip install numpy`.
- Put the command-line version of Onyx on your PATH, set the `ONYX` environment variable, or pass `--onyx "C:\path\to\onyx.exe"`. The script also checks the standard Windows OnyxToolkit installation directory.
- Put `ffmpeg` and `ffprobe` on your PATH. FFmpeg needs the `libmp3lame` encoder.

## Windows GUI

Double-click `mix_con_stems_to_mp3.pyw` or run `python .\mix_con_stems_to_mp3.pyw` without arguments to open the GUI. Use **Add songs** to select one or more packages, including files without an extension. Pick a preset or choose **Manual** to keep or exclude selected stems. Choose whether to save each MP3 alongside its source package or send all MP3s to a shared folder, then select **Export MP3s**.

GUI exports use `Artist - Song.mp3` by default. Check **Include preset in filename** to use names like `Artist - Song - Drumless Track.mp3`. Check **Replace existing MP3s** to replace a matching file after the new mix encodes successfully. With replacement unchecked, the export log reports the collision and the batch continues.

The export log shows each result. Use the command-line `--song` option to select a track from a package that contains multiple songs.

## Command-line preset mixes

Run the same file with `python` (or the Windows `py` launcher) and pass the song package and options.

```powershell
python .\mix_con_stems_to_mp3.pyw "The Paradox - Do Me Like That" --preset drumless
```

| Preset | Audio included | Default album tag |
| --- | --- | --- |
| `drumless` | All music stems except drums | Drumless Tracks |
| `isolated-drums` | Drums only | Isolated Drums |
| `isolated-vocals` | Vocals only | Isolated Vocals |
| `karaoke` | All music stems except vocals | Karaoke |

Presets replace the album tag and omit both the track and disc numbers by default. Use `--preset-tag name` to append a label such as ` - Drumless Track` to the title, or `--preset-tag none` to skip preset labeling. Use `--keep-track-number` to retain the source track number and `--tag disc=2` to set a disc number.

## Custom mixes

```powershell
python .\mix_con_stems_to_mp3.pyw "The Paradox - Do Me Like That" --keep bass,guitar,backing -o "Practice Mix.mp3"
python .\mix_con_stems_to_mp3.pyw "The Paradox - Do Me Like That" --discard drums,vocals
```

`--keep` selects only the listed stems. `--discard` removes the listed stems from the mix. Running without a preset or stem selection mixes all available music stems. Valid names are `drums`, `bass`, `guitar`, `vocals`, `keys`, `rhythm`, `backing`, and `crowd`. Crowd audio is excluded unless you explicitly keep it.

## Metadata and output

```powershell
python .\mix_con_stems_to_mp3.pyw "The Paradox - Do Me Like That" --preset karaoke --tag "album=Practice Mixes" --tag genre=Rock --cover ".\cover.png"
```

The MP3 uses the package's available song tags and cover art. Repeat `--tag KEY=VALUE` to override multiple tags, use `--tag KEY=` to clear one, and use `--remove-track-number` to omit the track number from a custom mix.

The script writes the MP3 to the current directory unless you pass `-o`. It won't overwrite an existing file. For a package with several songs, pass `--song` with the song key, ID, or title.

The MP3 bitrate is capped at 320 kbps. The script estimates a suitable bitrate from the selected channels' share of the Vorbis stream. Packages without usable multitracks exit with an error and leave no MP3.

Run `python .\mix_con_stems_to_mp3.pyw --help` for the full option list.
