# Architecture

## Overview

SaveGuard runs completely on PS5. The Payload `ps5_saveguard_agent.elf` contains service, backup engine, game detection, configuration, protocol and HTTP servers. The GUI speaks to Payload via HTTP/JSON-RPC. There is no PC service and no PS5Upload dependency. The Python part in the repository is just the mock backend for GUI development and automated testing.

```text
SaveGuard app
  │ JSON-RPC 2.0 over HTTP, port 8799 (LAN requires a token)
  ▼
Console agent (payload/dist/ps5_saveguard_agent.elf)
  ├─ sg_http.c       HTTP, pairing, authentication and icons
  ├─ sg_rpc.c        Validate requests and dispatch methods
  ├─ sg_engine.c     Catalog, jobs, retention and automatic backups
  ├─ sg_activity.c   Poll running titles every two seconds and track playtime
  ├─ sg_config.c     Defaults, validation and live reload
  ├─ sg_log.c        400-entry ring buffer and rotating 2 MB JSONL log
  ├─ sg_saves.c      Scan saves and drives, stage restores and roll back
  ├─ sg_zip.c        Read, write and test ZIP archives
  ├─ sg_sha256.c     SHA-256 checksums
  ├─ sg_json.c       JSON parser
  ├─ sg_meta.c       Read and write backup metadata
  └─ sg_common.c     Path validation, buffers, timestamps and JSON helpers

File system (AuthID 0x4800000000000006)
  /user/home/<uid>/savedata_prospero/<title>     PS5 saves
  /user/home/<uid>/savedata/<title>              PS4 saves
  /user/appmeta/<title>/                         param.json and icon0.png
  /data/PS5SaveGuard/                            config.json, state.json, agent_token.txt
    backups/<backup_id>/                         meta.json, payload.zip, icon0.png
    logs/saveguard.log                           Event history
    tmp/                                         Staging, rollback and journal
  /mnt/ext1/PS5SaveGuard/<title>/<user>/         M.2 mirror (ext0 through ext7)
  /mnt/usbN/PS5SaveGuard/<title>/<user>/         USB mirror

Development only
  python -m saveguard mock --port 8731           Same API with simulated saves
```

## Payload Modules

| Module | Responsibility |
|---|---|
| `sg_http.c` | Start (`kernel_set_ucred_authid`), Socket Server `0.0.0.0:8799`, Connection Threads (512 KB Stack, 120 s Timeout), Header/Body Parsing (Content Length to 2 MB), Token mandatory for non-loopback, `/health`, `/`, `/v1/icons`, `/api/pair`, `/rpc`. |
| `sg_rpc.c` | JSON-RPC 2.0: id-Echo, `-32700/-32600/-32601/-32602`, dispatch of all 17 methods, strict parameter check, `E0xx` error objects. |
| `sg_engine.c` | Core: Backup repository in RAM + `backups/<id>/meta.json`, Condition (`state.json`), Jobs (Queu + a worker thread), Target/fallback resolution, Catalog (Apps + Saves), `get_games`, `get_backups`, `get_storage_info`, Backup of a profile, Mirroring + CRC32, Retention (week/month/protection), `verify_backup`, `restore_backup` incl. `pre_restore`, `delete_backup`, `protect_backup`, Session Hooks and Auto Backup Decision, Status/Version/Capabilities. |
| `sg_activity.c` | Watcher thread: all 2 s processes per `sysctl(CTL_KERN,KERN_PROC,KERN_PROC_PROC)`; `sceKernelGetAppInfo` returns title ID; selection of the played title via CPU time growth (≥ 2% of a core second) or single new title; session/game time accounts (persistent in `activity.txt`); callbacks `on_start`/`on_end` (exit/switch). |
| `sg_config.c` | `config.json` (19 fields), defaults, field validation, tolerant loading, hot reload per mtime/size, strict `set_config` (patch/full, E008 with error list), atomares writing. |
| `sg_log.c` | Event log: RAM ring 400 entries, JSONL file with rotation, filter `level`/`since`/`event`/`limit`. |
| `sg_saves.c` | `stat`-Scan of the game levels, app scan from `/user/appmeta/*/param.json` (60 s cache), `statvfs` drives, archive creation as ZIP, restore (staging, PS5upload archive compatibility, rollback copy, journal, recovery at startup), CRC32-Hash, FS-Stat. |
| `sg_zip.c` | Own ZIP-writer (Deflate via zlib, Data-Descriptor, central directory structure, comment; classic ZIP < 4 GiB) and reader/extractor with path check, CRC and size check; `sg_zip_test` as depth check. |
| `sg_sha256.c` | SHA-256 (file, buffer). |
| `sg_json.c` | Small JSON-DOM parser (strings including Unicode-Escapes, numbers, arrays, objects, depth limit 40) for RPC requests, `config.json`, `meta.json` and activity responses. |
| `sg_meta.c` | `meta.json` structure (all mandatory and extension fields) + JSON output/parser. |
| `sg_common.c` | Dynamic string buffer, JSON escape, mini-JSON reader, file/directory helper, atomic write, path and title validation, ISO time/parsing, constant time comparison. |

