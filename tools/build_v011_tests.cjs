// Offline acceptance tests for the 0.11 test build (navigation, multi-target UI,
// settings cleanup, storage details, game DB update flow, Re-Region statuses).
// Usage: node tools/build_v011_tests.cjs <A.pre.js>
const fs = require('fs'), path = require('path'), assert = require('assert');
const root = path.resolve(__dirname);
const setupSrc = fs.readFileSync(path.join(root, 'gui_audit_tests.cjs'), 'utf8').split("\ntest('")[0]
  .replace("require('./gui_audit_check.cjs')", "require(" + JSON.stringify(path.join(root, 'gui_audit_check.cjs')) + ")");
const { makeWorld, baseWorldData, deferred } = new Function('require', setupSrc + '\nreturn {makeWorld,baseWorldData,deferred};')(require);
const clone = (x) => JSON.parse(JSON.stringify(x));
const tests = [];
const test = (name, fn) => tests.push({ name, fn });
let passed = 0, failed = 0;

function gdbManifest(over = {}) {
  return {
    schema_version: 1, db_version: 'db-new', generated_at: '2027-01-02T00:00:00Z',
    database: { file: 'saveguard_gamedb.sqlite', sha256: 'a'.repeat(64), size: 1234 },
    counts: { games: 20, releases: 30, titles: 25 },
    ...over,
  };
}
function installNet(env, opts) {
  let next = 1; const snaps = new Map(); const net = env.sandbox.__ps5ReactNative.network;
  opts.downloads = opts.downloads || [];
  net.request = (url, request = {}) => {
    const id = next++;
    if (String(url).includes('gamedb_manifest.json')) {
      if (opts.manifestOffline) { snaps.set(id, { id, state: 'failed', status: 0, error: 'offline' }); return id; }
      const body = typeof opts.manifest === 'string' ? opts.manifest : JSON.stringify(opts.manifest || gdbManifest());
      snaps.set(id, { id, state: 'completed', status: opts.manifestStatus || 200, body, total: body.length, received: body.length, written: body.length, bytesPerSecond: 1, connections: 1, retries: 0, bufferedBytes: 0 });
      return id;
    }
    const body = '{}';
    snaps.set(id, { id, state: 'completed', status: 404, body, total: body.length, received: body.length, written: body.length, bytesPerSecond: 1, connections: 1, retries: 0, bufferedBytes: 0 });
    return id;
  };
  net.download = (url, dest, o = {}) => {
    const id = next++; opts.downloads.push({ url, dest, options: o });
    if (opts.downloadFail) { snaps.set(id, { id, destination: dest, state: 'failed', status: 0, error: opts.downloadFail }); return id; }
    const size = opts.fileBytes !== undefined ? opts.fileBytes : (Number(o.expectedBytes) || 0);
    env.files.set(dest, 'x'.repeat(size));
    snaps.set(id, { id, destination: dest, state: 'completed', status: 200, total: size, received: size, written: size, bytesPerSecond: 1, connections: 1, retries: 0, bufferedBytes: 0 });
    return id;
  };
  net.poll = () => [...snaps.values()];
  net.cancel = (id) => { snaps.delete(id); };
}
async function pump(env, app, n = 7) {
  for (let i = 0; i < n; i++) { env.tick(); await app.flush(25); await app.settle(); }
}
const statusNodes = (app) => app.nodes.filter((n) => (n.type === 'Text' || n.type === 'motionText') && /Kompatibilitätsstatus:/.test(n.text));
function gdbInfo(over = {}) {
  return { available: true, path: '/data/PS5SaveGuard/gamedb/games.db', db_version: 'db-old', schema_version: '1',
    generated_at: '2026-12-31T00:00:00Z', database_size_bytes: 100, source: { name: 'old', license: 'MIT' },
    counts: { games: 10, releases: 12, titles: 11 }, cover_cache: { files: 0, bytes: 0 }, ...over };
}

test('navigation: Down from every Overview top-bar tab reaches storage, Up chain is deterministic', async () => {
  const { app } = await makeWorld();
  assert(app.byKey('ovGoStorage'), 'storage jump exists on Overview');
  for (let i = 0; i < 6; i++) {
    const b = app.byKey('navTab' + i); assert(b, 'top tab ' + i);
    assert.strictEqual(b.props.nextFocusDown, 'ovGoStorage', 'Down from navTab' + i);
  }
  assert.strictEqual(app.byKey('ovGoStorage').props.nextFocusUp, 'ovRefresh', 'storage jump Up -> refresh');
  assert.strictEqual(app.byKey('ovRefresh').props.nextFocusUp, 'navTab0', 'refresh Up -> top bar');
  await app.pressKey('ovGoStorage'); await app.settle();
  assert(app.byKey('dest_usb') && app.last().text.includes('Einstellungen'), 'jump opens storage settings');
});

test('settings: Datenbank/Updates/Über first; Verbindung and motion UI removed, internals kept', async () => {
  const { app } = await makeWorld();
  await app.pressKey('navTab5'); await app.settle();
  const keys = app.buttons().map((b) => b.props.focusKey).filter(Boolean);
  assert.deepStrictEqual(keys.filter((k) => k.startsWith('rowPanel')).slice(0, 3), ['rowPanelGamedb', 'rowPanelUpdates', 'rowPanelAbout']);
  for (const k of ['connDefault', 'connAddr', 'connToken', 'connSave', 'rowReduceMotion', 'rowDest']) assert(!app.byKey(k), 'removed: ' + k);
  assert(!app.last().text.includes('Weniger Bewegung') && !app.last().text.includes('LAN-Token'), 'removed labels absent');
  assert(app.byKey('rowFallback') && app.byKey('dest_m2') && app.byKey('dest_local'), 'fallback and targets kept');
  const src = fs.readFileSync(process.argv[2], 'utf8');
  assert(src.includes('setConnection({ base, token })') && src.includes('connectionRevision.current++'), 'internal connection functions preserved');
});

test('multi-select: checkboxes persist list+primary, local exclusive, last target stays, focus kept', async () => {
  const { app, env, w } = await makeWorld();
  const focus = []; env.sg.manager.focus = (k) => { focus.push(k); return true; };
  await app.pressKey('navTab5'); await app.settle();
  assert(app.byKey('dest_usb').text.includes('[x]') && app.byKey('dest_m2').text.includes('[ ]') && app.byKey('dest_local').text.includes('[ ]'), 'initial checkboxes');
  const before = w.calls.filter((c) => c.method === 'set_config').length;
  const d = deferred();
  env.sg.manager.focused = { props: { focusKey: 'dest_m2' } };
  w.custom.set_config = async (p) => { await d.promise; Object.assign(w.config, p.patch); return { config: clone(w.config), warnings: [] }; };
  app.byKey('dest_m2').props.onPress(); await app.renderOnce();
  assert.strictEqual(w.calls.filter((c) => c.method === 'set_config').length, before + 1, 'one request on checkbox tap');
  const patch = w.calls.filter((c) => c.method === 'set_config').at(-1).params.patch;
  assert.deepStrictEqual(patch.backup_destinations, ['usb', 'm2']);
  assert.strictEqual(patch.backup_destination, 'usb');
  d.resolve(); await app.flush(50); await app.settle(); w.custom.set_config = undefined;
  assert(app.byKey('dest_usb').text.includes('[x]') && app.byKey('dest_m2').text.includes('[x]'), 'both checked after save');
  assert(focus.includes('dest_m2'), 'focus returns to clicked destination');
  // local replaces all other targets and cannot be deselected as the last one
  await app.pressKey('dest_local'); await app.flush(30); await app.settle();
  assert.deepStrictEqual(w.config.backup_destinations, ['local'], 'local exclusive');
  assert(app.byKey('dest_local').text.includes('[x]') && app.byKey('dest_usb').text.includes('[ ]') && app.byKey('dest_m2').text.includes('[ ]'), 'only local checked');
  const n = w.calls.filter((c) => c.method === 'set_config').length;
  await app.pressKey('dest_local'); await app.settle();
  assert.strictEqual(w.calls.filter((c) => c.method === 'set_config').length, n, 'last target cannot be unchecked');
  assert(app.last().text.includes('Mindestens ein Speicherziel auswählen.'));
});

test('storage details: real total/free/used/percentage per available target including local', async () => {
  const { app } = await makeWorld();
  await app.pressKey('navTab5'); await app.settle();
  const t = app.last().text;
  assert(t.includes('M.2 SSD') && t.includes('Gesamt: 1,0 GB · Frei: 500,0 MB · Belegt: 500,0 MB (50 %)'), 'M.2 values/percentage: ' + t.slice(0, 900));
  assert(t.includes('Interner Speicher') && t.includes('Gesamt: 2,0 GB · Frei: 1,0 GB · Belegt: 1,0 GB (50 %)'), 'internal values/percentage');
  assert(t.includes('Lokales Repository') && t.includes('Gesamt: 1,0 GB · Frei: 800,0 MB · Belegt: 200,0 MB (20 %)'), 'local values/percentage');
  assert(t.includes('USB: Nicht angeschlossen') && !/USB:\s*0/.test(t), 'unavailable target has no invented zero values');
});

