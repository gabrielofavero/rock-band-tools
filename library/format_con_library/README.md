# Format a CON library

Double-click `format_con_library.pyw`, select a folder, and run with **Preview only** checked. Clear it to apply changes. The formatter processes Xbox 360 CON packages directly inside the selected folder, including extensionless packages. **Auto-decrypt encrypted audio** is checked by default; clear it (or pass `--no-decrypt-audio`) to leave encrypted MOGG audio untouched.

1. Rename packages with the existing DLC renamer. The duplicate ranker keeps the stronger copy when it can verify the comparison and moves the other copies into `bkp/`. Ambiguous copies stay available for review.
2. Audit playable parts and difficulties. During this check, encrypted MOGG audio (any version other than `0x0A` or `0xF0`) is decrypted with Onyx and rewrapped as an unencrypted `0x0A` MOGG without re-encoding, and the original package is backed up in `bkp/`. Packages with no playable parts, a single instrument, unreadable charts, missing difficulties, or duplicate difficulties the repair tool cannot resolve go into `bad/`. The filename and reasons are recorded in `bad/bad.txt`. For a multi-song package, a finding on any song can move the whole package.
3. Regenerate supported duplicate difficulties with Onyx and audit the rebuilt copy. A repaired package replaces the original only after it passes the audit. The original is backed up in `bkp/`. Tool errors are reported for review.
4. Add Explorer metadata to the remaining packages using the existing metadata stream.

Applying changes requires Windows, an NTFS volume, and the Onyx CLI. Install the Python dependencies with `python -m pip install mido PyYAML numpy`. Put `ffmpeg` and `ffprobe` on PATH for duplicate audio comparisons and stem metadata. To show the metadata as Explorer columns, use the [Explorer property handler](../add_con_explorer_metadata/README.md#file-explorer-columns).

```cmd
python library\format_con_library\format_con_library.pyw --dir "D:\Rock Band DLC" --dry-run
```
