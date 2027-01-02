// Regression tests for the QA fixes in SaveGuard 0.11.1 (GUI-level only, no console).
// Usage: node tools/gui_fix_regression_tests.cjs <pre.js>
const fs = require('fs'), path = require('path'), assert = require('node:assert/strict');
const pre = process.argv[2];
if (!pre) { console.error('usage: node gui_fix_regression_tests.cjs <pre.js>'); process.exit(2); }
const root = __dirname;
const setupSrc = fs.readFileSync(path.join(root, 'gui_audit_tests.cjs'), 'utf8').split("\ntest('")[0]
  .replace("require('./gui_audit_check.cjs')", "require(" + JSON.stringify(path.join(root, 'gui_audit_check.cjs')) + ")");
const { makeWorld, baseWorldData, deferred } = new Function('require', setupSrc + '\nreturn { makeWorld, baseWorldData, deferred };')(require);
const tests = [];
const test = (name, fn) => tests.push({ name, fn });
let passed = 0, failed = 0;
const file = '/data/PS5SaveGuard/saveguard-last-port.json';
async function pump(app, env, n = 4) {
  for (let i = 0; i < n; i++) { env.tick(); await app.flush(40); await app.settle(); }
}
function hookNet(env, w, handler) {
  let next = 1; const snaps = new Map();
  const net = env.sandbox.__ps5ReactNative.network;
  w.netRequests = [];
  net.request = (url, opts = {}) => {
    const id = next++;
    const body = opts.body ? JSON.parse(opts.body) : null;
    w.netRequests.push({ url: String(url), method: opts.method, body });
    const res = handler(String(url), opts, body);
    const text = res.body;
    snaps.set(id, { id, state: 'completed', status: res.status || 200, body: text, total: text.length, received: text.length, written: text.length, bytesPerSecond: 1, connections: 1, retries: 0, bufferedBytes: 0 });
    return id;
  };
  net.poll = () => [...snaps.values()];
  net.cancel = () => {};
}
function report(i, version, status = 'confirmed') {
  return { source_title_id: 'PPSA02101', target_title_id: 'PPSA02100', source_platform: 'PS5', target_platform: 'PS5', tested_game_version: version, edition: '', required_dlc: '', status, tested_at: '2027-01-01' };
}

test('SG-011 corrupt pending file is shown, preserved and recoverable', async () => {
  const { app, env } = await makeWorld({ files: { [file]: '{broken' } });
  await pump(app, env, 2);
  let t = app.last().text;
  assert(t.includes('Portierungsdatei beschädigt'), 'visible corruption warning: ' + t.slice(-500));
  assert(app.byKey('portRetryDisk') && app.byKey('portRecoverDisk'), 'retry and recovery actions');
  assert.strictEqual(env.files.get(file), '{broken', 'corrupt file preserved');
  await app.pressKey('portRetryDisk'); await app.settle();
  assert.strictEqual(env.files.get(file), '{broken', 'retry does not delete');
  assert(app.last().text.includes('Portierungsdatei beschädigt'));
  await app.pressKey('portRecoverDisk'); await app.settle();
  assert(!env.files.has(file), 'original filename cleared only after backup');
  const backups = [...env.files.keys()].filter((k) => k.startsWith(file + '.corrupt-'));
  assert.strictEqual(backups.length, 1, 'corrupt file backed up');
  assert.strictEqual(env.files.get(backups[0]), '{broken', 'backup content identical');
  assert(!app.byKey('portRecoverDisk'), 'recovery banner gone');
});

