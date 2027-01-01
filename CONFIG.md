# Configuration

SaveGuard stores settings as UTF-8 JSON in **`/data/PS5SaveGuard/config.json`** (Mock backend on the machine: `<data-dir>/config.json`). At the first start the file is created with the default values; it corresponds to `config.example.json`. The GUI reads and writes it over `get_config` and `set_config` respectively. `config.example.json` is the reference for both backends (Console-Payload and Mock).

The port, token and data directory are configured separately. In console mode they are wired firmly (Port `8799`, directory `/data/PS5SaveGuard`, tokens per `POST /api/pair`); in the mock backend they are set via command line/environment variables (see below).

## Settings (config_version 1)

| Setting | Type | Standard | Permitted values | Meaning |
|---|---|---|---|---|
| `config_version` | Integer | `1` | only `1` | Schema version. Other values are rejected at `set_config` with E008, while loading tolerated (warning, value remains 1). |
| `enabled` | Boolean | `true` | `true`/`false` | Enables automatic backups. At `false` sessions are detected further, but no automatic backups are triggered. |
| `language` | String | `"en"` | `"de"`, `"en"` | Backend language preference. The app separately follows the system language until a user chooses one. Use `message_key` for translated client messages. |
| `minimum_playtime_minutes` | Integer | `10` | `0`–`1440` | Minimum game time of a session in minutes before automatically secured after the end of the game. `0` = always. The test is performed every second against `session_seconds`. |
| `backup_destination` | String | `"m2"` | `"m2"`, `"usb"`, `"internal"`, `"local"` | Legacy/first target for new backups. It is kept in sync with the first entry of `backup_destinations`; a legacy config containing only this field is migrated automatically. `m2` = console M.2 (`/mnt/ext*`), `usb` = first writable `/mnt/usbN` (the USB drive must stay plugged in permanently when USB is the backup destination), `internal` = `/data`, `local` = only local repository (no console copy). |
| `backup_destinations` | List of strings | `["m2"]` | 1-4 unique entries from `"m2"`, `"usb"`, `"internal"`, `"local"`; `"local"` cannot be combined with others | All targets that receive a new backup (manual and automatic). Backups write to every selected target; a failure on any target marks the job **partial**. `backup_destination` is always set to the first entry. Patching unrelated settings never resets this list. |
| `fallback_destination` | String | `"usb"` | `"usb"`, `"m2"`, `"internal"`, `"local"`, `"none"` | Fallback destination if `fallback_enabled` is true. `none` = no fallback. |
| `fallback_enabled` | Boolean | `false` | `true`/`false` | Allows one failed selected target to fall back to `fallback_destination` if it is missing, full or the disk is removed during writing (E001, E002, E009). A fallback target already in `backup_destinations` is not written a second time. |
| `backup_on_game_exit` | Boolean | `true` | `true`/`false` | Automatic backup when a game is ended and the console then no longer reports any game more than continuously. |
| `backup_on_game_switch` | Boolean | `true` | `true`/`false` | Automatic backup when switching between two queries directly from Game A to Game B. |
| `backup_on_crash` | Boolean | `false` | `true`/`false` | Automatic backup if the session was classified as a crash after a connection loss (heuristics, experimental – see KNOWN_ISSUES.md). |
| `only_changed_saves` | Boolean | `true` | `true`/`false` | Save only with changed game status (automatic backups). Compares the content fingerprint (SHA-256 over sorted relative paths, sizes and file contents of the game status folder) with an existing, verified backup. mtime is deliberately not used (PS5 games can write content without mtime change). Manual backups are never affected. |
| `max_versions` | Integer | `5` | `1`–`50` | So many of the latest **verified** Backups are always kept per (title, profile). |
| `keep_weekly_backup` | Boolean | `true` | `true`/`false` | In addition to the latest backup of each ISO calendar week (UTC), the latest verified backup will be retained, even if it is older than `max_versions`. |
| `keep_monthly_backup` | Boolean | `true` | `true`/`false` | As above, but per calendar month (UTC). |
| `compression` | Boolean | `true` | `true`/`false` | **Not effective:** SaveGuard archives (Payload and Mock) are always ZIP compressed. The value is accepted and saved; `false` is logged (`compression_setting_ignored`), the backup remains compressed (`compressed: true`). See KNOWN_ISSUES.md. |
| `verify_integrity` | Boolean | `true` | `true`/`false` | At `true`: complete check of each new backup (SHA-256, ZIP-CRC of all entries, CRC32 of console copy) **before** The release and removal of old versions. At `false`: only SHA-256 + central ZIP structure; new backups get `integrity_status: "unverified"` and nothing is automatically deleted until an `verify_backup` test was successful. |
| `notifications` | String | `"all"` | `"all"`, `"errors"`, `"none"` | The GUI request for notifications. The backend does not deliver push events; the value is saved and evaluated by the GUI during pollen. |
| `excluded_games` | List of strings | `[]` | Title IDs (`A–Z`, `0–9`, `_`; 1–32 characters), max. 500 entries | Games that are never automatically backed up. Normalization on capital letters, duplicates are removed. Checks against the current title ID and Save Title ID. Manual backups are possible. |
| `logging` | Boolean | `true` | `true`/`false` | At `false`, only warnings/errors are written to the log file; the RAM buffer for `get_logs` remains complete. |
| `update_url` | String | `https://api.github.com/repos/Maleficent-Fee-6131/PS5-SaveGuard/releases/latest` | empty or `http(s)://…` without spaces, max. 380 characters | Update source for "About SaveGuard"/Auto update of the GUI. The default is the GitHub latest API of the project; an empty value also uses this GitHub source in the GUI. Expected is a GitHub release object or a release list (`tag_name`, `prerelease`, `draft`, `body`, `assets` with `PS5-SaveGuard.exfat` and optional `SHA256SUMS.txt`) or a simple manifest (`version`, `download_url`, `sha256`, `changelog`, `size`). |
| `compat_sync_url` | String | `https://saveguard-compat.maleficent-fee6131.workers.dev` | empty or `http(s)://…` without spaces, max. 380 characters | HTTPS endpoint for exchanging explicit Re-Region compatibility reports. Empty disables sync. The default is the SaveGuard compatibility Worker; self-hosters can point it to their own Worker from `sync/worker`. Only confirmed/incompatible reports are uploaded, never “Not tested”, notes, limitations or backup IDs. |

