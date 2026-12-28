#!/usr/bin/env python3
"""Build categorized Rock Band CON libraries using file symlinks."""

from hashlib import sha256
import os
from pathlib import Path, PureWindowsPath
from queue import Empty, Queue
import re
import stat
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import tkinter as tk
from tkinter import filedialog, ttk
from tkinter.scrolledtext import ScrolledText

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from library.add_con_explorer_metadata import _con_metadata as metadata
from verify.compare_dlc_libraries._rank_duplicate_cons import error_text


GROUPS = {
    7: "Game Origin",
    8: "Multitrack",
    5: "Genre",
    3: "Artist",
    4: "Album",
    101: "Release Year",
    9: "Master Recording",
}
MULTITRACK = {
    "Yes": "Multitrack",
    "Partial": "Partial Multitrack",
    "No": "No Multitrack",
}


def fit_name(name, limit):
    return name.encode("utf-16-le")[:2 * limit].decode("utf-16-le", errors="ignore")


def bucket_name(field, value):
    if field == 8:
        return MULTITRACK.get(value, "Unknown Multitrack")
    if value in (None, ""):
        return f"Unknown {GROUPS[field]}"
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", str(value)).strip(" .")
    if not name or PureWindowsPath(name).is_reserved():
        name = "_" + name
    short = fit_name(name, 220)
    if short != name:
        name = f"{short} [{sha256(name.encode('utf-8')).hexdigest()[:12]}]"
    return name


def is_regular_directory(path):
    info = path.lstat()
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISDIR(info.st_mode) and not attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT


def package_paths(selection, source_folder, recursive, destination, report):
    if not source_folder:
        yield from selection
        return

    def on_error(exc):
        report("error", f"{exc.filename or source_folder}  |  {error_text(exc)}")

    for directory, subfolders, files in os.walk(source_folder, onerror=on_error):
        parent = Path(directory)
        if recursive:
            included = []
            for name in sorted(subfolders, key=str.casefold):
                child = parent / name
                try:
                    if child != destination and is_regular_directory(child):
                        included.append(name)
                except OSError as exc:
                    on_error(exc)
            subfolders[:] = included
        else:
            subfolders.clear()
        for name in sorted(files, key=str.casefold):
            path = parent / name
            if not path.is_symlink():
                yield path


def song_rows(path, fields, analyzers, report):
    try:
        saved = metadata.read_saved_songs(path)
    except metadata.ERRORS as exc:
        report("info", f"{path.name}  |  Saved metadata could not be read. {error_text(exc)}")
        saved = []
    if saved and all(field in row for row in saved for field in fields):
        return saved

    inspect_multitrack = 8 in fields and (not saved or any(8 not in row for row in saved))
    try:
        with TemporaryDirectory(prefix="con-links-") as scratch:
            results = analyzers[inspect_multitrack].read(path, Path(scratch))
    except metadata.ERRORS as exc:
        if not saved:
            raise
        report("info", f"{path.name}  |  Using saved metadata. {error_text(exc)}")
        return saved
    rows = [row for row, _ in results]
    if [(r.get(2), r.get(3)) for r in rows] == [(r.get(2), r.get(3)) for r in saved]:
        rows = [{**old, **new} for old, new in zip(saved, rows)]
    if inspect_multitrack and any(8 not in row for row in rows):
        for note in dict.fromkeys(note for _, notes in results for note in notes):
            report("info", f"{path.name}  |  {note}")
    return rows


def link_directory(destination, field, bucket):
    directory = destination
    for name in (f"By {GROUPS[field]}", bucket):
        directory /= name
        directory.mkdir(exist_ok=True)
        if not is_regular_directory(directory):
            raise OSError(f"Expected a regular folder at {directory}")
    return directory


def create_link(source, directory):
    name = source.name
    suffix = source.suffix
    number = 1
    while True:
        link = directory / name
        try:
            link.symlink_to(source)
            return link, True
        except FileExistsError:
            if link.is_symlink():
                try:
                    if link.resolve(strict=True) == source:
                        return link, False
                except (OSError, RuntimeError):
                    pass
            number += 1
            marker = f" ({number})"
            # Keep extensions while leaving room for the collision suffix.
            extension = fit_name(suffix, 255 - len(marker))
            stem_limit = 255 - len(marker) - len(extension.encode("utf-16-le")) // 2
            name = f"{fit_name(source.stem, stem_limit)}{marker}{extension}"


