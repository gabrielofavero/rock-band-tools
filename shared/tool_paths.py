"""Executable paths shared by the Windows launchers and command-line tools."""

import os
from pathlib import Path
import shutil


ROOT = Path(__file__).resolve().parents[1]
COMMANDS = {
    "ONYX": "onyx", "FORGETOOL": "ForgeTool",
    "YT_DLP": "yt-dlp", "FFMPEG": "ffmpeg", "FFPROBE": "ffprobe",
}


def read_paths(path):
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return {}
    paths = {}
    for line in lines:
        key, separator, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not separator or key not in COMMANDS or not value:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if value:
            paths[key] = value
    return paths


def executable_default(key, local_dir=None):
    configured = os.environ.get(key)
    if not configured and local_dir is not None and local_dir != ROOT:
        configured = read_paths(local_dir / ".env").get(key)
    if not configured:
        configured = read_paths(ROOT / ".env").get(key)
    if configured:
        return configured
    found = shutil.which(COMMANDS[key])
    if not found and key == "ONYX":
        install = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "OnyxToolkit" / "onyx.exe"
        if install.is_file():
            found = str(install)
    return found or ""