Unknown fields are ignored when loaded from the file and reported as a warning; at `set_config` they are rejected with E008.

## Examples

### Full configuration (`config.json` / `config.example.json`)

```json
{
  "config_version": 1,
  "enabled": true,
  "language": "en",
  "minimum_playtime_minutes": 10,
  "backup_destination": "m2",
  "backup_destinations": ["m2"],
  "fallback_destination": "usb",
  "fallback_enabled": false,
  "backup_on_game_exit": true,
  "backup_on_game_switch": true,
  "backup_on_crash": false,
  "only_changed_saves": true,
  "max_versions": 5,
  "keep_weekly_backup": true,
  "keep_monthly_backup": true,
  "compression": true,
  "verify_integrity": true,
  "notifications": "all",
  "excluded_games": [],
  "logging": true
}
```

### Partial change via API

```json
{
  "jsonrpc": "2.0",
  "id": 7,
  "method": "set_config",
  "params": { "patch": { "backup_destinations": ["m2", "usb"], "fallback_enabled": true, "minimum_playtime_minutes": 15 } }
}
```

`patch` is applied to the current configuration. `config` replaces the entire configuration; unspecified fields receive their default values. Both variants are strict: invalid values or unknown fields lead to `E008` (`config_invalid`), and no changes are saved.

## Loading and change behaviour

### Tolerant loading from the file

- If the file is missing, it will be created with the default values.
- If the file is not valid JSON or not readable, the service starts with the default values; the file will be **not** Warning: `invalid_json` / `cannot_read`.
- Unknown fields: ignored, warning `unknown_key`.
- Invalid values at first load: default value for this field, warning (e.g. `out_of_range`, `not_allowed`, `not_a_boolean`, `not_an_integer`, `not_a_list`, `invalid_title_id`).
- The service does not crash in any of these situations.

