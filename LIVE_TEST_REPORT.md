# Live tests on PS5 – 30.12.2026

## Factory reset and M.2 data retention

I tested this myself by resetting my PS5 to factory settings. All the data on my M.2 SSD stayed intact. A separate test simulated loss of the local repository and verified automatic backup import.

This document contains three parts:

- **Part 1:** First write tests of the then PC service (0.1.0) via PS5Upload – manual backup + `verify_backup` (historical).
- **Part 2:** Tests of the new **On-console payloads 0.2.0** (no PC service, no PS5Upload): Start, Auth, reading API, `create_backup`, `verify_backup`, `restore_backup`, `protect_backup`, `delete_backup`, `set_config`, pause/resum, icons, restart persistence.
- **Part 3:** Detailed hardware test **0.2.1**: Automatic with real start/end of game, targets + USB fallback, PS4 and multi-profile backups, failure/damaged backups, retention, hot reload, journal rollback; found and fixed errors.

> Note for replacement: The on-console payload has the M.2 mirror file (with its own `backup_000001`)
> `/mnt/ext1/PS5SaveGuard/PPSA29141/user_1b651ec6/backup_000001.*` had been overwritten by Part 1.
> The PC copy from Part 1 is unchanged in `live-test-data/`. For operation only the payload is still available
> The

---

## Part 1 – PC service 0.1.0 via PS5Upload (historical)

Controlled first write test of the SaveGuard live adapter on real hardware, after explicit user release. **a manual backup and then `verify_backup`**.

## Environment

| Point | Value |
|---|---|
| Console | PS5 standard, firmware **14.42** (`r231233/releases/14.42`), address `192.168.178.25` |
| PS5Upload Engine | **14.0.15**, `http://127.0.0.1:19113` |
| PS5Upload Backup Folder | `C:\Users\Daniel\PS5Upload\save-backups` (`enabled: false`, `keep: 5`, `console_drive: ""` – not modified by SaveGuard) |
| SaveGuard | Live mode, Data-Dir `ps5-saveguard/live-test-data` |
| Title tested | `PPSA29141` – LEGO® Party! (PS5, installed, image-backed), Save Title ID `PPSA29141` |
| Profile | `user_1b651ec6` (PS5 user ID 459611846) |
| Game Level | 8,388,608 bytes according to console list, `/user/home/1b651ec6/savedata_prospero/PPSA29141` |
| Console status before test | no running game (`current_title: ""`) |
| Objective | Standard `m2` → `/mnt/ext1` (2-TB-M.2, free ~129 GB) |

## Process and outcome

1. **`create_backup {"title_id":"PPSA29141","user_id":"user_1b651ec6","note":"Live-Smoke-Test 2026-12-30: manual backup + Verify"}`**
   - Process `job_000001`, `operation: "backup"` → `completed`, progress 100%.
   - Phases visible in progress: `preparing` (2 %) → `archive_creating` (10.1%) → `verifying_local`
     (60 % / 65,7 %) → `mirror_uploading` (70,2 % / 87,9 %) → `finalizing` (94,2 %) → `completed` (100 %).
   - Result: `backup_ids: ["backup_000001"]`.
2. **`get_backups {"title_id":"PPSA29141"}`**
   - `backup_id: backup_000001`, `title_id: PPSA29141`, `game_name: LEGO® Party!`, `platform: PS5`,
     `user_id: user_1b651ec6`, `game_version: "unknown"` (PS5Upload did not deliver a version),
     `created_at: 2026-12-30T09:45:18Z`, `session_minutes: 0`, `size_bytes: 8261642`,
     `destination: m2`, `backup_type: manual`, `protected: false`, `compressed: true`,
     `integrity_status: verified`, `icon: icon0.jpg`.
   - `checksum` (SHA-256): `41d99e0b5d6cb09570a9e3fd6de303ae2690496693d3a60ca603daffa272d61b`
   - `mirror`: `{destination: m2, mount: /mnt/ext1, path: /mnt/ext1/PS5SaveGuard/PPSA29141/user_1b651ec6/backup_000001.zip, metadata_path: …/backup_000001.json, crc32: 21f15ad7, verified: true}`.
3. **`verify_backup {"backup_id":"backup_000001"}`**
   - Process `job_000002`, `operation: "verify"` → `completed`.
   - Result: `checksum_ok: true`, `archive_ok: true`, `mirror_ok: true`, `mirror_status: "verified"`,
     `integrity_status: "verified"`, `warnings: []`.

## Files and counterchecks

| Place | Content / Examination |
|---|---|
| `live-test-data/backups/backup_000001/` | `payload.zip` 8,261,642 bytes, `meta.json` 1,189 bytes, `icon0.jpg` 35,073 bytes |
| `payload.zip` SHA-256 | `41d99e0b…a272d61b` – identical with `checksum` in `meta.json` |
| `payload.zip` CRC32 | `21f15ad7` |
| PS5Upload Archive | `C:\Users\Daniel\PS5Upload\save-backups\PPSA29141\PS5-2C9E00B1984E\PPSA29141_user1b651ec6_2026-12-30_094514.zip`, 8,261,642 bytes; **Byte-identical** with SaveGuards `payload.zip` (same SHA-256). PS5Uploads own backup is still in its folder. |
| Console `/mnt/ext1/PS5SaveGuard/PPSA29141/user_1b651ec6/backup_000001.zip` | available (`fs/stat`), CRC32 on the console: `21f15ad7` – identical to local archive |
| Console `…/backup_000001.json` | Available (`fs/stat`) |
| `get_storage_info` | `active_destination: m2`, M.2 available, local repository 1 backup / 8,261,642 bytes; M.2 free 129,158,545,408 bytes |
| Log | `backup_completed` and `verify_completed` (without warnings/errors); `live-test-data/logs/saveguard.log` |

## What this test proves

- PS5Upload Engine 14.0.15 accepts SaveGuards `POST /api/save-backup/now` for a real PS5 save and delivers a valid archive; the response expected by SaveGuard `{ok, file}` and the storage in the PS5Uplad backup folder have been confirmed.
- The PS5Upload helper allows you to create `/mnt/ext1/PS5SaveGuard/...` per `fs/mkdir` and upload per `/api/transfer/file`; SaveGuard follows the upload job up to `done`.
- `/api/ps5/fs/hash` with `algo: "crc32"` delivers the same CRC32 as locally; `/api/ps5/fs/stat` confirms both mirror files.
- ZIP depth check, SHA-256, CRC32 mirror check and icon call (`app-icon`, here JPEG → `icon0.jpg`) work with real data.
- `verify_backup` on hardware: local SHA-256 and ZIP testing plus console hash successful.

## What was open after Part 1 (0.1.0) (covered by Part 2/3, historical)

- **`restore_backup`** (real writeback of a save, including `pre_restore` backup and PS5Upload `restore-file`).
- **`delete_backup`** on the console (`fs/delete` for mirrored files; deletion of local backups).
- **Automatic procedure on hardware**: Start of the game → Monitor → End of the game > automatic backup (reading activity call only and logic tested with mock/fake adapter).
- **Fallback to USB** to hardware (no USB was connected), fault cases like E002/E009 to hardware.
- **HTTP transport in live operation** (The test called the service directly over `SaveGuardService.handle_request`; the HTTP transport itself is tested with the mock, and `serve` was tested live only reading over `/health` and `get_status`).
- **Repeated or large backups** (only an 8MB save, once).

## Instructions for cleaning up

The test intentionally didn't delete anything:

