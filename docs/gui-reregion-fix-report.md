# Re-Region GUI Bugfix Report (31.12.2026)

## 1. Layout issue (clipped card text)

**Cause:** Re-Region cards used a fixed-min-height row with the red hint directly in a non-flex
text node of a row; long translations / region lists did not wrap inside the card width and
overflowed/clipped.

**Fix:**
- compact labels: `Installierte Region: {region}` and `Abweichende Spielstände: {regions}`
  (all 9 supported languages);
- card layout: flex-start alignment, `minHeight: 244` (1080p) / doubled for 4K, padding 22,
  cover 168x168, right column `flex:1; minWidth:0; flexShrink:1`, title up to 3 lines;
- red hint row: dot with `flexShrink:0`, text in a `flex:1; minWidth:0` wrapper so it wraps
  automatically inside the card; no fixed height, no clipping.

## 2. Critical freeze on selecting a game

**Root cause (found by reproduction + debug logging):**
The Re-Region detail view formatted the save timestamp with
`new Date(s.save_mtime * 1000).toISOString()`. The PS5 React JS runtime used by the app does not
provide a working `Date.prototype.toISOString` (the bundled original app never used it and used a
custom epoch formatter `fmtEpoch`). Selecting a game threw during render, the focused card unmounted
and the UI became unresponsive. The same API was also used in the new debug logger, which is why
early debug files were never written and initial live checks silently showed no logs.

**Fix:**
- removed every `new Date(...).toISOString()` / `new Date()` call from the Re-Region code;
  all timestamps now use existing UTC epoch helpers (`fmtEpoch`), date-only helper `ymdNow()`,
  and `fmtSaveTime(sec)` for save mtimes;
- detail rendering wrapped in `renderReRegionSafe()` with a visible fallback panel and a working
  back action (`Zurück zur Liste`) instead of crashing the tree;
- compatibility loading has per-check error capture (`status:"error"` + translated
  `Prüfung fehlgeschlagen` / timeout message) and the existing 5 s RPC timeout;
- focus keys for every Re-Region card (`reCard_<title_id>`), autoFocus back button on detail,
  ScrollView remount keyed by tab/detail/port state, circle-back handled at every level
  (port -> confirm -> detail -> tab);
- debug logging to `/data/PS5SaveGuard/update/gui_reregion_debug.log` (also `console.log`),
  recording app start, tab changes, selection, detail shown, back, check start/loaded/failure and
  render errors.

## 3. Live verification on PS5 FW 14.42

- New image and installer installed; ShadowMount cache had to be refreshed via clean console
  reboot to load the new image (verified mounted eboot hash/strings).
- Debug log after final build: `app ready tabs=6`, tab 0; test hook (temporary only) drove
  tab 3, checks started (10 requests -> 8 unique pairs) and loaded.
- All six games currently meeting the differing-Title-ID rule were opened and closed:
  `PPSA01552` (DIRT5), `PPSA04609` (ELDEN RING), `PPSA01716` (NFS Unbound),
  `PPSA01289` (Sackboy), `PPSA02100` (Stray), `PPSA38500` (GTA VI).
  Each logged `select <id>` followed by `detail shown <id>`; each `back` returned to the list;
  no `render error`, no `check failed`, app remained alive at 60 fps.
- Final test hook removed; final build installed and launched; debug log shows new session
  `app ready tabs=6`, `tab 0`; mounted eboot has no `gui_test_cmd` hook.
- Final image: 67,108,864 B, CRC32 `82debb56`, SHA-256
  `cf16d56715ad4e748200b1a74646341bff1bba0cf4d2629b87467dbb4471610f`,
  eboot `ae0612ea36b8f3c4facf6c33fe1bc2613393b42a960e4da079e2753cb5e906d0`.
- Final installer: 14,959,856 B, SHA-256
  `63e4ae0a6bb1a1e9db17c60828bad5193e38c38c6e6d21cb249142ad3e0e3d0e`.
- Python suite: 114 tests OK (1 skipped); both JS bundles pass `node --check`.

## 4. Acceptance criteria

- [x] All game cards fully readable (compact labels + wrapping flex layout).
- [x] No clipped text (layout changes in both 1080p/4K bundles).
- [x] Every displayed game selectable (all 6 tested).
- [x] Detail view opens reliably (debug `detail shown` for all 6).
- [x] No freeze/crash (app alive/60 fps after repeated open/close).
- [x] Multiple open/close cycles work (6 selections + backs in sequence).
- [x] Navigation between tabs remains functional (tab 0/3 + back; existing tabs untouched).
- [x] Existing functions unchanged (backup/restore/settings/updater code untouched; tests pass).
- [ ] Screenshots of the corrected display: **blocked by available tooling** – no Remote Play
  credentials are present, so the PC cannot pull a frame; PS5Upload exposes only screenshot
  listing (its own docs state there is no screenshot without Remote Play). The console is left
  with the corrected GUI running; a screenshot can be taken with the controller Create button /
  capture gallery and attached separately.
