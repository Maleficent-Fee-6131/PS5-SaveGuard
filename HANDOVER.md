# Developer handover – PS5 SaveGuard Backend v0.3.1 (On-Console Payload)

> **Note (as at 30.12.2026, evening):** This transfer document describes the core of 0.2.1.
> In the meantime, **Agent 0.3.1** (mirror import `import_backups`, title DB with 55 save-only names/covers,
> appmeta-`defaultLanguage` + Bidi adjustment, `is_game`/`concept_id`, `game_name`-surscription in
> `get_backups`) and **GUI fixed3** (3-column virtuallist, batch progress + abort, backup location,
> Subtitles) and tested on PS5 – see `CHANGELOG.md` (0.3.1), `README_FIXES_v0.3.0.txt`,
> `LIVE_TEST_REPORT.md` Part 6–7, `API.md`, `KNOWN_ISSUES.md`.

State: **30.12.2026** · Backend version **0.3.1** · API version **1.0** · Configuration Schema **1** · Backup Schema **1**

**Abstract:** SaveGuard runs completely on PS5. The Payload `payload/dist/ps5_saveguard_agent.elf` includes service, backup engine, game detection, configuration and the JSON RPC interface. There are **no PC service** and **No PS5Upload Dependency** more. The GUI (your task) addresses the payload on the PS5 below `http://127.0.0.1:8799/rpc` (loopback without tokens; LAN with tokens). For GUI development without console
There is also the Python mock backend with the same interface (`python -m saveguard mock`, port 8731).

**Hardware test 30.12.2026 (PS5 FW 14.42, M.2 + USB):** The Payload 0.2.1 has been tested extensively on the console, including real start/end of game (ASTRO BOT, LEGO® Party!), automatic backup, minimum play time, pause/exclusion, content-based change detection, targets `m2`/`usb`/`local`/`internal`, fallback/E001 with subtracted USB, restore (PS5 + PS4, CRC32 identical, `pre_restore`), damaged/missing
Archives, damaged mirror, `unverified`, retention (`max_versions`, week, month, protection), hot reload, journal rollback and restart persistence. Two real bugs were found and fixed in 0.2.1 (details in Questions 2 and 3). Not tested for hardware: E002, E009, real power failure, `trigger: game_switch` branch,
Restore to new profile, PS5Upload archive restore, `backup_on_crash`; Loopback `127.0.0.1` was detected with GUI 0.1.1 on the PS5.

---

## 1. Which functions are implemented?

