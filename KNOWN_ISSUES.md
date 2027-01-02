# Known limitations and untested functions

State: **02.01.2027**, repository/package version **0.12.0 (release candidate)**.

## 0.12.0

- **Deployment:** apply the updated D1 schema before deploying the Worker. Only moderation events recorded with the new Worker can propagate to existing clients.

- **Verified locally:** QA fixes cover the 15 findings from v0.11.0/v0.11.1 (`SG-001`–`SG-025`, including the new SG-026/027 follow-ups; see the QA reports). Python suite, Worker/SQLite tests, activity host test, GUI A/C suites (including the new QA regression script) and source-ZIP reproducibility are documented in the QA reports. Final hardware results are tracked separately; only FW 14.42 is available.
- **Save folder collisions:** when an installed app declares save folder B but another save exists under the app's title ID A, the optional PC adapter ignores that unassigned folder A instead of merging its users into B. The native agent and GUI show only the declared folder. The additional folder remains untouched on the console.
- **Activity detection:** `PPSA99187` is excluded before counting game sessions; stale self entries in `activity.txt` are ignored. Game detection remains CPU-based: a game below the activity threshold for two consecutive polls is treated as ended. Brief app launches/misses between polls can still be missed and a title with very low constant CPU use can be misclassified.
- **Backup index:** dynamic instead of fixed at 1024 entries. Deferred automatic backups retry after a busy worker. Notes are limited to 300 Unicode code points and are not silently cut.
- **Community sync:** no 5,000-entry snapshot cutoff; clients use cursor pagination and byte-safe request limits. Agent and Worker trim the same fields and count UTF-8 bytes. Worker accepts only known same-game PS5 pairs from the generated catalog, limits writes per client via D1 `sync_rate`, and supports moderation deletion only when `ADMIN_TOKEN` is configured. Public reports remain anonymous; production deployment and schema migration are separate from this local build.
- **Re-Region feedback:** port intent is persisted before the native call; timeouts/restart show an uncertain-result warning; target launch counts are read freshly after success; corrupt pending files are preserved and recoverable.
- **Remaining limits:** only 14.42 is physically tested. Launch detection is per Title ID across profiles; a brief launch between polls can be missed. Sync still requires the open GUI before 0.11.0 contract; old pending records without a launch counter remain answerable.
- **Known older issues:** see the historical release sections below. Source ZIP now contains the required `gui-fixes-v0.4.0/PS5_SaveGuard_GUI_v0.4.0_Motion.exfat` and normalizes text line endings so CRLF/LF checkouts produce the same archive.

## 0.11.0

- Only 14.42 has hardware coverage. Earlier targets **should work but untested**. See [verification](docs/reports/V0.11.0_TEST.md).
- Launch detection is per Title ID across profiles; a brief launch between polls can be missed. Restart the target and let it load before reopening SaveGuard.
- Community reports are anonymous. The last accepted report wins per version key. Sync requires the GUI. Snapshot pagination was added in the local 0.11.1 fixes; the published 0.11.0 Worker snapshot had no pagination. See [sync limits](sync/README.md).

## 0.10.6 release status (01.01.2027)

- **Verified locally:** 143 Python tests (OK, 3 skipped: optional legacy adapter and host-only updater tests on Windows), GUI A/C 47 audit tests + 37 probes + 48 special cases + 30 additional checks, installer parser and release checks, and updater host integration tests in Linux/WSL (7 scenarios).
- **Artifacts:** GUI `a77ec091…` (CRC32 `3b868c6f`, slack A 78 / C 44 bytes), agent `ceda5a84…`, installer `b6f44e70…`, updater `8f1a35d4…`.
- **Profile names:** SaveGuard reads the local profile display name from the console profile cache (`online.json` `firstName`) with `sceUserServiceGetUserName` as fallback and shows it instead of `user_xxxxxxxx`. Only the first name is displayed; `user_id` stays unchanged in storage and RPC requests.
- **Safe update handoff:** diagnostics on FW 14.42 showed that the kernel file-descriptor ownership lookup is unavailable (`errno=2`), so killing a process by the generic name `payload.elf` was removed. The installer replaces both files, stores a receipt and uses `/agent/restart` only when the running agent supports it. For a 0.9.1 agent that answers HTTP 404, the updater reports `reboot_required`, shows a console-restart toast and does not reopen SaveGuard. After the reboot the old autoload installer skips the valid installation and starts the new agent. A successful in-place restart would show the 20-second toast and wait before one image-ready launch attempt; failures do not relaunch.
- **PS5 test:** direct v0.9.1 → 0.10.6 (final artifacts served by a local HTTP feed) verified on FW 14.42, including automatic GUI swap, automatic installer handoff, reboot-required stop without loop, autoload skip and start of agent 0.10.6, and visible profile names (Daniel, Michael, Vivien). See [V0.10.6_TEST.md](docs/reports/V0.10.6_TEST.md). The legacy 0.9.1 updater's own immediate launch retries during the first GUI swap remain unchanged; the 20-second path is not reached with a 0.9.1 agent and is covered by host tests.

## 0.10.5 release status (01.01.2027)

- **Verified locally:** 141 Python tests (140 passed, 1 skipped optional PS5Upload test), GUI A/C 46 audit tests + 37 probes + 48 special cases + 30 additional checks, updater host regression and installer host parser tests.
- **Artifacts:** GUI `115b4ffd…` (CRC32 `9db327f0`, slack A 631 / C 597 bytes), agent `e3f7abdb…`, installer `085dd81d…`, updater `0d3e24b4…`.
- **Update behavior:** the initial toast remains before closing. Once the new agent answers with the expected version, the updater shows **“Please wait 20 seconds, SaveGuard is updating and will open the app once it's finished.”**, waits 20 seconds and only then opens the app again. Includes the 0.10.4 variable-record legacy PID lookup and the retry loop guard.
- **Legacy first hop:** the original v0.9.1 updater itself retries launching the newly swapped image immediately every two seconds; that installed old helper cannot be changed by a release. From 0.10.2 onward the new updater controls the complete update and the 20-second reopen wait.
- **PS5 test:** final direct v0.9.1 → auto update → v0.10.5 is verified after publication; see [V0.10.5_TEST.md](docs/reports/V0.10.5_TEST.md).

