# Verify Repack

Checks CON packages repaired by [Fix Encrypted MOGG](../fix_encrypted_mogg/README.md) against their backups. It verifies that the file lists match, the non-audio files are byte-for-byte identical, and the MOGG version is supported.

## Usage

Run from this folder with Python 3 and the Onyx CLI.

```powershell
python verify_repack.py
python verify_repack.py --sample 20
```

The default work directory is `_work/` at the repository root. If the fixer used a custom directory, pass the same `--work-dir PATH`. Use `--log PATH` for a different fix log or `--onyx PATH` to select the Onyx executable.
