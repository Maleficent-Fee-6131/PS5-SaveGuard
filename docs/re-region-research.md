# Save Re-Region Research and Feasibility (31.12.2026)

This document is the Phase 2/3 research result for the SaveGuard game database, regional save
matching and native save re-region work. It separates **documented facts**, **technical
assumptions** and **unconfirmed reports** and lists the sources at the end.

The research was done by reading public repositories, READMEs, source code excerpts and public
documentation. No third-party payload or online service was executed, no keys were extracted, and
no protected save was modified. SaveGuard does not implement any bypass of cryptographic or
account protection.

## 1. Terms and data model facts

| Term | Meaning | Source/confidence |
| --- | --- | --- |
| Title ID | PlayStation product code: `CUSA#####` for PS4 titles, `PPSA#####` for PS5 titles. Regional releases normally have different Title IDs. | Public title catalogues; Apollo/PS5Library docs. Confirmed by `andshrew/PlayStation-Titles` data (72,327 title entries). |
| Full Title ID | Title ID with a two-digit suffix, e.g. `CUSA00001_00`; catalogue entries carry this form. | `PlayStation-Titles` data. Confirmed. |
| Content ID | PSN content identifier, e.g. `EP4001-CUSA16194_00-FULLGAME00000000`. The leading publisher/region prefix (`EP` Europe, `UP` US, `JP` Japan, `HP` Asia, etc.) is part of the ID. | `PlayStation-Titles` data; catalogues of all 72,327 entries. Confirmed. |
| Concept ID | PSN concept ID shared by releases/editions of the same product family. 15,284 concept IDs in the source have more than one Title ID. | `PlayStation-Titles` data; re-region-web. Confirmed as a grouping key, not proof of save compatibility. |
| Region | Derived from the publisher prefix: `U*` Americas, `E*` Europe, `J*` Japan, `H*` Asia, `K*` Korea, `I*` international. 9,821 of 72,327 entries have no region/content ID and remain `UNK`. | Derived in `tools/gamedb/build_gamedb.py`. Documented assumption. |
| PS4 save container | On the console, PS4 saves live under `/user/home/<uid>/savedata/<TITLE_ID>`; the sealed image is `sdimg_*` with a 96-byte sealed key file (`.bin`). A decrypted export contains `sce_sys/param.sfo` and optionally a keystone. | PS5Library `SAVES.md`, Apollo Save Tool documentation. Confirmed by public documentation. |
| PS5 save container | PS5 save data is indexed per user in `/system_data/savedata_prospero/<uid>/db/user/savedata.db`, with data under `/user/home/<uid>/savedata_prospero` and metadata under `/user/home/<uid>/savedata_prospero_meta/user`. Sealed containers use modern copy-on-write/`fs_ext` geometry; raw SaveGuard test backups contain only `sdimg_*`. | PS5Library `SAVES.md`, `ps5-save-transfer` README, SaveGuard live test archive listing. Confirmed/assumption for individual firmware builds. |
| Keystone | 96-byte (or 1024-byte) `sce_sys/keystone` file used by PS5 save containers and game checks. Apollo can export/import it. GarlicSaves' hosted `reregion` job uses a sample save's keystone; newer GarlicTransfer local ReRegion can keep the original keystone or replace it, while its worker mode requires a destination-region keystone. In the PPSA01717 -> PPSA01716 sample the keystone stayed byte-identical and the user reports the restore worked. | Apollo wiki/README, garlic-cli README, GarlicTransfer README-CMP, user sample. Game-specific effects vary; replacement is not universally required. |
| Decrypted export / `chives.json` | A Garlic Save Manager / GarlicSaves decrypted save export contains `PPSA#####/sdimg_*/...` with plaintext save files, `sce_sys/param.sfo`, `sce_sys/keystone` and a host-side `chives.json`. `chives.json` records the source PFS geometry and Title ID for re-import; it is not a game save file, and Garlic's importer rejects it if `title_id` does not match the SFO. | Garlic SaveMgr `src/main.c` (`chives.json is host-side round-trip metadata, never a game-save file`), GarlicTransfer ReRegion validation, user sample. Confirmed. |
| Account binding | PS5 saves are bound to the local user and PSN account (`ACCOUNT_ID`, `PARAMS.user_id`); resigning changes those metadata. Re-regioning is separate from resigning: the sample changed only the Title ID while `ACCOUNT_ID` stayed the same. | PS5Library `SAVES.md`, Apollo/PS4 wiki, user sample. Documented. |

