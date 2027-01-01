# Structure of the backups

## Overview

The SaveGuard agent on PS5 runs its repository under **`/data/PS5SaveGuard/backups/`**. Each backup is a separate atomically created folder with `backup_NNNNNN` identifier. Additionally, each backup is mirrored to the selected console drive except for target `local`.

```text
/data/PS5SaveGuard/
├─ config.json                    App settings (CONFIG.md)
├─ state.json                     {schema_version, paused, next_job_seq, next_backup_seq}
├─ agent_token.txt                LAN token (if set)
├─ activity.txt                   Saved playtime counters
├─ backups/
│  ├─ backup_000001/
│  │  ├─ meta.json                Metadata (this document)
│  │  ├─ payload.zip              Save archive (ZIP, Deflate)
│  │  └─ icon0.png                Cover copy (/user/appmeta/<title_id>/icon0.png), optional
│  └─ .tmp_backup_000002_<pid>/   Backup staging (removed on startup)
├─ logs/saveguard.log[.1]         JSONL event log
└─ tmp/                           Staging/Rollback/Journal for restore and temporary archives (cleared at startup)
```

Mirrored copies (Objective `m2`, `usb`, `internal`):

```text
<mount>/PS5SaveGuard/<title_id>/<user_id>/<backup_id>.zip
<mount>/PS5SaveGuard/<title_id>/<user_id>/<backup_id>.json    (copy of meta.json)
```

- `m2` → `/mnt/ext*` (prefers `/mnt/ext1`, in the test the 2-TB-M.2)
- `usb` → `/mnt/usb0…7` (first writable, no placeholder mount)
- `internal` → `/data/PS5SaveGuard/...` (the repository itself)

`<title_id>` is the game title ID (e.g. `PPSA29141`), `<user_id>` is the local profile shortcut (`user_` + Hex of the PS5 user ID). For games with shared save title ID (E.g. ELDEN RING: game `PPSA04609`, game levels under `PPSA03169`) is in `meta.json` additionally `save_title_id`; the mirror folders use the game title id.

## `payload.zip`

- It is created by the On-Console agent directly from the raw game status folder: `/user/home/<uid>/savedata_prospero/<TITLE>` (PS5) or `/user/home/<uid>/savedata/<TITLE>` (PS4).
- ZIP (Deflate; classic ZIP without ZIP64 → Archive and entries must remain < 4 GiB), entries `<title_id>/<relative path>`, e.g. `PPSA29141/sdimg_Data` (8,388,608 bytes). ZIP comment: `{"ps5saveguard":"save-backup","schema":1,"title_id":"…","user":"…"}`.
- Contains all files of the save folder (PS5: `sdimg_*` images; PS4: `sdimg_*` + `.bin` keys; more files/subfolders like `sce_sys` are taken away). Empty directories are not shown as entries.
- **No decryption, no signature/account binding change:** The sealed save images are zipped byte-identical and rewritten byte-eidentically in the restore. A restore is only allowed in the same profile and title.
- `sg_zip_test` checks each entry by unpacking + CRC32 + size comparison when creating (if `verify_integrity: true`) and `verify_backup`.
- **PS5Upload Archives** (Comments contain `"ps5upload"`) are also accepted during the restore: naked top-level files (not `sdimg_*`, not `*.bin`) get the prefix `sdimg_` as with PS5Upload. Archives created by SaveGuard are not affected by this renaming.
- In the Python mock `payload.zip` is a small synthetic ZIP with `savedata.bin` (32 KiB) and `mock_save.json`.
- `compressed` in `meta.json` is always `true` (deflate) for agent archives; `compression: false` in the configuration does not change anything.

## `meta.json`

Schema path: `backups/<backup_id>/meta.json` on PS5. It is written atomic (temporary file + `fsync` + `rename`) in the staging folder before the commit. `schema_version` is `1`.

### Required fields from the order

