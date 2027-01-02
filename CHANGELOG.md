# Version history

## 0.12.0 - release candidate (unreleased)

- **Activity and PC adapter:** the agent never counts SaveGuard's own application title (`PPSA99187`) or already persisted self entries as a game. A single low-CPU poll of a still-present game no longer ends its session; two consecutive quiet polls still close it. The optional Python PS5Upload adapter no longer crashes when a save folder has the ID of an installed app with a different declared save folder; unassigned folders are never merged and backup/restore use only the declared folder.
- **Deletion protection:** failed writes leave protection unchanged. Background jobs preserve current protection. Failed folder deletion keeps the index entry and mirrors; list allocation failure returns an RPC error.
- **Sync and feedback:** fixed invalid cursor responses, moderation races, snapshot revisions and normalized version acknowledgements. Added opt-in deletion markers for moderated community rows (apply the updated Worker schema first). Bounded cursor walks and skipped redundant empty uploads. An unreliable post-transfer counter requires a fresh baseline before rating.

- **Backup index:** removed the fixed 1024-entry cap; the in-memory index grows dynamically. Automatic backups that cannot be queued because the worker is busy are deferred and retried after the current job. Notes accept up to 300 Unicode characters and are stored without silent truncation.
- **Community sync:** export is cursor-paginated (`after_id`) and the GUI sends every pending page even when leading rows are rejected. Text fields use the same ASCII trim and UTF-8 byte limits in agent and Worker. The Worker validates real calendar dates, real UTF-8 body size, known same-game PS5 Title-ID pairs, adds a durable per-client D1 rate limit, paginates snapshots (`limit`/`cursor`), and provides an `ADMIN_TOKEN`-protected moderation delete route.
- **Re-Region GUI:** the port intent is persisted before the native call, survives timeouts/process loss and is shown with an unknown-result warning after restart; the target launch baseline is read fresh after a successful install; corrupt `saveguard-last-port.json` is reported with retry and lossless backup/restart actions.
- **Build/reproducibility:** source ZIP includes the required v0.4.0 base EXFAT and normalizes text line endings. Includes the changes from the unpublished 0.11.1 QA builds.

## 0.11.0 - 2027-01-01

### Firmware compatibility
- **14.42:** tested on hardware. **13.60, 14.00, 14.10, 14.20, 14.22, 14.23 and 14.40:** **should work but untested**. One installer for all listed versions. Compatible prerequisites are required.
- Settings → About SaveGuard and `get_status` now show detected firmware and test coverage. The activity watcher accepts variable record sizes and skips incomplete samples to avoid spurious game exits.
- Added a build command that checks the shared SDK startup object and rebuilds all components together.

### Re-Region and community sync
- Successful transfers now require closing SaveGuard through an explanatory dialog. Launch the target game manually, load the save, then reopen SaveGuard. New transfers require a detected launch of the target Title ID before positive or negative feedback is available.
- Explicit reports sync online; offline reports stay queued. “Not tested in game” makes no compatibility claim. Mixed server responses now apply accepted reports and keep rejected ones pending. Added revision bounds and database error handling.
- Confirmed Ghost of Tsushima US `PPSA02225` → Asia `PPSA03210` in gameplay on 14.42, with 12 slots transferred. Fixed stale transfer progress and profile display in the feedback dialog.

## 0.10.6 - 2027-01-01

### Console profile names
- SaveGuard now shows the local PS5 profile name set on the console instead of `user_1b651ec6` style IDs. The name is read from the console profile cache (`online.json`, the name the PS5 home screen shows), with the user-service name as fallback and the old ID only when no name can be read.
- Profile names appear in the game detail profile list and picker, the active profile, backup cards, backup details, search, restore/delete confirmations and batch reports. The backend still receives and uses the stable profile ID, and existing backups, configuration and manifests are unchanged.

### Safe update handoff
- The updater no longer kills an unidentified `payload.elf` by process name. Diagnostics on FW 14.42 showed that the file-descriptor ownership lookup is unavailable there, so the legacy-agent name kill was removed.
- The updater hands the complete update to the release installer, which verifies and replaces both files, stores a confirmation and uses the loopback restart endpoint only where the running agent supports it. If an old 0.9.1 agent still answers, the installer records that a console restart is required.
- In that case the updater shows a clear restart toast and does not reopen SaveGuard. If the matching new agent is confirmed, it shows the 20-second toast and waits 20 seconds before a single launch attempt, only after ShadowMount+ reports the image as complete and available. Failed updates do not reopen the app.
- Automatic GUI repair records its guard only after the guard file is confirmed written.