| Function | Status | Short description |
|---|---|---|
| `get_status()` | ready, tested on PS5 | Service status, pause, current session, active/last operation, backup counter; `mode: "console"`. |
| `get_version()` | ready, tested on PS5 | Backend 0.2.1, API 1.0, `backend_mode: "console"`, `runtime: "ps5-agent"`. |
| `get_capabilities()` | ready, tested on PS5 | Methods, features (`change_detection: "save_content_sha256"`), targets, states, types, cover info. |
| `get_config()` / `set_config()` | ready, tested on PS5 | `/data/PS5SaveGuard/config.json`; patch or complete; strict validation (E008); hot reload (also tested on hardware); atomares writing. |
| `get_games()` | ready, tested on PS5 | Apps from `/user/appmeta/*/param.json`+ Save-only titles, profiles, sizes, last backup, cover URLs, exclusion, `running`, play time. |
| `get_backups()` | ready, tested on PS5 | Filters (`title_id`, `user_id`, `integrity_status`, `protected`, `destination`, `backup_type`, `limit`, `offset`), latest first, including `payload_available`. |
| `get_storage_info()` | ready, tested on PS5 | Repository `/data/PS5SaveGuard`, Target `m2`/`usb`/`internal`/`local` with `statvfs` values, active target, fallback, occupancy per target, all volumes; USB hot plug detected without restart. |
| `create_backup()` | ready, tested on PS5 (manual PS5 + PS4, automatic, multi-profile) | Asynchronous process; one/multiple/all profiles; note; ZIP creation, SHA-256, ZIP depth test, mirroring + CRC32, fallback, retention. |
| `restore_backup()` | finished, tested on PS5 (PS5 + PS4, from M.2/USB) | Asynchronous; only verified, only same profile, not in running game; `pre_restore` backup first (without retention); Staging/Rollback/Journal; SHA-256 check. |
| `delete_backup()` | ready, tested on PS5 | Synchronous; protected → E013; deletes repository folder + mirror files; `warnings` in case of errors (Note: USB → ENOENT deducted, file remains orphaned). |
| `verify_backup()` | ready, tested on PS5 | Asynchronous; SHA-256, ZIP depth test (unpack + CRC32), mirror copy CRC32 (or `mirror_status: "none"` at `local`); updated status; retention after success. |
| `protect_backup()` | ready, tested on PS5 | Synchronous; Set/Remove extinguishing protection in `meta.json`. |
| `get_progress()` | ready, tested on PS5 | Single process/list; states `queued/running/verifying/completed/failed/cancelled`; percent, bytes (phase based estimated), phase, error, result. |
| `get_logs()` | ready, tested on PS5 | RAM ring (400) + JSONL `/data/PS5SaveGuard/logs/saveguard.log`; Filter `level`, `since`, `event`, `limit`. |
| `pause_service()` / `resume_service()` | ready, tested on PS5 | Persistent pause of the automatic; idempotent with `changed` flag; paused session is skipped with `auto_backup_skipped` (`reason: paused`). |
| Automatic backup after play end | ready, tested on PS5 | Process Watcher (2 s), Sessions, Game Time, Minimum Game Time, Rules, Exclusion, Changed Profiles; real game starts ASTRO BOT/LEGO® Party! tested. |
| Configuration Hot Reload | ready, tested on PS5 | Check every RPC request and before every watcher tick; invalid file retains last valid configuration; tolerant file takes over valid fields and ignores invalid/unknown ones. |
| Storage (retention) | ready, tested on PS5 | `max_versions`, week/month (prepared data), protection, never delete last verified backup, never delete unverified/damaged automatically; `pre_restore` does not trigger retention. |
| HTTP/Transport | ready, tested on PS5 | `POST /rpc`, `GET /health`, `GET /`, `GET /v1/icons/{title_id}`, `POST /api/pair`; loopback without tokens (proven on hardware with GUI 0.1.1: `POST /rpc` of `127.0.0.1` without token), LAN with tokens. |
| Mock backend (Python) | Finished, 92 tests | 10 games, 2 profiles, 17 demo backups, scenarios, icons; identical JSON RPC API. |
| Documentation + sample files | Finished | See question 11. |
| GUI | **Not implemented** | Developed separately. |

Not implemented (consciously): Live PC service, PS5Upload dependency, Restore to other profile, Mounting/Editing game levels, Snapshots during the game, Cancelling running operations, Push events, Importing existing PS5Up load backups, ZIP64 (> 4 GiB), CORS in payload, Translations of backend messages.

## 2. Which functions were actually tested on the PS5?

**Tested on 30.12.2026 on PS5 FW 14.42 with `ps5_saveguard_agent.elf` 0.2.1 (payload sent via payload loader; the payload ran independently, PC client running HTTP in the LAN with tokens). Detailed protocol: [LIVE_TEST_REPORT.md](LIVE_TEST_REPORT.md) part 2 (0.2.0) and part 3 (0.2.1).**

