"""Open the tool as a window, or pass its usual arguments from a terminal."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from shared.launcher import Field, launch_script


if __name__ == "__main__":
    defaults = {}
    if len(sys.argv) == 1:
        from con_video_downloaded import load_tool_paths

        defaults = load_tool_paths()
    launch_script(
        Path(__file__).resolve().with_suffix(".py"), "Find videos for RB3 CONs",
        [
            Field("CON library folder", kind="folder", required=True),
            Field("Local MP4 folder (optional)", "--videos-dir", "folder"),
            Field("Pair local MP4s only", "--local-only", "check"),
            Field("Resolution cap (optional)", "--max-height", "choice",
                  choices=("", "480", "720", "1080", "1440", "2160")),
            Field("Sync to CON audio and mute video", "--sync", "check"),
            Field("Search history", "--history-mode", "choice", "new",
                  choices=("new", "new-and-missing")),
            Field("yt-dlp executable (optional)", "--yt-dlp", "file", defaults.get("YT_DLP", "")),
            Field("Onyx executable (optional)", "--onyx", "file", defaults.get("ONYX", "")),
            Field("FFmpeg executable (optional)", "--ffmpeg", "file", defaults.get("FFMPEG", "")),
        ],
        action="Find and pair",
    )