- Local test repository: `ps5-saveguard/live-test-data/` (can be deleted; contains a valid backup).
- PS5Upload backup folder: new entry `PPSA29141/PS5-2C9E00B1984E/PPSA29141_user1b651ec6_2026-12-30_094514.zip` (PS5Uploads own backup folder; SaveGuard never deletes anything there).
- Console: `/mnt/ext1/PS5SaveGuard/PPSA29141/user_1b651ec6/backup_000001.zip` and `.json` (approx. 8.3 MB).

To remove the console copy later use `delete_backup` via the GUI/API (soon tested) or delete the files via PS5Upload file management. PS5Uplad manages its own backup PS5Up load itself.

---

## Part 2 – On-console payload 0.2.0 (no PC service, no PS5Upload)

Environment: PS5 FW 14.42, `payload/dist/ps5_saveguard_agent.elf` (374,280 bytes) sent via `elfldr`; the payload ran independently on the console and listened to `0.0.0.0:8799`. An HTTP client was used as a Python script on the PC (LAN, token). PS5Upload was not called by the payload; it was used only as a payload loader and for external counterreading of the M.2 file.

### Process and results

| Step | Result |
|---|---|
| Payload start | `/health` → 200 `{"ok":true,"service":"PS5 SaveGuard","version":"0.2.0","mode":"console",…}`; process `payload.elf` ~7 MB RSS |
| Pairing LAN | `POST /api/pair {"token":"<32 hex>"}` → 200 `{"ok":true,"paired":true}` |
| RPC without tokens | HTTP 401, `E013 access_denied` (`reason: unauthorized`) |
| Icon without tokens | HTTP 401 |
| `get_version` | `backend_version 0.2.0`, `backend_mode "console"`, `runtime "ps5-agent"`, `python null` |
| `get_status` | `mode "console"`, `data_dir "/data/PS5SaveGuard"`, `adapter "saveguard-agent"`; after restart 2 backups, `verified 2` |
| `get_games` | 99 entries; 3 profiles (`user_1b651ec6`, `user_1b651ec7`, `user_1b651ec8`); `PPSA29141` LEGO® Party! with 8,388,608 bytes save; ELDEN RING and GTA V with different Save title ID correctly assigned; `current_title_id null` |
| `get_storage_info` | `active_destination "m2"`; `/mnt/ext1` 2,000.376.692,736 bytes, free ~129.1 GB; `/data` 671.220.957,184 bytes; `/mnt/ext0`, `/mnt/usb0…7` as 2-MiB placeholder |
| `set_config` | Patch `minimum_playtime_minutes: 12, max_versions: 3` → Revision 2, saved; invalid patch (`bogus`, `max_versions: 0`) → E008 with 2 errors; reset to 10/5 |
| `pause_service` / `resume_service` | `paused true/false`, `changed true`, Log `service_paused`/`service_resumed` |
| Unknown `get_progress` | E014 `operation_not_found` |
| Unknown method / parameter | `-32601` / `-32602` |
| **`create_backup`** (`PPSA29141`, `user_1b651ec6`, note "Agent Live Test 2026-12-30") | `job_000001` completed; phases `checking_destination` → `archive_creating` → (verified) → `finalizing`; `backup_000001`: 8.261,580 bytes, SHA-256 `1afe219eacbb05d562d743c576cbe9bf360af542107577be6c22410b68db4da9`, `destination m2`, `integrity_status verified`, `icon icon0.png`, `game_version 01.000.000`, CRC32 `65f342f2`; mirrors `…/PS5SaveGuard/PPSA29141/user_1b651ec6/backup_000001.zip` + `.json` |
| ZIP Countertest (PC) | M.2-ZIP read by PS5Upload: 8,261,580 bytes, SHA-256 = `checksum`; Python `zipfile`: `PPSA29141/sdimg_Data` 8,388,608 bytes, `testzip()` ok, comment `{"ps5saveguard":"save-backup","schema":1,"title_id":"PPSA29141","user":"1b651ec6"}`; mirror-`.json` = `meta.json` |
| **`verify_backup`** (`backup_000001`) | `job_000002` completed: `checksum_ok true`, `archive_ok true`, `mirror_ok true`, `mirror_status "verified"`, `warnings []` |
| **`restore_backup`** (`backup_000001`) | `job_000003` completed: `safety_backup_id backup_000002` (`pre_restore`, verified), `restored true`, `save_path /user/home/1b651ec6/savedata_prospero/PPSA29141`; `restored_count 1`; CRC32 of the Save image on the console (`sdimg_Data`) after restoration `da99d411` = CRC32 image from the archive |
| **`protect_backup` / `delete_backup`** | `backup_000002` protected → Delete E013 `backup_protected`; protection removed → `delete_backup` `deleted true`, `warnings []`; repository folder and M.2 files removed |
| Restart of the payload | Token, configuration (10 min / max 5), `backup_000001` (`restored_count 1`) loaded from `meta.json`; faulty/missing mirror metadata are cured from the repository when starting |
| Second manual backup | `backup_000003` (Note "Mirror Metadata Test") completed; Spiegel-`.json` now carries the new Checksum `7997acb6…`; `verify_backup` completed (`mirror_ok true`) |
| Icon Endpoint | `/v1/icons/PPSA29141` with token → 200 `image/png`, 430.446 bytes; without token → 401; `PPSA00000` → 404 `icon_not_found` |
| Activity Watcher | ran idle; no game started; no misdetection |

### Not tested (Part 2)

- Automatic game detection/security with real start, minimum play time, game change (no game started/completed).
- USB target/caseback, E001/E002/E009 faults, damaged archives (E005), `unverified` backups.
- Journal rollback after actual crash/power failure.
- Restore to a profile without any existing save, restore a PS5Upload archive to hardware.

### State on the console after the tests

- `/data/PS5SaveGuard/`: `config.json`, `state.json`, `agent_token.txt` (test tokens), `activity.txt`, `logs/`, `backups/backup_000001/` and `backups/backup_000003/` (both LEGO® Party!, 8 MiB).
- `/mnt/ext1/PS5SaveGuard/PPSA29141/user_1b651ec6/backup_000001.zip|json` and `backup_000003.zip|json`.
- The payload continues (process `payload.elf`, port 8799) and can be reused by the GUI or by restarting the payload. To remove the `delete_backup` test backups (after removing the protection) from the API, delete `/data/PS5SaveGuard/agent_token.txt` to reset the token.

---

## Part 3 – Detailed hardware test 0.2.1 ("Thorough Test", 30.12.2026)

Environment: PS5 FW 14.42, `ps5_saveguard_agent.elf` 0.20 (374.280 B) and **0.2.1 (374.352 B)** sent via payload loader; payload ran independently, HTTP client on the PC in the LAN (token). PS5Upload was only used as payload loaders and for external rereading/manipulating test files, never as SaveGuard dependency. Games were started/finished over `/api/ps5/app/launch` or `/api/ps5/app/stop` respectively. USB stick (1 TB, `/mnt/usb0`)
was connected during the test, deducted at request and re-infected. Temporary `max_versions: 1`/`2`, `minimum_playtime_minutes: 0`, `verify_integrity: false` and `excluded_games` were set and then reset to default values. Test backups and USB rest were removed at the end.

### A. Automatic and game detection

