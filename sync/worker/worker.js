/* Cloudflare Worker: anonymous collection and distribution of SaveGuard Re-Region test results.
 * Uses a D1 database bound as DB. Only minimal, non-personal fields are stored.
 */
import { PS5_CATALOG } from "./catalog.js";

const TITLE_RE = /^PPSA\d{5}$/;
const DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const STATUSES = new Set(["confirmed", "incompatible"]);
const MAX_REPORTS = 50;
const MAX_BODY = 256 * 1024;
const MAX_PAGE = 500;
const DEFAULT_PAGE = 500;
const RATE_WINDOW_DEFAULT = 600;
const RATE_LIMIT_DEFAULT = 60;
const UTF8 = new TextEncoder();
const UTF8_DEC = new TextDecoder();

const COLUMNS =
  "source_title_id,target_title_id,source_platform,target_platform,tested_game_version," +
  "edition,required_dlc,status,tested_at,revision";
const ORDER =
  " ORDER BY source_title_id,target_title_id,source_platform,target_platform,tested_game_version";
// Keyset pagination: rows strictly after the five-column primary key tuple.
const AFTER_WHERE =
  " WHERE (source_title_id > ?1 OR (source_title_id = ?1 AND " +
  "(target_title_id > ?2 OR (target_title_id = ?2 AND " +
  "(source_platform > ?3 OR (source_platform = ?3 AND " +
  "(target_platform > ?4 OR (target_platform = ?4 AND tested_game_version > ?5))))))))";

const INSERT_SQL =
  "INSERT INTO compat_reports(source_title_id,target_title_id,source_platform,target_platform," +
  "tested_game_version,edition,required_dlc,status,tested_at,revision) VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9," +
  "(SELECT revision FROM sync_meta WHERE id=1)) " +
  "ON CONFLICT(source_title_id,target_title_id,source_platform,target_platform,tested_game_version) DO UPDATE SET " +
  "edition=excluded.edition,required_dlc=excluded.required_dlc,status=excluded.status,tested_at=excluded.tested_at," +
  "revision=(SELECT revision FROM sync_meta WHERE id=1)";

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

function trimAscii(value) {
  return value.replace(/^[ \t\r\n\f\v]+|[ \t\r\n\f\v]+$/g, "");
}

function hasControl(value) {
  return /[\u0000-\u001f\u007f]/.test(value);
}

function utf8Bytes(value) {
  return UTF8.encode(value).length;
}

function optionalText(value, max, name) {
  if (value === undefined || value === null) return { value: "" };
  if (typeof value !== "string") return { error: "invalid_" + name };
  const trimmed = trimAscii(value);
  if (hasControl(trimmed)) return { error: "invalid_" + name };
  if (utf8Bytes(trimmed) > max) return { error: "invalid_" + name };
  return { value: trimmed };
}

