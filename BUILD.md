# Build system, requirements and tests

SaveGuard consists of two parts with different requirements:

| Part | Language / tool | Purpose |
|---|---|---|
| **PS5 SaveGuard Agent** (`payload/`) | C (gnu11), LLVM/clang + `ld.lld`, ps5-payload-dev-SDK, multi-firmware `crt1.o` | The full SaveGuard service on the PS5 (live operation, no PC, no PS5Upload) |
| **Mock backend** (`saveguard/`, `tests/`) | Python ≥ 3.11, only standard library | GUI development without console, automated tests, sample files |

The former PS5Upload Live Adapter (`saveguard serve` / `saveguard/adapters/ps5upload.py`) is an optional old tool made of v0.1.0. It is optional for console use.

## 1. Build PS5 payload

### Conditions

| Point | Value |
|---|---|
| Compiler/Toolchain | LLVM `clang` + `ld.lld` (tested with LLVM 23.1.7 on Windows; path `C:\Program Files\LLVM\bin`) |
| SDK | ps5-payload-dev-SDK with Target `x86_64-sie-ps5` (in the development environment `%TEMP%\opencode\opt\ps5-payload-sdk`) |
| Start object | Multi-firmware `crt1.o` (historical local path `%TEMP%\opencode\crt1442\crt1.o`) |
| Libraries | `libc`, `libkernel_sys`, `libSceLibcInternal`, `libz` (zlib), `libm` – all included in SDK |
| Target firmware | 14.42 tested; 13.60, 14.00, 14.10, 14.20, 14.22, 14.23 and 14.40 **should work but untested** |
| Result | `payload/dist/ps5_saveguard_agent.elf` (5,141,440 bytes including embedded title DB, game database and native save support) |

Build script environment variables:

| Variable | Standard | Meaning |
|---|---|---|
| `LLVM_BIN` | `C:\Program Files\LLVM\bin` (Windows) / `/usr/bin` | Directory with `clang` and `ld.lld` |
| `PS5_SDK` | `%TEMP%\opencode\opt\ps5-payload-sdk` if available | SDK root (contains `target/`, `ldscripts/`) |
| `PS5_CRT1` | `%TEMP%\opencode\crt1442\crt1.o` if available, otherwise SDK default in individual development builds | Multi-firmware startup object |

```powershell
cd ps5-saveguard
python payload\build.py
# CC sg_common.c ... LD ps5_saveguard_agent.elf
# built ...\payload\dist\ps5_saveguard_agent.elf (5082056 bytes)
```

The build compiles each module with `--target=x86_64-sie-ps5 -O2 -fPIC -fno-plt -femulated-tls -fno-stack-protector` and links as PIE (`-e _start`, link script `<SDK>/ldscripts/elf_x86_64.x`). There are no external source libraries; ZIP, SHA-256, JSON, HTTP, configuration and engine are their own sources under `payload/src/`. The reproducible source code `payload/src/sg_title_db.c`
(55 Save-Only titles with names, `concept_id`, type and JPEG cover; ~3.9 MB source code) is generated with `python tools/gen_title_db.py <titles_map.json> <title_meta.json> <icons_jpg_dir>` and is already checked in; for a pure rebuild the generator input is not required. The build is bitidentically reproducible (0.7.0: SHA-256 `416def8c96fe3198ff564a18c0e64aa335e83c09a855a9005a834616ab46c9fd`).

### Rebuild 0.12.0 with a consistent runtime

From the development checkout with the SDK, base GUI image and esbuild present,
use `python tools/build_multifw.py`. This verifies the SHA-256 of `PS5_CRT1`
(`45170bbe68703a47cd27dc4c481870c71494b21bbecea70bf1385f3a0a4fb970`)
and rebuilds updater, relauncher, agent, final GUI and installer in order.
The checked runtime is an external build dependency. Changing the SDK or
startup object requires a separate compatibility review. The check verifies
input identity only. It cannot certify hardware behavior on other firmware.

On Linux/WSL, compile `tests/firmware_host.c` with a C11 compiler and run the
result to test version formatting and classification without console access.

### Bring Payload to PS5

1. Jailbreak environment on FW 14.42 with Payload loader (tested: existing `elfldr` on port 9021 / Payload Manager; `kstuff-ng`/ElKerninoStuff as with other payloads).
2. Send `payload/dist/ps5_saveguard_agent.elf` via loader (Payload Manager → Send ELF, or `POST` to the ELF loader). Payload does not require any more files on the console.
3. Check: `GET http://<PS5-IP>:8799/health` → `{"ok":true,"service":"PS5 SaveGuard",…}`.
4. Set tokens for LAN access: `POST /api/pair {"token":"…"}` (loopback anytime; LAN only while no token is set).The GUI on the PS5 uses `http://127.0.0.1:8799` without tokens.
5. Restart: End old payload process (appears as `payload.elf` in process listing) and send ELF again. Port 8799 must be free; occupied ports lead to `agent_start_failed` in the log.

