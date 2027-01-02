import assert from "node:assert/strict";
import worker, { normalizeReport } from "./worker.js";
import { openTestDb } from "./testdb.mjs";

async function call(env, method, path, body, headers = {}) {
  const init = { method, headers: { ...headers } };
  if (body !== undefined) {
    init.headers["content-type"] = "application/json";
    init.body = typeof body === "string" ? body : JSON.stringify(body);
  }
  const res = await worker.fetch(new Request("https://sync.test" + path, init), env);
  return { status: res.status, json: await res.json(), headers: res.headers };
}

const report = {
  source_title_id: "PPSA02101", target_title_id: "PPSA02100", source_platform: "PS5", target_platform: "PS5",
  tested_game_version: "", edition: "", required_dlc: "", status: "confirmed", tested_at: "2027-01-01",
  notes: "must never be stored", limitations: "private backup id", backup_id: "backup_000201",
};

// Validation
assert.equal(normalizeReport(report).report.source_title_id, "PPSA02101");
assert.equal(normalizeReport({ ...report, notes: "x", limitations: "y" }).report.notes, undefined);
assert.equal(normalizeReport({ ...report, tested_game_version: "  v1  " }).report.tested_game_version, "v1");
assert.equal(normalizeReport({ ...report, tested_at: "2024-02-29" }).error, undefined);
for (const bad of [
  { ...report, source_title_id: "CUSA00001" },
  { ...report, source_title_id: "PPSA99999", target_title_id: "PPSA99998" },
  { ...report, target_title_id: "PPSA01717" },
  { ...report, status: "unknown" },
  { ...report, tested_at: "not-a-date" },
  { ...report, tested_at: "2027-02-31" },
  { ...report, tested_at: "2027-04-31" },
  { ...report, tested_at: "2025-02-29" },
  { ...report, source_platform: "PS4" },
  { ...report, source_title_id: report.target_title_id },
  { ...report, required_dlc: "x".repeat(128) },
  { ...report, required_dlc: "ä".repeat(64) },
  { ...report, tested_game_version: "ä".repeat(32) },
  { ...report, tested_game_version: "😀".repeat(16) },
  { ...report, tested_game_version: "bad\nvalue" },
]) assert.ok(normalizeReport(bad).error, JSON.stringify(bad));
assert.equal(normalizeReport({ ...report, tested_game_version: "ä".repeat(31) }).error, undefined);
assert.equal(normalizeReport({ ...report, required_dlc: "ä".repeat(63) }).error, undefined);

// End-to-end fetch with real SQLite via the D1-compatible test wrapper
const { DB } = openTestDb();
const env = { DB };
assert.equal((await call(env, "GET", "/health")).json.ok, true);
let r = await call(env, "GET", "/v1/compat");
assert.equal(r.status, 200); assert.deepEqual(r.json.entries, []); assert.equal(r.json.revision, 0);
assert.equal(r.json.total, 0); assert.equal(r.json.next_cursor, null);
r = await call(env, "POST", "/v1/compat/sync", { reports: [report, { ...report, status: "unknown" }] });
assert.equal(r.status, 200); assert.equal(r.json.revision, 1); assert.equal(r.json.accepted.length, 1); assert.equal(r.json.rejected.length, 1);
assert.equal(r.json.entries.length, 1); assert.equal(r.json.entries[0].status, "confirmed");
assert(!JSON.stringify(r.json).includes("backup_000201"));
r = await call(env, "GET", "/v1/compat/export");
assert.equal(r.json.entries[0].revision, 1);
r = await call(env, "POST", "/v1/compat/sync", { reports: [{ ...report, status: "incompatible" }] });
assert.equal(r.json.revision, 2); assert.equal(r.json.entries.length, 1); assert.equal(r.json.entries[0].status, "incompatible");
assert.equal(r.json.entries[0].revision, 2);
r = await call(env, "POST", "/v1/compat/sync", { reports: [report, { ...report, tested_game_version: "1.2", status: "confirmed" }] });
assert.equal(r.json.entries.length, 2); assert.equal(r.json.revision, 3);
r = await call(env, "GET", "/v1/compat");
assert.equal(r.json.entries.length, 2);
// Unknown/invalid pair is rejected now; a valid second pair is accepted.
r = await call(env, "POST", "/v1/compat/sync", {
  reports: [{ ...report, target_title_id: "PPSA99999" }, { ...report, source_title_id: "PPSA01717", target_title_id: "PPSA01716" }],
});
assert.equal(r.json.accepted.length, 1);
assert.equal(r.json.rejected.length, 1);
assert.equal(r.json.entries.length, 3);
assert.equal(r.json.entries.filter((e) => e.source_title_id === "PPSA01717").length, 1);
// Duplicate keys within a batch keep the last valid report.
r = await call(env, "POST", "/v1/compat/sync", {
  reports: [{ ...report, tested_at: "2027-02-31" }, { ...report }],
});
assert.equal(r.json.accepted.length, 1);
assert.equal(r.json.rejected.length, 1);
assert.equal(r.json.rejected[0].reason, "invalid_tested_at");
r = await call(env, "POST", "/v1/compat/sync", "{bad json");
assert.equal(r.status, 400);
r = await call(env, "POST", "/v1/compat/sync", { reports: [] });
assert.equal(r.json.accepted.length, 0);
r = await call(env, "POST", "/v1/compat/sync", { reports: new Array(51).fill(report) });
assert.equal(r.status, 400);