## 0.10.4 release status (01.01.2027)

- **Verified locally:** 141 Python tests (140 passed, 1 skipped optional PS5Upload test), GUI A/C 46 audit tests + 37 probes + 48 special cases + 30 additional checks, updater host regression (toast, 20-second delay, old agent stop, installer execution, new agent wait, relaunch), release checks and installer host parser tests.
- **Artifacts:** GUI `6f6c1455…` (CRC32 `3d138c57`, slack A 631 / C 597 bytes), agent `b979e3af…`, installer `948b49f3…`, updater `2ec4f01a…`.
- **Fixes in 0.10.4:** PS5 kernel process records are variable length; the legacy-agent lookup now advances by each record's own size. This fixes the 0.9.1 agent being missed and the backend remaining old. The 0.10.3 features remain: update toast, 20-second wait before reopening after a successful installer run, persistent retry guard and same-version agent replacement.
- **Legacy first hop:** the old v0.9.1 updater retries app launch immediately until ShadowMount+ registers the new image; that old code cannot be changed by a release. From 0.10.2/0.10.4 onward the new updater owns the full update and waits 20 seconds after the installer finishes.
- **PS5 test:** direct public v0.9.1 → auto update → v0.10.4 is verified after publication; see [V0.10.4_TEST.md](docs/reports/V0.10.4_TEST.md).

## 0.10.3 release status (01.01.2027)

- **Verified locally:** 141 Python tests (140 passed, 1 skipped optional PS5Upload test), GUI A/C 46 audit tests + 37 probes + 48 special cases + 30 additional checks, updater host regression (toast, old agent stop, installer execution, new agent wait, relaunch) and installer host parser tests.
- **Artifacts:** GUI `abd59ef2…` (CRC32 `11614da3`, slack A 631 / C 597 bytes), agent `59e489f8…`, installer `81e38ced…`, updater `566fd09c…`.
- **Fixes in 0.10.3:** legacy 0.9.x agents without a PID in `/health` are identified through a guarded PS5 process lookup (only when exactly one other `payload.elf` exists); failed automatic completion is recorded in `update/auto_repair.txt` and does not relaunch in a loop. The 0.10.2 complete-update flow, toast and same-version installer guard are included.
- **PS5 test:** an actual 0.10.2 test exposed the missing legacy PID and the automatic retry loop. The final 0.10.3 direct auto-update from v0.9.1 is tested after publication; see [V0.10.3_TEST.md](docs/reports/V0.10.3_TEST.md).

## 0.10.2 release status (01.01.2027)

- **Verified offline:** 141 Python tests (140 passed, 1 skipped optional legacy PS5Upload live test), GUI A/C 46 audit tests + 37 probes + 48 special cases + 30 additional checks, Worker tests, installer host tests and `verify_examples.py`.
- **Artifacts:** GUI `134e55cb…` (CRC32 `7caec1b9`, slack A 774 / C 740 bytes), agent `414972f2…`, installer `2f2b4bf3…`, updater `2678115b…`.
- **Update fix:** the app now downloads the release installer, shows the update toast before closing, stops the old agent, runs the installer through the ELF loader, waits for the matching agent version and relaunches. A GUI/agent mismatch after an older updater is completed automatically. Image-only fallback remains for simple update manifests without an installer asset.
- **Tests:** host test of the updater covers the toast, stopping the old agent, sending the installer bytes, waiting for the new agent and relaunching. GUI variants cover automatic mismatch completion and installer staging. Live validation of a real GitHub update from 0.9.1 is performed after publication; see [V0.10.2_TEST.md](docs/reports/V0.10.2_TEST.md).

## 0.10.1 release status (01.01.2027)

- **Verified offline:** 141 Python tests (140 passed, 1 skipped optional legacy PS5Upload live test), GUI A/C 45 audit groups + 37 probes + 48 special cases + 30 additional checks, Worker tests, installer host tests and `verify_examples.py`.
- **Artifacts:** GUI `3ef66f22…` (CRC32 `2e669e56`, slack A 3206 / C 3172 bytes), agent `2643fad7…`, installer `59e9015c…`.
- **Fixed in this release:** restore recovery copies, serialized restores/native rollbacks, mandatory verification of pre-restore backups, complete-backup retention with missing mirrors, mirror repair and local recovery, import validation, deferred/retried automatic backups, bounded index behavior, read-only restore preview with save-folder deduplication, truthful automatic status, working notification preferences, batch reports, compatibility sync batching, guarded image replacement, and the HTTP test connection reset.
- **PS5 test:** final app, agent and installer 0.10.1 were exercised on FW 14.42. The boot/autoload installer confirmed ShadowMount+ release, installed the final GUI image, updated the manifest and restarted the agent; the app wrote the 0.10.1 boot marker. A temporary manual backup passed verification and was removed; all 74 existing backup inventory entries stayed unchanged. No existing save was changed. See [V0.10.1_TEST.md](docs/reports/V0.10.1_TEST.md).
- **Installation paths:** the autoload/boot installer update was verified. A hot transfer of the earlier first 0.10.1 installer candidate preceded a console freeze requiring a forced shutdown; that scenario was not repeated. Use the autoload path or close SaveGuard before manual installation. Notification language and the general timeout translation are intentionally unchanged.