def organize(selection, source_folder, recursive, destination, fields, stop, events):
    def report(kind, message):
        events.put((kind, message))

    seen = set()
    try:
        destination = destination.resolve(strict=True)
        if source_folder is not None:
            source_folder = source_folder.resolve(strict=True)
        analyzers = {
            False: metadata.Analyzer(inspect_charts=False, inspect_audio=False),
        }
        if 8 in fields:
            analyzers[True] = metadata.Analyzer()
        paths = package_paths(selection, source_folder, recursive, destination, report)
        for path in paths:
            if stop.is_set():
                break
            try:
                source = path.resolve(strict=True)
                if source in seen:
                    continue
                if not metadata.is_package(source):
                    if not source_folder or source.suffix.casefold() in metadata.EXPLORER_EXTENSIONS:
                        report("error", f"{path}  |  This file is not an Xbox 360 CON or STFS package.")
                    continue
                seen.add(source)
                report("status", f"Inspecting {source.name}…")
                rows = song_rows(source, fields, analyzers, report)
            except (*metadata.ERRORS, RuntimeError) as exc:
                report("error", f"{path}  |  {error_text(exc)}")
                continue
            for field in fields:
                buckets = dict.fromkeys(bucket_name(field, row.get(field)) for row in rows)
                for bucket in buckets:
                    try:
                        directory = link_directory(destination, field, bucket)
                        link, created = create_link(source, directory)
                    except OSError as exc:
                        detail = error_text(exc)
                        if getattr(exc, "winerror", None) == 1314:
                            detail += " Enable Windows Developer Mode or run as administrator."
                        report("error", f"{source.name}  |  {GROUPS[field]} / {bucket}  |  {detail}")
                    else:
                        report("created" if created else "existing", str(link.relative_to(destination)))
    except Exception as exc:
        report("error", f"Scan stopped. {error_text(exc)}")
    finally:
        events.put(("done", (len(seen), stop.is_set())))


