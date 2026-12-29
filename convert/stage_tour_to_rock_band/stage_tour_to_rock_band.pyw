"""List and export Stage Tour songs from a window or the command line."""

from pathlib import Path
import os
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from shared.launcher import Field, Launcher, console_python
from shared.tool_paths import executable_default


def select_song(parent, output, target):
    import tkinter as tk
    from tkinter import ttk

    rows = (line.split("\t", 2) for line in output.splitlines())
    songs = sorted(
        (tuple(row) for row in rows if len(row) == 3 and row[0] != "ID"),
        key=lambda song: (song[1].casefold(), song[2].casefold()),
    )
    dialog = tk.Toplevel(parent)
    dialog.title("Choose a Stage Tour song")
    dialog.geometry("560x440")
    dialog.transient(parent)
    dialog.grab_set()

    search = tk.StringVar(master=dialog)
    ttk.Label(dialog, text="Filter by title, artist or ID").pack(anchor="w", padx=10, pady=(10, 0))
    entry = ttk.Entry(dialog, textvariable=search)
    entry.pack(fill="x", padx=10, pady=6)
    list_panel = ttk.Frame(dialog)
    list_panel.pack(fill="both", expand=True, padx=10)
    listing = tk.Listbox(list_panel, exportselection=False)
    listing.pack(side="left", fill="both", expand=True)
    scrollbar = ttk.Scrollbar(list_panel, command=listing.yview)
    scrollbar.pack(side="right", fill="y")
    listing.configure(yscrollcommand=scrollbar.set)
    matches = []

    def filter_songs(*_):
        query = search.get().strip().casefold()
        matches[:] = [song for song in songs if query in " ".join(song).casefold()]
        listing.delete(0, "end")
        for _, title, artist in matches:
            listing.insert("end", f"{title} — {artist}")
        if matches:
            listing.selection_set(0)

    def accept(_event=None):
        selected = listing.curselection()
        if selected:
            target.set(matches[selected[0]][0])
            dialog.destroy()

    search.trace_add("write", filter_songs)
    ttk.Button(dialog, text="Select song", command=accept).pack(anchor="e", padx=10, pady=10)
    listing.bind("<Double-Button-1>", accept)
    dialog.bind("<Return>", accept)
    dialog.bind("<Escape>", lambda _event: dialog.destroy())
    filter_songs()
    entry.focus_set()


def configured_game_folder(python):
    configured = os.environ.get("STAGE_TOUR_GAME_DIR")
    if not configured and (HERE / ".env").is_file():
        try:
            from dotenv import dotenv_values
        except ImportError:
            result = subprocess.run(
                [python, "-X", "utf8", "-c",
                 "from dotenv import dotenv_values; print(dotenv_values('.env').get('STAGE_TOUR_GAME_DIR') or '')"],
                cwd=HERE, capture_output=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode == 0:
                configured = result.stdout.strip()
        else:
            configured = dotenv_values(HERE / ".env").get("STAGE_TOUR_GAME_DIR")
    return str(Path(configured).expanduser()) if configured else ""


def gui():
    local_python = HERE / ".venv" / "Scripts" / "python.exe"
    python = str(local_python) if local_python.is_file() else console_python(sys.executable)
    app = Launcher("Stage Tour to Rock Band",
                   [python, "-u", "-X", "utf8", str(Path(__file__).resolve())], cwd=HERE)

    game = Field("Stage Tour game folder (optional)", "--game-dir", "folder", configured_game_folder(python))
    onyx = Field("Onyx executable (optional)", "--onyx", "file", executable_default("ONYX", HERE))

    def game_arguments(values):
        folder = values[game.label].strip()
        return ["--game-dir", folder] if folder else []

    def command(action):
        def prepare(values, args):
            game_args = game_arguments(values)
            return [*game_args, action, *args[len(game_args):]]
        return prepare

    def browse_songs(variables):
        values = {game.label: variables[game.label].get()}
        app.run([*game_arguments(values), "list"],
                on_success=lambda output: select_song(app.root, output, variables["Song title or ID"]))

    app.add_form("Export song", [
        game,
        Field("Song title or ID", required=True),
        Field("Output format", "--format", "choice", "onyx", choices=("onyx", "rb3con")),
        Field("New output folder or file (optional)", "--output", "save"),
        onyx,
    ], action="Export", prepare=command("export"), populate=("Choose song…", browse_songs))
    app.add_form("Convert chart", [
        Field("Export folder containing chart.stsg", kind="folder", required=True),
    ], prefix=("convert-chart",), action="Generate MIDI")
    app.add_form("Build CON", [
        Field("Onyx project (song.yml)", kind="file", required=True, filetypes=(("Onyx projects", "*.yml"),)),
        Field("CON output path", "--output", "save", required=True),
        onyx,
    ], prefix=("build-con",), action="Build CON")
    app.add_form("Repair CON vocals", [
        game,
        Field("Folder containing Stage Tour CONs", kind="folder", required=True),
        Field("Output folder", "--output", "folder", required=True),
        onyx,
    ], action="Repair vocals", prepare=command("repair-con-vocals"))
    app.root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        if onyx := executable_default("ONYX", HERE):
            os.environ["ONYX"] = onyx
        sys.path.insert(0, str(HERE / "src"))
        from stage_tour_onyx.cli import main

        raise SystemExit(main())
    gui()
