# Quarantine song folders flagged by YARG

Moves song folders listed in a YARG song checker report into a sibling `badsongs/` folder without deleting them. The report must contain absolute Windows paths.

## Usage

Double-click `quarantine_yarg_error_folders.pyw`, select the YARG report, and run a preview. Clear **Preview moves only** when you are ready to move the listed folders.

Run from this folder with Python 3 on Windows. Use `--dry-run` to preview the moves.

```powershell
python quarantine_yarg_error_folders.py "C:\path\to\badsongs.txt" --dry-run
python quarantine_yarg_error_folders.py "C:\path\to\badsongs.txt"
```
