# How John's Save Editors and davesave-web read Rock Band 4 saves

Reviewed: December 30, 2026.

## Main finding

These tools understand the game's binary profile format. Once profile bytes are available, a reader follows a known sequence of versioned records and converts them into fields such as campaign bands, song scores, achievement counters, and Rivals crew data.

The projects expose different amounts of that process:

| Project | Input path | Where parsing happens | What can be verified publicly |
| --- | --- | --- | --- |
| [John's Rock Band 4 editor](https://johnssaveeditors.com/games/rock-band-4/) | User selects a profile file | Remote codec service | Browser interface, field definitions, and API client; the actual RB4 backend implementation is not present in the inspected browser sources |
| [davesave-web](https://tangled.org/invoxiplaygames.uk/davesave-web) | Xbox sign-in downloads a save through its backend | C# running in the browser through Blazor WebAssembly | Save detection, profile records, score presentation, and local caching; the Xbox backend internals are outside this repository |

This is a source review, not a compatibility test with a real save. No builds, account sign-ins, save uploads, or game modifications were performed. The davesave-web checkout reviewed is commit `680e06fecd4cc3066be9b1fec3ad53245206b013`. John's sources are the live JavaScript served on the review date; no source revision was exposed in the inspected files.

## 1. What “the save” means

There are distinct layers to keep apart:

1. **Platform storage or container:** the console/cloud mechanism that holds the file.
2. **Game stream representation:** the Harmonix profile can be wrapped in an encoded/encrypted stream handled by davesave's existing LibForge-derived adapter.
3. **Profile serialization:** the actual versioned records containing the player's data.

John's page requires a raw Xbox One profile or a PS4 profile already extracted and decrypted using a save tool. That prerequisite concerns access to the profile, rather than proof that every inner game stream is already decoded. davesave explicitly distinguishes game-stream-wrapped and decoded profiles in its detection enum.

Neither inspected project implements opening a sealed PS4 save container as a playable profile. davesave recognizes PS4 container/sealed-key inputs as separate types, and its importer accepts only RB4 profile types. These projects therefore do not establish a general method of obtaining a readable profile from arbitrary console storage. [John's input requirements](https://johnssaveeditors.com/games/rock-band-4/), [davesave detection](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/davesave/Saves/Detection.cs).

## 2. John's Save Editors: the browser delegates the format work

### Public files inspected

- [`profiles/rock-band-4.js`](https://johnssaveeditors.com/profiles/rock-band-4.js): game definition and ten common editable fields.
- [`lib/remoteClient.js`](https://johnssaveeditors.com/lib/remoteClient.js): remote parse/edit/apply requests and response handling.
- [`app.js`](https://johnssaveeditors.com/app.js): shared editor application.
- [Page HTML](https://johnssaveeditors.com/games/rock-band-4/): input requirements, beta status, and limitations.

The JavaScript is obfuscated, but exported function names and object properties reveal the interface. The RB4 definition has `id: 'rock-band-4'` and `remote: true`. Its field definitions supply labels, integer types, and limits from zero to `2147483647`.

### Read and edit flow

The shared remote client exposes `remoteParse(profile, bytes, options)`. It sends a request containing `apiVersion`, `profileId`, and either a Base64 `file` or an uploaded `fileKey`. The default API base is `/api`, overridable through `globalThis.CODEC_API_BASE`.

The response is converted into an editor snapshot with `values`, optional `extraFields`, and raw-view data or a reference to that data. The browser displays this snapshot. Edits become operations such as `{set: fieldId, value: newValue}`; the remote `edit` and `apply` operations synchronize or serialize them. Large inputs use a separate gzip upload path above the client's 3 MiB inline threshold. [Remote client implementation](https://johnssaveeditors.com/lib/remoteClient.js).

**Consequence:** the browser files explain how the editor requests and displays parsed data. They do not reveal the backend's RB4 record reader, decoder, or writer. It would be speculation to say that John uses davesave internally, or that the two implementations share code.

### What the field IDs tell us

For example, the profile definition associates `ffa913d3fd30b` with total song plays and `f4708b20bef27` with achievement cash earned. These are editor/API identifiers, not demonstrated byte offsets or names stored in the save. They cannot be used as a file-layout specification.

The ten declared common fields cover total plays; achievement cash, fans, and rejection streak; clan tier, highest tier, and points; and Behind the Music campaigns started, campaigns finished, and best fame. Additional fields may be supplied dynamically by the backend. [RB4 field definition](https://johnssaveeditors.com/profiles/rock-band-4.js).

The page labels the editor beta and says real-save testing is incomplete. It also explicitly excludes song high-score editing because of extra score checks it cannot recompute. Those are the author's stated limitations, not outcomes independently tested in this review. [Editor notices](https://johnssaveeditors.com/games/rock-band-4/).

## 3. davesave-web: acquisition and parsing are separate

### How the bytes reach the browser

`Pages/Home.razor` starts Xbox authentication through the configured backend. `Pages/Auth.razor` validates the saved authentication state, redeems the result, and uses the returned access ticket to request save metadata and download bytes. It passes those bytes to `SavedStorage.ImportSaveFile`.

`AppSettings.cs` configures `https://xboxapi.ipg.pw` as the backend. The public frontend shows calls to `/v1/auth/start`, `/v1/auth/redeem`, `/v1/save/rb4/meta`, and `/v1/save/rb4/download`. It does not include the server's implementation of Microsoft authentication or cloud-save retrieval. These are the application's own endpoints, not evidence of equivalent public Microsoft endpoints. [Home](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/Pages/Home.razor), [authentication callback](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/Pages/Auth.razor), [settings](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/AppSettings.cs).

The local file-upload UI and its handler in `Home.razor` are commented out at this commit. Although the importer supports profile byte arrays, the active home-page flow is Xbox sign-in.

### How the importer chooses a reader

`SavedStorage.ImportSaveFile` detects the save type and then:

- Uses the existing `EncryptedReadRevisionStream` adapter for wrapped RB4 profile types before calling the profile reader.
- Reads decoded RB4 profiles directly.
- Passes a PlayStation flag to the profile reader for PS4-specific fields.
- Rejects other types and returns failure when parsing throws.

On success, it retains the parsed `RBProfile`, the original bytes, and metadata. It stores a Base64 copy in browser local storage. Its separately computed SHA-256 is a consistency check for that cached copy; it is not the game's song-score validation mechanism. [SavedStorage.cs](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/SavedStorage.cs).

## 4. The readable profile format

### RevisionStream framing

`RevisionStream` describes a record envelope:

| Component | Representation |
| --- | --- |
| Opening marker | One byte, `0x7A` |
| Record revision | Four-byte integer; the RB4 profile reader uses little endian |
| Record contents | Fields consumed by that record's reader, potentially including nested records |
| Closing marker | One byte, `0x7B` |

These bytes happen to match ASCII braces, but the contents are binary, not JSON. The reader checks the opening marker, supported revision range, and closing marker. Every nested record has its own layout. [RevisionStream.cs](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/davesave/Saves/RevisionStream.cs).

The detector recognizes decoded RB4 profile revision `0x19` (25). A nested system-options record of revision `0x1C` immediately after the profile header identifies PS4; otherwise that profile is classified as Xbox. This is the detector's specific heuristic, rather than a universal platform-identification rule. [Detection.cs](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/davesave/Saves/Detection.cs).

### Ordered fields rather than a searchable key/value file

The schema comes from `ReadFromStream` methods. Integers have known widths; strings are length-prefixed UTF-8; many arrays and dictionaries begin with a signed 32-bit count. The parser advances through these values in the expected order. Variable-size collections mean later fields do not have one universal absolute offset. [Stream helpers](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/davesave/StreamExtensions.cs).

`RBProfile.ReadFromStream` consumes these top-level sections in order:

| Order | Section |
| --- | --- |
| 1 | System options, PS4 only |
| 2 | Campaign bands |
| 3 | Quickplay songs keyed by integer song ID |
| 4 | Brutal-mode songs keyed by integer song ID |
| 5 | Song ratings |
| 6–10 | Gameplay options, unknown data, characters, Rock Shop, first-time-user data |
| 11–12 | Achievement data and total song plays |
| 13–17 | Setlists, Behind the Music, unlocked venues, clan data, track textures |
| 18 | Entitlement integer array |

This is why a reader needs to understand even sections it does not display: it must consume them correctly to reach subsequent fields. The reviewed profile reader accepts revision 25 specifically. [RBProfile.cs](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/davesave/Saves/RB4/RBProfile.cs).

### Platform differences inside the profile

Besides embedded system options, PS4 uses achievement-record revision `0x06`, whereas Xbox uses `0x03`. The PS4 achievement record contains three additional unsigned integers before the rejection streak; their meanings remain unknown in the source. A reader that ignores these differences loses alignment. [RBAch.cs](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/davesave/Saves/RB4/RBAch.cs).

## 5. How scores become the website's tables

`RBSongPersistentData` reads a revision-8 song record with a song ID, a separate song-version integer, a last-played date structure, and four arrays:

| Field | Stored values |
| --- | --- |
| `mScore` | `7 × 4` unsigned 32-bit integers |
| `mStars` | `7 × 4` bytes |
| `mAccuracy` | `7 × 4` bytes |
| `mFullCombo` | `7 × 4` bytes |

Each array is read instrument-first, then difficulty. A quickplay entry also contains a companion checksum record, which the parser reads as stored data. Reading that record does not establish how to generate valid replacement scores. [RBSong.cs](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/davesave/Saves/RB4/RBSong.cs).

The UI supplies these index meanings:

| Index | Instrument | Difficulty |
| --- | --- | --- |
| 0 | Guitar | Easy |
| 1 | Bass | Medium |
| 2 | Drums | Hard |
| 3 | Pro Drums | Expert |
| 4 | Vocals | — |
| 5 | Harmonies | — |
| 6 | Band | — |

For example, guitar Expert is `mScore[0, 3]`. Brutal is a separate song dictionary displayed using difficulty index 3, rather than a fifth column in the stored arrays. The score page treats full-combo byte `2` as FC and star byte `6` as gold stars. It displays only positive scores for songs present in its metadata database. [Scores.razor](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/Pages/Scores.razor).

Names and artists come from the site's separate `songCache.bin`. `SongCache.cs` loads a version-1 database containing song ID, shortname, artist, title, and source labels. It joins the save's song IDs to those records. A parsed song can therefore be missing from the table because its metadata is absent. [SongCache.cs](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/SongCache.cs).

## 6. Campaigns, achievements, and characters

Campaign data is hierarchical: bands contain cities, and cities contain gig progress. The reader extracts city money/fans and gig stars, attempt flags, and high scores. Bands also contain tour totals, cash spent, and older per-band song data. That deprecated song dictionary is still consumed, which matters for profiles containing those historical records. [RBCampaign.cs](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/davesave/Saves/RB4/RBCampaign.cs).

Behind the Music has its own persistent records for campaigns started/finished and best fame, plus nested campaign and gig results. [RBBTM.cs](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/davesave/Saves/RB4/RBBTM.cs).

Achievement progress is also stored explicitly. The reader obtains song-ID lists for achievement categories and campaign cash/fan counters. `Achievements.razor` turns list lengths into progress against thresholds and resolves IDs through the song cache; this is save-derived progress, not necessarily a live Xbox achievement-unlock query. [Achievement records](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/davesave/Saves/RB4/RBAch.cs), [achievement UI](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/Pages/Achievements.razor).

Characters introduce another serialization format: after a count, saved-character name, and prefab flag, the character reader calls `DtxCS.DTX.FromDtb` for each character. The save therefore mixes fixed-schema records with embedded Harmonix binary data trees. [RBCharacter.cs](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/davesave/Saves/RB4/RBCharacter.cs).

## 7. What this establishes for Rock Band Tools

The strongest public specification is davesave-web's checked-in `davesave/Saves` directory. For an independently implemented, read-only importer of already-readable profiles, the useful design is: detect the profile variant, validate record revisions, consume every section in order, and resolve song IDs against a separate metadata source. A robust importer would also bound collection sizes and require complete reads before allocating or advancing.

The reviewed source supports a specific schema, not all possible past or future RB4 saves. Some meanings remain unknown. Neither successful parsing nor John's edit UI proves a modified file will pass the game's checks or can be restored through console storage. The public code also does not establish compatibility with a PC port or a different game's save format.

Finally, implementation reuse needs a license review: davesave-web declares AGPLv3, credits davesave, LibForge, and DtxCS, and the separately linked davesave repository advertises LGPLv3. This repository declares `GPL-2.0-only` in its README. Treat these as distinct licensing facts before copying code. This document adds analysis and source references only. [davesave-web README](https://tangled.org/invoxiplaygames.uk/davesave-web/blob/680e06fecd4cc3066be9b1fec3ad53245206b013/README.md), [upstream davesave](https://github.com/InvoxiPlayGames/davesave), [local repository README](../README.md).
