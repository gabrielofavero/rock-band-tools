# Find and pair videos for RB3 CONs

Double-click `con_video_downloaded.pyw`, select your CON library folder, and click **Find and pair**.

The launcher prefills `YT_DLP` and `ONYX` from the repository's `.env`. To use different paths for this tool, copy the local `.env.example` to `.env` in this folder. The launcher checks explicit paths first, then environment variables, the tool's `.env`, and the repository's `.env`.

You can pass the library folder directly. The tool scans its subfolders for Xbox 360 CON packages, including customs with `.con`, `.rb3con`, or no extension. It checks for a sibling MP4 with the same stem first. For example, `My Song.rb3con` pairs with `My Song.mp4`. It reports packages with multiple songs when a single sidecar would be ambiguous.

## Search for video links

Put `yt-dlp` on `PATH` or supply `--yt-dlp` with the path to the executable. The copy bundled with SlopSync can be used here. The tool searches YouTube metadata using the artist and title in `songs.dta`, favors official videos, and prints candidate links for review. The search retrieves metadata only. A candidate still needs a local MP4 to become a sidecar.

The scan records completed searches and local pairings in `.con-video-history.sqlite3` inside the selected folder. When an unpaired CON has history, the terminal offers **Just new** or **New and previously not found**. A prior candidate link is shown again while its CON is unpaired. Search errors stay eligible for retry. Use `--history-mode new` or `--history-mode new-and-missing` for unattended runs. Without a terminal or explicit mode it searches only new entries.

## Pair local MP4s

```powershell
py -3 .\discover\con_video_downloaded\con_video_downloaded.py "D:\RB3 DLC" --videos-dir "D:\My Music Videos" --local-only
```

The source video can use the CON's stem or an `Artist - Title.mp4` name matching the CON metadata. Matching local files are copied beside the CON without overwriting an existing MP4. Remove `--local-only` to search for links for the remaining eligible CONs in the same run. Use `--onyx PATH` if a CON requires Onyx fallback extraction. The tool leaves the CON and its audio untouched and copies video timing as supplied.