test('SG-006 timeout persists an uncertain port intent and asks after restart', async () => {
  const d = baseWorldData();
  d.games = [
    { ...d.games[0], title_id: 'INST1', concept_id: 101, db_game_key: 'k1', name: 'Inst Game', installed: true, has_save: true, db_region: 'EU', users: [{ user_id: 'u1' }], launches: 4 },
    { ...d.games[1], title_id: 'SAVE1', concept_id: 101, db_game_key: 'k1', name: 'Save Game', installed: false, has_save: true, db_region: 'US', users: [{ user_id: 'u1', last_backup_id: 'backup_000003' }] }
  ];
  const setup = (e, w) => {
    w.custom.get_game_variants = async () => ({ variants: [{ title_id: 'INST1', name: 'Inst Game', region: 'EU', platform: 'PS5' }] });
    w.custom.check_reregion = async () => ({ status: 'confirmed', transfer_supported: true, native_transfer: { supported: true } });
    w.custom.native_reregion_backup = async () => { const err = new Error('timeout'); err.code = 'TIMEOUT'; throw err; };
  };
  const x = await makeWorld({ games: d.games, savesBackedUp: true, setup });
  await x.app.pressKey('navTab3'); await pump(x.app, x.env, 3);
  x.app.byKey('reCard_INST1').props.onPress(); await x.app.settle();
  x.app.buttons().find((b) => (b.props.focusKey || '').startsWith('rePort_')).props.onPress(); await pump(x.app, x.env, 2);
  await x.app.pressKey('portOverwrite'); await x.app.pressKey('portRun'); await pump(x.app, x.env, 3);
  assert(x.app.last().text.includes('Ergebnis unbekannt'), 'unknown result shown');
  const saved = JSON.parse(x.env.files.get(file));
  assert.strictEqual(saved.pending, true, 'intent pending');
  assert.strictEqual(saved.uncertain, true, 'intent flagged uncertain');
  assert.strictEqual(saved.backup_id, 'backup_000003');
  assert.strictEqual(saved.target_title_id, 'INST1');
  const restart = await makeWorld({ games: d.games.map((g) => g.title_id === 'INST1' ? { ...g, launches: 5 } : g), savesBackedUp: true, files: { [file]: x.env.files.get(file) } });
  await pump(restart.app, restart.env, 2);
  const t = restart.app.last().text;
  assert(t.includes('Ergebnis unbekannt') && t.includes('Save in andere Version portieren'), 'uncertain question appears after restart: ' + t.slice(-500));
  assert(restart.app.byKey('portConfirmUntested') && restart.app.byKey('portConfirmOk') && restart.app.byKey('portConfirmBad'), 'safe answer options shown after launch');
  assert.strictEqual(restart.w.calls.filter((c) => c.method === 'set_save_compatibility').length, 0, 'no automatic report');
});

for (const mode of ['fresh','error','absent',null,0,3,'5']) test(`SG-007/018 post-transfer counter: ${mode}`, async () => {
  const d = baseWorldData();
  d.games = [
    { ...d.games[0], title_id: 'INST1', concept_id: 101, db_game_key: 'k1', name: 'Inst Game', installed: true, has_save: true, db_region: 'EU', users: [{ user_id: 'u1' }], launches: 4 },
    { ...d.games[1], title_id: 'SAVE1', concept_id: 101, db_game_key: 'k1', name: 'Save Game', installed: false, has_save: true, db_region: 'US', users: [{ user_id: 'u1', last_backup_id: 'backup_000003' }] }
  ];
  const { app, w, env } = await makeWorld({ games: d.games, savesBackedUp: true });
  w.custom.get_game_variants = async () => ({ variants: [{ title_id: 'INST1', name: 'Inst Game', region: 'EU', platform: 'PS5' }] });
  w.custom.check_reregion = async () => ({ status: 'confirmed', transfer_supported: true, native_transfer: { supported: true } });
  const nativeDef = deferred();
  w.custom.native_reregion_backup = async () => nativeDef.promise;
  await app.pressKey('navTab3'); await pump(app, env, 3);
  app.byKey('reCard_INST1').props.onPress(); await app.settle();
  app.buttons().find((b) => (b.props.focusKey || '').startsWith('rePort_')).props.onPress(); await pump(app, env, 2);
  await app.pressKey('portOverwrite'); await app.pressKey('portRun'); await pump(app, env, 1);
  w.games.find((g) => g.title_id === 'INST1').launches = 5; // launch while the native call is pending
  if (mode !== 'fresh') w.custom.get_games = async () => {
    if (mode === 'error') throw Error('offline');
    return { games: mode === 'absent' ? [] : [{title_id:'INST1', launches:mode}] };
  };
  nativeDef.resolve({ ok: true, slots_installed: 2, slots_total: 2, mirrors_skipped: 0, target_overwritten: false, snapshot_dir: '/data/snap/port-fresh' });
  await pump(app, env, 3);
  const saved = JSON.parse(env.files.get(file));
  assert.strictEqual(saved.launches, mode === 'fresh' ? 5 : null);
  const same = await makeWorld({ games: d.games.map((g) => g.title_id === 'INST1' ? { ...g, launches: 5 } : g), savesBackedUp: true, files: { [file]: env.files.get(file) } });
  await pump(same.app, same.env, 2);
  assert(!same.app.byKey('portConfirmOk') && !same.app.byKey('portConfirmBad'), 'launch during porting does not unlock answers');
  assert(same.app.byKey('portConfirmUntested'), 'neutral option remains');
  assert.strictEqual(JSON.parse(same.env.files.get(file)).launches, 5);
  const newer = await makeWorld({ games: d.games.map((g) => g.title_id === 'INST1' ? { ...g, launches: 6 } : g), savesBackedUp: true, files: { [file]: same.env.files.get(file) } });
  await pump(newer.app, newer.env, 2);
  assert(newer.app.byKey('portConfirmOk') && newer.app.byKey('portConfirmBad'), 'launch after completion unlocks answers');
});