### How regional releases differ

**Documented:** Regional releases have separate Title IDs and usually separate Content IDs, even
when the game code and save format are identical. The Title ID is part of the save path/name and,
for PS4 saves, appears in `param.sfo` fields (`TITLE_ID`, `SAVEDATA_DIRECTORY`, `CONTENT_ID`).
The PSN concept ID groups releases of the same game.

**Technical assumption / game-specific:** A save payload may also contain a Title ID, region
checks, patch/version checks, DLC ownership tables or a checksum/HMAC over metadata. A game can
therefore reject a save whose `param.sfo` was changed, even when the file copy succeeded. A
successful file operation is not proof of game compatibility. This is stated explicitly by
re-region-web, PS5Library and community reports.

## 2. Reviewed projects and what they actually do

### 2.1 Garlic Save Manager / GarlicSaves / Garlic ecosystem

- **Garlic SaveMgr** (`earthonion/garlic-savemgr`, GPL-3.0): a PS5 payload that decrypts, encrypts
  and browses PS5 saves with an embedded web UI on port 8082. It handles native PFS save images;
  the README states native PFS creation/save installation still needs PS5 validation in general.
  It is not a controller-driven TV UI. The browser UI is the user interface.
- **Garlic Worker** (`earthonion/garlic-worker`, GPL-3.0): the PS4/PS5 agent that performs save
  operations for the hosted GarlicSaves service. A worker runs on a jailbroken console and polls
  the server; it is not an offline library.