| Test | Result |
|---|---|
| Launch, `/health` | `{"ok":true,"service":"PS5 SaveGuard","version":"0.2.1","api_version":"1.0","mode":"console"}` |
| Pairing, Token Protection | `/api/pair` → ok; RPC without tokens → HTTP 401 `E013`; icon without token → 401; before pairing LAN-RPC → 403 `token_not_configured` |
| `get_version`, `get_status`, `get_capabilities` | `0.2.1`, `backend_mode: "console"`, `runtime: "ps5-agent"`, `change_detection: "save_content_sha256"` |
| `get_games`, `get_storage_info`, Filter | 99 entries (77 PS5, 22 PS4 save_only), 3 profiles; M.2 2 TB, USB 1 TB, `/data`; filters `protected`, `integrity_status`, `destination`, `backup_type`, `limit`/`offset` |
| `set_config` / E008 / Hot Reload | Patch + complete; invalid JSON external → old values + `config_reload_failed`; valid file with `minimum_playtime_minutes: 7`, `max_versions: 0`, unknown field → 7 taken over, `max_versions` left, warnings; revision starts after restart at 1 |
| `pause_service` / `resume_service` | paused → session 120 s ends, `auto_backup_skipped` (`reason: paused`), no backup |
| Exclusion list | `excluded_games: ["PPSA21567"]` → `excluded: true`, session 42 s ends, `auto_backup_skipped` (`reason: excluded`), no backup |
| **Automatic backup after real start** | ASTRO BOT: 84 s Session → `game_ended` → `auto_backup_queued` (`trigger: game_exit`) → `backup_000005` `automatic`, `verified`, Objective M.2. LEGO® Party!: Session 38 s → automatic backup `backup_000021`; Session 100 s → `backup_000022` |
| Minimum playing time | `minimum_playtime_minutes: 10`: ASTRO BOT 64 s → `playtime_below_minimum` (600 s necessary), no backup |
| E004 (game is running) | while ASTRO BOT ran: `restore_backup` synchronous E004 `game_running`; `create_backup` Job `failed` E004, no backup |
| **Content change detection** | LEGO Save changed after game session (CRC32 `3fc74e13` → `34c2884c`) at **identical mtime** (`1798575462`) and size → fingerprint different → automatic backup `backup_000022` created. (In 0.2.0 the mtime detection had a real change skipped → fixed.) |
| Manually `create_backup` | LEGO® Party! 8 MiB (`PPSA29141`), ASTRO BOT 20 MiB (`PPSA21567`), PS4 `CUSA02854` (3 MiB + 96 B `.bin`); ZIP read externally with Python `zipfile`, SHA-256 = `checksum`, mirror-`.json` = `meta.json` |
| `create_backup` Multi-profile | `PPSA01325` excluding `user_id` → `backup_000023` (`user_1b651ec6`) + `backup_000024` (`user_1b651ec7`), both verified |
| Objectives | `m2` (`/mnt/ext1`), `usb` (`/mnt/usb0`, 1 TB), `local` (no mirror, `verify` → `mirror_status: "none"`), `internal` (`/data/PS5SaveGuard/<title>/<user>/`) |
| USB + Fallback | USB turn: Target `usb` → Mirror to `/mnt/usb0/...`, read via PS5Upload (SHA-256 = `checksum`). USB down: `usb.available: false`, `reason: not_connected`, `/mnt/usb0` 2-MiB placeholders; Target `usb` + Fallback `m2` → Success on M.2, Log `destination_fallback` (`error_code: E001`); without fallback → Job `failed` E001 `destination_unavailable` in `checking_destination`, no entry. USB plugged on → immediately `available: true` without restart |
| `verify_backup` | SHA-256, ZIP depth test, mirror CRC32 → `checksum_ok/archive_ok/mirror_ok: true`; `local` → `mirror_ok: null`, `mirror_status: "none"` |
| Damaged `payload.zip` | 48-byte shell → `restore_backup` Job `failed` E005 `checksum_mismatch`, Status `corrupt`, **none** `pre_restore` backup, Save-CRC unchanged; `verify_backup` E005; then Restore synchronous E005 `backup_not_verified` |
| Missing `payload.zip` | `get_backups`: `integrity_status: "missing"`, `payload_available: false`; `verify_backup` Job `failed` E006; `restore_backup` synchronous E005; `delete_backup` `deleted: true`, M.2 mirror away |
| Damaged USB mirror | `verify_backup` Job `failed` E005 `mirror_checksum_mismatch` (`local_crc32: c1b617f4`, `remote_crc32: af2ffab0`), local backup remains `verified`, `mirror.verified: false` |
| `unverified` | `verify_integrity: false` → Backup `unverified` (`mirror.verified: false`), restore synchronous E005 `backup_not_verified`; `verify_backup` → `verified`; afterwards touched retention (see below) |
| **`restore_backup` PS5** | `backup_000006` USB and `backup_000018`/`backup_000016` M.2; `pre_restore` backup; Save-CRC `da99d411` before/after identical |
| **`restore_backup` PS4** | `backup_000025` (`CUSA02854`), `pre_restore` `backup_000026`; CRC32 `sdimg_STORM4.S` `ddf9193f`, `STORM4.S.bin` `b5b9529e` before/after identical |
| Restore if the target is missing | Target `usb`, USB deducted, fallback off: Restore Job `failed` E001 (`safety_backup_id: null`), Save-CRC unchanged. Fallback on: `pre_restore` to M.2, restore successful (after 0.2.1-fix; previously deleted retention the source) |
| **`pre_restore` + retention** | with `max_versions: 1`: Source `backup_000018` remains unchanged, `pre_restore` `backup_000019` created, no retention triggered, Restore `completed`, CRC32 unchanged |
| `protect_backup` / `delete_backup` | protected → Delete E013; after unscrew repository + M.2/USB files removed, `warnings: []` |
| Retention | `max_versions: 2` → `backup_000004` removed (M.2 files away); protected `backup_000005` survives further pruning round; week (prepared `created_at` 23.12.) → week-end backup `backup_000013` remains, `backup_000014` removed; month (20.11.) → `backup_000013` remains, `backup_000015` removed; `unverified` `backup_000012` remains untouched at first |
| Verify + Retention | old `unverified` backup `backup_000012` verified → immediately afterwards `retention_pruned` `removed: ["backup_000012"]` (outside `max_versions: 2`, not protected) |
| Journal rollback | `tmp/restore.journal` prepared + rollback folder; restart: `restore_recovery`/`restore_recovered`, destination folder contains only `old.txt` (`OLD_CONTENT_FROM_ROLLBACK`), `tmp/` empty |
| Restart persistence | Token, configuration, backups (`meta.json`), activity accounts remained; mirror metadata self-happed |
| Icon Endpoint | `/v1/icons/PPSA29141` → 200 `image/png` 430.446 B; without tokens 401; `PPSA00000` → 404 `icon_not_found` |
| Errors | E003, E004, E005, E006, E007, E008, E011 (second operation during backup), E013, E014, `-32601`, `-32602` |