| Field | Type | Description |
|---|---|---|
| `schema_version` | Integer | Version of this metadata schema (`1`). |
| `backup_id` | String | Unique, continuous identifier `backup_000001`, `backup_000002`, ... (never reused). |
| `title_id` | String | Game title ID (key from `get_games`). |
| `game_name` | String | Game name (Agent: `titleName` from `/user/appmeta/<title>/param.json`; Fallback Title ID). |
| `platform` | String | `"PS5"` or `"PS4"` (from the save folder `savedata_prospero`/`savedata`, from the title ID apps). |
| `user_id` | String | Local profile, `user_` + 8 hexa digits (e.g. `user_1b651ec6` = PS5 user ID 459611846). |
| `game_version` | String | `contentVersion` of `param.json` (e.g. `"01.000.000"`), otherwise `"unknown"`. |
| `created_at` | Time stamp | Time of completion, UTC, `YYYY-MM-DDTHH:MM:SSZ`. |
| `session_minutes` | Integer | Rounded game time of the triggering session (`(seconds+30)/60`); `0` for manual and `pre_restore` backups. |
| `size_bytes` | Integer | Size of `payload.zip` in bytes (compressed archive). |
| `destination` | String | In fact, the target used is `"m2"`, `"usb"`, `"internal"` or `"local"`. Fallback has the target. |
| `backup_type` | String | `"automatic"`, `"manual"`, `"pre_restore"` (automatic security protection before any restoration). |
| `protected` | Boolean | Fire protection; never automatically removed; `delete_backup` denied with E013. |
| `compressed` | Boolean | Whether the archive contains compressed entries (Agent: `true`). |
| `integrity_status` | String | `"verified"`, `"unverified"`, `"corrupt"`, `"missing"`. |
| `checksum` | String | SHA-256 of `payload.zip` (64 Hex characters, small). |
| `icon` | String or `null` | `"icon0.png"` if a cover copy is in the backup folder, otherwise `null`. |

### Extension fields (stable from Schematic 1)

| Field | Type | Description |
|---|---|---|
| `save_title_id` | String | Title ID of the save folder (for shared saves different from `title_id`). |
| `size_uncompressed_bytes` | Integer | Sum of uncompressed sizes of all archive entries. |
| `archive_entries` | Integer | Number of files in the archive. |
| `source_fingerprint` | String | `"sha256:"` + first 32 Hex characters of a SHA-256 about the content of the save folder (Tag `SGSAVE-FP-V2`, sorted relative paths, file sizes and file contents). |
| `trigger` | String | `"manual"`, `"game_exit"`, `"game_switch"`, `"game_crash"` or `"pre_restore"`. |
| `note` | String or `null` | Note (≤ 300 characters) for manual backups; at `pre_restore` reference to the restored backup. |
| `mirror` | Object or `null` | `{destination, mount, path, metadata_path, crc32, verified}`; `null` at `local`. `crc32` = CRC32 of `payload.zip` (8 hex), `verified` = confirmed by CRC32 at the target. |
| `last_verified_at` | Time stamp or `null` | Last successful test time (for installation with `verify_integrity: true` or after `verify_backup`). |
| `restored_at` | Time stamp or `null` | Last successful recovery time. |
| `restored_count` | Integer | Number of successful restores from this backup. |
| `created_by` | String | `"PS5 SaveGuard Agent 0.2.1"` and `"PS5 SaveGuard mock seed"` respectively. |
| `payload_available` | Boolean | **Only runtime field** `get_backups`/`protect_backup`; not `meta.json`. `false`, if `payload.zip` is missing (then `integrity_status` effectively `"missing"`). |

### Example (Agent backup, shortened)

