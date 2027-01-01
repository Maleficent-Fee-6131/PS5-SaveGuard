# Error codes

## Error object

Technical errors are always provided by the JSON RPC interface in this form (HTTP status usually 200; see below):

```json
{
  "jsonrpc": "2.0",
  "id": 12,
  "error": {
    "code": "E004",
    "message": "Game still running",
    "message_key": "game_running",
    "details": { "title_id": "PPSA91004", "backup_id": "backup_000016" }
  }
}
```

| Field | Type | Meaning |
|---|---|---|
| `code` | String | Stable error code (`E001`...`E013`, Extensions `E014`, `E099`). |
| `message` | String | English, user-friendly message. The GUI is intended to display primarily `message` or to translate itself using `message_key`. |
| `message_key` | String | Stable English key for own translations. |
| `details` | Object (optional) | Additional information (e.g. `backup_id`, `reason`, `field`). Not required for display. |
| `retryable` | Truth value (optional) | `true` if a repetition can be useful (e.g. connection errors). |

## Error codes E001–E013

| Code | Meaning | Typical triggers in Spain |
|---|---|---|
| `E001` | Storage target not available | Selected destination (`m2`/`usb`/`internal`) not connected, not writable or not accessible console; no fallback active or fallback also not available. Also: PS5Upload backup folder not set up, console copy not readable/hashable, no console set up in PS5Up load. |
| `E002` | Insufficient storage space | Free space of the target drive is not enough for the archive (pre-check or PS5Upload/ENOSPC). |
| `E003` | save not found | Unknown Title ID, game has no save, profile has no save for this game, invalid Title ID. |
| `E004` | Game still running | Recovery requested while the affected game (title or save title ID) runs according to console/monitor; also denied reported by PS5Upload. |
| `E005` | Integrity check failed | SHA-256 deviates, ZIP archive corrupted, CRC32 of console copy deviates; recovery of an unverified (`unverified`/`corrupt`/`missing`) backup; `verify_backup` fails. |
| `E006` | Damaged backup | Backup ID does not exist (`message_key: backup_not_found`), local archive file is missing (`backup_payload_missing`), archive is not readable/empty. Also used for "Backup not found" (see `details.reason = "not_found"`). |
| `E007` | User profile does not match | `restore_backup` with an `user_id` that does not fit the backup; PS5Upload reports profile conflict. |
| `E008` | Configuration invalid | `set_config` with unknown field, wrong type, value outside the range or false `config_version`. `details.errors` lists `{field, reason, message}`. |
| `E009` | Removed Disk | USB/M.2 has been removed during writing or is no longer mounted (PS5Upload/ENODEV, simulation). |
| `E010` | Service not accessible | SaveGuard service not accessible (HTTP connection failed: Payload not started, wrong port/host, network error). In old PS5Upload mode also: PS5Up load engine not accessible. In the mock scenario `service_unreachable` the service responds with HTTP 503 and E010. Note: The on-console payload itself virtually never delivers E010 since it runs on the console. |
| `E011` | Process already active | A backup, recovery or check is already running (`details.active_operation_id`). Only one operation is allowed per time. |
| `E012` | Unsupported function | Reserved for unsupported functions (e.g. if an adapter does not offer an action). **Note:** A call of `mock.*` in live mode provides JSON-RPC `-32601` (method unknown) because the mock handlers are not registered there. |
| `E013` | Access denied | Missing/wrong token for LAN access to payload (HTTP 401; not set yet: HTTP 403 `token_not_configured`), deletion of a protected backup (`message_key: backup_protected`), pairing with other tokens already set (HTTP 409 `already_paired`), file system access denied. |

### Extensions (documented, outside the job table)

| Code | Meaning | Triggers |
|---|---|---|
| `E014` | Process not found | `get_progress` with unknown `operation_id` (e.g. after the service has been restarted). |
| `E099` | Internal error | Unexpected exception, unexpected PS5Upload response, failed state/configuration storage, note too long (only directly on the engine API, via RPC `-32602`). The GUI should display `message` and use `details` only for diagnosis. |

## Specific `message_key`s

The following keys replace the default key of the respective code to specify the cause. The GUI can optionally treat it separately; without treatment `message` is displayed.