**Found and fixed in 0.2.1:**

1. **mtime/size fingerprint** missed a real save change at LEGO® Party! (content changed, mtime not). Now content SHA-256 over the save folder; checked against hardware with identical mtime.
2. **`pre_restore` triggered retention** and could delete the backup to be restored at `max_versions: 1` → Restore `failed` E006. Now `pre_restore` does not trigger retention.

**Not tested on PS5 (expressly):**

- E002 (full disk), E009 (dispatch removed during writing).
- Real power failure/fall during backup/recovery (journal rollback only with prepared journal).
- `trigger: game_switch`: Game A was finished before the start of Game B; Watcher saw a gap → A was secured with `trigger: game_exit` (functionally correct), switch branch itself not observed.
- Restore to a profile without any existing game status (new folder); PS5Upload archive restore; auto backup with occupied worker (`auto_backup_skipped_busy`); `backup_on_crash`. Loopback of `127.0.0.1` was detected with GUI 0.1.1 on the PS5.

## 3. What functions are still experimental?

| Function | Status | Why |
|---|---|---|
| `backup_on_crash` | **ineffective / experimental** | Watcher only recognizes "Title played" vs. "no title"; crash looks like normal end → triggers `backup_on_game_exit`. `get_capabilities` marks it as `"experimental"`. |
| `trigger: game_switch` | implemented, not observed on hardware | On the PS5 there was an empty poll gap between ending A and starting B (> 2 s), hence `game_exit`. The branch only reaches between two polls when the title is changed. |
| Restore to new profile/folder without existing save | implemented, untested on hardware | Folder is created by `mkdir -p`; whether the PS5 registers it as a save is open. |
| Journal rollback after real power failure | implemented, tested only with prepared journal | Process confirmed when starting hardware; a real power failure was not provoked. |
| PS5Upload Archive Restore | implemented (commentary rule), untested on hardware | Only your own SaveGuard archives restored on hardware. |
| Auto-Backup with occupied worker | implemented, not triggered on hardware | Skipped and logged (`auto_backup_skipped_busy`), not lined up. |
| Very large playing levels (≥ 4 GiB) | Not supported | Classic ZIP without ZIP64 → `zip_too_large`. |
| Delete USB mirror when target is withdrawn | Border case | `unlink` delivers `ENOENT`; file remains orphaned on the USB stick (observed on hardware, manually removed after plugging in). No warning at `delete_backup`. |

## 4. How does the GUI communicate with the backend?

- **Transport:** HTTP/1.1, JSON-RPC 2.0, one call per `POST /rpc`.
  - **Payload on PS5:** `http://127.0.0.1:8799/rpc` (GUI on the same PS5; loopback without tokens).
  - **Payload in the LAN:** `http://<PS5-IP>:8799/rpc` + Header `X-SaveGuard-Token: <token>` (or
    `Authorization: Bearer <token>`). Set tokens per `POST /api/pair {"token":"…"}` (loopback anytime; LAN
    only, as long as there is no token).
  - **Mock:** `http://127.0.0.1:8731/rpc`.
