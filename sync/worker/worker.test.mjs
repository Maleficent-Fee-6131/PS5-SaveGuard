import assert from "node:assert/strict";
import worker, { normalizeReport } from "../worker/worker.js";

// Small D1-compatible fake for the two statements the Worker uses.
class FakeD1 {
  constructor() { this.rows = new Map(); this.revision = 0; }
  prepare(sql) {
    const self = this;
    return {
      sql, args: [],
      bind(...args) { this.args = args; return this; },
      async first() { return undefined; },
      async run() { return { success: true }; },
      async all() { return { results: [] }; },
    };
  }
  async batch(statements) {
    const out = [];
    for (const st of statements) {
      if (st.sql.startsWith("UPDATE sync_meta")) {
        this.revision += 1;
        out.push({ success: true, results: [{ revision: this.revision }] });
      } else if (st.sql.startsWith("INSERT INTO compat_reports")) {
        const [s, t, sp, tp, v, ed, dlc, status, ta] = st.args;
        this.rows.set([s, t, sp, tp, v].join("|"), {
          source_title_id: s, target_title_id: t, source_platform: sp, target_platform: tp,
          tested_game_version: v, edition: ed, required_dlc: dlc, status, tested_at: ta, revision: this.revision,
        });
        out.push({ success: true, results: [] });
      } else if (st.sql.includes("SELECT source_title_id")) {
        out.push({ success: true, results: [...this.rows.values()].sort((a, b) => JSON.stringify(a).localeCompare(JSON.stringify(b))) });
      } else if (st.sql.includes("SELECT revision FROM sync_meta")) {
        out.push({ success: true, results: [{ revision: this.revision }] });
      } else throw new Error("unexpected SQL " + st.sql);
    }
    return out;
  }
}

async function call(env, method, path, body) {
  const req = new Request("https://sync.test" + path, {
    method,
    headers: body === undefined ? {} : { "content-type": "application/json" },
    body: body === undefined ? undefined : (typeof body === "string" ? body : JSON.stringify(body)),
  });
  const res = await worker.fetch(req, env);
  return { status: res.status, json: await res.json() };
}

const report = {
  source_title_id: "PPSA02101", target_title_id: "PPSA02100", source_platform: "PS5", target_platform: "PS5",
  tested_game_version: "", edition: "", required_dlc: "", status: "confirmed", tested_at: "2027-01-01",
  notes: "must never be stored", limitations: "private backup id", backup_id: "backup_000201",
};

// Validation
assert.equal(normalizeReport(report).report.source_title_id, "PPSA02101");
assert.equal(normalizeReport({ ...report, notes: "x", limitations: "y" }).report.notes, undefined);
for (const bad of [
  { ...report, source_title_id: "CUSA00001" },
  { ...report, status: "unknown" },
  { ...report, tested_at: "not-a-date" },
  { ...report, source_platform: "PS4" },
  { ...report, source_title_id: report.target_title_id },
  { ...report, required_dlc: "x".repeat(128) },
]) assert.ok(normalizeReport(bad).error, JSON.stringify(bad));

// End-to-end fetch with D1 fake
const env = { DB: new FakeD1() };
assert.equal((await call(env, "GET", "/health")).json.ok, true);
let r = await call(env, "GET", "/v1/compat");
assert.equal(r.status, 200); assert.deepEqual(r.json.entries, []); assert.equal(r.json.revision, 0);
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
r = await call(env, "POST", "/v1/compat/sync", { reports: [{ ...report, target_title_id: "PPSA99999" }, report] });
assert.equal(r.json.entries.length, 3);
r = await call(env, "POST", "/v1/compat/sync", "{bad json");
assert.equal(r.status, 400);
r = await call(env, "POST", "/v1/compat/sync", { reports: [] });
assert.equal(r.json.accepted.length, 0); assert.equal(r.json.revision, 4);
r = await call(env, "POST", "/v1/compat/sync", { reports: new Array(51).fill(report) });
assert.equal(r.status, 400);
console.log("worker tests passed");