## 0.10.5 - 2027-01-01

### Correct update notification and reopen timing
- The opening toast before SaveGuard closes says **“SaveGuard Update in progress. This can take up to a minute. Please wait.”**
- As soon as the installer has started the new agent, the updater shows **“Please wait 20 seconds, SaveGuard is updating and will open the app once it's finished.”** and waits 20 seconds before opening the SaveGuard app again.
- Includes the 0.10.4 fix for variable-length PS5 process records, so automatic completion from 0.9.1 finds and stops the legacy agent and updates the backend to the same version as the GUI.

## 0.10.4 - 2027-01-01

### Legacy agent detection fix
- The PS5 process list uses variable-length kernel records. The updater now advances by each record's own length when locating a legacy 0.9.x `payload.elf`, so the automatic update from 0.9.1 completes and restarts the agent.
- Includes the 0.10.3 update toast, 20-second reopen delay, loop guard and same-version installer agent replacement.

## 0.10.3 - 2027-01-01

### Legacy agent update fix
- Automatic completion also handles agents older than 0.10.0 whose `/health` response has no PID. The updater identifies the single remaining `payload.elf` process after excluding itself and refuses to guess if the target is ambiguous.
- A failed automatic completion no longer causes a relaunch loop. The app records the attempt for that GUI/agent pair and stops retrying automatically; the error remains visible and a manual update remains possible.
- The update toast now says **“Please wait 20 seconds, SaveGuard is updating and will open the app once it's finished.”** After the installer finishes, SaveGuard waits 20 seconds before reopening the app to avoid early-launch errors.

## 0.10.2 - 2027-01-01

### Complete in-app updates
- In-app updates now download the release's `saveguard_installer.elf` and let it update the GUI image and background agent together. The updater shows **“SaveGuard Update in progress. This can take up to a minute. Please wait.”** before SaveGuard closes.
- The updater stops the previous agent, starts the release installer through the ELF loader, waits for the matching agent version and opens SaveGuard again. This also covers older agents without the restart endpoint.
- If an automatic update from an older version leaves the GUI newer than the agent, the new GUI detects the mismatch and automatically completes the update through the full installer.
- The image-only update path remains as a fallback for simple update manifests that do not provide an installer asset.

## 0.10.1 - 2027-01-01

### Backup and restore safety
- Failed restore rollbacks keep the recovery journal and old save copy until the rollback succeeds. Restores and native rollbacks do not overlap, and native rollbacks reject a running game or active operation.
- Safety backups made before a restore are always verified, even when automatic integrity checking is disabled.
- Weekly and monthly retention ignores incomplete backups. Missing mirrors on connected drives can be repaired, including a destination that failed when the backup was created, and a missing local backup file can be restored from an external copy.
- Imported archives are checked by SHA-256 and ZIP integrity before being marked verified.
- Automatic backups deferred by a busy job run afterwards. Already-complete backup targets are not copied again after a temporary drive failure, and changed-save detection only treats complete backups as duplicates.
- A full 1,024-entry backup index refuses new backups with `E002` instead of saving an entry that the console cannot list.

### Interface and notifications
- Restore-all preview is read-only, avoids restoring two backups to the same save folder and profile, and rechecks changes before starting.
- Partial batch backups are reported separately from failed backups.
- The notification setting now controls console toasts: all events, failures and incomplete backups only, or none. Batch backups remain silent.
- Automatic backup status uses the triggers the console actually supports and distinguishes a working target from missing targets. The ineffective crash backup switch is hidden on the console.
- Backup repair is available for failed initial mirrors, and the UI warns when GUI and agent versions differ.

### Compatibility and service
- Community compatibility sync sends at most 50 reports per request, continues with the next batch, and shows failures.
- The installer leaves the installation unchanged if ShadowMount+ does not confirm that the old image was released.
- The local Python HTTP service consumes unknown request bodies before responding, avoiding connection resets under Windows.

## 0.10.0 - 2027-01-01