test('storage details: missing filesystem sizes show Unbekannt, storage error shows unavailable only', async () => {
  const d = baseWorldData();
  d.storage.destinations.m2 = { available: true, writable: true, total_bytes: 0, free_bytes: 0, mount: '/mnt/m2' };
  const x = await makeWorld({ storage: d.storage });
  const m2card = x.app.byKey('storage_m2');
  assert(m2card && m2card.text.includes('Unbekannt') && !m2card.text.includes('Verbunden'), 'overview card unknown without sizes');
  assert(typeof m2card.props.onPress !== 'function', 'overview card has no click action');
  await x.app.pressKey('navTab5'); await x.app.settle();
  assert(x.app.last().text.includes('M.2 SSD: Unbekannt'), 'settings details unknown, not 0 GB');
  assert(!/M\.2 SSD:\s*0/.test(x.app.last().text), 'no invented zero');
  const y = await makeWorld({ setup: (_, w) => { w.custom.get_storage_info = async () => { throw new Error('storage probe failed'); }; } });
  await pump(y.env, y.app, 2);
  await y.app.pressKey('navTab5'); await y.app.settle();
  const t = y.app.last().text;
  assert(t.includes('Speicherinformationen') && t.includes('Nicht verfügbar'), 'storage error shown without fake values');
  assert(!t.includes('Gesamt: 0') && !t.includes('Frei: 0'), 'no invented zero storage values');
});

test('game DB manual update: validates manifest, downloads, installs, reloads info and Re-Region checks', async () => {
  let info = gdbInfo(), installs = 0; const net = { manifest: gdbManifest(), downloads: [] };
  const { app, env, w } = await makeWorld({ savesBackedUp: true, setup: (e, world) => {
    installNet(e, net);
    world.custom.get_gamedb_info = async () => clone(info);
    world.custom.install_gamedb_update = async () => { installs++; info = gdbInfo({ db_version: 'db-new', generated_at: '2027-01-02T00:00:00Z', database_size_bytes: 200, counts: { games: 20, releases: 30, titles: 25 } }); return clone(info); };
    world.custom.check_reregion = async () => ({ status: 'confirmed', transfer_supported: true, native_transfer: { supported: true } });
  } });
  await app.pressKey('navTab3'); await pump(env, app, 2);
  const checksBefore = w.calls.filter((c) => c.method === 'check_reregion').length;
  await app.pressKey('navTab5'); await app.settle();
  await app.pressKey('rowPanelGamedb'); await app.settle();
  const oldText = app.last().text; assert(oldText.includes('db-old') && oldText.includes('2026-12-31T00:00:00Z') && oldText.includes('Spiele: 10'), 'old info shown');
  await app.pressKey('gdbUpdate'); await pump(env, app, 4);
  assert.strictEqual(installs, 1, 'install RPC called once');
  assert.strictEqual(net.downloads.length, 1, 'one download');
  assert(net.downloads[0].url.endsWith('/gamedb/saveguard_gamedb.sqlite'), 'manifest-derived file URL: ' + net.downloads[0].url);
  assert.strictEqual(net.downloads[0].options.sha256, 'a'.repeat(64));
  assert.strictEqual(net.downloads[0].options.expectedBytes, 1234);
  const t = app.last().text;
  assert(t.includes('Datenbank aktualisiert'), 'success message');
  assert(t.includes('db-new') && t.includes('2027-01-02T00:00:00Z') && t.includes('Spiele: 20') && t.includes('Releases: 30') && t.includes('Titel: 25'), 'new version/date/count shown: ' + t.slice(-700));
  await app.pressKey('navTab3'); await pump(env, app, 3);
  const checksAfter = w.calls.filter((c) => c.method === 'check_reregion').length;
  assert(checksAfter > checksBefore, 'Re-Region checks refreshed after DB update');
});

test('game DB auto update when database is missing; no restart needed', async () => {
  let info = gdbInfo({ available: false }), installs = 0; const net = { manifest: gdbManifest(), downloads: [] };
  const { app, env, w } = await makeWorld({ savesBackedUp: true, setup: (e, world) => {
    installNet(e, net);
    world.custom.get_gamedb_info = async () => clone(info);
    world.custom.install_gamedb_update = async () => { installs++; info = gdbInfo({ db_version: 'db-new', generated_at: '2027-01-02T00:00:00Z', counts: { games: 20, releases: 30, titles: 25 } }); return clone(info); };
    world.custom.check_reregion = async () => ({ status: 'unknown', transfer_supported: true, native_transfer: { supported: true } });
  } });
  await pump(env, app, 8);
  assert.strictEqual(installs, 1, 'auto install once');
  assert.strictEqual(net.downloads.length, 1, 'auto download once');
  await app.pressKey('navTab3'); await pump(env, app, 2);
  assert(!app.last().text.includes('Datenbank nicht verfügbar'), 'database unavailable panel gone after auto update');
  assert(w.calls.some((c) => c.method === 'check_reregion'), 'Re-Region checks run after update');
  await app.pressKey('navTab5'); await app.pressKey('rowPanelGamedb'); await app.settle();
  assert(app.last().text.includes('db-new') && app.last().text.includes('Spiele: 20'), 'new info visible without restart');
});

test('game DB update: up-to-date database is not downloaded or installed', async () => {
  let installs = 0; const net = { manifest: gdbManifest({ db_version: 'db-old' }), downloads: [] };
  const { app, env } = await makeWorld({ setup: (e, world) => {
    installNet(e, net);
    world.custom.get_gamedb_info = async () => gdbInfo();
    world.custom.install_gamedb_update = async () => { installs++; return gdbInfo(); };
  } });
  await app.pressKey('navTab5'); await app.pressKey('rowPanelGamedb'); await app.settle();
  await app.pressKey('gdbUpdate'); await pump(env, app, 2);
  assert.strictEqual(installs, 0); assert.strictEqual(net.downloads.length, 0);
  assert(app.last().text.includes('Datenbank ist aktuell'));
});

test('game DB errors: offline, invalid manifest, download size mismatch preserve old DB and log details', async () => {
  async function failWorld(net, extra = {}) {
    let installs = 0;
    const x = await makeWorld({ setup: (e, world) => {
      installNet(e, net);
      world.custom.get_gamedb_info = async () => gdbInfo();
      world.custom.install_gamedb_update = async () => { installs++; return gdbInfo({ db_version: 'db-new' }); };
      if (extra.setup) extra.setup(world);
    } });
    await x.app.pressKey('navTab5'); await x.app.pressKey('rowPanelGamedb'); await x.app.settle();
    await x.app.pressKey('gdbUpdate'); await pump(x.env, x.app, 4);
    return { ...x, installs: () => installs };
  }
  let x = await failWorld({ manifestOffline: true });
  assert(x.app.last().text.includes('Keine Internetverbindung.'), 'offline message: ' + x.app.last().text.slice(-300));
  assert.strictEqual(x.installs(), 0);
  let log = x.env.files.get('/data/PS5SaveGuard/gamedb_update_error.log') || '';
  assert(log.includes('stage=manifest') && log.includes('manifest_network'), 'technical offline detail logged: ' + log);
  x = await failWorld({ manifest: { schema_version: 1, db_version: 'bad', database: { file: '../evil', sha256: 'a'.repeat(64), size: 10 } } });
  assert(x.app.last().text.includes('Ungültige Update-Quelle'), 'invalid manifest message');
  assert.strictEqual(x.installs(), 0);
  log = x.env.files.get('/data/PS5SaveGuard/gamedb_update_error.log') || '';
  assert(log.includes('stage=manifest') && log.includes('invalid_manifest'), 'invalid manifest detail logged');
  x = await failWorld({ manifest: gdbManifest(), fileBytes: 1233 });
  assert(x.app.last().text.includes('Größe der heruntergeladenen Datei stimmt nicht'), 'size mismatch message');
  assert.strictEqual(x.installs(), 0, 'invalid download not installed');
  assert(!x.env.files.has('/data/PS5SaveGuard/gamedb/games.db.new'), 'staging cleaned after mismatch');
  log = x.env.files.get('/data/PS5SaveGuard/gamedb_update_error.log') || '';
  assert(log.includes('download_size_mismatch'), 'size detail logged');
  assert(x.app.last().text.includes('db-old') || x.app.byKey('rowPanelGamedb'), 'old info panel remains usable');
});

test('game DB install errors: invalid DB / replace failure show preserved-old messages and keep old info', async () => {
  for (const [reason, expected] of [
    ['invalid_database', 'Die Datenbankdatei ist ungültig. Die bisherige Datenbank bleibt erhalten.'],
    ['install_rename_failed', 'Die Datenbank konnte nicht ersetzt werden. Die bisherige Datenbank bleibt erhalten.'],
  ]) {
    const net = { manifest: gdbManifest(), downloads: [] };
    const x = await makeWorld({ setup: (e, world) => {
      installNet(e, net);
      world.custom.get_gamedb_info = async () => gdbInfo();
      world.custom.install_gamedb_update = async () => { throw Object.assign(new Error('Game database update failed'), { code: -32603, data: { reason } }); };
    } });
    await x.app.pressKey('navTab5'); await x.app.pressKey('rowPanelGamedb'); await x.app.settle();
    await x.app.pressKey('gdbUpdate'); await pump(x.env, x.app, 4);
    const t = x.app.last().text;
    assert(t.includes(expected), reason + ' translated error: ' + t.slice(-350));
    assert(t.includes('db-old'), 'old DB info preserved: ' + t.slice(-350));
    assert(!x.env.files.has('/data/PS5SaveGuard/gamedb/games.db.new'), 'staging cleaned after failed install');
    const log = x.env.files.get('/data/PS5SaveGuard/gamedb_update_error.log') || '';
    assert(log.includes('stage=install') && log.includes('reason=' + reason), 'technical reason logged: ' + log);
  }
});