## Threads and Incidentality

| Thread | Task |
|---|---|
| Main thread | `accept()` loop; starts a detached thread per connection. |
| Connection thread | Read, authenticate, answer, close, RPC/Icon HTTP request. |
| Activity Watcher | Evaluate all 2 s processes, start/end session, run callbacks (only making and logging job decisions). |
| Job worker | Exactly one process simultaneously (`backup`, `restore`, `verify`); job cue with Condvar. |

Lock: `g_meta_lock` (backup array + `meta.json`), `g_jobs_lock`/`g_jobs_cond` (jobs, active slot), `g_state_lock` (`paused`, sequence counter, `state.json`), `g_config_lock`, `g_log_lock`, `g_activity_lock`, `g_session_lock`, `g_token_lock`. There are no cyclical lock chains: Filesystem/ZIP work never runs under `g_jobs_lock`; log calls take only `g_log_lock`; `g_meta_lock` is not held while Job-Locks
(Exception: short locks in reverse order do not occur).

## Data flows

### Manual backup (`create_backup`)

```text
create_backup {title_id, user_id?|user_ids?, note?}
  Resolve the title or save alias in the catalog.
  Validate profiles (E003) and reserve a job (E011 if busy).
  Return the queued job_id.
Worker
  Refresh the catalog and saves. Set total_bytes.
  For each profile
    Compute a SHA-256 fingerprint of sorted relative paths, sizes and contents.
    Resolve destination and fallback. Reserve backup_id in state.json.
    Write backups/.tmp_<id>_<pid>/payload.zip with title_id as root.
    If verify_integrity is enabled, test ZIP contents, SHA-256 and CRC32.
    Optionally copy icon0.png from /user/appmeta/<title>/.
    Mirror to <mount>/PS5SaveGuard/<title>/<user>/<id>.zip and check CRC32.
    Use configured fallback on E001, E002 or E009.
    Stage meta.json and atomically rename staging to backups/<id>/.
    Copy metadata to the mirror as <id>.json. Warn if this fails.
    Update the in-memory index and log backup_completed.
    Apply retention to verified backups except pre_restore.
  Return {backup_ids, backups:[{backup_id,user_id,title_id}], skipped}
```

### Automatic backup

```text
Every two seconds, check whether the active title changed or closed.
  on_session_end(title, seconds, reason exit|switch)
    Log game_ended. Check enabled, pause status, trigger rules and exclusions.
    Require seconds >= minimum_playtime_minutes * 60.
    Resolve the title and request an automatic job.
    If busy, log auto_backup_skipped_busy without queuing.
Worker
  For each profile with a save
    When only_changed_saves is enabled, compare with a verified fingerprint.
    Skip unchanged saves. Otherwise run backup_one with session_minutes = (seconds+30)/60.
  If no new backup was made, return skipped and log auto_backup_completed.
```

### Recovery (`restore_backup`)

```text
restore_backup
  Check metadata and payload (E006), profile (E007), verified status (E005),
  game activity (E004) and worker availability (E011).
Worker
  Recheck payload.zip SHA-256. Mark corrupt on mismatch (E005).
  Resolve save_path using the existing folder or the default user path.
  Back up any existing save via backup_one with type pre_restore.
  Skip retention to protect the source. Stop if the safety backup fails.
  sg_restore_archive
    Check game activity again (E004).
    Extract into tmp/stage_* with path checks and PS5Upload sdimg_ handling.
    Require at least one file. Create the target folder if necessary.
    Copy current contents to tmp/rollback_*.
    Atomically write tmp/restore.journal {save_path, rollback_dir}.
    Clear the target, copy staged files, fsync each file and call sync().
    On error, restore the rollback copy and report the error.
    Remove the journal and temporary folders after successful completion.
  Update meta.restored_at and restored_count. Log restore_completed.
```

