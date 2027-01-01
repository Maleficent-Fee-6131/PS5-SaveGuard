PS5 SaveGuard GUI 0.7.0 - Re-Region tab and game-database UI (31.12.2026)

Built by build_gui_fix7.py on top of build_gui_fix6.py (fixed4 base, both 1080p A and 4K C bundles).
The resulting image is gui-fixes-v0.7.0/PS5_SaveGuard_GUI_v0.7.0_Motion.exfat (67,108,864 bytes).

Included GUI changes:
- Tab order left to right: Übersicht, Spiele, Sicherungen, Re-Region, Protokoll, Einstellungen.
  The existing Spiele tab is unchanged.
- Re-Region tab shows ONLY games that are (1) currently installed on the console, (2) have at least
  one save on the console for the same game with a DIFFERENT Title ID than the installed version
  (regardless of region - i.e. everything the PS5 does not link automatically), and (3) that save
  is on the console. Saves with the same Title ID as the installed game do not make a game appear;
  a game with both matching and different-ID saves is still shown.
- Each card: cover, game name, installed region, red highlighted hint
  "Spielstände mit anderer Title-ID vorhanden: <regions>" (or the localized equivalent).
  Empty state: "Keine Spielstände mit abweichender Title-ID gefunden."
- Detail view (selected directly on console): installed region as target region, list of
  different-Title-ID saves with source region, Title-ID, date/time, save size, compatibility
  status, optional user id, clear marking of unsupported conversions, and a Portieren action only
  for supported pairs with an available backup. No automatic save change or deletion; overwrite
  still requires explicit confirmation and creates the backend snapshot.
- Port dialog retains target/overwrite/result/in-game-confirmation flow and calls the single agent
  ELF (`native_reregion_backup`, `set_save_compatibility`, `rollback_native_reregion`).
- Last transfer snapshot and rollback action are shown only in the Re-Region tab.
- Settings tab (now index 5) keeps backup/settings/connection panels and adds a neutral
  "Spiele-Datenbank" panel (info, reload_gamedb, clear_cover_cache) without region hints.
- All new texts are translated into all supported languages (de, en, fr, es, it, pt, nl, pl, tr, ru).
- Existing backup/restore, settings, updater and L1/R1 navigation behavior preserved; both bundles
  pass node --check after patching.

Bugfixes (Re-Region follow-up, 31.12.2026):
- Layout: Re-Region cards use a top-aligned cover + flexible text column (minWidth 0, flexShrink),
  minHeight 244, padding 22, wrapped red hint inside a flex child; compact wording
  "Installierte Region: EU" / "Abweichende Spielstände: US, ASIA" (translated in all languages).
- Critical freeze on selecting a game: root cause was `new Date(...).toISOString()` in the detail
  view (and in the debug logger) - the PS5 React JS runtime does not provide a working
  `Date.prototype.toISOString`, so rendering the detail threw and froze the app. Replaced all uses
  with the existing UTC epoch formatter (`fmtEpoch`-based helpers). Added render try/catch fallback,
  check error state/timeout text, focus keys and autoFocus back button, ScrollView remount on
  detail/port transitions, and debug log file `/data/PS5SaveGuard/update/gui_reregion_debug.log`.
- Final live verification on FW 14.42: after a clean reboot all six Re-Region games (DIRT5,
  ELDEN RING, NFS Unbound, Sackboy, Stray, GTA VI) opened their detail view and returned via back
  without freeze or error; app stayed at 60 fps. Test hook was removed from the final image.
- Final image: SHA-256 cf16d56715ad4e748200b1a74646341bff1bba0cf4d2629b87467dbb4471610f
  (CRC32 82debb56; eboot ae0612ea36b8f3c4facf6c33fe1bc2613393b42a960e4da079e2753cb5e906d0);
  installer 14,959,856 B SHA-256 63e4ae0a6bb1a1e9db17c60828bad5193e38c38c6e6d21cb249142ad3e0e3d0e.

Save deletion addition (later same day):
- Spiele detail adds "Spielstand löschen" (selected profile or all profiles) with confirmation dialog;
  calls delete_save_data (platform PS5/PS4) which snapshots savedata.db + target save dir under
  /data/PS5SaveGuard/reregion_safety/delete_* before deleting rows + files; backend
  rollback_deleted_save restores the snapshot. New labels translated in all 9 languages.
