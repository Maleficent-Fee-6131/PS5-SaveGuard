# Native PS5 Save Re-Region (Punkt 1C) – Feasibility Research Result

**Date:** 31.12.2026
**Author:** SaveGuard development (continuation of the ChatGPT handover)
**Status:** research + live capability probe complete; **feature not implemented**
**Test console:** PS5 FW 14.42, payload runtime, LAN test unit (192.168.178.25)

---

## 1. Executive summary

**Verdict: Conditional GO.**

The earlier conclusion that native re-region of sealed SaveGuard backups would require a
from-scratch AES/SAMU/PFS implementation was **too pessimistic**. The PS5 firmware already exposes
the required save services to a privileged payload:

- `sceFsMountSaveData` / `sceFsUmountSaveData` mount an encrypted `sdimg_*` image copy read/write;
- `/dev/pfsctldev` ioctls read and write the protected `PS5PARAM` blob containing the real
  `param.sfo` (including on modern CoW saves);
- `sceFsCreatePprPfsSaveDataImage` creates a new PPR save image and seals its own key;
- PFS/files are handled by the kernel after mounting, so normal file APIs can read/write save files.

**We verified these primitives live on FW 14.42** with a small independent probe payload, on
temporary copies only (no existing save, no save DB, no original backup modified):

| Primitive | Live result on FW 14.42 |
| --- | --- |
| Resolve `libSceFsInternalForVsh.sprx` symbols | OK: mount/umount, PPR create, create-opt init, UFS allocate |
| Mount a raw SaveGuard backup image copy (physical 64 KiB, `fs_ext=0`) | OK; files listed; real `param.sfo` readable |
| Mount a modern CoW raw image copy (`fs_ext=160`) | OK; files listed; in-PFS SFO is a zero placeholder as expected |
| Write a file, unmount, remount, read back | OK; marker persisted exactly |
| Read protected `PS5PARAM` SFO via `/dev/pfsctldev` | OK; `TITLE_ID`, `SAVEDATA_DIRECTORY`, `FORMAT` read |
| Write identical protected SFO blob + read back | OK |
| Create new image via `sceFsCreatePprPfsSaveDataImage` | OK; valid image, geometry 32 KiB/1024 blocks, sealed key present |
| `/dev/pfsmgr` key-unwrap ioctl `0xc0845302` | **returned candidate 0 / op_result `0xffffffcb`** in our probe; mount nevertheless worked with a zeroed key buffer |

The main remaining blocker is therefore **not cryptography**; it is a combination of:

1. **Licensing:** all mature implementations (Garlic SaveMgr/Worker/Transfer, ps5-sd-tool,
   SaveMounter, PS5Library, `ps5upload`, Apollo, HTOS) are **GPL-3.0**. SaveGuard is MIT. We must
   either do a clean-room implementation of the small orchestration layer, or ship an optional
   separate GPL helper with legal review, or obtain permission/relicense.
2. **End-to-end correctness and safety:** install under the target Title ID + `savedata.db` update,
   SFO/PARAMS title semantics (including games where `TITLE_ID` and `PARAMS` title differ), CoW
   geometry when rebuilding images, rollback, cross-firmware validation, and in-game acceptance.
   None of these is impossible; they need a bounded PoC and a disposable test save.

**Recommendation:** do a clean-room, copy-only PoC on a disposable save before deciding on the
product architecture. Keep the current `transfer_supported:false` behavior until the PoC passes
and the license path is decided.

---

## 2. What was already known / decided

From `docs/re-region-research.md` and the PPSA01717 → PPSA01716 sample:

- SaveGuard backups store raw sealed files from `/user/home/<uid>/savedata_prospero/<TITLE>`
  (`sdimg_*`), not decrypted files (`BACKUP_FORMAT.md`).
- The NFS Unbound sample shows a **decrypted** export needs only:
  - 3 SFO bytes per slot (`TITLE_ID` + two Title-ID copies inside binary `PARAMS` at +44 and +60),
  - `chives.json.title_id` (Garlic host-side export metadata),
  - all other files unchanged; account and keystone unchanged.
- `tools/reregion_sfo.py` implements that decrypted-export patch and reproduces the supplied target
  ZIP content byte-for-byte.
- The sample does **not** show how to open a sealed `sdimg_*` image or install a new save.
- Earlier feasibility matrix rated native crypto as a "large, firmware-specific, high-risk"
  project. This research narrows that down substantially.

---

## 3. Technical architecture found in public GPL projects

This section is a **clean description of observed interfaces and behavior**, not copied code. The
projects below are GPL-3.0; they were read only for research. No GPL code was added to SaveGuard.

### 3.1 PS5 save image format (verified against SaveGuard backups)

SaveGuard's own local test backup images (`live-test-data/backups/backup_000001/payload.zip` and
current console backups `backup_000141`, `backup_000142`) show the same superblock layout that
Garlic exposes:

| Image offset | Field | Example values |
| --- | --- | --- |
| `0x00` | PFS version (u64) | `2` |
| `0x08` | build magic (u64) | `20130315` |
| `0x1c` | `mode_raw` (u16) | `13` |
| `0x20` | block size (u32) | `65536` (or `32768`) |
| `0x24` | backup header count (u32) | `1` |
| `0x38` | block count (u64) | e.g. `48`, `128`, `320` |
| `0x368` | `fs_ext` (u32, modern CoW extension) | `0` or `160` |
| `0x800` | 96-byte sealed key record | magic `pfsSKKey`, keyset `1`, 64 bytes key/IV material |
| `0xC00` | 0x8000-byte protected `PS5PARAM` blob | non-zero on CoW; may be zero on physical-SFO saves |

`chives.json` from Garlic decrypted exports is just a JSON view of these geometry fields and the
image name; it does not exist in a raw SaveGuard backup.

### 3.2 Native save services

Garlic SaveMgr/Worker, ps5-sd-tool, `ps5upload` (open-save) and the Apollo PS5 PoC all use the
same console-provided services:

- **`libSceFsInternalForVsh.sprx`** (loadable with `dlopen`, also present as a linker stub in the
  ps5-payload SDK) exports:
  - `sceFsInitMountSaveDataOpt`, `sceFsMountSaveData`
  - `sceFsInitUmountSaveDataOpt`, `sceFsUmountSaveData`
  - `sceFsInitCreatePfsSaveDataOpt`, `sceFsCreatePfsSaveDataImage`
  - `sceFsCreatePprPfsSaveDataImage` (PPR; generates/seals its own key)
  - `sceFsUfsAllocateSaveData` (allocates backing file blocks; flags `0x80` for native CoW path)