| Test | Result |
|---|---|
| ASTRO BOT (`PPSA21567`) Start/End, minimum playing time 10 min | Session 64 s → `game_started`/`game_ended` (`reason: exit`), `playtime_below_minimum` (64 s < 600 s), no backup |
| ASTRO BOT meeting 84 s, `minimum_playtime_minutes: 0` | `auto_backup_queued` (`trigger: game_exit`), Job completed, `backup_000005` `automatic`, `verified`, Objective `m2`, `session_minutes: 1` |
| E004 while the game is running | `restore_backup` → HTTP 200 with `E004 game_running`; `create_backup` → Job `failed` E004, no entry |
| Pause | `pause_service` → Session 120 s → `auto_backup_skipped` (`reason: paused`), no backup; `resume_service` |
| Exclusion list | `excluded_games: ["PPSA21567"]` → `excluded: true`, session 42 s → `auto_backup_skipped` (`reason: excluded`), no backup; list emptied |
| LEGO® Party! (`PPSA29141`) Session 134 s (0.2.0) | Save unchanged → `auto_backup_completed`, `backup_skipped_unchanged` (`identical_to: backup_000001`), no new backup (unchanged path of old detection) |
| Change the game ASTRO BOT → LEGO® Party! | Game A was finished before starting B; Watcher saw an empty poll gap → `game_ended` `reason: exit` (18 s) → automatic backup for A (`trigger: game_exit`); `trigger: game_switch` was not observed |
| LEGO® Party! Session 38 s (0.2.1, after print of content) | Save content changed (`da99d411` → `3fc74e13`), `backup_000020` (content fingerprint) → automatic backup `backup_000021` |
| LEGO® Party! Session 100 s (0.2.1) | Save content changed (`3fc74e13` → `34c2884c`) at **same mtime** (`1798575462`) and size → `backup_000022` `automatic` created, new fingerprint `sha256:320b68…`. Counterprobe: mtime/size fingerprint would have skipped the change as unchanged |

### B. Targets, reflection, USB/fallback

| Test | Result |
|---|---|
| Objective `usb` (USB on) | LEGO backup `backup_000006`: `destination: usb`, mirror `/mnt/usb0/PS5SaveGuard/PPSA29141/user_1b651ec6/backup_000006.zip` + `.json`; read by PS5Upload, SHA-256 = `checksum`, Python `zipfile` ok; `verify_backup`: `mirror_ok: true` |
| Objective `local` | `backup_000007`: `destination: local`, `mirror: null`; `verify_backup`: `mirror_ok: null`, `mirror_status: "none"` |
| Objective `internal` | `backup_000008`: `destination: internal`, Mirror `/data/PS5SaveGuard/PPSA29141/user_1b651ec6/backup_000008.zip`, `verify_backup`: `mirror_ok: true` |
| USB deducted | `get_storage_info`: `usb.available: false`, `mount: null`, `reason: "not_connected"`, `/mnt/usb0` 2 MIB placeholder; Hot plug detection without restart |
| Fallback `usb` → `m2` without USB | Session/J1: Objective `usb`, `fallback_enabled: true`, `fallback_destination: m2` → `backup_000017` completed, `destination: m2`, Mirror `/mnt/ext1/...`, Log `destination_fallback` (`failed_destination: usb`, `fallback_destination: m2`, `error_code: E001`) |
| E001 without fallback | Objective `usb`, `fallback_enabled: false` → Job `failed` E001 `destination_unavailable` (`details.destination: "usb"`) in phase `checking_destination`, no entry, no archive |
| USB re-plugged | `usb.available: true`, `/mnt/usb0`, 933.861.523.456 bytes free – detected without restart |
| Orphaned USB Mirror | After the withdrawal, `backup_000006` was removed by retention; the USB mirror (`backup_000006.zip`, 14 B damaged, + `.json`) remained on the stick and was manually deleted after the connection (see KNOWN_ISSUES) |

### C. Backups, Verify, Errors

| Test | Result |
|---|---|
| PS4-Save `CUSA02854` | `platform: PS4`, `user_1b651ec6`, Archive `CUSA02854/sdimg_STORM4.S` (3.145.728 B) + `CUSA02854/STORM4.S.bin` (96 B), `icon: null`, SHA-256/CRC ok, `verify_backup` completed |
| Multi-profile `PPSA01325` without `user_id` | Job secured both profiles: `backup_000023` (`user_1b651ec6`), `backup_000024` (`user_1b651ec7`), both `verified`; Verify + Delete ok |
| Damaged `payload.zip` (`backup_000009`) | 48-byte shell: `restore_backup` Job `failed` E005 `checksum_mismatch`, Status `corrupt`, `restored_count 0`, **none** new `pre_restore` entry, Save-CRC unchanged (`2d12caa1`); `verify_backup` E005; restore afterwards synchronous E005 `backup_not_verified`; Delete also removes M.2 files |
| Missing `payload.zip` (`backup_000010`) | `get_backups`: `integrity_status: "missing"`, `payload_available: false`; `verify_backup` Job `failed` E006 `backup_payload_missing`; `restore_backup` synchronous E005 `backup_not_verified`; `delete_backup` `deleted: true`, `warnings: []`, M.2 files gone |
| Damaged USB mirror (`backup_000006`) | `verify_backup` Job `failed` E005 `mirror_checksum_mismatch` (`local_crc32: c1b617f4`, `remote_crc32: af2ffab0`), local backup remains `verified`, `mirror.verified: false` |
| `unverified`-outage (`backup_000012`) | `verify_integrity: false` → `unverified`, `mirror.verified: false`; `restore_backup` synchronous E005 `backup_not_verified`; `verify_backup` completed → `verified` (details under retention) |
| Wrong profile / unknown ID | E007 `user_profile_mismatch`; E006 `backup_not_found` for Restore/Verify/Delete/Protect; E003 for unknown title/profile; `-32602` for invalid `user_id` format |
| Two operations simultaneously | second `create_backup` → E011 `operation_already_active` (`active_operation_id`), first job continued and completed |
| Filter | `protected`, `integrity_status`, `destination`, `backup_type`, `limit`/`offset` correct; `get_logs` with `level`/`since`/`event`; `get_progress` without ID (list), unknown ID → E014 |

### D. Restoration and Journal

| Test | Result |
|---|---|
| Restore PS5 from USB backup (`backup_000006`) | Job completed; `pre_restore` `backup_000011`; Save-CRC `da99d411` before/after identical; `restored_count 1` |
| Restore PS5 from M.2 (`backup_000018`) | `pre_restore` `backup_000019`; Save-CRC `2d12caa1` before/after identical; source backup is retained |
| Restore PS4 (`CUSA02854`, `backup_000025`) | `pre_restore` `backup_000026`; CRC32 `sdimg_STORM4.S` `ddf9193f` and `STORM4.S.bin` `b5b9529e` before/after identical |
| Restore if missing target without fallback | Objective `usb`, USB deducted, fallback from: Job `failed` E001 in `checking_destination` (phase `archive_creating`), `restore_failed` (`safety_backup_id: null`), Save-CRC unchanged |
| Restore with Fallback if there is no target | Fallback to: `pre_restore` `backup_000018` to M.2 with `destination_fallback`; restore runs through (according to Fix 0.2.1; see error 2) |
| Journal rollback at start-up | Test target `/user/home/1b651ec6/saveguard_recovery_test` (`current.txt` = `NEW_CONTENT_SHOULD_BE_REPLACED`), Rollback folder `/data/PS5SaveGuard/tmp/rollback_recovery_test` (`old.txt` = `OLD_CONTENT_FROM_ROLLBACK`), Journal written; after payload restart: Logs `restore_recovery`/`restore_recovered`, target contains only `old.txt` with `OLD_CONTENT_FROM_ROLLBACK`, `tmp/` empty; test target deleted afterwards |
| Restart persistence | Backups from `meta.json`, configuration, tokens, activity accounts remained; revision started again at 1; mirror metadata self-happed |