test('game DB error message is translated (English)', async () => {
  const net = { manifest: gdbManifest(), downloads: [] };
  const x = await makeWorld({ setup: (e, world) => {
    installNet(e, net);
    world.custom.get_gamedb_info = async () => gdbInfo();
    world.custom.install_gamedb_update = async () => { throw Object.assign(new Error('Game database update failed'), { code: -32603, data: { reason: 'quick_check_failed' } }); };
  } });
  await x.app.pressKey('navTab5'); await x.app.pressKey('rowLanguage'); await x.app.pressKey('opt_lang_en'); await x.app.settle();
  await x.app.pressKey('rowPanelGamedb'); await x.app.settle();
  await x.app.pressKey('gdbUpdate'); await pump(x.env, x.app, 4);
  assert(x.app.last().text.includes('The database file is invalid. The previous database is kept.'), 'English error: ' + x.app.last().text.slice(-350));
});

test('Re-Region statuses: confirmed green, unknown/untested warning with port, incompatible red, DB unavailable separate; DIRT5 untested', async () => {
  const d = baseWorldData();
  const base = d.games[0];
  d.games = [
    { ...base, title_id: 'TARGET', name: 'Target Game', installed: true, has_save: false, description: '', concept_id: 900, db_game_key: 'k900', db_region: 'US', region: 'US', users: [] },
    { ...base, title_id: 'CONF1', name: 'Confirmed Save', installed: false, has_save: true, concept_id: 900, db_game_key: 'k900', db_region: 'EU', region: 'EU', users: [{ user_id: 'u1', last_backup_id: 'backup_000003' }] },
    { ...base, title_id: 'PPSA01551', name: 'DIRT5', installed: false, has_save: true, concept_id: 900, db_game_key: 'k900', db_region: 'EU', region: 'EU', users: [{ user_id: 'u1', last_backup_id: 'backup_000003' }] },
    { ...base, title_id: 'BAD1', name: 'Blocked Save', installed: false, has_save: true, concept_id: 900, db_game_key: 'k900', db_region: 'EU', region: 'EU', users: [{ user_id: 'u1', last_backup_id: 'backup_000003' }] },
    { ...base, title_id: 'DB1', name: 'Unknown DB Save', installed: false, has_save: true, concept_id: 900, db_game_key: 'k900', db_region: 'EU', region: 'EU', users: [{ user_id: 'u1', last_backup_id: 'backup_000003' }] },
  ];
  const { app, w, env } = await makeWorld({ games: d.games, savesBackedUp: true, setup: (e, world) => {
    world.custom.check_reregion = async (p) => {
      if (p.source_title_id === 'CONF1') return { status: 'confirmed', transfer_supported: true, native_transfer: { supported: true, reason_key: 'native_reregion_available' } };
      if (p.source_title_id === 'PPSA01551') return { status: 'unknown', transfer_supported: true, reason_key: 'no_verified_compatibility_test', native_transfer: { supported: true, reason_key: 'native_reregion_available' } };
      if (p.source_title_id === 'BAD1') return { status: 'incompatible', transfer_supported: false, reason_key: 'stored_compatibility_row', native_transfer: { supported: false, reason_key: 'compatibility_incompatible' } };
      return { available: false, status: 'unknown', reason_key: 'database_unavailable', transfer_supported: false, native_transfer: { supported: false, reason_key: 'database_unavailable' } };
    };
  } });
  await app.pressKey('navTab3'); await pump(env, app, 3);
  await app.pressKey('reCard_TARGET'); await app.settle();
  const t = app.last().text;
  assert(t.includes('Unterstützt') && t.includes('Ungetestet') && t.includes('Nicht unterstützt') && t.includes('Datenbank nicht verfügbar'), 'all four statuses shown: ' + t.slice(-1200));
  const portBtns = app.buttons().filter((b) => (b.props.focusKey || '').startsWith('rePort_'));
  assert.strictEqual(portBtns.length, 2, 'port offered for confirmed and unknown/untested (including DIRT5), not for incompatible/DB unavailable');
  assert(app.buttons().some((b) => (b.props.focusKey || '').startsWith('reGdbUpdate_')), 'DB unavailable row offers DB update');
  const nodes = statusNodes(app);
  const find = (label) => nodes.find((n) => n.text.includes(label));
  assert.strictEqual(find('Unterstützt').props.style.color, '#74ECDC', 'confirmed green');
  assert.strictEqual(find('Ungetestet').props.style.color, '#FFD27A', 'untested warning/yellow');
  assert.strictEqual(find('Nicht unterstützt').props.style.color, '#FF9BA7', 'incompatible red');
  assert.strictEqual(find('Datenbank nicht verfügbar').props.style.color, '#FFD27A', 'DB unavailable warning');
});

test('Re-Region main view separates missing database and offers update', async () => {
  const { app, custom } = await makeWorld({ savesBackedUp: true, setup: (e, world) => {
    world.custom.get_gamedb_info = async () => gdbInfo({ available: false });
    world.custom.check_reregion = async () => ({ available: false, status: 'unknown', reason_key: 'database_unavailable', transfer_supported: false, native_transfer: { supported: false, reason_key: 'database_unavailable' } });
  } });
  await app.pressKey('navTab3'); await app.settle();
  assert(app.last().text.includes('Datenbank nicht verfügbar') && (app.last().text.includes('Spieledatenbank nicht verfügbar.') || app.last().text.includes('Keine Internetverbindung.')), 'DB unavailable panel with reason');
  assert(app.byKey('reGdbUpdate'), 'update button offered');
  assert(!app.last().text.includes('Nicht unterstützt'), 'missing DB never labeled unsupported');
});

test('partial backup result is shown as partial, not full success (single + batch)', async () => {
  const d = baseWorldData();
  const y = await makeWorld({ games: [d.games[0]] });
  y.w.custom.create_backup = async () => ({ operation_id: 'job_part' });
  y.w.custom.get_progress = async () => ({ operation: { operation_id: 'job_part', operation: 'backup', state: 'completed', progress_percent: 100, result: { partial: true, backups: [{ backup_id: 'backup_000099', user_id: 'u1', title_id: 'PPSA01717', partial: true, failed_targets: [{ destination: 'usb', error_code: 'E001' }] }] } } });
  await y.app.pressKey('navTab1'); await y.app.settle();
  y.app.nodes.find((n) => n.type === 'motionView' && typeof n.props.onPress === 'function' && n.text.includes('PPSA01717')).props.onPress(); await y.app.settle();
  await y.app.pressKey('gameBackup'); await y.app.flush(80); await y.app.settle();
  const mt = y.app.last().text;
  assert(mt.includes('Teilweise: Sicherung erstellt') && mt.includes('1 fehlgeschlagen'), 'single partial message: ' + mt.slice(-500));
  const singleCalls = y.w.calls.filter((c) => c.method === 'create_backup');
  assert(singleCalls.length === 1 && singleCalls[0].params.notify === undefined, 'single manual backup keeps toast enabled');
  // batch: partial must not count as successful
  const b = await makeWorld({ games: [d.games[0]] });
  b.w.custom.create_backup = async () => ({ operation_id: 'job_batch_part' });
  b.w.custom.get_progress = async () => ({ operation: { operation_id: 'job_batch_part', operation: 'backup', state: 'completed', progress_percent: 100, result: { partial: true, backups: [{ backup_id: 'backup_000098', partial: true, failed_targets: [{ destination: 'm2', error_code: 'E001' }] }] } } });
  await b.app.pressKey('navTab1'); await b.app.settle();
  await b.app.pressKey('backupAll'); await b.app.pressKey('batchSelectAll'); await b.app.flush(120); await b.app.settle();
  const bt = b.app.last().text;
  assert(bt.includes('Sicherungsbericht') && bt.includes('Fehlgeschlagen: 0') && !bt.includes('Erfolgreich: 1'), 'partial has its own category: ' + bt.slice(-700));
  assert(bt.includes('Teilweise: 1') && bt.includes('Sicherung erstellt') && bt.includes('M.2'), 'batch partial reason shown');
  const batchCalls = b.w.calls.filter((c) => c.method === 'create_backup');
  assert(batchCalls.length === 1 && batchCalls[0].params.notify === false, 'batch backup suppresses toasts');
});

