# Rank duplicate Xbox 360 CONs

Compare incoming Xbox 360 Rock Band songs with the current copies in your DLC library. The tool reads extensionless packages and files such as `.con` and `.rb3con`. It prints a recommendation and reason for each incoming package. An optional CSV includes both filenames, the verified stems, playable parts, source evidence and any tradeoffs. The comparison opens the DLC folders read-only.

## Run

Use Python 3.10 or later and put `ffmpeg` and `ffprobe` on your PATH. Install the Python dependencies with `python -m pip install mido numpy`. For encrypted MOGGs or packages that need the extraction fallback, install the Onyx CLI. The tool checks PATH, the `ONYX` environment variable and the standard Windows OnyxToolkit installation directory. You can also use `--onyx PATH`.

From the repository root:

```powershell
python .\verify\compare_dlc_libraries\compare_dlc_libraries.pyw rank-duplicates "D:\Gabriel\Downloads\New RB DLC" "D:\Games\Rock Band DLCs" --csv ".\dlc-recommendations.csv"
```

The first folder contains the potential replacements. The second folder contains your current DLCs. Choose a new CSV path outside both DLC folders. Use `--jobs 2` if you want fewer files analyzed concurrently.

## How it chooses

1. Prefer the package with all difficulties for its charted instruments. The tool uses the [CON DLC Auditor](../audit_con_library/README.md) rules to detect missing difficulties. If both copies have missing difficulties or both have full coverage, continue to the next check. An unreadable chart sends the pair to review.
2. Prefer independent instrument audio. The tool uses the package's channel assignments and samples up to four sections of decoded audio. It looks for an audible instrument stem distinct from another music group. This checks whether the audio is separable. The origin of the stems is outside the scope of that check.
3. If both have independent audio or both lack it, prefer more playable MIDI parts. The count includes extra harmony voices, keys and separate Pro Keys, Pro Guitar and Pro Bass charts. A vocal harmony lead counts with lead vocals.
4. If the part counts also tie, prefer a recognized official game source, such as Stage Tour, Fortnite Festival or Rock Band DLC. The tool checks embedded source tags and export credits.

**Replace** means the incoming package wins. **Keep** means the library package wins or the evidence leaves the incoming copy with no advantage. **Review** flags a decision that depends on missing evidence, several matches, or a package containing multiple songs. **No match** means no matching song was found in the readable library packages.

The search checks the top-level files in both folders. It starts with matching filenames and confirms the song's artist and title. When that fails, it searches library metadata for a renamed copy. It ignores capitalization, accents, punctuation and featured-artist credits when comparing song identities.