```json
{
  "schema_version": 1,
  "backup_id": "backup_000001",
  "title_id": "PPSA29141",
  "save_title_id": "PPSA29141",
  "game_name": "LEGO® Party!",
  "platform": "PS5",
  "user_id": "user_1b651ec6",
  "game_version": "01.000.000",
  "created_at": "2026-12-30T10:55:04Z",
  "session_minutes": 0,
  "size_bytes": 8261580,
  "destination": "m2",
  "backup_type": "manual",
  "protected": false,
  "compressed": true,
  "integrity_status": "verified",
  "checksum": "1afe219eacbb05d562d743c576cbe9bf360af542107577be6c22410b68db4da9",
  "icon": "icon0.png",
  "size_uncompressed_bytes": 8388608,
  "archive_entries": 1,
  "source_fingerprint": "sha256:…",
  "trigger": "manual",
  "note": "Agent-Live-Test 2026-12-30",
  "mirror": {
    "destination": "m2", "mount": "/mnt/ext1",
    "path": "/mnt/ext1/PS5SaveGuard/PPSA29141/user_1b651ec6/backup_000001.zip",
    "metadata_path": "/mnt/ext1/PS5SaveGuard/PPSA29141/user_1b651ec6/backup_000001.json",
    "crc32": "65f342f2", "verified": true
  },
  "last_verified_at": "2026-12-30T10:55:04Z",
  "restored_at": null,
  "restored_count": 0,
  "created_by": "PS5 SaveGuard Agent 0.2.1"
}
```

A complete example of three mock backups (automatic, manual, `pre_restore`) is in `backups.example.json`.

## Integrity

| Status | Meaning | Transitions |
|---|---|---|
| `verified` | SHA-256 is correct, archive is readable; with `verify_integrity: true` additional ZIP depth test and CRC32 mirror copy successful. | When created with `verify_integrity: true`; `verify_backup`, `unverified`/`corrupt` can reset to `verified` if the files are intact. |
| `unverified` | Created with `verify_integrity: false` (only SHA-256, no depth test/mirror CRC). Unrecoverable until `verify_backup` was successful; never deleted automatically and not counted to `max_versions`. | → `verified` or `corrupt` by `verify_backup`. |
| `corrupt` | SHA-256 or ZIP/mirror testing failed. | Stays until manual deletion; `verify_backup` can confirm the local backup as `verified` with intact local archive and only damaged mirror (mirror remains `verified: false`). |
| `missing` | `payload.zip` missing (in `verify_backup` recognized or maturity value). | Unrecoverable; `verify_backup` delivers E006. |

Check details (Agent): SHA-256 over the entire `payload.zip`; ZIP depth test (`sg_zip_test`: each entry is unpacked, CRC32 and size compared); mirror check by CRC32 of the copy to M.2/USB against the local CRC32. If the mirror is not readable (data carrier away), the local backup remains `verified`; `verify_backup` ends with `completed`, `mirror_status: "unavailable"` and a warning. If the Mirror CRC32 turns off, the process stops with
E005 (`mirror_checksum_mismatch`) failed, local backup remains `verified`.

## Creation and crash security (Agent)

1. Target availability is checked (fast failure with E001 before creating an archive).
2. Backup ID is reserved from `state.json` (`next_backup_seq`).
3. Staging folder `/data/PS5SaveGuard/backups/.tmp_<backup_id>_<pid>/` is created.
4. `payload.zip` is written directly from the save folder (Deflate, CRC in the Data-Descriptor).
5. At `verify_integrity: true`: ZIP depth test, SHA-256, CRC32. Fails: Staging is deleted, no entry is created, old backups remain untouched.
6. Cover `icon0.png` is copied from `/user/appmeta/<title_id>/icon0.png` (if available).
7. Mirroring: `mkdir -p` of the target folder to `<mount>`, copy `payload.zip` → `<backup_id>.zip`, CRC32 comparison; optional fallback (E001/E002/E009). Failed attempts are corrected.
8. `meta.json` is written in the staging folder; the folder is written with **of** `rename` moved to `backups/<backup_id>/` (atomic commit). After that `meta.json` is copied to the mirror as `<backup_id>.json` (error = warning).
9. Only now – at `integrity_status: "verified"` and `backup_type != "pre_restore"` – the retention (retention) for the group runs. `pre_restore` backups deliberately do not trigger retention, so that the source to be recovered is not deleted during the restore.
10. When you start, the agent removes `.tmp_*`-rest and emptys `tmp/`; a mirror meta file is removed when loading.
    The repository itself, if the archive on the mirror still exists.