## 1b. Build GUI image 0.12.0 and update helper

The GUI image is a byte patch of the compiled PS5 react image (`eboot.bin` with the two JS bundles 1080p/4K). The basis is the checked-in `gui-fixes-v0.4.0/PS5_SaveGuard_GUI_v0.4.0_Motion.exfat`; the script `gui-fixes-v0.7.0/build_gui_fix6.py` reads the central `VERSION`, patches both bundles, checks them with `node --check` and inserts the update helper into the exfat root (reproducible, fixed timestamp).

```powershell
cd ps5-saveguard
python tools\build_helpers.py
# CC/LD updater.c, relauncher.c -> payload/dist/updater.elf (129.768 B), payload/dist/relauncher.elf (127.872 B)
# requires LLVM, ps5-payload-dev SDK and crt1.o (see payload/build.py). Sources: tools/updater/*.c (ps5-react, GPL-3.0-or-later)
python gui-fixes-v0.7.0\build_gui_fix6.py
# -> gui-fixes-v0.7.0/PS5_SaveGuard_GUI_v0.12.0_Motion.exfat (67,108,864 B)
# Test build with a different app version (do not publish): --app-version 0.6.2 --out <path>
```

`build_gui_fix6.py` uses `%TEMP%\opencode\review_v030` as a scratch directory (bundles/eboot); `node` must be in `PATH`.

### Audit-fixed GUI 0.12.0 (build_gui_fix7.py)

The current GUI is built with the audit layer on top of fix6:

```powershell
python gui-fixes-v0.7.0\build_gui_fix7.py
```

This applies the audit fixes (findings 01-58 except 21), minifies both bundles with **esbuild** and pads them into the fixed 547,984-byte slots. Requirements: Python 3.11+, Node.js 20+ and esbuild (`npm install esbuild` or set `ESBUILD` to `esbuild.exe` / `esbuild.cmd`; the script also looks in `tools\esbuild\esbuild.exe` and the local temp scratch location). Without esbuild the unminified bundles no longer fit the slot.

Offline GUI acceptance tests (both generated bundles):

```powershell
node tools\gui_audit_tests.cjs "$env:TEMP\opencode\review_v030\v070_gdb_A.pre.js"
node tools\gui_audit_tests.cjs "$env:TEMP\opencode\review_v030\v070_gdb_C.pre.js"
python -m unittest tests.test_gui_audit -v
```

The Python test rebuilds the image and runs both variants; expected result is `47 passed, 0 failed` in the audit suite, plus 37 probes, 48 special cases, 30 additional checks and 14 QA-fix regression tests per variant. The update helpers are already included in the release image (`/app0/updater.elf`, `/app0/relauncher.elf`) and are not delivered separately.

Every published release text must use [RELEASE_NOTES_TEMPLATE.md](RELEASE_NOTES_TEMPLATE.md): changelog plus **Installation**, **Autoload order** and **Installer purpose**. Never publish the changelog alone.

Build and check release assets (stable names for the auto-updater):

```powershell
python tools\prepare_release.py --out "$env:TEMP\opencode\release_v0106"
python tools\prepare_release.py --verify "$env:TEMP\opencode\release_v0106"
# Release assets: PS5-SaveGuard.exfat, saveguard_installer.elf,
#         PS5-SaveGuard-<VERSION>-source.zip, SHA256SUMS.txt
The source ZIP includes the required gui-fixes-v0.4.0 base EXFAT and normalizes text line endings to LF, so CRLF and LF checkouts produce the same archive.
```

`taskset`/Linux is not necessary; all scripts run on Windows with Python 3.11+ and LLVM. Sources of `updater.c`/`relauncher.c` are available on GPL 3.0-or-later (licence: `tools/updater/LICENSE.ps5-react`); SaveGuard itself remains MIT-licensed, the helpers are supplied as separate ELF files in the image without any change.


## 1c. Build Installer/First Installation Payload (from 0.6.0, current 0.12.0)

`installer/installer.c` is an independent PS5 payload (ELF loader 9021, ShadowMount+ 10101). `installer/build_installer.py` embeds `VERSION`, the GUI image and the agent zlib-compressed into the ELF; therefore, first build agent, helper and GUI image, then the installer. The installer links no network code (`libz` only, no curl/OpenSSL), and when installation or repair starts it shows a short PS5 system notification.

```powershell
python installer\build_installer.py
# -> installer/dist/saveguard_installer.elf (libz only, no curl/OpenSSL)
# embedded: version=0.12.0 exfat_sha256=<App image> agent_sha256=<Agent>
```

Required as `payload/build.py` LLVM + ps5-payload-dev-SDK + `crt1.o`. Details of behavior, tests and limitations: [INSTALLER.md](INSTALLER.md).

