"""Small Tk launchers that run the same commands as the terminal tools."""

from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue
import runpy
import subprocess
import sys
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk


@dataclass(frozen=True)
class Field:
    label: str
    flag: str = ""
    kind: str = "text"
    default: str = ""
    required: bool = False
    choices: tuple = ()
    filetypes: tuple = ()


def console_python(executable):
    executable = Path(executable)
    if executable.name.lower() == "pythonw.exe":
        return str(executable.with_name("python.exe"))
    return str(executable)


def cli_script(script):
    # Preserve argparse output, terminal prompts and the original exit code.
    runpy.run_path(str(script), run_name="__main__")


def choose_path(parent, field, value=""):
    options = {"parent": parent, "title": field.label}
    if value:
        path = Path(value).expanduser()
        options["initialdir"] = str(path if path.is_dir() else path.parent)
        if field.kind == "save":
            options["initialfile"] = path.name
    if field.kind == "folder":
        return filedialog.askdirectory(**options)
    if field.filetypes:
        options["filetypes"] = (*field.filetypes, ("All files", "*"))
    if field.kind == "save":
        if field.filetypes:
            options["defaultextension"] = field.filetypes[0][1].removeprefix("*")
        return filedialog.asksaveasfilename(**options)
    return filedialog.askopenfilename(**options)


class Launcher:
    def __init__(self, title, command, *, parent=None, cwd=None):
        self.root = tk.Toplevel(parent) if parent else tk.Tk()
        self.root.title(title)
        self.root.minsize(560, 360)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.command = command
        self.cwd = cwd
        self.busy = False
        self.events = Queue()
        self.tabs = ttk.Notebook(self.root)
        self.tabs.pack(fill="x", padx=12, pady=12)
        self.log = scrolledtext.ScrolledText(self.root, height=13, wrap="word", state="disabled")
        self.log.pack(fill="both", expand=True, padx=12)
        self.status = tk.StringVar(master=self.root, value="Ready")
        ttk.Label(self.root, textvariable=self.status).pack(anchor="w", padx=12, pady=8)

    def add_form(self, title, fields, *, prefix=(), action="Run", prepare=None, populate=None):
        panel = ttk.Frame(self.tabs, padding=10)
        self.tabs.add(panel, text=title)
        panel.columnconfigure(1, weight=1)
        controls = []
        for row, field in enumerate(fields):
            variable = tk.StringVar(master=panel, value=field.default)
            if field.kind == "check":
                widget = ttk.Checkbutton(panel, text=field.label, variable=variable, onvalue="1", offvalue="")
                widget.grid(row=row, column=1, sticky="w", pady=3)
            else:
                ttk.Label(panel, text=field.label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=3)
                if field.kind == "choice":
                    widget = ttk.Combobox(panel, textvariable=variable, values=field.choices, state="readonly")
                else:
                    widget = ttk.Entry(panel, textvariable=variable, width=46,
                                       state="readonly" if field.kind == "readonly" else "normal")
                widget.grid(row=row, column=1, sticky="ew", pady=3)
                if field.kind in ("file", "folder", "save"):
                    def browse(field=field, variable=variable):
                        selected = choose_path(self.root, field, variable.get())
                        if selected:
                            variable.set(selected)
                    ttk.Button(panel, text="Browse…", command=browse).grid(row=row, column=2, padx=(8, 0))
            controls.append((field, variable))

        def submit():
            if self.busy:
                return
            values = {field.label: variable.get().strip() for field, variable in controls}
            try:
                arguments = list(prefix)
                for field, _ in controls:
                    value = values[field.label]
                    if field.required and not value:
                        raise ValueError(f"Choose or enter {field.label.lower()}.")
                    if value:
                        if field.kind == "check":
                            arguments.append(field.flag)
                        elif field.flag:
                            arguments.extend((field.flag, value))
                        else:
                            arguments.append(value)
                if prepare:
                    arguments = prepare(values, arguments)
                if arguments is not None:
                    self.run(arguments)
            except ValueError as exc:
                messagebox.showerror(self.root.title(), str(exc), parent=self.root)

        buttons = ttk.Frame(panel)
        buttons.grid(row=len(fields), column=1, columnspan=2, sticky="e", pady=(8, 0))
        if populate:
            label, callback = populate
            variables = {field.label: variable for field, variable in controls}
            ttk.Button(buttons, text=label, command=lambda: callback(variables)).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text=action, command=submit).pack(side="left")

    def append(self, text, *, clear=False):
        self.log.configure(state="normal")
        if clear:
            self.log.delete("1.0", "end")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    def run(self, arguments, *, on_success=None):
        if self.busy:
            return
        self.busy = True
        self.status.set("Running…")
        self.append("", clear=True)

        def worker():
            try:
                # Give console-based tools a hidden console for their own child processes.
                startup = None
                if sys.platform == "win32":
                    startup = subprocess.STARTUPINFO()
                    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                    startup.wShowWindow = subprocess.SW_HIDE
                with subprocess.Popen(
                    [*self.command, *arguments], cwd=self.cwd,
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace",
                    startupinfo=startup, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                ) as process:
                    for line in process.stdout:
                        self.events.put(("output", line))
                    self.events.put(("done", process.wait()))
            except OSError as exc:
                self.events.put(("output", f"{exc}\n"))
                self.events.put(("done", 1))

        def poll():
            lines = []
            for _ in range(250):
                try:
                    event, value = self.events.get_nowait()
                except Empty:
                    break
                if event == "done":
                    self.append("".join(lines))
                    self.busy = False
                    self.status.set("Finished" if value == 0 else f"Exited with status {value}. See the log.")
                    if value == 0 and on_success:
                        on_success(self.log.get("1.0", "end-1c"))
                    return
                lines.append(value)
            if lines:
                self.append("".join(lines))
            self.root.after(50, poll)

        Thread(target=worker, daemon=True).start()
        self.root.after(50, poll)

    def close(self):
        if self.busy:
            messagebox.showinfo(self.root.title(), "The current operation is still running.", parent=self.root)
        else:
            self.root.destroy()


def launch_script(script, title, fields, *, action="Run", prepare=None, quick_pick=False):
    if len(sys.argv) > 1:
        cli_script(script)
        return
    app = Launcher(title, [console_python(sys.executable), "-u", "-X", "utf8", str(script)])
    if quick_pick:
        app.root.withdraw()
        selected = choose_path(app.root, fields[0])
        if not selected:
            app.root.destroy()
            return
        app.root.deiconify()
        app.run([selected])
    else:
        app.add_form(title, fields, action=action, prepare=prepare)
    app.root.mainloop()
