# CON Repack Verifier

Checks CON packages repaired by the [CON Encrypted MOGG Fixer](../con_encrypted_mogg_fixer/README.md) against their backups. It verifies that the file lists match, the non-audio files are byte-for-byte identical, and the MOGG version is supported.

## Usage

Run from this folder with Python 3 and the Onyx CLI.

```powershell
python con_repack_verifier.py
python con_repack_verifier.py --sample 20
```

The default work directory is `_work/` at the repository root. If the fixer used a custom directory, pass the same `--work-dir PATH`. Use `--log PATH` for a different fix log or `--onyx PATH` to select the Onyx executable.
