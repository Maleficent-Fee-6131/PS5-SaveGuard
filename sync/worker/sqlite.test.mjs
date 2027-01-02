// Optional Node 22.13+ check of the actual Worker SQL, with no external requests.
import assert from "node:assert/strict";
import worker from "./worker.js";
import { openTestDb } from "./testdb.mjs";

const { db, DB } = openTestDb();

async function sync(reports, status = 200, query = "") {
  const response = await worker.fetch(new Request("https://local.invalid/v1/compat/sync" + query, {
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
  assert(first.entries.length === 50);
  assert(first.rejected.length === 0);
  assert(first.accepted.every((e) => e.revision === 1 && !("notes" in e)));
  assert.deepEqual((await sync([])).entries, first.entries);
  const changed = { ...rows[0], status: "incompatible" };
  const second = await sync([changed, { ...rows[1], status: "untested" }]);
  assert.equal(second.rejected.length, 1);
  assert.equal(second.entries.length, 50);
  assert.deepEqual(second.entries.filter((e) => e.revision === 2), second.accepted);
  assert.equal(second.accepted[0].status, "incompatible");
  db.exec(`CREATE TRIGGER reject_test BEFORE INSERT ON compat_reports
           WHEN NEW.tested_game_version='fail' BEGIN SELECT RAISE(ABORT,'test'); END;`);
  await sync([rows[0], { ...rows[1], tested_game_version: "fail" }], 500);
  const after = await sync([]);
  assert.equal(after.revision, 2);
  assert.deepEqual(after.entries, second.entries);

  // Pagination beyond the old 5,000-row cutoff with real SQL keyset queries.
  db.exec("DELETE FROM compat_reports");
  db.exec("UPDATE sync_meta SET revision = 7 WHERE id = 1");
  const insert = db.prepare(
    "INSERT INTO compat_reports(source_title_id,target_title_id,source_platform,target_platform," +
    "tested_game_version,edition,required_dlc,status,tested_at,revision) VALUES(?,?,?,?,?,?,?,?,?,?)"
  );
  db.exec("BEGIN");
  for (let i = 0; i < 5100; i++) {
    insert.run("PPSA02225", "PPSA03210", "PS5", "PS5",
      String(i).padStart(5, "0"), "", "", "confirmed", "2027-01-01", 7);
  }
  db.exec("COMMIT");
  const collected = [];
  let cursor = "";
  let pages = 0;
  for (;;) {
    const url = "https://local.invalid/v1/compat?limit=500" + (cursor ? "&cursor=" + encodeURIComponent(cursor) : "");
    const res = await worker.fetch(new Request(url), { DB });
    assert.equal(res.status, 200);
    const data = await res.json();
    assert.equal(data.total, 5100);
    collected.push(...data.entries);
    pages++;
    cursor = data.next_cursor;
    if (!cursor) break;
    assert.ok(pages < 20);
  }
  assert.equal(collected.length, 5100);
  assert.equal(new Set(collected.map((e) => e.tested_game_version)).size, 5100);
  assert.equal(collected[0].tested_game_version, "00000");
  assert.equal(collected[collected.length - 1].tested_game_version, "05099");
  // A newly appended row is reachable through the next full page walk.
  insert.run("PPSA02225", "PPSA03210", "PS5", "PS5", "zzzzzz", "", "", "confirmed", "2027-01-01", 8);
  // Walk to the final page and assert the new key is visible.
  let c2 = "";
  let sawNew = false;
  for (let p = 0; p < 20; p++) {
    const res = await worker.fetch(new Request("https://local.invalid/v1/compat?limit=500" + (c2 ? "&cursor=" + encodeURIComponent(c2) : "")), { DB });
    const data = await res.json();
    if (data.entries.some((e) => e.tested_game_version === "zzzzzz")) sawNew = true;
    c2 = data.next_cursor;
    if (!c2) break;
  }
  assert.equal(sawNew, true);
  for (const route of ["compat","compat/export"]) for (const cursor of ["","A","YQ","e30","!"]) {
    const res = await worker.fetch(new Request(`https://local.invalid/v1/${route}?cursor=${cursor}`), { DB });
    assert.equal(res.status,400);
    assert.equal((await res.json()).error,"invalid_cursor");
  }
  const key = {...rows[0],tested_game_version:"00000"};
  const remove = () => worker.fetch(new Request("https://local.invalid/v1/compat/moderate",{
    method:"POST",headers:{authorization:"Bearer test"},body:JSON.stringify({...key,action:"delete"})
  }), {DB,ADMIN_TOKEN:"test"});
  const pair = await Promise.all([remove(),remove()]);
  assert.deepEqual(pair.map(r=>r.status).sort(),[200,404]);
  const deleted = await (await worker.fetch(new Request("https://local.invalid/v1/compat?deletions=1&limit=1"),{DB})).json();
  assert.equal(deleted.revision,8);
  assert.equal(deleted.entries[0].status,"deleted");
  assert.equal(deleted.total,5101);
  assert.equal((await sync([])).total,5100);
  const split = {...DB, async batch(stmts) {
    const result = DB.batch(stmts);
    if (stmts[0].sql.startsWith("UPDATE sync_meta")) await sync([{...key,status:"incompatible"}]);
    return result;
  }};
  const snapshot = await (await worker.fetch(new Request("https://local.invalid/v1/compat/sync",{
    method:"POST",body:JSON.stringify({reports:[key],deletions:true})
  }),{DB:split})).json();
  assert.equal(snapshot.accepted[0].revision,9);
  assert.equal(snapshot.revision,10);
  assert.equal(snapshot.entries[0].revision,10);
  assert.equal(snapshot.entries[0].status,"incompatible");
  assert.equal(snapshot.total,5101);
  console.log("SQLite batch, second client, partial rejection, rollback and pagination passed");
} finally {
  db.close();
}