- Various UI bug fixes
- Batch backups (`Alle sichern`) no longer show repeated system toasts; single, automatic and restore-safety backups keep their notifications

## 0.9.1 - 2027-01-01

**The overview now shows whether automatic backup is really active – and on which drive.**

### Changed

- Replaced the misleading overview line "Handlungsbedarf: Aktiv" with **"Automatische Sicherung"** and an explicit state, so the card no longer looks like user action is required while everything is healthy.
- When automatic backup is genuinely active, the line reads **"Aktiv (M.2)"** or **"Aktiv (USB)"** for the destination backups are actually using, including an active fallback target.
- If the selected destination is missing (Automation enabled, no fallback available), the line now shows in red **"Inaktiv (USB nicht vorhanden)"** or **"Inaktiv (M.2 nicht vorhanden)"**.
- No drive suffix is shown while automatic backup is paused, disabled, missing triggers, or configured for local/internal storage only. Those states keep their distinct messages.
- Added translations for both new status templates in all supported GUI languages.

### Verification

- Offline GUI tests cover active M.2, active USB, active fallback, missing USB, missing M.2, paused, disabled, no trigger and local-only states on both display bundles.
- Existing backup data, configuration and compatibility records are unaffected by this release.

## 0.9.0 - 2027-01-01

**Re-Region (Beta) with persistent in-game feedback, safer restarts after image changes, and a leaner release pipeline.**

### Highlights

- **Re-Region is Beta:** the GUI, About panel, documentation and API now consistently label native Re-Region as Beta. About SaveGuard includes a focusable Re-Region note reminding users that in-game success is never assumed.
- **Post-port feedback survives app restarts:** after a port, `saveguard-last-port.json` stores the open test question. Close SaveGuard to try the ported save in the target game; on the next start SaveGuard shows the result and asks whether the save worked.
- **Three explicit answers:**
  - **Confirmed in game** records a confirmed user report in the local compatibility database.
  - **Did not work** records an incompatible report.
  - **Not tested in game** closes this question without writing any compatibility claim. It is the focused default.
- **No silent data loss:** if a local save fails, SaveGuard shows the problem instead of reporting success. **Retry** writes locally again without resending a compatibility report that may already have reached the agent.
- **Multiple open questions are kept:** completing another port no longer replaces an earlier unanswered question. Each question can be postponed or resolved independently; a transfer without a snapshot can still be answered. Rollback remains bound to the last port and its original snapshot.

### Added and improved

- Bundled offline game database documented in the README: 19,373 games and 72,327 regional releases. User compatibility results live separately in `compat.sqlite`, which is never overwritten by catalogue updates.
- Documented the games tested in-game so far in [docs/reregion-tested-games.md](docs/reregion-tested-games.md): Stray (EU `PPSA02101` → US `PPSA02100`), Need for Speed Unbound (EU `PPSA01717` → US `PPSA01716`) and Grand Theft Auto VI (`PPSA01547` → `PPSA38500`). DIRT5 remains marked incompatible/blocked; Sackboy is only technically tested, not confirmed in-game.
- Blocked Re-Region pairs now show readable, translated reasons instead of internal codes such as `not_a_native_reregion_candidate` or `compatibility_incompatible`.
- Successful feedback now replaces the open question with a clear saved status, so a confirmed port is no longer shown alongside “Confirmed in game: No”.

### Fixed

- **Startup after manual image replacement or rollback:** the updater now requests a forced ShadowMount+ scan. The relaunch helper retries transient launch error `0x80940033` up to twice. In hardware testing, a forced scan and registration check before launching allowed every first start to succeed; this is not a guarantee for unrelated launch failures.
- **Release packaging:** `tools/prepare_release.py` includes only the installer, EXFAT image, source ZIP and `SHA256SUMS.txt`. It refuses an output directory containing extra files, so the full development snapshot is no longer produced by default.
- **Update and install documentation:** the README points to **Settings → Updates** (not About), and installer links and embedded-version text are accurate.
- **Query polling:** a successful feedback submission invalidates cached Re-Region checks, so the compatibility display refreshes immediately.
- **Translations:** all new interface strings, including failure messages and the explicit test question, are translated in all ten supported GUI languages.

### Compatibility notes

