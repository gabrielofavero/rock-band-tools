#!/usr/bin/env python3
"""browse_rhythmverse_chart_links.pyw - open downloads.html in your browser, served over HTTP.

Browsers refuse to let a `file://` page read a local `results.json`, so this
starts a tiny read-only web server in the shared RhythmVerse folder (same as
`python -m http.server`) and opens the download UI against it. Close the window
or press "Stop server" when you are done.

Double-click to run. Optional CLI usage:
    browse_rhythmverse_chart_links.pyw [--port 8000] [--no-browser]
"""

import argparse
from functools import partial
import http.server
import os
import socket
import sys
import threading
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = "downloads.html"
RESULTS = "results.json"


class Handler(http.server.SimpleHTTPRequestHandler):
    """Static server rooted at the shared RhythmVerse folder, no caching, quiet logs."""

    def __init__(self, *args, results_path, **kwargs):
        self.results_path = results_path
        super().__init__(*args, directory=HERE, **kwargs)

    def translate_path(self, path):
        if path.partition("?")[0] == f"/{RESULTS}":
            return str(self.results_path)
        return super().translate_path(path)

    def send_head(self):
        if self.path.partition("?")[0] == f"/{RESULTS}" and not self.results_path.is_file():
            self.send_error(404, "Results file not found")
            return None
        return super().send_head()

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *args):  # silence per-request logging
        pass


def free_port(preferred):
    """Return `preferred` if it is free, otherwise the next free port."""
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise SystemExit("No free port found in range %d-%d." % (preferred, preferred + 19))


def serve(port, results_path):
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, results_path=results_path))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8000, help="preferred port (default: 8000)")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    args = parser.parse_args(argv)

    from find_rhythmverse_charts import load_config, resolve_output_path

    config, _ = load_config(None, explicit=False, quiet=True)
    results_path = resolve_output_path(config, "results_file", RESULTS)
    port = free_port(args.port)
    url = "http://127.0.0.1:%d/%s" % (port, PAGE)
    has_results = results_path.is_file()
    httpd = serve(port, results_path)
    if not args.no_browser:
        webbrowser.open(url)

    try:
        import tkinter as tk
    except Exception:  # pragma: no cover - headless / no tkinter
        print("Serving %s\n  %s\nPress Ctrl+C to stop." % (HERE, url))
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        httpd.shutdown()
        return 0

    root = tk.Tk()
    root.title("Rock Band downloads")
    root.geometry("460x190")
    root.minsize(380, 170)

    tk.Label(root, text="Download UI is running", font=("Segoe UI", 12, "bold")).pack(pady=(14, 4))
    tk.Label(root, text=url, fg="#0b62d6", cursor="hand2").pack()
    tk.Label(root, text="Serving: %s" % HERE, wraplength=420, fg="#666").pack(pady=(4, 0))
    tk.Label(
        root,
        text=f"Results: {results_path}" if has_results else
             f"Waiting for {results_path.name}. You can also pick a file in the viewer.",
        wraplength=420, fg="#2a7d3f" if has_results else "#a45b00",
    ).pack(pady=(6, 0))

    def open_again():
        webbrowser.open(url)

    def stop():
        httpd.shutdown()
        httpd.server_close()
        root.destroy()

    buttons = tk.Frame(root)
    buttons.pack(pady=14)
    tk.Button(buttons, text="Open page again", width=16, command=open_again).pack(side="left", padx=5)
    tk.Button(buttons, text="Stop server", width=12, command=stop).pack(side="left", padx=5)

    root.protocol("WM_DELETE_WINDOW", stop)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
