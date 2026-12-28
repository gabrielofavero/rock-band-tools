#!/usr/bin/env python3
"""Select a Rock Band CON library and add its song metadata."""

import os
import sys
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
import tkinter as tk
from tkinter import filedialog, ttk

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from library.add_con_explorer_metadata._con_metadata import (
    Analyzer, ERRORS, EXPLORER_EXTENSIONS, PROPERTIES, add_metadata, is_package, load_catalog,
)
from verify.compare_dlc_libraries._rank_duplicate_cons import error_text


def candidates(selection, folder, recursive, report):
    if not folder:
        yield from dict.fromkeys(selection)
        return

    def on_error(exc):
        report(("error", Path(exc.filename or selection[0]), str(exc)))

    for directory, subfolders, files in os.walk(selection[0], onerror=on_error):
        if not recursive:
            subfolders.clear()
        yield from (Path(directory) / name for name in sorted(files, key=str.casefold))


def packages_in(selection, folder, recursive, stop, report):
    for path in candidates(selection, folder, recursive, report):
        if stop.is_set():
            break
        try:
            if is_package(path):
                yield path
            elif not folder or path.suffix.casefold() in EXPLORER_EXTENSIONS:
                report(("error", path, "The file is not an Xbox 360 CON or STFS package."))
        except OSError as exc:
            report(("error", path, error_text(exc)))


def discover(selection, folder, recursive, stop, events):
    try:
        for path in packages_in(selection, folder, recursive, stop, events.put):
            events.put(("found", path))
    finally:
        events.put(("done", stop.is_set()))


def process(selection, folder, recursive, lookup_origin, add_extension, custom_metadata, custom_package, stop, events):
    report = events.put
    catalog = None
    try:
        if lookup_origin:
            report(("status", "Loading the Harmonix song catalog…"))
            try:
                catalog = load_catalog()
            except (OSError, ValueError) as exc:
                report(("notice", f"Harmonix catalog unavailable. {exc}"))
        analyzer = Analyzer(catalog)
        for path in packages_in(selection, folder, recursive, stop, report):
            try:
                report(("status", f"Inspecting {path.name}…"))
                target, results = add_metadata(path, analyzer, add_extension,
                                               custom_metadata=custom_metadata, custom_package=custom_package)
                report(("saved", path, target, results))
            except ERRORS as exc:
                report(("error", path, error_text(exc)))
    except Exception as exc:
        report(("notice", f"Scan stopped. {error_text(exc)}"))
    finally:
        report(("done", stop.is_set()))