- API migration: `experimental` in `get_gamedb_info.reregion` and supported `check_reregion.native_transfer` responses is now `beta`; `get_native_info` uses `beta_available` instead of `experimental_available`. The `stage` value is now `product_beta_overwrite_snapshot`. Clients reading the old fields must migrate; see [API.md](API.md).
- The separate experimental crash-backup setting is unchanged.
- Compatibility reports stay on the console and are not uploaded automatically. The local database grows only through explicit user reports after testing.
- A trapped error in the local feedback file now prevents transfers and rollback from overwriting that file. Missing optional fields no longer block answering a question.
- The previous 0.8.1 tag was a local, unreleased preview. **0.9.0 is the public release that replaces it**; no 0.8.1 release asset is published.

### Testing and assets

- Automated GUI checks: 44 groups plus 37 probes and 48 special cases per 1080p and 4K bundle; negative controls pass.
- Python suite: 122 tests, 121 passed, 1 skipped. `tools/verify_examples.py` passes.
- Real PS5 (firmware 14.42): final GUI image verified with the existing agent; durable feedback flow, restart, neutral dismissal, blocked report and metadata reasons verified with isolated test data or hardware controls as documented in [V0.9.0_REPORT.md](docs/reports/V0.9.0_REPORT.md). Actual confirmation/failure writes, local disk faults and the complete automatic updater chain were verified offline, not on the console.
- Release assets: `saveguard_installer.elf`, `PS5-SaveGuard.exfat`, `PS5-SaveGuard-0.9.0-source.zip`, `SHA256SUMS.txt`.

## 0.8.0 - 2027-01-01

**Agent 0.8.0 + GUI 0.8.0 + Installer 0.8.0 - automatic save backups without a PC, Beta native Re-Region, game database and safer save management.**

### Highlights

- **Automatic save backups** run on the console without a PC. SaveGuard watches game sessions, detects changed saves and backs them up to M.2, USB or internal storage according to your schedule and retention settings.
- **Native Re-Region (Beta)** adds a Re-Region tab for installed games with saves under a different Title ID. Supported PS5 save pairs can be ported directly on the console, with progress display, explicit overwrite confirmation, safety snapshots and rollback. Compatibility is never confirmed automatically.

### New features

- **Game database:** offline catalog with 19,373 games and regional releases, covers with seed icons and fallback placeholders, a Settings database panel, and compatibility tracking.
- **Save porting:** Re-Region tab with regional matching, detail view, multi-slot native port, progress stages, last-port rollback and a confirmation flow for in-game testing.
- **Save deletion:** delete saves for one profile or all profiles from the Game detail screen, with confirmation, a persistent snapshot and backend rollback support.
- **Save management GUI:** search and filters for games and backups, paged restore/delete/update previews, external backup search, protected/problem filters, clear storage and automation status cards, and a redesigned Settings screen with inline save confirmation and retry.
- **Localisation:** all new interface text is available in the ten supported languages.

### Fixes and reliability

- Restore and delete previews are pinned to a snapshot of the displayed backup list; changed lists, protected backups and unverified/missing files are handled safely.
- Batch restore, backup and delete operations report per-item results and stop safely on timeout or serious errors. Cancelling during an active item no longer starts the next one.
- Improved focus restoration after dialogs, filters, profile menus and asynchronous actions, plus safe focus handling for destructive actions and paged previews.
- Fixed offline handling: reconnect actions instead of stale loaders, correct focus on empty game lists, and settings that remain usable after a connection timeout.
- Fixed the About panel so its content can be reached with a controller.
- Fixed date formatting on the PS5 JavaScript runtime, cover fallbacks, backup-list consistency and stale status messages.
- The updater preserves existing `install.json` fields such as agent checksum and size. Installers embed and verify the matching GUI and agent.
- SaveGuard itself can be excluded from automatic backups with `PPSA99187` in `excluded_games`; this is a local setting and must be restored after a configuration reset.

### Testing and limits

- Automated coverage: 42 GUI groups, 37 additional probes and 48 special cases per display bundle, plus 122 Python tests (121 passed, 1 skipped).
- Real PS5 tests (FW 14.42, Remote Play 1080p) covered all tabs, live update, full backup/restore/delete runs with prior safety copies, save deletion and recovery, native porting and rollback, offline/reconnect behavior and controller navigation.
- Physical 4K output, isolated HDMI frame-rate measurement and provoked power-loss/storage-removal cases remain open. See [KNOWN_ISSUES.md](KNOWN_ISSUES.md) and the test reports linked from [README.md](README.md).

