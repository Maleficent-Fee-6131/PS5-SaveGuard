/* Cloudflare Worker: anonymous collection and distribution of SaveGuard Re-Region test results.
 * Uses a D1 database bound as DB. Only minimal, non-personal fields are stored.
 */
const TITLE_RE = /^PPSA\d{5}$/;
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const STATUSES = new Set(["confirmed", "incompatible"]);
const MAX_REPORTS = 50;
const MAX_BODY = 256 * 1024;
const MAX_ENTRIES = 5000;

const INSERT_SQL =
  "INSERT INTO compat_reports(source_title_id,target_title_id,source_platform,target_platform," +
  "tested_game_version,edition,required_dlc,status,tested_at,revision) VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9," +
  "(SELECT revision FROM sync_meta WHERE id=1)) " +
  "ON CONFLICT(source_title_id,target_title_id,source_platform,target_platform,tested_game_version) DO UPDATE SET " +
  "edition=excluded.edition,required_dlc=excluded.required_dlc,status=excluded.status,tested_at=excluded.tested_at," +
  "revision=(SELECT revision FROM sync_meta WHERE id=1)";

const SELECT_SQL =
  "SELECT source_title_id,target_title_id,source_platform,target_platform,tested_game_version,edition," +
  "required_dlc,status,tested_at,revision FROM compat_reports ORDER BY source_title_id,target_title_id," +
  "source_platform,target_platform,tested_game_version LIMIT " + MAX_ENTRIES;

function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "x-content-type-options": "nosniff",
    },
  });
}

function optionalText(value, max, name) {
  if (value === undefined || value === null) return { value: "" };
  if (typeof value !== "string" || value.length > max) return { error: "invalid_" + name };
  if (/[\u0000-\u001f\u007f]/.test(value)) return { error: "invalid_" + name };
  return { value: value.trim() };
}

/** Validate and strip a report. Never accepts notes, backup IDs, limitations or free-form text. */
export function normalizeReport(raw, index = 0) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return { index, error: "report_not_object" };
  const source = raw.source_title_id;
  const target = raw.target_title_id;
  if (typeof source !== "string" || typeof target !== "string" || !TITLE_RE.test(source) || !TITLE_RE.test(target)) {
    return { index, error: "invalid_title_id" };
  }
  if (source === target) return { index, error: "same_title_id" };
  const sourcePlatform = raw.source_platform === undefined ? "PS5" : raw.source_platform;
  const targetPlatform = raw.target_platform === undefined ? "PS5" : raw.target_platform;
  if (sourcePlatform !== "PS5" || targetPlatform !== "PS5") return { index, error: "unsupported_platform" };
  if (typeof raw.status !== "string" || !STATUSES.has(raw.status)) return { index, error: "invalid_status" };
  const version = optionalText(raw.tested_game_version, 63, "tested_game_version");
  const edition = optionalText(raw.edition, 63, "edition");
  const dlc = optionalText(raw.required_dlc, 127, "required_dlc");
  const testedAt = optionalText(raw.tested_at, 10, "tested_at");
  for (const field of [version, edition, dlc, testedAt]) if (field.error) return { index, error: field.error };
  if (testedAt.value && !DATE_RE.test(testedAt.value)) return { index, error: "invalid_tested_at" };
  return {
    report: {
      source_title_id: source,
      target_title_id: target,
      source_platform: sourcePlatform,
      target_platform: targetPlatform,
      tested_game_version: version.value,
      edition: edition.value,
      required_dlc: dlc.value,
      status: raw.status,
      tested_at: testedAt.value,
    },
  };
}

function rowToEntry(row) {
  return {
    source_title_id: String(row.source_title_id),
    target_title_id: String(row.target_title_id),
    source_platform: String(row.source_platform),
    target_platform: String(row.target_platform),
    tested_game_version: String(row.tested_game_version || ""),
    edition: String(row.edition || ""),
    required_dlc: String(row.required_dlc || ""),
    status: String(row.status),
    tested_at: String(row.tested_at || ""),
    revision: Number(row.revision) || 0,
  };
}

async function currentSnapshot(env) {
  const results = await env.DB.batch([
    env.DB.prepare("SELECT revision FROM sync_meta WHERE id=1"),
    env.DB.prepare(SELECT_SQL),
  ]);
  const revision = Number(results[0].results && results[0].results[0] && results[0].results[0].revision) || 0;
  const entries = ((results[1].results) || []).map(rowToEntry);
  return { revision, entries };
}

async function handleSync(request, env) {
  if (request.method !== "POST") return json({ ok: false, error: "method_not_allowed" }, 405);
  const text = await request.text();
  if (text.length > MAX_BODY) return json({ ok: false, error: "request_too_large" }, 413);
  let body;
  try { body = JSON.parse(text || "{}"); } catch { return json({ ok: false, error: "invalid_json" }, 400); }
  if (!body || typeof body !== "object" || Array.isArray(body) || !Array.isArray(body.reports)) {
    return json({ ok: false, error: "reports_must_be_an_array" }, 400);
  }
  if (body.reports.length > MAX_REPORTS) return json({ ok: false, error: "too_many_reports" }, 400);

  const accepted = [];
  const rejected = [];
  const seen = new Map();
  for (let i = 0; i < body.reports.length; i++) {
    const normalized = normalizeReport(body.reports[i], i);
    if (normalized.error) { rejected.push({ index: i, reason: normalized.error }); continue; }
    const r = normalized.report;
    const key = [r.source_title_id, r.target_title_id, r.source_platform, r.target_platform, r.tested_game_version].join("|");
    if (seen.has(key)) {
      // Keep the last valid report for duplicate keys within one request.
      accepted[seen.get(key)] = r;
    } else {
      seen.set(key, accepted.length);
      accepted.push(r);
    }
  }

  if (!accepted.length) {
    const snap = await currentSnapshot(env);
    return json({ ok: true, accepted: [], rejected, revision: snap.revision, entries: snap.entries });
  }

  const statements = [env.DB.prepare("UPDATE sync_meta SET revision = revision + 1 WHERE id = 1 RETURNING revision")];
  for (const r of accepted) {
    statements.push(env.DB.prepare(INSERT_SQL).bind(
      r.source_title_id, r.target_title_id, r.source_platform, r.target_platform,
      r.tested_game_version, r.edition, r.required_dlc, r.status, r.tested_at
    ));
  }
  statements.push(env.DB.prepare(SELECT_SQL));
  const results = await env.DB.batch(statements);
  const revision = Number(results[0].results && results[0].results[0] && results[0].results[0].revision) || 0;
  const entries = ((results[results.length - 1].results) || []).map(rowToEntry);
  return json({
    ok: true,
    accepted: accepted.map((r) => ({ ...r, revision })),
    rejected,
    revision,
    entries,
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    try {
      if (url.pathname === "/health" && request.method === "GET") {
        return json({ ok: true, service: "saveguard-compat-sync", schema: 1 });
      }
      if (url.pathname === "/v1/compat/sync") return await handleSync(request, env);
      if ((url.pathname === "/v1/compat" || url.pathname === "/v1/compat/export") && request.method === "GET") {
        const snap = await currentSnapshot(env);
        return json({ ok: true, revision: snap.revision, entries: snap.entries });
      }
      return json({ ok: false, error: "not_found" }, 404);
    } catch (e) {
      return json({ ok: false, error: "server_error" }, 500);
    }
  },
};