test('SG-002 rejected head batch does not starve valid tail reports', async () => {
  const base = baseWorldData();
  const pending = Array.from({ length: 52 }, (_, i) => ({
    id: i + 1,
    key: i < 50 ? 'BAD-' + i : 'GOOD-' + i,
    report: report(i, i < 50 ? 'BAD-' + i : 'GOOD-' + i),
  }));
  const exportAfter = [];
  let appliedAccepted = 0;
  const requests = [];
  const { app, env, w } = await makeWorld({
    config: { ...base.config, compat_sync_url: 'https://sync.test' }, methods: base.methods,
    setup(e, world) {
      hookNet(e, world, (url, opts, body) => {
        if (!url.endsWith('/v1/compat/sync')) return { body: JSON.stringify({ ok: false, error: 'not_found' }), status: 404 };
        const reps = body.reports || [];
        requests.push(reps.map((r) => r.tested_game_version));
        const accepted = reps.filter((r) => !String(r.tested_game_version).startsWith('BAD-')).map((r) => ({ ...r, revision: 3 }));
        const rejected = reps.map((r, i) => ({ index: i, reason: 'invalid' })).filter((x) => String(reps[x.index].tested_game_version).startsWith('BAD-'));
        return { body: JSON.stringify({ ok: true, revision: 3, accepted, rejected, entries: [], next_cursor: null }) };
      });
      world.custom.export_save_compatibility_sync = async (p = {}) => {
        const after = Number(p.after_id) || 0;
        exportAfter.push(after);
        const rows = pending.filter((row) => row.id > after).sort((a, b) => a.id - b.id).slice(0, 50);
        return { available: true, pending: pending.length, last_id: rows.length ? rows[rows.length - 1].id : after, reports: rows.map((r) => r.report) };
      };
      world.custom.apply_save_compatibility_sync = async (p) => {
        appliedAccepted += (p.accepted || []).length;
        const keys = new Set(p.accepted.map((a) => a.tested_game_version));
        for (let i = pending.length - 1; i >= 0; i--) if (keys.has(pending[i].key)) pending.splice(i, 1);
        return { ok: true, accepted: (p.accepted || []).length, pending: pending.length };
      };
    }
  });
  await pump(app, env, 4);
  assert.deepStrictEqual(exportAfter, [0, 50], 'both export pages requested with cursor');
  assert.strictEqual(requests.length, 2, 'two posting pages');
  assert.strictEqual(requests[0].length, 50); assert.strictEqual(requests[1].length, 2);
  assert.strictEqual(appliedAccepted, 2, 'valid tail accepted');
  assert.strictEqual(pending.length, 50, 'rejected rows stay pending');
  assert(app.last().text.includes('Sync: 50 fehlgeschlagen'), 'rejected reports visible: ' + app.last().text.slice(-400));
});