## 0.10.0 release status (01.01.2027)

- **Verified offline:** 139 Python tests (138 passed, 1 skipped optional legacy PS5Upload live test), GUI A/C 45 audit groups + 37 probes + 48 special cases + 30 additional checks, Worker tests and `verify_examples.py`.
- **Artifacts:** GUI image `b28fe6e4…` (CRC32 `43e0bd4a`, slack A 197 / C 163 bytes), installer `114b3f05…`, agent `fec259c3…`.
- **Release changes:** various UI bug fixes (controller/focus navigation, compact search, loading states, storage cards) and silent batch-backup toasts.
- **Hardware:** 0.10.0 release artifacts were built and verified offline; earlier hardware findings from the 0.10 development cycle are documented in the reports and remain applicable. See [V0.10.0_REPORT.md](docs/reports/V0.10.0_REPORT.md) for hashes and verification details.

## 1. Test status of the PS5 payload (FW 14.42)

Detailed hardware test on 30.12.2026 on the real PS5 (FW 14.42, jailbreak environment with payload loader, 2-TB-M.2 `/mnt/ext1`, additional USB stick `/mnt/usb0`), protocol in [LIVE_TEST_REPORT.md](LIVE_TEST_REPORT.md) part 2 (0.2.0) and part 3 (0.2.1).

### Tested for hardware (0.2.1)

| Function | Result |
|---|---|
| Start, `/health`, `/api/pair`, Token protection | yes – 401/403, Token survives reboot, Icons 200/401/404 |
| `get_version`, `get_status`, `get_capabilities` | yes – 0.2.1, `backend_mode: "console"`, `change_detection: "save_content_sha256"` |
| `get_games`, `get_storage_info`, `get_config`, `get_backups`, `get_logs`, `get_progress` | yes – filter included, `limit`/`offset`, E014, live hot plug USB (recognized on/off without restart) |
| `set_config` (patch/complete/E008), hot reload | yes – invalid JSON → old values + warning; valid file with invalid and unknown field → valid values taken over, rest ignored; revision starts after restart at 1 |
| `pause_service` / `resume_service` | yes – paused session → `auto_backup_skipped` (`reason: paused`), no backup |
| Exclusion list (`excluded_games`) | yes – `auto_backup_skipped` (`reason: excluded`), no backup, `get_games.excluded: true` |
| **Automatic with real start** | yes – ASTRO BOT and LEGO® Party! started/finished; `game_started`/`game_ended`, session time, `auto_backup_queued` (`trigger: game_exit`), automatic backup `backup_type: automatic` |
| Minimum playing time | yes – session 64 s at `minimum_playtime_minutes: 600` → `playtime_below_minimum`, no backup |
| E004 on current game | yes – `restore_backup` synchronous E004; `create_backup` job ends `failed` E004 |
| Change detection (`only_changed_saves`) | yes – LEGO-Save was added to **identical mtime and size** Changed content (CRC32 `3fc74e13` → `34c2884c`); Content fingerprint recognized the change and automatically secured it. Unchanged case (LEGO session without Save change) was observed with the old mtime detection in 0.2.0 (`backup_skipped_unchanged`); the comparison logic is unchanged |
| Manually `create_backup` | Yes – PS5 (LEGO® Party!, ASTRO BOT) and PS4 (`CUSA02854`), note, target `m2`/`usb`/`internal`/`local`, ZIP read externally with Python `zipfile`, SHA-256 = `checksum`, mirror-`.json` = `meta.json` |
| `create_backup` multiple profiles | yes – `PPSA01325` without `user_id` → two backups (`user_1b651ec6`, `user_1b651ec7`) in one operation |
| `create_backup` PS4 | yes – `CUSA02854` (`PS4`): archive with `CUSA02854/sdimg_STORM4.S` (3.145.728 B) + `CUSA02854/STORM4.S.bin` (96 B), `icon: null` |
| Objectives and reflection | yes – `m2` (`/mnt/ext1`), `usb` (`/mnt/usb0`, 1 TB detected), `local` (no mirror), `internal` (`/data/PS5SaveGuard/<title>/<user>/`); CRC32 mirror test |
| Fallback / E001 | yes – USB deducted: `usb.available: false`, `reason: not_connected`, `/mnt/usb0` 2-MiB placeholder; `backup_destination: usb` + Fallback `m2` → Backup to M.2, Log `destination_fallback` (`failed_destination: usb`, `fallback_destination: m2`, `error_code: E001`); without fallback → Job `failed` E001 `destination_unavailable` in phase `checking_destination`, no new entry |
| `verify_backup` | yes – SHA-256, ZIP depth test, mirror CRC32; `mirror_status: "verified"`; `local` → `mirror_status: "none"` |
| Damaged `payload.zip` | yes – 48-byte shell registered: `restore_backup` Job `failed` E005 `checksum_mismatch`, backup becomes `corrupt`, **none** `pre_restore` backup, save CRC unchanged; `verify_backup` E005; then restore synchronous E005 `backup_not_verified` |
| Missing `payload.zip` | yes – `get_backups` delivers `integrity_status: "missing"`, `payload_available: false`; `verify_backup` Job `failed` E006 `backup_payload_missing`; `restore_backup` synchronous E005; `delete_backup` removes repository + M.2 files |
| Corrupt mirror | yes – USB mirrors overwritten: `verify_backup` Job `failed` E005 `mirror_checksum_mismatch` (`local_crc32`/`remote_crc32`), local backup remains `verified`, `mirror.verified: false` |
| `unverified`-output | yes – `verify_integrity: false` → new backup `unverified` (`mirror.verified: false`), restore synchronous E005 `backup_not_verified`; `verify_backup` → `verified`; `unverified` is not counted/deleteed |
| `restore_backup` PS5 | yes – from M.2 and USB backup; `pre_restore` backup, SHA-256 check, staging/rollback; CRC32 of the Save image (`da99d411`) before/after identical |
| `restore_backup` PS4 | yes – `CUSA02854`, `pre_restore` `backup_000026`; CRC32 of both files (`sdimg_STORM4.S` `ddf9193f`, `STORM4.S.bin` `b5b9529e`) before/after identical |
| Restore if the target is missing | yes – `backup_destination: usb`, USB deducted, fallback off: Restore Job `failed` E001 (`safety_backup_id: null`), Save-CRC unchanged. Fallback on: `pre_restore` lands on M.2, restore runs through (after the fix in 0.2.1; before the retention deleted the source) |
| `pre_restore` + retention | yes – tested with `max_versions: 1`: source is preserved, `pre_restore` does not trigger retention, restores successfully |
| `protect_backup` / `delete_backup` | yes – protection → delete E013 (`backup_protected`); after lifting repository + mirror removed, `warnings: []` |
| Retention | yes – `max_versions` (oldest verified removed, mirror files removed), protected older backup remains, week (prepared `created_at` → backup of the previous week remains, older same week removed), month (previous month stays, older same month removed), `unverified` remains untouched |
| Journal rollback at start-up | yes – prepared `/data/PS5SaveGuard/tmp/restore.journal` + rollback folder; restart has emptied target folder, rollback has copied (`old.txt` with content `OLD_CONTENT_FROM_ROLLBACK`), journal/rollback removed, `tmp/` empty, logs `restore_recovery`/`restore_recovered` |
| Restart persistence | yes – backups from `meta.json`, configuration, tokens, activity accounts remain; mirror metadata are self-happed when starting |
| Errors | yes – E003 (unknown title/profile without Save), E004, E005, E006 (unknown ID for Restore/Verify/Delete/Protect), E007 (wrong profile), E008, E011 (second operation during running backup), E013, E014, `-32601`, `-32602` |
| Icon Endpoint | yes – `/v1/icons/PPSA29141` PNG 430.446 B, 401 without tokens, 404 `icon_not_found` |

