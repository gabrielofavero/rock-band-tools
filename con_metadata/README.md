# CON Metadata

Double-click `con_metadata.pyw` on Windows. Select one file, several files, or a folder to preview the CON packages. The preview checks the file signature, so extensionless packages appear too. Folder scans can include subfolders. Click **Add metadata** as soon as a package appears to process the selection without waiting for preview to finish. Click a result to see its individual fields. **Stop** finishes the current package before stopping.

The tool saves metadata as an NTFS alternate data stream alongside the package's existing contents. The CON bytes stay intact. Extensionless packages work in the app and keep their filenames by default. When a package contains multiple songs, the app shows one row per song. Explorer shows only the package's song count for those files.

## Fields and requirements

- **Song details** include title, artist, album, album track number, year, genre, duration, song ID, master-recording flag, and embedded album-art availability.
- **Game Origin** uses recognized package tags or export credits. Enable **Look up game origins in Harmonix catalog** to fill missing values from Harmonix's song list using title and artist. The option downloads the public catalog without uploading filenames or track details. Catalog matches identify the song's listed release.
- **Charts and ranks** include individual standard and Pro instrument charts, harmony charts, the number of vocal parts, and band and instrument difficulty ranks.
- **Audio** includes channel count, sample rate, individual stem availability, and multitrack status. The audio check samples several parts of the MOGG to detect independent, audible stems. A **Yes** covers all charted instrument families, **Partial** covers some, and **No** means the check found no independent instrument stems. A blank means the tool could not verify the status.

Use Python 3.10 or later with Tkinter. Install `mido` and `numpy` with `python -m pip install mido numpy`. Put `ffmpeg` and `ffprobe` on PATH. Onyx is needed to read encrypted MOGGs and some container layouts. The app checks PATH, the `ONYX` environment variable, and the standard Onyx installation path.

Use an NTFS volume to store the metadata. Copies made with software or onto a drive that discards alternate streams can be scanned again.

## File Explorer columns

Install the included read-only Explorer handler once per Windows machine. The build needs CMake, Visual Studio 2022 with its C++ desktop tools, and a Windows SDK. From the repository root on x64 Windows, run:

```powershell
cmake -S con_metadata/explorer -B con_metadata/.explorer-build -G "Visual Studio 17 2022" -A x64
cmake --build con_metadata/.explorer-build --config Release
```

Use the matching `-A ARM64` on Windows ARM64. In an elevated 64-bit PowerShell session, run:

```powershell
.\con_metadata\explorer\Install-Explorer.ps1
```

The installer registers the property schema and the handler for `.con` and `.rb3con`. It checks for a competing property handler before registering. In Explorer, open the folder in **Details** view, right-click the column header, choose **More…**, and select the columns you want. Reopen Explorer if the new columns are missing.

For extensionless files, enable **Add .rb3con to extensionless files for Explorer** before clicking **Add metadata**, or rename a file yourself on the same volume. The opt-in rename preserves the metadata stream and keeps any existing destination file.

To remove Explorer integration, run the same script in elevated PowerShell with `-Action Uninstall`. The package metadata remains available for future installs.