test('SG-003 paginated remote snapshot is fully fetched and applied', async () => {
  const base = baseWorldData();
  const seen = [];
  const pages = [];
  const { app, env, w } = await makeWorld({
    config: { ...base.config, compat_sync_url: 'https://sync.test' }, methods: base.methods,
    setup(e, world) {
      hookNet(e, world, (url, opts, body) => {
        if (url.endsWith('/v1/compat/sync')) {
          const accepted = (body.reports || []).map((r) => ({ ...r, revision: 5 }));
          return { body: JSON.stringify({ ok: true, revision: 5, accepted, rejected: [], entries: [{ source_title_id: 'PPSA02101', target_title_id: 'PPSA02100', source_platform: 'PS5', target_platform: 'PS5', tested_game_version: '', edition: '', required_dlc: '', status: 'confirmed', tested_at: '2027-01-01', revision: 5 }], next_cursor: 'c2' }) };
        }
        if (url.includes('/v1/compat?limit=250&cursor=c2')) {
          return { body: JSON.stringify({ ok: true, revision: 5, total: 2, entries: [{ source_title_id: 'PPSA01717', target_title_id: 'PPSA01716', source_platform: 'PS5', target_platform: 'PS5', tested_game_version: '', edition: '', required_dlc: '', status: 'confirmed', tested_at: '2027-01-01', revision: 5 }], next_cursor: null }) };
        }
        return { body: JSON.stringify({ ok: false, error: 'not_found' }), status: 404 };
      });
      world.custom.export_save_compatibility_sync = async () => ({ available: true, pending: 1, last_id: 1, reports: [report(1, '')] });
      world.custom.apply_save_compatibility_sync = async (p) => { seen.push({ accepted: (p.accepted || []).length, entries: (p.entries || []).length }); pages.push(p); return { ok: true }; };
    }
  });
  await pump(app, env, 4);
  assert.strictEqual(seen.length, 2, 'POST page and GET continuation applied');
  assert.deepStrictEqual(seen[0], { accepted: 1, entries: 1 });
  assert.deepStrictEqual(seen[1], { accepted: 0, entries: 1 });
  assert(w.netRequests.some((r) => r.method === 'GET' && r.url.includes('cursor=c2')), 'GET continuation requested');
});

for (const count of [0,50,100]) test(`SG-024/025 bounded sync for ${count} reports`, async () => {
  const posts = [];
  let gets = 0;
  const x = await makeWorld({config:{...baseWorldData().config,compat_sync_url:'https://sync.test'},setup(e,w) {
    hookNet(e,w,(url,opts,body) => {
      if (url.endsWith('/sync')) posts.push(body.reports.length);
      else if (++gets > 3) throw Error('adapter guard');
      return {body:JSON.stringify({ok:true,revision:1,entries:[],accepted:[],next_cursor:gets%2?'B':'A'})};
    });
    w.custom.export_save_compatibility_sync = async ({after_id=0}={}) => ({
      reports:Array.from({length:Math.min(50,count-after_id)},(_,i)=>report(i,'v'+i)),last_id:after_id+50
    });
    w.custom.apply_save_compatibility_sync = async () => ({ok:true});
  }});
  await pump(x.app,x.env,12);
  assert.deepEqual(posts,count===0?[0]:Array(count/50).fill(50));
  assert.equal(gets,2);
  assert(x.app.last().text.includes('Sync: Fehlgeschlagen'));
});

(async () => {
  for (const t of tests) {
    try { await t.fn(); console.log('PASS ' + t.name); passed++; }
    catch (e) { console.log('FAIL ' + t.name + ': ' + (e && e.stack || e)); failed++; }
  }
  console.log(`RESULT ${passed} passed, ${failed} failed`);
  process.exit(failed ? 1 : 0);
})();
