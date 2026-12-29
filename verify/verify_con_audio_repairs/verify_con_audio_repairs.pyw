"""Open the tool as a window, or pass its usual arguments from a terminal."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from shared.launcher import Field, launch_script


if __name__ == "__main__":
    onyx = ""
    if len(sys.argv) == 1:
        from repair.fix_con_audio_for_yarg.fix_con_audio_for_yarg import resolve_onyx

        try:
            onyx = str(resolve_onyx(None))
        except SystemExit:
            pass
    launch_script(
        Path(__file__).resolve().with_suffix(".py"), "Verify CON audio repairs",
        [
            Field("Work and backup folder", "--work-dir", "folder", str(ROOT / "_work")),
            Field("Repair log (optional)", "--log", "file", filetypes=(("Repair logs", "*.jsonl"),)),
            Field("Sample size (0 checks all)", "--sample", default="0"),
            Field("Onyx executable (optional)", "--onyx", "file", onyx),
        ],
        action="Verify",
    )
