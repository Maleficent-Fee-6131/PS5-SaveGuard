# Game Database / Regional Matching - Development and Test Report (31.12.2026)

This is the work report for the game database, cover system, regional matching and safe
re-region foundation. It is a development state; **no GitHub release was published**.

## Delivered

1. `docs/re-region-research.md` - technical research (Garlic SaveMgr/Worker/GarlicSaves, Apollo,
   re-region-web, PS5Library/ps5-sd-tool/SaveMounter, ps5-save-transfer, official limits),
   feasibility matrix, sources and licences.
2. `docs/gamedb.md` - database sources, schema, generator, cover order, API methods and limits.
3. `tools/gamedb/build_gamedb.py` - offline generator from `andshrew/PlayStation-Titles`
   (MIT snapshot in `gamedb/sources/All_Titles.json.xz`) with 72,327 rows -> 19,373 canonical
   games, 72,327 releases, 55 seed covers + placeholder, manifest and coverage report.
4. `gamedb/saveguard_gamedb.sqlite` (35,532,800 bytes, SHA-256
   `70dd5cc7674b144de49b674cd048f96312829108b6abd87911a56178424a07df`),
   `gamedb/gamedb_manifest.json`, `gamedb/COVERAGE.md`, `gamedb/schema_compat.sql`.
5. Agent C module `payload/src/sg_gamedb.c/.h`, linked with `libsqlite3`:
   - Database info, search (name/alias/title/content ID, platform/region/kind filters, limit/offset),
     game details, variants, compatibility check, local compatibility record upsert/list, reload,
     cover cache clear.
   - `get_games` enrichment (`db_*` fields) and `/v1/icons/{title}` cover chain:
     appmeta -> cover cache -> DB cover -> same-game cover -> embedded icon -> generated placeholder.
   - Separate `/data/PS5SaveGuard/gamedb/compat.sqlite` for user test records; database updates
     never touch it.
6. `tools/reregion_sfo.py` + tests - independent length-preserving re-region helper for
   **decrypted** saves: real PS5 SFO layout (`TITLE_ID` + two binary `PARAMS` slots),
   `chives.json.title_id`, single slot folders, multi-slot decrypted export folders/ZIPs and
   top-level `PPSA#####` rename, with same-game/same-platform validation against the local DB.
   Not usable on SaveGuard's raw sealed backups; documented.
7. Sample research (31.12.2026): user supplied decrypted `PPSA01717.zip` (Need for Speed Unbound
   EU) and `PPSA01716.zip` (US). Read-only analysis in `docs/re-region-research.md` section 7:
   36 files per archive, 14 files/28 bytes changed (3 SFO bytes x 7 slots incl. both `PARAMS`
   slots; 1 `chives.json` byte x 7), account/keystone/game data unchanged, user reports the
   restore worked. The helper's output on the source ZIP matches all 36 files of the supplied
   target ZIP byte-for-byte. Still not a native sealed-backup re-region engine.
8. **Native re-region research (1C):** `docs/native-reregion-feasibility.md` plus live probes on
   PS5 FW 14.42 (temporary copies only, removed afterwards): resolved `libSceFsInternalForVsh`
   save symbols, mounted physical (`fs_ext=0`) and CoW (`fs_ext=160`) SaveGuard backup image
   copies, wrote/unmounted/remounted/read back a marker file, read/wrote protected `PS5PARAM`
   SFO via `/dev/pfsctldev`, and created a new PPR image via `sceFsCreatePprPfsSaveDataImage`.
   No keys/accounts logged, no saves or save DB modified. Verdict **Conditional GO**; native
   feature still not implemented; main open issue is GPL-3.0 licensing (clean-room vs separate
   helper) + install/rollback/in-game PoC.
9. Documentation updates: `README.md` links, `API.md` methods, `CHANGELOG.md` Unreleased,
   `KNOWN_ISSUES.md` section 10, `payload/build.py` links `-lsqlite3`, native feasibility memo.

## Automated tests

- Full suite: **114 tests OK (1 skipped)** (was 102 before this work; new tests in
  `tests/test_gamedb.py` and `tests/test_reregion_sfo.py`).
