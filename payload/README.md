# PS5 SaveGuard Agent – On-Console Payload

`dist/ps5_saveguard_agent.elf` is the full SaveGuard service for PS5 (firmware 14.42): service, backup engine, game detection, configuration and HTTP/JSON RPC interface in a native ELF. No PC service, no PS5Upload.

## Construction

```powershell
python payload\build.py
```

Required:
- LLVM (`clang`, `ld.lld`) – Standard `C:\Program Files\LLVM\bin` (Windows) or `/usr/bin`, overwriteable with `LLVM_BIN`.
- ps5-payload-dev-SDK (`PS5_SDK`) with Objective `x86_64-sie-ps5`.
- `crt1.o` for firmware 14.42 (`PS5_CRT1`).

The build script uses the paths present in the development environment (`%TEMP%\opencode\opt\ps5-payload-sdk`, `%TEMP%\opencode\crt1442\crt1.o`) without any set variables. Only `libc`, `libkernel_sys`, `libSceLibcInternal`, `zlib` and `libm` are linked. The payload is about 1.2 MB large (of which ~3.9 MB source code of embedded title DB `src/sg_title_db.c` with 55 covers as JPEG) and unencrypted;
it is sent like any other homebrew payload via loader (Payload Manager/`elfldr`, port 9021). The title DB is generated with `python tools/gen_title_db.py <titles_map.json> <title_meta.json> <icons_jpg_dir>` (sources: andhrew title lists, prosperopaches covers, PS store/appmeta covers; only the 55 save-only titles of the target system).

## Start and accessibility

At start:
1. the payload increases its AuthID to `0x4800000000000006` (like other Homebrew payloads),
2. `/data/PS5SaveGuard/{backups,tmp,logs}`,
3. load/generated `config.json`, `state.json`, `agent_token.txt`,
4. restores an interrupted restore by Journal and empties `tmp/`,
5. starts the job worker and the activity watcher,
6. Listens to `0.0.0.0:8799`.

Kernel log prefix: `[SG]`. Log file: `/data/PS5SaveGuard/logs/saveguard.log` (JSONL, rotation at 2 MB).

## HTTP endpoints

| Method & Path | Auth | Purpose |
|---|---|---|
| `POST /rpc` | Loopback: no; LAN: Token | JSON-RPC 2.0, all SaveGuard functions (see `API.md`) |
| `GET /health` | yes | `{"ok":true,"service":"PS5 SaveGuard","version":"0.4.0","mode":"console",…}` |
| `GET /` | Loopback no / LAN Tokens | Short description |
| `GET /v1/icons/{title_id}` | Loopback no / LAN Tokens | `icon0.png` from `/user/appmeta/<title>/icon0.png` (`image/png`); cover JPEG embedded for Save-Only titles (`image/jpeg`); otherwise 404 |
| `POST /api/pair` | see below | Set `{"token":"…"}` |

### Tokens and pairing

- **Loopback (`127.0.0.1`)** is always allowed without tokens (GUI on the PS5 itself) and may call `/api/pair` at any time to set or change the token.
- **LAN clients** need `X-SaveGuard-Token: <token>` (or `Authorization: Bearer <token>`). As long as no token is set, the first LAN client can be used by `POST /api/pair` a token (16–64 characters) `A-Z a-z 0-9 _ -`) set (trust on first use). `/api/pair` with another token HTTP 409 `already_paired`.
- Without valid token: HTTP 401 with `E013 access_denied`; is not set yet and the call comes from the LAN: HTTP 403 with `E013` and `details.reason = "token_not_configured"`.
- The token is in `/data/PS5SaveGuard/agent_token.txt`. To reset the file delete (e.g. by file manager payload) and restart the payload.

## Data on the console

```text
/data/PS5SaveGuard/
├─ config.json            App settings (CONFIG.md), Hot Reload
├─ state.json             paused, next_job_seq, next_backup_seq
├─ agent_token.txt        LAN token (if set)
├─ activity.txt           Saved playtime counters
├─ logs/saveguard.log     JSONL event log (+ .1)
├─ backups/
│  └─ backup_000001/
│     ├─ meta.json        Metadata (BACKUP_FORMAT.md)
│     ├─ payload.zip      ZIP archive of the save (deflate)
│     └─ icon0.png        Game cover (if available)
├─ icons/                 (unused, covers come directly from /user/appmeta)
└─ tmp/                   Working folders (cleared at startup after journal recovery)
```

