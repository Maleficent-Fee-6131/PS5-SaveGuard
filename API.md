# API interface between SaveGuard backend and GUI

- **API version:** `1.0` (`API_VERSION`)
- **Protocol:** JSON-RPC 2.0 over HTTP/1.1, one call per HTTP POST
- **Endpoint:** `POST http://<host>:<port>/rpc`
  - **Console mode (PS5 payload, live operation):** `http://127.0.0.1:8799/rpc` on the console or
    `http://<PS5-IP>:8799/rpc` in the LAN (token required). No PC service.
  - **Mock mode (Python, only GUI development):** `http://127.0.0.1:8731/rpc`.
  - The earlier PS5Upload mode (`8730`, `backend_mode: "live"`) is optional old tool from 0.1.0.
- **Other endpoints:** `GET /health`, `GET /`, `GET /v1/icons/{title_id}`; in console mode, an additional `POST /api/pair` (set token).
- **Character set:** UTF-8, JSON; Time stamp UTC (`YYYY-MM-DDTHH:MM:SSZ`)

The interface is independent of the backup engine. The GUI only knows the methods and data types described here. All methods are reading idempotent, except the actions mentioned explicitly.

## 1. Transport and framework

### Request

```http
POST /rpc HTTP/1.1
Host: 127.0.0.1:8799
Content-Type: application/json; charset=utf-8
X-SaveGuard-Token: <token>           (required for LAN access only)

{"jsonrpc":"2.0","id":12,"method":"get_status","params":{}}
```

- `jsonrpc` must be `"2.0"` (if it is missing, it is tolerated; another value → `-32600`).
- `id` is returned unchanged (string or number recommended). Missing `id`, will be delivered `"id": null` (there are no real JSON RPC notifications).
- `method` is one of the method names below.
- `params` is always a JSON object (or missing/`null`). Arrays or unknown parameters → `-32602`.
- Maximum body size: 2 miB.

### Success Response

```json
{"jsonrpc":"2.0","id":12,"result":{ ... }}
```

### Error response (technical)

```json
{
  "jsonrpc": "2.0",
  "id": 12,
  "error": {
    "code": "E004",
    "message": "Game still running",
    "message_key": "game_running",
    "details": {"title_id": "PPSA91004", "backup_id": "backup_000016"}
  }
}
```

See [ERROR_CODES.md](ERROR_CODES.md) for all codes, `message_key`s and HTTP status assignments.

### Log error

```json
{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Parse error","data":{"reason":"..."}}}
```

| Code | HTTP | Meaning |
|---|---|---|
| `-32700` | 400 | Body is not a valid JSON. |
| `-32600` | 200 (or 413 with too big body) | No object, `jsonrpc` ≠ `"2.0"`, `method` lacked. |
| `-32601` | 200 | Method unknown (also `mock.*` in live operation). |
| `-32602` | 200 | `params` no object, unknown parameter, missing/false parameter type, `user_id` ≠ `user_xxxxxxxx`, `note` > 300 Unicode characters. |

## 2. Authentication (console mode = PS5 payload)

- **Loopback (`127.0.0.1`)** – the GUI running on the same PS5 – is always allowed without tokens. Therefore, the GUI on the console uses simply `http://127.0.0.1:8799` (not the LAN IP, otherwise the token is mandatory).
- **LAN clients** (Other devices) need a token in the header `X-SaveGuard-Token: <token>` or `Authorization: Bearer <token>` (also for `GET /v1/icons/{title_id}`).
- **Set tokens:** `POST /api/pair` with `{"token":"<16–64 characters: A-Z a-z 0-9 _ ->"}`.
  - Allowed by Loopback at any time (sets/changes the token).
  - From a LAN client only, while still **none** Token exists (trust on first use).
    `/api/pair` with HTTP 409 `{"ok":false,"error":"already_paired"}`.
  - The token is in `/data/PS5SaveGuard/agent_token.txt` and survives payload restarts.
- Missing the token or wrong: HTTP 401 with `{"jsonrpc":"2.0","id":null,"error":{"code":"E013","message":"Access denied","message_key":"access_denied","details":{"reason":"unauthorized"}}}`.
- There is no token set and the call comes from the LAN: HTTP 403 with `E013` and `details.reason = "token_not_configured"`.
- `GET /health` is always accessible without tokens (only liveness, no data).
- **CORS:** The PS5 payload does not set CORS headers (designed for native GUI clients). The Python mock backend supports `--cors-origin <Origin>` (including `OPTIONS` preflight) for browser GUIs during development.

## Data Conventions

| Definition | Format | Example |
|---|---|---|
| `title_id` | Capital letters/digits, i.e. `PPSA…` (PS5) or `CUSA…` (PS4), including homebrew IDs | `PPSA21567`, `CUSA10866` |
| `save_title_id` | Title ID of the save folder; mostly = `title_id`, for games with shared save folder different | `PPSA03169` (ELDING) |
| `user_id` | local profile shortcut `user_` + 8 Hex digits (PS5 user ID hexa) | `user_1b651ec6` (= 459611846) |
| `backup_id` | `backup_` + 6 digits, continuous | `backup_000016` |
| `operation_id` | `job_` + 6 digits, continuous (only in memory, restarted after restart) | `job_000007` |
| Time stamp | ISO-8601 UTC with `Z`, second resolution | `2026-12-30T20:45:00Z` |
| Sizes | Bytes (JSON total numbers) | `50331648` |
| `destination` | `m2` (console M.2), `usb`, `internal`, `local` | `m2` |
| `backup_type` | `automatic`, `manual`, `pre_restore` | `automatic` |
| `integrity_status` | `verified`, `unverified`, `corrupt`, `missing` | `verified` |

## Methodological overview