- Current image SHA-256 eefc064e4ff32d00bcca1d7b4a671ae2a3473f1bd2c3e7059b5cfae5e1e26803
  (CRC32 a155556e; eboot 6e73ac644e487fa18f1786607ecb20ca7a5c095a0eeb1304ae401112f4b6c0c2);
  agent 5,081,792 B SHA-256 fc5a9c40b4b603e841233c61d79a32926c9a6684f1b2ac1dcc4d97acab9c79d2;
  installer 14,959,856 B SHA-256 1d35b0d9ff3949bceec7675a19d84f034df5d30819706f171737323a9c622885.

Progress + protocol + Re-Region top actions (later same day):
- Porting progress: agent `get_native_reregion_progress` (prepare/extract/patch per slot/snapshot/install/finalize/done/error + percent/step/total); GUI polls concurrently in runPort and shows ProgressTrack + percent + translated stage + slot counter.
- Protokoll tab shows "Protokolle werden geladen …" when opened until logs arrive.
- Re-Region list header has two top action buttons like Sicherungen: "Aktualisieren" and "Portierung zurückrollen" (disabled if no last snapshot), with focus navigation to/from the first card; last-port details moved to header hint.
- Current image SHA-256 476429a2098f4b3c9db734a10294a34f1aeedfa2f1501225249639042bfaccc6
  (CRC32 066a2db6; eboot c284303b30ec7d0b0942236f05e57f8b6a1305b0437ce2c55db31e114581f5d4);
  agent 5,082,056 B SHA-256 58b7602fbc93725adb469ed61f6a7fe47c8d025f57a59f9ef903f12c828e6fbd;
  installer 14,976,240 B SHA-256 ff4156ae013830b377a3d0a5ba95ecfa814bbbdecc8b5b8828b502136dcabcf6.


GUI audit fixes (31.12.2026, findings 01-58 except 21 as requested):
- All 58 audit findings except 21 were addressed in build_gui_fix7.py on top of the fix6 base.
  Finding 21 (region filter) stays on the user's requested "different Title-ID" rule.
- Generator now minifies both JS bundles with esbuild (required; see BUILD.md; `ESBUILD` or npm esbuild).
- New offline acceptance tests: tools/gui_audit_check.cjs + tools/gui_audit_tests.cjs + tests/test_gui_audit.py.
  36 test groups pass for A and C; full report in docs/gui-audit-report.md.
- Console self-test on the real PS5 (injected test copy, real 103 games / 72 backups / 30 logs):
  all six tabs and Re-Region checks loaded, backup/log/settings focus returns and port modal (PPSA01552) verified;
  final image running (eboot PPSA99187); no debug log writes.
- Final image: SHA-256 732cd90aa513be307de0f90d150fe06e81403b15aed057caec8c30e0b5108298
  (CRC32 check in image build report; 67,108,864 bytes).
- Agent unchanged: 5,082,056 B SHA-256 58b7602fbc93725adb469ed61f6a7fe47c8d025f57a59f9ef903f12c828e6fbd.
- Installer rebuilt with this image: 15,009,008 B SHA-256 59c1fc7f9c2168c7f55a47db3a7d448a3268a8f9a38c9ce5f2699e2f84e6cea9.


Second GUI audit round (SaveGuard-GUI-Audit.zip, 45 work points / 37 probes), added on top:
- Settings redesigned: uniform row + option menu, inline saving/saved/error status with retry,
  fixed row IDs, single focus coordinator, custom numeric stepper submenu, collapsible
  Gamedb/Updates/About panels, offline-editable connection controls, target-swap confirmation,
  local "Weniger Bewegung" option; list keeps its scroll position while selecting.
- Backup fetch detects duplicates/dropped pages; persistent per-source errors; overview truth for
  storage/active fallback; profile menu and stale guards; fresh delete preflight with report;
  batches pause on E011/timeout; restore preview pinned to request/tab with imported/backup_ids
  and full identity revalidation; paginated confirmations/reports; Re-Region forced refresh and
  safe back focus; log truncation notice/stable UIDs/focusable details; 4K scaling and renderer
  context invalidation; footer progress and key help.