`tests/test_release.py` checks that the installer ELF contains the checksum of the assets and does not contain `curl_easy`, `api.github.com` or `saveguard_bootstrap`; `tests/test_installer_parse.py` tests the parser helpers (`installer/parse.c`) on the host.

## 2. Mock baking and tests (Python)

Prerequisites: Python **3.11 or new** (developed/tested with 3.14.3), no external packages, no compiler. `pyproject.toml` is only used for optional installation (`pip install --no-build-isolation -e .`); for direct start-up not necessary.

```powershell
# Mock for GUI development (same JSON-RPC API as the agent, port 8731)
python -m saveguard mock --port 8731

# Single request
python -m saveguard call get_status --url http://127.0.0.1:8731/rpc

# Python tests
python -m unittest discover -s tests -t .
```

Expected result (local 0.12.0 build): **149 tests, 146 OK with 3 skipped** (the skipped
Test is the optional read-only PS5Upload Live test from v0.1.0, no longer part of live operation). Runtime ca. 35-45 see `tests/test_release.py` checks central version, update default, release assets and embedded checksums in the installer ELF; `tests/test_installer_parse.py` compiles `installer/parse.c` on the host (MSVC) and tests the JSON/hash helpers (will be skipped without host compiler).
35–45 s.

Test ranges: Configuration (`test_config.py`), Storage logic (`test_retention.py`), Backup Engine vs. Mock (`test_engine_mock.py`), Monitor/Automatic (`test_monitor.py`), HTTP/JSON-RPC/Auth/CORS/Icons (`test_rpc_http.py`), Adapter (`test_adapters.py`). **Mock Path** The on-console payload is tested separately on the PS5 (see [LIVE_TEST_REPORT.md](LIVE_TEST_REPORT.md)).

Check sample files:

```powershell
python tools\verify_examples.py
```

## 3. Test stands on the real PS5

**Payload 0.2.1 – tested for hardware (30.12.2026, FW 14.42, M.2 + USB):**

- Start, `/health`, pairing, token protection (401/403), icon endpoint (PNG, 401/404), restart persistence.
- `get_version` (0.2.1, `backend_mode: "console"`, `change_detection: "save_content_sha256"`), `get_status`, `get_capabilities`, `get_games` (99 entries, 3 profiles), `get_storage_info` (M.2, USB, `/data`), filter, `get_config`, `set_config` (valid + E008), hot reload (invalid/tolerant), `get_logs`, `get_progress` (incl. E014), `pause_service`/`resume_service`.
- **Automatic with real start** (ASTRO BOT, LEGO® Party!): `game_started`/`game_ended`, session time, minimum play time, pause, exclusion, automatic backup (`automatic`, `trigger: game_exit`), E004 in running game, content change recognition with identical mtime.
- **Objectives/mirrors:** `m2`, `usb`, `local`, `internal`; USB target + external ZIP test; USB deducted → Fallback to M.2 (E001 → M.2) or E001 without fallback; Restore with missing target (E001, Save unchanged) and with fallback; USB hotplug.
- **Safety devices:** manual (PS5 + PS4 `CUSA02854`), automatic, `pre_restore`, multi-profile, `verify_backup`, damaged/missing `payload.zip` (E005/E006), damaged USB mirror (E005 `mirror_checksum_mismatch`), `unverified` → Verify → `verified`.
- **Restore:** PS5 (from M.2/USB) and PS4, CRC32/Hashes before/after identical; `pre_restore` backup without retention trigger (source is retained); Journal rollback at start (prepared journal); wrong profile (E007), E011, E013.
- **Retention:** `max_versions`, Protection, week, month (prepared `created_at`), `unverified` untouched, repository + mirror files removed.
- **Found and fixed in 0.2.1:** mtime-based change detection missed a real save change (now content SHA-256); `pre_restore` triggered retention and could delete the source during the restore (now suspended).

**Not tested for hardware:** E002 (full board), E009 (data carrier removed during writing), real power failure/ crash (journal rollback only with prepared journal), `trigger: game_switch` branch (game change was secured as `game_exit`), restore to new profile, PS5Upload archive restore, `backup_on_crash` (ineffective), auto backup with occupied worker. Loopback of `127.0.0.1` was released with GUI 0.1.1 on the PS5
Full list and details: [KNOWN_ISSUES.md](KNOWN_ISSUES.md), [LIVE_TEST_REPORT.md](LIVE_TEST_REPORT.md).

## 4. Optional old tool: PS5Upload adapter (v0.1.0)

`python -m saveguard serve` starts the previous PC service, which uses the PS5Upload engine (14.0.15) via HTTP. It is no longer required for SaveGuard 0.2.1; the payload replaces it completely. The associated test and documentation file (`test_adapters.py`, `LiveReadOnlyTests`, parts from `API.md`/`GUI_INTEGRATION.md` to Modi) are only retained for compatibility reasons.