function isValidCalendarDate(value) {
  const m = DATE_RE.exec(value);
  if (!m) return false;
  const year = Number(m[1]), month = Number(m[2]), day = Number(m[3]);
  if (year < 1 || month < 1 || month > 12 || day < 1) return false;
  const leap = (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  return day <= days[month - 1];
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
  if (testedAt.value && !isValidCalendarDate(testedAt.value)) return { index, error: "invalid_tested_at" };
  // Community reports are only accepted for real PS5 releases of the same game.
  const sourceGame = PS5_CATALOG.get(source);
  const targetGame = PS5_CATALOG.get(target);
  if (sourceGame === undefined || targetGame === undefined) return { index, error: "unknown_title_id" };
  if (sourceGame !== targetGame) return { index, error: "different_game" };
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

function encodeCursor(row) {
  const bytes = UTF8.encode(JSON.stringify([
    row.source_title_id, row.target_title_id, row.source_platform,
    row.target_platform, row.tested_game_version,
  ]));
  let raw = "";
  for (const b of bytes) raw += String.fromCharCode(b);
  return btoa(raw).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function decodeCursor(value) {
  if (typeof value !== "string" || !value || value.length > 2048 || !/^[A-Za-z0-9_-]+$/.test(value)) {
    throw new Error("invalid_cursor");
  }
  let b64 = value.replace(/-/g, "+").replace(/_/g, "/");
  while (b64.length % 4) b64 += "=";
  let parsed;
  try {
    const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    parsed = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
  } catch {
    throw new Error("invalid_cursor");
  }
  if (!Array.isArray(parsed) || parsed.length !== 5 || parsed.some((x) => typeof x !== "string")) {
    throw new Error("invalid_cursor");
  }
  return parsed;
}

function parseLimit(value) {
  if (value === null || value === undefined || value === "") return DEFAULT_PAGE;
  if (!/^\d+$/.test(String(value))) return null;
  const n = Number(value);
  if (!Number.isInteger(n) || n < 1 || n > MAX_PAGE) return null;
  return n;
}

async function currentSnapshot(env, options = {}) {
  const limit = options.limit === undefined ? DEFAULT_PAGE : options.limit;
  const includeEntries = options.entries !== false;
  const keys = "source_title_id,target_title_id,source_platform,target_platform,tested_game_version";
  const source = options.deletions && includeEntries
    ? `(SELECT ${COLUMNS} FROM compat_reports UNION ALL
        SELECT ${keys},'','','deleted','',revision FROM compat_deletions d
        WHERE NOT EXISTS (SELECT 1 FROM compat_reports r WHERE
          r.source_title_id=d.source_title_id AND r.target_title_id=d.target_title_id AND
          r.source_platform=d.source_platform AND r.target_platform=d.target_platform AND
          r.tested_game_version=d.tested_game_version))`
    : "compat_reports";
  const statements = [
    env.DB.prepare("SELECT revision FROM sync_meta WHERE id=1"),
    env.DB.prepare("SELECT COUNT(*) AS total FROM " + source),
  ];
  let cursor = null;
  if (includeEntries) {
    if (options.cursor != null) cursor = decodeCursor(options.cursor);
    if (cursor) {
      statements.push(env.DB.prepare(
        "SELECT " + COLUMNS + " FROM " + source + AFTER_WHERE + ORDER + " LIMIT ?6"
      ).bind(cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], limit + 1));
    } else {
      statements.push(env.DB.prepare(
        "SELECT " + COLUMNS + " FROM " + source + ORDER + " LIMIT ?1"
      ).bind(limit + 1));
    }
  }
  const results = await env.DB.batch(statements);
  const revision = Number(results[0].results && results[0].results[0] && results[0].results[0].revision) || 0;
  const total = Number(results[1].results && results[1].results[0] && results[1].results[0].total) || 0;
  if (!includeEntries) return { revision, total, entries: [], next_cursor: null };
  const rawRows = (results[2].results) || [];
  const hasMore = rawRows.length > limit;
  const pageRows = hasMore ? rawRows.slice(0, limit) : rawRows;
  const entries = pageRows.map(rowToEntry);
  const nextCursor = hasMore && entries.length ? encodeCursor(entries[entries.length - 1]) : null;
  return { revision, total, entries, next_cursor: nextCursor };
}

async function rateLimit(env, request) {
  const limit = Number(env.RATE_LIMIT || RATE_LIMIT_DEFAULT);
  const windowSec = Number(env.RATE_WINDOW_SEC || RATE_WINDOW_DEFAULT);
  const ip = request.headers.get("cf-connecting-ip") || "local";
  const digest = await crypto.subtle.digest(
    "SHA-256", UTF8.encode((env.RATE_SALT || "saveguard-sync-v1") + ":" + ip + ":" + windowSec)
  );
  const bucket = Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, "0")).join("");
  const now = Math.floor(Date.now() / 1000);
  const windowStart = now - (now % Math.max(1, windowSec));
  const results = await env.DB.batch([env.DB.prepare(
    "INSERT INTO sync_rate(bucket,window_start,count) VALUES(?1,?2,1) " +
    "ON CONFLICT(bucket) DO UPDATE SET window_start=excluded.window_start," +
    "count=CASE WHEN sync_rate.window_start=excluded.window_start THEN sync_rate.count+1 ELSE 1 END " +
    "RETURNING count"
  ).bind(bucket, windowStart)]);
  const count = Number(results[0].results && results[0].results[0] && results[0].results[0].count) || 0;
  return {
    ok: count <= limit,
    retryAfter: Math.max(1, windowStart + Math.max(1, windowSec) - now),
  };
}

async function readLimitedBody(request) {
  const declared = request.headers.get("content-length");
  if (declared !== null) {
    if (!/^\d+$/.test(declared) || Number(declared) > MAX_BODY) return { error: "request_too_large" };
  }
  const bytes = new Uint8Array(await request.arrayBuffer());
  if (bytes.byteLength > MAX_BODY) return { error: "request_too_large" };
  return { text: UTF8_DEC.decode(bytes) };
}

