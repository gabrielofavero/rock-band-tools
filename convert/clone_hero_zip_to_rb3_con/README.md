# Convert a Clone Hero ZIP to an RB3 CON

Double-click `clone_hero_zip_to_rb3_con.pyw` and select the chart ZIP. The converted CON is saved beside the ZIP.

Install Python 3.10 or later, PyYAML (`python -m pip install PyYAML`), and Onyx Music Game Toolkit. The script finds Onyx on PATH or in the standard Windows installation. Set `ONYX` or pass `--onyx PATH` for a custom installation.

```powershell
python convert/clone_hero_zip_to_rb3_con/clone_hero_zip_to_rb3_con.py 'D:\Downloads\chart.zip'
```

The ZIP must contain one `song.ini` with `notes.mid` or `notes.chart` and its audio files beside it. The song folder can be nested inside the ZIP. Onyx imports that folder, including supported artwork, and builds an Xbox 360 Rock Band 3 CON.

The default output is `chart_rb3con` beside `chart.zip`. Use `--output PATH` to choose a different filename or folder. The converter checks that Onyx can extract the CON and that it contains metadata, MIDI, and MOGG audio. It leaves the source ZIP in place and refuses to overwrite an existing output.
