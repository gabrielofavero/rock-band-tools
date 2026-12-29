"""Open the tool as a window, or pass its usual arguments from a terminal."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from shared.launcher import Field, Launcher, choose_path, cli_script, console_python

SCRIPT = Path(__file__).resolve().with_suffix(".py")


def gui():
    from tkinter import messagebox

    from find_rhythmverse_charts import load_config, resolve_path

    app = Launcher("Find RhythmVerse charts", [console_python(sys.executable), "-u", "-X", "utf8", str(SCRIPT)])
    config_field = "Configuration JSON"
    paths = {
        "Playlist CSV folder": ("playlists_dir", "--playlists-dir", "playlists"),
        "Owned DLC folder": ("downloads_dir", "--downloads-dir", None),
        "Results folder": ("output_dir", "--output-dir", "."),
    }
    parts_field = "Required instruments (comma-separated)"

    def defaults(filename=None):
        config, path = load_config(filename, explicit=bool(filename), quiet=True)
        values = {
            label: str(resolve_path(config.get(key) or fallback, config["__base_dir"]) or "")
            for label, (key, _, fallback) in paths.items()
        }
        values[config_field] = str(path) if path and path.is_file() else ""
        values[parts_field] = ",".join(config.get("require_instruments") or [])
        return values

    def browse_config(variables):
        selection = choose_path(
            app.root, Field(config_field, kind="file", filetypes=(("JSON files", "*.json"),)),
            variables[config_field].get() or str(SCRIPT.parent),
        )
        if selection:
            try:
                values = defaults(selection)
            except SystemExit as exc:
                messagebox.showerror(app.root.title(), str(exc), parent=app.root)
                return
            for label, value in values.items():
                variables[label].set(value)

    try:
        values = defaults()
    except SystemExit as exc:
        values = {}
        app.append(f"{exc}\n")

    def prepare(form, args):
        # An empty required-instrument field explicitly allows partial charts.
        if not form[parts_field]:
            args.extend(("--require-instruments", "none"))
        return [*args, "--yes"]

    app.add_form("Find charts", [
        Field(config_field, "--config", "readonly", values.get(config_field, "")),
        *(Field(label, flag, "folder", values.get(label, "")) for label, (_, flag, _) in paths.items()),
        Field(parts_field, "--require-instruments", default=values.get(parts_field, "")),
        Field("Search history", "--history-mode", "choice", "new-and-missing",
              choices=("new", "new-and-missing", "all")),
        Field("Replace existing results", "--fresh", "check"),
        Field("Preview search plan only", "--dry-run", "check", "1"),
    ], prepare=prepare, populate=("Load config…", browse_config))
    app.root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        cli_script(SCRIPT)
    else:
        gui()