async function handleSync(request, env, url) {
  if (request.method !== "POST") return json({ ok: false, error: "method_not_allowed" }, 405);
  let limited;
  try { limited = await rateLimit(env, request); }
  catch { return json({ ok: false, error: "rate_limit_unavailable" }, 503); }
  if (!limited.ok) {
    return new Response(JSON.stringify({ ok: false, error: "rate_limited", retry_after: limited.retryAfter }), {
      status: 429,
      headers: {
        "content-type": "application/json; charset=utf-8",
        "cache-control": "no-store",
        "retry-after": String(limited.retryAfter),
      },
    });
  }
  const bodyRes = await readLimitedBody(request);
  if (bodyRes.error) return json({ ok: false, error: bodyRes.error }, 413);
  let body;
  try { body = JSON.parse(bodyRes.text || "{}"); } catch { return json({ ok: false, error: "invalid_json" }, 400); }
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
  const light = url.searchParams.get("light") === "1";
  const snapshotOptions = { entries: !light, deletions: body.deletions === true };

  if (!accepted.length) {
    const snap = await currentSnapshot(env, snapshotOptions);
    return json({
      ok: true, accepted: [], rejected, revision: snap.revision,
      total: snap.total, entries: snap.entries, next_cursor: snap.next_cursor,
      ...(light ? { light: true } : {}),
    });
  }

  const statements = [env.DB.prepare("UPDATE sync_meta SET revision = revision + 1 WHERE id = 1 RETURNING revision")];
  for (const r of accepted) {
    statements.push(env.DB.prepare(INSERT_SQL).bind(
      r.source_title_id, r.target_title_id, r.source_platform, r.target_platform,
      r.tested_game_version, r.edition, r.required_dlc, r.status, r.tested_at
    ));
  }
  const results = await env.DB.batch(statements);
  const revision = Number(results[0].results && results[0].results[0] && results[0].results[0].revision) || 0;
  const snap = await currentSnapshot(env, snapshotOptions);
  return json({
    ok: true,
    accepted: accepted.map((r) => ({ ...r, revision })),
    rejected,
    revision: snap.revision,
    total: snap.total,
    entries: snap.entries,
    next_cursor: snap.next_cursor,
    ...(light ? { light: true } : {}),
  });
}

async function handleModerate(request, env) {
  if (request.method !== "POST") return json({ ok: false, error: "method_not_allowed" }, 405);
  const token = env.ADMIN_TOKEN;
  if (!token) return json({ ok: false, error: "moderation_disabled" }, 503);
  const auth = request.headers.get("authorization") || "";
  if (auth !== "Bearer " + token) return json({ ok: false, error: "unauthorized" }, 401);
  const bodyRes = await readLimitedBody(request);
  if (bodyRes.error) return json({ ok: false, error: bodyRes.error }, 413);
  let body;
  try { body = JSON.parse(bodyRes.text || "{}"); } catch { return json({ ok: false, error: "invalid_json" }, 400); }
  if (!body || typeof body !== "object" || Array.isArray(body) || body.action !== "delete") {
    return json({ ok: false, error: "invalid_moderation_request" }, 400);
  }
  const key = [
    typeof body.source_title_id === "string" ? body.source_title_id : "",
    typeof body.target_title_id === "string" ? body.target_title_id : "",
    typeof body.source_platform === "string" ? body.source_platform : "PS5",
    typeof body.target_platform === "string" ? body.target_platform : "PS5",
  ];
  if (!TITLE_RE.test(key[0]) || !TITLE_RE.test(key[1]) || key[2] !== "PS5" || key[3] !== "PS5") {
    return json({ ok: false, error: "invalid_title_id" }, 400);
  }
  const version = optionalText(body.tested_game_version, 63, "tested_game_version");
  if (version.error) return json({ ok: false, error: version.error }, 400);
  const where = " WHERE source_title_id=?1 AND target_title_id=?2 AND source_platform=?3 AND target_platform=?4 AND tested_game_version=?5";
  const bind = sql => env.DB.prepare(sql).bind(...key, version.value);
  // D1 batches are transactional: a competing delete cannot pass the same check.
  const results = await env.DB.batch([
    bind("UPDATE sync_meta SET revision=revision+1 WHERE id=1 AND EXISTS (SELECT 1 FROM compat_reports" + where + ") RETURNING revision"),
    bind("INSERT OR REPLACE INTO compat_deletions SELECT source_title_id,target_title_id,source_platform,target_platform,tested_game_version," +
         "(SELECT revision FROM sync_meta WHERE id=1) FROM compat_reports" + where),
    bind("DELETE FROM compat_reports" + where),
  ]);
  if (!results[0].results?.length) return json({ ok: false, error: "not_found" }, 404);
  const revision = Number(results[0].results && results[0].results[0] && results[0].results[0].revision) || 0;
  return json({ ok: true, deleted: true, revision });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    try {
      if (url.pathname === "/health" && request.method === "GET") {
        return json({ ok: true, service: "saveguard-compat-sync", schema: 1 });
      }
      if (url.pathname === "/v1/compat/sync") return await handleSync(request, env, url);
      if (url.pathname === "/v1/compat/moderate") return await handleModerate(request, env);
      if ((url.pathname === "/v1/compat" || url.pathname === "/v1/compat/export") && request.method === "GET") {
        const limit = parseLimit(url.searchParams.get("limit"));
        if (limit === null) return json({ ok: false, error: "invalid_limit" }, 400);
        const cursor = url.searchParams.get("cursor");
        let snap;
        try {
          snap = await currentSnapshot(env, { limit, cursor, deletions: url.searchParams.get("deletions") === "1" });
        } catch (e) {
          if (e && e.message === "invalid_cursor") return json({ ok: false, error: "invalid_cursor" }, 400);
          throw e;
        }
        return json({
          ok: true, revision: snap.revision, total: snap.total,
          entries: snap.entries, next_cursor: snap.next_cursor,
        });
      }
      return json({ ok: false, error: "not_found" }, 404);
    } catch (e) {
      return json({ ok: false, error: "server_error" }, 500);
    }
  },
};