- Tests: 36 legacy groups + tools/Zusatztests.cjs 37/37 (A and C), negative control for broken
  grid, Python 120 tests (119 OK, 1 skipped).
- Final image SHA-256 ef2b958c335a9b41d8c22be1095a50bf73809e8bff7f719eeaf97753ee6bbf91,
  CRC32 1094c985, slack A 3,453 / C 3,420 bytes; installer 2160bd3e... 15,041,776 B;
  agent unchanged 58b7602f...


Third GUI audit round (SaveGuard-Audit-ef2b958c.zip, 30 work points / 48 special cases):
- All 30 points implemented: external backup search, truthful overview status, settings menu/focus/swap/offline/confirm semantics, motion option without focus offset, R2 only in game list, per-profile note drafts, unified backup version/stale checks, delete response contract, structured batch error handling, stricter list validation, delete preview items/older-version notes, safe direction targets, bounded Re-Region queue (3) with generation cleanup, stable log identities/focus, release pagination, compact search/filter, three-line overview status card.
- 0.8.0 release: tests remain 42 GUI groups + 37 probes + 48 special cases on A and C; negative controls fail as intended; Python 122 tests (121 OK, 1 skipped).
- 0.8.0 image SHA-256 65c419aca9171731758c2bc37b27e2d8e55b3b189987e6b0cb13f5d126cc5699, CRC32 543ba21e, slack A 575 / C 542 bytes; installer 79e91685... 15,041,776 B; agent 0.8.0 1172d732... 5,082,056 B
- Follow-up: offline reconnect, games focus and About scrolling verified on PS5. The console excludes PPSA99187 from automation via excluded_games. See docs/gui-zwischenstand.md for the current state. Earlier callback averages below include idle time.
- Real-GUI function test on PS5/Remote Play 1080p across all tabs passed after twelve fixes (header layout, excluded_games compare, note draft after backup, tab/detail focus, focus restoration after actions, filter/profile menu focus, info panel reachability, safe preview pagination focus, Gamedb refresh focus, footer reset on abort, games empty state with search, updater preserves install.json agent fields). Destructive/update/FPS round with prior safety backups passed: full backup 68/68 titles (74 profile backups), Restore-all 74/74, Delete-Save + rollback, NFS port + rollback, Delete-all 222/222 + repo restore, live update 0.7.0 -> 0.7.1 applied/relaunched, real 1080p FPS measurement (idle 60.0; 20x load avg 59.2-59.3, worst 2s window 56.5, max gap 66.7 ms). Current state 146 verified backups, safety copies safety0/safety1, config baseline. Details: docs/gui-functional-test.md and docs/gui-destructive-test.md. Real 4K visual (stream capped at 1080p) and 4K FPS remain open.


0.8.1 Beta and persistent feedback:
- Re-Region is labelled Beta; About shows a focusable Re-Region Beta note.
- Post-port feedback is persisted in saveguard-last-port.json and reopened on the next SaveGuard start. Confirmed/Did not work write explicit user reports to compat.sqlite; Not tested in game (default focus) clears the prompt without writing a compatibility claim. Failed writes keep the pending question.
- Tested games: Stray EU PPSA02101 -> US PPSA02100; Need for Speed Unbound EU PPSA01717 -> US PPSA01716; GTA VI PPSA01547 -> PPSA38500. DIRT5 is untested again after the 0.11 compatibility migration (no blanket block); Sackboy only technically tested. See docs/reregion-tested-games.md.
- Tests: 44 GUI groups + 37 probes + 48 special cases on A and C; Python 122 tests (121 OK, 1 skipped).
- Image SHA-256 84765727702f8346bf6f6f7e3723db3c8559f30c320244ca7d98107f888a30b3, CRC32 86a88c4b, slack A 3781 / C 3748 bytes; installer aafff632... 15,041,776 B; agent 0.8.1 eac939f7... 5,082,056 B.
- Earlier unanswered transfers are stored in the flat earlier array. Only the current record can be rolled back. Local retries do not repeat compatibility RPCs. See V0.9.0_REPORT.md for PS5 test coverage.


