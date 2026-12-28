# Add CON metadata for Windows Explorer

Double-click `add_con_explorer_metadata.pyw` on Windows. Select one file, several files, or a folder to preview the CON packages. The preview checks the file signature, so extensionless packages appear too. Folder scans can include subfolders. Click **Add metadata** as soon as a package appears to process the selection without waiting for preview to finish. Click a result to see its individual fields. **Stop** finishes the current package before stopping.

The tool saves Windows metadata in an NTFS alternate data stream. Extensionless packages work in the app and keep their filenames by default. When a package contains multiple songs, the app shows one row per song. Explorer shows only the package's song count for those files.

## Fields and requirements

- **Exact metadata names** (the Windows property schema names; Explorer displays the labels in parentheses):
  - Song and package: `RockBandTools.CON.Title` (Song Title), `RockBandTools.CON.Artist` (Song Artist), `RockBandTools.CON.Album` (Song Album), `RockBandTools.CON.Genre` (Song Genre), `RockBandTools.CON.Duration` (Song Duration), `RockBandTools.CON.Origin` (Game Origin), `RockBandTools.CON.Multitrack` (Multitrack), `RockBandTools.CON.MasterRecording` (Master Recording), `RockBandTools.CON.SongID` (Song ID), `RockBandTools.CON.AlbumArt` (Album Art), `RockBandTools.CON.AlbumTrack` (Album Track Number), `RockBandTools.CON.ReleaseYear` (Release Year), `RockBandTools.CON.VocalParts` (Vocal Parts), `RockBandTools.CON.AudioChannels` (Audio Channels), `RockBandTools.CON.SampleRate` (Audio Sample Rate), and `RockBandTools.CON.SongCount` (Package Song Count).
  - Charts: `RockBandTools.CON.Guitar` (Guitar Chart), `RockBandTools.CON.Bass` (Bass Chart), `RockBandTools.CON.Drums` (Drums Chart), `RockBandTools.CON.Keys` (Keys Chart), `RockBandTools.CON.Vocals` (Vocals Chart), `RockBandTools.CON.ProGuitar` (Pro Guitar Chart), `RockBandTools.CON.ProBass` (Pro Bass Chart), `RockBandTools.CON.ProKeys` (Pro Keys Chart), `RockBandTools.CON.RhythmGuitar` (Rhythm Guitar Chart), `RockBandTools.CON.CoopGuitar` (Co-op Guitar Chart), `RockBandTools.CON.Harmony2` (Harmony 2 Chart), and `RockBandTools.CON.Harmony3` (Harmony 3 Chart).
  - Stems: `RockBandTools.CON.GuitarStem` (Guitar Stem), `RockBandTools.CON.BassStem` (Bass Stem), `RockBandTools.CON.DrumsStem` (Drums Stem), `RockBandTools.CON.KeysStem` (Keys Stem), `RockBandTools.CON.VocalsStem` (Vocals Stem), and `RockBandTools.CON.RhythmGuitarStem` (Rhythm Guitar Stem).
  - Ranks: `RockBandTools.CON.BandRank` (Band Rank), `RockBandTools.CON.GuitarRank` (Guitar Rank), `RockBandTools.CON.BassRank` (Bass Rank), `RockBandTools.CON.DrumsRank` (Drums Rank), `RockBandTools.CON.KeysRank` (Keys Rank), `RockBandTools.CON.VocalsRank` (Vocals Rank), `RockBandTools.CON.ProGuitarRank` (Pro Guitar Rank), `RockBandTools.CON.ProBassRank` (Pro Bass Rank), `RockBandTools.CON.ProKeysRank` (Pro Keys Rank), `RockBandTools.CON.RhythmGuitarRank` (Rhythm Guitar Rank), and `RockBandTools.CON.CoopGuitarRank` (Co-op Guitar Rank).