| Method | Purpose | Answer |
|---|---|---|
| [`get_status`](#get_status) | Service status | Status object |
| [`get_version`](#get_version) | Backend/API version | Version object |
| [`get_capabilities`](#get_capabilities) | Available functions | Capability object |
| [`get_config`](#get_config) | Read Settings | Configuration + Revision + Warnings |
| [`set_config`](#set_config) | Save settings (patch or complete) | new configuration |
| [`get_games`](#get_games) | Games, Profiles, Plays, Cover URLs | Game list |
| [`get_backups`](#get_backups) | List/filter backups | Backup list |
| [`get_storage_info`](#get_storage_info) | Storage space and destinations | Storage object |
| [`create_backup`](#create_backup) | Start Manual Backup | `operation_id` |
| [`restore_backup`](#restore_backup) | Restore Backup | `operation_id` |
| [`delete_backup`](#delete_backup) | Delete Backup | Delete result |
| [`verify_backup`](#verify_backup) | Check integrity | `operation_id` |
| [`repair_backup_mirrors`](#repair_backup_mirrors) | Recreate missing/damaged mirror copies from the verified local backup | Repair result |
| [`protect_backup`](#protect_backup) | Set/Remove extinguishing protection | Backup object |
| [`get_progress`](#get_progress) | Retrieve Progress | Procedures |
| [`get_logs`](#get_logs) | Retrieve Event Log | Log entries |
| [`pause_service`](#pause_service--resume_service) | Automatic pause | `{paused, changed}` |
| [`resume_service`](#pause_service--resume_service) | Continue Automatic | `{paused, changed}` |
| [`import_backups`](#import_backups) | Import backups from disk mirrors (e.g. after factory reset) | `{imported, backup_ids}` |
| [`mock.set_scenario`](#mockset_scenario--mockget_scenario) | **only mock:** Set scenario | Scenario |
| [`mock.get_scenario`](#mockset_scenario--mockget_scenario) | **only mock:** Read the scenario | Scenario |

## 5. Common Objects

### `Operation` (Event)

```json
{
  "operation_id": "job_000007",
  "operation": "backup",
  "state": "running",
  "progress_percent": 64,
  "processed_bytes": 33554432,
  "total_bytes": 52428800,
  "game_name": "Example Game",
  "error_code": null,
  "error": null,
  "title_id": "PPSA91001",
  "backup_id": null,
  "user_id": "user_00000001",
  "stage": "mirror_uploading",
  "message_key": "mirror_uploading",
  "message": "",
  "created_at": "2026-12-30T20:44:00Z",
  "started_at": "2026-12-30T20:44:00Z",
  "finished_at": null,
  "updated_at": "2026-12-30T20:44:04Z",
  "result": null
}
```

| Field | Type | Description |
|---|---|---|
| `operation_id` | String | ID for `get_progress`. |
| `operation` | String | `"backup"`, `"restore"` or `"verify"`. |
| `state` | String | `queued`, `running`, `verifying`, `completed`, `failed`, `cancelled`. (In 0.2.1, `verifying` and `cancelled` are not set active; test phases appear as `running` with matching `stage`.) |
| `progress_percent` | Number 0-100 | At `completed`, 100. |
| `processed_bytes` | Integer | Progress in bytes (mock byte accurate; console mode estimated phase-based). |
| `total_bytes` | Integer | Estimated total size (game level); `0`, as long as unknown. |
| `game_name` | String | Game name (can be title ID at first). |
| `error_code` | String or `null` | `E0xx` at `failed`, otherwise `null`. |
| `error` | Object or `null` | Complete error object at `failed`. |
| `title_id`, `backup_id`, `user_id` | String or `null` | Context; if there is multiple-profile backup, `user_id` `null`. |
| `stage` | String | Technical phase, e.g. `queued`, `preparing`, `checking_destination`, `archive_creating`, `archive_copying`, `verifying_local`, `mirror_uploading`, `mirror_verifying`, `mirror_fallback`, `finalizing`, `hashing`, `checking_archive`, `verifying_archive`, `verifying_mirror`, `preparing_restore`, `safety_backup`, `restoring`, `post_restore`. |
| `message_key` | String or `null` | Keys for own statusTexts; no error objects. |
| `created_at`, `started_at`, `finished_at`, `updated_at` | Time stamp or `null` | CV. |
| `result` | Object or `null` | At `completed` the result (see respective action). |

Result of `backup` (completed):

```json
{
  "backup_ids": ["backup_000018"],
  "backups": [{"backup_id": "backup_000018", "user_id": "user_00000001", "title_id": "PPSA91001"}],
  "skipped": []
}
```

For automatic backups without modification: `backup_ids: []`, `skipped: [{"user_id": "...", "reason": "unchanged", "fingerprint": "sha256:…", "same_as": "backup_000012"}]`. In case of exclusion of the game: `skipped: [{"reason": "excluded"}]`, `backup_ids: []`. In case the backup is made with multiple profiles, `backups` contains several entries (one backup per profile, one common `operation_id`).

Result of `restore` (completed):

```json
{"backup_id":"backup_000016","title_id":"PPSA91004","user_id":"user_00000001",
 "save_path":"/user/home/00000001/savedata_prospero/PPSA91003","restored":true,"safety_backup_id":"backup_000018"}
```

Result of `verify` (completed):

```json
{"backup_id":"backup_000012","checksum_ok":true,"archive_ok":true,"mirror_ok":true,
 "mirror_status":"verified","integrity_status":"verified","warnings":[]}
```

`mirror_ok`: `true`/`false`/`null`; `mirror_status`: `"none"` (Objective `local`), `"verified"`, `"corrupt"`, `"unavailable"`.

### `Backup` (backup object)

All fields from [BACKUP_FORMAT.md](BACKUP_FORMAT.md) plus term fields `payload_available` (bool) and `user_name` (local profile name or `null`, resolved at read time; not stored in `meta.json`). Required fields for the GUI: `backup_id`, `title_id`, `game_name`, `platform`, `user_id`, `created_at`, `session_minutes`, `size_bytes`, `destination`, `backup_type`, `protected`, `compressed`, `integrity_status`, `checksum`, `icon`.

### `ErrorObject`

`{code, message, message_key, details?, retryable?}` – see [ERROR_CODES.md](ERROR_CODES.md).

### `LogEntry`

```json
{"ts":"2026-12-30T20:45:00Z","level":"info","event":"backup_completed",
 "message":"Created backup backup_000018 for Nebula Racer (user_00000001), 495 bytes on m2",
 "details":{"backup_id":"backup_000018","title_id":"PPSA91001","destination":"m2"}}
```

`level`: `debug`, `info`, `warning`, `error`. `event`: machine-readable key (e.g. `service_started`, `game_started`, `game_ended`, `auto_backup_queued`, `auto_backup_skipped`, `playtime_below_minimum`, `backup_queued`, `backup_completed`, `backup_skipped_unchanged`, `backup_deleted`, `backup_protection_changed`, `destination_fallback`, `retention_pruned`, `restore_queued`, `restore_started`, `restore_completed`,
`restore_failed`, `restore_safety_backup_started`, `restore_no_current_save`, `verify_queued`, `verify_completed`, `verify_failed`, `config_updated`, `config_reloaded`, `config_reload_failed`, `config_value_ignored`, `service_paused`, `service_resumed`, `mirror_delete_failed`, `mirror_metadata_upload_failed`, …).

---

## 6. Methods in detail

### `get_status`

Parameters: none (`{}`).

Result:

```json
{
  "service": {
    "name": "PS5 SaveGuard", "backend_version": "0.2.1", "api_version": "1.0",
    "mode": "console", "state": "running", "paused": false,
    "started_at": "2026-12-30T10:52:45Z", "uptime_seconds": 240,
    "data_dir": "/data/PS5SaveGuard"
  },
  "config": {"revision": 2, "path": "/data/PS5SaveGuard/config.json", "warnings_count": 0},
  "console": {
    "connected": true, "adapter": "saveguard-agent", "adapter_version": "0.2.1",
    "engine_version": "0.2.1", "address": null,
    "console_name": "PS5", "firmware": "14.42", "firmware_support": "tested", "error": null
  },
  "automation": {
    "enabled": true, "paused": false, "minimum_playtime_minutes": 10,
    "backup_destination": "m2", "fallback_destination": "usb", "fallback_enabled": false,
    "current_session": null, "poll_failures": 0, "last_poll_error": null
  },
  "active_operation": null,
  "last_operation": null,
  "backups": {
    "counts": {"total": 2, "verified": 2, "unverified": 0, "corrupt": 0, "missing": 0, "protected": 0},
    "total_bytes": 16523160, "last_backup_at": "2026-12-30T10:57:02Z", "titles_with_backups": 1
  }
}
```

- `service.mode`: `"console"` (PS5 payload), `"mock"` (Python mock) or `"live"` (old PS5Upload tool). `service.state`: `"running"`; `data_dir` is in Console mode `/data/PS5SaveGuard`.
- `active_operation`/`last_operation`: Short form `{operation_id, operation, state, progress_percent, game_name, title_id, backup_id, error_code}` or `null`.
- `current_session` (when a game is running): `{title_id, game_name, started_at, elapsed_seconds, console_lost}` (`console_lost` is always `false` in console mode).
- `console.connected` is always `true` in console mode and mock mode. The legacy live adapter reports `false` if the PS5 does not respond.
- Since 0.11.0 the console agent reads `console.firmware` from the SDK, e.g. `"14.42"` or `null` when unavailable. `console.firmware_support` is `"tested"` for 14.42, `"should work but untested"` for 13.60, 14.00, 14.10, 14.20, 14.22, 14.23 and 14.40, `"unverified"` for other versions, or `"unknown"` if detection failed. This describes test coverage and does not change authorizations.
- `backups.counts` counts `missing` if `payload.zip` is missing, regardless of the stored status; `verified` counts only actual verified archives.

### `get_version`

Parameters: none. Result:

```json
{
  "backend_name": "PS5 SaveGuard", "backend_version": "0.2.1", "api_version": "1.0",
  "api_protocol": "jsonrpc-2.0", "build_date": "2026-12-30",
  "config_schema_version": 1, "backup_schema_version": 1,
  "python": null, "backend_mode": "console", "runtime": "ps5-agent"
}
```

Mock (`backend_mode: "mock"`): `python` contains the Python version, `runtime` is missing; `backend_version` is also `0.2.1`.

### `get_capabilities`

Parameters: none. Result (shortened):

```json
{
  "api_version": "1.0", "api_protocol": "jsonrpc-2.0", "backend_mode": "console",
  "methods": ["get_status", "…", "resume_service"],
  "features": {
    "automatic_backup": true, "game_detection": "polling",
    "playtime_tracking": "console_process_watch",
    "backup_on_game_exit": true, "backup_on_game_switch": true, "backup_on_crash": false,
    "only_changed_saves": true, "change_detection": "save_content_sha256",
    "multi_profile": true, "weekly_monthly_retention": true, "protect_backup": true,
    "verify_backup": true, "restore_safety_backup": true, "restore_requires_verified_backup": true,
    "destination_fallback": true, "compression_configurable": false,
    "compression_effective": "ZIP (deflate) via the SaveGuard agent",
    "game_version": "best_effort", "covers": true, "progress_byte_exact": false,
    "notifications_delivery": "system"
  },
  "destinations": [{"id": "m2", "label": "M.2 SSD (console)", "console": true}, "…"],
  "progress_states": ["queued", "running", "verifying", "completed", "failed", "cancelled"],
  "backup_types": ["automatic", "manual", "pre_restore"],
  "integrity_states": ["verified", "unverified", "corrupt", "missing"],
  "config_languages": ["de", "en"], "message_languages": ["en"],
  "config_fields": ["config_version", "…", "logging"],
  "covers_info": {"endpoint": "/v1/icons/{title_id}", "returns": "image/png (icon0.png from /user/appmeta) or image/jpeg (embedded cover for save-only games)", "cache": "from /user/appmeta/<title_id>/icon0.png or embedded in the ELF (sg_title_db.c)"},
  "mock_controls": []
}
```

Notes: `backend_mode` is `"console"` (PS5 payload) or `"mock"` (Python). On PS5 `features.backup_on_crash` is `false`; the model can simulate crashes. Console progress is phase based. The console always compresses archives. System notifications respect `notifications` and the per-job `notify` flag.
`change_detection` is in Console mode `"save_content_sha256"` (save directory content hash; 0.20 used `"save_listing_mtime_and_size"`). `mock_controls` is empty in Console Mode; in Mock it contains `mock.set_scenario`/`mock.get_scenario`.

### `get_config`

Parameters: none. Result:

```json
{
  "config": { "config_version": 1, "enabled": true, "…": "…" },
  "revision": 3,
  "warnings": [],
  "path": "/data/PS5SaveGuard/config.json",
  "last_reload_at": "2026-12-30T20:42:00Z"
}
```

`warnings`: List `{field, reason, message}` – empty after successful `set_config`; can contain entries after tolerated loading or hot reload. `revision` increases every time the payload or mock process is started and starts again at `1` (no persistent counter). All fields: [CONFIG.md](CONFIG.md).

### `set_config`

Parameters (one of the two exactly):

| Parameters | Type | Description |
|---|---|---|
| `patch` | Object | Partial change; only specified fields are changed. |
| `config` | Object | Full configuration; missing fields get default values. |

Unknown fields or invalid values → `E008` with `details.errors = [{field, reason, message}, …]`; nothing is changed or written. Successful result: `{config, revision, warnings: [], path}`. The change is immediate (hot reload), including logging switch. Example:

```json
{"jsonrpc":"2.0","id":8,"method":"set_config",
 "params":{"patch":{"minimum_playtime_minutes":15,"fallback_enabled":true}}}
```

### `get_games`

Parameters: none.

Result:

```json
{
  "games": [
    {
      "title_id": "PPSA91004", "name": "Harbor Lights", "platform": "PS5",
      "origin": "pkg", "installed": true, "is_game": true, "concept_id": "10001234",
      "image_backed": false, "system": false,
      "save_title_id": "PPSA91003", "excluded": false, "running": false,
      "icon_url": "/v1/icons/PPSA91004", "icon_available": true,
      "has_save": true, "user_count": 1, "save_size_bytes": 100663296,
      "users": [
        {
          "user_id": "user_00000001", "user_name": "Daniel", "ps5_user_id": 1,
          "save_path": "/user/home/00000001/savedata_prospero/PPSA91003",
          "save_size_bytes": 100663296, "save_mtime": 1798536514, "platform": "PS5",
          "last_backup_id": "backup_000016", "last_backup_at": "2026-12-30T04:30:51Z",
          "last_backup_integrity": "verified", "backup_count": 3
        }
      ],
      "last_backup_at": "2026-12-30T04:30:51Z", "last_backup_id": "backup_000016",
      "backup_count": 3, "total_play_seconds": 9300, "launches": 8
    }
  ],
  "current_title_id": null,
  "users": [{"user_id": "user_00000001", "user_name": "Daniel", "ps5_user_id": 1, "game_count": 8}],
  "updated_at": "2026-12-30T09:30:51Z"
}
```

Since 0.11.0, `launches` counts process starts observed by the agent for the exact
Title ID, across profiles. Unlike play time it excludes shared save IDs. A new
launch enables the feedback question; only the player's answer reports a test.

- `games` contains games from `/user/appmeta/*/param.json` (console mode; `origin: "agent"`) or from the Mock/PS5Upload adapter and additionally pure "Save-only" entries for game levels, for which no installed game was found (`origin: "save_only"`, `installed: false`). In an installed game with different Save title ID (e.g. ELDEN RING `PPSA04609` → `PPSA03169`) the game levels will be the installed game
  allocated (`save_title_id`).
- **`is_game`** (Console mode from 0.3.1 onwards, also supplied by the mock): `false` for apps/media/add-ons (`applicationCategoryType != 0` or `contentBadgeType == 2` in `param.json` or `kind != 0` in the embedded title DB), otherwise `true`. Non-games remain included in `games` so that existing clients do not break; the GUI (fixed3) filters `is_game !== false` for list, statistics and batch backup.
- **`concept_id`**: Concept ID of the main game from `param.json` or the title DB (empty if unknown). Several title IDs of the same main game (e.g. PS4/PS5 version or EU/JP version) share the `concept_id`; the GUI counts "Games" over unique `concept_id` (Fallback `title_id`).
- **Display Name**: The console mode reads `localizedParameters.defaultLanguage` (Fallback `en-US`, `en-GB`, first language) and removes Bidi/Format characters; Save-only titles use the embedded title DB (`sg_title_db.c`). `get_backups`/`meta_api_json` also set `game_name` to this display name when serializing (Title DB → Appmeta → saved name).
- `icon_url` is a path relative to the backend base URL. `icon_available` says if there is a cover (`/user/appmeta/<title_id>/icon0.png` or embedded cover of the title DB, console mode starting from 0.3.1); `GET /v1/icons/{title_id}` returns the image.
- `last_backup_*`/`backup_count` per game refer to the latest backup over all profiles; per profile the values are additionally in `users[]`. `user_name` is the local PS5 profile name (read from the profile cache `online.json`, fallback `sceUserServiceGetUserName`) or `null` if unavailable; `user_id` remains the stable identifier for all requests.
- `total_play_seconds` comes from the activity watcher of the payload (0 if (still) no account exists). SaveGuard's own title `PPSA99187` is never tracked, including legacy entries in `activity.txt`. A save folder whose ID equals an installed app title but is not that app's declared `save_title_id` is left unassigned; it is not merged into the app or duplicated as a second game. Backup and restore for the app use only `save_title_id`.
- In console mode, Homebrew titles without `/user/appmeta` entry are not listed (e.g. Payload Manager); Save-only titles come from the embedded title DB (55 titles with names, `concept_id`, type and cover); only titles that are neither `appmeta` nor in the DB are called `"Game <title_id>"`. The first call can take some time by scanning `/user/appmeta` and `/user/home` (after that 60 s cached).
- `system`/`image_backed` are in console mode `false`, `origin` is `"agent"` for app metadata titles.

### `get_backups`

Parameters (all optional):

| Parameters | Type | Description |
|---|---|---|
| `title_id` | String | Filters by Game Title ID; the Save Title ID is allowed as alias. |
| `user_id` | String | `user_xxxxxxxx` – only backups of this profile. |
| `integrity_status` | String | `verified`, `unverified`, `corrupt`, `missing` (effective status). |
| `protected` | Boolean | `true`/`false`. |
| `destination` | String | `m2`, `usb`, `internal`, `local`. |
| `backup_type` | String | `automatic`, `manual`, `pre_restore`. |
| `limit` | Intangible 1–1000 | Standard 200. |
| `offset` | Intangible ≥ 0 | Standard 0. |

Result: `{"backups": [Backup, …], "total": <filtered count>, "offset": …, "limit": …}`. Sorted by `created_at` descending (newest first). See `backups.example.json`.

### `get_storage_info`

Parameters: none.

```json
{
  "local": {"path": "/data/PS5SaveGuard", "total_bytes": 671220957184,
            "free_bytes": 341256753152, "backups_bytes": 7654, "backups_count": 17},
  "destinations": {
    "m2": {"id": "m2", "label": "M.2 SSD (console)", "kind": "console", "available": true,
           "mount": "/mnt/ext1", "fs_type": "bfs", "total_bytes": 2000376692736,
           "free_bytes": 129167130624, "writable": true, "reason": null},
    "usb": {"id": "usb", "label": "USB drive", "kind": "console", "available": false,
            "mount": null, "fs_type": null, "total_bytes": 0, "free_bytes": 0, "writable": false,
            "reason": "not_connected"},
    "internal": {"id": "internal", "label": "Internal storage (console)", "kind": "console", "available": true, "…": "…"},
    "local": {"id": "local", "label": "Local storage only", "kind": "local", "available": true, "mount": "…", "…": "…"}
  },
  "active_destination": "m2",
  "active_destinations": ["m2"],
  "inactive_destinations": [],
  "selected_destinations": ["m2"],
  "fallback_active": false,
  "fallback_ready": false,
  "preferred_destination": "m2",
  "fallback_destination": "usb",
  "fallback_enabled": false,
  "backups_by_destination": {"m2": {"count": 14, "bytes": 6300}, "usb": {"count": 2, "bytes": 900}, "internal": {"count": 0, "bytes": 0}, "local": {"count": 1, "bytes": 449}},
  "all_volumes": [{"path": "/data", "kind": "internal", "fs_type": "nullfs", "total_bytes": 0, "free_bytes": 0, "writable": true, "is_placeholder": false}],
  "console_error": null
}
```

- `destinations.*.reason`: `null`, `"not_connected"` (no matching drive) or `"console_unreachable"`.
- `selected_destinations`, `active_destinations`, `inactive_destinations`: authoritative multi-target selection and its current availability. `active_destination` remains the first active target for older clients (`null` if none); `fallback_active` is `true` when only the fallback is available; `fallback_ready` is `true` when at least one selected target is unavailable and an unselected fallback is enabled/available.
- `backups_by_destination`: number and bytes of physical copies per destination, counting each extra mirror once and never double-counting a destination; `local.backups_count` remains the logical backup count.
- Storage totals and free bytes use `f_blocks * f_frsize` and `f_bavail * f_frsize` (falling back to `f_bsize` only when `f_frsize` is zero); on PS5 exFAT `f_frsize` differs from `f_bsize`, so using `f_bsize` would report half the capacity. `internal`/`local` free space is the space actually available to applications (reserved blocks excluded).
- `console_error`: Error object if the volumes could not be queried (then `m2`/`usb`/`internal` are not available), otherwise `null`.
- `local.mount`/`local.path`: local data directory (console mode: `/data/PS5SaveGuard`); `backups_bytes` is the sum of `size_bytes` of all backups (not the size of the entire data directory).
- Console mode: `destinations.m2/usb/internal.available` comes from `statvfs` to `/mnt/ext*`, `/mnt/usb*`, `/data` (placeholder mounts under 256 MiB are not available); `all_volumes` lists all the found mounts including `/mnt/ext0`/`/mnt/usb0…7` with `is_placeholder`.

### `create_backup`

Parameters:

| Parameters | Type | Obligation | Description |
|---|---|---|---|
| `title_id` | String | Yes | Game Title ID (or Save Title ID as alias). |
| `user_id` | String `user_xxxxxxxx` | yes | Just secure this profile. |
| `user_ids` | List of `user_xxxxxxxx` | yes | Secure certain profiles (not together with `user_id`). |
| `note` | String ≤ 300 Unicode characters | yes | Note in `meta.note`; surrounding ASCII whitespace is trimmed. Longer input returns `-32602`; it is never silently truncated. |
| `notify` | Boolean | no (default `true`) | When `false`, the agent suppresses the system toasts for this manual backup job; GUI batch backups (`Alle sichern`) use `false` because progress is shown live in the app. Single manual and automatic backups keep `true`. |

Without `user_id`/`user_ids` all profiles are secured with the save. Result immediately: `{"operation_id":"job_000010","state":"queued","title_id":"PPSA91001","users":["user_00000001"]}`. Progress over `get_progress`; at the end `operation.result` delivers the generated `backup_ids`.

Instant error: `E003` (game/profile without save), `E011` (other operation active), `-32602` (parameter error). During execution `E001`, `E002`, `E005`, `E006`, `E009`, `E010`, `E099` can occur as `error_code` of the operation. Manual backups also run at `enabled: false`, pause or `only_changed_saves: true`.

### `restore_backup`

Parameters:

| Parameters | Type | Obligation | Description |
|---|---|---|---|
| `backup_id` | String | Yes | Re-establishing security. |
| `user_id` | String `user_xxxxxxxx` | yes | Target profile; must correspond to `backup.user_id` (E007). Without indication, the profile of the backup is used. |

Result immediately: `{"operation_id":"job_000011","state":"queued","backup_id":"backup_000016","user_id":"user_00000001"}`.

Instant error: `E006` (unknown backup), `E007` (not matching profile), `E005` (unverified backup), `E004` (playing), `E011` (active other operation), `-32602`.

Procedure: SHA-256 check of the `payload.zip` -> additional `pre_restore` backup of the current game status (if any) -> Restore via Staging + Rollback copy + Journal (Console mode) or `restore_save_archive` (Mock/Alt adapter) -> End. If failure: process `failed` with `error_code`; the `pre_restore` backup remains, the target is restored from the rollback copy.
`result` see above. The `pre_restore` backup uses the current target settings and `verify_integrity`. It is created locally first, then mirrored to every selected target. All intended targets must fail for the safety backup itself to fail (E001/E002) and cancel the restore. If at least one intended target or the verified local copy succeeds, the restore proceeds; a partial safety backup is recorded in `mirror_errors` and logged as `restore_safety_backup_partial`. A `pre_restore` backup never triggers retention.

### `delete_backup`

Parameters: `backup_id` (mandatory). Synchronous result: `{"backup_id":"backup_000012","deleted":true,"warnings":[]}`.

- Protected backup → `E013` (`message_key: backup_protected`), nothing will be deleted.
- Unknown ID → `E006` (`backup_not_found`).
- Active process → `E011`.
- Unprotected backup: local folders and console copies are deleted. If the console is not accessible or the deletion of the copy fails, the local deletion will still occur; `warnings` will then contain text messages, and the console copy can be left as an orphaned file. If a USB target is deducted, the deletion of mirror file `ENOENT` (is rated as "not present"); the file will then remain orphaned on the
  USB disk until it is removed manually after plugging in. `get_logs` contains `backup_deleted`.

### `verify_backup`

Parameters: `backup_id` (required). Result immediately: `{"operation_id":"job_000012","state":"queued","backup_id":"backup_000012"}`. Unknown ID → `E006`. The process (`operation: "verify"`) returns at the end `result` as above; error codes: `E005` (SHA-256/ZIP/Spiegel-CRC wrong), `E006` (archive missing), `E011`. If local damage occurs, `integrity_status` is set to `corrupt` (or `missing`); if local archive is intact and only damaged.
Mirror remains the local backup `verified`, but the operation fails with `E005` (`mirror_checksum_mismatch`) and the affected mirror is marked `verified:false`. If a drive is not mounted, the operation `completed` has `mirror_status:"unavailable"`, `mirror_ok:null` and a warning. If the drive is mounted but the file is missing, the copy is reported separately as `status:"missing"`, `mirror_status:"missing"`, `mirror_ok:false`, `repair_available:true`, and the mirror is marked `verified:false`; this is not treated as an unplugged drive. Missing/damaged copies can be restored with `repair_backup_mirrors`. Retention runs only after verifying a complete backup (no `mirror_errors`); partial backups never count as complete versions and never displace them. Protect the backup if it is outside `max_versions`.

### `repair_backup_mirrors`

Parameters: `backup_id` (required). Synchronous result: `{"backup_id":"backup_000014","ok":true,"repaired_count":1,"repaired":["usb"],"already_ok":["m2"],"failed":[],"warnings":[]}`.

- Recreates missing or damaged mirror archives from the verified local backup after checking its SHA-256 and CRC32. The copy is verified before success; metadata next to the mirror is refreshed. An unplugged target returns `ok:false` with `error_code:"E001"` and is not silently treated as repaired. Active operation returns `E011`; unknown backup returns `E006`; invalid local backup returns `E005`.
- `repair_available` from `verify_backup` indicates at least one copy is missing on a mounted drive. The GUI shows **Kopien reparieren** when a mirror is unverified.

### `protect_backup`

Parameters: `backup_id` (obligatory), `protected` (truth value, mandatory). Synchronous result: the updated `Backup` object. Unknown ID → `E006`. Removing the protection does not delete anything; it only makes the backup possible by retention or `delete_backup`. Protected backups are never removed automatically.

### `get_progress`

Parameters (optional): `operation_id` (string), `limit` (full number 1-100, standard 20).

Excluding `operation_id`:

```json
{"operation": null, "operations": [Operation, …], "active_operation_id": null}
```

`operation` is the active process (or `null`), `operations` are the latest processes (decreasing according to ID, maximum `limit`). `operation_id`:

```json
{"operation": Operation, "operations": [Operation], "active_operation_id": "job_000013"}
```

Unknown `operation_id` → `E014` (`operation_not_found`). Operations are only in memory; after a service restart, old `operation_id`s are invalid.

### `get_logs`

Parameters (optional): `level` (`debug`/`info`/`warning`/`error`; filters to this minimum level), `since` (ISO timestamp or Unix seconds; entries only from that date), `limit` (1–500, Standard 100), `event` (exact event name). Result:

```json
{"logs": [LogEntry, …], "count": 12, "limit": 100}
```

The buffer contains the last 600 entries since service start; the file `<data_dir>/logs/saveguard.log` is maintained by restarts (JSONL, rotated at 2 MB).

### `pause_service` / `resume_service`

Parameters: none. Result: `{"paused": true, "changed": true}` or `{"paused": false, "changed": true}`; with the same condition already in place is `changed` `false`. The pause state is saved in `state.json` and survives restarts. Pausing stops only the automatic: the monitor can continue to recognize games, manual backups, restores, checks, delete, protection and configuration changes. Ends a session
during the break, it is not secured afterwards.

### `import_backups`

Parameters: none. Search all mounted disks (`/data`, `/mnt/ext*`, `/mnt/usb*`) for mirrors below `<mount>/PS5SaveGuard/<title_id>/<user_id>/<backup_id>.json` + `.zip` and take backups that are not yet in the local repository (`/data/PS5SaveGuard/backups`). Typical case: **Factory reset** – `/data` is empty, but the mirrors on M.2/USB contain `.zip` + `.json` of all backups. The agent performs this import
automatically when starting; `import_backups` triggers it in addition to the runtime (e.g. USB plugged in later).

Result: `{"imported": 2, "backup_ids": ["backup_000028", "backup_000027"]}`. Save `backup_id`, `checksum`, `integrity_status` etc. from the mirror meta data file; the copy in the repository is additionally checked against `checksum` (SHA-256), `mirror` is set to the found disk. Already existing `backup_id`s are skipped. If a process is currently running → `E011`. Each transfer is considered as
`backup_imported` logged.

**Batch backup / Batch recovery** are client runs from the individual methods (GUI fixed3): "All backup calls for each game with save (`has_save: true`, `is_game !== false`, not running) `create_backup` with `title_id` (without `user_id` → all profiles), waits for a `get_progress` until the process ends, and continues with the next one. "Restore all calls first `import_backups`, selects each
`(title_id, user_id)` the latest `verified` backup (with `payload_available !== false`) and calls `restore_backup` one after the other. The footer shows game names, `i/total` and `progress_percent` ("6.9 %"). Errors of a single operation do not break the batch. **Abort:** "Canceling with confirmation sets only a client flag; the running job is not canceled, but safely finished, after which the client starts
no more jobs (no more games) and reports "Aborted: x created/restored, y failed, z pending. A server-side termination endpoint does not exist.

### `mock.set_scenario` / `mock.get_scenario`

Only in mock mode (`backend_mode: "mock"`). In console mode of the payload and in old live mode the methods are not registered → `-32601` (method unknown).

`mock.set_scenario` Parameters: any subset of the scenario fields (all optional, unknown keys or false types → `-32602`). `mock.get_scenario` Parameters: none. Both deliver `{"scenario": {…}}` with all fields:

| Field | Type | Standard | Meaning |
|---|---|---|---|
| `running_title_id` | String or `null` | `null` | Simulates current game (must be one of the 10 Mock title IDs). Set starts a session, `null` ends it, change to another title is a game change. When the game is finished, the game time is credited and the mtime of its game levels is increased. |
| `playtime_seconds` | Number ≥ 0 | `0` | Additional time of the current (or starting at the next start) session. Adds to the session play time when you quit (in addition to the real time). In the Getter: current session play time including passed time. |
| `usb_attached` | Truth Field | `true` | USB disk `/mnt/usb0` mounted. |
| `m2_attached` | Truth Field | `true` | M.2 `/mnt/ext1` is mounted. |
| `m2_free_bytes`, `usb_free_bytes`, `internal_free_bytes` | Intangible or `null` | `null` | Overwrites the free space of the respective drive (simulation "Complete disk"). |
| `backup_delay_seconds` | Number 0–120 | `1.6` | Duration of a simulated backup. |
| `restore_delay_seconds` | Number 0–120 | `1.0` | Duration of simulated recovery. |
| `backup_fails` | Truth Field | `false` | After about 40%, the archive generation fails with `backup_fail_code`. |
| `backup_fail_code` | Error code | `"E001"` | Error code for `backup_fails`. |
| `restore_fails` | Truth Field | `false` | Fails to restore after `pre_restore` backup with `restore_fail_code`. |
| `restore_fail_code` | Error code | `"E005"` | Error code for `restore_fails`. |
| `service_unreachable` | Truth Field | `false` | All methods except `mock.*` respond with HTTP 503 and `E010` (`service_unreachable`); `/health` remains accessible. |

Example: `mock.set_scenario {"running_title_id":"PPSA91001","playtime_seconds":700}`. After setting `running_title_id: null`, the monitor will terminate the session and automatically secure if the rule applies. Details and recipes: [GUI_INTEGRATION.md](GUI_INTEGRATION.md).

---

## 7. HTTP endpoints outside `/rpc`

### `GET /health`

Always without tokens. Answer 200 (console mode): `{"ok":true,"service":"PS5 SaveGuard","version":"0.2.1","api_version":"1.0","mode":"console","time":"…"}`.

### `GET /`

Short description: `{name, version, api_version, mode, rpc, health, icons}`. In console mode without loopback tokens, with LAN tokens.

### `GET /v1/icons/{title_id}`

- Auth like `/rpc` (loopback without tokens, LAN with tokens).
- Console mode: returns `/user/appmeta/<title_id>/icon0.png` as `Content-Type: image/png` (`Cache-Control: public, max-age=3600`). From 0.3.1 on, the end point for Save-Only titles without appmeta will instead deliver the embedded 256×256 cover of the Title DB as `Content-Type: image/jpeg` (ELF resource, no reload at runtime).
- Mock: always PNG. Age Live mode: via PS5Upload `app-icon` (see PNG or JPEG – Content type).
- Missing a cover: HTTP 404 `{"error":"icon_not_found","title_id":"…"}`.
- Invalid Title ID: HTTP 400 `{"error":"invalid_title_id"}`.
- Title ID is capitalized.

### `POST /api/pair` (console mode only)

Body: `{"token":"<16–64 characters: A-Z a-z 0-9 _ ->"}`. Answer 200 `{"ok":true,"paired":true}`. Loopback may set/change token at any time; a LAN client only as long as there is no token (otherwise 409 `already_paired`). Invalid token → 400 `invalid_token`; spelling error → 500 `token_write_failed`. For details see Section 2.

### Update source (client-side, GUI)

The update check is not a backend RPC, but an HTTP(S) GET of the GUI to `config.update_url` (default `https://api.github.com/repos/Maleficent-Fee-6131/PS5-SaveGuard/releases/latest`; an empty value uses the same GitHub source in the GUI). A simple manifest is also accepted. The JSON of the GitHub API is expected:

```json
{
  "tag_name": "v0.10.6",
  "draft": false,
  "prerelease": false,
  "body": "Changes …",
  "assets": [
    {"name": "PS5-SaveGuard.exfat", "size": 67108864, "digest": "sha256:<64 hex>",
     "browser_download_url": "https://github.com/…/releases/download/v0.10.6/PS5-SaveGuard.exfat"},
    {"name": "saveguard_installer.elf", "size": 15074720, "digest": "sha256:<64 hex>",
     "browser_download_url": "https://github.com/…/releases/download/v0.10.6/saveguard_installer.elf"},
    {"name": "SHA256SUMS.txt", "size": 300,
     "browser_download_url": "https://github.com/…/releases/download/v0.10.6/SHA256SUMS.txt"}
  ]
}
```

The GUI also accepts a release list (chooses the highest stable release) and continues to use the simple manifest `{"version","download_url","sha256","changelog","size"}` for local tests. Drafts/prereleases are ignored. Asset selection: `saveguard_installer.elf` (full update), fallback `PS5-SaveGuard.exfat` (image-only for simple manifests), and optional `SHA256SUMS.txt`; the checksum comes from `asset.digest` (`sha256:…`) or, if not available, from the downloaded `SHA256SUMS.txt`
(`<64 hex>  PS5-SaveGuard.exfat`). No checksum or file size will be installed.

Installation process: only if `tag_name` is semantically newer than the built-in `APP_VERSION`; confirmation in the GUI; target image via ShadowMount+ (`POST http://127.0.0.1:10101/api/v1/games`, `title_id: PPSA99187`, `path`); staging `<target without .exfat>.update.stage` in the same directory; download over `host().network.download()` with `sha256`, `expectedBytes`, `rejectHtml` (no custom headers to work GitHub redirects);
`apply.txt` (`UPD1`, `version=`, `target=`, `staged=`, `size=`, `relaunch=1`) and `pending.txt` in control directory `/data/PS5SaveGuard/update`, `SelfUpdate.arm("/data/PS5SaveGuard/update")` sends `/app0/updater.elf` to the ELF loader (`127.0.0.1:9021`) and the app ends with `host().exit(false)`. `updater.elf` waits for the closing, the ShadowMount+ unmount, replaces the files, scans, starts the app
again and checks `<controlDir>/booted.txt` (the new version writes `APP_VERSION` there). Result in `<controlDir>/result.txt` (`outcome=applied|rolledback|refused|failed`, `version=`, `reason=`). If an update fails, the previous image stays active. The app removes `apply.txt`/`pending.txt` and reports "Update failed.

## 8. Versioning and compatibility

- `API_VERSION` is `1.0`. Method names, mandatory fields and meanings are not changed incompatiblely within 1.x; new optional fields or methods can be added. The GUI must ignore unknown fields.
- `get_version` and `get_capabilities` are the sources for version and function checks when starting the GUI.
- `config_version` (1) and `backup.schema_version` (1) are separate schema versions.
- Live operation is the on-console payload (`backend_mode: "console"`, version 0.10.5), accessible under `http://127.0.0.1:8799` on PS5 (or LAN with tokens). GUI does not need to know PS5Upload or a PC service; the Mock (`backend_mode: "mock"`, port 8731) provides the same API for development.
- GUI recommendation: When starting `get_version` + `get_capabilities` + `get_status`, call and align the displayed functions to `features`/`methods` instead of guessing versions. `backend_mode` distinguishes `"console"` and `"mock"`; `mock.*` methods only offer if they are in `methods`.

## Game database and compatibility methods (introduced in 0.10.0)

Migration from 0.8.0 (and the local 0.8.1 preview): `get_gamedb_info.reregion` and supported `check_reregion.native_transfer` responses use `beta` in place of `experimental`. `get_native_info` uses `beta_available` in place of `experimental_available`. For transfer decisions, check `native_transfer.supported` for the specific pair. The maturity label alone says nothing about a particular game's acceptance of a save.

These methods are served by the agent when the offline game database is installed at
`/data/PS5SaveGuard/gamedb/games.db` (fallback `saveguard_gamedb.sqlite`). Without the database the
agent still runs; read methods return `available:false`/empty results and `get_games` entries carry
`db_in_database:false`. See [docs/gamedb.md](docs/gamedb.md) and
[docs/re-region-research.md](docs/re-region-research.md).

| Method | Params | Result |
| --- | --- | --- |
| `get_gamedb_info` | none | `available`, `db_version`, `schema_version`, `generated_at`, `source`, `database_size_bytes`, counts, platform/region counts, `cover_cache`, `compat`, `reregion` capability (`native_transfer_supported:true`, PS5, `beta:true`, `overwrite_supported:true`) |
| `search_gamedb` | `query?`, `platform?` (`PS4`/`PS5`/`OTHER`), `region?` (`US`/`EU`/`JP`/`AS`/`KR`/`INT`/`UNK`), `kind?` (`game`/`dlc_or_addon`/`app_or_media`), `limit?` 1-100, `offset?` | `available`, `total`, `limit`, `offset`, `releases[]` with Title ID/full ID, name, canonical name, platform, region, content ID, publisher, edition, kind, primary, `has_cover`, `icon_url` |
| `get_game_details` | `title_id` | release, canonical game, titles (official/canonical) and variants |
| `get_game_variants` | `title_id`, `limit?`, `offset?` | all releases of the same canonical game (`variants[]`) |
| `check_reregion` | `source_title_id`, `target_title_id`, `tested_game_version?` | `status` (`identical_version`/`confirmed`/`partial`/`unknown`/`incompatible`/`unsupported`), rule reason, compatibility record, `transfer_supported` and `native_transfer`/`actions` (native PS5 same-game cross-region pairs: `native_reregion_available`; blocked pairs: `compatibility_incompatible`/`compatibility_unsupported`; non-candidates: `not_a_native_reregion_candidate`) |
| `export_save_compatibility_sync` | `after_id?` (cursor from previous `last_id`) | returns up to 50 explicit local reports awaiting upload (`reports`), total `pending` count and the maximum row `last_id` in this page; call again with `after_id=last_id` to continue |
| `apply_save_compatibility_sync` | `revision` (snapshot revision), `accepted` (server-acknowledged reports), `entries` (community entries) | marks matching reports clean, imports newer entries into `compat.sqlite`; `status: "deleted"` removes only older, clean `community_sync` rows for that key. Returns counts and pending count. |
| `set_save_compatibility` | `source_title_id`, `target_title_id`, `status`, optional `tested_game_version`, `edition`, `required_dlc`, `limitations`, `source`, `tested_at`, `user_confirmed`, `notes` | upserts a local test record in `/data/PS5SaveGuard/gamedb/compat.sqlite` |
| `get_save_compatibilities` | `title_id?` | all stored compatibility records (separate user DB; no fixed 500-row cutoff) |
| `reload_gamedb` | none | reopens the read-only database after replacing the file |
| `install_gamedb_update` | none | validates `/data/PS5SaveGuard/gamedb/games.db.new` (SQLite quick check, required tables, schema version 1, non-empty version and counts), swaps it atomically into `games.db` keeping the old file as `games.db.bak`, reloads and returns `get_gamedb_info` data; on failure the old database is restored and `error.data.reason` identifies the step; `compat.sqlite` is never touched |
| `clear_cover_cache` | none | removes files under `/data/PS5SaveGuard/covers` |

`get_games` entries additionally carry `db_in_database`, `db_game_id`, `db_game_key`,
`db_canonical_name`, `db_region`, `db_region_raw`, `db_content_id`, `db_edition`, `db_kind`,
`db_variant_count` and `db_cover`. Existing fields are unchanged.

Compatibility status values: `identical_version`, `confirmed`, `partial`, `unknown`, `incompatible`,
`unsupported`. A compatibility record is never created automatically as "confirmed"; only a local
test/import can set it. `check_reregion` reports actual native transfer support for PS5
same-game cross-region pairs. A missing/`unknown` entry yields `status:"unknown"` with
`transfer_supported:true` (GUI: yellow **Ungetestet**); only pairs explicitly stored as
`incompatible`/`unsupported` are blocked. A missing database returns `available:false` with
`reason_key:"database_unavailable"` (GUI: separate **Datenbank nicht verfügbar** state).
The legacy local DIRT5 `incompatible`/`unsupported` rows are reset once by the compatibility
migration `dirt5_legacy_incompatible_reset_0_11`, so that pair is untested again.

Backup metadata contains `extra_mirrors` (additional successful target copies) and
`mirror_errors` (failed intended targets with destination and error code); `mirror` remains the first
successful copy. A fallback copy is marked with `"fallback_from":"<failed target>"`, but the error for
the intended target stays in `mirror_errors`; a fallback never turns a failed target into full success.
Backup job results include `partial`, each backup entry includes `partial`, `mirrors` and
`failed_targets`. Backup jobs complete only when every intended target succeeded; otherwise they are
marked `result.partial:true` (GUI: **Teilweise: Sicherung erstellt**). Partial backups are never
used as a complete version for retention and never prune complete backups; verifying a partial
backup also never runs retention.

## Native save services and Re-Region (Beta)

Implemented in the clean-room native module (`payload/src/sg_native.c`) using on-console PS5 save
services (no key extraction, no external service, no GPL code). Native Re-Region is in Beta:
the product install flow never marks in-game acceptance automatically; every install result is
`compatibility_status:"technically_installed_unconfirmed"` and `in_game_confirmed:false` until a
user-confirmed compatibility record is stored separately. See
[docs/native-reregion-feasibility.md](docs/native-reregion-feasibility.md).

| Method | Params | Result |
| --- | --- | --- |
| `get_native_info` | none | `native_reregion_supported:true`, `stage:"product_beta_overwrite_snapshot"`, `beta_available`, `overwrite_supported:true`, `snapshot_rollback_supported:true`, per-device presence (`pfsmgr`, `pfsctldev`, `sbl_srv`), whether `libSceFsInternalForVsh.sprx` loaded and its save symbols resolved |
| `inspect_native_image` | `path` (must be below `/data/PS5SaveGuard/` or `/mnt/`, no `..`/backslash) | read-only PFS superblock summary: size, version, platform, build, `mode_raw`, block size/count, `fs_ext`, sealed-key magic present, protected-blob-region nonzero, `geometry_valid` |
| `inspect_native_save_copy` | `path` (must be below `/data/PS5SaveGuard/tmp/`, no `..`/backslash) | development diagnostic: copies the image to a private staging file, mounts the copy, reads the protected `PS5PARAM` SFO (CoW) or mounted `sce_sys/param.sfo` fallback, lists files, unmounts and removes staging. Returns `copy_only:true`, `source_modified:false`, `staging_copy_removed:true`, `metadata_source`, sanitized SFO metadata (no account ID/keys), and files; no save database or product save is touched |
| `patch_native_test_copy` | `path` (below `/data/PS5SaveGuard/tmp/`), `target_title_id` | copy-only patch test: validates same canonical game/platform via DB, patches all source Title-ID occurrences (protected PS5PARAM on CoW, mounted SFO on physical), finalizes/unmounts, remounts and verifies title changed and all other metadata preserved; returns counts/`sfo_before`/`sfo_after` and removes staging |
| `install_native_test_copy` | `path`, `target_title_id`, `user_id` (8 hex or `user_` + 8 hex) | disposable-save install: patch/finalize copy, refuse existing target file or DB row, back up target `savedata.db`, copy image under target Title ID, insert transactionally a `savedata` row (account ID borrowed from the user's existing rows, image blocks, statvfs free blocks, fs_ext system blocks), return row id and DB backup path; never modifies source |
| `rollback_native_test_install` | `target_title_id`, `user_id`, `dir_name` | remove exactly that installed `savedata` row and target image file (and empty target dir); idempotent; returns `row_deleted`, `file_removed`, `dir_removed` |
| `native_reregion_backup` | `backup_id`, `target_title_id`, `overwrite?` (boolean, default `false`) | product flow: verifies/extracts a verified PS5 SaveGuard backup into tmp, gates the pair via game DB/compat DB, patches/finalizes/remounts-verifies every primary `sdimg_*` slot (skips `sdimg_sce_bu_*` mirrors), installs all slots for the backup user, replaces rows in one transaction and returns `slots_installed`, `mirrors_skipped`, `snapshot_dir`, `safety_db_backup`, `old_rows_removed`, `old_files_snapshotted`, `target_overwritten`, `source_backup_modified:false`, `compatibility_status:"technically_installed_unconfirmed"`, `in_game_confirmed:false`, per-slot row ids. Existing target data returns `target_save_exists:overwrite_required`/`target_save_db_row_exists:overwrite_required` unless `overwrite:true`. Overwrite snapshots `savedata.db.bak` + `target_files/` + `manifest.json` under `/data/PS5SaveGuard/reregion_safety/<target>_<pid>_<seq>/` first and restores it on failure |
| `rollback_native_reregion` | `snapshot_dir`, `target_title_id`, `user_id` | restores the exact target `savedata` rows (original IDs) and target directory files from a snapshot created by `native_reregion_backup`; `snapshot_dir` must be a direct child of `/data/PS5SaveGuard/reregion_safety/` and its `manifest.json` must match target/user. Returns `rows_deleted`, `rows_restored`, `files_restored`, `target_dir_existed`, `snapshot_kept:true`; idempotent |
| `delete_save_data` | `title_id`, `user_id`, `platform?` (`PS5` default / `PS4`) | safe on-console save deletion for one user/profile: refuses `target_game_running`, copies the user's `savedata.db` and complete save directory into a persistent `/data/PS5SaveGuard/reregion_safety/delete_<title>_<uid>_<pid>_<seq>/` snapshot (`savedata.db.bak`, `target_files/`, `manifest.json`), then deletes the title's `savedata` rows and the save directory. Returns `snapshot_dir`, `safety_db_backup`, `rows_deleted`, `files_snapshotted`, `target_dir_existed`, `db_existed`, `rollback_method:"rollback_deleted_save"`; errors include `save_not_found`, `target_game_running`; restores snapshot on failure |
| `rollback_deleted_save` | `snapshot_dir`, `target_title_id`, `user_id` | restores rows (original IDs) and files from a delete snapshot; validates manifest kind `save_delete_snapshot` and target/user; returns `rows_deleted`, `rows_restored`, `files_restored`, `target_dir_existed`, `snapshot_kept:true` |
| `get_native_reregion_progress` | none | thread-safe progress of the running/last `native_reregion_backup` call: `active`, `percent` 0-100, `stage` (`prepare`/`extract`/`patch`/`snapshot`/`install`/`finalize`/`done`/`error`), `step`, `total`; polled by the GUI during porting to show a progress bar and slot counter |

`inspect_native_image` only reads the first 4 KiB of a file; `inspect_native_save_copy`,
`patch_native_test_copy` and `install_native_test_copy` work on copies below
`/data/PS5SaveGuard/tmp/` and are development diagnostics. `native_reregion_backup` and
`rollback_native_reregion` are the product endpoints; PS4 saves are not supported natively.
A file or DB path mismatch returns `invalid_snapshot_dir` / `snapshot_manifest_mismatch`.
