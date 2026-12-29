"""Open the CON formatter or run it from Command Prompt with arguments."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from shared.launcher import Field, launch_script
from shared.tool_paths import executable_default


if __name__ == "__main__":
    launch_script(HERE / "format_con_library.py", "Format CON library", [
        Field("CON library folder", "--dir", "folder", required=True),
        Field("Preview only", "--dry-run", "check", "1"),
        Field("Onyx executable (optional)", "--onyx", "file", executable_default("ONYX")),
    ])