- **Request:** `{"jsonrpc":"2.0","id":1,"method":"get_status","params":{}}`
- **Success:** `{"jsonrpc":"2.0","id":1,"result":{…}}`
- **Technical error:** `{"jsonrpc":"2.0","id":1,"error":{"code":"E004","message":"Game still running","message_key":"game_running","details":{…}}}` (HTTP 200; Token error 401/403; Mock `service_unreachable` 503).
- **Log error:** Numerical codes `-32700` (HTTP 400), `-32600`, `-32601`, `-32602`.
- **Other endpoints:** `GET /health` (without tokens), `GET /` (short description), `GET /v1/icons/{title_id}` (PNG), `POST /api/pair` (console mode only).
- **No push events:** The GUI polls `get_progress` (during operations), `get_status`, `get_logs`.
- **CORS:** The payload does not set CORS headers (native GUI on the PS5 intended); the mock can be opened via `--cors-origin` for browser development.
- Full specification: [API.md](API.md).

## 5. Which data formats are used?

| Date | Format | Where |
|---|---|---|
| RPC messages | JSON (UTF-8), JSON-RPC 2.0 | HTTP `/rpc` |
| Configuration | JSON object, `config_version: 1` | `/data/PS5SaveGuard/config.json` (mock: `<data-dir>/config.json`) |
| Duration | JSON `{schema_version, paused, next_job_seq, next_backup_seq}` | `/data/PS5SaveGuard/state.json` |
| Backup meta data | JSON, `schema_version: 1` | `backups/<id>/meta.json` + Mirror-`<id>.json` |
| Backup Archive | ZIP (deflate, classic < 4 GiB), entries `<title_id>/<path>` | `backups/<id>/payload.zip` + Mirror-`<id>.zip` |
| Cover | PNG (`icon0.png`) | `/user/appmeta/<title>/icon0.png`, copy in `backups/<id>/icon0.png`, `/v1/icons/<title>` |
| Game Time Accounts | Lines `TITEL seconds launches last_launch_ts` | `/data/PS5SaveGuard/activity.txt` |
| Protocol | JSON Lines + RAM Ring | `/data/PS5SaveGuard/logs/saveguard.log`, `get_logs` |
| Tokens | Text (16–64 characters) | `/data/PS5SaveGuard/agent_token.txt` |
| Journal (Restore) | 2 lines of text: target path, rollback folder | `/data/PS5SaveGuard/tmp/restore.journal` |
| Example Files | JSON | `config.example.json`, `games.example.json`, `backups.example.json`, `status.example.json` |

Time stamp: UTC `YYYY-MM-DDTHH:MM:SSZ`; sizes in bytes; profile identifier `user_` + 8 Hex digits. `source_fingerprint` (since 0.2.1): `sha256:` + 32 Hex of a SHA-256 over day `SGSAVE-FP-V2` + sorted relative paths, sizes and file contents of the save folder.

## 6. How are settings saved?

- On the PS5 in **`/data/PS5SaveGuard/config.json`** (UTF-8-JSON, same fields as `config.example.json`) Mock: `<data-dir>/config.json` (Standard) `<Temp>/ps5-saveguard-mock/config.json`).
- Atomar: temporary file in the same folder, `fsync`, `rename` – no half-written JSON.
- **Letter of `set_config`** (Patch or complete). Strict: unknown fields or invalid values → `E008` with `details.errors = [{field, reason, message}]`, nothing is taken over/written.
- **Hot Reload:** The file is checked for mtime/size for each RPC request and before each watcher tick (2 s). Invalid JSON file → last valid configuration remains active (`config_reload_failed`); individual invalid fields retain the previous value (`config_value_ignored`); missing fields → default value; unknown fields are ignored and reported. Tested for hardware with invalid JSON and tolerant file.
- Break state and ID counters are in `state.json` (not in the GUI configuration). LAN token is in `agent_token.txt`; port (`8799`) and data directory (`/data/PS5SaveGuard`) are wired in the payload.
- `get_config.revision` increases with every successful change, but starts again at `1` after each payload restart (no persistent counter).
- For Python mock, host/port/token/CORS are CLI options (see CONFIG.md); this is only for development.

## 7. How are backups listed?

