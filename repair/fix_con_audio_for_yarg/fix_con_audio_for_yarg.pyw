"""Open the tool as a window, or pass its usual arguments from a terminal."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from shared.launcher import Field, launch_script


if __name__ == "__main__":
    onyx = ""
    if len(sys.argv) == 1:
        from fix_con_audio_for_yarg import resolve_onyx

        try:
            onyx = str(resolve_onyx(None))
        except SystemExit:
            pass
    launch_script(
        Path(__file__).resolve().with_suffix(".py"), "Fix CON audio for YARG",
        [
            Field("DLC folder", "--dlc-dir", "folder", required=True),
            Field("YARG error report (optional)", "--badsongs", "file", filetypes=(("Text reports", "*.txt"),)),
            Field("Scan without repairing", "--scan-only", "check", "1"),
            Field("Onyx executable (optional)", "--onyx", "file", onyx),
            Field("Work and backup folder (optional)", "--work-dir", "folder"),
        ],
    )