### Found and fixed errors (0.2.0 → 0.2.1)

1. **mtime-based change recognition missed a real save change.** LEGO® Party! rewritten the game status (CRC32 `da99d411` → `b9af6df5`) and set/remained an mtime equivalent to an older backup; `only_changed_saves` oversprung the automatic backup as "unchanged". In 0.2.1 a content SHA-256 is created via the game status folder.
   (`1798575462`) and size changed the content (`3fc74e13` → `34c2884c`), and the automatic backup was created correctly.
2. **`pre_restore` could delete the source during the restore.** At `max_versions: 1`, the retention triggered immediately after the `pre_restore` backup and removed the backup to be recovered; the restore broke off with E006 `backup_payload_missing` (save remained unchanged). In 0.2.1, `pre_restore` backups did not trigger any retention.

### Not tested for hardware (expressly)

- **E002 (full disk):** not provoked (M.2 ~129 GB, USB ~934 GB free; no small volume available).
- **E009 (dispatch removed during writing):** not provoked (backups last 1.4–2.4 s, USB is not reproducible in time; pulling off before launch was tested as E001).
- **Real power failure/fall in the middle of backup or restoration:** Staging/atomic commit/journal are implemented; the journal rollback has been tested by prepared journal, a real power failure has not been provoked.
- **`trigger: game_switch`:** When Game B was launched via the console/PS5Upload, Game A was terminated before; the watcher saw an empty poll gap and secured A with `trigger: game_exit` (session 18 s). Functionally A was secured when changing the way, the `game_switch` branch itself (change of title between two polls without gap) was not observed on hardware.
- **`backup_on_crash`:** ineffective (fall looks like normal end); not tested as a crash.
- **Automatic backup with occupied worker** (`auto_backup_skipped_busy`): not triggered on hardware.
- **Restore to a profile without any available save** (Target folder is re-created by `mkdir -p`): not tested; unclear whether the PS5 will register a newly created folder as a game level.
- **PS5Upload Archive Restore** (Comment rule `sdimg_` prefix): not tested for hardware; only your own SaveGuard archives have been restored on hardware.
- **Loopback calls from `127.0.0.1`:** On 30.12.2026 the GUI 0.1.1 was detected on the PS5 (Agent log: `HTTP POST /rpc from 127.0.0.1 (loopback=1)`, without tokens; GUI showed "Service connected", controller navigation and Verify via the GUI worked).
- **Special characters/unicode in Save file names, archives ≥ 4 GiB, nested subfolders with multiple layers:** not tested specifically (PS5-saves had `sdimg_*`, PS4 `sdimg_*` + `.bin` on the top level).
### Tested for hardware (0.3.0/0.3.1 + GUI fixed2/fixed3, 30.12.2026)