### Hot Reload (no restart)

- Console payload: The file is checked for changes (mtime/size) for each RPC request and before each Watcher tick (all 2 s). Mock backend: Background thread checks once per second, in addition to each RPC query.
- If the file changes, it will be reread; most changes will immediately affect the next action or watcher tick (e.g. `enabled`, `minimum_playtime_minutes`, `excluded_games`, targets, storage).
- Valid change: `revision` increases, Log event `config_reloaded` (Console payload: text "Reloaded configuration file (modified))" .
- Invalid JSON file when reloading: The last valid configuration remains fully active; Warning `config_reload_failed`.
- Valid JSON file with individual invalid fields: valid fields are taken over, invalid fields retain their previous value, warning `config_value_ignored`. Missing fields fall back to their default value.
- `fallback_destination`, `notifications`, `compression` and `language` have no or only indirect effect (see table).

### Revision and Warnings

`get_config` delivers `revision` (increases with every successful change; starts after each start of the payload or mock process again at `1`) and `warnings` (list from `{field, reason, message}`). After a successful `set_config`, `warnings` is empty.

## Technical backend settings

These values are not in `config.json`.

### Console payload (PS5) – wired firmly

| Setting | Value | Description |
|---|---|---|
| HTTP port | `8799` (`SG_AGENT_PORT` in source code, compile time) | `0.0.0.0:8799`; a port in the log leads to `agent_start_failed`. |
| Data directory | `/data/PS5SaveGuard` | `config.json`, `state.json`, `agent_token.txt`, `activity.txt`, `backups/`, `logs/`, `tmp/`. |
| Tokens | `/data/PS5SaveGuard/agent_token.txt` | Set per `POST /api/pair`; loopback-free, LAN mandatory. |
| Auth | Loopback without tokens; LAN with `X-SaveGuard-Token` / `Authorization: Bearer` | See API.md, section 2. |
| Watcher interval | `2 s` | Process polling; Compile time (`ACT_POLL_SEC`). |
| CORS | No headers | For native GUI clients on the PS5. |

To reset the LAN token, delete `/data/PS5SaveGuard/agent_token.txt` and resend the payload.

### Mock backend (Python, development/test only)

| CLI option | Environment variable | Standard | Description |
|---|---|---|---|
| `--data-dir` | `SG_DATA_DIR` | `<Temp>/ps5-saveguard-mock` | Data directory of the mock repository (to be emptied without `--keep-data` at startup). |
| `--config` | – | `<data-dir>/config.json` | Own `config.json`; do not store in the mock directory without `--keep-data`. |
| `--host` | `SG_HOST` | `127.0.0.1` | List address; non-local only with tokens. |
| `--port` | `SG_PORT` | `8731` | TCP port; `0` selects a free port. |
| `--token` | `SG_TOKEN` | None | Access tokens (`Authorization: Bearer`, `X-SaveGuard-Token`, with Icons `?token=`). |
| `--cors-origin` | – | none | Allowed browser origin (multiple, `*` for all); no CORS header without specification. |
| `--scenario` | – | `default` | Starting scenario (`default`, `usb-removed`, `m2-removed`, `both-removed`, `restore-fails`, `service-unreachable`). |
| `--backup-delay`, `--restore-delay` | – | `1.6` s, `1.0` s | Simulated duration of backup/recovery (0–120). |
| `--poll-interval` | – | `1.0` s | The interval of the mock game detection (> 0 to 120). |
| `--keep-data` | – | from | Do not empty existing mock data directory. |
| `--log-echo` | – | from | Output log messages on stderr. |

### Optional old tool: Python-`serve` (PS5Upload, v0.1.0)

`python -m saveguard serve` starts the previous PC service with PS5Upload adapter (standard port `8730`, `--ps5upload-url`, `--console`, `--poll-interval`, `--token`, `--cors-origin`, `--data-dir`, `--config`). It is no longer needed for SaveGuard 0.2.1. Its token is clear text in process arguments/environment; for earlier LAN operation a random long string and firewall limitation was intended to the local network.