### E. Retention, protection, configuration

| Test | Result |
|---|---|
| `max_versions: 2`, week/month out, `backup_000005` protected | New backup `backup_000013` → `retention_pruned` removed `backup_000004` (Repo + M.2 files), `kept: 2` (000013 + protected 000005); unified 000012 remained |
| Second round | `backup_000014` → 000014, 000013, protected 000005 and uncertified 000012 available; protected older 000005 survived |
| Verify an old `unverified` (`backup_000012`) | `verify_backup` complete → `verified`; immediately thereafter `retention_pruned` `removed: ["backup_000012"]`, `kept: 3` (000014, 000013, protected 000005) |
| Week (`max_versions: 1`, `keep_weekly_backup: true`, `keep_monthly_backup: false`, `created_at` of 000013 artificial 23.12.2026) | New backup `backup_000015` (30.12.) → `removed: ["backup_000014"]` (same week), `backup_000013` (week ago), 000015 and protected 000005 stay |
| Month (`max_versions: 1`, `keep_weekly_backup: false`, `keep_monthly_backup: true`, `created_at` of 000013 artificially 20.11.2026) | New backup `backup_000016` (30.12.) → `removed: ["backup_000015"]` (same month), `backup_000013` (previous month), 000016 and protected 000005 remain |
| Hot Reload invalid JSON | `config.json` overwritten with `{ this is not valid json` (size 25, 516 → 25): `get_config` delivered further old values (min 0, max 2) + warning `invalid_json`; `get_status` worked; log `config_reload_failed` |
| Hot Reload tolerant file | Valid file with `minimum_playtime_minutes: 7`, `max_versions: 0`, `unknown_future_key`: min 7, max remained 2, warnings `out_of_range` + `unknown_key`, logs `config_value_ignored` + `config_reloaded`; unknown field not in the answer; then reset by `set_config` |
| `pause_service` / `resume_service` | Condition persistent, `changed` correct, Logs `service_paused`/`service_resumed` |
| Pause service / Delete | protected backup → E013 `backup_protected`; unscathed + delete → `deleted: true`, `warnings: []`, no mirror files anymore |

### F. Found errors and fixes (0.2.0 → 0.2.1)

1. **Wrong "unchanged" by mtime fingerprint.** After the LEGO® session (11:13-11:16), the Save content was proven to be different (pre-restore archive `backup_000011` contained CRC32 `b9af6df5`, old backups `da99d411`), but `only_changed_saves` oversprung the automatic backup as unchanged because the mtime corresponded to an older backup. **Fix:** `sg_fingerprint` in `sg_saves.c` now forms an SHA-256 over
   Day `SGSAVE-FP-V2`, sorted relative paths, sizes and file contents; `change_detection: "save_content_sha256"`. **Hardware counterprobe:** Two LEGO sessions, Save content changed (`3fc74e13` → `34c2884c`) with identical mtime `1798575462` and size → `backup_000022` was created automatically.
2. **`pre_restore` backup deleted the source during the restore.** At `max_versions: 1`, the `backup_000016` restore first produced `pre_restore` `backup_000018`; the subsequent retention removed `backup_000016` (`retention_pruned removed: ["backup_000016"]`), the restore broke down in phase `restoring` with E006 `backup_payload_missing` (Save remained unchanged, `pre_restore` `backup_000018` remained). **Fix:**
   `backup_one` doesn't call `prune_group` for `backup_type == "pre_restore"` anymore. **Hardware counterprobe:** Restores of `backup_000018` with `max_versions: 1` → `pre_restore` `backup_000019`, source `backup_000018` remained unchanged, no `retention_pruned`, Restore completed, Save-CRC unchanged.

### G. Not tested in Part 3

- E002 (Full board), E009 (Disk removed during writing), real power failure/ crash during backup/recovery (Journal only with prepared journal), `trigger: game_switch` branch, restore in profile without existing save, PS5Upload archive restore, loopback call of `127.0.0.1`, auto backup on occupied worker, `backup_on_crash`, special characters in save file names, archives ≥ 4 GiB.

### H. Condition on the console after completion (30.12.2026)

- Payload **0.2.1** The data are available from the `/data/PS5SaveGuard/agent_token.txt`).
- Configuration reset to default values: `minimum_playtime_minutes: 10`, `max_versions: 5`, `keep_weekly_backup: true`, `keep_monthly_backup: true`, `backup_destination: m2`, `fallback_enabled: false`, `verify_integrity: true`, `only_changed_saves: true`, `excluded_games: []`.
- A valid, verified backup remained: `backup_000022` (LEGO® Party!, automatic, current save content CRC32 `34c2884c`, M.2 mirror `/mnt/ext1/PS5SaveGuard/PPSA29141/user_1b651ec6/backup_000022.zip|json`). All other test backups, temporary folders, journal files, rollback copies and the orphaned USB mirror were removed. The M.2, USB and `/data/PS5SaveGuard/tmp/` locations were checked after cleanup.
- Game levels: ASTRO BOT and PS4 `CUSA02854` after Restore byte-identical; LEGO® Party! was updated by the real game starts from the game itself (currently in `backup_000022`).

---

## Part 4 – GUI Live Test 0.1.1 on PS5 (30.12.2026)

The GUI files (`PS5_SaveGuard_GUI_v0.1.1_test.exfat`, AppFolder and Source ZIP) were checked together with the On Console Agent 0.2.1 on FW 14.42. Detailed report: this file; the older fix files are not part of the repository.

### Found and fixed GUI errors

1. **Lapy helper too old for FW 14.42:** The original helper (`lapy.elf` 155.120 B, SHA `98c681ae…`, built with SDK release v0.42) ended up in ~7 ms; kernel log `filesystem access status=9 path=helper`. PS5-React needs the elevation for networking → GUI stayed offline, although the agent ran. Overdrive reference uses a newer helper (`01787a81…`, status=0). **Fix:** SDK from revision `dfcd88c…` (FW to 14.42) and
   `lapy.elf` for `PPSA99187` newly built (155.856 B, SHA `026b4448…`), manifest updated. Result: `filesystem access status=0 path=helper`.
2. **`new Date()` in `formatDate`:** Kernel Log `[REACT] TypeError: Date objects need ER_JS_INTRINSIC_DATE; only Date.now() is built in`. The PS5-React-QuickJS runtime does not have an `Date` object; after the first data call the GUI froze (controller without effect, footer remained on the start message). **Fix:** `formatDate` parts ISO strings by Regex without `Date`; JS bundle in `eboot.bin` at both places
   (1080p/2160p) patched, `api.js` corrected in source-fix-ZIP.

### Live confirmed (after the fixes)

- GUI starts (1080p/60 fps), helper elevation successfully (`status=0`), keyboard module loaded.
- **Loopback:** Agent log shows `HTTP POST /rpc from 127.0.0.1 (loopback=1)` without tokens; GUI shows "Service connected" and data (games, `backup_000022` LEGO® Party!, settings).
- Controller navigation works; "Check integrity" for `backup_000022` over the GUI went through (progress + result panel).
- Agent restart with ongoing GUI: GUI automatically showed "Service connected" again.
- No more JS errors in the kernel log.
- Evidence: corrected image on console `/data/homebrew/PS5_SaveGuard_GUI_v0.1.1_test.exfat` (CRC32 `d003fb43`); agent in payload manager `saveguard_agent-0.2.1.elf` (ELF 374.352 B) and running.

