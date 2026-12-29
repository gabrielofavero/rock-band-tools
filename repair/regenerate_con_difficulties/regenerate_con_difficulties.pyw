"""Open the tool as a window, or pass its usual arguments from a terminal."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from shared.launcher import Field, launch_script
from shared.tool_paths import executable_default


if __name__ == "__main__":
    launch_script(
        Path(__file__).resolve().with_suffix(".py"), "Regenerate CON difficulties",
        [
            Field("DLC folder", "--dir", "folder", required=True),
            Field("DLC audit CSV", "--report", "file", str(ROOT / "audit_dlcs.csv"),
                  filetypes=(("CSV reports", "*.csv"),)),
            Field("Instrument (optional)", "--instrument", "choice",
                  choices=("", "Guitar", "Bass", "Drums", "Keys", "Pro Keys")),
            Field("Package filename (optional)", "--file"),
            Field("Repaired copies folder (blank to preview)", "--build", "folder"),
            Field("Onyx executable (optional)", "--onyx", "file", executable_default("ONYX")),
        ],
    )