## Recovery and Journal

1. `restore_backup` synchronously checks profile uniformity (E007), `integrity_status == verified` (E005), existing `payload.zip` (E006) and that the title does not run (E004).
2. The worker rechecks the SHA-256 to determine the target save path (existing path or default path `/user/home/<uid>/(savedata_prospero|savedata)/<title>`) and, if a save exists, first creates a `pre_restore` backup (same sequence as above). Errors will stop.
3. `sg_restore_archive`: Unpack archive after `tmp/stage_<…>/` (path check, no `..`/absolute paths, no encrypted or unknown compression methods; optional PS5Upload-`sdimg_` rule), create destination folder if necessary, copy current content to `tmp/rollback_<…>/`, write Journal `tmp/restore.journal` (row 1 destination path, line 2 rollback folder), empty target, copy staging content with `fsync` per file,
   `sync()`, remove journal and temporary folders.
4. Errors in the middle: Empty target, copy rollback back, remove journal, process `failed`.
5. Crash/Power failure: On the next start, `sg_restore_recover` finds the journal, emptys the target and copies the rollback; only after that, `tmp/` is emptied. If the rollback fails, `tmp/` is retained for manual rescue and the error is logged.

## Storage (retention)

Applies to each group `(title_id, user_id)` and runs after each successfully verified new backup (except `pre_restore`) and after a successful `verify_backup`. Rules (identical to 0.1.0):

1. Only backups with `integrity_status == "verified"` take part.
2. The latest verified backup will **never** be removed by automatic cleanup.
3. The latest `max_versions` verified backups will be retained.
4. Protected backups (`protected: true`) are **never** Automatically removed.
5. `keep_weekly_backup`: per ISO calendar week (UTC) the latest verified backup is retained.
6. `keep_monthly_backup`: per calendar month (UTC) the latest verified backup is retained.
7. All other verified, unprotected backups are removed (repository folder and mirror files `.zip`/`.json`; errors in deleting mirror files are logged, the local deletion is still done). `unverified`, `corrupt`, `missing` are never deleted automatically. Note: If the mirror target is not mounted (e.g. USB is deducted), `unlink` returns for mirror file
   `ENOENT`; the file then remains orphaned on the disk until it is removed manually after the plug-in.

`max_versions` counts the latest verified backups including protected; protected older backups are added as additional versions.

## Change detection (`source_fingerprint`)

The agent has the **Contents** of the game status folder: Day `SGSAVE-FP-V2`, then recursively all files in lexicographic order of relative paths, relative path, file size and file bytes. Of these, the first 32 Hex characters are saved with prefix `sha256:`. (If the tree cannot be read, the fallback `META` + path/size/mtime is hashed so that no wrong "unchanged" is reported.)
0.2.0 fingerprints were based on path/size/mtime and do not fit once after the update – so an additional backup is created per game/profile when the first automatic backup is made after the update.

Automatic backups with `only_changed_saves: true` are skipped if a **verified** Backup of the same group carries this fingerprint (`backup_skipped_unchanged`, `identical_to`). Manual and `pre_restore` backups ignore the detection. Hardware confirmed that PS5 games can rewrite save content without changing the mtime (LEGO® Party!); the previous mtime/size recognition exceeded such
Changes that do not recognize content anymore.

## Schema Version

- `schema_version` in `meta.json` and `BACKUP_SCHEMA_VERSION` are `1`.
- New optional fields can be added in minor versions; the GUI must ignore unknown fields.
- `meta.json` is read from `backups/*/meta.json` when the agent starts; missing fields are filled with default values (`save_title_id` = `title_id`, `integrity_status` = `unverified`, `compressed` = `true`).
