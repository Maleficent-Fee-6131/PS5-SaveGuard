PS5 SaveGuard GUI 0.7.0 ("Motion") - fixed6 series (31.12.2026)

File: gui-fixes-v0.7.0/PS5_SaveGuard_GUI_v0.7.0_Motion.exfat
Size: 67,108,864 bytes
CRC32: bc5af217
SHA-256: c4b9b8fcaafcdd83c5b6ead6ca8090b5d7edc7989a75dfcf56e0f5c5c639bbad
Eboot: 41,186,313 bytes, SHA-256 68eaa5634b202127876304456152a64a037463879d2502a3260be6e38da1ed92

Base: gui-fixes-v0.4.0/PS5_SaveGuard_GUI_v0.4.0_Motion.exfat (fixed4); build_gui_fix6.py applies all 0.5.0/0.6.0 changes plus 0.7.0 and embeds updater.elf (SHA-256 c9ebf455bb84ccdcbcc8044d6082af12b41c7ef7975b70c2a85ed27b8a1a6e08) and relauncher.elf (8f4efcb0b77b2c9e0b9ede8c3602ebf1af) in the exfat root. Reproducible (fixed mtimes), both bundles tested with `node --check`.

New in 0.7.0:
- Top tab bar: L1 key cap to the left of Übersicht and R1 key cap to the right of Protokoll, using the same KeyCap component as L2/R2 on the Games tab. The dark blue tab bar is narrowed so the keys flank it (outer row gap 18 px at 1080p, 36 px at 4K); the tab buttons keep their style and flex layout. L1/R1 are display hints; the existing L1/R1 tab-switch handler is unchanged.
- APP_VERSION = 0.7.0 (from the central VERSION file).

Included from 0.6.0:
- First open after an installation: if /data/PS5SaveGuard/update/offer_update.flag exists and the automatic update check finds a newer release, the update dialog opens immediately ("Update auf vX.Y.Z installieren?", Cancel / Install now). The flag is removed; later starts do not open the dialog automatically.
- Updater handover: update/applied.txt (SHA-256 + size) -> install.json after a successful boot; rollback discards applied.txt.
- Automatic self-update from the latest stable GitHub release, "Über SaveGuard" as the first Settings panel, backup navigation, status/footer messages, abortable GET for update queries.

Components (version 0.7.0):
- Agent 0.7.0: payload/dist/ps5_saveguard_agent.elf, 1,212,408 bytes,
  SHA-256 416def8c96fe3198ff564a18c0e64aa335e83c09a855a9005a834616ab46c9fd
- GUI 0.7.0: gui-fixes-v0.7.0/PS5_SaveGuard_GUI_v0.7.0_Motion.exfat, 67,108,864 bytes, CRC32 bc5af217,
  SHA-256 c4b9b8fcaafcdd83c5b6ead6ca8090b5d7edc7989a75dfcf56e0f5c5c639bbad
- Installer 0.7.0: installer/dist/saveguard_installer.elf, 12,993,776 bytes,
  SHA-256 63b235c07011a016a9e6ec8c9afdc952de4c4fd97c6fb845650c8f8582f1ac40
  (self-contained: GUI image + agent zlib-compressed embedded, no curl/OpenSSL/network code; never starts
  the app, starts only the agent, requests ShadowMount+ scan after a fresh/repair image and sets
  update/offer_update.flag; shows the system notification "PS5 SaveGuard is being installed. Please wait
  while ShadowMount+ makes the app available. This can take up to a minute." when installation starts;
  upgrades older installed files when the embedded installer version is newer)

Screenshots:
- screenshots/v070_uebersicht_l1_r1.jpg - overview with the new L1/R1 tab bar (Backend 0.7.0, 71 verified backups)
- screenshots/v070_update_angebot_v070.jpg - first-start update offer from installed 0.6.1 to GitHub release v0.7.0

Tests:
- Python tests OK (1 skipped), node --check both bundles OK, reproducible build.
- Live (PS5 FW 14.42): see LIVE_TEST_REPORT.md part 9 and V0.7.0_REPORT.md.