- **`/dev/pfsmgr`** / **`/dev/sbl_srv`**: key operations:
  - `ioctl 0xc0845302` unwraps a 96-byte `pfsSKKey` record (candidate key returned in the same
    buffer at +0x60);
  - `ioctl 0x40845303` generates a sealed key (PS4 path);
  - `PS4` keys live in a `.bin` companion; PS5 sealed keys are embedded at image +0x800.
- **`/dev/pfsctldev`** (mode 0400, open O_RDONLY works):
  - protected SFO blob read/write ioctls: `0xC0189111` / `0x80189112` (older pair) and
    `0xC0209116` / `0x80209118` (newer pair), argument layout `{path, buf, size, pad, out}`;
  - CoW conversion ioctl `0x80109115` (Garlic's experimental "native CoW conversion" on 13.60):
    argument `{path, data_blocks, system_blocks}` after creating a reduced data-only image.
- **Privilege setup** used by the working projects: `kernel_set_ucred_authid(getpid(),
  0x4800000000000010)`, `kernel_get_ucred_caps` + set bit `caps[7] |= 0x40`,
  `kernel_set_ucred_caps`, `setuid(0)`. Garlic links `-lkernel`, `-lkernel_sys`,
  `-lSceFsInternalForVsh`, etc.

### 3.3 Mount / edit / finalize flow

Observed working flow (Garlic SaveMgr / Worker):

1. Copy the raw image to a writable path under `/data/...` (mounting from other paths can fail).
2. Read the 96-byte sealed key at 0x800; try `/dev/pfsmgr` ioctl `0xc0845302`. Older code retries
   with a zeroed 32-byte key; `sceFsMountSaveData` can still succeed for images whose sealed key is
   embedded (our live tests confirm this on FW 14.42 for physical and CoW images).
3. `sceFsMountSaveData` with `budgetid = "system"` mounts the image at a mount point (e.g.
   `/data/mount_sd`). The kernel handles PFS decryption and file I/O.
4. Read/write normal files on the mount (`sce_sys/param.sfo`, game files, etc.).
   - On CoW saves (`fs_ext > 0`), the in-PFS `sce_sys/param.sfo` can be a 3072-byte zero
     placeholder. The real SFO is in the protected `PS5PARAM` blob at image offset `0xC00`,
     read via `/dev/pfsctldev` ioctl `0xC0189111`. Writes go back with `0x80189112`.
   - On physical-SFO saves (`fs_ext=0`, e.g. the PPSA29141/ASTRO test images), the in-PFS SFO is
     real and readable after mount. Garlic's `finalize_ps5_sfo` path decides per geometry whether
     to write the protected blob or verify a physical SFO via remount.
5. `sceFsUmountSaveData` finalizes/re-encrypts the image and updates PFS/ICV metadata.
   - For a mounted copy, discard/delete the copy when done; never point this at the live save.
6. Optional CoW rebuild (when constructing a new image from scratch for modern saves):
   create a data-only image with `sceFsCreatePprPfsSaveDataImage`, then use `/dev/pfsctldev`
   ioctl `0x80109115` to add CoW system blocks (`fs_ext`) and let the kernel write/auth the
   geometry and ICV. Simple re-region of an existing image may not need this at all if the existing
   geometry can be kept and only SFO metadata changes.

### 3.4 Installation / registration (public code path)

From Garlic SaveMgr `/api/import_finish` and ps5-sd-tool `db.c`:

- Final encrypted image path:
  `/user/home/<uid>/savedata_prospero/<TITLE_ID>/sdimg_<SAVEDATA_DIRECTORY>`
  (PS4: `/user/home/<uid>/savedata/<TITLE_ID>/sdimg_<...>` + `.bin`).
- Per-user SQLite DB: `/system_data/savedata_prospero/<uid>/db/user/savedata.db`, table `savedata`.
  Columns observed: `title_id`, `dir_name`, `main_title`, `sub_title`, `detail`, `tmp_dir_name`,
  `is_broken`, `user_param`, `blocks`, `free_blocks`, `size_kib`, `mtime`, `fake_broken`,
  `account_id`, `user_id`, `faked_owner`, `cloud_icon_url`, `cloud_revision`, `game_title_id`,
  `system_blocks`.
  - `game_title_id` is distinct from `title_id`; for some games they differ. A 30.12.2026 Garlic
    issue reports Nioh 2 having `TITLE_ID=PPSA02486` and `PARAMS=PPSA02488`; the importer changed
    to use the PARAMS value for the save list "as the PS5 does". This needs explicit handling.
- Icon copy: `/user/home/<uid>/savedata_prospero_meta/user/<TITLE_ID>/<dir_name>_icon0.png`
  (if the save has one).
- PS5Library (GPL-3.0) takes a more conservative route: keep a valid target/donor save and copy
  only ordinary game files, preserving target SFO/keystone/account; it explicitly marks creating a
  brand-new slot (without launching the target game first) and direct DB updates as not yet fully
  verified for generic use. Garlic/ps5-sd-tool do create slots directly and report community
  success, but this is the highest-risk part of the pipeline.

### 3.5 Relationship to the decrypted-export patch

The sample's metadata patch rules (TITLE_ID + PARAMS.title_id_1/2 + chives.json) apply to the
logical content. For a native raw image, the image can be kept as-is except for SFO/PS5PARAM and
registration, **if** the image encryption does not bind the Title ID. The sealed key is inside the
image and is unwrapped/used by the console, so it is likely console/account-bound rather than
Title-ID-bound, but this must be proven with a PoC. If a fresh image is needed, PprCreate is the
console-supported path (verified live).

---

## 4. Live capability probe on FW 14.42 (31.12.2026)

A minimal independent payload was built with the existing ps5-payload SDK and launched through
Payload Manager. It ran from a temporary directory, printed only non-secret diagnostics, and
operated **only on copies** in `/data/PS5SaveGuard/tmp/native_probe/`. All probe files, images
and payloads were removed afterwards; no save folder or SQLite save database was touched. The
official SaveGuard 0.7.0 agent stayed running; `/health` still reports `version 0.7.0`.

### 4.1 Symbols and devices

- `/dev/pfsmgr`: exists, mode 0600, open O_RDONLY and O_RDWR OK.
- `/dev/pfsctldev`: exists, mode 0400, O_RDONLY OK, O_RDWR EACCES (13).
- `/dev/sbl_srv`: exists, mode 0600, O_RDONLY/O_RDWR OK.
- `/dev/pfsctl`, `/dev/devpfs.ctl`, `/dev/pfs`: do not exist.
- `dlopen("libSceFsInternalForVsh.sprx")`: OK; all symbols resolved:
  `sceFsInitMountSaveDataOpt`, `sceFsMountSaveData`, `sceFsInitUmountSaveDataOpt`,
  `sceFsUmountSaveData`, `sceFsCreatePprPfsSaveDataImage`, `sceFsInitCreatePfsSaveDataOpt`,
  `sceFsUfsAllocateSaveData`.

### 4.2 Image tests (temporary copies)

| Test image | Origin | Geometry | Mount result | Files / SFO |
| --- | --- | --- | --- | --- |
| `PPSA01325/sdimg_sce_sdmemory` (3 MiB) | console backup 142 copy | `fs_ext=0`, 48×64 KiB | `sceFsMountSaveData` ret `1` | `param.sfo` 2860 B real; TITLE_ID `PPSA01325`, dir `sce_sdmemory`, format `ppr`; `keystone` 96 B; `memory.dat` 1 MiB |
| `PPSA21567/sdimg_sce_sdmemory` (20 MiB) | console backup 141 copy | `fs_ext=160`, 320×64 KiB | ret `1` | `param.sfo` 3072 B zero placeholder as expected; `memory.dat` 2 MiB; real SFO must come from PS5PARAM |
| local live-test backup image (8 MiB) | `live-test-data` backup 1 copy | `fs_ext=0`, 128×64 KiB | not mounted in probe; header checked (0x800 `pfsSKKey`, 0xC00 zeros) | represents SaveGuard production shape |

On the CoW image (`PPSA21567`) the probe then:

1. created `probe_marker.txt` (11 bytes) inside the mounted copy;
2. unmounted (`ret 0`);
3. remounted (`ret 1`);
4. read the marker back exactly (`SG_RW_PROBE`);
5. unmounted again (`ret 0`).

This proves real read/write/roundtrip through the kernel PFS layer on a modern CoW image copy.

### 4.3 Protected SFO (`PS5PARAM`)

On the 20 MiB CoW copy (`PPSA21567`, `fs_ext=160`):

- `/dev/pfsctldev` ioctl `0xC0189111` → ret 0, blob magic `PS5PARAM` (`0x4d41524150355350`),
  header `ver=0, sfo_size=2860, sfo_offset=20`; SFO fields read:
  `TITLE_ID=PPSA21567`, `SAVEDATA_DIRECTORY=sce_sdmemory`, `FORMAT=ppr`.
- Write of the identical blob via ioctl `0x80189112` → ret 0; readback returned the same magic,
  size and `TITLE_ID=PPSA21567`.
- On the same image `/dev/pfsmgr` rejected the param ioctl (errno 25 ENOTTY), as expected.
- This verifies the real metadata path for CoW saves on FW 14.42 without any key extraction.

### 4.4 Key-unwrap observation

On both the physical and CoW backup images, `/dev/pfsmgr` ioctl `0xc0845302` returned syscall
`ret=0, errno=0` but candidate bytes at +0x60 were all zero and the diagnostic word at +0x80 was
`0xffffffcb`. Passing a zeroed 32-byte key to `sceFsMountSaveData` still mounted both images and
allowed reads and writes as above. Root cause is not yet identified (possible ABI/buffer
requirements, environment-specific SBL state, or firmware behavior). Practical consequence:
**we did not need to extract or hold a usable key in the probe**, and mount/unmount succeeded.
Further firmware/runtime testing is required before relying on zero-key mounting universally;
the fallback of reading the sealed key and trying the pfsmgr unwrap remains implemented in public
projects.

### 4.5 Image creation

From the same probe:

- `sceFsUfsAllocateSaveData(fd, 32 MiB, 0, NULL)` → 0;
- `sceFsInitCreatePfsSaveDataOpt` + `CreateOpt.flags[1]=0x02` +
  `sceFsCreatePprPfsSaveDataImage(&opt, tempfile, 0, 32 MiB)` → 0;
- resulting file: 17,301,504 physical bytes; header version 2, build 20130315, mode 13,
  block size **32768**, block count 1024, `fs_ext=0`, `pfsSKKey` present at 0x800.

So new-image creation works; for a 64 KiB CoW layout the geometry (`CreateOpt.blockSize`,
allocation flags `0x80`, data-only creation followed by `/dev/pfsctldev` ioctl `0x80109115`) still
needs live testing. Also not live-tested: finalizing a **modified** protected SFO (we only wrote
back identical bytes), CoW rebuild, and installation/registration.

---

## 5. License analysis (not legal advice)

GitHub license checks on 31.12.2026:

| Project | License | Reusable in MIT SaveGuard? |
| --- | --- | --- |
| `earthonion/garlic-savemgr` | GPL-3.0 | No direct code reuse |
| `earthonion/garlic-worker` | GPL-3.0 | No direct code reuse |
| `earthonion/GarlicTransfer` | GPL-3.0 | No direct code reuse |
| `c0w-ar/ps5-sd-tool` | GPL-3.0 | No direct code reuse |
| `n0llptr/Playstation-5-Save-Mounter` | GPL-3.0 | No direct code reuse |
| `hzhreal/HTOS` | GPL-3.0 | No direct code reuse |
| `bucanero/apollo-ps4` | GPL-3.0 | No direct code reuse (PS4 anyway) |
| `rdiol12/PS5Library` | GPL-3.0 | No direct code reuse |
| `phantomptr/ps5upload` | GPL-3.0 | No direct code reuse |
| `Latif17/ps5-save-transfer` | no SPDX license detected; vendors GPL code | Do not reuse |
| `m2k7m/re-region-web` | MIT | Only SFO byte patch; no mount/crypto |

Options:

1. **Clean-room implementation (recommended if staying MIT):** implement the orchestration in
   SaveGuard from public interface facts, our own probes and a written spec. The actual crypto/PFS
   work is done by Sony firmware services, so the clean-room surface is mostly:
   device opens/ioctls, struct/ABI definitions, mount/unmount sequence, protected SFO blob format,
   PprCreate/CoW option semantics, savedata.db schema/install flow, error/rollback handling. These
   are functional interfaces/facts, not creative code; still, a lawyer should review provenance
   and the spec-writing process. Keep research notes separate from implementation.
2. **Optional separate GPL helper:** build a GPL-3.0 helper ELF from Garlic/Worker-derived code
   (with full source/notice) and have the MIT SaveGuard agent talk to it via local IPC/socket.
   This reuses proven code and is faster, but adds a GPL component to distribution; whether the
   helper is a separate program or a combined work needs legal review. User decision required.
3. **External companion tool only:** SaveGuard prepares/validates metadata and hands off to an
   externally installed tool; zero GPL integration, but not native.
4. **Relicense SaveGuard:** not realistic unless all copyright holders agree.

---

## 6. Recommended PoC plan (after a license decision)

Use a **disposable save pair** (a small game with 3 MiB saves, e.g. a test title/test profile)
and never the user's primary saves. Every step works on copies; final install is last.

### Phase A — read-only (low risk)

1. Capability check at runtime: devices/symbols present; mount a copy of a backup image; list files;
   unmount. Confirm zero-key vs pfsmgr-key behavior on the target firmware.
2. Read SFO: physical (in-PFS) and protected (PS5PARAM) variants; parse `TITLE_ID`,
   `SAVEDATA_DIRECTORY`, `FORMAT`, and both `PARAMS` Title-ID slots; compare with
   `savedata.db` row if present (`game_title_id` vs `title_id`).
3. Reject unsupported: missing skills/symbols, unknown geometry, cross-platform PS4↔PS5,
   different canonical game, account mismatch (unless explicit future resign scope), game running.

### Phase B — patch + rebuild on a copy (medium risk, still no install)

4. Mount a copy of a source-region backup; patch SFO Title ID + both PARAMS slots in the protected
   blob (and/or in-PFS SFO for physical saves); preserve keystone/account and all game files.
5. Unmount; verify geometry and hash; remount read-only and verify all fields/title IDs.
6. Optional: rebuild from scratch via PprCreate for CoW geometry; test
   `scratch_ppr_create`/`/dev/pfsctldev 0x80109115` on a disposable image.
7. Verify with a target Title ID by installing? That is Phase C.

### Phase C — install on a disposable target (highest risk; needs backup/rollback)

8. Back up the target user's `savedata.db` and target/TARGET slot (if any) first; create a
   SaveGuard `pre_restore`-style safety copy.
9. Copy finalized image to `/user/home/<uid>/savedata_prospero/<TARGET>/sdimg_<dir>`; update
   `savedata.db` via parameterized SQL (not string concatenation); copy icon; use `game_title_id`
   correctly (PARAMS title ID vs TITLE_ID).
10. Refresh/observe save list (may require leaving settings/reboot depending on cache); launch the
    target game; verify save slot appears and loads. Only then mark `confirmed` in `compat.sqlite`
    (including game version, edition, firmware, notes).
11. Rollback test: restore DB + remove/replace image; confirm the console returns to its prior
    state.

### Phase D — hardening / product integration

- Firmware matrix (9.00, 13.60, 14.42 as available), PS5 vs PS5 Pro if possible.
- Per-game edge cases: `SAVEDATA_DIRECTORY` differences, games with different `TITLE_ID` vs
  `PARAMS` title ID, nested game encryption/checksums (`chives.dat` class), DLC/edition.
- Serialize mount/save operations with backup/restore jobs; single global mount point; crash-safe
  unmount/cleanup at startup; free-space checks; write-ahead/journal; abort/cancel handling.
- Keep original backups untouched; compatibility status remains "technically written" until
  in-game confirmation.

---

## 7. Risk register

| Risk | Mitigation |
| --- | --- |
| Corrupting target save / save list | Disposable-only PoC; full `savedata.db` + image backup; rollback; never touch originals; SQL transaction/prepared statements |
| Stale/leftover mount at `/data/mount_sd` blocks later operations | One operation at a time; always unmount; check/cleanup at startup; reboot recovery |
| Kernel/panic/instability from wrong ioctl/struct/geometry | Use verified struct layouts; no guessed header writes; test on copy; validate geometry; fall back to no-op if unsupported |
| Zero-key mount not universal / pfsmgr unwrap anomaly | Treat both as runtime capabilities; probe at start; try pfsmgr unwrap then zero-key fallback; do not assume key extraction; verify firmware matrix |
| Wrong title semantics (`TITLE_ID` vs `PARAMS`) | Parse both, handle known difference; test with a title that has distinct IDs; do not silently pick one |
| Game rejects modified metadata (internal checksums/second layer) | In-game test; per-pair compatibility record; never auto-confirm; support only tested pairs initially |
| GPL contamination | Clean-room spec/provenance or separate GPL helper with legal review |
| User/account/data privacy | No key logging; no account IDs in logs/docs; temp copies only; wipe staging on completion |
| Regression in SaveGuard reliability | Feature gate/experimental; existing restore/backup paths untouched; keep native feature disabled until PoC passes |

---

## 8. Answers to the original research questions

1. **FW 14.42 feasibility:** confirmed at primitive level on our console (mount/read/write/unmount,
   protected SFO read/write, PprCreate, symbol resolution). Full re-region/install not yet tested.
2. **Crypto/key model:** no raw key extraction is required for the tested mount/read/write path; the
   console unwraps/seals through kernel services. `/dev/pfsmgr` unwrap returned candidate 0 in our
   probe, but mount still worked. Do not ship key dumps; use console services.
3. **APIs:** `libSceFsInternalForVsh.sprx` save functions; `/dev/pfsctldev` PS5PARAM ioctls;
   `/dev/pfsmgr` key ioctls; root/ucred setup as above.
4. **PFS/PPR:** image geometry read from header; PprCreate works; physical-SFO (`fs_ext=0`) vs CoW
   (`fs_ext>0`) differ (in-PFS SFO real vs zero placeholder; PS5PARAM real). CoW rebuild details
   remain to test live.
5. **Installation:** path + `savedata.db` row + icon, per public code; new-slot creation is the
   riskiest part; donor-save install is safer. Must test on disposable title.
6. **Metadata patch:** sample rule (3 SFO bytes + optional chives.json) is the minimum for NFS
   Unbound; per-game `SAVEDATA_DIRECTORY`/dual-title-ID/inner-checksum cases need explicit rules.
7. **Compatibility:** metadata checks can prefilter; actual game acceptance still requires in-game
   verification; record per pair/version/edition/firmware.
8. **Licensing:** all mature implementations are GPL-3.0; clean-room or separate GPL helper/legal
   decision is prerequisite.
9. **Safety:** copy-only staging, DB/image backup, rollback, serialized mount, no original writes;
   risks are manageable but real.
10. **Effort:** bounded PoC likely days-to-2-weeks of focused work now that primitives are known;
    hardening/firmware matrix/UI integration is a larger feature (weeks), plus license review.
11. **Verdict:** **Conditional GO** — technically feasible via console save services; license
    choice and disposable PoC are the next gates. No new crypto engine needed.

---

## 9. Sources

Accessed 31.12.2026:

- `earthonion/garlic-savemgr` (GPL-3.0) – https://github.com/earthonion/garlic-savemgr
  - `src/main.c` (save scan/mount/unmount, import/export/install, `/api/create_pfs`, `/api/encrypt_upload`, `/api/import_finish`)
  - `src/CMP/native_key.c` (`/dev/pfsmgr` ioctl `0xc0845302`, candidate layout at +0x60, result at +0x80)
  - `src/CMP/pfs_rebuild.c` (`/dev/pfsctldev` CoW ioctl `0x80109115`, physical-SFO finalization)
  - `src/CMP/ps5param.c` (`PS5PARAM` blob, `/dev/pfsctldev` ioctls `0xC0189111`, `0x80189112`, `0xC0209116`, `0x80209118`)
  - `src/CMP/chives.c`, `src/CMP/chives.h` (header geometry offsets)
  - `Makefile` (`libSceFsInternalForVsh`, `kernel`, `kernel_sys`)
  - Issues/PRs #56 (14.42 SDK gate), #57 (14.42 import warning), #65 (14.42 real-world 28 saves, Nioh 2 dual title IDs)
- `earthonion/garlic-worker` (GPL-3.0) – https://github.com/earthonion/garlic-worker
  - `src/ps5/savedata.c/.h`, `src/ps5/chives.c`, `src/ps5/pfs_rebuild.c`; commits `53b1e5f`, `8a92add`, `58409148`.
- `c0w-ar/ps5-sd-tool` (GPL-3.0) – https://github.com/c0w-ar/ps5-sd-tool
  - `source/sd.c`, `include/sd.h`, `source/db.c`, `include/db.h` (mount/create/DB insert/update).
- `rdiol12/PS5Library` (GPL-3.0) – https://github.com/rdiol12/PS5Library
  - `docs/SAVES.md` (verified save paths/DB, donor-save safety, new-slot creation caution).
- `bucanero/apollo-ps5` issue 1 (GPL-3.0 repo) – https://github.com/bucanero/apollo-ps5/issues/1
  - `ps5_sd_mount.c` PoC snippet (mount key at 0x800, `/dev/pfsmgr`, `sceFsMountSaveData`).
- `phantomptr/ps5upload` (GPL-3.0) – https://github.com/phantomptr/ps5upload
  - v7.0.17 release notes: Open save / Close & write back uses `/dev/pfsmgr` + `sceFsMountSaveData`
    from a copy under `/data` (Garlic recipe credited; verified on FW 13.60).
- `earthonion/GarlicTransfer` (GPL-3.0) – https://github.com/earthonion/GarlicTransfer
  - ReRegion flow: optional local keystone, worker requires destination keystone.
- `hzhreal/HTOS` (GPL-3.0) – https://github.com/hzhreal/HTOS `utils/orbis.py` `reregion_write`.
- `Latif17/ps5-save-transfer` (no SPDX license; vendors GPL code) – not reused.
- psdevwiki IOCTL list (PS4/PS5) – `C0845302` = `sceSblSsDecryptSealedKey`:
  https://psdevwiki.com/ps4/IOCTL
- Local ps5-payload SDK stubs – `libSceFsInternalForVsh.so` exports the save symbols listed above.
- Live probe logs on test PS5 FW 14.42, 31.12.2026 (transient; no keys/account IDs logged).

---

## 10. Handover note

The original ChatGPT handover (`docs/HANDOVER_NATIVE_REREGION_FOR_CHATGPT.md`) listed questions
for external research. This document answers them to the level needed for a decision. The
remaining work is no longer open-ended reverse engineering of crypto; it is a scoped prototype
plus licensing decision. Do not flip `check_reregion` / `transfer_supported` in the product until
the disposable PoC, rollback test and in-game confirmation succeed on the target firmware.

---

## 11. Implementation progress after decision (Option B, 31.12.2026)

The project owner chose **Option B: clean-room implementation inside the single MIT SaveGuard
agent**, no separate GPL helper.

### Increment 1 — capability probe + header inspect (done, live-tested)

- New clean-room module `payload/src/sg_native.c/.h` (independent implementation; no GPL code):
  - `get_native_info`: read-only capability probe (devices via stat, `dlopen` of
    `libSceFsInternalForVsh.sprx`, symbol resolution). No credential change, no save access.
    Live result: `experimental_available:true`, all 3 devices present, all 7 save symbols resolved.
  - `inspect_native_image`: read-only 4 KiB header inspection below `/data/PS5SaveGuard/` or
    `/mnt/` (rejects `..`/backslash/other paths). Live result on an 8 MiB PPSA29141 test copy:
    version 2, build 20130315, mode 13, block size 65536, block count 128, `fs_ext=0`,
    `sealed_key_magic:true`, `protected_blob_nonzero:false`, `geometry_valid:true`.

### Increment 2 — copy-only mount + metadata/file read (done, live-tested)

- Added `inspect_native_save_copy` RPC (development diagnostic; copies only images below
  `/data/PS5SaveGuard/tmp/`, never mounts or modifies the source):
  - copies source to a private staging file, elevates credentials temporarily (authid
    `0x4800000000000010`, caps[7]|=0x40, seteuid 0) and always restores them;
  - tries protected `PS5PARAM` SFO read via `/dev/pfsctldev` (`0xC0189111`, fallback `0xC0209116`);
  - mounts the staging copy with `sceFsMountSaveData` (`budgetid="system"`, pfsmgr key unwrap
    attempted with zero-key fallback), lists regular files, reads in-PFS `sce_sys/param.sfo` only
    when no protected blob exists, unmounts and deletes staging.
- Live results on FW 14.42 (dev agent; temp copies; source CRC32 unchanged before/after):
  - **Physical save** (8 MiB PPSA29141 copy, `fs_ext=0`): 181 ms. `metadata_source:"mounted_sce_sys"`,
    SFO `title_id=PPSA29141`, `savedata_directory=Data`, `format=ppr`, `main_title=LEGO® Party!`,
    `savedata_blocks=128`, `system_blocks=0`; files: `sce_sys/param.sfo` 2860 B, `sce_sys/keystone`
    96 B, `sce_sys/icon0.png` 107,548 B, `userdata` 2300 B; CRC32 `da99d411` unchanged.
  - **Modern CoW save** (20 MiB PPSA21567 copy, `fs_ext=160`): 290 ms.
    `metadata_source:"protected_ps5param"`, SFO `title_id=PPSA21567`,
    `savedata_directory=sce_sdmemory`, `format=ppr`, `main_title=Gespeicherte Daten`,
    `savedata_blocks=160`, `system_blocks=160`; files: `sce_sys/param.sfo` 3072 B placeholder,
    `sce_sys/keystone` 96 B, `memory.dat` 2 MiB; CRC32 `2d12caa1` unchanged.
  - No staging files/mount directories remained in `/data/PS5SaveGuard/tmp`.
- Agent rebuilt: `payload/dist/ps5_saveguard_agent.elf` 5,013,936 B; installer rebuilt with the
  new agent embedded (dev version still 0.7.0). Dev agent removed, official 0.7.0 agent restored
  via installer; `/health` reports `0.7.0`; full suite 114 tests OK (1 skipped).
- Product capability remains unchanged: `native_reregion_supported:false`,
  `transfer_supported:false`; no SFO write, install or savedata.db action is wired.

### Increment 3 — SFO patch + finalize + remount verification on copies (done, live-tested)

`patch_native_test_copy` (path below `/data/PS5SaveGuard/tmp/`, target Title ID) copies the image,
validates the pair via the game DB (`sg_gamedb_can_reregion`: same canonical game, same platform,
different Title ID), replaces all 9-byte source Title-ID occurrences in the SFO, writes the
protected `PS5PARAM` blob (CoW) or the mounted `sce_sys/param.sfo` (physical), finalizes/unmounts,
remounts, reads back and checks that only the Title ID changed while directory/format/title/
blocks/list-param stayed identical:

- Physical copy PPSA29141 -> PPSA29140: 295 ms, 3 occurrences, `mounted_sce_sys_write_unmount`,
  remount verification OK, metadata preserved; SFO `Data`, `ppr`, `LEGO® Party!`, 128 blocks.
- CoW copy PPSA21567 -> PPSA21564: 363 ms, 3 occurrences, `protected_ps5param_write`,
  remount verification OK, metadata preserved; SFO `sce_sdmemory`, `ppr`, `Gespeicherte Daten`,
  160/160 blocks.
- Wrong-game pair (PPSA29141 -> PPSA21564) rejected: `reregion_pair_rejected:different_game`.
- Same-title target rejected: `source_and_target_title_id_identical`.
- Source image SFO still original afterwards; source untouched.

### Increment 4 — disposable install + `savedata.db` + rollback (done, live-tested)

`install_native_test_copy` combines patch/finalize/verify with installation for a local user
(`1b651ec6`), refusing existing target file or DB row (`overwrite` is not supported in this
disposable PoC). Before any DB write it copies the user's `savedata.db` to a backup path under
tmp; it inserts a row inside a SQLite transaction using the account ID of existing rows for
that user, image capacity blocks from the header, `free_blocks` from `statvfs` while mounted,
and `system_blocks` from `fs_ext`.

Live results (target files/rows did not exist; console DB was backed up beforehand to
`db_inspect/savedata_before_install_20261231.db`, SHA-256
`57A458525269401A25D8AD87962BCC76BC85822DC8D71558796E2F0D33C2C9B2`, 81,920 B):

- Physical PPSA29141 -> target PPSA29140, dir `Data`: 395 ms, row id 244, image
  `/user/home/1b651ec6/savedata_prospero/PPSA29140/sdimg_Data`, `blocks=128`, `free_blocks=102`,
  `size_kib=8192`, `system_blocks=0`, DB backup 81,920 B.
- CoW PPSA21567 -> target PPSA21564, dir `sce_sdmemory`: 587 ms, row id 245, image
  `.../PPSA21564/sdimg_sce_sdmemory`, `blocks=320`, `free_blocks=264`, `size_kib=20480`,
  `system_blocks=160`, DB backup 81,920 B.
- Fresh DB readback: exactly the two new rows existed; all 241 existing rows unchanged.
- `rollback_native_test_install` for both: `row_deleted:1`, `file_removed:true`, `dir_removed:true`;
  second rollback idempotent (`row_deleted:0`, false, false). After both rollbacks the DB had 241
  rows logically identical to the baseline (same dicts for every row); target directories absent.
  SQLite `sqlite_sequence`/file bytes naturally advanced; the full DB backup is retained.

### Increment 5 — installed target game launch smoke test (Sackboy, not full in-game confirmation)

- Source backup: `backup_000197` (PPSA01288 Sackboy EU, user 1b651ec6, verified). Extracted copy to
  tmp; it contains `PPSA01288/sdimg_SaveGame` and `PPSA01288/sdimg_sce_bu_SaveGame`. Both SFOs use
  `SAVEDATA_DIRECTORY=SaveGame`; only the primary image is installed to avoid a duplicate slot
  (important product rule for `sdimg_sce_bu_*` mirrors).
- Installed patched copy (PPSA01288 -> PPSA01289, US, user 1b651ec6, target had no save): 1.9 s,
  row id 246, `blocks=1369`, `free_blocks=1305`, `size_kib=87616`, `system_blocks=0`.
- Launched installed target game PPSA01289 via PS5Upload; `eboot.bin` PID 232 stayed alive for
  the observation window (>15 s) and the target save directory contained only the installed
  `sdimg_SaveGame`. No visual/controller-driven load test was possible with the available
  tooling (no physical controller/automated in-game navigation), so **in-game acceptance is not
  confirmed yet**; this is only a launch smoke test.
- Stopped the game via PS5Upload, rolled back: row/file/dir removed; DB rows back to 241
  logically identical to baseline; temp test files removed; official 0.7.0 agent restored.

### Increment 6 — product-level re-region from a real backup, DIRT5 result (historical; 0.11 migration resets the legacy local row to untested)

`native_reregion_backup` (`backup_id`, `target_title_id`) runs the complete backend flow from
an actual SaveGuard backup:

1. validate backup ID, read/parse `meta.json` (`sg_meta_from_json`), require PS5 + verified status;
2. check target title not running; `sg_zip_test` verifies the archive; extract into `tmp`;
3. find the save directory, collect primary `sdimg_*` images and skip `sdimg_sce_bu_*` mirrors;
4. for each primary image: patch all Title-ID occurrences (protected PS5PARAM / mounted SFO),
   finalize/unmount, remount+verify, capture geometry and `statvfs` free blocks;
5. gate the pair via the game DB (`sg_gamedb_can_reregion`: same canonical game, PS5, different
   Title ID, not marked incompatible/unsupported); existing target data requires explicit
   `overwrite:true` plus a full snapshot (Increment 8);
6. copy all finalized images to `/user/home/<uid>/savedata_prospero/<target>/sdimg_<dir>`;
7. insert all `savedata` rows in one SQLite transaction; cleanup staging; report
   `compatibility_status:"technically_installed_unconfirmed"`, `in_game_confirmed:false`,
   `source_backup_modified:false`, skipped mirrors, slots and row ids.

**Live DIRT5 test (user suggestion; EU saves exist, console has US game):**

- Backup `backup_000152` (PPSA01551 EU, DIRT5, user 1b651ec6, verified; 590,400,284 B archive).
- Target `PPSA01552` (DIRT5 US, **installed on the console**, no existing save for user
  1b651ec6).
- `native_reregion_backup` completed in 35–43 s across rollback/reinstall runs (final row id 249):
  - `slots_installed:1` (`DIRT5`), `mirrors_skipped:1` (`sdimg_sce_bu_*`),
    `blocks=4505`, `free_blocks=4445`, `size_kib=288320`, `system_blocks=0`,
    `occurrences_patched=3`, `metadata_source:"mounted_sce_sys"`;
  - target file `/user/home/1b651ec6/savedata_prospero/PPSA01552/sdimg_DIRT5` (295,239,680 B);
  - persistent safety backups `/data/PS5SaveGuard/reregion_safety/PPSA01552_*` and a local
    baseline backup; source backup and all other rows unchanged.
- **Result: not confirmed / game failed.** Launching the patched EU save on the US game reached
  the startup confirmations and then closed/crashed; the user reproduced this both online and
  offline. A fresh US DIRT5 save created by the game itself stayed alive when given the same
  spaced Cross confirmations, and its SFO differs from the EU source in additional `PARAMS`
  fields (`offsets 76/77, 92, 104..107`) and `SAVEDATA_REVISION`; profile files
  (`public.prf`, `private.prf`, `items.prf`, `settings.prf`) are byte-identical between EU source
  and installed patched image. Root cause is unresolved (possible game-version/profile layout or
  save-format incompatibility), so the pair was stored as `incompatible` in `compat.sqlite`
  (user_confirmed true, source `user_in_game_test`, 2026-12-31) and is blocked by the native gate.
  The failed DIRT5 target save/row is removed during final cleanup.

### Increment 7 — Stray multi-slot product test (in-game confirmed)

- Backup `backup_000201` (PPSA02101 EU, Stray, user 1b651ec6, verified).
- Target `PPSA02100` (Stray US, installed). `native_reregion_backup` installed **2 slots** in
  4.0 s: `Global` (48 blocks, 3 occurrences) and `SlotsSlot1Data` (505 blocks, 3 occurrences),
  rows 250/251; `mirrors_skipped:2`. Source backup untouched.
- First launch immediately after direct DB insertion caused a one-off console crash; after the
  reboot/storage repair the rows and both image files were intact. Relaunching Stray then
  stayed alive (PID 95) and the **user confirmed the save loaded in-game and closed the game**
  (2026-12-31). `set_save_compatibility` recorded `confirmed` for PPSA02101 -> PPSA02100 with
  `user_confirmed:true`, source `user_in_game_test` (never set automatically by the native flow;
  install response remains `technically_installed_unconfirmed` / `in_game_confirmed:false`).

### Increment 8 — overwrite with full snapshot + rollback, product gating

- `native_reregion_backup` accepts optional boolean `overwrite` (default `false`). Existing target
  dir or DB rows are refused with `target_save_exists:overwrite_required` /
  `target_save_db_row_exists:overwrite_required` unless `overwrite:true`.
- With overwrite the flow snapshots before any change into
  `/data/PS5SaveGuard/reregion_safety/<target>_<pid>_<seq>/`:
  `savedata.db.bak` (full DB copy), `target_files/` (recursive copy of the previous target
  directory), and `manifest.json` (kind, target, user, backup id, timestamp,
  `target_dir_existed`). New images are staged under temporary names, rows are replaced in one
  SQLite transaction, temp files are renamed into place and stale old files are removed. Any
  failure after the commit point restores DB rows and files from the snapshot in cleanup.
- New RPC `rollback_native_reregion(snapshot_dir, target_title_id, user_id)` validates the path
  (direct child below `/data/PS5SaveGuard/reregion_safety/`), verifies the manifest matches the
  target/user, deletes current target rows, restores the snapshot rows with original IDs, and
  replaces the target directory with the snapshotted files (or removes it if it did not exist).
  The snapshot directory is kept for audit.
- Product gating: `get_gamedb_info.reregion` and `check_reregion` now report native transfer for
  qualifying PS5 same-game cross-region pairs (`native_reregion_available`,
  `overwrite.supported:true`), and report `compatibility_incompatible`/`compatibility_unsupported`
  (transfer false) when the pair is blocked in `compat.sqlite`.
  `get_native_info` reports `native_reregion_supported:true`,
  `stage:"product_experimental_overwrite_snapshot"`, `overwrite_supported:true`,
  `snapshot_rollback_supported:true`; `get_capabilities` lists the native methods and
  `native_reregion:true`/`native_reregion_overwrite:true`.

**Live overwrite/rollback tests (31.12.2026):**

- No-overwrite refusal on existing Stray target -> `target_save_exists:overwrite_required`.
- DIRT5 marked `incompatible` -> `native_reregion_backup` refused with
  `reregion_pair_rejected:compatibility_incompatible`.
- Stray overwrite (`backup_000201` -> PPSA02100, `overwrite:true`): 5.0 s; snapshot
  `PPSA02100_103_4`; `target_overwritten:true`, `old_rows_removed:2`, `old_files_snapshotted:2`,
  new rows 252/253. `rollback_native_reregion` (0.6 s): `rows_deleted:2`, `rows_restored:2`,
  `files_restored:2`; DB logically identical to pre-overwrite (243 rows) and both image SHA-256
  hashes identical.
- Non-overwrite Sackboy flow (`backup_000197` -> PPSA01289): 10.7 s; snapshot
  `PPSA01289_103_7`, `target_overwritten:false`, row 254. Rollback: `rows_deleted:1`,
  `rows_restored:0`, `files_restored:0`, target dir removed, DB logically identical to pre-test
  (243 rows).
- Invalid snapshot path rejected (`invalid_snapshot_dir`); mismatched manifest rejected
  (`snapshot_manifest_mismatch`).
- Agent built: `payload/dist/ps5_saveguard_agent.elf` 5,064,944 B; installer rebuilt with the
  new agent embedded; full Python suite passes (see `CHANGELOG.md`).

### Increment 9 — Need for Speed Unbound multi-slot overwrite (in-game confirmed)

- The user asked to replace the US NFS Unbound save (`PPSA01716`) with the EU save
  (`PPSA01717`, `backup_000193`). The existing US save (5 slots, rows 235–239 plus a fresh
  empty save with 3 slots/6 files created by launching the US game) was backed up locally and
  removed/overwritten.
- `native_reregion_backup` (`backup_000193` -> `PPSA01716`, `overwrite:true`) completed in
  13.4 s: **5 primary slots installed** (`PROFILEOPTIONS` 544/0 blocks, `wraps` 544/0,
  `sce_sdmemory` 320/160, `sce_sdmemory1` 320/160, `sce_sdmemory2` 320/160; 3 occurrences each,
  physical and CoW/protected-PS5PARAM paths both exercised), 2 `sdimg_sce_bu_*` mirrors skipped,
  rows 260–264; fresh US target snapshot at
  `/data/PS5SaveGuard/reregion_safety/PPSA01716_111_7/` (`old_rows_removed:3`,
  `old_files_snapshotted:6`). Original EU save under `PPSA01717` untouched.
- The user confirmed the EU progress appeared/loaded in the US game; compatibility record
  `PPSA01717 -> PPSA01716` stored as `confirmed` (`user_confirmed:true`, source
  `user_in_game_test`, 2026-12-31). The install response itself remained
  `technically_installed_unconfirmed` / `in_game_confirmed:false` until this separate confirmation.
- DIRT5 follow-up: even a fresh US save created by the unmodified US game (and no save) failed to
  start on this console, so DIRT5 was not a usable re-region test target here; its test save was
  removed. The legacy local `incompatible` row is reset to untested by the 0.11 migration
  (`dirt5_legacy_incompatible_reset_0_11`); 0.11 shows the pair as Untested with a warning and no blanket block.

### Increment 10 — GTA VI save port (in-game confirmed)

- The installed GTA VI (`PPSA38500`) save (5 slots, rows 230–233/243) was backed up locally and
  removed; the other on-console GTA VI save (`PPSA01547`, rows 222–225) was kept untouched.
- `native_reregion_backup` (`backup_000170` -> `PPSA38500`, `overwrite:true`) completed in 3.0 s:
  **4 primary slots installed** (`SAVEDATAPlayer`, `SAVEDATASARC0000`,
  `SAVEDATASettingsProfileSettings`, `sce_sdmemory`), all through the protected PS5PARAM/CoW path,
  3 Title-ID occurrences patched per slot, rows 268–271; snapshot
  `/data/PS5SaveGuard/reregion_safety/PPSA38500_111_13/`. Original `PPSA01547` save untouched.
- The user confirmed the ported save (progress / "Das Ende des Weges") loaded in-game on
  2026-12-31; compatibility `PPSA01547 -> PPSA38500` recorded as `confirmed`
  (`user_confirmed:true`, source `user_in_game_test`). Note the game DB labels both releases EU
  (different Title IDs / content IDs); native port still succeeded.

### Increment 11 — safe save deletion from the Spiele menu

- New backend RPCs `delete_save_data(title_id, user_id, platform)` and
  `rollback_deleted_save(snapshot_dir, target_title_id, user_id)` in `sg_native.c`/`sg_rpc.c`.
  Deletion refuses running games, copies the user's `savedata.db` and complete save directory into
  `/data/PS5SaveGuard/reregion_safety/delete_<title>_<uid>_<pid>_<seq>/` (`savedata.db.bak`,
  `target_files/`, `manifest.json` kind `save_delete_snapshot`), then removes the title rows and
  save directory; failure after the snapshot point restores it automatically.
- GUI: Spiele detail adds **Spielstand löschen** for the selected profile or all profiles with
  confirmation dialog (`delete_save`), progress/result message and snapshot path; labels
  translated into all supported languages.
- Live FW 14.42 backend test on DIRT5 US save: delete 4.8 s (`rows_deleted:1`,
  `files_snapshotted:1`, snapshot `delete_PPSA01552_1b651ec6_109_1`); rollback 4.5 s
  (`rows_restored:1`, `files_restored:1`). Final agent 5,081,792 B (`fc5a9c40…`), GUI
  `eefc064e…`, installer 14,959,856 B (`1d35b0d9…`) installed; app running. The full
  GUI flow (delete NFS US save → port EU save → load in game) is left for the user's GUI test.

### Remaining open work

1. GUI integration is implemented in `gui-fixes-v0.7.0/build_gui_fix7.py` (tab order Übersicht
   → Spiele → Sicherungen → Re-Region → Protokoll → Einstellungen; Re-Region lists only installed
   games with on-console saves whose Title ID differs from the installed version (regardless of
   region), detail shows source region/Title-ID/date-time/size/
   compatibility with unsupported marking, Portieren + overwrite + in-game confirmation +
   persistent last-port rollback live in Re-Region; neutral Settings game-database panel; all new
   labels translated into all supported languages). Built image/installer were live-installed on
   FW 14.42; Re-Region card wrapping and the game-selection freeze (unsupported
   `Date.toISOString()` in the PS5 React runtime, replaced by epoch UTC formatting) were fixed and
   verified by opening/closing all six listed games without freeze. Full visual screenshot capture
   from PC requires Remote Play credentials; see `docs/gui-reregion-fix-report.md`.
2. Firmware matrix beyond FW 14.42, PS4 native support (not supported), and DIRT5 root-cause/
   version-compatibility investigation (pair currently `incompatible`).
3. Multi-user/account-mismatch policy and additional per-game edge cases; keep every install
   result unconfirmed until explicit in-game confirmation; native progress/job event stream and
   backend snapshot listing are optional follow-ups (GUI currently uses busy state + persisted
   last-port snapshot). No new release without user approval.