Payload (`sg_restore_recover`): a journal with a valid rollback directory exists, the target is emptied and the rollback is copied back; only after that `tmp/` is emptied.

### Check, protection, deletion

- `verify_backup`: SHA-256 → ZIP depth test → optional CRC32 of mirror copy; status transitions `verified/corrupt/missing`; if successful retention.
- `protect_backup`: sets `protected` in `meta.json` (synchronous).
- `delete_backup`: synchronous; denied protected backups (E013) and active operations (E011); deleted mirror files (error → warnings, local deletion anyway) and the repository folder.

### Configuration

`config.json` under `/data/PS5SaveGuard/config.json`. Read at start, every RPC request and before each watcher tick checked for changes (mtime/size) → Hot Reload. `set_config` writes atomic and updates the observed stamp.

## Security mechanisms (assignment to Section 9 of the contract)

| Requirements | Implementation in Payload |
|---|---|
| Never overwrite the last working backup | Each backup is a separate folder `backups/<id>/`; Staging folder `.tmp_*`, commit per `rename`. The latest verified backup is explicitly protected in the retention. Mirror files are written only with the own `backup_id`; existing IDs are never reused (sequence in `state.json`). |
| Create new backups temporarily first | `.tmp_<id>_<pid>` under `backups/`, leftovers are removed at launch. |
| Check backups completely after writing | SHA-256, ZIP depth test (Deflate + CRC of all entries), CRC32 of the M2/USB copy; only after that commit/retention. |
| Remove old versions only after successful testing | `prune_group` only at `verified` (after new production with `verify_integrity` or after successful `verify_backup`). |
| Before each recovery additional backup | `pre_restore` over the same `backup_one` path; error breaks. |
| Prevent recovery on running game | Watcher title check synchronous and in worker before writing; E004. |
| Strictly separate user profiles | Profile identifier `user_<8hex>` in paths/metadata; target profile must match the backup profile (E007); `save_path` is compared to `/user/home/<uid>/(savedata_prospero|savedata)/<title>` validated. |
| Receive existing encryption and account binding | No decryption, no unpacking to backup, no signature/account binding change: the selves save images are zipped byte-identically and written back byte-eidentically when restore. |
| Consider power outages and unexpected crashes | Atomic JSON Writes (`fsync` + `rename`), atomic folder commit, journal + rollback for restore, `tmp/`-cleaning at startup, no in-place change of archives. |
| No automatic deletion of protected backups | `prune_group` skips `protected`; `delete_backup` delivers E013. |

## Access protection

- Connects to `0.0.0.0:8799`. Requests from `127.0.0.1` (GUI on the same PS5) are allowed without tokens.
- Enquiries from other addresses need `X-SaveGuard-Token` (or Bearer). Tokens 16–64 characters, stored in `/data/PS5SaveGuard/agent_token.txt`, comparison in constant time.
- `/api/pair`: Loopback may set/change tokens; a LAN client only, as long as there is no token (trust on first use). `/health` is always open.
- Path checks: There are no `/rpc` file endpoints (the API only knows SaveGuard operations); Restore archives only from `tmp/` or `backups/`; Save paths only `/user/home/<uid>/(savedata_prospero|savedata)/<title>`; ZIP entries are checked for absolute paths, `..`, empty components and NUL bytes.

## Why this architecture?

- **Everything on the console** (User request): no PC, no network dependency, no external runtime.
- **No PS5Upload**: The game levels are saved and restored directly as raw, account-bound save images. For backup/restore of the same profile no mount/decryption is necessary; this keeps the payload small and independent.
- **Same API as before**: The GUI contracts from `API.md` are retained; only `backend_mode` is now `"console"` (payload) or `"mock"` (python mock). Developers can build the GUI completely against the mock and then change the URL to `http://127.0.0.1:8799` (on the PS5).
- **Own small building blocks**: ZIP, SHA-256, JSON and HTTP are implemented without external libraries; only zlib comes from the SDK. This keeps the ELF small (~374 KB) and the attack area manageable.