0.9.0 public release (supersedes the local 0.8.1 preview):
- Re-Region Beta, persistent post-port in-game feedback, safe neutral "Not tested in game" default, queued earlier questions, verified local writes with non-duplicating retry, translated blocked-pair reasons, forced ShadowMount+ scan and bounded relaunch retry.
- Tests: 44 GUI groups + 37 probes + 48 special cases on A and C; Python 122 tests (121 OK, 1 skipped).
- Image SHA-256 3f53aad6ff551d12b73dd30d3bd9c6d19f779a35bfc46c4f69e8f86f49cfe437, CRC32 54c64bc2, slack A 3781 / C 3748 bytes; installer 2f8bdee8... 15,041,776 B; agent 0.9.0 010f8143... 5,082,056 B.
- The 0.8.1 image was a local preview and is not published. See V0.9.0_REPORT.md.


0.9.1 overview backup status:
- Replaced "Handlungsbedarf" with "Automatische Sicherung"; active state shows "Aktiv (M.2)" / "Aktiv (USB)" for the actual target, missing selected target shows red "Inaktiv (USB nicht vorhanden)" / "Inaktiv (M.2 nicht vorhanden)".
- No drive suffix for paused, disabled, no-trigger or local/internal-only states.
- Tests: 44 GUI groups + 37 probes + 48 special cases on A and C; Python 122 tests (121 OK, 1 skipped).
- Image SHA-256 3014952cb075844e8b8cc25cb009c4b5b3a8188d88b64da7972bf1408ccbcd29, CRC32 716ed182, slack A 3075 / C 3042 bytes; installer 8c213a82... 15,041,776 B; agent 0.9.1 226a0451... 5,082,056 B.
- See V0.9.1_REPORT.md.


0.10.0 release (01.01.2027):
- Various UI bug fixes: deterministic controller/focus navigation (top-bar Down, Games/Re-Region first-item focus, Suchen Up/Down, L2/R2-only categories, Overview row/column stepping), compact search panels with Suchen / Suche beenden and Circle-close, automatic backup loading with localized wait text and no refresh button, visible information-only storage cards (X does nothing), page scroll to the bottom, and Settings without the extra Pause/Resume button.
- Batch backups (Alle sichern) no longer show repeated system toasts; single, automatic and restore-safety backups keep notifications.
- Release artifacts: GUI image SHA-256 b28fe6e48da2b5f46d752411f11627c09017a57b94e28d29d26bbfb0c736f8dd, CRC32 43e0bd4a, slack A 197 / C 163 bytes; installer 114b3f051e8ed5929ebd6349d48c9461ca317ee4f979728a5618dc8476d5927c (15,074,696 B); agent 0.10.0 fec259c34b4cf131f2dbad7b3abcef80743f9e1ddc0dfcb76a13393879fe21a5 (5,099,608 B).


0.10.1 release (01.01.2027):
- Restore-all preview is read-only and deduplicates by save folder and profile; version mismatch warning; notification preference controls system toasts; partial batches have their own status; automatic status uses supported triggers and working destinations; repair available for failed initial copies; compatibility sync batches 50 reports and reports errors.
- Release artifacts (final): GUI image SHA-256 3ef66f220191314acc71772a0a2c2336d62e19c256f90820bcae49e103ee7a19, CRC32 2e669e56, slack A 3206 / C 3172 bytes; installer 59e9015c3aa51fadb77245aa00f85d47002dafd7d4bbcd47ddb7c4992e8de83d (15,074,768 B); agent 2643fad7a2607824e05d8d881dc051afe78e7d66b9d04efef64141bfdf67f20e (5,140,680 B).
- The final installer was live-tested on the PS5 via autoload: it confirmed image release, installed the final GUI and restarted the agent. The earlier hot-transfer freeze was not reproduced during this test. See V0.10.1_TEST.md.