- `get_backups` with optional filters: `title_id` (Save Title ID allowed as alias), `user_id`, `integrity_status`, `protected`, `destination`, `backup_type`, `limit` (1–1000, Standard 200), `offset`.
- Result: `{backups, total, offset, limit}`, latest first (`created_at`, then `backup_id` descending).
- Each entry = `meta.json`-Fields + `payload_available`; missing `payload.zip`, the `integrity_status` effective `"missing"` Required fields: `schema_version`, `backup_id`, `title_id`, `game_name`, `platform`, `user_id`, `game_version`, `created_at`, `session_minutes`, `size_bytes`, `destination`, `backup_type`, `protected`, `compressed`, `integrity_status`, `checksum`, `icon`. In addition: `save_title_id`,
  `size_uncompressed_bytes`, `archive_entries`, `source_fingerprint`, `trigger`, `note`, `mirror` (`{destination, mount, path, metadata_path, crc32, verified}`), `last_verified_at`, `restored_at`, `restored_count`, `created_by`, `payload_available`.
- `get_games` delivers `last_backup_id`, `last_backup_at`, `last_backup_integrity`, `backup_count` per game and profile.
- The list contains all backups from `/data/PS5SaveGuard/backups/` (loaded from `meta.json` when starting up). PS5Upload own backups are not displayed/imported.

## 8. How are progress information retrieved?

1. Call `create_backup`, `restore_backup` or `verify_backup` → immediately `operation_id` (Job `queued`).
2. `get_progress {"operation_id": "job_000001"}` pollen (approx. 300–500 ms), up to `state` terminal is (`completed`, `failed`, `cancelled`).
3. `result.operation` contains:

```json
{
  "operation_id": "job_000001", "operation": "backup", "state": "running",
  "progress_percent": 64, "processed_bytes": 33554432, "total_bytes": 52428800,
  "game_name": "LEGO® Party!", "error_code": null, "error": null,
  "title_id": "PPSA29141", "backup_id": null, "user_id": null,
  "stage": "mirror_uploading", "message_key": "mirror_uploading", "message": null,
  "created_at": "…", "started_at": "…", "finished_at": null, "updated_at": "…", "result": null
}
```

- States: `queued`, `running`, `verifying`, `completed`, `failed`, `cancelled`. `verifying`/`cancelled` are not set in 0.2.1; test phases appear as `running` with `stage` (`verifying_local`, `hashing`, `checking_archive`, `verifying_mirror`, `mirror_verifying`, ...). **Phase-based** (not byte-accurate); in the mock byte-exact.
- `error_code` only at `failed`, with `error` as a complete error object.
- `result` at `completed`: Backup `{backup_ids, backups:[{backup_id,user_id,title_id}], skipped[]}`; Restore `{backup_id,title_id,user_id,save_path,restored:true,safety_backup_id}`; Verify `{backup_id,checksum_ok,archive_ok,mirror_ok,mirror_status,integrity_status,warnings}`.
- `get_progress` without `operation_id`: `{operation: active operation|null, operations: [last], active_operation_id}`.
- Operations only in RAM (max. 128, history); after restart old IDs unknown → `E014`. A second simultaneous operation → `E011`.

## 9. What are the technical restrictions?

**Platform / Operation**

- Unsigned Homebrew-ELF for **FW 14.42** in the jailbreak context (payload loader required; resend after console restart). No Sony support; other firmwares untested.
- Increases the AuthID to `0x4800000000000006` to read/write `/user/home`, `/user/appmeta`, `/data`.
- Port `8799` fixed; no TLS (LAN only with tokens in trusted network); no CORS; token pairing via TOFU (first LAN client may set as long as no token is available; loopback may change at any time; reset only by deleting `agent_token.txt`).
- Just one operation at a time; no queue; no abort; no push events.
- `config.revision` starts at 1.

**Game levels**

- Secures the **raw, account-based Save images** (`sdimg_*` + `.bin` keys) of the profile; no decryption, no editing, no mounting. Restore only for the same profile (E007) and the same title.
- No snapshot during the game (E004 when backing up/restore when the title is running according to Watcher).
- `sce_bu_*` files of the console are backed up/restored; the console may retain its old `sce_bu` copy until the next save in the game.
- ZIP without ZIP64: Archive/Entries < 4 GiB (`zip_too_large`). No empty directories in the archive.
- Newly created game status folders (profile without existing game status) are untested on hardware.
- `pre_restore` backup needs an available target (E001/E002) or fallback.
- `pre_restore` does not trigger retention; the group can be above `max_versions` until the next normal retention. The `pre_restore` backup then counts.
- After verifying an old `unverified` backup, it can remove it immediately by the retention that is then running if it is outside `max_versions` and is not protected.
- If a backup is deleted/prunted while your USB target is deducted, the mirror file remains orphaned on the USB disk (`ENOENT`).