test('overview: keeps all selected targets visible, reports partial failure and fallback honestly', async () => {
  const d = baseWorldData();
  const c = { ...d.config, backup_destination: 'm2', backup_destinations: ['m2', 'usb'], fallback_enabled: false, fallback_destination: 'internal' };
  const st = clone(d.storage);
  st.preferred_destination = 'm2'; st.active_destination = 'm2'; st.fallback_active = false; st.fallback_enabled = false;
  st.destinations.usb = { available: true, writable: true, total_bytes: 1000, free_bytes: 500, mount: '/mnt/usb0', reason: null };
  let x = await makeWorld({ config: c, storage: st });
  let t = x.app.last().text;
  assert(t.includes('Aktiv (M.2, USB)'), 'both targets active: ' + t.slice(0, 500));
  assert(t.includes('Nächstes Ziel:') && t.includes('M.2 SSD') && t.includes('USB'), 'next targets list: ' + t.slice(0, 600));
  assert((t.match(/Primärziel/g) || []).length >= 2, 'both storage cards marked selected');
  const stBad = clone(st); stBad.destinations.usb.available = false; stBad.destinations.usb.writable = false; stBad.destinations.usb.mount = null;
  x = await makeWorld({ config: c, storage: stBad });
  t = x.app.last().text;
  assert(t.includes('Inaktiv (USB nicht vorhanden)'), 'secondary failure visible: ' + t.slice(0, 500));
  assert(t.includes('Nächstes Ziel:') && t.includes('M.2 SSD') && t.includes('USB'), 'inactive target stays listed in next line');
  const cf = { ...c, fallback_enabled: true, fallback_destination: 'internal' };
  const stF = clone(stBad); stF.fallback_enabled = true; stF.fallback_ready = true;
  x = await makeWorld({ config: cf, storage: stF });
  t = x.app.last().text;
  assert(t.includes('Ersatzziel aktiv: Interner Speicher'), 'fallback with multiple targets visible: ' + t.slice(0, 500));
  assert(t.includes('USB'), 'failed intended target still named');
});

test('game DB: malformed info response is localized and technical detail is logged', async () => {
  const x = await makeWorld({ setup: (e, world) => {
    world.custom.get_gamedb_info = async () => { throw new SyntaxError("Expected ',' or '}' after property value in JSON at position 102"); };
  } });
  await pump(x.env, x.app, 4);
  await x.app.pressKey('navTab5'); await x.app.pressKey('rowPanelGamedb'); await x.app.settle();
  const t = x.app.last().text;
  assert(t.includes('Datenbank nicht verfügbar'), 'localized DB error: ' + t.slice(-500));
  assert(!t.includes('Expected') && !t.includes('JSON at position'), 'raw parser text not shown');
  const log = x.env.files.get('/data/PS5SaveGuard/gamedb_update_error.log') || '';
  assert(log.includes('stage=info') && log.includes("Expected ','"), 'technical detail logged: ' + log);
});

test('updates row: installed version is labeled separately from a public release', async () => {
  const { app } = await makeWorld();
  await app.pressKey('navTab5'); await app.settle();
  const version = fs.readFileSync(path.join(root, '..', 'VERSION'), 'utf8').trim();
  const row = app.byKey('rowPanelUpdates');
  assert(row, 'updates row exists');
  assert(row.text.includes('Installiert: v' + version), 'installed version label: ' + row.text);
  assert(!app.last().text.includes('auf dem neuesten Stand'), 'no ambiguous public-latest label');
});

test('Re-Region detail: rows are not focus targets; only action buttons receive focus', async () => {
  const { app, env } = await makeWorld({ savesBackedUp: true });
  await app.pressKey('navTab3'); await pump(env, app, 2);
  await app.settle();
  const card = app.buttons().find((b) => (b.props.focusKey || '').startsWith('reCard_'));
  assert(card, 'Re-Region group exists');
  await app.pressKey(card.props.focusKey); await app.settle();
  assert(!app.nodes.some((n) => String(n.props && n.props.focusKey || '').startsWith('reRow_')), 'no focusable reRow container');
  const actions = app.buttons().filter((b) => (b.props.focusKey || '').startsWith('rePort_'));
  assert(actions.length > 0, 'port buttons remain focusable');
});

test('backup detail: lists all mirrors, marks unverified copy and offers repair', async () => {
  const d = baseWorldData();
  const b = clone(d.backups[0]);
  b.mirror = { destination: 'm2', mount: '/mnt/m2', path: '/mnt/m2/PS5SaveGuard/x.zip', metadata_path: '/mnt/m2/PS5SaveGuard/x.json', crc32: '1234abcd', verified: true };
  b.extra_mirrors = [{ destination: 'usb', mount: '/mnt/usb0', path: '/mnt/usb0/PS5SaveGuard/x.zip', metadata_path: '/mnt/usb0/PS5SaveGuard/x.json', crc32: '1234abcd', verified: false, fallback_from: 'internal' }];
  b.mirror_errors = [];
  d.backups = [b];
  let repairCalls = 0;
  const x = await makeWorld({ backups: d.backups, setup: (e, world) => {
    if (world.methods && !world.methods.includes('repair_backup_mirrors')) world.methods.push('repair_backup_mirrors');
    world.custom.repair_backup_mirrors = async (p) => { repairCalls++; assert.strictEqual(p.backup_id, b.backup_id); const m = world.backups.find((z) => z.backup_id === b.backup_id); if (m.extra_mirrors) m.extra_mirrors[0].verified = true; return { backup_id: p.backup_id, ok: true, repaired_count: 1, repaired: ['usb'], already_ok: [], failed: [], warnings: [] }; };
  } });
  await x.app.pressKey('navTab2'); await x.app.settle();
  await x.app.pressKey('bk_backup_' + b.backup_id.replace('backup_', '')); await x.app.settle();
  let t = x.app.last().text;
  assert(t.includes('Spiegel:') && t.includes('M.2 SSD') && t.includes('USB') && t.includes('Ungeprüft') && t.includes('Ersatz'), 'all mirrors with fallback origin: ' + t.slice(-900));
  assert(x.app.byKey('bkRepair'), 'repair button offered for unverified mirror');
  await x.app.pressKey('bkRepair'); await x.app.flush(60); await x.app.settle();
  assert.strictEqual(repairCalls, 1, 'repair RPC called once');
  assert(!x.app.byKey('bkRepair'), 'repair button gone after successful repair');
});

test('Re-Region requires a complete backup of all saves; missing backup shows warning and blocks cards', async () => {
  const x = await makeWorld();
  await x.app.pressKey('navTab3'); await pump(x.env, x.app, 2);
  const t = x.app.last().text;
  assert(t.includes('Bitte erst alle Spielstände vollständig sichern.'), 'missing full backup warning: ' + t.slice(0, 600));
  assert(x.app.byKey('reFullBackup'), 'backup action offered in Re-Region');
  assert(!x.app.buttons().some((b) => (b.props.focusKey || '').startsWith('reCard_')), 'Re-Region cards blocked until full backup exists');
  await x.app.pressKey('reFullBackup'); await x.app.settle();
  assert(x.app.byKey('batchSelectAll') && x.app.last().text.includes('Alle Spielstände'), 'full backup dialog with all saves: ' + x.app.last().text.slice(0, 400));
});

test('Re-Region treats corrupt or unverified last backup as missing full backup', async () => {
  const d = baseWorldData();
  const games = clone(d.games);
  for (const g of games) for (const u of (g.users || [])) { u.last_backup_id = u.last_backup_id || 'backup_test'; u.last_backup_integrity = 'verified'; u.backup_count = Math.max(1, Number(u.backup_count) || 0); }
  games[0].users[1].last_backup_integrity = 'corrupt';
  const x = await makeWorld({ games });
  await x.app.pressKey('navTab3'); await pump(x.env, x.app, 2);
  assert(x.app.last().text.includes('Bitte erst alle Spielstände vollständig sichern.'), 'corrupt backup does not count as full backup');
  assert(x.app.byKey('reFullBackup'), 'backup action still offered');
});

test('Re-Region unlocks after full backup and offers port action', async () => {
  const x = await makeWorld({ savesBackedUp: true });
  await x.app.pressKey('navTab3'); await pump(x.env, x.app, 2);
  let t = x.app.last().text;
  assert(!t.includes('Bitte erst alle Spielstände vollständig sichern.'), 'no warning when every save has a verified backup');
  assert(x.app.byKey('reCard_PPSA01717'), 'Re-Region card visible after full backup');
  await x.app.pressKey('reCard_PPSA01717'); await x.app.settle();
  assert(x.app.byKey('reBack') && x.app.buttons().some((b) => (b.props.focusKey || '').startsWith('rePort_')), 'detail and port action available after full backup');
});