- **Song details** include title, artist, album, album track number, year, genre, duration, song ID, master-recording flag, and embedded album-art availability.
- **Game Origin** uses recognized package tags or export credits. Enable **Look up game origins in Harmonix catalog** to fill missing values from Harmonix's song list using title and artist. The option downloads the public catalog without uploading filenames or track details. Catalog matches identify the song's listed release.
- **Charts and ranks** include individual standard and Pro instrument charts, harmony charts, the number of vocal parts, and band and instrument difficulty ranks.
- **Audio** includes channel count, sample rate, individual stem availability, and multitrack status. The audio check samples several parts of the MOGG to detect independent, audible stems. A **Yes** covers all charted instrument families, **Partial** covers some, and **No** means the check found no independent instrument stems. A blank means the tool could not verify the status.

Both Custom Songs options are enabled by default. You can turn them off independently.

- **Use Custom Songs for blank Windows origins** fills the Origin displayed in the app and File Explorer.
- **Use Custom Songs for blank CON origins (Onyx)** writes the `customs` origin tag to the song's embedded `songs.dta`. The app verifies the repack before replacing the CON. This option requires Onyx and applies to CON packages.

The app checks embedded game tags, export credits, and any enabled catalog lookup before applying the fallback.

Use Python 3.10 or later with Tkinter. Install `mido` and `numpy` with `python -m pip install mido numpy`. Put `ffmpeg` and `ffprobe` on PATH. Onyx is needed to read encrypted MOGGs and some container layouts. The app checks PATH, the `ONYX` environment variable, and the standard Onyx installation path.

Use an NTFS volume to store the metadata. Copies made with software or onto a drive that discards alternate streams can be scanned again.

## File Explorer columns

Windows selects this property handler by filename extension. Extensionless CONs can store the same metadata and display it in the CON Metadata app, but their custom columns in a regular File Explorer folder stay blank.

Install the included read-only Explorer handler once per Windows machine. The build needs CMake, Visual Studio 2022 with its C++ desktop tools, and a Windows SDK. From the repository root on x64 Windows, run:

```powershell
cmake -S library/add_con_explorer_metadata/explorer -B library/add_con_explorer_metadata/.explorer-build -G "Visual Studio 17 2022" -A x64
cmake --build library/add_con_explorer_metadata/.explorer-build --config Release
```

Use the matching `-A ARM64` on Windows ARM64. In an elevated 64-bit PowerShell session, run:

```powershell
.\library\add_con_explorer_metadata\explorer\Install-Explorer.ps1
```

The installer registers the property schema and the handler for `.con` and `.rb3con`. It checks for a competing property handler before registering. In Explorer, open the folder in **Details** view, right-click the column header, choose **More…**, and select the columns you want. Reopen Explorer if the new columns are missing.

For extensionless files, enable **Add .rb3con to extensionless files for Explorer** before clicking **Add metadata**, or rename a file yourself on the same volume. The opt-in rename preserves the metadata stream and keeps any existing destination file.

### Show metadata for an existing file

In PowerShell, set the folder and filename to an extensionless song you want to show. This example checks that the song already has a metadata stream, then renames that file in place. If the stream is missing, use **Add metadata** in the app first.

```powershell
$library = 'D:\Games\Rock Band DLCs'
$song = '+44 - 155'
$file = Join-Path $library $song
Get-Item -LiteralPath $file -Stream 'RockBand.CON.Metadata' -ErrorAction Stop
Rename-Item -LiteralPath $file -NewName "$song.rb3con" -ErrorAction Stop
Invoke-Item -LiteralPath $library
```

In Explorer, choose **View → Details**, then right-click a column heading and choose **More…**. Check **Game Origin** under G and **Multitrack** under M, then click **OK**. If the columns are missing from the list after installing the handler, close the Explorer window and reopen the folder. A blank cell means the scan did not save a value for that field.

If the file is already a `.con` or `.rb3con`, skip the rename. Update any shortcuts or symbolic links that point to a file you rename.

To remove Explorer integration, run the same script in elevated PowerShell with `-Action Uninstall`. The package metadata remains available for future installs.
