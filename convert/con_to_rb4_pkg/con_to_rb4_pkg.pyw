"""Open the CON to Rock Band 4 add-on converter in a window."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from shared.launcher import Field, Launcher, cli_script, console_python


if __name__ == "__main__":
    script = Path(__file__).resolve().with_suffix(".py")
    if len(sys.argv) > 1:
        cli_script(script)
    else:
        app = Launcher("CON to Rock Band 4 Add-ons", [console_python(sys.executable), "-u", "-X", "utf8", str(script)])
        settings = [
            Field("Export format", "--format", kind="choice", choices=("folder", "pkg"), default="folder"),
            Field("Output folder", "--output-dir", kind="folder", required=True),
            Field("RB4PC folder", "--rb4pc", kind="folder"),
        ]
        app.add_form("Single package", [
            Field("CON package", kind="file", required=True),
            *settings,
        ], action="Convert")
        app.add_form("Batch", [
            Field("CON folder", kind="folder", required=True),
            *settings,
            Field("Package limit", "--limit"),
            Field("Parallel conversions", "--jobs", default="1"),
        ], action="Convert")
        app.root.mainloop()