test('Re-Region full-backup action completes and removes the warning', async () => {
  const x = await makeWorld();
  const w = x.w; let seq = 0;
  w.custom.create_backup = async (p) => {
    seq++; const bid = 'backup_full_' + seq;
    for (const g of w.games) if (g.title_id === p.title_id) {
      g.last_backup_id = bid; g.backup_count = Math.max(1, Number(g.backup_count) || 0) + 1;
      for (const u of (g.users || [])) { u.last_backup_id = bid; u.last_backup_integrity = 'verified'; u.backup_count = Math.max(1, Number(u.backup_count) || 0) + 1; }
    }
    return { operation_id: 'job_full_' + seq };
  };
  w.custom.get_progress = async ({ operation_id }) => ({ operation: { operation_id, operation: 'backup', state: 'completed', progress_percent: 100, result: { backup_ids: ['backup_full'], partial: false, backups: [], skipped: [] } } });
  await x.app.pressKey('navTab3'); await pump(x.env, x.app, 2);
  assert(x.app.last().text.includes('Bitte erst alle Spielstände vollständig sichern.'), 'warning before backup');
  await x.app.pressKey('reFullBackup'); await x.app.settle();
  await x.app.pressKey('batchSelectAll');
  for (let i = 0; i < 10; i++) { x.env.tick(); await x.app.flush(60); await x.app.settle(); }
  await new Promise((r) => setTimeout(r, 300)); x.env.tick(); await x.app.flush(100); await x.app.settle();
  const t = x.app.last().text;
  assert(!t.includes('Bitte erst alle Spielstände vollständig sichern.'), 'warning cleared after full backup: ' + t.slice(0, 600));
  assert(x.app.byKey('reCard_PPSA01717'), 'Re-Region cards visible after full backup');
  const fullCalls = w.calls.filter((c) => c.method === 'create_backup');
  assert(fullCalls.length === 2 && fullCalls.every((c) => c.params.notify === false), 'all save-bearing games backed up silently');
});


function attachFocusHarness(app, env) {
  const m = env.sg.manager;
  m.nodes.clear(); m.keys.clear(); m.claims.clear(); m.focused = null;
  const scope = m.createScope(m.root, {});
  m.mountScope(scope);
  let seq = 0;
  for (const n of app.nodes) {
    const k = n.props && n.props.focusKey;
    if (!k || m.keys.has(k) || n.props.disabled || n.props.focusable === false) continue;
    const node = m.createNode(scope, null, { ...n.props });
    m.setRect(node, { x: (seq % 3) * 640, y: Math.floor(seq / 3) * 120, width: 600, height: 100 });
    m.register(node);
    seq++;
  }
  return { m, focus: () => m.focused && m.focused.props.focusKey };
}
function gameFixture() {
  const d = baseWorldData();
  const g0 = d.games[0];
  const mk = (id, name, installed, concept, users = [{ user_id: 'u1' }]) => ({
    ...g0, title_id: id, name, installed, has_save: true, is_game: true,
    concept_id: concept, db_game_key: 'k' + concept, db_region: 'EU', region: 'EU', users,
  });
  d.games = [
    mk('PPSA_Z', 'Zeta Game', true, 13, [{ user_id: 'u1' }]),
    mk('PPSA_A', 'Alpha Game', true, 11, [{ user_id: 'u1' }]),
    mk('PPSA_B', 'Beta Game', true, 12, [{ user_id: 'u1' }]),
    mk('PPSA_N', 'Not Installed', false, 14, [{ user_id: 'u1' }]),
  ];
  return d;
}
function reRegionFixture() {
  const d = baseWorldData();
  const g0 = d.games[0];
  const mk = (id, name, installed, concept, region, users) => ({
    ...g0, title_id: id, name, platform: 'PS5', installed, has_save: true, is_game: true,
    concept_id: concept, db_game_key: 'k' + concept, db_region: region, region, users,
  });
  d.games = [
    mk('INSTA', 'Alpha Target', true, 10, 'EU', []),
    mk('SRCA', 'Alpha Save', false, 10, 'US', [{ user_id: 'u1' }]),
    mk('INSTB', 'Zulu Target', true, 20, 'EU', []),
    mk('SRCB', 'Zulu Save', false, 20, 'US', [{ user_id: 'u1' }]),
  ];
  return d;
}

test('0.10.0 Backups latest: loading only localized wait text, no refresh, auto-load, error/empty meaningful, top-bar Down -> Suchen', async () => {
  const y = await makeWorld();
  let release; const gate = new Promise((r) => { release = r; });
  let delayed = false;
  y.w.rpcOverride = async (method) => { if (method === 'get_backups' && delayed) { await gate; return undefined; } return undefined; };
  delayed = true;
  const beforeCalls = y.w.calls.filter((c) => c.method === 'get_backups').length;
  await y.app.pressKey('navTab2');
  await y.app.flush(20);
  let t = y.app.last().text;
  assert(t.includes('Sicherungen werden geladen, bitte warten'), 'localized loading text: ' + t.slice(-400));
  assert(!/Aktualisieren/.test(t), 'no refresh action visible while loading');
  assert(!y.app.buttons().some((b) => /Aktualisieren/.test(b.text) || b.props.focusKey === 'bkLoadingRefresh'), 'no focusable refresh while loading');
  assert(!y.app.byKey('bkRestoreAll') && !y.app.byKey('bkDeleteAll'), 'list actions hidden while loading');
  release(); await y.app.flush(80); await y.app.settle();
  t = y.app.last().text;
  assert(!t.includes('Sicherungen werden geladen, bitte warten'), 'loading replaced by regular list automatically');
  assert(y.app.byKey('bk_backup_000003') && y.app.byKey('bkFilterOpen'), 'regular list and Suchen appear');
  assert.strictEqual(y.app.byKey('bkFilterOpen').text, 'Suchen', 'label is Suchen');
  assert.strictEqual(y.app.byKey('bkFilterOpen').props.nextFocusUp, 'navTab2', 'filter Up -> main navigation');
  assert(y.w.calls.filter((c) => c.method === 'get_backups').length > beforeCalls, 'backup tab entry auto-loads');
  const h = attachFocusHarness(y.app, y.env);
  for (let i = 0; i < 6; i++) {
    assert(h.m.focus('navTab' + i));
    assert.strictEqual(h.m.move('down'), true, 'Down from navTab' + i);
    assert.strictEqual(h.focus(), 'bkFilterOpen', 'Down from navTab' + i + ' -> Suchen');
  }
  const e = await makeWorld();
  e.w.custom.get_backups = async () => { throw new Error('list_failure_xyz'); };
  await e.app.pressKey('navTab2'); await e.app.flush(60); await e.app.settle();
  const et = e.app.last().text;
  assert(et.includes('Sicherungen konnten nicht geladen werden.') && et.includes('list_failure_xyz'), 'error panel visible: ' + et.slice(-500));
  assert(e.app.byKey('bkRetryList') && e.app.byKey('bkFilterOpen'), 'error keeps retry and Suchen reachable');
  const z = await makeWorld({ backups: [] });
  await z.app.pressKey('navTab2'); await z.app.flush(40); await z.app.settle();
  const zt = z.app.last().text;
  assert(zt.includes('Keine Sicherungen vorhanden.') && z.app.byKey('bkEmptyRefresh') && z.app.byKey('bkFilterOpen'), 'empty list remains actionable: ' + zt.slice(-400));
  for (const lang of Object.keys(z.env.sg.languages)) {
    const msg = z.env.sg.translate(lang, 'Sicherungen werden geladen, bitte warten');
    assert(msg && (lang === 'de' || msg !== 'Sicherungen werden geladen, bitte warten'), 'loading translation ' + lang + ': ' + msg);
  }
});

