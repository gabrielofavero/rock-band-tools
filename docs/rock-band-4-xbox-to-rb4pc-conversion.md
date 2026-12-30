# Xbox Rock Band 4 save conversion for RB4PC 1.4.5

## Result

The supplied Xbox profile was converted into a PS4-format profile, installed in RB4PC 1.4.5, and successfully loaded by the game. The campaign selection screen displayed the imported band **Table 12**, **374,388 fans**, and **$46,056**.

After RB4PC wrote the save, the resulting file was parsed again. Every parsed profile field matched the converted candidate, ignoring diagnostic byte-position annotations. This included the song-score records and their existing companion check records, campaign data, characters, achievements, and total song plays.

| Preserved data | Count |
| --- | ---: |
| Total song plays | 1,367 |
| Quickplay song records | 524 |
| Brutal-mode song records | 5 |
| Characters | 6 |
| Campaign bands | 1 |

This confirms loading, menu display, and a save write. Individual song performances, online features, and every campaign branch were not tested.

## Inputs and projects

- The Xbox export's `reconstructed/rb_profile.bin/data` was the complete game profile. The surrounding WGS container files and export manifests did not need conversion.
- The existing RB4PC profile supplied PS4-specific system options and achievement fields. Its original directory was backed up before replacement.
- The supplied `davesave-master.zip` contains RB4 record readers, but its `convert` command handles Amplitude only. It is not an Xbox-to-PS4 RB4 converter.
- The supplied LibForge sources describe the stream adapter; the already-installed `forgetool/LibForge.dll` supplied the existing codec implementation. No project or executable was built.
- The supplied DtxCS/davesave character-tree readers informed parsing of embedded character data. Script nodes were read as data, never evaluated.
- John's editor delegates parsing to a backend, so its publicly served frontend did not provide a conversion implementation. See the [earlier source review](rock-band-4-save-format-review.md).

## Record transformation

Both inputs use profile revision 25 and little-endian records. The conversion retained the Xbox profile bytes, with these specific changes:

1. Insert the existing RB4PC system-options record immediately after the profile header. This preserves the target installation's calibration and song cache.
2. Change the achievement record's revision from Xbox revision 3 to PS4 revision 6.
3. Insert the three PS4-only achievement integers from the target profile before the rejection-streak field.

The Xbox campaign, song, character, achievement-progress, and remaining records were retained. Existing song checks were copied unchanged; none were recalculated or bypassed. Xbox entitlements and online identifiers remain source data, without a claim of equivalent PS4 network behavior.

The decoded Xbox profile was 258,875 bytes. The PS4 system-options record added 98,034 bytes, and the achievement fields added 12 bytes. The candidate decoded profile was therefore 356,921 bytes; the complete output file was 356,931 bytes.

The old PS4 file had 1,706 unused bytes after its logical inner profile and the expected outer closing marker. These stale trailing bytes were excluded from the new file. All candidate records were consumed exactly to the end of the decoded profile.

## Validation and safety

- The complete Xbox and donor PS4 profiles were parsed using readers generated locally from the supplied davesave reading methods, with strict read boundaries and record-marker/revision checks.
- All common parsed Xbox fields were compared with the candidate. The only schema differences were the expected PS4 fields.
- Re-encoding and decoding the candidate produced identical decoded bytes.
- The game loaded the candidate and displayed the imported band and campaign balances.
- The game-written profile was parsed again and compared with the candidate; every parsed field matched.
- The original Xbox file's SHA-256 remained `216e4aac8c6a8770c768537b6fac70ce34a182e12ff54e301cd1e0ec98d7c0a8`.
- The game was tested with application audio volume set to zero. The application configuration files were restored byte-for-byte afterward. System audio settings were not changed.

The active converted save is `H:\Games\Recomps\RB4PC-1.4.5\user\home\1000\savedata\CUSA02084\slot017\rb_profile.bin`.

The separate delivery folder under `D:\Gabriel\Downloads\RB4 Possible save conversor\converted-rb4pc-20261230-010945` contains the candidate, game-written save, validation report, verification log, and original-save backup. No save binaries or generated upstream readers were added to the repository.

The conversion does not install songs or expansion content. Rivals Hub and Rockudrama appeared locked in this target installation's menu; this test did not change that availability.

## Reusable converter and later preservation check

The process is now available as [a reusable converter](../convert/rb4_xbox_save_to_ps4/README.md), including a Windows form, optional backed-up installation, and read-only character/band/stat exports. It consumes a local davesave source ZIP and existing LibForge DLL; it does not build either project or include their source or binaries.

Using the original Xbox input and original PS4 donor, the new script reproduced the successful candidate byte-for-byte: SHA-256 `763907f00f25004fce84499819148bb32f80e94df7ce90d70e4a7564bbed6ceb`. Every one of the 17 parsed common sections matched the installed game-written PC save. All original logical Xbox byte spans outside the deliberate PS4 insertions/revision change were preserved exactly.

The six saved characters are Bibs, Miles, NICK, JACK, Gui, and Bibs 2026. The selected saved character is Bibs 2026; the band's saved session assignments are slots 0–3: Bibs, Gui, JACK, and Miles. Slot roles have not been independently mapped to instruments. Character JSON exports include full typed trees, internal appearance/equipment asset paths, selectors, color values, and exact float bits.

The later readable export and comparison report are in `reproducible-run/` beneath the original delivery directory. Twelve synthetic automated checks passed. Real-data integration checks also verified exact output reproduction, installation and backup using a disposable target, refusal to reuse an output directory, rejection of a mismatched comparison save, inspection without a DLL for decoded input, scratch cleanup, and unchanged live Xbox/PC input files. No game was launched during these later tests.
