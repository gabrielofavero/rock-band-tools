"""Open the tool as a window, or pass its usual arguments from a terminal."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from shared.launcher import Field, launch_script


if __name__ == "__main__":
    playlists = owned = None
    if len(sys.argv) == 1:
        from validate_downloaded_dlc_against_playlists import input_folders

        try:
            playlists, owned = input_folders()
        except SystemExit:
            # The worker displays the configuration error in the run log.
            pass
    launch_script(
        Path(__file__).resolve().with_suffix(".py"), "Validate RhythmVerse downloads",
        [
            Field("Downloaded package folder", "--dir", "folder", required=True),
            Field("Owned DLC folder (optional)", "--owned", "folder", str(owned or "")),
            Field("Playlist CSV folder", "--playlists-dir", "folder", str(playlists or "")),
            Field("Instruments", "--instruments", default="guitar,bass,drums,vocals"),
            Field("Minimum instrument count (optional)", "--min-instruments"),
            Field("Move invalid packages into _invalid", "--move", "check"),
        ],
        action="Validate",
    )