- **Agent 0.3.0:** `import_backups` in RPC/Capabilities (`mirror_import`, `batch_backup`, `batch_restore`); GUI batch backup 67 Game operations → 73 new backups (000030–000102), 0 errors, end of 77 backups all `verified`; GUI batch restore only until confirmation dialog (not executed).
- **Agent 0.3.1:** `/health` reports 0.3.1; `get_games` 103 entries (48 installed, 55 save-only); `is_game`/`concept_id` available; non-games `PSUP00001`, `PPSA03142` (Add-on), `PPSA01651` (YouTube) detected; 65 visible entries `has_save`, 59 unique `concept_id`s (6 double concepts); 65/65 visible titles with real names and covers (63 appmeta-PNG + 55 embedded JPEG covers; the
  Previously missing `PPSA01721` GTA V and `PPSA03169` ELDEN RING were added to the title DB; Bidi/??-names corrected (including `PPSA01474`, `PPSA01575`, `PPSA08338`, `PPSA03671`; 77 old backups without `U+200F`/'?-prefix).
- **GUI fixed3:** 3-column virtuallist for games (games with game level only) and backups including focus scrolling to list end; "59 games"; "1 backup" deposit; "backup location" settings `/mnt/ext1/PS5SaveGuard`; subtitles "@maleficent-Fee6131" batch progress "Secure runs: <Name>" + "i/total | 2.0 %
  Confirmation → ongoing process is terminated, then stop ("Cancel: 8 backups created, 0 failed, 57 pending), GUI can continue to operate; Restore confirmation dialog opened and closed with O (no restore); Backup detail view unchanged. End of the game: 100 backups, all `verified`.
- **Not tested:** Complete batch restore ("All restore") and cancel during a restore (destructive, only with express consent); 4K bundle tested only with `node --check` (console drives 1080p); batch with >1000 backups (GUI limit `limit: 1000`).

## 2. Structure of the payload and system requirements

- The Payload is a **Unsigned Homebrew-ELF for FW 14.42** and runs only in the jailbreak environment with payload loader. It is not a component of Sony firmware and is not supported by Sony.
- It increases its AuthID to `0x4800000000000006` to be allowed to read/write `/user/home`, `/user/appmeta` and `/data`. Without this increase (or if future firmware prevents this) access fails.
- **Kernel offsets / structures** (`sysctl`-`kinfo_proc`, `sceKernelGetAppInfo`-Layout, AuthID) are valid for FW 14.42; other firmwares are untested.
- After a console restart, the payload must be started again by loader (like any homebrew payload). There is no autostart integration.
- Port `8799` is wired (`SG_AGENT_PORT`); if it is occupied, the start ends with `agent_start_failed` in the log. There is no configuration switch for it (only new construction with other definition).
- **No TLS**: HTTP in plain text. Loopback is trustworthy; LAN only in a trusted network with tokens.
- **Tokens / Pairing**: Without tokens, the first LAN client to call `/api/pair` is entitled to set the token (Trust on First Use). Whoever comes first wins; after that, another token is only possible via loopback (`127.0.0.1`) or deletion of `/data/PS5SaveGuard/agent_token.txt` (with subsequent payload restart). Tokens are in plain text on the console.
- **No CORS/OPTIONS** Payload: For native GUI clients. A browser GUI on another Origin cannot directly address the payload via `fetch` (only after own proxy/client). The mock backend supports `--cors-origin`.
- **No push**: no WebSocket/SSE events, no notifications; GUI polls `get_progress`, `get_logs`, `get_status`. `notifications` is only saved; `language` does not change the German backend text.
- **`get_config.revision`** After each payload/mock start, it starts again at `1` (no persistent revision counter).

## 3. Play levels, compatibility, recovery

- **Only raw Save images, no mount/decryption**: SaveGuard secures folder `/user/home/<uid>/savedata_prospero/<TITEL>` (PS5) or `/user/home/<uid>/savedata/<TITEL>` (PS4) as a whole. Game levels remain account-bound and encrypted, sufficient for backup and recovery of the same profile and tested for hardware (PS5 and PS4).
- **No restore to another profile**: `user_id` must match the profile of the backup (E007). A move to another account/"Save made theirs"/Resign is not implemented (consciously).
- **No backup/recover while the game is running** (E004); no snapshots of a running game are created.
- **Restoring to a new folder** — When no save exists, the agent creates a folder under the matching user profile. Check that the game recognizes the restored save. Recognition by individual games depends on the profile and save path.
- **Consoles' own `sce_bu` copy**: As with PS5Upload, the old backup copy of the console (`sdimg_sce_bu_*`) remains after a recovery until the game starts and saves once. SaveGuard secures/restores all files of the folder including `sce_bu` files.
- **Restore Rewrites Files** (Content byte-identical, CRC32/Hashes checked); the file-mtime in the destination folder is the write time, not the old mtime. For the new content detection this is of no importance.
- **ZIP limit 4 GiB**: Classic ZIP without ZIP64; single files/archives ≥ 4 GiB are rejected with `zip_too_large`. The biggest tested save was 20 MiB (ASTRO BOT), PS4 3 MiB.
- **No empty directories** in the archive; special characters/unicode names were not specifically tested.
- **PS5Upload Archives**: Accepted by code when restore (comment `"ps5upload"` → `sdimg_` prefix rule), but not tested for hardware. PS5Upload backups are not imported into the agent repository and not appearing in `get_backups`. Agent 0.3.0 imports only its own mirror (`<mount>/PS5SaveGuard/<title>/<user>/<backup_id>.json|.zip`), no PS5Upload archives.
- **Mirror import (0.3.0)**: When starting and using `import_backups`, missing mirror backups are copied from all mounted disks into the repository (metadata from `<id>.json`, SHA-256/`integrity_status` are taken over, not re-checked; the test is performed by `verify_backup`/restore if required). This costs `/data` memory in the amount of the backups and can delay the start with many/old mirrors.
  Mirror files (see below) can reappear when imported later. Error/unreadable metadata or unplausible IDs are skipped.
- **`pre_restore` backup** uses the current target settings including fallback. If the target is not available and no fallback is active, the recovery with E001/E002 will stop (tested on hardware with E001; the save remained unchanged). For an emergency restore with defective M.2 set previously `backup_destination: "local"` or fallback to USB.
- **`pre_restore` and retention**: An `pre_restore` backup does not trigger retention; it remains until the next normal retention and then counts. This can temporarily increase the group count to over `max_versions`.
- **Verify old `unverified` backups afterwards**: `verify_backup` triggers retention if successful. If the old backup is outside the latest `max_versions`, it is not protected and does not apply weekly/monthly rules, it can be deleted immediately after verification (see Hardware: `backup_000012` verified → `retention_pruned` removed it).
- **Crash/power failure**: Staging/Rollback/Journal are implemented (`tmp/restore.journal`); at the next start a broken restore is rolled back (tested with prepared journal on hardware). A real power failure was not provoked. If the rollback fails, `/data/PS5SaveGuard/tmp/` remains for manual rescue.
- **Factory reset** — I tested this myself by resetting my PS5 to factory settings. All the data on my M.2 SSD stayed intact. SaveGuard imports matching ZIP and JSON files from mounted M.2 and USB drives at startup. The internal repository in `/data/PS5SaveGuard` is erased during a reset. Formatting the backup drive or losing it can still destroy the copies.
- **Orphaned mirror files**: If a backup is deleted or removed by retention while its mirror target is not mounted (e.g. USB deducted), returns `unlink` `ENOENT`; the file remains on the disk (seen on hardware: `backup_000006.zip|json` remained on the disconnected USB drive until manually removed after reconnection). `delete_backup` does not appear a warning in this case.
- **ID collisions between separate SaveGuard installations**: Mirror files are called `<mount>/PS5SaveGuard/<title>/<user>/<backup_id>.zip|json`. A second installation with a separate `state.json` and the same `backup_id` overwrites the mirror file. In operation, there is only the repository of the payload.

## 4. Automatic, Game Recognition, Game Time

- **Polling all 2 s** (`ACT_POLL_SEC`): A game that is started and ended between two polls is not detected; session limits have ±2 s blur.
- **Game Time** = wall clock time of the session (first to last poll in which the title is considered to be played); `session_minutes = (seconds + 30) / 60`; persistent own accounts in `/data/PS5SaveGuard/activity.txt`. A sleep/studded gap > 6 s is not counted as playing time.
- **Selection of the played title**: `sysctl(KERN_PROC_PROC)` + `sceKernelGetAppInfo`; the title with the largest CPU time increase (≥ 2% of a core second between two polls) or the only newly released title is chosen. In several titles running at the same time, the selection in marginal cases may be incorrect.
- **Change of game (`game_switch`)**: On the PS5 the old one is finished when another game is started; between the two titles there was an empty poll gap (> 2 s) in the test, so that the old game was saved as `game_exit` (functionally the same result). The `switch` branch is implemented (change between two polls without gap), but was not observed on hardware.
- **`backup_on_crash` is ineffective**: The watcher does not distinguish crash and normal end; a crash triggers like a normal end `backup_on_game_exit`. `get_capabilities` marks it as `"experimental"`.
- **Automatic backup with occupied worker** skipped and logged (`auto_backup_skipped_busy`), not lined (not triggered on hardware).
- **Multiple profiles**: The watcher only knows the title; the automatic backup checks all profiles with the save of this title and secures changed (fingerprint). The multi-profile path has been tested manually (`PPSA01325`, two profiles), not automatically.
- **Change detection** (`only_changed_saves`): Content SHA-256 over the save folder (see BACKUP_FORMAT.md). Reading the Save files for fingerprints costs extra time before backup at very large playing ranges. After updating from 0.20 to 0.2.1, old fingerprints do not fit → per game/profile once, an additional backup is created during the first automatic backup.
- **`compression: false`** is not supported (archives are always ZIP-deflate).
- **`verify_integrity: false`**: New backups are `unverified` (only SHA-256, no ZIP depth test, no mirror CRC, no retention) until `verify_backup` was successful.
- **External `config.json`-processing without GUI**: Hot Reload checks mtime (second resolution) and size; two changes within the same second with the same size can be overlooked. `set_config` is not affected.

## 5. Game list, cover, versions

- **Apps from `/user/appmeta/*/param.json`** (60 s cacht) **plus embedded title DB** (55 Save-Only-Title, `sg_title_db.c`): Homebrew-titles without `appmeta` are missing in `get_games`. Games with a save but without app metadata, appear as `save_only` with name/`concept_id`/Cover from the title DB. Titles that are neither `appmeta` nor in the DB, appear further as "game \<TITEL>
  DB covers the stock from 30.12.2026; new Save-Only titles need a new `tools/gen_title_db.py` + Agent build.
- **`is_game`** = `applicationCategoryType == 0` and `contentBadgeType != 2` (Appmeta) or `kind == 0` (Title DB; Add-on/App = 1/2). Non-games remain visible in `get_games` (with `is_game: false`) for compatibility, the GUI filters them out from the list/statistics/batch backup.
- **`concept_id`** from `param.json`/title DB serves the statistics "Games" (clear main games) and the duplicate detection (e.g. PS4/PS5 versions such as Horizon Zero Dawn/Remastered, GTA VI EU/PS5 versions).
- **Names**: `localizedParameters.defaultLanguage` (usually `en-US`) instead of the first title; bidi and format characters are removed. For games with `defaultLanguage` in Arabic/RTL, the `en-US` localization is preferred; a real RTL representation is not provided.
- **`save_title_id`** read from `titleIdForSharing` in `param.json` (ELDEN RING, GTA V correctly assigned).
- **`game_version`** `contentVersion` is from `param.json` (e.g., `01.000.000`), otherwise `"unknown"`.
- **Cover**: `/user/appmeta/<title>/icon0.png` (PNG) for installed titles; for Save-Only titles, `/v1/icons/<title>` provides an embedded 256×256-JPEG (from public catalogs/store cover/appmeta cover). Missing both → 404/`icon_available: false`. No online query for runtime. `PPSA01721` (GTA V) uses the PS store key art as cover, `PPSA01547` (GTA VI) the icon of `PPSA38500` (same concept).
- **Firmware:** 0.11.0 reports the SDK firmware in `get_status.console.firmware` or `null` if detection fails. Only 14.42 has hardware coverage. Other targeted releases: **should work but untested**.

## 6. Progress, operations, file system

- **Progress Phase-Based**, not bytes accurate: `progress_percent` The following phases are followed: `preparing`, `checking_destination`, `archive_creating`, `verifying_local`, `mirror_uploading`, `mirror_verifying`, `verifying_archive`, `checking_archive`, `restoring`, `post_restore`, `finalizing`); `processed_bytes` The mock is byte-precise.
- **Condition `verifying`/`cancelled`** is not set active; test phases run as `running` with matching `stage`. There is no abort call.
- **One operation at a time** (Backup/Restore/Verify), no queue; history max. 128 operations in RAM, old `operation_id`s are invalid (E014) after restart.
- **File System Error** over `errno` are shown on E002 (ENOSPC), E009 (ENOENT/ENODEV/EROFS) or E099; there is no finer distinction.
- **Repository index only in RAM + `meta.json`**: The engine reads all `backups/*/meta.json` at startup. A manually deleted/completed folder is only visible after payload restart; `payload.zip` loss is recognized as `missing` when listing. Metadata changes by hand (e.g. `created_at`) only work after restart.
- **`get_logs`**: RAM-Ring 400 entries since payload start; file `/data/PS5SaveGuard/logs/saveguard.log` (JSONL, rotation at 2 MB after `.1`). An older course than the ring is only in the file (and there only the last generation if necessary).
- **`access(W_OK)`** is unreliable on the PS5; the agent treats every real big mount as descriptable and reports real write errors. Placeholder mounts under 256 MiB (`/mnt/ext0`, `/mnt/usb0…7` without medium) are not used as target. USB-on/offset is detected without restart (live hot plug tested).

## 7. Recommended next tests (open points)

1. E002: small quota/small volume or artificially reduced memory; backup must fail (or use fallback) with E002 and leave old backups untouched.
2. E009: Pull USB during a long backup (e.g. large game level) → Job `failed` E009, no commit, staging adjusted.
3. Real power failure during recovery → at start up must run `restore_recovery` rollback.
4. Restore to a profile without any existing save (folder is re-created) and subsequent game start.
5. Automatic backup with occupied worker (`auto_backup_skipped_busy`) and game changes directly in a row (adapt if necessary `game_switch` detection).
6. Complete batch restore ("Restore All") and abort in the middle of the restore – destructive, only after explicit consent; so far only the confirmation dialog has been tested.
7. Mirror import with simulated repository loss (move local `backups` folders, restart agent, check `backup_imported`/stock) – do not repeat (0.3.0 run see README/test report) with 0.3.1.

## 8. GUI and auto-updater

- The GUI includes an **automatic updater** for the app image: **Settings → Updates** checks the latest stable GitHub release and offers `PS5-SaveGuard.exfat`. On the first start after installation, an available update is offered automatically.
- The top tab bar shows L1/R1 key hints beside the tabs; they are display hints for the existing L1/R1 tab switching.
- Requirements: ELF loader on `127.0.0.1:9021` (e.g. elfldr/Payload Manager) and ShadowMount+ on `127.0.0.1:10101`; drafts and prereleases are ignored. Details see section 9.

## 9. Installer/First installation 0.7.0 - Limits and requirements

- **Self-contained installer:** `saveguard_installer.elf` embeds GUI image and agent zlib-compressed (about 11.8 MB + 1.0 MB, file about 13 MB) and links no network code. It only needs the ELF loader, kstuff and ShadowMount+; no internet connection is required for installation or repair.
- **Upgrade detection:** when the installer's embedded version is newer than `install.json` (for example installed 0.6.0, installer 0.7.0), it replaces the app image and agent file with its embedded versions instead of skipping. Matching files are skipped. If an old agent process is still running, the replaced agent file takes effect at the next agent start (reboot or autoload).
- **Payload loader and ShadowMount+ required:** The installer starts the agent via the ELF loader at `127.0.0.1:9021` and integrates the image via ShadowMount+ at `127.0.0.1:10101`. If the loader is missing, the files are still installed and logged, but the agent does not start; if ShadowMount+ is missing, the title will not appear. Both are logged in `/data/PS5SaveGuard/installer.log`.
- **No autostart through the system:** Starting means: run `saveguard_installer.elf` via Payload Manager (manually or from its autoload list). Without the jailbreak autoload mechanism no payload starts when the console is switched on; no system mechanisms are changed or bypassed.
- **System notification:** When installation or repair starts, the installer shows "PS5 SaveGuard is being installed. Please wait while ShadowMount+ makes the app available. This can take up to a minute."
- **No automatic app start:** The installer starts only the agent; the app is opened by the user from the home screen. After writing a fresh image it sets `update/offer_update.flag` once so the first app start checks for updates immediately and offers a newer version directly for installation. Later app updates use the internet (Settings -> About SaveGuard).
- **Checks and repair:** Missing files, cut/oversized images (size vs. `eboot.bin`, `sce_sys`), ELF/SHA-256 errors of agent or image (against `install.json` or `agent/saveguard_agent.sha256`/embedded hashes). A structurally valid file without manifest (e.g. from an older state) is adopted and recorded in the manifest; content errors in an image that match neither the manifest nor the embedded checksum lead to reinstallation.
- **No network code:** the installer contains neither libcurl/OpenSSL nor GitHub release parsing. If a file cannot be installed, the existing state is kept and logged; a new attempt is made at the next start.
- **Live test stand (FW 14.42):** 0.6.0 tests (first installation without internet, skip, damaged-image repair, no automatic app start, first-start update offer) are in `LIVE_TEST_REPORT.md` part 8. 0.7.0 tests (upgrade from 0.6.1 files, fresh install, skip, damaged-image repair, no app start, agent 0.7.0 health, first app start checks GitHub latest v0.7.0 with no false offer, update offer from installed 0.6.1 to GitHub release v0.7.0, L1/R1 tab bar screenshot) are in part 9 and `V0.7.0_REPORT.md`. Not played live: clicking the in-app "Install now" button through to `applied.txt` -> `install.json` with a real update (the virtual guest controller did not move focus inside the app; the updater core was tested live on 0.4.9 -> 0.5.0 earlier).

## 10. Game database and regional matching (development)

- **Database source coverage:** `andshrew/PlayStation-Titles` (MIT) has 72,327 title rows including DLC/add-ons, regional editions and entries without region/content ID (9,821 `UNK`); game-like classification and edition labels are heuristics. No region or compatibility is invented for unknown rows.
- **Covers:** only the 55 existing seed icons and a generated placeholder are embedded; other titles use the placeholder or a locally cached `/data/PS5SaveGuard/covers/<TITLE>.jpg|png`. A full cover pack requires a separate rights review.
- **Native re-region of sealed backups (Beta, PS5 only):** implemented clean-room inside the agent (`payload/src/sg_native.c/.h`, Option B, no key extraction, no GPL code) and live-tested on FW 14.42 via console save services. `native_reregion_backup` installs verified PS5 SaveGuard backups under another regional Title ID of the same canonical game; `overwrite:true` creates a full snapshot (`savedata.db.bak`, `target_files/`, `manifest.json`) and `rollback_native_reregion` restores exact rows/files. **Stray PPSA02101 -> PPSA02100** (2 slots), **NFS Unbound PPSA01717 -> PPSA01716** (5 slots, overwrite of a fresh US save with snapshot) and **GTA VI PPSA01547 -> PPSA38500** (4 slots, protected PS5PARAM/CoW) loaded in-game and are stored as `confirmed`; **DIRT5 PPSA01551 -> PPSA01552 is reset to untested by the 0.11 compatibility migration (`dirt5_legacy_incompatible_reset_0_11`): the legacy local incompatible row is removed, there is no blanket block and it is shown as Untested with a warning; it has no confirmed success claim**. Installs always report `technically_installed_unconfirmed` until a separate user-confirmed compatibility record exists; never auto-confirm. `check_reregion`/`get_gamedb_info` now report native transfer (`native_reregion_available`) for qualifying PS5 pairs and `transfer_supported:false` (`compatibility_incompatible`/`not_a_native_reregion_candidate`) for blocked/non-candidate pairs. **Not supported:** PS4 native re-region, firmware matrix beyond 14.42; DIRT5 remains untested/unconfirmed. **GUI integration is now implemented** (`build_gui_fix7.py`): final tab order Übersicht → Spiele → Sicherungen → Re-Region → Protokoll → Einstellungen; Re-Region shows only installed games with on-console saves whose Title ID differs from the installed version (regardless of region; cover, installed region, red different-Title-ID hint; detail with source region, Title-ID, date/time, save size, compatibility and unsupported marking; Portieren only for supported pairs with backup; explicit overwrite, result, in-game confirmation, persistent last-port rollback). Settings has a neutral game-database panel. All new labels are translated into all supported languages. Re-Region layout/wrap and the critical game-selection freeze (caused by unsupported `Date.toISOString()` in the PS5 React runtime) were fixed with epoch-based date formatting, compact labels, focus keys and a render fallback; the rebuilt GUI/installer were installed on FW 14.42 and all six Re-Region games were opened/closed repeatedly without freeze (debug log `/data/PS5SaveGuard/update/gui_reregion_debug.log`). Screenshot capture from PC was unavailable without Remote Play credentials; visual screenshot evidence should be captured from the console Create menu if required. **Save deletion:** Spiele detail now offers `Spielstand löschen` (selected profile or all profiles) via `delete_save_data`, which creates a persistent delete snapshot (`/data/PS5SaveGuard/reregion_safety/delete_…`) before removing rows/directory; `rollback_deleted_save` restores it. Deleting while the game runs is refused; direct DB/file deletion still requires the same reboot/cache caution as other console save operations. Backend delete+rollback was live-tested on DIRT5; full GUI walk-through (delete NFS US save → port EU save → load in game) is the next user test. Porting now shows live progress (agent `get_native_reregion_progress`, polled by GUI: stage/percent/slot counter), Protokoll shows a loading message while logs are fetched, and Re-Region header exposes two top action buttons like Sicherungen (Aktualisieren + Portierung zurückrollen). `tools/reregion_sfo.py` remains the PC helper for **already decrypted** save folders/exports (SFO `TITLE_ID` + both `PARAMS` slots + `chives.json.title_id`).
- **Compatibility:** only manually stored records in `compat.sqlite` can be `confirmed`/`partial`; default is `unknown`. Same game/platform/region pair is never assumed compatible without a record; same Title ID is `identical_version`; platform mismatch is `unsupported`. The user-reported working PPSA01717 -> PPSA01716 decrypted export (NFS Unbound, same account) is documented evidence for that specific pair/context, not an automatic general compatibility guarantee.
- **GUI:** the game database/compatibility APIs, Re-Region tab (installed games with foreign-region saves only), detail view, port dialog, snapshot rollback and neutral game-database settings section are implemented in the rebuilt GUI image (`build_gui_fix7.py`); all new labels are translated into all supported languages. Full six-tab walk-through and GUI error-path visual checks are still open product verification, not missing code.
