"""Open the tool as a window, or pass its usual arguments from a terminal."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from shared.launcher import Field, launch_script


if __name__ == "__main__":
    launch_script(
        Path(__file__).resolve().with_suffix(".py"), "Quarantine YARG songs",
        [
            Field("YARG error report", kind="file", required=True, filetypes=(("Text reports", "*.txt"),)),
            Field("Preview moves only", "--dry-run", "check", "1"),
        ],
    )
