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
- With a partial server rejection the client applies acknowledged reports and
  community changes. Rejected reports remain pending. A full batch continues
  only if the agent cleared at least one report and there are more to send.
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
| POST | `/v1/compat/sync` | Body `{"reports":[...]}`; validates, upserts, returns `revision`, `accepted`, `rejected` and all `entries` |
| GET | `/v1/compat` or `/v1/compat/export` | Returns `revision` and all `entries` |

Validation: PS5 Title IDs `PPSA` followed by five digits, distinct source and target, status
`confirmed` or `incompatible`, bounded version/edition/DLC strings, optional `YYYY-MM-DD`
test date. At most 50 reports per request and 256 KiB body. The dataset is capped at 5,000
entries per response.

## Deploying the Worker

Requirements: Node.js, a Cloudflare account and Wrangler 4.

```powershell
Set-Location sync\worker
npx --yes wrangler@4 login
npx --yes wrangler@4 d1 create saveguard-compat
# Copy the returned database_id into wrangler.toml (start from wrangler.toml.example).
npx --yes wrangler@4 d1 execute saveguard-compat --remote --file schema.sql
npx --yes wrangler@4 deploy
```

Wrangler prints the public `*.workers.dev` URL. Use it as the default `compat_sync_url` in
`payload/src/sg_config.c`, `saveguard/config.py`, `config.example.json`, and the deployment
documentation. Rebuilding the agent and GUI is required after changing that default.

## Files

- `worker/worker.js` – Worker fetch handler and validation.
- `worker/schema.sql` – D1 tables (`compat_reports`, `sync_meta`).
- `worker/wrangler.toml.example` – configuration template.
- `worker/worker.test.mjs` – Node validation/flow tests with a D1-compatible fake;
  the Worker is also testable against a local D1 with Wrangler.

## Limits

- There is no account system on the Worker. Reports are anonymous and can be submitted by
  anyone with the endpoint; the validation and caps limit abuse but do not eliminate spam.
- There is no moderation, deletion or appeal endpoint yet. Re-testing a pair and uploading a
  newer report replaces the server result for that key.
- Results apply only to the tested Title IDs, version/edition key and report date. A community
  result is a user report, not a Sony guarantee.