### Incident at test (documented)

A hot swap of the mounted GUI image while overdrive was still running as a process led to the console crash/outing; then elevenldr was blocked for this boot. After full restart, Autoload (kstuff, ShadowMount+, nanodns, ps5upload) and all tests ran clean again. No system files were changed; the original image was restored on the console and later replaced by the corrected version.

---

## Part 5 – GUI Live Test 0.3.0 "Motion" (30.12.2026)

The test was `PS5_SaveGuard_GUI_v0.3.0_Motion.exfat` (Original, SHA-256 `b27f2736…`) with Agent 0.2.1 on FW 14.42. Detailed report: this file; the older fix package is not part of the repository (Image CRC32 `84ead4ba`, SHA-256, `085206b1…`).

### Live confirmed (original 0.3.0)
- GUI starts (1080p, 60 fps), "Service connected", backend 0.2.1, loopback.
- Tabs Overview, Games (101 games, Cover), Backups (2 backups, "Checked"), Settings, Log ( Entries).
- Languages: English, English, Русский; Cyrillic glyphs complete; language file `/download0/saveguard-language.json` persistent via app and PS5 restart.
- No JS errors in the kernel log.

### Found and fixed bugs (byte patch in `eboot.bin`, 1080p + 4K)
1. **Data carrier cards (reported by the user):** At the top was the free memory, at the bottom was "Free memory · Total memory". Now at the top total memory (e.g. "2.00 TB), at the bottom "Free memory *129.1 GB *. German and Russian confirmed by screenshot.
2. **Scroll position when tab change:** ScrollView remained mounted; after scrolling in the settings, the protocol tab could appear empty or start overview in the middle of the content. Fix: `ScrollView key={tab}` → Content starts up again (live tested).

### Image-tausch incident (documented)
After the app was closed by `games_stop`, the original image was moved; ShadowMount+ captured the old mount (409 "Device busy", Scan `runtime_prepared`, Sandbox stopped). After a clean PS5 restart (released by the user) the corrected image was automatically mounted; Agent started via Payload Manager; GUI and Fix confirmed live. Old images are
as backup on the console (`/data/PS5SaveGuard/gui_backup_v0.1.1/`, `.../gui_backup_v0.3.0_original/`) and locally (`backup_v0.1.1_fixed\`, `backup_v0.3.0_original\`).

### Status
- Active: `/data/homebrew/PS5_SaveGuard_GUI_v0.3.0_Motion_fixed.exfat` (CRC32 `84ead4ba`), English (system language automatically), "Service connected"; Agent 0.2.1 running (`/health` ok).
- 0.3.0 source code was not available as ZIP; fixes patched in the image and described in the report as source changes.

### Automatic test with user (30.12.2026, according to GUI-Fix 0.3.0)
- Minimum playing time 1 min, "Only changed playing levels" tested (by RPC; reset afterwards).
- User started Grand Theft Auto VI (PPSA38500), played 319 s, saved, finished the game.
- Agent log: `game_ended` (319 s) → `auto_backup_queued` (trigger `game_exit`) → `backup_completed`: `backup_000028`, 47,764,649 bytes (uncompressed 48,234.496), target M.2, `integrity_status: verified`.
- Backups afterwards: 3 total / 3 verified. Settings reset: Minimum playing time 10 min, Only changed playing levels on.


## Part 6 – GUI fixed2: batch backup complete (30.12.2026)

`PS5_SaveGuard_GUI_v0.3.0_Motion_fixed2.exfat` (CRC32 `a6f59c5a`) with Agent 0.3.0 on PS5: Batch "Start all backups via the console and run until the end. Result: 67 game operations → 73 new backups (`backup_000030`–`backup_000102`), 0 error, end status 77 backups, all `verified`; footer "Finished: 67 backups created, 0 failed". Target selection menus (storage target/replacement target) and continuous game list confirmed live.
The batch restore was checked only until the confirmation dialog (not executed).

## Part 7 – Agent 0.3.1 + GUI fixed3 (30.12.2026)

Rollout without PS5 restart: Agent process (PID 89, then 103) completed, PM slot `local/saveguard_agent` replaced and started to `saveguard_agent-0.3.1.elf` (1,212,408 B, SHA-256 `6E1A023D648AE846B05C3145CE0E663F6822813BDC4800D82B056F3C0739E72E`); GUI fixed2 moved from `/data/homebrew` to `/data/PS5SaveGuard/gui_backup_v0.3.0_fixed2/`, `PS5_SaveGuard_GUI_v0.3.0_Motion_fixed3.exfat` uploaded (CRC32 `fa6113c6`, SHA-256,`7edf7788…`),
ShadowMount-Rescan, App `PPSA99187` started. No reboot necessary.

### Agent 0.3.1 (RPC/HTTP checked)
- `/health` → `version: 0.3.1`; `get_version` 0.3.1; `get_capabilities.features` unchanged including `mirror_import/batch_backup/batch_restore`.
- `get_games`: 103 entries (48 installed, 55 save-only), 67 with `has_save`; 3 non-games (`PSUP00001`, `PPSA03142` add-on, `PPSA01651` YouTube) with `is_game:false`; visible (has_save &&is_game) 65 entries, 59 of which are unique `concept_id`s.
- Names: `PPSA01474` ‘Ratchet & Clank: Rift Apart `PPSA01575` ‘Avatar: Frontiers of PandoraTM `PPSA08338` "Marvel's Spider-Man 2 `PPSA03671` ‘Marvel's Wolverine' (previously RTL/'?'); `PPSA01721` "Grand Theft Auto V `PPSA03169` "ELDEN RING" after being included in the title DB.
- Cover: 65/65 visible title `icon_available:true`; `/v1/icons/PPSA01288` → 200 `image/jpeg` (21.790 B), `/v1/icons/PPSA01721` → 200 `image/jpeg` (22.506 B), `/v1/icons/PPSA03169` → 200 `image/jpeg` (11.325 B), `/v1/icons/PPSA01474` → 200 `image/png` (491.265 B, appmeta).
- `get_backups`: 77 → 100 backups, all `verified`, `payload_available:true`; `game_name` without `U+200F`/"?"-Prefix (examples: "Ratchet & Clank: Rift Apart" "Avatar: Frontiers of PandoraTM" "Marvel's Spider-Man 2").

### GUI fixed3 (screenshots `gui-fixes-v0.3.0/screenshots/fixed3_*.jpg`)
- **Overview:** Subtitles "@Maleficent-Fee6131"; Cards 90 Backups / "Secured Games" 59 / last backup; Disk Cards unchanged.
- **Games:** 3-column grid, "59 games", only games with a save, real names + cover (also Save-only), single number "1 backup" (e.g. Astro Bot, Avatar, Batman) and "2 backups"; scrolling by D-pad to the end of the list (e. g. GTA VI double with cover, Vice City, Stray double, Tomb Raider, Yakuza), focused map fully visible, receiving animation/teal frame, no "Next/Back" buttons.
- **Safety devices:** 3-column grid (100 maps), latest first, "Checked", no side buttons; map opens unchanged detail view (`backup_000125`, Clair Obscur: Expedition 33; SHA-256, check integrity/Protector/Restore/Delete/Back). Back with O works.
- **Settings:** "Backup location" `/mnt/ext1/PS5SaveGuard` (from `backup_destination: m2` + `get_storage_info.destinations.m2.mount /mnt/ext1`), fully readable, in line style.
- **Batch backup:** Start "Save all" → footer "Secure runs: A Way Out" (1/65 | 5.4%, followed by ‘Assassin's Creed® Valhalla' (2/65) | 2.0 %; "Cancel" button focused by `focusKey` (teal frame), real progress bar from `get_progress`.
- **Abort:** Cross on "Cancel" → Panel "Can you cancel a batch?" with a note, focus on "Continue"; Footer continued "Safety runs: Call of Duty®: Modern Warfare II" (7/65 | 7.8%). Right + Cross confirmed; the current job (CoD, then Clair Obscur as the next iteration already started) ended safely, then the loop stopped. Footer: "Aborted: 8 backups
  created, 0 failed, 57 pending, focus by recover on map; tabs/lists can be operated. Backups 90 → 100 (10 new files from 8 operations due to multiple profile), all `verified`.
- **Restore confirmation:** "Restore all → dialog "Restore All Game Levels?" above the footer, focus on "Cancel"; closed with O, no restore executed.
- **Incidents:** A first intermediate build with `useEffect` before the `useState` declaration (`batch` in dependencies) finished the app after ~5 s (TDZ); corrected by inserting it to the States. A double launch (first call reported 0x80940033, but ran) led to a hanging second process without screenshots; after clean kill/restart the app did not reproduce.
  Screenshot creation by Create long-pressure worked throughout the test (except in the hanging double-launch state).

### Open
- Complete batch-restore/destructive, with consent only.
- 4K bundle only `node --check`; batch lists >1000 backups not tested.


## Part 8 - Phase 3: Installer/First installation (30.12.2026, FW 14.42)

**State (final):** version **0.6.0** - agent `9076974c…` (1,212,408 B), app image `ebc6375f…` / CRC32
`5ccddac8` (67,108,864 B), self-contained installer `saveguard_installer.elf` `7f9a033d…`
(12,993,736 B, embedded app + agent, no network code). Build: `payload/build.py`, `tools/build_helpers.py`,
`gui-fixes-v0.6.0/build_gui_fix6.py`, `installer/build_installer.py`. `tests/test_release.py` checks the central
version, the release assets, the embedded SHA-256 values and the absence of network code / online source
strings in the installer; `tests/test_installer_parse.py` compiles `installer/parse.c` on the host and tests
the JSON/hash helpers. Final run: **102 Python tests OK (1 skipped)**, `tools/verify_examples.py` OK.

**Build history:** tests 1-6 were run with earlier 0.6.0 builds whose log excerpts show the former image hash
`56f800f0…` / agent hash `60274d16…` and the former behaviour (app launched by the installer, online bootstrap).
Found and fixed along the way: the exFAT root parser looked for stream-extension entries of type `0x40` instead
of `0xC0` (valid images were reported as incomplete); the installer no longer launches the app; the first app
start after installation offers an available update; after merging the English agent-message translation the
agent was rebuilt (`9076974c…`). **Test 6 uses the final image/agent/GUI hashes.** After test 6 the online
bootstrap was removed completely, the self-contained installer was renamed to `saveguard_installer.elf`
(no curl/OpenSSL/parser code) and the system notification "PS5 SaveGuard is being installed. Please wait while
ShadowMount+ makes the app available. This can take up to a minute." was added; the final binary
(`7f9a033d…`) is covered by the automated tests and the user's fresh-install test.

### Test 1: First installation from a local test manifest (passed, earlier build)

Console prepared with GUI + agent stopped, `/data/homebrew/PS5-SaveGuard.exfat` moved to the backup folder,
`/data/PS5SaveGuard/agent/` and `install.json` absent; `config.json` (target `m2`, 112 backups), `backups/` and
`agent_token.txt` untouched. `update_url` pointed to a local test manifest (version 0.6.0 + asset URLs/sha256/
size). Bootstrap started via Payload Manager: image (67,108,864 B) and agent (1,212,408 B) downloaded, SHA-256
and size verified, installed atomically, `install.json` and `agent/saveguard_agent.sha256` written, temporary
files removed, agent started through the ELF loader (`/health` OK), ShadowMount+ scan/mapped, app started;
112 backups `verified`, target `m2`, settings preserved.

### Test 2: Self-contained installer - first installation without internet (passed, earlier build)

SaveGuard files removed from the console (image, agent directory, manifest, Payload Manager entries
`saveguard_agent`, `saveguard_bootstrap`, `test_curl`); `config.json`, `backups/` (112) and token stayed.
`update_url` pointed to an unreachable address (`http://192.168.178.26:9/none.json`). Only kstuff,
ShadowMount+, nanodns, ps5upload, pldmgr and elfldr were running - no SaveGuard. The self-contained installer
(no network code: no libcurl/OpenSSL, no `api.github.com`) was uploaded and started with Payload Manager. Log:

```
bootstrap 0.6.0 start (offline installer, embedded assets)
installation needed: exfat=missing ...; agent=missing
source version 0.6.0 (exfat 67108864 bytes sha256 56f800f0…, agent 1212408 bytes sha256 60274d16…)
installing PS5-SaveGuard.exfat from offline:exfat
installed /data/homebrew/PS5-SaveGuard.exfat (67108864 bytes, SHA-256 56f800f0…)
installing saveguard_agent.elf from offline:agent
installed /data/PS5SaveGuard/agent/saveguard_agent.elf (1212408 bytes, SHA-256 60274d16…)
installation complete: version 0.6.0, temporary files removed
ShadowMount+ scan: accepted
agent is not running; starting /data/PS5SaveGuard/agent/saveguard_agent.elf through the ELF loader on 127.0.0.1:9021
agent is reachable on 127.0.0.1:8799
app launch requested            (earlier build; removed in the final build, see Test 6)
bootstrap 0.6.0 done
```

Result: image and agent installed, SHA-256 correct, no `.download`/`.part` leftovers, `install.json` and
`agent/saveguard_agent.sha256` written, agent reachable (`get_version` 0.6.0), 112 backups all `verified`,
target `m2`. (A first attempt failed at the agent step because of an over-strict URL check in the earlier
offline build after the image was already installed correctly; fixed, the retry installed only the missing
agent - also a partial-repair test.)

### Test 3: Valid installation - installer completely skipped (passed)

App and agent stopped, self-contained installer started again (update URL still unreachable): log
`valid installation found (exfat ...; agent ...): installer skipped`, agent started, ShadowMount+ scan, app
launch (earlier build). No download, no writes to image/agent. During this test the root-parser bug (`0x40`
instead of `0xC0`) was found and fixed.

### Test 4: Damaged image detected and repaired (passed)

App stopped, `/data/homebrew/PS5-SaveGuard.exfat` overwritten with a 4096-byte garbage file, agent kept
running. Installer log: `installation needed: exfat=not an exFAT image; agent=ok`, image reinstalled from
embedded data, agent left running (`agent is already running on 127.0.0.1:8799`), ShadowMount+ scan, app
launch (earlier build). Only the damaged image was replaced; the running agent stayed untouched.

### Test 5: Online bootstrap directly from GitHub release v0.6.0 (passed, earlier build; bootstrap removed)

Earlier 0.6.0 development build (`acebb37f…`), `update_url` = GitHub latest API, SaveGuard image/agent removed
from the console:

```
bootstrap 0.6.0 start
installation needed: exfat=missing ...; agent=missing
source version v0.6.0 (exfat 67108864 bytes sha256 56f800f0…, agent 1212408 bytes sha256 60274d16…)
installing PS5-SaveGuard.exfat from https://github.com/Maleficent-Fee-6131/PS5-SaveGuard/releases/download/v0.6.0/PS5-SaveGuard.exfat
installed /data/homebrew/PS5-SaveGuard.exfat (67108864 bytes, SHA-256 56f800f0…)
installing saveguard_agent.elf from https://github.com/.../releases/download/v0.6.0/saveguard_agent.elf
installed /data/PS5SaveGuard/agent/saveguard_agent.elf (1212408 bytes, SHA-256 60274d16…)
installation complete: version v0.6.0, temporary files removed
agent is not running; starting ... through the ELF loader on 127.0.0.1:9021
agent is reachable on 127.0.0.1:8799
ShadowMount+ scan: accepted (3x until mapped)
app launch requested
bootstrap 0.6.0 done
```

This confirmed GitHub release parsing, redirect-following downloads and SHA-256/size verification. The online
bootstrap was removed from the project afterwards, so the final release only ships the self-contained
`saveguard_installer.elf`; there is no network code in the installer any more.

### Test 6: Final image/agent/GUI - no automatic app start + update offer on the first start (passed)

Builds: app image `ebc6375f…` (CRC32 `5ccddac8`), agent `9076974c…`, self-contained installer (then still named
`saveguard_offline_installer.elf`, hash `ad38200f…`; renamed to `saveguard_installer.elf` afterwards).

1. **No app start on skip:** valid installation, app closed, agent running: installer started ->
   `valid installation found (exfat ebc6375f…, 67108864 bytes; agent 9076974c…): installer skipped`,
   `agent is already running on 127.0.0.1:8799`, `app is not started automatically; open PS5 SaveGuard from the
   home screen`, `bootstrap 0.6.0 done`. Process list: only agent (`payload.elf`), **no `eboot.bin`**.
2. **No app start on fresh installation:** app + agent stopped, image/agent/manifest removed, installer
   started -> image + agent unpacked from embedded data (SHA-256 `ebc6375f…` / `9076974c…`),
   `installation complete`, `first GUI start will offer an available update (offer_update.flag set)`,
   `ShadowMount+ scan: accepted`, agent started and reachable, `app is not started automatically ...`,
   `bootstrap 0.6.0 done`. Process list: only agent, **no `eboot.bin`**;
   `/data/PS5SaveGuard/update/offer_update.flag` present (2 bytes). The app was then opened manually from the
   home screen (`games_launch PPSA99187`) and ran normally.
3. **Update offer on the first start:** `update_url` pointed to a local test manifest with version 0.6.1 (same
   image, `changelog: Testupdate 0.6.1`). On the first app start after the installation the automatic check
   opened the dialog **"Update to v0.6.1 installieren?"** with changelog, hint, focus on Cancel and the button
   Install now - without any input (screenshot `gui-fixes-v0.6.0/screenshots/v060_update_angebot_erster_start.jpg`);
   footer "Update verfügbar."; `offer_update.flag` was removed.
4. **Only on the first start:** dialog closed with Circle, app stopped and started again (same 0.6.1 test
   manifest, no flag file) -> automatic check showed "Update verfügbar." in the footer, but **no automatic
   dialog**; the app stayed on the overview (screenshot
   `v060_update_angebot_zweiter_start_kein_dialog.jpg`). Manual update via Settings -> About SaveGuard remains
   available.
5. `update_url` was set back to the GitHub latest API afterwards (automatic check -> "up to date").

### Final cleanup: single `saveguard_installer.elf`

- The online bootstrap (`saveguard_bootstrap.elf`, libcurl/OpenSSL, GitHub release parsing) was removed
  completely: `installer/build.py`, `installer/parse.c` release/manifest parsing and its host tests were
  deleted; the installer now links only zlib and has no network code.
- The self-contained installer was renamed to `saveguard_installer.elf`
  (`installer/build_installer.py`, 12,993,736 bytes, SHA-256
  `7f9a033d5eea82fa63cb2d74d9a53fa6cf4467dfa172f8b3b295014d9472e822`). Log lines now read
  `installer 0.6.0 start (embedded assets)`, `installing PS5-SaveGuard.exfat (embedded)`,
  `installing saveguard_agent.elf (embedded)`, `installer 0.6.0 done`.
- When installation or repair starts, the installer shows the PS5 system notification "PS5 SaveGuard is being
  installed. Please wait while ShadowMount+ makes the app available. This can take up to a minute."
  (`sceKernelSendNotificationRequest`, best effort, linked from libkernel).
- GitHub release assets: `saveguard_installer.elf` and `PS5-SaveGuard.exfat` (plus the source archive); the
  two old installer assets and the separate `saveguard_agent.elf` asset were removed (the agent is embedded
  in the installer and built from source).

### Final state after phase 3 (30.12.2026)

- `/data/homebrew/PS5-SaveGuard.exfat` (app 0.6.0, CRC32 `5ccddac8`, SHA-256 `ebc6375f…`) and
  `/data/PS5SaveGuard/agent/saveguard_agent.elf` (agent 0.6.0, `9076974c…`); `install.json` shows version 0.6.0
  and `offer_update.flag` is consumed/absent.
- `config.json`: preserved (target `m2`, 112 backups all `verified`, `update_url` = GitHub latest API).
- For the user's own fresh-install test the installed SaveGuard files were removed once (backups, settings and
  token kept); the user then installed SaveGuard again with the installer from Payload Manager.
- Open (not played live): `applied.txt` -> `install.json` of app 0.6.0 with a real in-app update to a version
  > 0.6.0 (a newer release is required); code is `node --check`-checked.


## Part 9 - 0.7.0: L1/R1 tab-bar hints, installer upgrade detection and release (31.12.2026, FW 14.42)

**State:** version **0.7.0** - agent `416def8c…` (1,212,408 B), app image `c4b9b8fc…` / CRC32 `bc5af217`
(67,108,864 B), self-contained installer `saveguard_installer.elf` `63b235c0…` (12,993,776 B).
Build: `payload/build.py`, `gui-fixes-v0.7.0/build_gui_fix6.py`, `installer/build_installer.py`,
`tools/prepare_release.py`. `VERSION` = `0.7.0`; GitHub release **v0.7.0** (assets `saveguard_installer.elf`,
`PS5-SaveGuard.exfat`, `PS5-SaveGuard-0.7.0-source.zip`). The earlier interim 0.6.1 tag/release was removed;
main/tag v0.7.0 is the release commit.

**Automated:** 102 Python tests OK (1 skipped), `tools/verify_examples.py` OK, `build_gui_fix6.py` reproducible
(a test build with `--app-version 0.6.1` reproduced the earlier 0.6.1 hash `632ef1c1…` exactly; the release build
with 0.7.0 gives `c4b9b8fc…`), `node --check` for both bundles OK, `prepare_release.py --verify` OK.
The GUI build carries the L1/R1 `KeyCap` hints (same component/style as L2/R2 on the Games tab) around a narrowed
dark blue tab bar; the 4K bundle received the 2x values via the patch scaler.

### Test 1: Automatic update offer from installed 0.6.1 to GitHub release v0.7.0 (passed)

Console had the installed 0.6.1 app (test build `632ef1c1…`, `APP_VERSION 0.6.1`) and agent 0.7.0; `update_url` =
GitHub latest API. Wrote `/data/PS5SaveGuard/update/offer_update.flag` (2 B), stopped the app, replaced/held the
0.6.1 image, launched `PPSA99187`. The first-start check fetched GitHub release v0.7.0 and opened the dialog
**"Update auf v0.7.0 installieren?"** with the release changelog, note and buttons **Abbrechen** (focused) /
**Jetzt installieren**; footer "Update verfügbar."; the flag was removed (clean screenshot
`gui-fixes-v0.7.0/screenshots/v070_update_angebot_v070.jpg`, Backend 0.7.0 visible in the header).

Not played live in this round: clicking "Jetzt installieren" through download, `applied.txt` -> `install.json`
handoff and restart. The console's virtual guest controller (`console_pad`) produced system controller
connect/disconnect toasts but did not move focus inside the PS5 React app, so the button could not be pressed by
automation. The updater swap was exercised in the earlier 0.5.0 development test.

### Test 2: Installer 0.7.0 upgrades installed 0.6.1 files (passed for files)

App stopped; agent 0.6.1 still running; installer 0.7.0 launched via Payload Manager. Log:

```
installer 0.7.0 start (embedded assets)
installed version 0.6.1 is older than installer 0.7.0: upgrading embedded assets
installation needed: exfat=outdated (installed 0.6.1, installer 0.7.0); agent=SHA-256 mismatch (expected 416def8c…)
source version 0.7.0 (exfat 67108864 bytes sha256 c4b9b8fc…, agent 1212408 bytes sha256 416def8c…)
system notification shown: waiting for ShadowMount+
installing PS5-SaveGuard.exfat (embedded)
installed /data/homebrew/PS5-SaveGuard.exfat (67108864 bytes, SHA-256 c4b9b8fc…)
installing saveguard_agent.elf (embedded)
installed /data/PS5SaveGuard/agent/saveguard_agent.elf (1212408 bytes, SHA-256 416def8c…)
installation complete: version 0.7.0, temporary files removed
first GUI start will offer an available update (offer_update.flag set)
ShadowMount+ scan: accepted
agent is already running on 127.0.0.1:8799
app is not started automatically; open PS5 SaveGuard from the home screen
installer 0.7.0 done
```

Both files were replaced and the offer flag was set; **no `eboot.bin`** process was started. The old 0.6.1 agent
process stayed alive (documented limitation; the replaced agent file is used at the next agent start).

### Test 3: Valid 0.7.0 installation - skip and start new agent (passed)

The old agent was stopped; installer 0.7.0 started again:

```
installer 0.7.0 start (embedded assets)
valid installation found (exfat c4b9b8fc…, 67108864 bytes; agent 416def8c…): installer skipped
agent is not running; starting /data/PS5SaveGuard/agent/saveguard_agent.elf through the ELF loader on 127.0.0.1:9021
agent is reachable on 127.0.0.1:8799
app is not started automatically; open PS5 SaveGuard from the home screen
installer 0.7.0 done
```

`/health` reports `"version":"0.7.0"`; no app start.

### Test 4: Fresh install with installer 0.7.0 (passed)

App, agent and old exfat stopped/removed; `/data/homebrew/PS5-SaveGuard.exfat`,
`/data/PS5SaveGuard/agent/` and `/data/PS5SaveGuard/install.json` deleted; `config.json`, `backups/` (71 verified),
`agent_token.txt` and `update/` stayed. Installer 0.7.0 started via Payload Manager:

```
installer 0.7.0 start (embedded assets)
installation needed: exfat=missing (No such file or directory); agent=missing
source version 0.7.0 (exfat 67108864 bytes sha256 c4b9b8fc…, agent 1212408 bytes sha256 416def8c…)
system notification shown: waiting for ShadowMount+
installing PS5-SaveGuard.exfat (embedded)
installed /data/homebrew/PS5-SaveGuard.exfat (67108864 bytes, SHA-256 c4b9b8fc…)
installing saveguard_agent.elf (embedded)
installed /data/PS5SaveGuard/agent/saveguard_agent.elf (1212408 bytes, SHA-256 416def8c…)
installation complete: version 0.7.0, temporary files removed
first GUI start will offer an available update (offer_update.flag set)
ShadowMount+ scan: accepted
agent is not running; starting /data/PS5SaveGuard/agent/saveguard_agent.elf through the ELF loader on 127.0.0.1:9021
agent is reachable on 127.0.0.1:8799
app is not started automatically; open PS5 SaveGuard from the home screen
installer 0.7.0 done
```

Agent 0.7.0 started (PID 171; `/health` 0.7.0, RPC 0.7.0), `install.json` = version 0.7.0 with hashes
`c4b9b8fc…` / `416def8c…`, `agent/saveguard_agent.sha256` = `416def8c…`, 71 backups `verified`, config target
`m2`, `update_url` = GitHub latest API preserved. No `eboot.bin` process.

### Test 5: First app start after fresh install (passed)

Launched `PPSA99187` manually. The app checked GitHub latest immediately; 0.7.0 is the latest release, so no update
dialog appeared and `offer_update.flag` was removed. Overview shows **L1** left of Übersicht and **R1** right of
Protokoll, Backend **0.7.0**, 71 backups `verified`, 59 backed-up games, target M.2 SSD, footer "SaveGuard ist auf
dem neuesten Stand." (screenshot `gui-fixes-v0.7.0/screenshots/v070_uebersicht_l1_r1.jpg`).

### Test 6: Damaged image repaired with installer 0.7.0 (passed)

App stopped; `/data/homebrew/PS5-SaveGuard.exfat` overwritten with 4096 bytes of garbage; agent 0.7.0 kept
running. Installer log:

```
installer 0.7.0 start (embedded assets)
installation needed: exfat=not an exFAT image; agent=ok
source version 0.7.0 (...)
system notification shown: waiting for ShadowMount+
installing PS5-SaveGuard.exfat (embedded)
installed /data/homebrew/PS5-SaveGuard.exfat (67108864 bytes, SHA-256 c4b9b8fc…)
installation complete: version 0.7.0, temporary files removed
first GUI start will offer an available update (offer_update.flag set)
ShadowMount+ scan: accepted
agent is already running on 127.0.0.1:8799
app is not started automatically; open PS5 SaveGuard from the home screen
installer 0.7.0 done
```

Only the image was replaced; agent file/process stayed; no app start. Launching the app afterwards consumed the
offer flag again (no dialog, footer up to date).

### Final state after 0.7.0 tests (31.12.2026)

- `/data/homebrew/PS5-SaveGuard.exfat`: 0.7.0, SHA-256 `c4b9b8fc…`, CRC32 `bc5af217`.
- `/data/PS5SaveGuard/agent/saveguard_agent.elf`: 0.7.0, SHA-256 `416def8c…`; `/health` and RPC report 0.7.0.
- `install.json`: version 0.7.0 with `exfat_sha256 c4b9b8fc…`, `exfat_size 67108864`, `agent_sha256 416def8c…`,
  `agent_size 1212408`.
- `config.json`: preserved (target `m2`, `update_url` = GitHub latest API); 71 backups all `verified`.
- App (PID 178) and agent (PID 171) running; `update/offer_update.flag` consumed/absent; `installer.log` appended.
- Payload Manager: `saveguard_installer.elf` (0.7.0) stored; the older user-installed
  `saveguard_offline_installer.elf` (0.6.0) was left untouched.
- Open: clicking "Jetzt installieren" in the app through to `applied.txt` -> `install.json` with a real update
  (virtual guest pad could not drive app focus); the 4K bundle is `node --check`-tested only.