Mirror destinations ( `m2`, `usb`, `internal`):

```text
<mount>/PS5SaveGuard/<title_id>/<user_id>/<backup_id>.zip
<mount>/PS5SaveGuard/<title_id>/<user_id>/<backup_id>.json
```

Examples: `/mnt/ext1/PS5SaveGuard/PPSA29141/user_1b651ec6/backup_000001.zip`; M.2 = `/mnt/ext*` (preferably `/mnt/ext1`), USB = `/mnt/usb0…7`, internal = `/data/PS5SaveGuard/...` (repository itself).

## Game levels, archive and restoration

- **Listing**: `/user/home/<8hex>/savedata_prospero/*` (PS5) and `/user/home/<8hex>/savedata/*` (PS4); titles like `sce_backup*` are ignored. Size = sum of file sizes, mtime = latest file.
- **Archive**: ZIP (Deflate) with entries `<title_id>/<relative path>`, e.g. `PPSA29141/sdimg_Data` (8 MiB). ZIP comment `{"ps5saveguard":"save-backup","schema":1,…}`. SHA-256 is stored in `meta.checksum`. Classic ZIP without ZIP64 → Archive/entries must remain < 4 GiB (otherwise error `zip_too_large`).
- **Restoration**: only for the same profile and title; the archive is unpacked after `tmp/stage_*` (path check, no `..` entries), the current save is copied to `tmp/rollback_*`, a journal (`tmp/restore.journal`), the target directory is emptied and filled from the staging. If something fails, the rollback is executed immediately; after crash/power failure, the next payload start rolls from the
  Journals back. Archives created by PS5Upload (comment contains `"ps5upload"`), are prepared as there (naked top-level files get `sdimg_` prefix); `.bin` keys remain unchanged.
- **Boundaries**: No restore to another profile, no "Save made theirs", no mounting or editing of game saves, no PS2/Emulator special case, no PS5 console `sce_bu` update (as with PS5Upload, the old `sce_bu` copy of the console will remain until the next save).
- A game level that is currently running (Activity Watcher) is neither secured nor restored (E004), so there is no "snapshot during the game" – automatic backups happen after the end of the game.

## Games, Cover, Drives, Activity

- **Apps/Games**`/user/appmeta/*/param.json` is read with `sg_json_parse` (title ID, name from `localizedParameters.defaultLanguage` → `en-US` → `en-GB` → first language, bidi / format characters removed, `contentVersion`, `titleIdForSharing`, `conceptId`, `contentId`, `applicationCategoryType`/`contentBadgeType`); 60 s is cached. `is_game` is `applicationCategoryType == 0 && contentBadgeType != 2` (apps/media such as
  `PSUP00001`, `PPSA01651` YouTube are not games). Not included: Homebrew titles without `appmeta` entry. Additionally, Save-only titles are recorded from `/user/home`; name, `concept_id`, type and cover are then taken from embedded title DB `sg_title_db.c` (55 titles; e.g. `PPSA03142` = add-on → `is_game=false`).
- **Cover**: `/user/appmeta/<title>/icon0.png` (PNG) for installed titles; for Save-Only titles, `/v1/icons/<title>` returns the embedded 256×256 JPEG from the title DB. `get_games` reports `icon_available` accordingly. 404 if both are missing.
- **Display Names**: `get_backups`/`meta_api_json` replace `game_name` when serializing with `sg_display_name(title_id)` (title DB → Appmeta → saved name, Bidi-adjusted); old backups with incorrect names (RTL prefix/"?") appear correct.
- **Drives**: `statvfs` to `/data`, `/mnt/ext0…7`, `/mnt/usb0…7`; placeholder mounts (< 256 MiB) are marked as `is_placeholder` and not used as destination. `access(W_OK)` is unreliable on the PS5, therefore a real large mount is considered to be descriptable; real spelling errors are reported with mkdir/copy.
- **Change detection**: `sg_fingerprint` in `sg_saves.c` forms an SHA-256 over day `SGSAVE-FP-V2`, sorted relative paths, sizes and file contents of the save folder (not mtime-based).
- **Retention**: runs after each verified new backup except `backup_type: "pre_restore"`, so that the source to be recovered is not deleted during the restore.
- **Activity**: Thread polls all 2 s `sysctl(KERN_PROC_PROC)` + `sceKernelGetAppInfo(pid, &info)`; tracks with valid 9-digit ID (not `NPXS*`) are observed. "Played" is the title with the largest CPU time increase (≥ 2% of a core second) between two polls, or the only newly released title. A game paused in the background does not grow and is not selected. End of session → `game_exit`/`game_switch` →
  Automatic rules. Playing time = session wall clock time (max. 2 s resolution); a sleep/stall gap > 6 s is not counted as playing time.
