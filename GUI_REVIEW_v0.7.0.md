# Review / Implementation: PS5 SaveGuard 0.7.0 - L1/R1 tab-bar hints (31.12.2026)

Continuation of 0.6.0. Result: Agent **0.7.0** (`payload/dist/ps5_saveguard_agent.elf`, 1,212,408 bytes, SHA-256 `416def8c96fe3198ff564a18c0e64aa335e83c09a855a9005a834616ab46c9fd`), GUI **0.7.0** (`gui-fixes-v0.7.0/PS5_SaveGuard_GUI_v0.7.0_Motion.exfat`, CRC32 `bc5af217`, SHA-256 `c4b9b8fcaafcdd83c5b6ead6ca8090b5d7edc7989a75dfcf56e0f5c5c639bbad`), **Installer 0.7.0** (`installer/dist/saveguard_installer.elf`, 12,993,776 bytes, SHA-256 `63b235c07011a016a9e6ec8c9afdc952de4c4fd97c6fb845650c8f8582f1ac40`), central `VERSION` = `0.7.0`.

## What changed in 0.7.0

- **Top tab bar:** the tab row is now flanked by the same `KeyCap` hint used for L2/R2 on the Games tab: **L1** to the left of **Übersicht** and **R1** to the right of **Protokoll**. The dark blue tab bar is narrowed so the two keys sit beside it (outer row gap 18 px at 1080p, 36 px at 4K); its tabs keep the same style and flex layout. `L1`/`R1` are display hints only - the existing L1/R1 tab-switch handler in `onAction` is unchanged.
- **Version:** `APP_VERSION`, agent, installer, `install.json` and release assets are 0.7.0; the GUI image is built from the fixed4 base by `gui-fixes-v0.7.0/build_gui_fix6.py` with `VERSION` from the repository root and both bundles `node --check`-tested.
- **Installer upgrade detection:** when the embedded installer version is newer than `install.json` (e.g. installed 0.6.0, installer 0.7.0), the installer replaces the app image and agent file with its embedded 0.7.0 assets instead of skipping them. Matching 0.7.0 files are still skipped; the app is never started. If an old agent process is still running, the replaced agent file takes effect at the next agent start (reboot/autoload).
- **Included from 0.6.0:** single self-contained `saveguard_installer.elf` (embedded GUI image + agent, no network code, system notification while installing, ShadowMount+ scan, `offer_update.flag`), no automatic app start, first-start update offer, automatic GitHub updater, `applied.txt` -> `install.json` handover, About SaveGuard at the top of Settings, backup navigation.

## Tests

- **Automated:** 102 Python tests OK (1 skipped), `tools/verify_examples.py` OK, `build_gui_fix6.py` reproducible (same image hash), `node --check` both bundles OK, `prepare_release.py --verify` OK.
- **Live (FW 14.42):** see `LIVE_TEST_REPORT.md` part 9 and `V0.7.0_REPORT.md`. Passed: update offer from installed 0.6.1 to GitHub release v0.7.0 (dialog, changelog, flag consumed), installer 0.7.0 upgrade/skip/fresh install/damaged-image repair, agent 0.7.0 health, 71 backups verified and config preserved, no automatic app start, first app start after install checks GitHub latest and reports up to date, new L1/R1 tab bar rendered in the 0.7.0 image. Not played live: clicking the in-app "Install now" button through to `applied.txt` -> `install.json` (the console's virtual guest pad did not drive focus inside the app; the updater core was tested live on 0.4.9 -> 0.5.0 earlier).

## Documentation

`INSTALLER.md`, `KNOWN_ISSUES.md` section 9, `README.md`, `CHANGELOG.md`, `BUILD.md` section 1c, `CONFIG.md`/`API.md`, `LIVE_TEST_REPORT.md` part 9, `V0.7.0_REPORT.md`.

## Boundaries

See `KNOWN_ISSUES.md` section 9: ELF loader + ShadowMount+ required; no system autostart (Payload Manager autoload/manual); no network needed for installation/repair; the installer is about 13 MB and runs only during startup/installation. The installed 0.7.0 app requires the background agent to be running for backups.
