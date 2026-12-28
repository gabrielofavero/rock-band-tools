# Group CONs by metadata with symlinks

Double-click `group_cons_with_symlinks.pyw` on Windows. Select one or more CON files or a source folder, then choose a destination folder. Enable **Include subfolders** to scan a folder recursively. The app reads package signatures, so extensionless CONs work too.

Select the fields you want and click **Create links**. Each field gets its own view. For example, selecting both Game Origin and Multitrack can produce `By Game Origin/Rock Band 3 DLC/` and `By Multitrack/Multitrack/`. Multitrack also has **Partial Multitrack**, **No Multitrack**, and **Unknown Multitrack** folders. A pack with multiple songs can appear in several folders.

The links point to the original packages. If two packages have the same filename in one folder, the app adds a numbered suffix to the second link. Running the same selection again reuses existing links to the same package. Moving or renaming an original file can break its links.

Use Python 3.10 or later with Tkinter. Windows may require Developer Mode or an elevated Python session to create file symlinks. The app uses saved [Windows Explorer metadata](../add_con_explorer_metadata/README.md) when available and reads the package for missing fields. Verifying multitrack from scratch uses the same dependencies as CON Metadata, including `mido`, `numpy`, FFmpeg, and Onyx for encrypted MOGGs.
