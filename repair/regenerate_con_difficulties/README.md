# Regenerate duplicate CON difficulties

Double-click `regenerate_con_difficulties.pyw` and select the DLC folder and audit CSV. Set a repaired copies folder to write CONs.

The repair tool reads `audit_dlcs.csv` at the repository root. It uses the `duplicate_difficulty` rows to select the packages, song keys, instruments, and lower tiers. It rechecks note starts, releases where applicable, and recognized difficulty-specific markers before preparing any changes. A `same_note_placements` row is informational. Use `--report PATH` for an audit saved elsewhere. The DLC folder must match the one used for that audit because the CSV stores relative filenames.

Install the dependencies with `python -m pip install mido PyYAML`. For Xbox 360 CON output, install Onyx or point to it with `--onyx PATH`.

## Dry run

From the repository root, run this to recheck every duplicated difficulty listed in the report.

```powershell
python repair/regenerate_con_difficulties/regenerate_con_difficulties.py --dir 'D:\Games\Rock Band DLCs'
```

## Build repaired CON copies

Add `--build OUTPUT_DIR` to run Onyx and write the verified copies. Choose an output directory outside the DLC library.

```powershell
python repair/regenerate_con_difficulties/regenerate_con_difficulties.py --dir 'D:\Games\Rock Band DLCs' --build 'D:\Games\Rock Band DLC Repairs Verified'
```

The script clears the flagged tiers in a temporary Onyx project and asks Onyx for the processed RB3 MIDI. It aligns the generated chart using matching note placements on untouched higher tiers, then copies each distinct reduction into the original MIDI and verifies the repacked CON before saving it. It reports tiers that Onyx leaves unchanged and saves any successful reductions from the same package. Output packages keep their relative filenames. Existing output files are skipped. If an Onyx command fails, the script prints its diagnostic output.

The supported instruments are guitar, bass, drums, keys, and Pro Keys. The script reports unsupported track types and stale findings. If you want to narrow the run, use `--instrument` or repeat `--file` with library-relative filenames. `--jobs N` runs up to N packages at a time.

If Onyx changes note placements on the instrument being reduced, an unchanged Expert chart on another instrument can establish the offset. Every generated note must then start on an existing higher-tier note in the original instrument.