### Release assets

- `saveguard_installer.elf` - self-contained installer with embedded GUI and agent.
- `PS5-SaveGuard.exfat` - app image for the in-app updater and manual installation.
- `PS5-SaveGuard-0.8.0-source.zip` - sources, build scripts and documentation.
- `SHA256SUMS.txt` - checksums for all release assets.

## 0.7.0 - 2026-12-31

**Agent 0.7.0 + GUI 0.7.0 + Installer 0.7.0 - L1/R1 tab-bar hints and installer upgrade detection.**

### GUI 0.7.0 (`gui-fixes-v0.7.0/PS5_SaveGuard_GUI_v0.7.0_Motion.exfat`)
- Top tab bar now shows **L1** left of Übersicht and **R1** right of Protokoll, in the same key-cap style as L2/R2 on the Games tab. The dark blue tab bar is narrowed so the keys flank it cleanly.
- `APP_VERSION = 0.7.0`; 67,108,864 bytes, CRC32 `bc5af217`, SHA-256 `c4b9b8fcaafcdd83c5b6ead6ca8090b5d7edc7989a75dfcf56e0f5c5c639bbad`.

### Agent 0.7.0
- Version **0.7.0** (1,212,408 bytes, SHA-256 `416def8c96fe3198ff564a18c0e64aa335e83c09a855a9005a834616ab46c9fd`); RPC methods and backup format unchanged.

### Installer 0.7.0 (`saveguard_installer.elf`)
- 12,993,776 bytes, SHA-256 `63b235c07011a016a9e6ec8c9afdc952de4c4fd97c6fb845650c8f8582f1ac40`; embeds the 0.7.0 GUI image and agent.
- **Upgrade detection:** when the installer's embedded version is newer than `install.json` (e.g. installed 0.6.0, installer 0.7.0), it replaces the app image and agent file with the embedded versions; matching 0.7.0 files are still skipped. The app is never started. An old running agent process keeps running until the next agent start (reboot/autoload), at which point the new file is used.

### Tests
- 102 Python tests OK (1 skipped), `tools/verify_examples.py` OK, `node --check` both bundles OK, `prepare_release.py --verify` OK.
- Live (PS5 FW 14.42): fresh install with installer 0.7.0, skip, upgrade from 0.6.1 files, damaged-image repair, no automatic app start, agent 0.7.0 health, 71 backups verified and config preserved, first start checks GitHub latest v0.7.0 with no false offer, update offer from installed 0.6.1 to GitHub release v0.7.0. Details: `LIVE_TEST_REPORT.md` part 9, `V0.7.0_REPORT.md`.

## 0.6.0 - 2026-12-30

**Agent 0.6.0 + GUI 0.6.0 "Motion" (fixed6) + Installer 0.6.0 - automated initial installation with check, skip with valid installation, clean only temporary files and receive user data.**

