// Optional Node 22.13+ check of the actual Worker SQL, with no external requests.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import worker from "./worker.js";

const db = new DatabaseSync(":memory:");
db.exec(readFileSync(new URL("./schema.sql", import.meta.url), "utf8"));
const DB = {
  prepare(sql) {
    const stmt = db.prepare(sql);
    return {
      bind(...values) {
        this.params = Object.fromEntries(values.map((value, i) => ["?" + (i + 1), value]));
        return this;
      },
      execute() { return { results: stmt.all(this.params || {}) }; },
    };
  },
  batch(statements) {
    db.exec("BEGIN IMMEDIATE");
    try {
      const results = statements.map(s => s.execute());
      db.exec("COMMIT");
      return results;
    } catch (error) {
      db.exec("ROLLBACK");
      throw error;
    }
  },
};

async function sync(reports, status = 200) {
  const response = await worker.fetch(new Request("https://local.invalid/v1/compat/sync", {
    method: "POST", body: JSON.stringify({ reports }),
  }), { DB });
  assert.equal(response.status, status);
  return response.json();
}

const rows = Array.from({ length: 50 }, (_, i) => ({
  source_title_id: "PPSA02225", target_title_id: "PPSA03210",
  status: "confirmed", tested_game_version: String(i), notes: "private",
}));
try {
  const first = await sync(rows);
  assert.equal(first.accepted.length, 50);
  assert(first.entries.every(e => e.revision === 1 && !("notes" in e)));
  assert.deepEqual((await sync([])).entries, first.entries);
  const changed = { ...rows[0], status: "incompatible" };
  const second = await sync([changed, { ...rows[1], status: "untested" }]);
  assert.equal(second.rejected.length, 1);
  assert.equal(second.entries.length, 50);
  assert.deepEqual(second.entries.filter(e => e.revision === 2), second.accepted);
  assert.equal(second.accepted[0].status, "incompatible");
  db.exec(`CREATE TRIGGER reject_test BEFORE INSERT ON compat_reports
           WHEN NEW.tested_game_version='fail' BEGIN SELECT RAISE(ABORT,'test'); END;`);
  await sync([rows[0], { ...rows[1], tested_game_version: "fail" }], 500);
  const after = await sync([]);
  assert.equal(after.revision, 2);
  assert.deepEqual(after.entries, second.entries);
  console.log("SQLite batch, second client, partial rejection and rollback passed");
} finally {
  db.close();
}