**Automatic**

- Polling all 2 s; session limits ±2 s. Playing time = wall clock time; no console play time source.
- `backup_on_crash` ineffective; Watcher selects played titles about CPU Delta/newly released process.
- `trigger: game_switch` on hardware not observed (gap between games → `game_exit`).
- Change detection (0.2.1) = Content SHA-256 over the save folder; costs additional reading of Save files. Old 0.2.0 fingerprints do not match once → an additional backup per game/profile after the update. Manual and `pre_restore` backups ignore detection.
- `compression: false` ineffective; `verify_integrity: false` → `unverified`, no retention to Verify.
- `session_minutes = (seconds+30)/60`; profiles are only distinguished over `user_xxxxxxxx` (no display names).

**Game list/cover**

- Apps only from `/user/appmeta` (Homebrew without appmeta missing; PS4-Saves appeared on the test system as `save_only` with name "Game CUSA..."); 60 s cache; cover only `icon0.png` (PNG); no online cover. `firmware` in `get_status.console` is `null`.

**Progress/Logs**

- Phase-based, not byte-accurate; `verifying`/`cancelled` not active; RAM history 128 operations; log ring 400 entries, file rotated at 2 MB; `language`/`notifications` without back-end effect.

All details: [KNOWN_ISSUES.md](KNOWN_ISSUES.md).

## 10. What development environment is required for the GUI?

- **For the GUI itself:** Only one HTTP/JSON client. The PS5 can be reached with the payload under `http://127.0.0.1:8799` (loopback without tokens). The GUI must run on the PS5 as a Homebrew application; for this, a PS5-enabled GUI SDK/Engine is required. **In this development environment, no PS5 GUI SDK and no PS5 graphics library were available**; which graphic libraries/engines (e.g.SDL/OpenGL/Godot/Unity) on FW 14.42
  The jailbreak context actually works, has not been checked and cannot be confirmed here. Controller inputs are a matter of the GUI (the payload has no gamepad endpoints).
- **For GUI development without PS5:** Python **3.11 or new** for the mock backend (standard library only, no packages); mock-start `python -m saveguard mock --port 8731`. Alternatively, develop against the real payload on the PS5.
- **For a PC client in the LAN:** any language with HTTP (token required), e.g.Python/Node/C#; no backend installation on the PC required.
- **For the Payload Build (only if you change it):** LLVM/clang + ld.lld and ps5-payload-dev-SDK with `crt1.o` for FW 14.42 (see BUILD.md) – not necessary for GUI development.

## 11. Which files must be integrated into the GUI project?

**For GUI development / connection:**

| File | Why |
|---|---|
| `API.md` | Complete interface (methods, types, errors, examples, console/mock mode, pairing). |
| `ERROR_CODES.md` | Error codes, `message_key`s, HTTP/JSON RPC errors. |
| `GUI_INTEGRATION.md` | Procedures, start process, mock scenarios, cover, checklist. |
| `CONFIG.md` | All settings for the settings screen. |
| `BACKUP_FORMAT.md` | Meaning of the backup fields for list/detail view. |
| `config.example.json` | Reference configuration (identical to `get_config`). |
| `games.example.json` | Example answer `get_games` (detail). |
| `backups.example.json` | Example answer `get_backups` (detail). |
| `status.example.json` | Example `get_status`. |

**To run the mock backend** (for development without PS5): the directory `saveguard/` and Python 3.11+.

**For live operation on PS5:** `payload/dist/ps5_saveguard_agent.elf` (send by payload loader). Payload sources under `payload/src/` are only intended to be read/changed; the GUI does not have to include them.

**Not necessary for the GUI:** `tests/`, `tools/`, `live-test-data/`, the old PS5Upload adapter, PS5Up load itself.

## 12. How can the GUI be tested independently of the backend?

**A) Against the mock backend (without PS5):**

```powershell
cd ps5-saveguard
python -m saveguard mock --port 8731
```