- **Crash**: The Watcher cannot distinguish a game crash from a normal end; `backup_on_crash` is ineffective. A normal end triggers the `backup_on_game_exit` rule.

## Threads and resources

- HTTP Accept Loop + one Detached Thread per connection (512 KB Stack, 120 s Socket Timeout).
- Activity Watcher (2 s Poll), Job Worker (one process simultaneously), Main Thread (accept).
- Memory requirement in the test: approx. 7.5 MB RSS. During the game the payload does not write anything (only watcher-poll); write load only arises after the end of the game (secure) or during manual actions.

## Tested on PS5 (FW 14.42, 30.12.2026, version 0.2.1)

- Start, pairing, token protection, `/health`, `/v1/icons`, restart persistence.
- `get_version`, `get_status`, `get_games`, `get_storage_info` (M.2, USB, `/data`), `get_config`, `set_config` (incl. E008), Hot Reload (invalid/tolerant), `get_backups` (filter), `get_logs`, `get_progress`, `pause_service`, `resume_service`.
- Automatic with real start (ASTRO BOT, LEGO® Party!): `game_started`/`game_ended`, minimum play time, break, exclusion, automatic backup (`trigger: game_exit`), E004 in running game.
- Content Fingerprint (`change_detection: "save_content_sha256"`): LEGO Save change detected and automatically saved at identical mtime.
- `create_backup` manual (PS5 + PS4 `CUSA02854`), automatic, `pre_restore`, multi-profile; targets `m2`, `usb`, `local`, `internal`; USB deducted → fallback to M.2 (E001 → M.2) or E001 without fallback; USB hot plug.
- `verify_backup`, damaged/missing `payload.zip` (E005/E006), damaged USB mirror (E005 `mirror_checksum_mismatch`), `unverified` → Verify → `verified`.
- `restore_backup` (PS5 + PS4, CRC32/Hashes before/after identical; `pre_restore` no longer triggers retention), Journal rollback at start (prepared journal), retention (`max_versions`, week, month, protection).

**0.3.0/0.3.1 on PS5 (30.12.2026):** `import_backups` (automatic mirror import) implemented, batch backup over each `create_backup` call of the GUI (67 games → 73 backups, 0 errors; second test run with termination after 8 games → 10 new backups, zero errors), 100 backups all `verified`. Agent 0.3.1: `/health` 0.3.1, `get_games` 103 entries (48 installed, 55 save-only), 65 visible
Main game entries with `has_save`, 59 unique `concept_id`s; 3 non-games detected (`PSUP00001`, `PPSA03142`, `PPSA01651`); 65/65 visible titles with name and cover (63× `/v1/icons` PNG/JPEG, 55 of which are Save-Only covers; 2 previously missing titles `PPSA01721` GTA V and `PPSA03169` ELDEN RING added); old backup names without Didi/"?" ?" prefix (e.g. "Ratchet & Clank: Rift Apart"; "Avatar: Frontiers of PandoraTM").


**0.4.0 on PS5 (30.12.2026):** Version 0.4.0, new optional Config field `update_url` (standard `""`); `get_config`/`set_config` deliver/accept it (including hot reload); 112 backups all `verified` after GUI batch test (12 installed games). Backup format unchanged.

**Not tested for hardware:** E002/E009, real power failure, `trigger: game_switch` branch, restore to new profile, PS5Upload archive restore, `backup_on_crash`, auto backup with occupied worker, complete batch restore (destructive). See `../KNOWN_ISSUES.md` and `../LIVE_TEST_REPORT.md`.