- **GarlicSaves** (`garlicsaves.com`): hosted web service with an API (`/api/v1/jobs`). Supported
  operations include decrypt, encrypt, resign, re-region (uses a sample save's keystone), create
  save and limited platform conversions. It requires an API key/account and a worker or paid
  queue; processing depends on a network service. The site's tools include a Title ID lookup and
  SFO viewer.
- **Garlic CLI** (`earthonion/garlic-cli`, GPL-3.0): CLI wrapper around that API. PS4 decrypt
  needs a sealed key `.bin`; PS5 decrypt does not need a separate sealed key file according to
  its README. `garlic rr TARGET -k TARGET.bin -s SAMPLE -a ... --sample-key SAMPLE.bin` shows the
  re-region operation's inputs (target save, sample save/keystone).

**Conclusion for SaveGuard:** Garlic proves that PS4/PS5 save decrypt/re-encrypt/re-region is
technically possible with console-side save-mount/crypto work. It is not a drop-in offline
component for SaveGuard: the relevant code is **GPL-3.0** (SaveGuard is MIT), the service is
online/account-based, the worker requires a jailbroken console connection to the service, and
the UI is a web browser, not the on-console controller UI. Copying its code into SaveGuard would
require a licensing decision and a large crypto/mounting port; SaveGuard does not do that.

### 2.2 Apollo Save Tool (PS4)

- `bucanero/apollo-ps4` (GPL-3.0) is a PS4 save manager. Its README lists decryption/export and
  import of decrypted saves, `param.sfo` User/Account ID updates, Save Wizard/Bruteforce patch
  support and keystone import/export.
- PS5Library's comparison (current revision `252a9d5a…`) documents that Apollo decrypts the
  96-byte sealed key through `/dev/sbl_srv`, mounts the encrypted PFS image, exports/imports
  decrypted files and updates account metadata on resign.
- ConsoleMods and community guides describe a "change region" workflow: export decrypted files,
  edit the Title ID in `param.sfo`/rename the save folder, import into a target save. The game
  may still reject the save (keystone, internal metadata, DLC, title version).

**Conclusion:** Apollo is a PS4 reference for the supported "export -> patch param.sfo -> import"
path and keystone handling, not a PS5 native re-region implementation. It requires a PS4 save
mount path and game-specific testing.

### 2.3 re-region-web (m2k7m)

MIT-licensed front-end tool. It uploads a **zipped, already decrypted** PS4 or PS5 save, parses
`sce_sys/param.sfo` (entry table at offset `0x14`), looks up regional siblings by `concept_id`
in `titles.db`, replaces every occurrence of the source Title ID bytes in the SFO (`TITLE_ID`,
`SAVEDATA_DIRECTORY`, `CONTENT_ID`, binary `PARAMS` copies, unknown fields) with the target
Title ID (length-preserving), and downloads the re-zipped save. It does not decrypt, mount,
re-sign, change the keystone or modify game data. Its own documentation/flow implies that
same-concept title siblings are required and does not claim the game accepts the result.

Limitation relevant to the sample: `app.js` only rewrites `param.sfo` files inside the ZIP; it
does **not** rewrite `chives.json`. A re-region-web output can therefore have a patched SFO but
the old `chives.json` `title_id`, which Garlic's importer rejects (see 2.7).

SaveGuard's `tools/reregion_sfo.py` follows this length-preserving SFO approach as an independent
MIT implementation, with additional checks/features: real PS5 SFO layout, canonical-game/platform
check from the local game database, `chives.json` title-ID rewrite, multi-slot decrypted-export
folder/ZIP support and top-level `PPSA#####` folder rename. It is a PC-side helper for
**decrypted** saves only. The 31.12.2026 sample analysis in section 7 verified that the helper
reproduces the supplied target archive byte-for-byte (all 36 files).

### 2.4 PS5Library / ps5-sd-tool / PS5 Save Mounter

- `rdiol12/PS5Library/docs/SAVES.md` documents verified PS4/PS5 save paths, per-user
  `savedata.db` indexes, account user binding, raw encrypted containers and a safer **donor
  target** method: create/use a valid target save for the receiving game/account, keep the
  target `sce_sys`/SFO/account metadata, export only ordinary decrypted files and write them into
  the target container. It requires an online console with save export/import capabilities and
  the exact installed game version; it does not provide generic resign/re-region.
- The referenced upstream projects `c0w-ar/ps5-sd-tool` (GPL-3.0) and
  `n0llptr/Playstation-5-Save-Mounter` (GPL-3.0) implement save mounting/crypto primitives.
  They are substantial native projects and are GPL-3.0.

### 2.5 PS5 Save Transfer (Latif17)

A local PS5 payload + web UI that claims on-console PS5 save crypto, SFO re-region, a `titles.db`
and a "PPR Key Oracle", plus stock/modded PS5 transfer. The repository has **no SPDX license
field detected** (as of 31.12.2026) and the cryptographic claims were not independently verified
in this research. SaveGuard therefore does not copy or depend on its code. Its existence is
treated as an unconfirmed community report, not as a design basis.

### 2.6 Sony official interfaces

PSN cloud saves and the PS5 Data Transfer feature move saves between consoles signed into the
same account; they are account-bound and not a general cross-region/Title-ID conversion API. No
public documented re-region interface was found. Private save mount/decrypt functions require
elevated payload privileges and are not a stable public cross-firmware API.

### 2.7 GarlicTransfer decrypted ReRegion (newer workflow)

The GarlicTransfer desktop app (and its local PS5 worker) added a documented PPSA/ReRegion flow
for **already decrypted** saves:

- Local mode supports a PPSA change while either keeping the original keystone or replacing it
  with a destination-region keystone. Its README says a replacement may be needed if the save
  does not appear on the console. GarlicWorker mode requires the target PPSA and a destination
  keystone.
- The validator requires each save folder to contain `chives.json`, `sce_sys/param.sfo` and
  `sce_sys/keystone`; `chives.json` `title_id` must match the SFO title ID (`chives.json title
  ID does not match param.sfo`). For a title change it patches the SFO's complete source Title
  ID references and updates `chives.json.title_id` before encrypting/rebuilding the save.
- The diff also notes that the real SFO metadata is rebuilt during encryption, including on CoW
  (`fs_ext`) saves. That encrypted rebuild step is not part of a PC-only ZIP patch.

This matches the user sample exactly: 3 SFO bytes/occurrences per save slot plus one
`chives.json` byte, with the keystone/account/game data unchanged (section 7).

## 3. Technical questions from the specification

- **Which regional saves can be moved?** Only when both releases belong to the same canonical
  game, are on the same platform and the game accepts its own format across those releases.
  Compatibility is per release pair and per game version/patch/edition/DLC set; it cannot be
  generalised from "EU -> US worked" to all combinations.
- **What is needed for a supported import?** A valid target save identity (same local user
  profile, target Title ID, target account binding), matching save format, valid keystone/keys
  and, on PS5, a valid save container in the per-user save database. For a **PS5 decrypted
  export**, the user sample shows the logical change can be limited to all source Title-ID
  bytes in `param.sfo` plus `chives.json.title_id`; after that the external tool still has to
  rebuild/re-encrypt and install the container. A Title ID change in `param.sfo` alone is not
  sufficient, and the result still depends on the game accepting the converted save.
- **PS4 vs PS5 differences:** PS4 uses `savedata/<CUSA>` with `sdimg_*`, `.bin` sealed keys and
  PFS mounting; PS5 uses `savedata_prospero` plus a separate metadata tree and `savedata.db`,
  per-account crypto and modern CoW geometry. PS4 files copied into a PS5 title are not assumed
  compatible (Case E).
- **Version, patch, edition, DLC:** The game may migrate or reject saves across patches; a
  different edition/DLC set can change expected content. The compatibility DB stores these as
  explicit fields and marks unknown unless a practical test is recorded.
- **What can run fully on the console?** Reading local saves and backups, inspecting their
  metadata, matching against a local game database, showing regional siblings/unknown
  compatibility, storing local test results, serving icons/placeholders, and computing region
  mismatches. All of this is implemented by SaveGuard's agent/database.
- **What needs external components?** Decrypting/mounting sealed PS4/PS5 saves and re-encrypting
  a modified save container. SaveGuard backups are raw sealed images; the current SaveGuard
  agent does not implement the native save pipeline. The follow-up probe (31.12.2026) showed
  that the console firmware's own save services can mount/read/write sealed image copies,
  read/write protected SFO metadata and create PPR images on FW 14.42. Doing this natively needs
  an orchestration layer, save-DB installation/rollback and a GPL-compatible or clean-room
  implementation; using an external desktop/worker (Garlic or equivalent) remains the
  no-native alternative. See [native-reregion-feasibility.md](native-reregion-feasibility.md).
- **Account-bound/protected saves:** Resigning changes account metadata and may be blocked by
  game checks; SaveGuard does not bypass protection or automate account changes. Work stays on
  copies, and original saves/backups are never modified.

## 4. Feasibility analysis

| Approach | Platforms | Libraries / code | License | Native on PS5 | Offline | Main risk / limitation |
| --- | --- | --- | --- | --- | --- | --- |
| Local game metadata DB + regional matching | PS4/PS5 | SQLite (`libsqlite3.a` in SDK), Python stdlib for generator | MIT / Public Domain | Yes | Yes | Metadata completeness; no save conversion |
| Compatibility tracking + user test records | PS4/PS5 | SQLite | MIT | Yes | Yes | Explicitly `unknown` until tested per pair |
| SFO + `chives.json` Title-ID patch on decrypted folder/export/ZIP | PS4/PS5 decrypted save | Python stdlib (`tools/reregion_sfo.py`) / independent implementation | MIT | PC-side only (not on raw backups) | Yes | Does not decrypt/mount/rebuild/encrypt; game may reject; no game data conversion; sample pair verified on PC only |
| Garlic / GarlicSaves decrypt + resign + re-region | PS4/PS5 | `garlic-worker` on console + online API | GPL-3.0 + account/paid queue | Worker on console; processing online | No, needs service/network | GPL, external account/network, sample-keystone dependency |
| Apollo Save Tool export/import | PS4 (not PS5) | Apollo PS4 payload | GPL-3.0 | PS4 only | Yes on PS4 | Not PS5; game-specific keystone/format checks |
| Native PS5 save re-region via console services in SaveGuard | PS5 | console `libSceFsInternalForVsh` save mount/create + `/dev/pfsctldev` PS5PARAM + savedata.db; orchestration can be clean-room | GPL-3.0 reference projects (no code copy) or separate GPL helper | Would be native if built | Yes | Technically feasible without key extraction; **live primitives verified on FW 14.42 (31.12.2026)**; license, install/rollback and in-game acceptance still open; not implemented |
| Online save DB/download | PS4/PS5 | external service | varies | Yes with network | No | Privacy/licenses/server dependence |

### Decision for this implementation

1. **Implemented now (safe, offline, reproducible):**
   - Offline SQLite game database built from `andshrew/PlayStation-Titles` (MIT) with canonical
     concept grouping, regional release variants, Title/Content IDs, editions, aliases, covers
     and provenance/version metadata (`gamedb/`, `tools/gamedb/build_gamedb.py`).
   - Agent read-only database access, search/details/variants APIs, `get_games` enrichment,
     cover cache/placeholder serving, database info/reload and cover-cache clearing.
   - Separate user compatibility database (`compat.sqlite`), pair checks with explicit
     statuses and local test-result recording. It never claims confirmed compatibility without a
     stored user/database test.
   - Independent decrypted-save re-region helper (`tools/reregion_sfo.py`) with DB-enforced
     same-game/same-platform checks, real PS5 SFO `PARAMS` patching, `chives.json` title-ID
     patching, multi-slot decrypted export/ZIP support and source-folder preservation. It never
     modifies its input and does not decrypt/encrypt/install.
2. **Explicitly not supported natively in 0.8.0-dev:** re-regioning sealed SaveGuard backups in
   the console flow. `check_reregion` reports `transfer_supported: false`,
   `reason_key: encrypted_save_container`, and the GUI/API actions for saving or restoring a
   converted copy are marked unavailable with this reason rather than simulating success.
3. **Future path / research update (31.12.2026):** a follow-up live probe showed that the PS5
   firmware itself provides the save mount/read/write, protected-SFO read/write and PPR-create
   services needed for native handling of sealed images, so no custom crypto engine is required.
   This is a **Conditional GO** for a clean-room (or separately GPL-licensed helper) PoC, not a
   shipped feature. Details, live results and PoC plan: [native-reregion-feasibility.md](native-reregion-feasibility.md).
   Until that PoC, rollback tests, license decision and in-game acceptance pass, SaveGuard still
   reports sealed-backup re-region as unsupported and only provides the safe metadata layer and
   the decrypted-export helper.

## 5. Recommended safety rules (implemented for the supported parts)

- Never modify original saves or original backups; operate on copies/staging only.
- Check free space before writing; verify SHA-256 of archives and outputs.
- Keep automatic safety backups clearly marked (`pre_restore`, compatibility test copies).
- Refuse cross-platform (PS4/PS5) auto-assumptions and never group by name alone; use
  `conceptId`, or leave an entry as its own game when `conceptId` is missing.
- Store database version, source hash and build time; keep user compatibility data in a separate
  database file so DB updates never overwrite personal test results or save data.
- Verify success in-game; file copy success is only "technically written", not "game accepted".

## 6. Sources

Accessed 31.12.2026:

1. `andshrew/PlayStation-Titles` (MIT) - <https://github.com/andshrew/PlayStation-Titles> -
   `Json/All_Titles.json`, 72,327 entries; license text in
   `gamedb/sources/PlayStation-Titles-LICENSE.txt`.
2. `earthonion/garlic-savemgr` (GPL-3.0) - <https://github.com/earthonion/garlic-savemgr> -
   PS5 save decrypt/encrypt/browse, embedded web UI, PFS validation note.
3. `earthonion/garlic-worker` (GPL-3.0) - <https://github.com/earthonion/garlic-worker> -
   PS4/PS5 save operations for the GarlicSaves service.
4. `earthonion/garlic-cli` (GPL-3.0) - <https://github.com/earthonion/garlic-cli> - API
   wrapper; decrypt/resign/re-region commands and sealed-key requirements.
5. GarlicSaves - <https://garlicsaves.com> - hosted save management service and tool index.
6. GarlicSaves API/source context excerpt (HTOS REST API) - job operations `decrypt`, `encrypt`,
   `resign`, `reregion` (sample save keystone), `create save`, limited platform `convert`.
7. `bucanero/apollo-ps4` (GPL-3.0) - <https://github.com/bucanero/apollo-ps4> - PS4 save
   manager; `param.sfo` patching, export/import, keystones.
8. ConsoleMods wiki, "PS4:Apollo Save Tool" - save/keystone/Title-ID and change-region
   walkthroughs; community reports of game rejections.
9. `m2k7m/re-region-web` (MIT) - <https://github.com/m2k7m/re-region-web> - `app.js`,
   `sync_titles.py`; length-preserving Title-ID replacement in decrypted save `param.sfo`.
10. `rdiol12/PS5Library` `docs/SAVES.md` - verified PS4/PS5 save paths and
    `savedata.db`/`savedata_prospero_meta`, donor-save method, account binding and limits;
    references `c0w-ar/ps5-sd-tool` (GPL-3.0), `n0llptr/Playstation-5-Save-Mounter`
    (GPL-3.0), `bucanero/apollo-ps4` (GPL-3.0), `earthonion/garlic-savemgr` (GPL-3.0).
11. `Latif17/ps5-save-transfer` - <https://github.com/Latif17/ps5-save-transfer> - local
    PS5 payload/web app claims (SFO re-region, PPR Key Oracle); license not detected; treated
    as unconfirmed and not reused.
12. `earthonion/GarlicTransfer` - <https://github.com/earthonion/GarlicTransfer> - stock PS5
    save download/upload via Data Transfer; account-bound and not a region converter.
13. Community reports (Reddit / GBAtemp) on Apollo region changes and game-side rejection are
    anecdotal and are not used as confirmed compatibility evidence.
14. `hzhreal/HTOS` - <https://github.com/hzhreal/HTOS> - `utils/orbis.py` `reregion_write`:
    `ctx.patch_parameter("TITLE_ID", title_id)`, then `PARAMS.title_id_1` and
    `PARAMS.title_id_2` are overwritten; corroborates the two binary Title-ID slots in PS5
    `PARAMS`.
15. `earthonion/GarlicTransfer` - `README-CMP.txt` and ReRegion commits (`a0272d9`, `97d2732`)
    - local ReRegion can retain or replace the keystone; GarlicWorker mode requires a target
    keystone; validation requires `chives.json.title_id == param.sfo TITLE_ID`; title change
    patches matching SFO PPSA references and `chives.json.title_id`.
16. `earthonion/garlic-savemgr` - `src/main.c` (`chives_export_json`) and `src/CMP/chives.c` -
    `chives.json` is host-side export/rebuild metadata (save format/geometry), not a game file.
17. User-provided decrypted sample archives (local, not redistributed):
    `PPSA01717.zip` and `PPSA01716.zip`, received 31.12.2026; analyzed read-only in section 7.

## 7. Sample analysis: PPSA01717 -> PPSA01716 (user-provided, 31.12.2026)

The user supplied two ZIP archives in Garlic decrypted-export format and reported that the
PPSA01717 save was re-regioned to PPSA01716, restored to the PS5 and worked. The archives were
inspected read-only; no console save, account value or keystore bytes were copied into the
repository.

### 7.1 Identification

| Property | Source archive | Target archive |
| --- | --- | --- |
| File | `PPSA01717.zip` (22,544,760 B, SHA-256 `c3100ba586084fef…`) | `PPSA01716.zip` (5,922,751 B, SHA-256 `370b0e6d7f17a515…`) |
| Title ID | `PPSA01717` | `PPSA01716` |
| Game (bundled DB) | Need for Speed Unbound | Need for Speed Unbound |
| Platform / region | PS5 / EU (`EP0006-…`) | PS5 / US (`UP0006-…`) |
| DB game group | `game_id 5968`, PSN concept `10001269` | same `game_id 5968` |
| Account ID | unchanged (same `ACCOUNT_ID` in SFO) | unchanged; this was re-region, not resign |

The bundled catalogue display name for concept 10001269 is the pre-release working title
`Excalibur (Working Title)`; both release rows carry the final name `Need for Speed Unbound`.
The important point is that the catalogue groups both Title IDs as the same canonical game and
platform, which is the check SaveGuard's helper enforces.

### 7.2 Archive structure (identical in source and target)

Both archives hold 7 `sdimg_*` save slots with 36 files total:

| Slots | Files per slot | `chives.json` geometry |
| --- | --- | --- |
| `sdimg_wraps`, `sdimg_sce_bu_wraps` | `chives.json`, `DATA`, `INDEX`, `NAME`, `sce_sys/param.sfo`, `sce_sys/keystone` | `ppr`, 544 x 64 KiB = 35,651,584 B image, `pfs.version 2`, `mode_raw 13`, `backup_header_count 1`, `fs_ext 0` |
| `sdimg_PROFILEOPTIONS`, `sdimg_sce_bu_PROFILEOPTIONS` | same as above | same as above (35,651,584 B) |
| `sdimg_sce_sdmemory`, `sdimg_sce_sdmemory1`, `sdimg_sce_sdmemory2` | `chives.json`, `memory.dat` (5,592,405 B), `sce_sys/param.sfo`, `sce_sys/keystone` | `ppr`, 320 x 64 KiB = 20,971,520 B image, `fs_ext 160`, `savedata_blocks 160`, `system_blocks 160` |

The `sdimg_sce_bu_*` folders are console backup copies and mirror their non-`bu` counterparts.
The real autosave `memory.dat` starts with `NFSS` and has structured data; `sdmemory1` and
`sdmemory2` contain all-zero `memory.dat` buffers. `wraps/DATA` is ~2.7 MB of high-entropy game
data. All of this stayed byte-identical. No game-specific second-layer metadata file (such as
the `chives.dat` reported for some other titles) is present; games with an inner encryption or
checksum layer may need additional handling and separate testing.

### 7.3 Exact byte differences

Only 14 of 36 files differ; 22 files are byte-identical. Exactly 28 bytes changed in total:

| File (per slot) | Changed bytes per file | What changed |
| --- | ---: | --- |
| `sce_sys/param.sfo` (2860 B, 7 files) | 3 | `PPSA01717` -> `PPSA01716` at absolute offsets 1680, 1696, 2856 |
| `chives.json` (7 files) | 1 | `"title_id": "PPSA01717"` -> `"PPSA01716"` |
| all other 22 files | 0 | `keystone`, `memory.dat`, `DATA`, `INDEX`, `NAME` unchanged |

SFO details (all 7 slots have the same three changed offsets, though the surrounding values
differ per slot):

| SFO offset | Field | Relative position | Meaning |
| ---: | --- | --- | --- |
| 2856 | `TITLE_ID` (UTF-8, value at 2848, length 10 incl. NUL) | last Title-ID character | Standard Title ID field. |
| 1680 | `PARAMS` (`fmt 0x0004`, 1024 B at 1628) | `PARAMS + 52` | Last character of `title_id_1` at `PARAMS + 44` (9 bytes + NUL padding). |
| 1696 | `PARAMS` | `PARAMS + 68` | Last character of `title_id_2` at `PARAMS + 60` (9 bytes + NUL padding). |

The `PARAMS` blob contains, from offset 0: 4 flag bytes (`00 00 00 00` for profile/wraps slots,
`00 00 00 01` for sdmemory slots), a 32-byte value (`c61e651b…`, unchanged by the re-region),
4 bytes `05 f4 f2 60`, 4 bytes `01 00 00 00`, then the two 12-byte Title-ID slots at +44 and
+60. This matches public `reregion_write` implementations that patch `TITLE_ID`,
`PARAMS.title_id_1` and `PARAMS.title_id_2` (section 6, source 14). A plain byte sweep of the
SFO Title ID finds exactly these three occurrences.

### 7.4 What did not change

- **Account:** `ACCOUNT_ID` is identical in source and target and unchanged in all slots; no
  resign/account transfer happened.
- **Keystone:** all 7 slots share one identical 96-byte `sce_sys/keystone` (SHA-256
  `9c92b5e631fe2aa5…`); it is byte-identical between source and target. The re-region did not
  replace it. Newer GarlicTransfer documentation describes local ReRegion keystone replacement
  as optional and worker mode as requiring it; this sample is a working case where keeping the
  original keystone was sufficient.
- **Game data / metadata:** `memory.dat`, `DATA`, `INDEX`, `NAME`, `SAVEDATA_REVISION`,
  `SAVEDATA_BLOCKS`, `SYSTEM_BLOCKS`, `SAVEDATA_LIST_PARAM`, `FORMAT` (`ppr`), `CATEGORY` (`sd`),
  `SAVEDATA_DIRECTORY`, `MAINTITLE`, `SUBTITLE` and the 32-byte `PARAMS` value are unchanged.
  The sample keeps the same save directory names (`wraps`, `sce_sdmemory`, `PROFILEOPTIONS`,
  …); no per-game `SAVEDATA_DIRECTORY` rename was needed.
- **Backup slots:** `sdimg_sce_bu_wraps` and `sdimg_sce_bu_PROFILEOPTIONS` were patched exactly
  like their originals, so both copies stay consistent.

ZIP packaging differs (source: 36 stored entries, no directory entries, 1980 timestamps; target:
51 entries with 15 directory entries, mostly deflated, 2026-12-28 timestamps). That is only
archive metadata, not save content.

### 7.5 Interpretation

1. **The logical re-region step for this PS5 game is metadata-only:** all 3 SFO Title-ID slots
   plus the export metadata `chives.json.title_id`; the save data and keystone canvas are
   untouched. This is more specific than "edit param.sfo TITLE_ID": patching only the TITLE_ID
   field and leaving `PARAMS` or `chives.json` stale is incomplete.
2. **These are not sealed SaveGuard backups.** They are decrypted PFS exports with
   `chives.json`; the ZIPs contain no encrypted `sdimg_*` container. The user explicitly had to
   decrypt them. Re-importing requires a tool that rebuilds the PFS images from the decrypted
   files + `chives.json` geometry, re-encrypts them and installs them into the PS5 save store
   (Garlic SaveMgr / GarlicTransfer). That decrypt/mount/rebuild/encrypt layer is not in the
   sample and is not implemented by SaveGuard.
3. **Game compatibility is real but scoped:** the user reports this pair restored and worked on
   their PS5, so `PPSA01717 -> PPSA01716` is a user-confirmed working pair for this decrypted
   export, same account, on that console. Game version/patch, edition/DLC and firmware were not
   supplied, and success does not generalise to other games, other pairs or changed editions.
   SaveGuard still does not auto-set `confirmed` in `compat.sqlite`; the user can store this
   test result explicitly.
4. **Native sealed-backup re-region remains unsupported:** no sealed container decryption,
   PFS rebuild, re-encryption or save-database install is added. `check_reregion` continues to
   report `transfer_supported:false` / `encrypted_save_container` for SaveGuard's raw backups.
5. **`tools/reregion_sfo.py` now implements the verified decrypted-export patch:**
   - Fixed to parse real SFO layout (entry table at `0x14`; the first draft/test fixture wrongly
     assumed the table at the end of the file and failed on the real sample).
   - Patches all complete source Title-ID occurrences in each SFO (3 in the sample), validates
     `TITLE_ID`, preserves all offsets/lengths.
   - Patches exactly one `chives.json.title_id`, verifies it matches the SFO before patching and
     changes nothing else in the JSON.
   - Supports single decrypted slot folders, multi-slot decrypted export folders and ZIPs;
     renames the top-level `PPSA#####` folder/prefix to the target ID.
   - Validates same canonical game + same platform against the local game DB and writes only
     to a new output; source files are never modified.
   - Limits: no special per-game `SAVEDATA_DIRECTORY` renames, content rewrite, nested game
     metadata handling, keystone replacement, resign or encryption/installation; the sample
     needed none of those beyond the Title-ID bytes and `chives.json.title_id`.
   - Verified on the user's source ZIP: output archive contains 36 files, all 36 byte-identical
     to the supplied `PPSA01716.zip` content (0 mismatches), with patching/renaming as above.