test('0.10.0 Search menus: label Suchen, only name field + Suche beenden, Circle closes without clearing, Suche beenden clears and closes', async () => {
  const d = gameFixture();
  const y = await makeWorld({ games: d.games });
  const kb = y.env.sandbox.__mockKeyboard; kb.available = true;
  const focusReq = []; y.env.sg.manager.focus = (k) => { focusReq.push(k); return true; };
  await y.app.pressKey('navTab1'); await y.app.settle();
  assert.strictEqual(y.app.byKey('gameFilterOpen').text, 'Suchen');
  assert(!y.app.last().text.includes('Suchen und filtern'), 'old label gone');
  kb.open = async () => ({ status: 'done', text: 'Beta' });
  await y.app.pressKey('gameFilterOpen'); await y.app.flush(30); await y.app.settle();
  assert(y.app.byKey('gameFilterQ') && y.app.byKey('gameFEnd'), 'search field and Suche beenden present');
  assert(!y.app.byKey('gameFS_name') && !y.app.byKey('gameFReset'), 'no extra sort/reset controls in search panel');
  assert(focusReq.includes('gameFilterQ'), 'opening search focuses the name field');
  await y.app.pressKey('gameFilterQ'); await y.app.flush(30); await y.app.settle();
  assert(y.app.byKey('gameFilterQ').text.includes('Beta'), 'query shown');
  assert(y.app.byKey('game_PPSA_B') && !y.app.byKey('game_PPSA_A') && !y.app.byKey('game_PPSA_Z'), 'games list filtered by name');
  y.app.back(); await y.app.flush(30); await y.app.settle();
  assert(!y.app.byKey('gameFilterQ') && y.app.byKey('gameFilterOpen'), 'Circle closes search submenu');
  assert(y.app.byKey('game_PPSA_B') && !y.app.byKey('game_PPSA_A'), 'Circle preserves the query');
  assert(focusReq.at(-1) === 'gameFilterOpen', 'Circle returns focus to Suchen');
  await y.app.pressKey('gameFilterOpen'); await y.app.flush(20);
  assert(y.app.byKey('gameFilterQ').text.includes('Beta'), 'reopened search keeps query');
  await y.app.pressKey('gameFEnd'); await y.app.flush(30); await y.app.settle();
  assert(!y.app.byKey('gameFilterQ') && y.app.byKey('gameFilterOpen'), 'Suche beenden closes search');
  assert(y.app.byKey('game_PPSA_A') && y.app.byKey('game_PPSA_B') && y.app.byKey('game_PPSA_Z'), 'Suche beenden clears query');
  assert(focusReq.at(-1) === 'gameFilterOpen', 'Suche beenden returns focus to Suchen');

  const b = await makeWorld();
  const bkb = b.env.sandbox.__mockKeyboard; bkb.available = true; bkb.open = async () => ({ status: 'done', text: 'NFS Unbound US' });
  const bf = []; b.env.sg.manager.focus = (k) => { bf.push(k); return true; };
  await b.app.pressKey('navTab2'); await b.app.settle();
  assert.strictEqual(b.app.byKey('bkFilterOpen').text, 'Suchen');
  await b.app.pressKey('bkFilterOpen'); await b.app.flush(20);
  assert(b.app.byKey('bkFilterQ') && b.app.byKey('bkFEnd') && !b.app.byKey('bkFM_all') && !b.app.byKey('bkFT_all') && !b.app.byKey('bkFS_date') && !b.app.byKey('bkFReset'), 'backup search only name field + Suche beenden');
  await b.app.pressKey('bkFilterQ'); await b.app.flush(30); await b.app.settle();
  assert(b.app.byKey('bk_backup_000003') && !b.app.byKey('bk_backup_000002'), 'backup search filters by name');
  b.app.back(); await b.app.flush(20); await b.app.settle();
  assert(!b.app.byKey('bkFilterQ') && b.app.byKey('bk_backup_000003'), 'Circle closes backup search preserving query');
  await b.app.pressKey('bkFilterOpen'); await b.app.flush(20);
  await b.app.pressKey('bkFEnd'); await b.app.flush(30); await b.app.settle();
  assert(!b.app.byKey('bkFilterQ') && b.app.byKey('bk_backup_000002') && b.app.byKey('bk_backup_000001'), 'Suche beenden clears backup query');
  assert(bf.at(-1) === 'bkFilterOpen', 'backup Suche beenden returns focus to Suchen');

  const r = await makeWorld({ savesBackedUp: true });
  const rkb = r.env.sandbox.__mockKeyboard; rkb.available = true; rkb.open = async () => ({ status: 'done', text: 'nomatch_zzz' });
  const rf = []; r.env.sg.manager.focus = (k) => { rf.push(k); return true; };
  await r.app.pressKey('navTab3'); await pump(r.env, r.app, 2);
  assert(r.app.byKey('reCard_PPSA01717') && r.app.byKey('reFilterOpen').text === 'Suchen', 'Re-Region search button present');
  await r.app.pressKey('reFilterOpen'); await r.app.flush(20);
  assert(r.app.byKey('reFilterQ') && r.app.byKey('reFEnd') && !r.app.byKey('reFS_name') && !r.app.byKey('reFReset'), 'Re-Region search only name field + Suche beenden');
  await r.app.pressKey('reFilterQ'); await r.app.flush(30); await r.app.settle();
  assert(!r.app.byKey('reCard_PPSA01717') && r.app.last().text.includes('Keine Einträge.'), 'Re-Region search filters and shows empty result');
  r.app.back(); await r.app.flush(20); await r.app.settle();
  assert(!r.app.byKey('reFilterQ') && r.app.byKey('navTab3') && !r.app.byKey('reCard_PPSA01717'), 'Circle closes Re-Region search preserving query and tab');
  await r.app.pressKey('reFilterOpen'); await r.app.flush(20);
  assert(r.app.byKey('reFilterQ').text.includes('nomatch_zzz'), 'reopened Re-Region search keeps query');
  await r.app.pressKey('reFEnd'); await r.app.flush(30); await r.app.settle();
  assert(!r.app.byKey('reFilterQ') && r.app.byKey('reCard_PPSA01717'), 'Re-Region Suche beenden clears query and closes');
  assert(rf.at(-1) === 'reFilterOpen', 'Re-Region focus returns to Suchen');
  for (const lang of Object.keys(r.env.sg.languages)) {
    for (const key of ['Suchen', 'Suche beenden']) {
      const val = r.env.sg.translate(lang, key);
      assert(val && (lang === 'de' || val !== key), key + ' translation ' + lang + ': ' + val);
    }
  }
});

test('0.10.0 Games focus: top-bar Down -> first filtered sorted game, first Up -> Suchen, filter Up/Down, empty fallback, background updates, dialog return', async () => {
  const d = gameFixture();
  const y = await makeWorld({ games: d.games });
  const kb = y.env.sandbox.__mockKeyboard; kb.available = true; kb.open = async () => ({ status: 'done', text: 'Beta' });
  await y.app.pressKey('navTab1'); await y.app.settle();
  const cards = y.app.nodes.filter((n) => /^game_PPSA_/.test(n.props.focusKey || ''));
  assert.deepStrictEqual(cards.map((n) => n.props.focusKey), ['game_PPSA_A', 'game_PPSA_B', 'game_PPSA_Z'], 'games sorted by name');
  assert.strictEqual(y.app.byKey('game_PPSA_A').props.nextFocusUp, 'gameFilterOpen', 'first game Up -> Suchen');
  assert.strictEqual(y.app.byKey('gameFilterOpen').props.nextFocusUp, 'navTab1', 'filter Up -> main navigation');
  let h = attachFocusHarness(y.app, y.env);
  for (const nav of ['navTab0', 'navTab2', 'navTab5']) {
    assert(h.m.focus(nav));
    assert(h.m.move('down'));
    assert.strictEqual(h.focus(), 'game_PPSA_A', 'Down from ' + nav + ' reaches first sorted game');
  }
  h.m.focus('gameFilterOpen'); assert(h.m.move('down')); assert.strictEqual(h.focus(), 'game_PPSA_A', 'filter Down -> first game');
  const src = fs.readFileSync(process.argv[2], 'utf8');
  assert(src.includes('subList.current.focusIndex(0)') && src.includes('reListRef.current.focusIndex(0)'), 'first-item focus explicitly scrolls lists to top');
  // random access / remembered selection cannot replace explicit first-item target
  y.app.byKey('game_PPSA_B').props.onFocus();
  h.m.focus('navTab4'); assert(h.m.move('down')); assert.strictEqual(h.focus(), 'game_PPSA_A', 'remembered game does not override top-bar Down');
  // dialog open/return keeps list valid
  await y.app.pressKey('game_PPSA_B'); await y.app.settle();
  assert(y.app.byKey('gameBack'), 'game detail opened');
  y.app.back(); await y.app.flush(30); await y.app.settle();
  assert(y.app.byKey('game_PPSA_B'), 'dialog return restores list');
  h = attachFocusHarness(y.app, y.env); h.m.focus('navTab2'); assert(h.m.move('down')); assert.strictEqual(h.focus(), 'game_PPSA_A');
  // filtered list: first visible game and filter Down use the filtered/sorted order
  await y.app.pressKey('gameFilterOpen'); await y.app.flush(20);
  await y.app.pressKey('gameFilterQ'); await y.app.flush(30); await y.app.settle();
  assert(y.app.byKey('game_PPSA_B') && !y.app.byKey('game_PPSA_A') && !y.app.byKey('game_PPSA_Z'), 'filtered list contains only match');
  assert.strictEqual(y.app.byKey('game_PPSA_B').props.nextFocusUp, 'gameFilterOpen', 'first filtered game Up -> Suchen');
  h = attachFocusHarness(y.app, y.env);
  for (const nav of ['navTab0', 'navTab5']) { h.m.focus(nav); assert(h.m.move('down')); assert.strictEqual(h.focus(), 'game_PPSA_B', 'filtered top-bar Down -> first visible game'); }
  h.m.focus('gameFilterOpen'); assert(h.m.move('down')); assert.strictEqual(h.focus(), 'game_PPSA_B', 'filter Down -> first filtered game');
  // background update refreshes current sorted list and explicit target stays valid
  y.w.games.push({ ...d.games[1], title_id: 'PPSA_0', name: 'Aardvark Game', concept_id: 99, db_game_key: 'k99' });
  y.env.advance(10000); await y.env.tick(); await y.app.flush(60); await y.app.settle();
  assert(y.app.byKey('gameFEnd'), 'search panel remains open across background update');
  await y.app.pressKey('gameFEnd'); await y.app.flush(30); await y.app.settle();
  assert(y.app.byKey('game_PPSA_0'), 'new game appears after background update');
  h = attachFocusHarness(y.app, y.env); h.m.focus('navTab1'); assert(h.m.move('down')); assert.strictEqual(h.focus(), 'game_PPSA_0', 'background update changes first sorted target');
  // empty list fallback is Suchen, never invisible
  const z = await makeWorld({ games: [] });
  await z.app.pressKey('navTab1'); await z.app.settle();
  assert(!z.app.nodes.some((n) => /^game_/.test(n.props.focusKey || '')), 'empty games list has no game target');
  const hz = attachFocusHarness(z.app, z.env);
  hz.m.focus('navTab3'); assert(hz.m.move('down')); assert.strictEqual(hz.focus(), 'gameFilterOpen', 'empty list falls back to Suchen');
  assert(z.app.byKey('gameFilterOpen').props.onPress, 'fallback focus is actionable');
  hz.m.focus('gameFilterOpen'); hz.m.move('down'); assert.strictEqual(hz.focus(), 'gameFilterOpen', 'filter Down on empty list stays on Suchen');
  // no-results filter fallback
  const n = await makeWorld({ games: d.games });
  const nkb = n.env.sandbox.__mockKeyboard; nkb.available = true; nkb.open = async () => ({ status: 'done', text: 'no_such_game' });
  await n.app.pressKey('navTab1'); await n.app.pressKey('gameFilterOpen'); await n.app.flush(20); await n.app.pressKey('gameFilterQ'); await n.app.flush(30); await n.app.settle();
  const hn = attachFocusHarness(n.app, n.env); hn.m.focus('navTab2'); assert(hn.m.move('down')); assert.strictEqual(hn.focus(), 'gameFilterOpen', 'no-results filter falls back to Suchen');
});