- `tests/test_gamedb.py` (3 tests): synthetic generator build (grouping by concept, region
  mapping, duplicate base Title-ID primary selection, unknown region, non-game classification,
  covers + placeholder, metadata, separate compat schema) and validation of the bundled database
  against known rows.
- `tests/test_reregion_sfo.py` (9 tests): real-layout SFO parsing/patching, three Title-ID
  occurrences including binary `PARAMS` slots, length preservation, `chives.json` single-value
  patch, decrypted export ZIP roundtrip (prefix rename, source untouched, keystone/data copied),
  single-slot folder patch + output-inside-source guard, mixed-title rejection, other
  game/platform/identical/unknown target, invalid SFO.
- One-off check (not a unit test, no user save copied into the repo): applying the helper to
  `PPSA01717.zip` produced an archive whose 36 files match the supplied `PPSA01716.zip` content
  with 0 mismatches. This validates the helper's metadata patch, not console installation or
  game loading.
- Python `unittest tests.test_rpc_http` passes alone and in the full suite.

## Live PS5 verification (FW 14.42, development agent)

The new agent build was uploaded to Payload Manager (`saveguard_agent_dev.elf`) and the database
was installed to `/data/PS5SaveGuard/gamedb/games.db` via PS5Upload. Checks:

- `get_gamedb_info`: `available:true`, db_version `2026.12.31.1`, counts 19,373 games / 72,327
  releases / 91,700 titles / 55 covers.
- `search_gamedb` `"DIRT 5"` returned 7 DIRT 5 releases; filtered PS4 + EU returned 1 release
  after the clean-name fix (™ no longer turned into "TM" by NFKC ordering).
- `get_game_details`/`get_game_variants` for `CUSA16194` returned canonical game `DIRT 5` with 7
  regional/platform variants.
- `check_reregion(CUSA16194 -> CUSA16195)` initially `unknown`; after
  `set_save_compatibility(... confirmed ...)` returned `confirmed` with source `local_test` and
  `transfer_supported:false`, `reason_key:"encrypted_save_container"`.
- `check_reregion(CUSA16194 -> CUSA00001)` -> `incompatible` (different canonical game).
- `/v1/icons/CUSA16194` returned JPEG 25,181 B; `/v1/icons/PPSA29141` returned appmeta PNG
  430,446 B; unknown cover title `CUSA00001` returned generated placeholder PNG 1,056 B.
- `get_games` (103 entries on the console) included `db_in_database:true`, `db_region`, `db_game_id`,
  `db_variant_count`, `db_cover` for known titles.
- Test compatibility record `compat.sqlite` was deleted after the test; the dev agent payload was
  removed and the console was returned to the official 0.7.0 agent via the 0.7.0 installer. The
  database file remains at `/data/PS5SaveGuard/gamedb/games.db` for future testing; the official
  0.7.0 agent ignores it.

## Not implemented / open (honest limits)

- GUI patch for the new catalog/search/filter/detail view, re-region dialog, database settings
  section and new localized strings: **not implemented**; the release GUI image is unchanged.
- Native decrypt/mount/re-encrypt and automatic re-region of sealed SaveGuard backups: **not
  implemented**; `check_reregion` reports `transfer_supported:false` and the exact reason.
  Implementing this requires a large firmware-specific crypto/mount engine (see research).
  The PPSA01717 -> PPSA01716 sample confirms the metadata-only patch for a **decrypted** export
  (SFO `TITLE_ID` + 2 `PARAMS` slots + `chives.json`), not a way around decrypt/PFS-rebuild/
  re-encrypt/install; `tools/reregion_sfo.py` covers the PC-side decrypted-export patch only.
  The user-reported working restore of that pair is scoped to that sample/account/console;
  game version, edition and firmware were not recorded.
- Cover art for the full catalogue: only 55 seed covers + placeholder; no external cover
  downloader or cover pack was added (rights review required).
- Automatic database update download on console: generator/manifest/package pieces exist;
  `reload_gamedb` supports replacing the file; the online download/validation/atomic-swap UI flow was added in 0.10.0 (see docs/gamedb.md).
- No commit/push or GitHub release was made; all changes are in the working tree for review.
