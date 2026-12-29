# Verify CON audio repairs against backups

Checks CON packages repaired by the [Fix CON audio for YARG](../../repair/fix_con_audio_for_yarg/README.md) against their backups. It verifies that the file lists match, the non-audio files are byte-for-byte identical, and the MOGG version is supported.

## Usage

Double-click `verify_con_audio_repairs.pyw`. Select the work and backup folder used by the repair, then click **Verify**.

Run from this folder with Python 3 and the Onyx CLI.

```powershell
python verify_con_audio_repairs.py
python verify_con_audio_repairs.py --sample 20
```

The default work directory is `_work/` at the repository root. If the fixer used a custom directory, pass the same `--work-dir PATH`. Use `--log PATH` for a different fix log or `--onyx PATH` to select the Onyx executable.