- Identical JSON RPC interface such as the Payload (`backend_mode: "mock"` instead of `"console"`).
- 10 games, 2 profiles, 17 backups (automatic, manual, `pre_restore`, protected, local, damaged), PNG cover, M.2/USB/internal memory.
- Scenarios above `mock.set_scenario` (details in GUI_INTEGRATION.md, section 8): Remove USB/M.2, memory full, backup/restore fail, service unattainable, running game with playtime, game change, automatic backup, slow progress.
- Examples:
  ```powershell
  $u = "http://127.0.0.1:8731/rpc"
  python -m saveguard call mock.set_scenario '{"running_title_id":"PPSA91001","playtime_seconds":700}' --url $u
  python -m saveguard call create_backup '{"title_id":"PPSA91001"}' --url $u
  python -m saveguard call mock.set_scenario '{"restore_fails":true,"restore_fail_code":"E005"}' --url $u
  python -m saveguard call mock.set_scenario '{"service_unreachable":true}' --url $u
  ```
- "Backend not accessible": Stop mocking process (connection fails) or `service_unreachable: true` (HTTP 503, E010).

**B) Against the real payload on the PS5** (recommended before completion): URL `http://127.0.0.1:8799/rpc` (on PS5) or LAN with token; first reading functions, then manual backup/verify/restore at an uncritical save.

**C) Backend tests (Python mock/HTTP/retention/monitor):**

```powershell
python -m unittest discover -s tests -t .
```

**D) Later change Mock → Payload:** Only change the URL (`8731` → `8799`) and note `backend_mode`; `get_capabilities.methods` does not contain `mock.*` in console mode. `change_detection` is in payload `"save_content_sha256"` (mock may differ; GUI should only handle the value informatively).

---

## Annex A: Test matrix (as at 30.12.2026)

| Sector | Tests | Result |
|---|---|---|
| Configuration (Python) | `tests/test_config.py` | passed |
| Storage logic (python) | `tests/test_retention.py` | passed |
| Backup Engine vs. Mock (Python) | `tests/test_engine_mock.py` | passed |
| Monitor/Automatics against mock (Python) | `tests/test_monitor.py` | passed |
| HTTP/JSON-RPC/Auth/CORS/Icons Mock (Python) | `tests/test_rpc_http.py` | passed |
| Adapter Alttool (Python) | `tests/test_adapters.py` | passed (1 optional live test skipped) |
| Total run `python -m unittest discover -s tests -t .` | 92 Tests | **OK (stripped=1)** |
| Payload Build `python payload\build.py` | C modules → ELF | successful (374,352 bytes, 0.2.1) |
| **Payload 0.2.0 on PS5** (base) | Start, Auth, reading API, manual backup/Verify/Restore, Protect/Delete, Config, pause, icons, restart | **passed** – LIVE_TEST_REPORT Part 2 |
| **Payload 0.2.1 on PS5** (Thorough test) | Automatic with real start, goals, USB fallback/E001, PS4/Multi profile, failure cases, retention, hot reload, journal rollback | **passed** – LIVE_TEST_REPORT Part 3 |
| Payload: E002, E009, real power failure, `game_switch` branch, new profile, PS5Upload archive | - | **Open** (not tested for hardware; loopback with GUI 0.1.1 on PS5 detected) |

## Appendix B: Open points for the next hardware tests

1.
2.  `failed` E009, no commit, stanchion adjusted.
3.  `restore_recovery` at launch.
4.
5. `auto_backup_skipped_busy`; Game changes directly in a row.
6.  `127.0.0.1` with GUI 0.1.1 on PS5 (30.12.2026); GUI live test see `LIVE_TEST_REPORT.md`.

## Appendix C: Files in this project

```text
README.md · BUILD.md · API.md · ARCHITECTURE.md · CONFIG.md · ERROR_CODES.md
BACKUP_FORMAT.md · GUI_INTEGRATION.md · CHANGELOG.md · KNOWN_ISSUES.md · HANDOVER.md
LIVE_TEST_REPORT.md · config.example.json · games.example.json · backups.example.json · status.example.json
LICENSE · pyproject.toml
payload/ (src/*.c, src/*.h, build.py, README.md, dist/ps5_saveguard_agent.elf)
saveguard/ (Python-Mock + altes PS5Upload-Werkzeug) · tests/ · tools/verify_examples.py
live-test-data/ (legacy 0.1.0 PC test repository, safe to remove)
```
