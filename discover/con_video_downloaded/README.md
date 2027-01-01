# Find and pair videos for RB3 CONs

Double-click `con_video_downloaded.pyw`, select your CON library folder, and click **Find and pair**.

The launcher prefills `YT_DLP`, `ONYX`, and `FFMPEG` from the tool's configuration. To set paths for this tool, copy the local `.env.example` to `.env` in this folder. The launcher checks explicit paths first, then environment variables, the tool's `.env`, and the repository's `.env`.

You can pass the library folder directly. The tool scans its subfolders for Xbox 360 CON packages, including customs with `.con`, `.rb3con`, or no extension. It checks for a sibling MP4 with the same stem first. For example, `My Song.rb3con` pairs with `My Song.mp4`. It reports packages with multiple songs when a single sidecar would be ambiguous.

## Search for video links

Put `yt-dlp` on `PATH` or supply `--yt-dlp` with the path to the executable. The copy bundled with SlopSync can be used here. The tool searches YouTube metadata using the artist and title in `songs.dta`, favors official videos, and prints candidate links for review. The search retrieves metadata only. A candidate still needs a local MP4 to become a sidecar, unless `--download` is used.

The scan records completed searches and local pairings in `.con-video-history.sqlite3` inside the selected folder. When an unpaired CON has history, the terminal offers **Just new** or **New and previously not found**. A prior candidate link is shown again while its CON is unpaired. Search errors stay eligible for retry. Use `--history-mode new` or `--history-mode new-and-missing` for unattended runs. Without a terminal or explicit mode it searches only new entries.

## Download and pair in one run

Check **Download YouTube videos** in the launcher, or add `--download`:

```powershell
py -3 .\discover\con_video_downloaded\con_video_downloaded.py "D:\RB3 DLC" --download --max-height 1080 --sync
```

For each unpaired CON without a local MP4, the tool searches YouTube, downloads the match up to the resolution cap (1080p without one) into the local MP4 folder as `CON name.mp4`, and pairs it in the same run. Downloads go to `<CON folder>\videos` when no `--videos-dir` is given. A link saved by an earlier search is reused instead of searching again. Downloaded files are kept, so a re-run does not download them again. `--download` cannot be combined with `--local-only`.

## Pair local MP4s

```powershell
py -3 .\discover\con_video_downloaded\con_video_downloaded.py "D:\RB3 DLC" --videos-dir "D:\My Music Videos" --local-only
```

The source video can use the CON's stem or an `Artist - Title.mp4` name matching the CON metadata. By default, matching local files are copied as supplied. Existing sidecars are skipped. Remove `--local-only` to search for links for the remaining eligible CONs in the same run. Use `--onyx PATH` if a CON requires Onyx fallback extraction.

## Compress and sync local video

Use **Resolution cap** and **Sync to CON audio and mute video** in the launcher (with a local MP4 folder or **Download YouTube videos**), or run:

```powershell
py -3 .\discover\con_video_downloaded\con_video_downloaded.py "D:\RB3 DLC" --videos-dir "D:\My Music Videos" --local-only --max-height 1080 --sync
```

Compression needs FFmpeg with libx264. Set `FFMPEG`, pass `--ffmpeg PATH`, or put it on PATH. The 1080p preset fits the video within 1920×1080 without upscaling. It produces H.264 with CRF 22. File size varies with the footage. Sync additionally needs NumPy (`py -3 -m pip install numpy`) and a source MP4 with an audio track.

If NumPy is missing, the error shows the exact Python executable used by the tool. Install it into that interpreter; double-clicking the launcher can use a different Python version from the `python` command. In PowerShell, prefix a quoted executable path with `&` to run the displayed command.

Sync compares five audio sections against a mix of the CON stems. It applies an offset when at least three confident sections agree across the song. A positive offset trims the video and a negative offset adds black frames at the start. The synced sidecar is silent so the game can play the CON audio. An uncertain match, a detected edit, or timing drift blocks the sidecar and reports an error. The CON and source MP4 are left untouched.