class OrganizerWindow:
    def __init__(self, root):
        self.root = root
        root.title("CON Symbolic Link Directory Creator")
        root.geometry("860x540")
        root.minsize(620, 420)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.selection = ()
        self.source_folder = None
        self.destination = None
        self.recursive = tk.BooleanVar()
        self.groups = {field: tk.BooleanVar(value=field == 7) for field in GROUPS}
        self.source_text = tk.StringVar(value="Select one or more CON files, or a folder.")
        self.destination_text = tk.StringVar(value="Select a destination folder for the links.")
        self.status = tk.StringVar(value="Ready")
        self.events = Queue()
        self.stop = Event()
        self.busy = self.closing = False
        self.counts = {}

        controls = ttk.Frame(root, padding=12)
        controls.pack(fill="x")
        self.files_button = ttk.Button(controls, text="Select files…", command=self.select_files)
        self.folder_button = ttk.Button(controls, text="Select source folder…", command=self.select_folder)
        self.destination_button = ttk.Button(controls, text="Select destination…", command=self.select_destination)
        self.recursive_check = ttk.Checkbutton(controls, text="Include subfolders", variable=self.recursive)
        self.files_button.grid(row=0, column=0, padx=(0, 8), sticky="w")
        self.folder_button.grid(row=0, column=1, sticky="w")
        self.recursive_check.grid(row=0, column=2, padx=12, sticky="w")
        ttk.Label(controls, textvariable=self.source_text, wraplength=570).grid(
            row=1, column=0, columnspan=3, pady=(4, 10), sticky="w",
        )
        self.destination_button.grid(row=2, column=0, columnspan=2, sticky="w")
        ttk.Label(controls, textvariable=self.destination_text, wraplength=570).grid(
            row=3, column=0, columnspan=3, pady=(4, 0), sticky="w",
        )

        options = ttk.LabelFrame(root, text="Group links by", padding=8)
        options.pack(fill="x", padx=12)
        self.checks = []
        for index, (field, label) in enumerate(GROUPS.items()):
            check = ttk.Checkbutton(options, text=label, variable=self.groups[field], command=self.update_controls)
            check.grid(row=index // 4, column=index % 4, padx=(0, 12), sticky="w")
            self.checks.append(check)

        actions = ttk.Frame(root, padding=12)
        actions.pack(fill="x")
        self.start_button = ttk.Button(actions, text="Create links", command=self.start)
        self.start_button.pack(side="left", padx=(0, 8))
        self.stop_button = ttk.Button(actions, text="Stop", command=self.stop.set)
        self.stop_button.pack(side="left", padx=(0, 12))
        ttk.Label(actions, textvariable=self.status).pack(side="left", fill="x", expand=True)
        self.log = ScrolledText(root, wrap="word", state="disabled")
        self.log.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.update_controls()

    def select_files(self):
        paths = filedialog.askopenfilenames(parent=self.root, title="Select Rock Band CON files",
                                            filetypes=[("All files", "*")])
        if paths:
            self.selection = tuple(map(Path, paths))
            self.source_folder = None
            self.source_text.set(paths[0] if len(paths) == 1 else f"{len(paths)} files selected")
            self.update_controls()

    def select_folder(self):
        folder = filedialog.askdirectory(parent=self.root, title="Select a folder containing CON files",
                                         mustexist=True)
        if folder:
            self.selection = ()
            self.source_folder = Path(folder)
            self.source_text.set(folder)
            self.update_controls()

    def select_destination(self):
        folder = filedialog.askdirectory(parent=self.root, title="Select the destination folder",
                                         mustexist=True)
        if folder:
            self.destination = Path(folder)
            self.destination_text.set(folder)
            self.update_controls()

    def update_controls(self):
        for widget in (self.files_button, self.folder_button, self.destination_button, *self.checks):
            widget.configure(state="disabled" if self.busy else "normal")
        ready = (self.selection or self.source_folder) and self.destination and any(
            group.get() for group in self.groups.values()
        )
        self.start_button.configure(state="normal" if ready and not self.busy else "disabled")
        self.stop_button.configure(state="normal" if self.busy else "disabled")
        self.recursive_check.configure(state="normal" if self.source_folder and not self.busy else "disabled")

    def start(self):
        self.busy = True
        self.stop.clear()
        self.counts = {"created": 0, "existing": 0, "error": 0}
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.status.set("Finding CON packages…")
        self.update_controls()
        fields = [field for field, group in self.groups.items() if group.get()]
        Thread(target=organize, daemon=True, args=(
            self.selection, self.source_folder, self.recursive.get(), self.destination,
            fields, self.stop, self.events,
        )).start()
        self.root.after(25, self.poll)

    def poll(self):
        labels = {"created": "Created", "existing": "Already linked", "error": "Error", "info": "Note"}
        messages = []
        done = None
        for _ in range(200):
            try:
                kind, value = self.events.get_nowait()
            except Empty:
                break
            if kind == "done":
                done = value
                break
            if kind == "status":
                self.status.set(value)
            else:
                if kind in self.counts:
                    self.counts[kind] += 1
                messages.append(f"{labels[kind]}  |  {value}\n")
        if messages:
            self.log.configure(state="normal")
            self.log.insert("end", "".join(messages))
            self.log.see("end")
            self.log.configure(state="disabled")
        if done is None:
            self.root.after(25, self.poll)
            return
        if self.closing:
            self.root.destroy()
            return
        packages, stopped = done
        summary = (
            f"{packages} package(s), {self.counts['created']} created, "
            f"{self.counts['existing']} already linked, {self.counts['error']} error(s)."
        )
        self.status.set(f"Stopped. {summary}" if stopped else summary)
        self.busy = False
        self.update_controls()

    def close(self):
        if self.busy:
            self.closing = True
            self.stop.set()
        else:
            self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    OrganizerWindow(root)
    root.mainloop()
