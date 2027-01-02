# Re-Region compatibility sync

SaveGuard can exchange explicit Re-Region test results between consoles through a small
Cloudflare Worker backed by D1. The bundled offline game database stays read-only; community
results are merged into the console-local `compat.sqlite`.

## Behaviour

- Starting with 0.11.0, a successful transfer saves a pending question and the
  target's launch count. Even a background transfer brings the exit dialog to
  the front. Confirm to close the GUI, start the target game manually, load the
  save and reopen SaveGuard. Only a higher launch count for the exact target
  enables positive and negative answers. This is a process observation across
  profiles, not proof of loading. Short launches between watcher polls may be
  missed. Close the question to defer it or choose "Not tested" to dismiss it.
  Pending questions from earlier versions lack this counter and remain answerable.
  A missing, invalid or decreasing post-transfer counter is saved as explicit
  `null`. The next valid observation establishes a baseline; only a subsequent
  target launch enables a rating.
- With a partial server rejection the client applies acknowledged reports and
  community changes. Rejected reports remain pending and are reported to the
  user. Export is cursor-paginated (`after_id`); the GUI continues with the next
  page even when the first 50 rows are all rejected, so valid tail reports are
  not starved. Rejected rows stay pending for a later retry or local correction.
- Remote snapshots are fetched page by page (`GET /v1/compat?limit=250&cursor=...`).
  `POST /v1/compat/sync` returns the first page and `next_cursor`; the GUI applies
  acknowledged reports and follows `next_cursor` until all community entries are
   loaded. Repeated cursors or more than 1,000 continuation pages stop the sync
   with an error. An empty initial POST downloads the first page; empty follow-up
   batches are skipped.
- Agent and Worker normalize the synced text fields identically: surrounding
  ASCII whitespace is trimmed and limits are enforced in UTF-8 bytes
  (`tested_game_version`/`edition` 63, `required_dlc` 127). Test dates must be
  real calendar dates (`YYYY-MM-DD`).
- Only explicit `confirmed` and `incompatible` reports marked `user_confirmed` are uploaded.
  “Not tested in game” never creates a row and never uploads anything.
- The upload contains only the two Title IDs, source/target platforms (PS5), tested game
  version, edition, required DLC, status and test date. Local free-text notes, limitations,
  backup IDs and user identifiers are never sent.
- SaveGuard syncs at app start when online and again after a new result is saved. The app must
  be open; automatic backups and the background agent are not affected.
- Each local row has `sync_dirty` and `sync_rev`. New local reports stay dirty until accepted.
  A remote entry updates a local row only if the row is clean and the remote revision is
  newer. Local unsynced reports therefore win over an older remote entry; if the user changes
  a report while a sync is in flight, it stays dirty and is uploaded next time.
- Remote rows are stored with source `community_sync`, `user_confirmed=1` and empty notes.
  They are used by `check_reregion` immediately and appear in the compatibility list.
- The GUI requests deletion markers (`deletions:true` on POST, `deletions=1`
  on subsequent GETs). Pages and `total` then include `status:"deleted"` for
  moderated keys without a current report. Only older clean `community_sync`
  rows are removed. A missing row on a page never implies deletion. Older
  clients receive the live list only. Past deletions cannot be reconstructed.
  The response revision describes the read snapshot; ACKs keep their own write
  revision even when another batch commits before that read.
- If the app is offline or the server is unavailable, the report remains local and dirty and
  is retried on a later start. No error popup interrupts save management.
- Uploaded reports are merged on the server by
  `(source_title_id, target_title_id, source_platform, target_platform, tested_game_version)`.
  The most recently accepted report wins on the server. The server assigns a monotonically
  increasing revision per accepted batch.
- The Settings database panel shows the local compatibility count and how many explicit local
  reports are still pending upload (`{0} ausstehend`).
- The sync endpoint is configurable with `compat_sync_url` in `config.json`. An empty value
  disables sync.

## Worker API

Base: `https://saveguard-compat.maleficent-fee6131.workers.dev` (the deployed URL is the default `compat_sync_url`).

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Service name and schema version |
| POST | `/v1/compat/sync` | Body `{"reports":[...]}`; validates, upserts, returns `revision`, `total`, `accepted`, `rejected`, first page of `entries` and `next_cursor` (`?light=1` skips entries) |
| GET | `/v1/compat` or `/v1/compat/export` | Query `limit` (1–500, default 500) and optional `cursor`; returns `revision`, `total`, `entries`, `next_cursor` |
| POST | `/v1/compat/moderate` | Requires `Authorization: Bearer <ADMIN_TOKEN>`; body `{"action":"delete", "source_title_id", "target_title_id", "tested_game_version"?}` removes one row and bumps revision; returns 503 when `ADMIN_TOKEN` is not configured |

Validation: real PS5 Title IDs from the generated `catalog.js` belonging to the same game,
distinct source and target, status `confirmed` or `incompatible`, ASCII-trimmed text fields
checked in UTF-8 bytes, optional real `YYYY-MM-DD` date, at most 50 reports and at most
256 KiB of actual UTF-8 request bytes (checked with `Content-Length`/`arrayBuffer`).
Every write request is counted per client hash in the D1 `sync_rate` table
(default 60 requests per 10 minutes; override with `RATE_LIMIT`/`RATE_WINDOW_SEC`).
Responses are paginated, so there is no 5,000-entry cap.

Generate the catalog after a game database update with:

```powershell
python tools\generate_sync_catalog.py
```

The catalog contains only public `title_id -> game_id` pairs from the bundled game database
and must be committed/deployed with the Worker.

## Deploying the Worker

Requirements: Node.js, a Cloudflare account and Wrangler 4.

```powershell
Set-Location sync\worker
npx --yes wrangler@4 login
npx --yes wrangler@4 d1 create saveguard-compat
# Copy the returned database_id into wrangler.toml (start from wrangler.toml.example).
npx --yes wrangler@4 d1 execute saveguard-compat --remote --file schema.sql
# Optional moderation route: set a secret with `npx wrangler secret put ADMIN_TOKEN`
npx --yes wrangler@4 deploy
```

The `sync_rate` and `compat_deletions` tables are part of `schema.sql`; existing D1 databases need the updated schema
executed before deploying this Worker version.

Wrangler prints the public `*.workers.dev` URL. Use it as the default `compat_sync_url` in
`payload/src/sg_config.c`, `saveguard/config.py`, `config.example.json`, and the deployment
documentation. Rebuilding the agent and GUI is required after changing that default.

## Files

- `worker/worker.js` - Worker fetch handler, validation, pagination, rate limit and moderation.
- `worker/catalog.js` - generated PS5 Title-ID/game mapping (`tools/generate_sync_catalog.py`).
- `worker/schema.sql` - D1 tables (`compat_reports`, `compat_deletions`, `sync_meta`, `sync_rate`).
- `worker/wrangler.toml.example` - configuration template.
- `worker/testdb.mjs`, `worker/worker.test.mjs`, `worker/sqlite.test.mjs` - Node validation,
  pagination, size/date/catalog/rate-limit/moderation and SQLite transaction tests.
- The Worker is also testable against a local D1 with Wrangler.

## Limits

- There is no account system on the Worker. Reports are anonymous; a durable per-client rate
  limit, catalog validation and the optional token-protected moderation route reduce abuse but
  do not eliminate it. Reports are still user submissions, not a Sony guarantee.
- A newer accepted report replaces the server result for the same version key. Moderation
  deletion requires `ADMIN_TOKEN`; without it the route returns 503.
- Results apply only to the tested Title IDs, version/edition key and report date.