test('0.10.0 Games categories: L2/R2 only, no focus/X activation, visual active state and valid focus preserved', async () => {
  const d = gameFixture();
  const y = await makeWorld({ games: d.games });
  await y.app.pressKey('navTab1'); await y.app.settle();
  assert(!y.app.byKey('subTab0') && !y.app.byKey('subTab1'), 'categories are not focusable');
  assert(!y.app.nodes.some((n) => /^subTab/.test(n.props.focusKey || '') || n.props.onPress && /Installierte Spiele|Nicht installierte Spiele/.test(n.text)), 'categories have no X activation');
  const txt = y.app.last().text;
  assert(txt.includes('L2') && txt.includes('R2'), 'L2/R2 hints remain visible');
  const visual = () => y.app.nodes.filter((n) => n.type === 'View' && Array.isArray(n.props.style) && (n.text.startsWith('Installierte Spiele mit Spielstand') || n.text.startsWith('Nicht installierte Spiele mit Spielstand')));
  let v = visual();
  assert.strictEqual(v.length, 2, 'two visual category tabs');
  const bg = (node) => node.props.style[0].backgroundColor;
  assert.strictEqual(bg(v.find((n) => n.text.startsWith('Installierte'))), '#1B2740');
  assert.strictEqual(bg(v.find((n) => n.text.startsWith('Nicht installierte'))), '#111525');
  const req = []; const origFocus = y.env.sg.manager.focus.bind(y.env.sg.manager);
  y.env.sg.manager.focus = (k) => { req.push(k); return true; };
  assert.strictEqual(y.app.action('r2'), true, 'R2 switches category');
  await y.app.settle(); await y.app.flush(220); await y.app.settle();
  assert(y.app.byKey('game_PPSA_N') && !y.app.byKey('game_PPSA_A'), 'R2 shows not-installed list');
  v = visual();
  assert.strictEqual(bg(v.find((n) => n.text.startsWith('Nicht installierte'))), '#1B2740', 'active highlight moved');
  assert.strictEqual(bg(v.find((n) => n.text.startsWith('Installierte'))), '#111525');
  assert(req.includes('gameFilterOpen') && y.app.byKey('gameFilterOpen'), 'focus stays on a valid control after switch');
  assert.strictEqual(y.app.action('l2'), true, 'L2 switches back');
  await y.app.settle(); await y.app.flush(220); await y.app.settle();
  assert(y.app.byKey('game_PPSA_A') && !y.app.byKey('game_PPSA_N'), 'L2 shows installed list');
  y.env.sg.manager.focus = origFocus;
  const h = attachFocusHarness(y.app, y.env);
  h.m.focus('navTab1'); assert(h.m.move('down')); assert.strictEqual(h.focus(), 'game_PPSA_A', 'focus target valid after category switch');
  assert(!y.app.nodes.some((n) => n.props.onPress && /Installierte Spiele|Nicht installierte Spiele/.test(n.text)), 'X activation impossible');
});

test('0.10.0 Re-Region focus: top-bar Down -> first card skipping refresh, first card Up -> Suchen, filter Up/Down, refresh reachable horizontally, filtered fallback', async () => {
  const d = reRegionFixture();
  const y = await makeWorld({ games: d.games, savesBackedUp: true });
  const kb = y.env.sandbox.__mockKeyboard; kb.available = true; kb.open = async () => ({ status: 'done', text: 'Zulu' });
  await y.app.pressKey('navTab3'); await pump(y.env, y.app, 2);
  assert(y.app.byKey('reCard_INSTA') && y.app.byKey('reCard_INSTB'), 'two groups rendered sorted by name');
  assert.strictEqual(y.app.byKey('reCard_INSTA').props.nextFocusUp, 'reFilterOpen', 'first card Up -> Suchen');
  assert.strictEqual(y.app.byKey('reFilterOpen').props.nextFocusUp, 'navTab3', 'filter Up -> main navigation');
  assert.strictEqual(y.app.byKey('reFilterOpen').props.nextFocusRight, 'reRefresh', 'Aktualisieren reachable horizontally from Suchen');
  assert.strictEqual(y.app.byKey('reRefresh').props.nextFocusLeft, 'reFilterOpen', 'horizontal chain is explicit');
  let h = attachFocusHarness(y.app, y.env);
  for (const nav of ['navTab0', 'navTab4', 'navTab5']) {
    h.m.focus(nav); assert(h.m.move('down')); assert.strictEqual(h.focus(), 'reCard_INSTA', 'Down from ' + nav + ' reaches first card, not Aktualisieren');
  }
  assert.notStrictEqual(h.focus(), 'reRefresh');
  h.m.focus('reFilterOpen'); assert(h.m.move('down')); assert.strictEqual(h.focus(), 'reCard_INSTA', 'filter Down -> first card');
  h.m.focus('reFilterOpen'); assert(h.m.move('right')); assert.strictEqual(h.focus(), 'reRefresh', 'right reaches Aktualisieren');
  h.m.focus('reRefresh'); assert(h.m.move('left')); assert.strictEqual(h.focus(), 'reFilterOpen');
  // filter -> first visible card and fallback when filtered empty
  await y.app.pressKey('reFilterOpen'); await y.app.flush(20); await y.app.pressKey('reFilterQ'); await y.app.flush(30); await y.app.settle();
  assert(y.app.byKey('reCard_INSTB') && !y.app.byKey('reCard_INSTA'), 'filtered to Zulu card');
  h = attachFocusHarness(y.app, y.env);
  h.m.focus('navTab2'); assert(h.m.move('down')); assert.strictEqual(h.focus(), 'reCard_INSTB', 'filtered top-bar Down -> first visible card');
  h.m.focus('reFilterOpen'); assert(h.m.move('down')); assert.strictEqual(h.focus(), 'reCard_INSTB', 'filter Down -> first filtered card');
  // filter with no result falls back to Suchen (search panel is still open)
  assert(y.app.byKey('reFilterQ'), 'search panel still open');
  kb.open = async () => ({ status: 'done', text: 'nomatch' });
  await y.app.pressKey('reFilterQ'); await y.app.flush(30); await y.app.settle();
  assert(!y.app.byKey('reCard_INSTB') && !y.app.byKey('reCard_INSTA'));
  h = attachFocusHarness(y.app, y.env); h.m.focus('navTab4'); assert(h.m.move('down')); assert.strictEqual(h.focus(), 'reFilterOpen', 'empty filtered Re-Region falls back to Suchen');
  // missing full backup: cards absent, fallback is a valid visible control
  const zd = reRegionFixture();
  const z = await makeWorld({ games: zd.games });
  await z.app.pressKey('navTab3'); await pump(z.env, z.app, 2);
  assert(!z.app.nodes.some((n) => /^reCard_/.test(n.props.focusKey || '')));
  const hz = attachFocusHarness(z.app, z.env); hz.m.focus('navTab1'); assert(hz.m.move('down')); const fk = hz.focus();
  assert(fk && fk !== 'reRefresh' && z.app.byKey(fk), 'no cards: top-bar Down reaches valid fallback: ' + fk);
});