// Light sync response plus paginated GET
const beforeLight = (await call(env, "GET", "/v1/compat")).json;
r = await call(env, "POST", "/v1/compat/sync?light=1", { reports: [{ ...report, status: "incompatible" }] });
assert.equal(r.status, 200); assert.equal(r.json.light, true); assert.deepEqual(r.json.entries, []);
const wanted = new Map(beforeLight.entries.map((e) => [[e.source_title_id, e.target_title_id, e.source_platform, e.target_platform, e.tested_game_version].join("|"), e]));
wanted.set([report.source_title_id, report.target_title_id, "PS5", "PS5", ""].join("|"), { ...report });
const seen = [];
let cursor = "";
for (let guard = 0; guard < 20; guard++) {
  const page = await call(env, "GET", "/v1/compat?limit=1" + (cursor ? "&cursor=" + encodeURIComponent(cursor) : ""));
  assert.equal(page.status, 200);
  assert.equal(page.json.total, 3);
  seen.push(...page.json.entries);
  cursor = page.json.next_cursor;
  if (!cursor) break;
}
assert.equal(seen.length, 3);
assert.equal(new Set(seen.map((e) => [e.source_title_id, e.target_title_id, e.tested_game_version].join("|"))).size, 3);
assert.equal((await call(env, "GET", "/v1/compat?limit=0")).status, 400);
assert.equal((await call(env, "GET", "/v1/compat?cursor=bad!")).status, 400);

// Body size is measured in real UTF-8 bytes, not JS UTF-16 code units.
r = await call(env, "POST", "/v1/compat/sync", { reports: [report], pad: "a".repeat(270000) });
assert.equal(r.status, 413);
r = await call(env, "POST", "/v1/compat/sync", { reports: [report], pad: "😀".repeat(70000) });
assert.equal(r.status, 413);
r = await call(env, "POST", "/v1/compat/sync", { reports: [report], pad: "a".repeat(200000) });
assert.equal(r.status, 200);

// Moderation and rate limiting
const { DB: DB2 } = openTestDb();
const env2 = { DB: DB2, ADMIN_TOKEN: "secret-test-token", RATE_LIMIT: 2 };
assert.equal((await call(env2, "POST", "/v1/compat/sync", { reports: [report] })).status, 200);
assert.equal((await call(env2, "POST", "/v1/compat/moderate", { action: "delete" })).status, 401);
r = await call(env2, "POST", "/v1/compat/moderate", {
  action: "delete", source_title_id: report.source_title_id, target_title_id: report.target_title_id,
}, { authorization: "Bearer secret-test-token" });
assert.equal(r.status, 200); assert.equal(r.json.deleted, true); assert.equal(r.json.revision, 2);
assert.equal((await call(env2, "GET", "/v1/compat")).json.entries.length, 0);
assert.equal((await call(env2, "POST", "/v1/compat/moderate", {
  action: "delete", source_title_id: report.source_title_id, target_title_id: report.target_title_id,
}, { authorization: "Bearer secret-test-token" })).status, 404);
assert.equal((await call({ DB: DB2 }, "POST", "/v1/compat/moderate", { action: "delete" })).status, 503);
assert.equal((await call(env2, "POST", "/v1/compat/sync", { reports: [report] })).status, 200);
assert.equal((await call(env2, "POST", "/v1/compat/sync", { reports: [report] })).status, 429);
console.log("worker tests passed");
