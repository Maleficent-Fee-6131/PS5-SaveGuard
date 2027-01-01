# GUI integration guide

This guide describes how the graphical SaveGuard application connects the backend. The GUI will **not** developed in this project. It must not require internals of the backup engine; everything runs via the documented JSON RPC interface ([API.md](API.md)).

There are two backends with **identical interface**:

| Backend | Where | URL | Purpose |
|---|---|---|---|
| **PS5 payload** (`ps5_saveguard_agent.elf`) | on PS5 | `http://127.0.0.1:8799/rpc` (GUI on PS5) and `http://<PS5-IP>:8799/rpc` (LAN, tokens) | Real live operation: the complete service runs on the console, no PC, no PS5Upload |
| **Mock backend** (`python -m saveguard mock`) | on the development computer | `http://127.0.0.1:8731/rpc` | GUI development without console, scenarios |

`get_version.backend_mode` is `"console"` (payload) or `"mock"`. The GUI should make the URL configurable and ask for it at start `get_version` + `get_capabilities` + `get_status`.

## 1. Commissioning

### Mock backend (for the entire GUI development)

```powershell
cd ps5-saveguard
python -m saveguard mock --port 8731
```

- No console, no PS5Upload, no network necessary.
- 10 games, 2 profiles, 17 demo backups and PNG cover are created at the start.
- Each start is fresh unless `--keep-data` is set.

### PS5 payload (live operation)

1. `payload/dist/ps5_saveguard_agent.elf` via Payload Manager/`elfldr` to PS5.
2. Check: `GET http://<PS5-IP>:8799/health` → `{"ok":true,"service":"PS5 SaveGuard","mode":"console",…}`.
3. **GUI on PS5** (recommended for live operation): `http://127.0.0.1:8799/rpc` – Loopback needs **no token**. Please really use `127.0.0.1`, not the LAN IP of the console.
4. **GUI on another device in the LAN**: Set and send tokens:
   ```powershell
   # Once before a token is set, or from the PS5 via 127.0.0.1:
   curl -X POST http://192.168.178.25:8799/api/pair -H "Content-Type: application/json" -d '{"token":"<16-64 characters>"}'
   # Include this header in subsequent requests:
   #   X-SaveGuard-Token: <token>      (or Authorization: Bearer <token>)
   ```
   Missing or incorrect tokens return HTTP 401 (`E013`). Before pairing, LAN requests return HTTP 403 (`token_not_configured`). Tokens and settings survive an agent restart.
5. The payload contains the complete service (automatics, engine, protocol); it runs no PC service.

### Connection test

```powershell
python -m saveguard call get_version  --url http://127.0.0.1:8731/rpc     # Mock
python -m saveguard call get_status   --url http://127.0.0.1:8731/rpc
# Agent over LAN (token required):
python -m saveguard call get_status --url http://192.168.178.25:8799/rpc --token "<token>"
```

If the service is not available (payload not started, wrong port/host, network error), the connection fails (no JSON) → GUI shows "Service not available" (E010) with "try again".

## 2. Start of the GUI (recommended)

1. `get_version` → Check API version (`api_version` starts with `"1."`), `backend_mode` remember (`"console"`/`"mock"`), `backend_version` view.
2. `get_capabilities` → offer only functions that are in `methods`/`features` (`mock.*` only in the mock).
3. `get_status` → Service status, pause, current session, active process, backup counter.
4. `get_games`, `get_backups`, `get_storage_info`, `get_config` load.
5. Recharge icons over `icon_url` (`/v1/icons/{title_id}`); 404 = no cover → wildcard.
6. Regularly update: `get_status` all 2–5 s, `get_backups` after each completed operation or all ~10 s, `get_progress` all 300–500 ms while `active_operation_id` is set.

Error handling: Each response can contain an `error` object. GUI mapped `error.code` to understandable texts (see [ERROR_CODES.md](ERROR_CODES.md)) or shows `error.message`. In case of connection errors (no JSON) "Display service not accessible" (E010); in case of HTTP 401/403 in LAN, indicate missing/wrong token.

## 3. Display of games

Data source: `get_games`. Important fields per game:

| Field | Display |
|---|---|
| `title_id`, `name`, `platform` | Title, Platform badge (PS5/PS4) |
| `icon_url` | Cover (`<Basis-URL>/v1/icons/<title_id>`), 404 → placeholders |
| `running` | "runs straight-out indicator (from the activity watcher of the payload) |
| `excluded` | "Excluded from automatic" |
| `has_save`, `users[]` | Profiles with save, size, last backup |
| `users[].user_id` | Use for `create_backup`/`restore_backup`/filter (`user_xxxxxxxx`) |
| `last_backup_at`, `last_backup_id`, `backup_count` | Last backup / number |
| `total_play_seconds` | Total playtime (Payload Activity Account/Mock) |
| `origin`, `installed` | `"agent"` = App metadata; `"save_only"` = only game level available (name/cover from embedded title DB, otherwise "game \<TITEL>) |
| `is_game` | Optional (from 0.3.1/mock): `false` for apps/media/add-ons – filter for game list, statistics and batch backup `is_game !== false` |
| `concept_id` | Optional (from 0.3.1/Mock): Concept ID of the main game for duplicate/game counting (Fallback `title_id`) |

For shared play levels (e.g. ELDEN RING: `title_id: PPSA04609`, `save_title_id: PPSA03169`), the play levels are below `save_title_id`; the GUI always uses the `title_id` of the game (or `users[].user_id`) for actions and does not have to resolve anything else.

The payload does not provide human-readable profile names (only `user_xxxxxxxx` = Hex of the PS5 user ID). The GUI can display "Profile 1b651ec6 such as.

## Actions and progress

Answer all three time-consuming actions **immediately** with `operation_id` and run in the background worker (one process at a time):

| Action | Call | Results on success |
|---|---|---|
| Manual backup | `create_backup {title_id, user_id?/user_ids?, note?}` | `operation.result.backup_ids`, `backups[]` |
| Restore | `restore_backup {backup_id, user_id?}` | `operation.result.safety_backup_id`, `restored: true` |
| Check | `verify_backup {backup_id}` | `operation.result.mirror_ok`, `mirror_status` |

Progress: `get_progress {"operation_id":"job_000010"}` → `result.operation` with `state`, `progress_percent`, `processed_bytes`, `total_bytes`, `stage`, `error_code`, `error`, at the end of `result`. The GUI shows a progress bar with `progress_percent`; while `state` is in `queued/running/verifying`, write actions are to be deactivated. `completed` = 100%, `failed` = show error from `error`. `cancelled` is defined,
but not triggered (no cancel call).

Only one operation at a time: A second call of `create_backup`, `restore_backup` or `verify_backup` delivers E011 (`operation_already_active`). Automatic backups are skipped with the occupied worker (Log `auto_backup_skipped_busy`), not classified.

### Manual backup

- Button per game (all profiles) or per profile (`user_id`).
- `create_backup {"title_id":"PPSA29141"}` → a job secures all profiles with save.
- Optional note field (≤ 300 characters).
- Works also with paused automatic or `enabled: false`; excluded games are manually secure.
- No save available → E003 immediately. If the game is running, the payload rejects the backup with E004 (no snapshot during the game; automatic backup happens after the end of the game).

### Restore

Recommended dialog procedure:

1. User selects backup (target profile is the profile of the backup; another profile is rejected with E007).
2. GUI shows warning: "The current save of this profile is saved automatically and then replaced by the selected backup. The game must be closed. Recovery takes a few seconds; if you cancel, the old stand will be restored.
3. `restore_backup {backup_id}` (without `user_id` = profile of the backup).
4. Show instant errors: E004 (game running), E005 (secure not verified/damaged – if necessary first offer `verify_backup`), E007 (wrong profile), E011.
5. Watch progress; reload `get_backups` after success (the `pre_restore` backup appears as a new backup with `backup_type: "pre_restore"`) and update `get_games`.
6. Note for users: The console may retain its own old backup (`sce_bu_*`) until the game has started and saved once. The game level has been restored byte-identical (tested by CRC32).

### Check, delete, protect

- `verify_backup {backup_id}` → Job; reload after completion `get_backups` and display status.
- `delete_backup {backup_id}` → synchronous. Protected backup ⇒ E013; GUI should ask beforehand and remove the deletion protection with `protect_backup {backup_id, protected: false}` if necessary. Display `result.warnings` (e.g. if an M.2/USB copy could not be removed).
- `protect_backup {backup_id, protected: true|false}` → synchronous, returns the updated backup.

### Automatic pause

- `pause_service` / `resume_service`, result `{paused, changed}`. Show condition in `get_status.service.paused` / `automation.paused`. Pausing only affects automatic backups after the end of the game; manual actions remain possible.

## 5. Settings (configuration screen)

- Loading with `get_config` → `config` (all fields in [CONFIG.md](CONFIG.md)), `revision`, `warnings`.
- Save with `set_config {"patch": {…changed fields…}}` (Send changes only) or `set_config {"config": {…all fields…}}` (complete). Both are strict: with E008 nothing is taken; mistake from `error.details.errors` assign to the fields.
- After success, take `result.config`, `result.revision`.
- Show warnings from `get_config.warnings` (e.g. after manual editing of the file) but do not treat them as errors.
- All changes will work without restart. Reload after `set_config` `get_status`/`get_storage_info`.
- Notes on individual fields:
  - `fallback_enabled` without effect if `fallback_destination: "none"` or equal to `backup_destination`.
  - `compression` is accepted but is without effect (archives are always ZIP-deflate). Switch disabled
    Let's get a clue.
  - `language` is a GUI note; backend messages are in English; `message_key` are used for own translations.
  - `notifications` is only saved; there are no push notifications. GUI polls `get_logs` /
    `get_status` and can indicate for example with `backups.counts.corrupt > 0` or new errors.
  - `backup_on_crash` is ineffective in console mode (Watcher does not distinguish crash from normal end).
  - `excluded_games`: List of title IDs (capital letters); the GUI can offer a selection from `get_games`.

## 6. Event Log

`get_logs {limit, level?, since?, event?}` returns the latest entries first. `event` is a stable key, `message` is an English message, `details` additional data. Suitable events:

| Event | Meaning |
|---|---|
| `game_started` / `game_ended` | Beginning/End of meeting (`details.reason`: `exit`/`switch`; `session_minutes`) |
| `auto_backup_queued` | Automatic backup started (`details.operation_id`, `trigger`) |
| `auto_backup_skipped` | skipped (`details.reason`: `disabled`, `paused`, `rule_disabled`, `excluded`, ...) |
| `playtime_below_minimum` | Meeting too short (`session_seconds`, `minimum_seconds`) |
| `auto_backup_skipped_busy` | other operation active |
| `auto_backup_completed` | no new backup needed (unchanged) |
| `backup_queued`, `backup_completed`, `backup_skipped_unchanged` | Life assurance |
| `destination_fallback` | Alternative target used (`failed_destination`, `fallback_destination`, `error_code`) |
| `retention_pruned` | old backups removed (`removed[]`) |
| `restore_queued`, `restore_started`, `restore_completed`, `restore_failed` | Restoration |
| `restore_safety_backup_started`, `restore_no_current_save` | `pre_restore` backup |
| `verify_queued`, `verify_completed`, `verify_failed` | Test |
| `service_paused`, `service_resumed`, `config_updated`, `config_reloaded`, `config_value_ignored` | Service/Configuration |
| `agent_paired`, `agent_listening` | Payload start/pairing |

The GUI can use `since` (e.g. the last poll's time) to process only new entries.

## 7. Cover (play pictures)

- Endpoint: `GET /v1/icons/{title_id}` (without file extension). Payload returns `/user/appmeta/<title_id>/icon0.png` as `image/png`. The GUI must take note of the content type or load the bytes as an image.
- No cover available (e.g. Homebrew/Save-only title): HTTP 404 → Show wildcard.
- Auth like `/rpc`: Loopback without tokens, LAN with token headers. In the browser on another device the icon cannot be loaded with `<img src>` without token - load tokens as header over `fetch`/Blob or use a native GUI (the payload does not set CORS headers).
- The mock contains PNG covers generated for all 10 games.
- **Availability:** Covers come exclusively from the console (`/user/appmeta`); no covers are loaded from the Internet (offline operation). `icon_available` shows whether `/user/appmeta/<title_id>/icon0.png` exists.

## 8. Mock scenarios for GUI development

The mock is designed to display all required situations without a console. Scenarios are changed over `mock.set_scenario` (JSON-RPC, only mock), partly also via start options (`--scenario`) or directly by actions.

| Situation | How to create / trigger | What the GUI sees |
|---|---|---|
| Ten installed games | Standard | `get_games`: 10 games; 8 with save, 2 without (`PPSA91006`, `PPSA91009`) |
| Multiple backup versions per game | Standard | 17 backups; e.g. `PPSA91001` multiple, `PPSA91004` three times |
| Different memory assignments | Standard / `mock.set_scenario {"m2_free_bytes":…, "usb_free_bytes":…}` | `get_storage_info` with different sizes/free space values |
| Connected USB data carrier | Standard (`usb_attached: true`) | `destinations.usb.available: true`, `/mnt/usb0` |
| Remote USB data carrier | `mock.set_scenario {"usb_attached": false}` | `usb.available: false`, `reason: "not_connected"` |
| Remote M.2 | `mock.set_scenario {"m2_attached": false}` | `m2.available: false`; new backup fails without fallback with E001; with fallback → USB |
| Plate full | `mock.set_scenario {"m2_free_bytes": 100}` | Backup fails with E002 (or fallback if active) |
| Current security + progress | `mock.set_scenario {"backup_delay_seconds": 3}` then `create_backup {"title_id":"PPSA91001"}` | `get_progress` shows `queued` → `running` with rising `progress_percent`; then `completed` |
| Damaged backup | Standard: `backup_000017` has `integrity_status: "corrupt"` | Visible in `get_backups`; `verify_backup` → E005; `restore_backup` → E0005 |
| Unverified collateral | `set_config {"patch":{"verify_integrity":false}}`, then `create_backup` | New backup `unverified`; `restore_backup` → E005 to `verify_backup` successful |
| Failed restoration | `mock.set_scenario {"restore_fails": true, "restore_fail_code": "E005"}` then `restore_backup` | Process `failed` with E005; `pre_restore` backup remains; event `restore_failed` |
| Unreachable background service | End mock process (connection fails) or `mock.set_scenario {"service_unreachable": true}` | HTTP 503 with E010; `mock.set_scenario {"service_unreachable": false}` saves it |
| Running game / session | `mock.set_scenario {"running_title_id":"PPSA91001","playtime_seconds":700}` | `get_status.automation.current_session`; game `running: true`; recovery → E004 |
| Automatic backup after play end | Play the game, wait for a moment, then `mock.set_scenario {"running_title_id": null}` | ≥ `minimum_playtime_minutes` results in `automatic` backup with `trigger: "game_exit"` |
| Meeting too short | Set `running_title_id` with `playtime_seconds: 120` and finish | No backup; Log `playtime_below_minimum` |
| Change of game | first `running_title_id: "PPSA91005"` (700 s), then `"PPSA91011"` | Backup of `PPSA91005` with `trigger: "game_switch"` while `PPSA91011` runs |
| Multiple user profiles | Standard; `PPSA91002`, `PPSA91005`, `CUSA91010` have two profiles | `users[]` with two entries; automatic backup secures both modified profiles |
| Failed backup | `mock.set_scenario {"backup_fails": true, "backup_fail_code": "E002"}` | Process `failed` with E002, no new entry, old backups unchanged |
| Protected backup | Standard `backup_000001` (`protected: true`) | `delete_backup` → E013 |
| Pause | `pause_service` | `get_status.paused: true`; meetings are not secured, Log `auto_backup_skipped` (`reason: paused`) |

Tip: Set `--backup-delay 0.5 --restore-delay 0.3` for fast GUI tests at mock-start; for the demo of a progress bar running, it is more like 2–4 s.

### Example: trigger automatic backup in the mock

```powershell
$u = "http://127.0.0.1:8731/rpc"
python -m saveguard call mock.set_scenario '{"running_title_id":"PPSA91001","playtime_seconds":700}' --url $u
Start-Sleep -Seconds 2
python -m saveguard call mock.set_scenario '{"running_title_id":null}' --url $u
Start-Sleep -Seconds 3
python -m saveguard call get_backups '{"title_id":"PPSA91001"}' --url $u
```

After ~2 seconds, `backup_000018` will appear with `backup_type: "automatic"`, `trigger: "game_exit"`, `session_minutes: 12`.

## 9. Error and offline behavior of the GUI

- **Service not accessible** (Connection rejected/Timeout): Note page "PS5 SaveGuard not accessible" with Retry; no crashes, no endless spinners.
- **Token rejected** (HTTP 401/403 in LAN): Note "Access tokens are missing or is wrong; tokens in the settings are stored; pairing is only necessary as long as no token is set.
- **Payload not started**: like "Service not accessible"; the payload must be reloaded after a console restart (like any homebrew payload).
- **Invalid entries**: `set_config` error field related; no partial take-over.
- **Damaged/unverified backups**: `integrity_status` color difference; restore only after successful testing offer; `verify_backup` always available.
- **Protected backups**: Deleting disabled or indicating protection to be removed first.
- **Long process**: Progress by polling; disable input that would trigger E011.

## 10. Examples of communication

### Python (standard library, without dependencies)

```python
import json, urllib.request

def rpc(method, params=None, url="http://127.0.0.1:8731/rpc", token=None):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode()
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["X-SaveGuard-Token"] = token
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)

status = rpc("get_status", url="http://192.168.178.25:8799/rpc", token="<token>")  # Payload im LAN
# status = rpc("get_status")                                                      # Mock on 8731
print(status["result"]["service"])
```

### JavaScript / TypeScript (native client)

```ts
async function rpc<T>(method: string, params: Record<string, unknown> = {}, token?: string): Promise<T> {
  const res = await fetch("http://127.0.0.1:8799/rpc", {   // on the PS5; Mock: http://127.0.0.1:8731/rpc
    method: "POST",
    headers: { "Content-Type": "application/json", ...(token ? { "X-SaveGuard-Token": token } : {}) },
    body: JSON.stringify({ jsonrpc: "2.0", id: Date.now(), method, params }),
  });
  const msg = await res.json();
  if (msg.error) throw Object.assign(new Error(msg.error.message), { code: msg.error.code, details: msg.error.details });
  return msg.result as T;
}
const status = await rpc("get_status");
```

Browser GUIs: The PS5 payload does not set CORS headers. For a browser GUI during development against the mock start it with `--cors-origin http://localhost:5173`. In live operation, a native GUI on the PS5 (`http://127.0.0.1:8799`) is the intended way.

### Curl

```bash
curl -s -X POST http://127.0.0.1:8799/rpc \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"get_storage_info","params":{}}'

curl -s -X POST http://192.168.178.25:8799/rpc \
  -H "Content-Type: application/json" -H "X-SaveGuard-Token: <token>" \
  -d '{"jsonrpc":"2.0","id":1,"method":"get_status","params":{}}'
```

## 11. Graphic libraries and controller inputs

These themes concern only the GUI and are: **not** Part of the backend; the payload does not provide rendering or gamepad input. No GUI and PS5 graphics library were tested in this project. Reliable statements:

- **Backend**: HTTP/1.1 + JSON, no platform binding, no graphics/gamepad dependency. Any language with HTTP client can write the GUI; on the PS5 the payload is accessible under `127.0.0.1:8799`.
- **PS5-Homebrew GUI**: A native PS5 application would have to be built against a PS5-enabled SDK/engine. In this development environment, **no PS5 SDK for GUI applications** available (only the payload SDK for ELFs); no GUI and no PS5 graphics library were tested. Which graphics libraries (e.g. SDL/OpenGL/Godot/Unity) actually run on firmware 14.42 in the jailbreak context must be clarified using the GUI toolchain used
  and cannot be confirmed here.
- **Controller**: Payload has no controller endpoints. The GUI uses the PS5 gamepad directly from the APIs of its graphics/input library, which is independent of SaveGuard.
- **Alternative PC GUI**: A GUI on another device in the LAN can address the payload with token (`http://<PS5-IP>:8799/rpc`); it does not need a PC service, only an HTTP client.

## 12. Checklist for the GUI before completion

- [ ] Connection errors (payload/mock off) and HTTP 401/403/503 are shown cleanly.
- [ ] `get_progress` is polled during each process; buttons are locked during this process.
- [ ] All 13 error codes have understandable messages; unknown codes show `message`.
- [ ] Backups with `integrity_status != "verified"` are clearly marked; restore only after testing.
- [ ] Protected backups are marked; deletion may require removal of protection.
- [ ] `pre_restore` backups are clearly indicated in the list.
- [ ] Cover: Note content type, 404 placeholders; in LAN token header when Icon call.
- [ ] Mock scenarios from section 8 were all played.
- [ ] On the real payload at least start run, manual backup, verify and restore
      tested on an uncritical save (payload live test see LIVE_TEST_REPORT.md).