### Installer `saveguard_installer.elf` (new, phase 3)
- New PS5 payload `installer/dist/saveguard_installer.elf` (release asset `saveguard_installer.elf`, 12,993,736 bytes, SHA-256 `7f9a033d5eea82fa63cb2d74d9a53fa6cf4467dfa172f8b3b295014d9472e822`), built with `installer/build_installer.py` (LLVM/SDK; zlib only, no libcurl/OpenSSL, no network code). Self-contained: GUI image and agent are embedded zlib-compressed. Entry point of the first installation: manually via Payload Manager/ELF loader or in its autoload list. Details: `INSTALLER.md`.
- **Test at start:** exFAT image `/data/homebrew/PS5-SaveGuard.exfat` (boot sector, file size == VolumeLength x BytesPerSector, root directory with `eboot.bin` + `sce_sys`, SHA-256 against `/data/PS5SaveGuard/install.json` or the embedded checksum) and agent ELF `/data/PS5SaveGuard/agent/saveguard_agent.elf` (ELF magic + SHA-256 vs. `agent/saveguard_agent.sha256` or embedded checksum).
- **Valid installation -> installer completely skipped:** no write access to image/agent, no `scan`; only ensure the agent (start it with the ELF loader `127.0.0.1:9021` if necessary and wait for `/health`). **The app is never started automatically** - not even from the autoload list; it is opened from the home screen.
- **Missing/damaged/incomplete -> one-time installation:** unpacks the embedded GUI image and agent, verifies SHA-256 and size, writes atomically (`fsync`, rename), records `install.json` + `agent/saveguard_agent.sha256`, removes only its own temporary files. Start only the agent (the app is not started). If the image was written: ShadowMount+ `scan` (register the title) and `/data/PS5SaveGuard/update/offer_update.flag` (update offer on the first app start). Error -> log entry, no half installation, existing files unchanged; next start tries again.
- **System notification:** when installation or repair starts, the installer shows a short PS5 notification: "PS5 SaveGuard is being installed. Please wait while ShadowMount+ makes the app available. This can take up to a minute."
- **User settings/backups untouched:** `config.json`, `backups/`, `agent_token.txt`, update state remain; created/updated only `/data/homebrew/PS5-SaveGuard.exfat`, `/data/PS5SaveGuard/agent/*`, `install.json`, `installer.log`.
- **Unique/robust:** loopback lock port 34198 against double start; the installer ends after success (no continuous run); in regular operation only the agent and the user-opened app run.
- **Live test fix:** the root directory check sought stream extension entries with type `0x40` instead of `0xC0` and classified valid images as incomplete; fixed and confirmed live with skip and damage test.
- **Build history:** earlier 0.6.0 development builds also contained an online bootstrap (`saveguard_bootstrap.elf`) and a separate self-contained installer (`saveguard_offline_installer.elf`). The online bootstrap was removed and the self-contained installer was renamed to `saveguard_installer.elf` for the final release.

### GUI 0.6.0 "Motion" - fixed6 (`gui-fixes-v0.6.0/PS5_SaveGuard_GUI_v0.6.0_Motion.exfat`)
- **Update offer on the first start after installation:** If `/data/PS5SaveGuard/update/offer_update.flag` exists (written by the installer after writing a fresh image), the app checks the update source immediately on startup; if a newer version is found it opens the dialog "Update to vX.Y.Z installieren?" (Cancel / Install now) automatically and removes the flag file. Without a newer version the flag is removed; if the check fails offline the flag stays for the next start. Later starts do not open the dialog automatically.
- Includes the automatic updater from GitHub releases, "About SaveGuard" at the top of Settings and backup navigation; `APP_VERSION = 0.6.0` (SHA-256 `ebc6375f5d0015339fa7cc29105d716d560ceb95824e413563d4035d49437bac`, CRC32 `5ccddac8`).
- **Updater integration with the installer:** When taking over an update, the updater writes `update/applied.txt` (SHA-256 + size of the new image); the version successfully launched after the update writes `/data/PS5SaveGuard/install.json` (`version`, `exfat_sha256`, `exfat_size`, plus `agent_*` fields from the existing manifest) and removes `applied.txt` (rollback discards `applied.txt`), which keeps the installation check consistent after in-app updates.

### Agent 0.6.0
- Version **0.6.0** (SHA-256 `9076974c0572f02f12cb35050abe2bf0498894b544b7d92129b7d3ef549ae2db`); default `update_url` = GitHub latest API; RPC methods (18) and backup format unchanged.

### Tests
- Python tests OK (1 skipped; installer embedded-hash and network-code checks, release assets, host test for the JSON/hash helpers), `tools/verify_examples.py` OK, `node --check` both bundles OK, `prepare_release.py --verify` OK.
- Live (PS5 FW 14.42): first installation with the self-contained installer without internet (embedded image + agent, SHA-256/size, manifest, agent start, ShadowMount+ `scan`, **no app start**; 112 backups and settings preserved); skip with valid installation; damaged image detected and repaired; no automatic app start on skip and fresh installation; update offer on the first app start with a local 0.7.0 test manifest (dialog appears automatically, second start without dialog). Details: `LIVE_TEST_REPORT.md` part 8.

## Earlier development

- Versions 0.1.0 to 0.5.0 were internal development builds (on-console agent, automatic backups, GUI with auto-updater). They were not published as public releases; **0.6.0 is the first public release**.