| `message_key` | Code | Meaning |
|---|---|---|
| `config_save_failed` | E099 | Could not write configuration file. |
| `state_save_failed` | E099 | Could not write `state.json`. |
| `invalid_backup_id` | E099 | Invalid internal backup ID. |
| `backup_id_conflict` | E099 | Backup folder already exists. |
| `archive_missing` | E099 | Work directory does not contain `payload.zip`. |
| `note_too_long` | E099 | Note more than 300 characters (through RPC already `-32602`). |
| `ps5upload_unreachable` | E010 | PS5Upload engine not accessible (`details.url`). |
| `upload_timeout` | E010 | Time overrun on file upload to console. |
| `ps5upload_backup_dir_missing` | E001 | No PS5Upload backup folder set up or folder not accessible. |
| `ps5upload_backup_not_confirmed` | E099 | PS5Upload did not answer `backup/now` with `ok: true`. |
| `ps5upload_archive_not_found` | E099 | The archive created by PS5Upload was not found in the backup folder. |
| `ps5upload_bad_response` | E099 | Invalid or unexpected response of the PS5Upload engine. |
| `console_not_configured` | E001 | No console set up in PS5Upload and no `--console` specified. |
| `destination_unavailable` | E001 | Target not available (default key; `details.destination`). |
| `mirror_hash_failed` | E001 | CRC32 of the console copy could not be determined. |
| `mirror_file_missing` | E001 | File to check/delete does not exist on the disk. |
| `backup_not_found` | E006 | Backup ID does not exist. |
| `backup_payload_missing` | E006 | Local archive file missing (status is set to `missing`). |
| `backup_protected` | E013 | Backup is deleted and cannot be deleted. |
| `backup_not_verified` | E005 | Recovery requires a verified backup. |
| `checksum_mismatch` | E005 | SHA-256 deviates from `checksum`. |
| `archive_corrupt` | E005 | ZIP archive is damaged or empty. |
| `mirror_checksum_mismatch` | E005 | CRC32 of the console copy differs from the local archive. |
| `restore_rejected` | E099 | PS5Upload has rejected the recovery (`ok: false`). |
| `mock_backup_failed` | (scenario code) | Mock: simulated backup error; code over `backup_fail_code` selectable (standard E001). |
| `mock_restore_failed` | (scenario code) | Mock: simulated restore error; code over `restore_fail_code` selectable (standard E005). |
| `service_unreachable` | E010 | Mock scenario "Not accessible" (HTTP 503). |

The standard codes E001–E014/E099 correspond to the tables above (`destination_unavailable`, `insufficient_space`, `save_not_found`, `game_running`, `integrity_check_failed`, `backup_damaged`, `user_profile_mismatch`, `config_invalid`, `medium_removed`, `service_unreachable`, `operation_already_active`, `function_not_supported`, `access_denied`, `operation_not_found`, `internal_error`).

## HTTP Status

| Situation | HTTP Status | Body |
|---|---|---|
| Success | 200 | `{jsonrpc, id, result}` |
| Technical error (E0xx) | 200 | `{jsonrpc, id, error}` |
| Mock scenario `service_unreachable` | 503 | `{jsonrpc, id, error: {code: "E010", message_key: "service_unreachable", …}}` |
| Missing/false token (LAN) | 401 | `{jsonrpc, id: null, error: {code: "E013", message_key: "access_denied", details: {reason: "unauthorized"}}}`; header `WWW-Authenticate: Bearer` |
| LAN call, but not yet set token (payload) | 403 | `E013`, `details.reason: "token_not_configured"` |
| `/api/pair` with other tokens, although already paired (LAN) | 409 | `{"ok":false,"error":"already_paired"}` |
| `/api/pair` with invalid token | 400 | `{"ok":false,"error":"invalid_token"}` |
| Invalid JSON in Request | 400 | JSON RPC error `-32700` |
| Body too large / invalid content length | 413 | JSON RPC error `-32600` |
| Unknown Path | 404 | `{error: "not_found"}` |
| Wrong method (e.g. GET `/rpc`, DELETE `/rpc`) | 405 | `{error: "method_not_allowed"}` (Python server with `Allow` header) |
| Header `Origin` not allowed with CORS | 404 (OPTIONS) | No CORS headers |

`/health` always delivers HTTP 200 `{ok: true, …}` without tokens.

## JSON RPC protocol error

These errors have numerical codes according to JSON-RPC 2.0 (negative) and not `message_key`:

| Code | Meaning | Example |
|---|---|---|
| `-32700` | Parse error | Body is not a valid JSON (HTTP 400). In payload with `data.reason` (Parserdetail). |
| `-32600` | Invalid Request | Request is not an object, `jsonrpc` ≠ `"2.0"`, `method` lacked. |
| `-32601` | Method not found | Unknown method name (also `mock.*` in live mode). A call of `mock.*` in live mode therefore provides `-32601`, not `E012`. |
| `-32602` | Invalid params | `params` no object, unknown/false parameter, `user_id` not in format `user_xxxxxxxx`, `note` too long. `error.data` usually contains `{reason}` or `{unknown\|missing}`. |
| `-32603` | Internal error | Reserved; unexpected server errors are delivered as `E099` with HTTP 200. |

## Notes for the GUI

- For the 13 codes from the order, the GUI should deposit its own, clear English texts (or display `error.message` directly). Unknown codes (e.g. `E014`, `E099`) always represent over `message`.
- At `E008`, it is worth displaying `details.errors[*].message` next to the affected field.
- `E010` when connecting (no JSON-Body) means: SaveGuard service does not work or URL/port is wrong. The Mock can simulate the same code over HTTP 503 with JSON-body.
- `E011` is not a defect: the GUI should continue to monitor the current process (`get_progress`) and disable input as long as.
- `retryable: true` is a clue, not an automatism; the GUI decides on a "try again" button.