class MetadataWindow:
    def __init__(self, root):
        self.root = root
        root.title("CON Metadata")
        root.geometry("1050x680")
        root.minsize(680, 480)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.selection = ()
        self.folder = False
        self.closing = False
        self.events = Queue()
        self.stop = Event()
        self.saved = self.failed = 0
        self.rows = {}
        self.packages = {}
        self.discovering = False
        self.add_requested = False
        self.catalog = tk.BooleanVar()
        self.extension = tk.BooleanVar()
        self.recursive = tk.BooleanVar()
        self.custom_metadata = tk.BooleanVar(value=True)
        self.custom_package = tk.BooleanVar(value=True)
        self.selected_text = tk.StringVar(value="Select one or more CON files, or a folder.")
        self.status = tk.StringVar(value="Ready")
        self.notice = tk.StringVar()

        controls = ttk.Frame(root, padding=(12, 12, 12, 6))
        controls.pack(fill="x")
        self.files_button = ttk.Button(controls, text="Select files…", command=self.select_files)
        self.folder_button = ttk.Button(controls, text="Select folder…", command=self.select_folder)
        self.start_button = ttk.Button(controls, text="Add metadata", command=self.start, state="disabled")
        self.stop_button = ttk.Button(controls, text="Stop", command=self.cancel, state="disabled")
        for button in (self.files_button, self.folder_button, self.start_button, self.stop_button):
            button.pack(side="left", padx=(0, 8))
        ttk.Label(root, textvariable=self.selected_text, padding=(12, 0)).pack(fill="x")

        options = ttk.Frame(root, padding=(12, 7))
        options.pack(fill="x")
        self.recursive_check = ttk.Checkbutton(options, text="Include subfolders", variable=self.recursive,
                                               command=self.preview, state="disabled")
        self.catalog_check = ttk.Checkbutton(options, text="Look up game origins in Harmonix catalog", variable=self.catalog)
        self.extension_check = ttk.Checkbutton(options, text="Add .rb3con to extensionless files for Explorer", variable=self.extension)
        self.custom_metadata_check = ttk.Checkbutton(options, text="Use Custom Songs for blank Windows origins",
                                                     variable=self.custom_metadata)
        self.custom_package_check = ttk.Checkbutton(options, text="Use Custom Songs for blank CON origins (Onyx)",
                                                    variable=self.custom_package)
        for option in (self.recursive_check, self.catalog_check, self.custom_metadata_check,
                       self.custom_package_check, self.extension_check):
            option.pack(anchor="w")

        panes = ttk.Panedwindow(root, orient="vertical")
        panes.pack(fill="both", expand=True, padx=12)
        self.table = self.tree(panes, (
            ("file", "File", 235), ("title", "Song Title", 170), ("artist", "Artist", 150),
            ("origin", "Game Origin", 145), ("multitrack", "Multitrack", 90), ("status", "Status", 130),
        ), height=9)
        self.table.bind("<<TreeviewSelect>>", self.show_details)
        self.details = self.tree(panes, (("property", "Property", 225), ("value", "Value", 680)), height=8)
        ttk.Label(root, textvariable=self.notice, padding=(12, 4), wraplength=650).pack(fill="x")
        ttk.Label(root, textvariable=self.status, padding=(12, 3, 12, 10)).pack(fill="x")

    @staticmethod
    def tree(parent, columns, height):
        frame = ttk.Frame(parent)
        parent.add(frame, weight=1)
        tree = ttk.Treeview(frame, columns=[name for name, _, _ in columns], show="headings",
                            height=height, selectmode="browse")
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        horizontal = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=scrollbar.set, xscrollcommand=horizontal.set)
        scrollbar.pack(side="right", fill="y")
        horizontal.pack(side="bottom", fill="x")
        tree.pack(side="left", fill="both", expand=True)
        for name, label, width in columns:
            tree.heading(name, text=label)
            tree.column(name, width=width, minwidth=60)
        return tree

    def select_files(self):
        selected = filedialog.askopenfilenames(parent=self.root, title="Select Rock Band CON files",
                                               filetypes=[("All files", "*")])
        if selected:
            self.selection = tuple(map(Path, selected))
            self.folder = False
            self.selected_text.set(str(self.selection[0]) if len(selected) == 1 else f"{len(selected)} files selected")
            self.preview()

    def select_folder(self):
        selected = filedialog.askdirectory(parent=self.root, title="Select a folder containing CON files")
        if selected:
            self.selection = (Path(selected),)
            self.folder = True
            self.selected_text.set(selected)
            self.preview()

    def preview(self):
        self.table.delete(*self.table.get_children())
        self.details.delete(*self.details.get_children())
        self.rows.clear()
        self.packages.clear()
        self.discovering = True
        self.status.set("Finding CON packages…")
        self.run_worker(discover, self.selection, self.folder, self.recursive.get())

    def start(self):
        if self.discovering:
            self.add_requested = True
            self.start_button.state(["disabled"])
            self.status.set("Preparing to add metadata…")
            self.stop.set()
        else:
            self.add_packages(tuple(self.packages), False, False)

    def add_packages(self, selection, folder, recursive):
        self.discovering = False
        self.status.set("Preparing to add metadata…")
        self.run_worker(process, selection, folder, recursive, self.catalog.get(), self.extension.get(),
                        self.custom_metadata.get(), self.custom_package.get())

    def cancel(self):
        self.add_requested = False
        self.stop.set()

    def run_worker(self, worker, *args):
        self.saved = self.failed = 0
        self.stop.clear()
        self.notice.set("")
        self.set_busy(True)
        Thread(target=worker, args=(*args, self.stop, self.events), daemon=True).start()
        self.root.after(25, self.poll)

    def set_busy(self, busy):
        state = ["disabled"] if busy else ["!disabled"]
        for widget in (self.files_button, self.folder_button, self.catalog_check, self.extension_check,
                       self.custom_metadata_check, self.custom_package_check):
            widget.state(state)
        self.start_button.state(state if self.packages else ["disabled"])
        self.recursive_check.state(state if self.folder else ["disabled"])
        self.stop_button.state(["!disabled"] if busy else ["disabled"])

    def show_row(self, path, properties, notes, status, existing=None):
        values = (
            path.name, properties.get(2, ""), properties.get(3, ""),
            properties.get(7, ""), properties.get(8, ""), status,
        )
        if existing is None:
            key = self.table.insert("", "end", values=values)
        else:
            key = existing
            self.table.item(key, values=values)
        self.rows[key] = (path, properties, notes)
        selected = self.table.selection()
        if not selected:
            self.table.selection_set(key)
        elif key == selected[0]:
            self.show_details()
        return key

    def reset_package_rows(self, path):
        keys = self.packages.get(path)
        if not keys:
            return None
        first, *extra = keys
        if extra:
            self.table.delete(*extra)
            for key in extra:
                del self.rows[key]
        return first

    def show_details(self, event=None):
        self.details.delete(*self.details.get_children())
        selected = self.table.selection()
        if not selected:
            return
        row = self.rows.get(selected[0])
        if row is None:
            return
        path, properties, notes = row
        self.details.insert("", "end", values=("File", str(path)))
        for pid, (_, label) in PROPERTIES.items():
            self.details.insert("", "end", values=(label, properties.get(pid, "")))
        for note in notes:
            self.details.insert("", "end", values=("Note", note))

    def poll(self):
        for _ in range(100):
            try:
                kind, *data = self.events.get_nowait()
            except Empty:
                break
            if kind == "status":
                self.status.set(data[0])
            elif kind == "notice":
                self.notice.set(data[0])
            elif kind == "found":
                path = data[0]
                self.packages[path] = [self.show_row(path, {}, [], "Ready")]
                if not self.stop.is_set():
                    self.start_button.state(["!disabled"])
            elif kind == "error":
                self.failed += 1
                path, error = data
                if path not in self.packages:
                    self.show_row(path, {}, [error], "Failed")
                else:
                    first = self.reset_package_rows(path)
                    self.packages[path] = [self.show_row(path, {}, [error], "Failed", first)]
            elif kind == "saved":
                source, path, results = data
                self.saved += 1
                first = self.reset_package_rows(source)
                self.packages.pop(source, None)
                keys = []
                for index, (properties, notes) in enumerate(results):
                    properties = {**properties, 116: len(results)}
                    keys.append(self.show_row(path, properties, notes, "Saved with notes" if notes else "Saved",
                                              first if index == 0 else None))
                self.packages[path] = keys
            elif kind == "done":
                if self.closing:
                    self.root.destroy()
                    return
                if self.add_requested:
                    self.add_requested = False
                    self.add_packages(self.selection, self.folder, self.recursive.get())
                    return
                self.set_busy(False)
                if self.discovering:
                    count = len(self.packages)
                    message = f"{count} CON package{'s' if count != 1 else ''} found."
                    if self.failed:
                        message += f" {self.failed} could not be read."
                    if count:
                        message += " Click Add metadata to process the list."
                else:
                    message = f"{self.saved} package(s) saved, {self.failed} failed."
                    if not self.saved and not self.failed and not self.notice.get():
                        message = "No CON or STFS packages found."
                self.discovering = False
                if data[0]:
                    message = f"Stopped. {message}"
                self.status.set(message)
                return
        if self.discovering and self.packages and not self.add_requested:
            self.status.set(f"Finding CON packages… {len(self.packages)} found")
        self.root.after(25, self.poll)

    def close(self):
        if self.stop_button.instate(["!disabled"]):
            self.closing = True
            self.cancel()
            self.status.set("Stopping after the current file…")
        else:
            self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    MetadataWindow(root)
    root.mainloop()