0.10.2 release (01.01.2027):
- In-app updates now download the release installer instead of only the GUI image. The updater shows a system toast while SaveGuard is still closing, stops the old agent, runs the installer, waits for the matching agent version and relaunches the app. Older mismatched GUI/agent installations complete automatically through the installer.
- Release artifacts (final): GUI image SHA-256 134e55cb2968226977874b17ccef9962f42830389f9560439ec7a056ef75b2ea, CRC32 7caec1b9, slack A 774 / C 740 bytes; installer 2f2b4bf3c7376dd1f74347274ddd4580d5069465c456592c7f798474d1d4d8a7 (15,074,720 B); agent 414972f24f10b4a91ace1fb89b24fbcdffad7fb4f8a4d719d96580cf81a54393 (5,140,680 B).


0.10.3 release (01.01.2027):
- The update toast is "Please wait 20 seconds, SaveGuard is updating and will open the app once it's finished."; after a successful installer run the updater waits 20 seconds before reopening the app. Legacy 0.9.x agent without pid in /health: updater finds the unique remaining payload.elf process and stops it before running the installer. Ambiguous process lists abort instead of guessing. Failed automatic completion is persistently recorded per GUI/agent pair and cannot create a relaunch loop; manual retry remains available.
- Release artifacts (final): GUI image SHA-256 ae8981226f2439b93acd90164629139e455e431bfb4f2d620958977f6d3e2cc7, CRC32 11614da3, slack A 631 / C 597 bytes; installer cea714a1db4302f07b8f9bca6eef05d2fed24849f7c65bf1e92a0e42748da6c9 (15,074,720 B); agent 59e489f8730ef74f78c9e1e968748e3f625d351872098907b0bb71b9dc143396 (5,140,680 B).


0.10.4 release (01.01.2027):
- Fixed variable-length PS5 kernel process records in the legacy-agent lookup, so a 0.9.1 payload is found and replaced instead of leaving the backend on 0.9.1.
- Release artifacts (final): GUI image SHA-256 6f6c145557cd4889322b35339004b4d0e2fd23abf1791d602624fb64d8dc61e6, CRC32 3d138c57, slack A 631 / C 597 bytes; installer 948b49f3269546d250afa16bce06c62d01cc3b4064fb229f05408c67b06ea093 (15,074,720 B); agent b979e3af3cb56bfa2bfa1bee11f25ca634f4b52c34f5ccf5e79855f4031ab570 (5,140,680 B).


0.10.5 release (01.01.2027):
- Update toast before closing remains "SaveGuard Update in progress. This can take up to a minute. Please wait." After the installer has started the matching new agent, the updater shows "Please wait 20 seconds, SaveGuard is updating and will open the app once it's finished." and waits 20 seconds before reopening the GUI. Includes legacy process lookup fix.
- Release artifacts (final): GUI image SHA-256 115b4ffdedccfef86e1ac788449ccfa81a7d6e0fd965b5115779ec7737ccb69f, CRC32 9db327f0, slack A 631 / C 597 bytes; installer 085dd81d5232fede754816f013822b80b118ef679ab042e6ce3f42c3862e2e87 (15,074,720 B); agent e3f7abdb33c8896004175f6c88e6f4531773637d9530f0a80cfff35c360d5f1d (5,140,680 B).


0.10.6 release (01.01.2027):
- Shows local PS5 profile first names (from online.json firstName, fallback UserService, then old user_id) in profile lists, pickers, backup cards, details, confirmations and batch reports. RPC requests keep using user_id.
- Safe update handoff: no process kill by name; installer replaces both files and records reboot-required for 0.9.1 agents; no automatic relaunch on failure or legacy restart requirement; 20-second toast/wait and single launch only after a confirmed new agent.
- Release artifacts (final): GUI image SHA-256 a77ec091328ffb106d998f1f39d2922cada3094a5bc28e37bce5b7e6de08d4ad, CRC32 3b868c6f, slack A 78 / C 44 bytes; installer b6f44e70ce0641c63d141217220a3522104c278fbdffaac73c24cde6f81b3e3c (15,074,936 B); agent ceda5a840b848d3ea4049c53bfa1302e975c77cd05c6e0ed91d3554e8fb1d88c (5,141,088 B); updater 8f1a35d4d78ca2fdbe47ac6e63177a839fae8456e40810028f37019afdb5038f.