test('0.10.0 Overview storage cards stay visible/focusable like before, have no X action, and the page scrolls to the bottom', async () => {
  const y = await makeWorld();
  const t = y.app.last().text;
  assert(t.includes('M.2 SSD') && t.includes('USB') && t.includes('Interner Speicher'), 'storage info remains');
  for (const k of ['storage_m2', 'storage_usb', 'storage_internal']) {
    const card = y.app.byKey(k);
    assert(card, 'storage card exists as visible field: ' + k);
    assert(card.text.includes('Verbunden') || card.text.includes('Nicht angeschlossen') || card.text.includes('Unbekannt'), 'card content visible: ' + k);
    assert(typeof card.props.onPress !== 'function', 'card click has no action: ' + k);
    assert(!card.props.whilePress, 'card has no press effect: ' + k);
    const style = typeof card.props.style === 'function' ? card.props.style({ focused: true }) : card.props.style;
    assert(JSON.stringify(style).includes('#FFFFFF'), 'card still shows a focus outline');
  }
  const h = attachFocusHarness(y.app, y.env);
  assert(h.m.focus('storage_m2'));
  assert.strictEqual(h.m.press(), false, 'X on a storage card does nothing');
  assert(y.app.byKey('navTab0') && !y.app.byKey('dest_usb'), 'X does not open Settings or navigate');
  // FocusManager edge scrolling reaches the bottom even below the last focus field.
  let notified = 0; const calls = [];
  const frame = { viewport: { height: 500, width: 800 }, handle: 7, x: 0, y: 0, reveal() {}, notify() { notified++; } };
  for (const n of h.m.nodes) n.frame = frame;
  y.env.sandbox.NativeUI.scrollTo = (handle, x, pos) => {
    calls.push([handle, x, pos]);
    if (Number.isNaN(pos)) return [0, 0, 0, 800];
    return [0, pos, 0, 800];
  };
  h.m.focus('storage_internal');
  assert.strictEqual(h.m.move('down'), true, 'Down at the last field scrolls the page');
  assert.strictEqual(frame.y, 500, 'first edge step scrolls one viewport');
  assert(calls.some((c) => c[0] === 7 && c[2] === 500), 'native scroll applied');
  assert(notified > 0, 'scroll frame notified');
  assert(h.m.move('down'));
  assert.strictEqual(frame.y, 800, 'second edge step reaches the page bottom');
  assert.strictEqual(h.m.move('down'), false, 'stays at bottom without error');
  assert.strictEqual(frame.y, 800);
  assert(y.app.byKey('ovGoStorage') && y.app.byKey('ovGoStorage').text.includes('Speicherziele prüfen'), 'Speicherziele prüfen remains');
  await y.app.pressKey('ovGoStorage'); await y.app.settle();
  assert(y.app.byKey('dest_usb') && y.app.last().text.includes('Einstellungen'), 'Speicherziele prüfen still navigates to settings');
});

test('0.10.0 Overview navigation: Up/Down move one row, Left/Right move within the row; no Pause button', async () => {
  const y = await makeWorld();
  assert(!y.app.byKey('ovPause'), 'no Pause/Resume button on Overview');
  assert(!y.app.nodes.some((n) => n.props.focusKey === 'ovPause' || (typeof n.props.onPress === 'function' && /^(Pausieren|Fortsetzen)$/.test(n.text))), 'no extra pause action next to automatic backup');
  assert(y.app.byKey('ovSettings'), 'Einstellungen button remains');
  const row1 = ['ovGoStorage'];
  for (const k of ['ovGoAuto', 'ovGoBackups']) if (y.app.byKey(k)) row1.push(k);
  const rows = [['ovRefresh'], row1, ['ovSettings'], ['storage_m2', 'storage_usb', 'storage_internal']];
  for (let r = 0; r < rows.length; r++) {
    const row = rows[r];
    for (let i = 0; i < row.length; i++) {
      const node = y.app.byKey(row[i]); assert(node, 'row node exists: ' + row[i]);
      assert.strictEqual(node.props.nextFocusUp, r === 0 ? 'navTab0' : rows[r - 1][0], 'Up row chain ' + row[i]);
      assert.strictEqual(node.props.nextFocusDown, r + 1 < rows.length ? rows[r + 1][0] : undefined, 'Down row chain ' + row[i]);
      if (i > 0) assert.strictEqual(node.props.nextFocusLeft, row[i - 1], 'Left column chain ' + row[i]);
      else assert.strictEqual(typeof node.props.nextFocusLeft, 'function', 'Left edge blocked ' + row[i]);
      if (i + 1 < row.length) assert.strictEqual(node.props.nextFocusRight, row[i + 1], 'Right column chain ' + row[i]);
      else assert.strictEqual(typeof node.props.nextFocusRight, 'function', 'Right edge blocked ' + row[i]);
    }
  }
  for (let i = 0; i < 6; i++) assert.strictEqual(y.app.byKey('navTab' + i).props.nextFocusDown, 'ovGoStorage');
  const h = attachFocusHarness(y.app, y.env);
  h.m.focus('navTab5'); assert(h.m.move('down')); assert.strictEqual(h.focus(), 'ovGoStorage', 'top bar Down -> Speicherziele prüfen');
  assert(h.m.move('down')); assert.strictEqual(h.focus(), 'ovSettings', 'Down goes one row down (skips horizontal options)');
  assert(h.m.move('up')); assert.strictEqual(h.focus(), 'ovGoStorage', 'Up goes one row up');
  if (row1.length > 1) {
    assert(h.m.move('right')); assert.strictEqual(h.focus(), row1[1], 'Right moves within button row');
    if (row1.length > 2) {
      assert(h.m.move('right')); assert.strictEqual(h.focus(), row1[2], 'Right moves to next button');
      assert(h.m.move('left')); assert.strictEqual(h.focus(), row1[1], 'Left moves back within row');
    }
    assert(h.m.move('left')); assert.strictEqual(h.focus(), 'ovGoStorage');
  }
  assert(h.m.move('up')); assert.strictEqual(h.focus(), 'ovRefresh');
  assert(h.m.move('down')); assert.strictEqual(h.focus(), 'ovGoStorage');
  assert(h.m.move('down')); assert.strictEqual(h.focus(), 'ovSettings');
  assert(h.m.move('down')); assert.strictEqual(h.focus(), 'storage_m2', 'Down from Einstellungen -> first card');
  assert(h.m.move('right')); assert.strictEqual(h.focus(), 'storage_usb', 'Right -> USB card');
  assert(h.m.move('right')); assert.strictEqual(h.focus(), 'storage_internal', 'Right -> internal card');
  assert.strictEqual(h.m.move('right'), false, 'no wrap right at last card');
  assert(h.m.move('left')); assert.strictEqual(h.focus(), 'storage_usb');
  assert(h.m.move('left')); assert.strictEqual(h.focus(), 'storage_m2');
  assert(h.m.move('up')); assert.strictEqual(h.focus(), 'ovSettings', 'Up from card row -> Einstellungen');
  // offline grid
  const z = await makeWorld({ setup: (_, w) => { w.offline = true; } });
  assert(!z.app.byKey('ovPause'));
  assert.strictEqual(z.app.byKey('ovRetry').props.nextFocusUp, 'navTab0');
  assert.strictEqual(z.app.byKey('ovRetry').props.nextFocusDown, 'ovGoStorage');
  assert.strictEqual(z.app.byKey('ovGoStorage').props.nextFocusUp, 'ovRetry');
  assert.strictEqual(z.app.byKey('ovGoStorage').props.nextFocusDown, 'ovSettings');
  assert.strictEqual(z.app.byKey('ovSettings').props.nextFocusUp, 'ovGoStorage');
  assert.strictEqual(z.app.byKey('ovSettings').props.nextFocusDown, 'storage_m2');
  assert.strictEqual(z.app.byKey('storage_m2').props.nextFocusUp, 'ovSettings');
  assert.strictEqual(z.app.byKey('storage_m2').props.nextFocusRight, 'storage_usb');
  assert.strictEqual(z.app.byKey('storage_usb').props.nextFocusLeft, 'storage_m2');
  assert.strictEqual(z.app.byKey('storage_usb').props.nextFocusRight, 'storage_internal');
  assert.strictEqual(z.app.byKey('storage_internal').props.nextFocusDown, undefined);
  for (let i = 0; i < 6; i++) assert.strictEqual(z.app.byKey('navTab' + i).props.nextFocusDown, 'ovRetry');
  const hz = attachFocusHarness(z.app, z.env);
  hz.m.focus('navTab0'); assert(hz.m.move('down')); assert.strictEqual(hz.focus(), 'ovRetry');
  assert(hz.m.move('down')); assert.strictEqual(hz.focus(), 'ovGoStorage');
  assert(hz.m.move('down')); assert.strictEqual(hz.focus(), 'ovSettings');
  assert(hz.m.move('down')); assert.strictEqual(hz.focus(), 'storage_m2');
  assert(hz.m.move('right')); assert.strictEqual(hz.focus(), 'storage_usb');
  assert(hz.m.move('right')); assert.strictEqual(hz.focus(), 'storage_internal');
  assert(hz.m.move('up')); assert.strictEqual(hz.focus(), 'ovSettings');
  assert(hz.m.move('up')); assert.strictEqual(hz.focus(), 'ovGoStorage');
  assert(hz.m.move('up')); assert.strictEqual(hz.focus(), 'ovRetry');
  assert(hz.m.move('up')); assert.strictEqual(hz.focus(), 'navTab0');
});

(async () => {
  for (const t of tests) {
    try { await t.fn(); passed++; console.log('PASS ' + t.name); }
    catch (e) { failed++; console.log('FAIL ' + t.name + '\n  ' + (e && e.stack ? e.stack.split('\n').slice(0, 4).join('\n  ') : e)); }
  }
  console.log(`\nRESULT ${passed} passed, ${failed} failed`);
  process.exit(failed ? 1 : 0);
})();
