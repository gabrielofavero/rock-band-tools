"""Open the tool as a window, or pass its usual arguments from a terminal."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from shared.launcher import Field, launch_script


if __name__ == "__main__":
    launch_script(
        Path(__file__).resolve().with_suffix(".py"), "Clone Hero ZIP to RB3 CON",
        [Field("Select a Clone Hero ZIP", kind="file", filetypes=(("ZIP archives", "*.zip"),))],
        quick_pick=True,
    )
