# Rock Band Tools

On Windows, double-click the `.pyw` launcher in each tool folder to open its window or file picker. In Command Prompt, use `python path\to\tool.pyw --help` for tools that take command-line options. Existing `.py` commands still work.

Copy [`.env.example`](.env.example) to a Git-ignored `.env` in the repository root to share executable paths across the tools. The video launcher can still use its own `.env` for overrides. Paths entered in a form or passed on the command line take precedence.

## Verify and compare

- [Audit CON metadata and charts](verify/audit_con_library/README.md) for missing fields, artist spelling variants, possible duplicate songs, and missing or copied difficulties.
- [Compare DLC libraries](verify/compare_dlc_libraries/README.md) by PS3 PKG and Xbox 360 CON filename, or rank duplicate Xbox 360 CONs to choose which copy to keep.
- [Verify CON audio repairs](verify/verify_con_audio_repairs/README.md) against the original backups.

## Repair

- [Regenerate duplicate CON difficulties](repair/regenerate_con_difficulties/README.md) with Onyx using findings from the audit CSV.
- [Fix CON audio for YARG](repair/fix_con_audio_for_yarg/README.md) for packages YARG cannot load because of their MOGG audio.

## Convert and export

- [Convert an Xbox Rock Band 4 save to PS4 / RB4PC](convert/rb4_xbox_save_to_ps4/README.md), with readable character, band, and song-stat exports.
- [Convert CONs to Rock Band 4 PC add-ons](convert/con_to_rb4_pkg/README.md) as native add-on folders or PKGs.
- [Convert a Clone Hero ZIP to an RB3 CON](convert/clone_hero_zip_to_rb3_con/README.md) with Onyx.
- [Mix CON audio stems to MP3](convert/con_stems_to_mp3/README.md) with selectable instruments and practice presets.
- [Convert Stage Tour songs to Rock Band](convert/stage_tour_to_rock_band/README.md) as Onyx projects or Xbox 360 Rock Band 3 CONs.

## Manage libraries

- [Format a CON library](library/format_con_library/README.md) to rename packages, resolve duplicates, decrypt encrypted MOGG audio, quarantine chart problems, repair duplicate difficulties, and add Explorer metadata.

- [Rename DLC by artist and song title](library/rename_dlc_by_artist_and_title/README.md) and back up duplicate copies.
- [Add CON metadata for Windows Explorer](library/add_con_explorer_metadata/README.md) to show song, chart, and audio details.
- [Group CONs by metadata with symlinks](library/group_cons_with_symlinks/README.md) to browse the same files in different categories.
- [Quarantine song folders flagged by YARG](library/quarantine_yarg_songs/README.md) by moving them out of the active library.
- [Manage Rock Band content in RPCS3](library/manage_rpcs3_rock_band_content/README.md) to browse installed songs, find duplicates, and clean up content.

## Discover and check downloads

- [Find RhythmVerse charts for Spotify playlists](discover/rhythmverse/README.md), browse saved links, and validate downloaded packages against the playlists and your existing library.
- [Find videos for RB3 CONs](discover/con_video_downloaded/README.md) and pair local MP4s with your library.

## License

This repository is licensed under the [GNU General Public License, version 2](LICENSE) (`GPL-2.0-only`).
