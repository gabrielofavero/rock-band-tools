# Move Bad YARG Songs

Moves song folders listed in a YARG song checker report into a sibling `badsongs/` folder without deleting them. The report must contain absolute Windows paths.

## Usage

Run from this folder with Python 3 on Windows. Use `--dry-run` to preview the moves.

```powershell
python move_bad_songs_yarg.py "C:\path\to\badsongs.txt" --dry-run
python move_bad_songs_yarg.py "C:\path\to\badsongs.txt"
```
