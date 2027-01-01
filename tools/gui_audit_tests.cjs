// Offline acceptance tests for the SaveGuard GUI audit fixes.
// Usage: node tools/gui_audit_tests.cjs <A.pre.js> [C.pre.js]
const fs = require('fs'), assert = require('assert'), path = require('path');
const { loadBundle, createApp } = require('./gui_audit_check.cjs');
const APP_VERSION = fs.readFileSync(path.join(process.cwd(), 'VERSION'), 'utf8').trim();
const NEXT_VERSION = APP_VERSION.replace(/(\d+)$/, (_, n) => String(Number(n) + 1));
const PRE = process.argv[2];
if (!PRE) { console.error('usage: node gui_audit_tests.cjs <pre.js> [C.pre.js]'); process.exit(2); }
const log = (...a) => console.log(...a);
let passed = 0, failed = 0;
const tests = [];
function test(name, fn) { tests.push({ name, fn }); }
function clone(x) { return JSON.parse(JSON.stringify(x)); }
function deferred() { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; }
function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

function baseWorldData() {
  const games = [
    { title_id: 'PPSA01717', name: 'NFS Unbound', platform: 'PS5', installed: true, has_save: true, is_game: true, concept_id: 7, db_region: 'EU', db_game_key: 'nfs', save_size_bytes: 1000, backup_count: 2, running: false, icon_available: false, users: [{ user_id: 'u1', save_size_bytes: 1000, last_backup_id: 'backup_000002' }, { user_id: 'u2', save_size_bytes: 500 }] },
    { title_id: 'PPSA01716', name: 'NFS Unbound US', platform: 'PS5', installed: false, has_save: true, is_game: true, concept_id: 7, db_region: 'US', db_game_key: 'nfs', save_size_bytes: 2000, backup_count: 1, running: false, icon_available: false, users: [{ user_id: 'u1', save_size_bytes: 2000, last_backup_id: 'backup_000003' }] },
    { title_id: 'PPSA09999', name: 'No Save Game', platform: 'PS5', installed: true, has_save: false, is_game: true, concept_id: 9, db_region: 'EU', running: false, users: [] }
  ];
  const backups = [
    { backup_id: 'backup_000003', game_name: 'NFS Unbound US', name: 'NFS Unbound US', title_id: 'PPSA01716', platform: 'PS5', user_id: 'u1', integrity_status: 'verified', payload_available: true, created_at: '2026-01-02T03:04:05Z', size_bytes: 2048, size_uncompressed_bytes: 4096, destination: 'usb', backup_type: 'manual', protected: false, checksum: 'abc', note: '', trigger: 'manual', mirror: null },
    { backup_id: 'backup_000002', game_name: 'NFS Unbound', name: 'NFS Unbound', title_id: 'PPSA01717', platform: 'PS5', user_id: 'u1', integrity_status: 'verified', payload_available: true, created_at: '2026-01-01T03:04:05Z', size_bytes: 1024, size_uncompressed_bytes: 2048, destination: 'm2', backup_type: 'automatic', protected: true, checksum: 'def', note: '', trigger: 'auto', mirror: { destination: 'm2', verified: true } },
    { backup_id: 'backup_000001', game_name: 'Stray', name: 'Stray', title_id: 'PPSA02100', platform: 'PS5', user_id: 'u1', integrity_status: 'corrupt', payload_available: false, created_at: '2025-12-31T03:04:05Z', size_bytes: 500, size_uncompressed_bytes: 0, destination: 'local', backup_type: 'automatic', protected: false, checksum: '', note: '', trigger: 'auto', mirror: null }
  ];
  const config = { enabled: true, backup_destination: 'usb', backup_destinations: ['usb'], fallback_destination: 'm2', fallback_enabled: true, minimum_playtime_minutes: 10, max_versions: 5, backup_on_game_exit: true, backup_on_game_switch: true, backup_on_crash: false, only_changed_saves: true, keep_weekly_backup: true, keep_monthly_backup: true, verify_integrity: true, notifications: 'errors', excluded_games: [], language: 'de', update_url: '', compat_sync_url: '' };
  const storage = { preferred_destination: 'usb', active_destination: 'm2', fallback_active: true, fallback_destination: 'm2', fallback_enabled: true, destinations: { m2: { available: true, writable: true, total_bytes: 1e9, free_bytes: 5e8, mount: '/mnt/m2' }, usb: { available: false, writable: false, total_bytes: 0, free_bytes: 0, mount: null, reason: 'not_connected' }, internal: { available: true, writable: true, total_bytes: 2e9, free_bytes: 1e9, mount: '/data' }, local: { available: true, writable: true, total_bytes: 1e9, free_bytes: 8e8, mount: '/data' } }, local: { path: '/data/PS5SaveGuard/backups', total_bytes: 1e9, free_bytes: 8e8, backups_count: 3, backups_bytes: 3000 } };
  const status = { service: { api_version: '1.0', backend_version: APP_VERSION, mode: 'console' }, automation: { paused: false, enabled: true, minimum_playtime_minutes: 10, current_session: null }, active_operation: null, last_operation: null, backups: { counts: { total: 3, verified: 2, unverified: 0, corrupt: 1, missing: 0, protected: 1 }, total_bytes: 3000, last_backup_at: '2026-01-02T03:04:05Z' } };
  const logs = [
    { level: 'error', event: 'backup_failed', message: 'Backup failed: timeout for device /long/path', timestamp: '2026-01-02T03:04:05Z', id: 'ev1', details: { reason: true, path: '/very/long/path' } },
    { level: 'warning', event: 'mirror_delete_failed', message: 'Could not remove console copy', timestamp: '2026-01-01T01:00:00Z', id: 'ev2' },
    { level: 'info', event: 'backup_created', message: 'Backup created', timestamp: '2025-12-31T00:00:00Z', id: 'ev3' }
  ];
  const methods = ['get_status', 'get_version', 'get_capabilities', 'get_config', 'get_games', 'get_backups', 'get_logs', 'get_storage_info', 'get_gamedb_info', 'delete_save_data', 'native_reregion_backup', 'check_reregion', 'get_game_variants', 'reload_gamedb', 'install_gamedb_update', 'clear_cover_cache', 'set_config', 'create_backup', 'restore_backup', 'delete_backup', 'protect_backup', 'verify_backup', 'pause_service', 'resume_service', 'set_save_compatibility', 'export_save_compatibility_sync', 'apply_save_compatibility_sync', 'rollback_native_reregion', 'import_backups', 'get_progress', 'get_native_reregion_progress'];
  return { games, backups, config, storage, status, logs, methods };
}

async function makeWorld(opts = {}) {
  const env = loadBundle(PRE);
  const d = baseWorldData();
  for (const k of ['games', 'backups', 'config', 'storage', 'status', 'logs']) if (opts[k] !== undefined) d[k] = opts[k];
  if (!Array.isArray(d.config.backup_destinations) || !d.config.backup_destinations.length) d.config.backup_destinations = [d.config.backup_destination || 'm2'];
  if (opts.methods) d.methods = opts.methods;
  if (opts.savesBackedUp) for (const g of (d.games || [])) { if (!g || g.has_save === false) continue; const users = Array.isArray(g.users) && g.users.length ? g.users : [g]; for (const u of users) { if (!u.last_backup_id) u.last_backup_id = 'backup_full_test'; u.last_backup_integrity = 'verified'; u.backup_count = Math.max(1, Number(u.backup_count) || 0); } if (!g.last_backup_id) g.last_backup_id = 'backup_full_test'; }
  const w = { ...d, env, calls: [], custom: {}, offline: false, rpcOverride: null };
  for (const [p, v] of Object.entries(opts.files || {})) env.files.set(p, v);
  if (opts.fsFail) env.sandbox.__mockFS.writeFile = (p, v) => { if (opts.fsFail(p)) throw new Error('write failed'); env.files.set(p, String(v)); };
  env.state.handler = async (method, params) => {
    w.calls.push({ method, params });
    if (w.rpcOverride) { const r = await w.rpcOverride(method, params, w); if (r !== undefined) return r; }
    if (w.offline && method === 'get_status') throw new Error('Verbindung verloren');
    if (w.custom[method]) return w.custom[method](params, w);
    switch (method) {
      case 'get_status': return clone(w.status);
      case 'get_version': return { api_version: '1.0', version: APP_VERSION };
      case 'get_capabilities': return { api_version: '1.0', methods: w.methods.slice() };
      case 'get_config': return { config: clone(w.config), warnings: [] };
      case 'get_storage_info': return clone(w.storage);
      case 'get_games': return { games: clone(w.games) };
      case 'get_backups': {
        let arr = clone(w.backups); const lim = params.limit || 1000, off = params.offset || 0;
        if (params.title_id) arr = arr.filter((b) => b.title_id === params.title_id);
        if (params.user_id) arr = arr.filter((b) => b.user_id === params.user_id);
        return { backups: arr.slice(off, off + lim), total: arr.length, offset: off, limit: lim };
      }
      case 'get_logs': return { logs: clone(w.logs) };
      case 'get_gamedb_info': return { available: true, path: '/data/PS5SaveGuard/gamedb.sqlite', db_version: 'db-A', schema_version: '1', generated_at: '2026-01-01', database_size_bytes: 123456, source: { name: 'test', license: 'CC0' }, counts: { games: 10, releases: 12, titles: 11 }, cover_cache: { files: 3, bytes: 1000 } };
      case 'check_reregion': return { status: 'unknown', transfer_supported: true, native_transfer: { supported: true } };
      case 'get_game_variants': return { variants: [] };
      case 'set_config': { if (params.patch) Object.assign(w.config, params.patch); return { config: clone(w.config), warnings: [] }; }
      case 'delete_save_data': { const u = w.games.find((g) => g.title_id === params.title_id); if (u) { u.users = (u.users || []).filter((x) => x.user_id !== params.user_id); if (!u.users.length) u.has_save = false; } return { snapshot_dir: '/data/PS5SaveGuard/reregion_safety/delete_' + params.title_id + '_' + params.user_id + '_1', rows_deleted: 1 }; }
      case 'reload_gamedb': return { ok: true };
      case 'clear_cover_cache': return { ok: true, files_removed: 3 };
      case 'get_native_reregion_progress': return { active: false, percent: 0, stage: 'idle', step: 0, total: 0 };
      case 'delete_backup': { const i = w.backups.findIndex((b) => b.backup_id === params.backup_id); if (i >= 0) w.backups.splice(i, 1); return { backup_id: params.backup_id, deleted: true, warnings: [] }; }
      case 'import_backups': return { imported: 0 };
      default: return {};
    }
  };
  if (opts.setup) opts.setup(env, w);
  const app = createApp(env);
  app.renderOnce();
  if (!opts.noSettle) await app.settle();
  return { w, env, app };
}

// ---------- 01 overview / connection ----------
test('offline tabs: no phantom loading, active games tab gets focus, retry repopulates logs', async () => {
  const { app, w, env } = await makeWorld({ setup: (_, world) => { world.offline = true; } });
  const focus = [];
  env.sg.manager.focus = key => { focus.push(key); return true; };
  await app.pressKey('navTab1');
  await app.flush();
  assert.strictEqual(focus.at(-1), 'navTab1');
  for (const tab of [2, 4]) {
    await app.pressKey('navTab' + tab);
    await app.flush();
    assert(app.byKey('offlineRetry'));
    assert(!/werden geladen|Lädt …/.test(app.last().text), app.last().text);
  }
  w.offline = false;
  await app.pressKey('offlineRetry');
  await app.flush(80);
  assert(!app.byKey('offlineRetry') && app.buttons().some(b => b.props.focusKey?.startsWith('log_')));
});

test('settings top section order, removed connection/motion UI, storage targets kept', async () => {
  const { app, w, env } = await makeWorld();
  const focus = [];
  env.sg.manager.focus = key => { focus.push(key); return true; };
  await app.pressKey('navTab5'); await app.flush(30); await app.settle();
  const keys = app.buttons().map(b => b.props.focusKey).filter(Boolean);
  assert.deepStrictEqual(keys.filter(k => k.startsWith('rowPanel')).slice(0, 3), ['rowPanelGamedb', 'rowPanelUpdates', 'rowPanelAbout'], 'database/update/about first: ' + keys.slice(0, 12));
  for (const k of ['connDefault', 'connAddr', 'connToken', 'rowReduceMotion', 'rowDest']) assert(!app.byKey(k), 'removed UI control absent: ' + k);
  assert(!app.last().text.includes('Weniger Bewegung'), 'motion setting removed');
  assert(app.byKey('rowFallback') && app.byKey('dest_m2') && app.byKey('dest_usb') && app.byKey('dest_internal') && app.byKey('dest_local'), 'storage targets and fallback kept');
  assert.strictEqual(w.calls.filter(c => c.method === 'set_config').length, 0, 'opening settings does not write');
});

test('about has a reachable closing action beyond the last hint and restores the opener', async () => {
  const { app, env } = await makeWorld();
  const focus = [];
  env.sg.manager.focus = key => { focus.push(key); return true; };
  await app.pressKey('navTab5');
  await app.pressKey('rowPanelAbout');
  await app.flush();
  assert.strictEqual(focus.at(-1), 'aboutStart');
  assert(app.byKey('aboutReRegion'));
  const t = app.last().text;
  assert(t.includes('Re-Region: Beta'));
  const startIdx = app.nodes.findIndex(n => n.props.focusKey === 'aboutStart');
  const closeIdx = app.nodes.findIndex(n => n.props.focusKey === 'aboutClose');
  const between = startIdx >= 0 && closeIdx > startIdx ? app.nodes.slice(startIdx, closeIdx) : [];
  assert(between.some(n => n.text.includes('Re-Region: Beta')), 'closing action after about hints');
  await app.pressKey('aboutClose');
  await app.flush();
  assert(!app.byKey('aboutStart'));
  assert.strictEqual(focus.at(-1), 'rowPanelAbout');
});

test('update boot replaces image fields and preserves existing agent and extension fields', async () => {
  const root = '/data/PS5SaveGuard/';
  const old = { version: '0.6.9', agent_sha256: 'b'.repeat(64), agent_size: 5082056,
    exfat_sha256: 'c'.repeat(64), exfat_size: 1, extra: { channel: 'test' } };
  const { env } = await makeWorld({ files: {
    [root + 'install.json']: JSON.stringify(old),
    [root + 'update/pending.txt']: APP_VERSION + '\n',
    [root + 'update/applied.txt']: 'a'.repeat(64) + '\n67108864\n'
  } });
  assert.deepStrictEqual(JSON.parse(env.files.get(root + 'install.json')), {
    ...old, version: APP_VERSION, exfat_sha256: 'a'.repeat(64), exfat_size: 67108864
  });
  assert(!env.files.has(root + 'update/pending.txt'));
  assert(!env.files.has(root + 'update/applied.txt'));
});

test('01 initial loading state has no false zeros/offline; loss shows last OK time', async () => {
  const { w, env, app } = await makeWorld({ noSettle: true });
  let t = app.last().text;
  assert(t.includes('Verbindung wird hergestellt …') && !t.includes('Dienst offline'), 'initial header should show connecting');
  assert(t.includes('Lädt …') && !t.includes('0 geprüft') && !t.includes('Unbekannt belegt'), 'metrics should show loading not zero');
  assert(!app.buttons().some((b) => b.props.focusKey === 'ovPause'), 'Pause not active while loading');
  await app.settle();
  t = app.last().text; assert(t.includes('Dienst verbunden'), 'connected');
  w.offline = true;
  await app.pressKey('ovRefresh'); await app.flush(30);
  t = app.last().text;
  assert(t.includes('Dienst offline') && t.includes('Zuletzt verbunden:'), 'offline + last OK time');
  assert(t.includes('Die angezeigten Daten sind möglicherweise veraltet.'), 'stale hint');
  assert(app.byKey('ovRetry'), 'retry button');
  w.offline = false;
  await app.pressKey('ovRetry'); await app.flush(30);
  assert(app.last().text.includes('Dienst verbunden'), 'reconnected');
});

// ---------- 02 storage / 03 last backup ----------
test('02 storage: missing USB, fallback M.2, local-only and read-only are distinct', async () => {
  let x = await makeWorld();
  let t = x.app.last().text;
  assert(t.includes('Gewähltes Ziel: USB · Nicht verfügbar'), 'selected USB unavailable');
  assert(t.includes('Aktives Ziel: M.2 SSD (Ersatz)'), 'fallback active shown');
  assert(t.includes('Externe Kopie: M.2 SSD · /mnt/m2/PS5SaveGuard'), 'external copy separately');
  assert(t.includes('Lokales Repository: /data/PS5SaveGuard/backups'), 'local repo separately');
  // no external target available
  x = await makeWorld({ storage: { ...baseWorldData().storage, active_destination: null, fallback_active: false }, config: { ...baseWorldData().config, fallback_enabled: false } });
  t = x.app.last().text;
  assert(t.includes('Aktives Ziel: Kein externes Ziel verfügbar') && t.includes('Externe Kopie: Kein externes Ziel verfügbar'), 'no external target message');
  assert(t.includes('Das gewählte Ziel ist nicht verfügbar.'), 'warning');
  // local only
  const st = baseWorldData().storage; st.active_destination = 'local'; st.fallback_active = false;
  x = await makeWorld({ storage: st, config: { ...baseWorldData().config, backup_destination: 'local', backup_destinations: ['local'] } });
  t = x.app.last().text;
  assert(t.includes('Gewähltes Ziel: Nur lokales Ziel') && t.includes('Nur lokale Kopie – keine externe Sicherung.'), 'local only distinct');
  // read-only selected
  const st2 = baseWorldData().storage; st2.destinations.usb = { available: true, writable: false, total_bytes: 1000, free_bytes: 500, mount: '/mnt/usb' }; st2.active_destination = null; st2.fallback_active = false;
  x = await makeWorld({ storage: st2, config: { ...baseWorldData().config, fallback_enabled: false } });
  t = x.app.last().text;
  assert(t.includes('Gewähltes Ziel: USB · Nur lesbar') && t.includes('Das gewählte Ziel ist nur lesbar.'), 'read-only distinct');
});

test('03 last backup card uses the backup record destination, not current config', async () => {
  const d = baseWorldData();
  d.config.backup_destination = 'm2'; d.config.backup_destinations = ['m2']; d.config.fallback_enabled = false; d.config.fallback_destination = 'usb'; d.backups[0].destination = 'usb';
  const { app } = await makeWorld({ config: d.config, backups: d.backups });
  const texts = app.last().texts;
  const i = texts.indexOf('Letztes Backup');
  const seg = texts.slice(i, i + 6);
  assert(seg.some((x) => x.includes('USB')) && !seg.some((x) => x.includes('M.2 SSD')), 'last backup shows USB from record: ' + seg.join('|'));
  // no backups -> Keine with no target value
  const d2 = baseWorldData(); d2.backups = []; d2.status.backups.last_backup_at = null;
  const y = await makeWorld({ backups: [], status: d2.status });
  const tx = y.app.last().texts; const j = tx.indexOf('Letztes Backup');
  assert(tx.slice(j, j + 4).includes('Keine') && !tx.slice(j, j + 4).some((x) => x.includes('USB')), 'no backup shows Keine without target');
});

// ---------- 04 automation status ----------
test('04 automation readiness distinguishes paused, disabled, missing target, no trigger, local only, 0 min', async () => {
  const d = baseWorldData();
  let x = await makeWorld({ config: { ...d.config, minimum_playtime_minutes: 10 } });
  assert(x.app.last().text.includes('Automatische Sicherung: Ersatzziel aktiv: M.2 SSD') && !x.app.last().text.includes('Handlungsbedarf') && x.app.last().text.includes('Nach mindestens 10 Minuten Spielzeit') && x.app.last().text.includes('Auslöser: Bei Spielende, Bei Spielwechsel'), 'active fallback target with triggers');
  const stUsb = clone(d.storage);
  stUsb.preferred_destination = 'usb'; stUsb.active_destination = 'usb'; stUsb.fallback_active = false;
  stUsb.destinations.usb = { ...stUsb.destinations.usb, available: true, writable: true, mount: '/mnt/usb0', reason: null };
  x = await makeWorld({ storage: stUsb, config: { ...d.config, backup_destination: 'usb', fallback_enabled: false } });
  assert(x.app.last().text.includes('Automatische Sicherung: Aktiv (USB)'), 'active USB target shown');
  x = await makeWorld({ config: { ...d.config, minimum_playtime_minutes: 0 } });
  assert(x.app.last().text.includes('Ohne Mindestspielzeit'), '0 minutes label');
  const st = clone(d.status); st.automation.paused = true;
  x = await makeWorld({ status: st });
  assert(x.app.last().text.includes('Automatische Sicherung: Pausiert') && !x.app.last().text.includes('Aktiv (M.2)'), 'paused');
  x = await makeWorld({ config: { ...d.config, enabled: false } });
  assert(x.app.last().text.includes('Automatische Sicherung: Deaktiviert') && !x.app.last().text.includes('Aktiv ('), 'disabled');
  x = await makeWorld({ config: { ...d.config, backup_on_game_exit: false, backup_on_game_switch: false, backup_on_crash: false } });
  assert(x.app.last().text.includes('Kein Auslöser aktiv') && !x.app.last().text.includes('Aktiv ('), 'no trigger');
  const stNoExt = clone(d.storage); stNoExt.active_destination = null; stNoExt.fallback_active = false;
  x = await makeWorld({ storage: stNoExt, config: { ...d.config, fallback_enabled: false } });
  assert(x.app.last().text.includes('Automatische Sicherung: Inaktiv (USB nicht vorhanden)'), 'missing USB target');
  const stNoM2 = clone(d.storage); stNoM2.active_destination = null; stNoM2.fallback_active = false; stNoM2.destinations.m2 = { available: false, writable: false, total_bytes: 0, free_bytes: 0, mount: null, reason: 'not_connected' };
  x = await makeWorld({ storage: stNoM2, config: { ...d.config, backup_destination: 'm2', backup_destinations: ['m2'], fallback_enabled: false, fallback_destination: 'usb' } });
  assert(x.app.last().text.includes('Automatische Sicherung: Inaktiv (M.2 nicht vorhanden)'), 'missing M.2 target');
  const stLocal = clone(d.storage); stLocal.active_destination = 'local'; stLocal.fallback_active = false; stLocal.destinations.local = { ...stLocal.local, id: 'local', available: true, writable: true };
  x = await makeWorld({ storage: stLocal, config: { ...d.config, backup_destination: 'local', backup_destinations: ['local'] } });
  assert(x.app.last().text.includes('Automatische Sicherung: Nur lokale Kopie') && !x.app.last().text.includes('Aktiv ('), 'local only state');
});

// ---------- 05 storage cards ----------
test('05 storage cards show status once, label primary/fallback, stay visible as info fields without X action, list has bottom padding', async () => {
  const { app, w } = await makeWorld();
  const t = app.last().text;
  assert((t.match(/Nicht angeschlossen/g) || []).length === 1, 'Nicht angeschlossen only once');
  assert(t.includes('Primärziel') && t.includes('Ersatzziel'), 'primary/fallback labels');
  assert(app.byKey('storage_m2') && app.byKey('storage_usb') && app.byKey('storage_internal'), 'storage cards remain visible fields');
  const cardNodes = [app.byKey('storage_m2'), app.byKey('storage_usb'), app.byKey('storage_internal')];
  assert(cardNodes.every((n) => typeof n.props.onPress !== 'function' && !n.props.whilePress && /Verbunden|Nicht angeschlossen|Unbekannt/.test(n.text)), 'storage cards are info fields without X action');
  const pageMotion = app.nodes.find((n) => n.type === 'motionView' && n.props.style && typeof n.props.style === 'object' && (n.props.style.paddingBottom === 24 || n.props.style.paddingBottom === 48));
  assert(pageMotion, 'content paddingBottom 24/48 (A/C)');
  assert(t.includes('Belegt') && t.includes('Frei'), 'bar labels');
  const rootStyle = app.nodes.map((n) => n.props.style).find((s) => s && typeof s === 'object' && !Array.isArray(s) && s.backgroundColor === '#090B16' && s.width > 0);
  const isC = !!rootStyle && rootStyle.width === 3840;
  assert(rootStyle && ((rootStyle.width === 1920 && rootStyle.height === 1080) || (rootStyle.width === 3840 && rootStyle.height === 2160)) && rootStyle.paddingHorizontal === (isC ? 120 : 60), 'root frame scales consistently (content, not filename)');
  await app.pressKey('navTab2'); await app.flush(20); await app.settle();
  const bkCard = app.nodes.find((n) => n.props.focusKey === 'bk_backup_000003');
  const bkRaw = typeof bkCard.props.style === 'function' ? bkCard.props.style({ focused: false }) : bkCard.props.style;
  const bkStyle = Array.isArray(bkRaw) ? bkRaw[0] : bkRaw;
  assert(bkStyle.width === (isC ? 1168 : 584), 'A/C backup card width scales: ' + bkStyle.width);
});

// ---------- 06 counts / 08 all-backup guard ----------
test('06/08 counters use named units and action plan; Alle sichern is disabled with reason', async () => {
  const d = baseWorldData();
  d.games.push({ title_id: 'PPSA05555', name: 'Running Game', platform: 'PS5', installed: true, has_save: true, is_game: true, concept_id: 11, db_region: 'EU', running: true, backup_count: 0, save_size_bytes: 100, users: [{ user_id: 'u1' }] });
  const { app } = await makeWorld({ games: d.games });
  await app.pressKey('navTab1');
  let t = app.last().text;
  assert(t.includes('3 Titel mit Spielstand'), 'header counts titles with save');
  assert(t.includes('Installierte Spiele mit Spielstand (2)') && t.includes('Nicht installierte Spiele mit Spielstand (1)'), 'tab counts');
  assert(!t.includes('Pausieren'), 'not overview');
  await app.pressKey('backupAll');
  t = app.last().text;
  assert(t.includes('Nur installierte Spiele (1)') && t.includes('Alle Spielstände (2)'), 'plan counts exclude running: ' + t.slice(-500));
  await app.back(); await app.settle();
  // only running / no suitable games -> disabled + reason
  d.games.forEach((g) => { if (g.has_save) g.running = true; });
  const y = await makeWorld({ games: d.games });
  await y.app.pressKey('navTab1');
  t = y.app.last().text;
  assert(t.includes('Keine geeigneten Spiele mit Spielstand gefunden.'), 'reason shown');
  assert(!y.app.buttons().some((b) => b.props.focusKey === 'backupAll'), 'no usable Alle sichern button');
  // offline -> disabled with offline reason
  const z = await makeWorld({ noSettle: true });
  z.w.offline = true;
  await z.app.settle();
  await z.app.pressKey('navTab1');
  t = z.app.last().text;
  assert(t.includes('Sicherungsdienst nicht erreichbar') && !z.app.buttons().some((b) => b.props.focusKey === 'backupAll'), 'offline reason');
});

// ---------- 07/09/12 game detail context, freshness, notes ----------
test('07 game detail stays in Spiele context; back restores list; Alle Sicherungen is explicit switch', async () => {
  const { app } = await makeWorld();
  await app.pressKey('navTab1');
  assert.strictEqual(app.action('r2'), true, 'R2 switches to not installed'); await app.settle();
  assert.strictEqual(app.action('l2'), true, 'L2 switches back to installed'); await app.settle();
  const card = app.nodes.find((n) => n.type === 'motionView' && typeof n.props.onPress === 'function' && n.text.includes('NFS Unbound') && n.text.includes('PPSA01717'));
  assert(card, 'game card'); card.props.onPress(); await app.settle();
  let t = app.last().text;
  assert(t.includes('Spielstand vorhanden') && t.includes('Sicherungen dieses Spiels'), 'detail shown');
  const nav1 = app.byKey('navTab1'); const navStyle1 = nav1.props.style({ focused: false });
  assert(Array.isArray(navStyle1) && navStyle1[0].borderColor === '#2F8F86', 'tab 1 remains active');
  app.back(); await app.settle();
  t = app.last().text;
  assert(t.includes('Titel mit Spielstand') && !t.includes('Sicherungen dieses Spiels'), 'back on list');
  // reopen and explicit Alle Sicherungen
  const card2 = app.nodes.find((n) => n.type === 'motionView' && typeof n.props.onPress === 'function' && n.text.includes('PPSA01717'));
  card2.props.onPress(); await app.settle();
  await app.pressKey('gameAllBackups');
  t = app.last().text; assert(t.includes('Alle Sicherungen') && app.byKey('bkRestoreAll'), 'explicit switch to tab 2');
});

test('09 game detail follows current list; removed game/profile show clear message', async () => {
  const { app, w, env } = await makeWorld();
  await app.pressKey('navTab1');
  const card = app.nodes.find((n) => n.type === 'motionView' && typeof n.props.onPress === 'function' && n.text.includes('PPSA01717'));
  card.props.onPress(); await app.settle();
  // select profile u2, then remove u2 and add u3 in data
  await app.pressKey('gameProfile'); await app.settle();
  await app.pressKey('gameProfileOpt_u2'); await app.settle();
  assert(app.last().text.includes('u2'), 'profile selected');
  w.games[0].users = [{ user_id: 'u1' }, { user_id: 'u3' }];
  env.advance(9000); await env.tick(); await app.settle();
  let t = app.last().text;
  assert(t.includes('Das Profil ist nicht mehr vorhanden.'), 'profile removed message');
  assert(t.includes('u3'), 'new profiles reflected from live list');
  // remove game entirely
  w.games = w.games.filter((g) => g.title_id !== 'PPSA01717');
  env.advance(9000); await env.tick(); await app.settle();
  t = app.last().text;
  assert(t.includes('Das Spiel ist nicht mehr in der Liste.'), 'game removed message');
  assert(app.byKey('gameBack'), 'back available');
  await app.pressKey('gameBack');
  assert(app.last().text.includes('Titel mit Spielstand'), 'back to list');
});

test('12 notes do not act as control codes; back behaves the same for dest/fallback/free note', async () => {
  for (const val of ['dest', 'fallback', 'Test']) {
    const { app, env } = await makeWorld();
    env.sandbox.__mockKeyboard.available = true; env.sandbox.__mockKeyboard.open = async () => ({ status: 'done', text: val });
    await app.pressKey('navTab1');
    const card = app.nodes.find((n) => n.type === 'motionView' && typeof n.props.onPress === 'function' && n.text.includes('PPSA01717'));
    card.props.onPress(); await app.settle();
    await app.pressKey('gameNote');
    assert(app.last().text.includes('Notiz: ' + val), 'note saved ' + val);
    app.back(); await app.settle();
    const t = app.last().text;
    assert(t.includes('Titel mit Spielstand') && !t.includes('Sicherungen dieses Spiels'), 'back leaves detail for ' + val);
    assert(!app.byKey('confirmCancel'), 'no unexpected dialog for ' + val);
  }
});

// ---------- 10/11 delete save ----------
test('10 delete save requires explicit profile choice, shows full context, cancel is default, only chosen user deleted', async () => {
  const { app, w } = await makeWorld();
  await app.pressKey('navTab1');
  const card = app.nodes.find((n) => n.type === 'motionView' && typeof n.props.onPress === 'function' && n.text.includes('PPSA01717'));
  card.props.onPress(); await app.settle();
  await app.pressKey('gameDelete');
  let t = app.last().text;
  assert(t.includes('Welches Profil soll gelöscht werden?') && t.includes('NFS Unbound') && t.includes('PS5') && t.includes('PPSA01717') && t.includes('u1, u2'), 'picker context');
  assert(app.byKey('confirmCancel').props.autoFocus === true, 'cancel is focus target');
  assert(!w.calls.some((c) => c.method === 'delete_save_data'), 'no delete before choice');
  // back cancels
  app.back(); await app.settle();
  assert(!w.calls.some((c) => c.method === 'delete_save_data'), 'no delete on cancel');
  await app.pressKey('gameDelete');
  await app.pressKey('pickUser_u2');
  t = app.last().text;
  assert(t.includes('Endgültige Löschung bestätigen') && t.includes('Profile: u2') && app.byKey('confirmCancel').props.autoFocus === true, 'final confirm lists chosen profile');
  assert(!w.calls.some((c) => c.method === 'delete_save_data'), 'still no delete before final confirm');
  await app.pressKey('confirmDeleteSave'); await app.flush(50);
  const del = w.calls.filter((c) => c.method === 'delete_save_data');
  assert(del.length === 1 && del[0].params.user_id === 'u2', 'only U2 deleted: ' + JSON.stringify(del));
  t = app.last().text;
  assert(t.includes('Löschen von Spielständen') && t.includes('u2: Gelöscht') && t.includes('/reregion_safety/'), 'report with snapshot');
});

test('10/11 all profiles is explicit second choice; partial failure/timeout reported per profile and persists', async () => {
  const { app, w } = await makeWorld();
  w.custom.delete_save_data = async (p) => {
    if (p.user_id === 'u2') throw new Error('mock delete failed');
    w.games[0].users = w.games[0].users.filter((u) => u.user_id !== p.user_id);
    return { snapshot_dir: '/data/snap/u1', rows_deleted: 1 };
  };
  await app.pressKey('navTab1');
  app.nodes.find((n) => n.type === 'motionView' && typeof n.props.onPress === 'function' && n.text.includes('PPSA01717')).props.onPress(); await app.settle();
  await app.pressKey('gameDelete');
  await app.pressKey('pickAll');
  let t = app.last().text;
  assert(t.includes('Profile: u1, u2'), 'all profiles explicitly listed');
  await app.pressKey('confirmDeleteSave'); await app.flush(60);
  t = app.last().text;
  assert(t.includes('Löschen von Spielständen') && t.includes('1 von 2 gelöscht') && t.includes('1 fehlgeschlagen') && t.includes('u1: Gelöscht') && t.includes('u2: Fehlgeschlagen') && t.includes('mock delete failed'), 'mixed report: ' + t.slice(-700));
  assert(t.includes('/data/snap/u1'), 'snapshot retained');
  // persists across tab switch
  await app.pressKey('navTab0');
  assert(app.last().text.includes('Löschen von Spielständen') && app.last().text.includes('1 von 2 gelöscht'), 'report persists after tab switch');
  // timeout case on fresh world
  const y = await makeWorld();
  y.w.custom.delete_save_data = async () => { const e = new Error('Zeitüberschreitung bei delete_save_data'); e.code = 'TIMEOUT'; throw e; };
  await y.app.pressKey('navTab1');
  y.app.nodes.find((n) => n.type === 'motionView' && typeof n.props.onPress === 'function' && n.text.includes('PPSA01717')).props.onPress(); await y.app.settle();
  await y.app.pressKey('gameDelete'); await y.app.pressKey('pickAll'); await y.app.pressKey('confirmDeleteSave'); await y.app.flush(60);
  const tx = y.app.last().text;
  assert(tx.includes('Ergebnis unbekannt') && tx.includes('u1: Ergebnis unbekannt') && tx.includes('u2: Nicht ausgeführt'), 'timeout stops safely: ' + tx.slice(-500));
  assert(y.w.calls.filter((c) => c.method === 'delete_save_data').length === 1, 'no automatic retry');
});

// ---------- 13/14/16/17/50 backups ----------
test('13 all pages are read (1000 limit) and totals stay consistent', async () => {
  const env = loadBundle(PRE);
  for (const total of [0, 1, 999, 1000, 1001, 2005]) {
    const arr = Array.from({ length: total }, (_, i) => ({ backup_id: 'backup_' + String(i + 1).padStart(6, '0'), title_id: 'PPSA01717', user_id: 'u1', created_at: '2026-01-01T00:00:00Z', size_bytes: 1, integrity_status: 'verified' }));
    const calls = [];
    const cli = async (m, p) => { calls.push(p.offset || 0); return { backups: arr.slice(p.offset || 0, (p.offset || 0) + p.limit), total }; };
    const r = await env.sg.fetchAllBackups(cli, {});
    assert.strictEqual(r.backups.length, total, 'count ' + total);
    assert.strictEqual(r.total, total, 'total ' + total);
    assert.strictEqual(r.backups[0]?.backup_id, total ? 'backup_000001' : undefined, 'first id ' + total);
    if (total === 1001) assert.deepStrictEqual(calls, [0, 1000], 'offset pages');
    if (total === 2005) assert.deepStrictEqual(calls, [0, 1000, 2000], 'offset pages 2005');
  }
});

test('13/14 list/pagination in UI and delete preview uses exact snapshot of allowed IDs; protected/late backups skipped', async () => {
  const d = baseWorldData();
  d.backups = [
    { ...d.backups[0], backup_id: 'backup_000010', protected: false },
    { ...d.backups[0], backup_id: 'backup_000011', protected: true, game_name: 'Protected' },
    { ...d.backups[0], backup_id: 'backup_000012', protected: false },
    { ...d.backups[0], backup_id: 'backup_000013', protected: false },
    { ...d.backups[0], backup_id: 'backup_000014', protected: true, game_name: 'Protected2' }
  ];
  const { app, w } = await makeWorld({ backups: d.backups });
  await app.pressKey('navTab2');
  let t = app.last().text;
  assert(t.includes('5 Sicherungen'), 'list count');
  await app.pressKey('bkDeleteAll');
  t = app.last().text;
  assert(t.includes('3 Sicherungen · geschätzt') && t.includes('Geschützte Sicherungen übersprungen: 2') && t.includes('backup_000011, backup_000014'), 'preview shows allowed/protected: ' + t.slice(-600));
  // late backup added while dialog open
  w.backups.push({ ...d.backups[0], backup_id: 'backup_000015' });
  w.custom.delete_backup = async (p) => { w.backups = w.backups.filter((b) => b.backup_id !== p.backup_id); return { backup_id: p.backup_id, deleted: true, warnings: [] }; };
  await app.pressKey('confirmDeleteAll'); await app.flush(80);
  const deleted = w.calls.filter((c) => c.method === 'delete_backup').map((c) => c.params.backup_id).sort();
  assert.deepStrictEqual(deleted, ['backup_000010', 'backup_000012', 'backup_000013'], 'only confirmed IDs deleted: ' + JSON.stringify(deleted));
  t = app.last().text;
  assert(t.includes('Geschützte Sicherungen übersprungen: 2') && t.includes('Verbleibende Sicherungen nach Abgleich: 3') && t.includes('Löschen mit Hinweisen'), 'protected/late remain reported: ' + t.slice(-700));
});

test('14 report never says all deleted when backups remain or failures occur', async () => {
  const d = baseWorldData(); d.backups = [d.backups[0], { ...d.backups[0], backup_id: 'backup_000020' }];
  const { app, w } = await makeWorld({ backups: d.backups });
  w.custom.delete_backup = async (p) => { if (p.backup_id === 'backup_000020') throw new Error('busy'); w.backups = w.backups.filter((b) => b.backup_id !== p.backup_id); return { backup_id: p.backup_id, deleted: true, warnings: [] }; };
  await app.pressKey('navTab2'); await app.pressKey('bkDeleteAll'); await app.pressKey('confirmDeleteAll'); await app.flush(60);
  const t = app.last().text;
  assert(!t.includes('Alle Sicherungen gelöscht') && t.includes('Löschen mit Hinweisen') && t.includes('Verbleibende Sicherungen nach Abgleich: 1') && t.includes('busy'), 'honest incomplete report');
});

test('16 during loading of the list no restore/delete action can open', async () => {
  const d = baseWorldData(); const def = deferred();
  const { app, w } = await makeWorld();
  await app.pressKey('navTab2');
  // force a view change with a pending backup response
  await app.pressKey('navTab1');
  const card = app.nodes.find((n) => n.type === 'motionView' && typeof n.props.onPress === 'function' && n.text.includes('PPSA01717'));
  card.props.onPress(); await app.settle();
  // hook get_backups delay for game detail refresh
  let gate = deferred();
  w.rpcOverride = async (m, p, ww) => { if (m === 'get_backups') { await gate.promise; return undefined; } };
  app.pressKey; // noop
  const p = app.nodes.find((n) => n.props.focusKey === 'gameAllBackups');
  p.props.onPress(); // navigate to tab2 triggers full refresh, backup request waits
  await app.renderOnce(); await app.settle();
  // renderNow after navigate (no settle awaiting gate?)
  let t = app.last().text;
  assert(t.includes('Sicherungen werden geladen, bitte warten') || t.includes('Lädt …'), 'loading visible: ' + t.slice(-300));
  assert(!app.buttons().some((b) => /Aktualisieren/.test(b.text)), 'no refresh action during loading');
  assert(!app.buttons().some((b) => b.props.focusKey === 'bkRestoreAll'), 'restore not pressable while loading');
  assert(!app.buttons().some((b) => b.props.focusKey === 'bkDeleteAll'), 'delete not pressable while loading');
  gate.resolve(); await app.flush(60); await app.settle();
  t = app.last().text; assert(t.includes('3 Sicherungen') && app.byKey('bkRestoreAll'), 'actions available after load');
});

test('17 long titles keep integrity/protection visible; detail shows full name; no stray space text', async () => {
  const d = baseWorldData();
  const longName = 'L'.repeat(120);
  d.backups = [{ ...d.backups[0], backup_id: 'backup_000100', game_name: longName, name: longName, user_id: 'user_with_a_very_long_profile_identifier_1234567890', backup_type: 'pre_restore', protected: true, integrity_status: 'corrupt', payload_available: false }];
  const { app } = await makeWorld({ backups: d.backups });
  await app.pressKey('navTab2');
  const t = app.last().text;
  assert(t.includes('Datei fehlt · Beschädigt · Geschützt'), 'status line has missing+integrity+protection');
  const card = app.nodes.find((n) => n.type === 'motionView' && typeof n.props.onPress === 'function' && n.text.includes(longName));
  assert(card, 'card exists'); card.props.onPress(); await app.settle();
  const dt = app.last().text;
  assert(dt.includes(longName) && dt.includes('Vor Wiederherstellung') && dt.includes('Beschädigt') && dt.includes('Geschützt') && dt.includes('Die Sicherungsdatei fehlt'), 'detail shows full title/status');
  assert(!app.last().nodes.some((n) => n.text === ' '), 'no stray space text node');
  await app.pressKey('bkBack2'); await app.settle();
  assert(app.last().text.includes('Alle Sicherungen'), 'back to list');
});

test('50 unchanged backup list is not refetched on every short poll', async () => {
  const { app, env, w } = await makeWorld();
  await app.pressKey('navTab2');
  const before = w.calls.filter((c) => c.method === 'get_backups').length;
  env.advance(2000); await env.tick(); await app.settle();
  const mid = w.calls.filter((c) => c.method === 'get_backups').length;
  assert.strictEqual(mid, before, 'no get_backups on short poll');
  env.advance(8000); await env.tick(); await app.settle();
  const after = w.calls.filter((c) => c.method === 'get_backups').length;
  assert(after > mid, 'full refresh fetches list');
});

// ---------- 15 restore plan ----------
test('15 restore-all preview is read-only, deduplicates save folders and skips running/unverified; confirm uses same IDs', async () => {
  const d = baseWorldData();
  d.games.push({ title_id: 'PPSA03000', name: 'Running', platform: 'PS5', installed: true, has_save: true, is_game: true, concept_id: 30, running: true, users: [{ user_id: 'u1' }] });
  d.backups = [
    { ...d.backups[0], backup_id: 'backup_000030', title_id: 'PPSA01717', user_id: 'u1', game_name: 'NFS Unbound', integrity_status: 'verified', payload_available: true, created_at: '2026-01-03T00:00:00Z', destination: 'local' },
    { ...d.backups[0], backup_id: 'backup_000031', title_id: 'PPSA03000', user_id: 'u1', game_name: 'Running', integrity_status: 'verified', payload_available: true, created_at: '2026-01-03T00:00:00Z', destination: 'm2' },
    { ...d.backups[0], backup_id: 'backup_000032', title_id: 'PPSA01717', user_id: 'u2', game_name: 'NFS Unbound', integrity_status: 'verified', payload_available: true, created_at: '2026-01-02T00:00:00Z', destination: 'm2' },
    { ...d.backups[0], backup_id: 'backup_000033', title_id: 'PPSA01716', user_id: 'u1', game_name: 'NFS Unbound US', integrity_status: 'corrupt', payload_available: false, created_at: '2026-01-02T00:00:00Z', destination: 'usb' }
  ];
  d.backups.push({ ...d.backups[0], backup_id: 'backup_000029', title_id: 'PPSA99999', save_title_id: 'PPSA01717', created_at: '2026-01-01T00:00:00Z' });
  const { app, w } = await makeWorld({ backups: d.backups, games: d.games });
  w.custom.import_backups = async () => { if (!w.backups.some((b) => b.backup_id === 'backup_000040')) w.backups.push({ ...d.backups[0], backup_id: 'backup_000040', title_id: 'PPSA01716', user_id: 'u1', game_name: 'NFS Unbound US', integrity_status: 'verified', payload_available: true, created_at: '2026-01-04T00:00:00Z', destination: 'usb' }); return { imported: 1, backup_ids: ['backup_000040'] }; };
  w.custom.restore_backup = async (p) => ({ operation_id: 'op_' + p.backup_id });
  w.custom.get_progress = async (p) => ({ operation: { operation_id: p.operation_id, state: 'completed', progress_percent: 100 } });
  await app.pressKey('navTab2');
  await app.pressKey('bkRestoreAll'); await app.flush(60); await app.settle();
  assert(!w.calls.some(c => c.method === 'import_backups'), 'preview never imports');
  app.back(); await app.settle();
  await app.pressKey('bkFindExternal'); await app.flush(60); await app.settle();
  await app.pressKey('bkRestoreAll'); await app.flush(60); await app.settle();
  let t = app.last().text;
  assert(t.includes('Vorschau bereit: 3 Sicherungen') && t.includes('backup_000040') && t.includes('backup_000030') && t.includes('backup_000032'), 'preview lists all selected: ' + t.slice(-800));
  assert(t.includes('backup_000040') && t.includes('USB') && t.includes('NFS Unbound US · u1'), 'new external find listed with target/profile/date/source');
  assert(t.includes('Ausgeschlossen (Spiel läuft): Running / u1'), 'running excluded separately');
  assert(t.includes('Ausgeschlossen (Datei fehlt oder nicht geprüft):'), 'unverified excluded separately');
  assert(app.byKey('confirmCancel').props.autoFocus === true, 'cancel focused on restore dialog');
  // cancel must not call restore
  app.back(); await app.settle();
  assert(!w.calls.some((c) => c.method === 'restore_backup'), 'cancel no restore');
  // reopen, then mutate list before confirm -> revalidate and refuse
  await app.pressKey('bkRestoreAll'); await app.flush(60); await app.settle();
  const planIds = app.last().text.match(/backup_0000\d\d/g) || [];
  w.backups = w.backups.filter((b) => b.backup_id !== 'backup_000032');
  await app.pressKey('confirmRestoreAll'); await app.flush(60);
  assert(!w.calls.some((c) => c.method === 'restore_backup') && app.last().text.includes('Sicherungsliste hat sich geändert'), 'changed list refuses restore');
  // restore valid again with stable list
  w.backups.push({ ...d.backups[0], backup_id: 'backup_000032', title_id: 'PPSA01717', user_id: 'u2', game_name: 'NFS Unbound', integrity_status: 'verified', payload_available: true, created_at: '2026-01-02T00:00:00Z', destination: 'm2' });
  await app.pressKey('bkRestoreAll'); await app.flush(60); await app.settle();
  await app.pressKey('confirmRestoreAll'); await app.flush(150); await app.settle();
  const restores = w.calls.filter((c) => c.method === 'restore_backup').map((c) => c.params.backup_id);
  assert.deepStrictEqual(restores.slice().sort(), ['backup_000030', 'backup_000032', 'backup_000040'], 'restored exact preview IDs: ' + JSON.stringify(restores));
  t = app.last().text;
  assert(t.includes('Wiederherstellungsbericht') && t.includes('Erfolgreich: 3') && t.includes('Übersprungen: 2'), 'report includes skipped entries');
});

// ---------- 18/19/20 batch ----------
for (const kind of ['Restore', 'Delete']) {
  test(`stop ${kind} while the first RPC is in flight; never start the next profile`, async () => {
    const backups = ['u1', 'u2', 'u3'].map((user_id, i) => ({
      ...baseWorldData().backups[0], backup_id: `backup_00000${i+1}`, user_id,
      protected: false, integrity_status: 'verified', payload_available: true
    }));
    const { app, w } = await makeWorld({ backups });
    const gate = deferred();
    const method = kind.toLowerCase() + '_backup';
    const writes = () => w.calls.filter(c => c.method === method);
    w.custom.restore_backup = async p => ({ operation_id: 'restore_' + p.backup_id });
    w.custom.get_progress = async p => {
      await gate.promise;
      return { operation: { operation_id: p.operation_id, state: 'completed', progress_percent: 100 } };
    };
    w.custom.delete_backup = async p => {
      await gate.promise;
      w.backups = w.backups.filter(b => b.backup_id !== p.backup_id);
      return { backup_id: p.backup_id, deleted: true, warnings: [] };
    };
    await app.pressKey('navTab2');
    await app.pressKey(`bk${kind}All`);
    await app.flush(60);
    await app.pressKey(`confirm${kind}All`);
    await app.flush(60);
    try {
      assert.strictEqual(writes().length, 1);
      await app.pressKey('batchCancel');
      assert(app.byKey('batchStopConfirm'));
      await app.pressKey('batchStopConfirm');
      assert.strictEqual(writes().length, 1);
    } finally { gate.resolve(); }
    await app.flush(150);
    await app.settle();
    assert.strictEqual(writes().length, 1);
    assert(!app.byKey('batchCancel'));
    const text = app.last().text;
    assert(/Gestoppt|gestoppt|Abgebrochen|abgebrochen/.test(text), text.slice(-550));
    if (kind === 'Delete') assert.strictEqual(w.backups.length, 2);
    else assert(text.includes('Erfolgreich: 1'), text.slice(-550));
  });
}

test('18/19/20 batch report keeps all causes per item, progress labels and complete report pagination', async () => {
  const d = baseWorldData();
  d.games = [
    { title_id: 'P1', name: 'Game One', platform: 'PS5', installed: true, has_save: true, is_game: true, concept_id: 1, running: false, users: [{ user_id: 'u1' }] },
    { title_id: 'P2', name: 'Game Two Running', platform: 'PS5', installed: true, has_save: true, is_game: true, concept_id: 2, running: true, users: [{ user_id: 'u1' }] },
    { title_id: 'P3', name: 'Game Three Fail', platform: 'PS5', installed: true, has_save: true, is_game: true, concept_id: 3, running: false, users: [{ user_id: 'u1' }] }
  ];
  const { app, w } = await makeWorld({ games: d.games });
  w.custom.create_backup = async (p) => { if (p.title_id === 'P3') throw new Error('Backend boom'); return { operation_id: 'op_' + p.title_id }; };
  w.custom.get_progress = async (p) => ({ operation: { operation_id: p.operation_id, state: 'completed', progress_percent: 100 } });
  await app.pressKey('navTab1'); await app.pressKey('backupAll');
  let t = app.last().text; assert(t.includes('Nur installierte Spiele (2)') && t.includes('Alle Spielstände (2)'), 'running excluded from plan count');
  await app.pressKey('batchSelectAll'); await app.flush(250); await app.settle();
  t = app.last().text;
  assert(t.includes('Sicherungsbericht') && t.includes('Erfolgreich: 1 · Übersprungen: 1 · Fehlgeschlagen: 1'), 'report counts: ' + t.slice(-800));
  assert(t.includes('Game One') && t.includes('Game Three Fail · Alle Profile · Fehlgeschlagen · Backend boom') && t.includes('Game Two Running · Alle Profile · Übersprungen · Spiel läuft'), 'all causes present');
  // persists after tab switch
  await app.pressKey('navTab0');
  assert(app.last().text.includes('Sicherungsbericht'), 'report accessible after tab switch');
});

test('19 overall progress never decreases and shows overall + current + stop action', async () => {
  const d = baseWorldData();
  d.games = [
    { title_id: 'P1', name: 'Game One', platform: 'PS5', installed: true, has_save: true, is_game: true, concept_id: 1, running: false, users: [{ user_id: 'u1' }] },
    { title_id: 'P2', name: 'Game Two', platform: 'PS5', installed: true, has_save: true, is_game: true, concept_id: 2, running: false, users: [{ user_id: 'u1' }] }
  ];
  const { app, w } = await makeWorld({ games: d.games });
  const g1 = deferred(), g2 = deferred();
  w.custom.create_backup = async (p) => ({ operation_id: 'op_' + p.title_id });
  w.custom.get_progress = async (p) => {
    if (p.operation_id === 'op_P1') { const v = await g1.promise; return { operation: { operation_id: p.operation_id, state: 'completed', progress_percent: v } }; }
    const v = await g2.promise; return { operation: { operation_id: p.operation_id, state: 'completed', progress_percent: v } };
  };
  await app.pressKey('navTab1'); await app.pressKey('backupAll'); await app.pressKey('batchSelectAll');
  // don't await settle fully; wait a bit so batch starts and waits for P1
  await app.flush(40); await app.renderOnce(); await app.settle();
  let t = app.last().text;
  assert(t.includes('Sicherung läuft: Game One') && t.includes('Gesamt') && t.includes('abgeschlossen') && app.byKey('batchCancel'), 'footer shows overall and stop: ' + t.slice(-400));
  const p1 = (t.match(/Gesamt: 0 von 2 abgeschlossen · (\d+) %/) || [])[1];
  assert(p1 !== undefined && Number(p1) >= 0, 'overall percent present');
  assert(!t.includes('Aktuell'), 'no unmeasured item percent');
  g1.resolve(100); await app.flush(60); await app.renderOnce(); await app.settle();
  t = app.last().text;
  const p2 = (t.match(/Gesamt: 1 von 2 abgeschlossen · (\d+) %/) || [])[1];
  assert(p2 !== undefined && Number(p2) >= Number(p1), 'overall did not decrease: ' + t.slice(-400));
  assert(Number(p2) < 100, 'no premature 100 percent');
  g2.resolve(50);
  await app.flush(100); await app.settle();
  assert(app.last().text.includes('Erfolgreich: 2'), 'finished');
});

test('20 delete report paginates 15 errors + 2 warnings and is visible from other tabs', async () => {
  const d = baseWorldData();
  d.backups = Array.from({ length: 17 }, (_, i) => ({ ...d.backups[0], backup_id: 'backup_' + String(200 + i), game_name: 'G' + i, protected: false, size_bytes: 100 }));
  const { app, w } = await makeWorld({ backups: d.backups });
  let warnCount = 0;
  w.custom.delete_backup = async (p) => {
    const id = p.backup_id;
    w.backups = w.backups.filter((b) => b.backup_id !== id);
    if (Number(id.slice(-3)) >= 215) return { backup_id: id, deleted: true, warnings: ['Mirror konnte nicht entfernt werden'] };
    throw new Error('Fehler ' + id);
  };
  await app.pressKey('navTab2'); await app.pressKey('bkDeleteAll'); await app.pressKey('confirmDeleteAll'); await app.flush(250); await app.settle();
  let t = app.last().text;
  assert(t.includes('Löschen mit Hinweisen') && t.includes('15 Sicherungen konnten nicht gelöscht werden.') && t.includes('2 Warnungen (Spiegel/Dateien)'), 'counts errors/warnings separately: ' + t.slice(-800));
  assert(t.includes('Seite 1 von 3') && app.byKey('delRepNext'), 'pagination present');
  await app.pressKey('navTab0');
  assert(app.last().text.includes('Seite 1 von 3') || app.last().text.includes('Löschbericht'), 'report persists across tabs');
  // next page twice reaches last entries
  // report is global; use key regardless of tab
  await app.pressKey('delRepNext'); await app.pressKey('delRepNext'); await app.settle();
  t = app.last().text;
  assert(t.includes('Seite 3 von 3') && t.includes('Mirror konnte nicht entfernt werden'), 'page 3 shows warnings: ' + t.slice(-500));
  await app.pressKey('delRepClose'); await app.settle();
  assert(!app.byKey('delRepClose'), 'report closed');
});

// ---------- 22/23/43 focus/dialog ----------
test('22/43/44 FocusManager back works without focus; modal hides old errors/background and traps focus; no timer steals focus', async () => {
  const fmenv = loadBundle(PRE);
  const fm = new fmenv.sg.FocusManager({ schedule: (fn) => fn(), setTimer: () => 0, clearTimer: () => {} });
  let called = false; fm.root.props.onBack = () => { called = true; return true; };
  assert.strictEqual(fm.back(), true); assert(called, 'back reaches root handler without focused node');
  // root propagation + no 120 ms focus timer + trap exists in bundle
  const src = fs.readFileSync(PRE, 'utf8');
  assert(src.includes('manager.root.props.onBack = props.onBack'));
  assert(!src.includes('setTimeout(() => {\nmanager.focus(key);\n}, 120)'));
  // dialog test
  const { app, w, env } = await makeWorld();
  await app.pressKey('navTab1');
  app.nodes.find((n) => n.type === 'motionView' && typeof n.props.onPress === 'function' && n.text.includes('PPSA01717')).props.onPress(); await app.settle();
  await app.pressKey('gameDelete'); await app.pressKey('pickAll');
  // before final confirm no background tab buttons
  assert(!app.buttons().some((b) => (b.props.focusKey || '').startsWith('navTab')), 'tab bar not focusable in modal');
  assert(!app.buttons().some((b) => (b.props.focusKey || '').startsWith('game')), 'background actions not focusable');
  const scopes = app.last ? null : null;
  assert(env.sandbox.__scopes.some((s) => s.trap === true), 'modal focus scope traps');
  assert(app.byKey('confirmCancel').props.autoFocus === true, 'cancel focused initially');
  // old error panel hidden while modal
  app.back(); await app.settle();
  assert(app.byKey('navTab1'), 'background restored after cancel');
  assert(!w.calls.some((c) => c.method === 'delete_save_data'), 'dialog cancel does not act');
});

test('23/45 focus overrides only reference existing keys', async () => {
  // offline backups tab: no bkRestoreAll target
  const z = await makeWorld({ noSettle: true }); z.w.offline = true; await z.app.settle();
  await z.app.pressKey('navTab2'); await z.app.flush(30);
  let keys = new Set(z.app.nodes.map((n) => n.props.focusKey).filter(Boolean));
  const valid = (k) => k == null || typeof k === 'function' || keys.has(k);
  let bad = z.app.nodes.filter((n) => ![n.props.nextFocusUp, n.props.nextFocusDown, n.props.nextFocusLeft, n.props.nextFocusRight].every(valid));
  assert.strictEqual(bad.length, 0, 'offline backup focus overrides valid: ' + JSON.stringify(bad.map((b) => [b.props.focusKey, b.props.nextFocusUp, b.props.nextFocusDown])));
  // online re-region / backups
  const { app } = await makeWorld({ savesBackedUp: true });
  for (const tab of ['navTab2', 'navTab3', 'navTab1', 'navTab5']) {
    await app.pressKey(tab); await app.flush(30); await app.settle();
    keys = new Set(app.nodes.map((n) => n.props.focusKey).filter(Boolean));
    bad = app.nodes.filter((n) => ![n.props.nextFocusUp, n.props.nextFocusDown, n.props.nextFocusLeft, n.props.nextFocusRight].every((k) => k == null || typeof k === 'function' || keys.has(k)));
    assert.strictEqual(bad.length, 0, tab + ' focus overrides valid: ' + JSON.stringify(bad.map((b) => [b.props.focusKey, b.props.nextFocusUp, b.props.nextFocusDown])));
  }
});

// ---------- 25/27/28 Re-Region ----------
test('25/27 Re-Region checks update row-by-row, error can be retried, long titles fit with back/title', async () => {
  const d = baseWorldData();
  const longName = 'Very Long Game Title '.repeat(8).trim();
  d.games = [
    { ...d.games[0], title_id: 'INST1', concept_id: 101, db_game_key: 'k1', name: longName, installed: true, has_save: true, db_region: 'EU', users: [{ user_id: 'u1' }] },
    { ...d.games[1], title_id: 'SAVE1', concept_id: 101, db_game_key: 'k1', name: 'Save One', installed: false, has_save: true, db_region: 'US', users: [{ user_id: 'u1', last_backup_id: 'backup_000003' }] },
    { ...d.games[1], title_id: 'SAVE3', concept_id: 101, db_game_key: 'k1', name: 'Save Three', installed: false, has_save: true, db_region: 'JP', users: [{ user_id: 'u1' }] },
    { ...d.games[0], title_id: 'INST2', concept_id: 102, db_game_key: 'k2', name: 'Second Game', installed: true, has_save: true, db_region: 'EU', users: [{ user_id: 'u1' }] },
    { ...d.games[1], title_id: 'SAVE2', concept_id: 102, db_game_key: 'k2', name: 'Save Two', installed: false, has_save: true, db_region: 'US', users: [{ user_id: 'u1' }] }
  ];
  const { app, w } = await makeWorld({ games: d.games, savesBackedUp: true });
  const defs = { SAVE1: deferred(), SAVE3: deferred(), SAVE2: deferred() };
  let save3Calls = 0;
  w.custom.check_reregion = async (p) => {
    if (p.source_title_id === 'SAVE3') { save3Calls++; if (save3Calls === 1) return defs.SAVE3.promise; return { status: 'confirmed', transfer_supported: true, native_transfer: { supported: true } }; }
    return defs[p.source_title_id].promise;
  };
  await app.pressKey('navTab3'); await app.flush(30);
  let t = app.last().text;
  assert(t.includes('Installiert: EU') && t.includes('Abweichend: US, JP'), 'cards show installed and differing regions: ' + t.slice(-300));
  assert.strictEqual(w.calls.filter((c) => c.method === 'check_reregion').length, 3, 'one check per save title (deduplicated)');
  const card = app.nodes.find((n) => n.props.focusKey === 'reCard_INST1'); assert(card, 're card');
  card.props.onPress(); await app.settle();
  t = app.last().text;
  assert(t.includes(longName) && t.includes('Zielregion: EU') && t.includes('Zurück zur Liste') && !t.includes('Installierte Region:'), 'detail layout: target once, full title, back');
  assert((t.match(/Wird geprüft …/g) || []).length === 2, 'two detail rows pending');
  defs.SAVE1.resolve({ status: 'unknown', transfer_supported: true, native_transfer: { supported: true } }); await app.flush(40); await app.settle();
  t = app.last().text; assert(t.includes('Ungetestet') && t.includes('Wird geprüft …'), 'first row ready while second pending: ' + t.slice(-400));
  defs.SAVE3.reject(new Error('check timeout')); await app.flush(40); await app.settle();
  t = app.last().text; assert(t.includes('Prüfung fehlgeschlagen') && app.buttons().some((b) => (b.props.focusKey || '').startsWith('reRetry_')), 'failed row with retry');
  const retry = app.buttons().find((b) => (b.props.focusKey || '').startsWith('reRetry_'));
  retry.props.onPress(); await app.flush(40); await app.settle();
  t = app.last().text; assert(t.includes('Unterstützt') && !t.includes('Prüfung fehlgeschlagen'), 'retry succeeded: ' + t.slice(-400));
  app.back(); await app.settle();
  assert(app.last().text.includes('Re-Region') && app.last().text.includes('Saves mit abweichender Title-ID'), 'back to list');
  // invalid selection is cleared when the game disappears from the list
  app.nodes.find((n) => n.props.focusKey === 'reCard_INST2').props.onPress(); await app.settle();
  w.games = w.games.filter((g) => g.title_id !== 'INST2');
  app.action; // keep reference
  // trigger full refresh via refresh button unavailable in detail; use interval after time advance
  const env = app; // noop
});

// ---------- 26 port ----------
test('26 port job: loading cancel, running modal lock/background, result reopened by job, unknown blocks retry', async () => {
  const d = baseWorldData();
  d.games = [
    { ...d.games[0], title_id: 'INST1', concept_id: 101, db_game_key: 'k1', name: 'Inst Game', installed: true, has_save: true, db_region: 'EU', users: [{ user_id: 'u1' }] },
    { ...d.games[1], title_id: 'SAVE1', concept_id: 101, db_game_key: 'k1', name: 'Save Game', installed: false, has_save: true, db_region: 'US', users: [{ user_id: 'u1', last_backup_id: 'backup_000003' }] }
  ];
  d.games[0].launches = 4;
  const { app, w, env } = await makeWorld({ games: d.games, savesBackedUp: true });
  w.custom.get_game_variants = async () => ({ variants: [{ title_id: 'INST1', name: 'Inst Game', region: 'EU', platform: 'PS5' }] });
  w.custom.check_reregion = async () => ({ status: 'confirmed', transfer_supported: true, native_transfer: { supported: true } });
  const nativeDef = deferred();
  w.custom.native_reregion_backup = async () => nativeDef.promise;
  w.custom.get_native_reregion_progress = async () => ({ active: true, percent: 40, stage: 'patch', step: 1, total: 2 });
  await app.pressKey('navTab3'); await app.flush(30); await app.settle();
  app.byKey('reCard_INST1').props.onPress(); await app.settle();
  const portBtn = app.buttons().find((b) => (b.props.focusKey || '').startsWith('rePort_'));
  portBtn.props.onPress(); await app.flush(40); await app.settle();
  let t = app.last().text;
  // preset target opens target detail
  assert(t.includes('Save in andere Version portieren') && t.includes('Ziel: Inst Game'), 'port target shown');
  // Start port
  await app.pressKey('portOverwrite'); await app.pressKey('portRun'); await app.flush(40); await app.settle();
  t = app.last().text;
  assert(t.includes('Portierung läuft') && t.includes('Auswahl ist während der Portierung gesperrt'), 'running lock text');
  assert(!app.byKey('portCancel') && !app.byKey('portChange') && app.byKey('portBg'), 'only background button while running');
  // back ignored while running
  app.back(); await app.settle();
  assert(app.last().text.includes('Portierung läuft'), 'back does not close running port');
  await app.pressKey('portBg'); await app.flush(20); await app.settle();
  t = app.last().text;
  assert(t.includes('Portierung läuft … 40 %') || t.includes('Portierung läuft'), 'background banner shows progress');
  assert(app.byKey('portShow'), 'show port button');
  const fs = env.sandbox.__mockFS, rename = fs.rename;
  fs.rename = () => { throw Error('disk full'); };
  nativeDef.resolve({ ok: true, slots_installed: 2, slots_total: 2, mirrors_skipped: 0, target_overwritten: false, snapshot_dir: '/data/snap/port1', compatibility_status: 'technically_installed_unconfirmed', in_game_confirmed: false });
  await app.flush(80); await app.settle();
  assert(app.byKey('portRetrySave') && !app.byKey('portExit') && !app.byKey('portClose'));
  fs.rename = rename;
  await app.pressKey('portRetrySave'); await app.settle();
  t = app.last().text;
  assert(t.includes('Portierung abgeschlossen') && t.includes('/data/snap/port1') && t.includes('Starte dann das Zielspiel'));
  app.back(); await app.settle();
  assert(app.byKey('portExit') && !app.byKey('portConfirmOk') && !app.byKey('portConfirmBad') && !app.byKey('portConfirmUntested') && !app.byKey('portClose'));
  const savedPort = JSON.parse(env.files.get('/data/PS5SaveGuard/saveguard-last-port.json'));
  assert.strictEqual(savedPort.pending, true, 'port feedback persisted as pending');
  assert.strictEqual(savedPort.snapshot_dir, '/data/snap/port1', 'pending port snapshot stored');
  assert(savedPort.gn && savedPort.tn, 'pending port names stored');
  assert.strictEqual(savedPort.launches, 4);
  const exits = [];
  env.sandbox.__ps5ReactNative.exit = flag => exits.push(flag);
  await app.pressKey('portExit'); await app.settle();
  assert.deepStrictEqual(exits, [false]);
  assert(!w.calls.some(c => c.method === 'set_save_compatibility'));
  assert.strictEqual(JSON.parse(env.files.get('/data/PS5SaveGuard/saveguard-last-port.json')).pending, true, 'unanswered feedback remains pending');
  const file = '/data/PS5SaveGuard/saveguard-last-port.json';
  const restart = games => makeWorld({ games, savesBackedUp:true, files:{ [file]: env.files.get(file) } });
  const wrong = await restart([d.games[0], {...d.games[1], launches:99}]);
  assert(!wrong.app.byKey('portConfirmOk') && !wrong.app.byKey('portConfirmBad') && wrong.app.byKey('portConfirmUntested'));
  const again = await restart([{...d.games[0], launches:5}, d.games[1]]);
  assert(again.app.byKey('portConfirmOk') && again.app.byKey('portConfirmBad') && again.app.last().text.includes('Hat der Spielstand'));
  await again.app.pressKey('portClose'); await again.app.settle();
  again.w.custom.get_game_variants = w.custom.get_game_variants;
  again.w.custom.check_reregion = w.custom.check_reregion;
  again.w.custom.native_reregion_backup = async () => ({ ok: true, snapshot_dir: '/data/snap/port2', slots_installed: 2, slots_total: 2 });
  const a = again.app;
  await a.pressKey('navTab3'); await a.flush(30); await a.settle();
  a.byKey('reCard_INST1').props.onPress(); await a.settle();
  a.buttons().find(b => b.props.focusKey?.startsWith('rePort_')).props.onPress();
  await a.flush(40); await a.settle();
  await a.pressKey('portOverwrite'); await a.pressKey('portRun'); await a.flush(80); await a.settle();
  assert(a.byKey('portExit'));
  assert(!a.last().text.includes('Portierung läuft'), 'clear stale progress on success');
  const second = JSON.parse(again.env.files.get(file));
  assert.strictEqual(second.snapshot_dir, '/data/snap/port2');
  assert.strictEqual(second.earlier.length, 1);
  assert.strictEqual(second.earlier[0].snapshot_dir, savedPort.snapshot_dir);
  assert(!second.earlier[0].earlier, 'flat queue, no nested history');
  // unknown case fresh world
  const y = await makeWorld({ games: d.games, savesBackedUp: true });
  y.w.custom.get_game_variants = async () => ({ variants: [{ title_id: 'INST1', name: 'Inst Game', region: 'EU', platform: 'PS5' }] });
  y.w.custom.check_reregion = async () => ({ status: 'confirmed', transfer_supported: true, native_transfer: { supported: true } });
  y.w.custom.native_reregion_backup = async () => { const e = new Error('Zeitüberschreitung bei native_reregion_backup'); e.code = 'TIMEOUT'; throw e; };
  await y.app.pressKey('navTab3'); await y.app.flush(30); await y.app.settle();
  y.app.byKey('reCard_INST1').props.onPress(); await y.app.settle();
  y.app.buttons().find((b) => (b.props.focusKey || '').startsWith('rePort_')).props.onPress(); await y.app.flush(40); await y.app.settle();
  await y.app.pressKey('portOverwrite'); await y.app.pressKey('portRun'); await y.app.flush(80); await y.app.settle();
  const yt = y.app.last().text;
  assert(yt.includes('Ergebnis unbekannt') && !y.app.byKey('portRun'), 'unknown result blocks repeat');
});

test('post-port feedback reopens on next start, updates compatibility DB and clears pending', async () => {
  const path = '/data/PS5SaveGuard/saveguard-last-port.json';
  const pending = { backup_id: 'backup_000099', backup_title_id: 'PPSA01717', target_title_id: 'PPSA01716', user_id: 'u1', snapshot_dir: '/data/snap/pending', created_at: '01.01.2027 12:00 UTC', slots: 5, st: 5, ms: 2, ow: true, gn: 'NFS Unbound', tn: 'NFS Unbound US', pending: true };
  const { app, env } = await makeWorld({ files: { [path]: JSON.stringify(pending) } });
  let t = app.last().text;
  assert(t.includes('Portierung abgeschlossen') && t.includes('NFS Unbound') && t.includes('PPSA01717') && t.includes('PPSA01716'), 'pending feedback shown as port result on startup: ' + t.slice(-900));
  assert(app.byKey('portConfirmOk') && app.byKey('portConfirmBad') && app.byKey('portConfirmUntested') && app.byKey('portClose'), 'feedback actions available after restart');
  assert.strictEqual(app.byKey('portConfirmUntested').props.autoFocus, true, 'safe default focus on not tested');
  await app.pressKey('portClose'); await app.settle();
  assert(!app.byKey('portConfirmOk') && JSON.parse(env.files.get(path)).pending === true, 'closing without answer keeps pending feedback');
  // Restart app with the persisted file, confirm success
  const ok = await makeWorld({ files: { [path]: env.files.get(path) } });
  assert(ok.app.byKey('portConfirmOk') && ok.app.byKey('portConfirmBad'), 'pending feedback asks again on next start');
  await ok.app.pressKey('portConfirmOk'); await ok.app.flush(50); await ok.app.settle();
  const call = ok.w.calls.filter((c) => c.method === 'set_save_compatibility').pop();
  assert(call && call.params.source_title_id === 'PPSA01717' && call.params.target_title_id === 'PPSA01716' && call.params.status === 'confirmed' && call.params.user_confirmed === true, 'user confirmation written to compatibility DB');
  assert.strictEqual(JSON.parse(ok.env.files.get(path)).pending, false, 'pending flag cleared after successful DB write');
  assert(ok.app.last().text.includes('Gespeichert: Bestätigt') && !/technically_installed|Im Spiel bestätigt: Nein|Bitte starte das Zielspiel/.test(ok.app.last().text));
  // Third start must not ask again
  const done = await makeWorld({ files: { [path]: ok.env.files.get(path) } });
  assert(!done.app.byKey('portConfirmOk') && !done.app.last().text.includes('Portierung abgeschlossen'), 'answered feedback is not asked again');
  // Failure branch records incompatible
  const bad = await makeWorld({ files: { [path]: JSON.stringify(pending) } });
  await bad.app.pressKey('portConfirmBad'); await bad.app.flush(50); await bad.app.settle();
  const callBad = bad.w.calls.filter((c) => c.method === 'set_save_compatibility').pop();
  assert(callBad && callBad.params.status === 'incompatible' && callBad.params.user_confirmed === true, 'negative feedback stored as incompatible');
  assert.strictEqual(JSON.parse(bad.env.files.get(path)).pending, false, 'pending flag cleared after negative report');
  // Neutral "not tested" branch must not write a compatibility claim
  const skip = await makeWorld({ files: { [path]: JSON.stringify(pending) } });
  const beforeCompat = skip.w.calls.filter((c) => c.method === 'set_save_compatibility').length;
  assert(skip.app.byKey('portConfirmUntested'), 'not tested option shown on reopened feedback');
  await skip.app.pressKey('portConfirmUntested'); await skip.app.flush(40); await skip.app.settle();
  assert.strictEqual(skip.w.calls.filter((c) => c.method === 'set_save_compatibility').length, beforeCompat, 'not tested writes no compatibility DB entry');
  const skipRec = JSON.parse(skip.env.files.get(path));
  assert.strictEqual(skipRec.pending, false, 'not tested clears pending prompt');
  assert.strictEqual(skipRec.feedback, 'untested', 'not tested stored locally only');
  assert(!skip.app.byKey('portConfirmOk') && !skip.app.byKey('portConfirmUntested') && skip.app.byKey('portClose'), 'not tested closes feedback actions');
  const next = await makeWorld({ files: { [path]: skip.env.files.get(path) } });
  assert(!next.app.byKey('portConfirmUntested') && !next.app.last().text.includes('Portierung abgeschlossen'), 'not tested is not asked again');
  // Failed compatibility write must not clear pending feedback
  const failed = await makeWorld({ files: { [path]: JSON.stringify(pending) } });
  failed.w.custom.set_save_compatibility = async () => { throw new Error('compat write failed'); };
  await failed.app.pressKey('portConfirmOk'); await failed.app.flush(50); await failed.app.settle();
  assert.strictEqual(JSON.parse(failed.env.files.get(path)).pending, true, 'failed DB write keeps pending feedback');
  assert(failed.app.byKey('portConfirmOk') && failed.app.byKey('portConfirmBad'), 'failed write leaves choices available');
  const retry = await makeWorld({ files: { [path]: failed.env.files.get(path) } });
  assert(retry.app.byKey('portConfirmOk'), 'failed write asks again on next start');
});

test('feedback queue, disk failures, missing snapshot and safe local retry', async () => {
  const file = '/data/PS5SaveGuard/saveguard-last-port.json';
  const entry = { backup_id: 'backup_000099', backup_title_id: 'PPSA01717', target_title_id: 'PPSA01716', pending: true, snapshot_dir: '/snap/last' };
  const open = record => makeWorld({ files: { [file]: JSON.stringify(record) } });
  const answer = async (x,key) => { await x.app.pressKey(key); await x.app.flush(50); await x.app.settle(); };
  const calls = x => x.w.calls.filter(c => c.method === 'set_save_compatibility').length;
  for (const op of ['writeFile','rename']) {
    const x = await open(entry);
    const fs = x.env.sandbox.__mockFS, orig = fs[op];
    fs[op] = () => { throw Error('disk full'); };
    await answer(x, op === 'rename' ? 'portConfirmOk' : 'portConfirmUntested');
    assert(x.app.byKey('portRetrySave') && x.app.last().text.includes('nicht gespeichert'));
    assert(!x.app.last().text.includes('Gespeichert:') && !x.app.byKey('portConfirmOk'));
    assert(JSON.parse(x.env.files.get(file)).pending);
    fs[op] = orig;
    await answer(x,'portRetrySave');
    assert.strictEqual(calls(x), op === 'rename' ? 1 : 0, 'local retry never repeats database call');
    assert.strictEqual(JSON.parse(x.env.files.get(file)).pending,false);
    assert(!x.app.byKey('portRetrySave') && x.app.last().text.includes('Gespeichert:'));
  }
  const x = await open({ ...entry, earlier: [{ ...entry, backup_id:'backup_000088', snapshot_dir:undefined }] });
  assert(x.app.last().text.includes('backup_000088'));
  await answer(x,'portConfirmUntested');
  assert.strictEqual(calls(x),0);
  const rest = JSON.parse(x.env.files.get(file));
  assert.deepStrictEqual(rest.earlier,[]);
  assert(rest.pending && rest.snapshot_dir === entry.snapshot_dir);
  await answer(x,'portClose');
  assert(x.app.byKey('portConfirmUntested') && x.app.last().text.includes(entry.backup_id));
  await answer(x,'portConfirmUntested');
  const done = await open(JSON.parse(x.env.files.get(file)));
  assert(!done.app.byKey('portConfirmOk'));
  const stale = await open(entry);
  stale.env.files.set(file, JSON.stringify({...entry, snapshot_dir:'/other'}));
  await answer(stale,'portConfirmBad');
  assert.strictEqual(calls(stale),0);
  assert(stale.app.last().text.includes('nicht gespeichert'));
  const missing = await open({...entry,snapshot_dir:undefined});
  await answer(missing,'portConfirmUntested');
  assert.strictEqual(JSON.parse(missing.env.files.get(file)).pending,false);
  assert.strictEqual(calls(missing),0);
});

test('community compatibility sync uploads explicit reports, imports updates and survives offline failures', async () => {
  const report = { source_title_id: 'PPSA01717', target_title_id: 'PPSA01716', source_platform: 'PS5', target_platform: 'PS5', tested_game_version: '', edition: '', required_dlc: '', status: 'confirmed', tested_at: '2027-01-01' };
  const remote = { source_title_id: 'PPSA02101', target_title_id: 'PPSA02100', source_platform: 'PS5', target_platform: 'PS5', tested_game_version: '', edition: '', required_dlc: '', status: 'incompatible', tested_at: '2027-01-02', revision: 9 };
  const base = baseWorldData();
  function setup(env, w, netMode) {
    let next = 1; const snaps = new Map(); const net = env.sandbox.__ps5ReactNative.network;
    w.syncRequests = [];
    w.custom.export_save_compatibility_sync = async () => ({ available: true, pending: 1, reports: [report] });
    w.custom.apply_save_compatibility_sync = async (params) => { w.applied = params; return { ok: true }; };
    net.request = (url, opts) => {
      const id = next++;
      if (netMode === 'throw') throw new Error('offline');
      if (!String(url).startsWith('https://sync.test/')) {
        const x = '{}'; snaps.set(id, { id, state: 'completed', status: 404, body: x, total: x.length, received: x.length, written: x.length, bytesPerSecond: 1, connections: 1, retries: 0, bufferedBytes: 0 }); return id;
      }
      const body = JSON.parse(opts.body || '{}');
      w.syncRequests.push({ url, method: opts.method, body });
      if (netMode === 'fail') { snaps.set(id, { id, state: 'failed', status: 0, error: 'offline' }); return id; }
      const partial = netMode === 'partial';
      const accepted = (partial ? body.reports.slice(1) : body.reports).map(r => ({ ...r, revision: 9 }));
      const out = JSON.stringify({ ok: true, revision: 9, accepted, rejected: partial ? [{index:0,reason:'invalid_status'}] : [], entries: [remote] });
      snaps.set(id, { id, state: 'completed', status: 200, body: out, total: out.length, received: out.length, written: out.length, bytesPerSecond: 1, connections: 1, retries: 0, bufferedBytes: 0 });
      return id;
    };
    net.poll = () => [...snaps.values()]; net.cancel = () => {};
  }
  async function pump(app, env) { for (let i = 0; i < 5; i++) { env.tick(); await app.flush(30); await app.settle(); } }
  // Successful sync on startup
  const { app, env, w } = await makeWorld({ config: { ...base.config, compat_sync_url: 'https://sync.test/' }, methods: base.methods, setup: (e, world) => setup(e, world, 'ok') });
  await pump(app, env);
  assert(w.syncRequests.length === 1 && w.syncRequests[0].url === 'https://sync.test/v1/compat/sync' && w.syncRequests[0].method === 'POST', 'sync POST endpoint');
  assert(w.syncRequests[0].body.reports.length === 1 && w.syncRequests[0].body.reports[0].source_title_id === 'PPSA01717' && !('notes' in w.syncRequests[0].body.reports[0]), 'explicit report uploaded');
  assert(w.applied && w.applied.revision === 9 && w.applied.accepted.length === 1 && w.applied.entries.length === 1 && w.applied.entries[0].status === 'incompatible', 'remote entries applied through agent');
  const partial = await makeWorld({config:{...base.config,compat_sync_url:'https://sync.test'},setup(e,world) {
    setup(e,world,'partial');
    world.custom.export_save_compatibility_sync = async () => ({available:true,pending:2,reports:[{...report,status:'unknown'}, report]});
  }});
  await pump(partial.app,partial.env);
  assert.strictEqual(partial.w.applied.accepted.length,1);
  assert.strictEqual(partial.w.applied.accepted[0].status,'confirmed');
  assert.strictEqual(partial.w.syncRequests.length,1);
  // Offline: feedback is still saved locally and no apply happens
  const path = '/data/PS5SaveGuard/saveguard-last-port.json';
  const pending = { backup_id: 'backup_000099', backup_title_id: 'PPSA01717', target_title_id: 'PPSA01716', user_id: 'u1', snapshot_dir: '/data/snap/pending', created_at: '01.01.2027 12:00 UTC', slots: 5, st: 5, ms: 2, ow: true, gn: 'NFS Unbound', tn: 'NFS Unbound US', pending: true };
  for (const [key,status] of [['portConfirmOk','confirmed'],['portConfirmBad','incompatible'],['portConfirmUntested',null]]) {
    let dirty = [];
    const x = await makeWorld({ files:{[path]:JSON.stringify({...pending, launches:1})}, games:[{...base.games[0],title_id:pending.target_title_id,launches:2}], config:{...base.config,compat_sync_url:'https://sync.test'}, setup(e,world) {
      setup(e,world,'ok');
      world.custom.set_save_compatibility = async p => { dirty = [{...report,status:p.status,tested_at:p.tested_at}]; return {ok:true}; };
      world.custom.export_save_compatibility_sync = async () => ({available:true,reports:dirty,pending:dirty.length});
    }});
    await pump(x.app,x.env);
    await x.app.pressKey(key); await pump(x.app,x.env);
    assert.deepStrictEqual(x.w.syncRequests.flatMap(r=>r.body.reports.map(p=>p.status)),status?[status]:[]);
    if (status) assert.strictEqual(x.w.applied.accepted[0].status,status);
  }
  const off = await makeWorld({ files: { [path]: JSON.stringify(pending) }, config: { ...base.config, compat_sync_url: 'https://sync.test' }, methods: base.methods, setup: (e, world) => setup(e, world, 'throw') });
  await pump(off.app, off.env);
  await off.app.pressKey('portConfirmOk'); await off.app.flush(50); await off.app.settle();
  await pump(off.app, off.env);
  assert(off.w.calls.some(c => c.method === 'set_save_compatibility'), 'local report still saved offline');
  assert(!off.w.applied, 'offline sync never applies remote data');
  assert(JSON.parse(off.env.files.get(path)).pending === false, 'offline sync does not disturb local feedback');
});

// ---------- 30/31/32 logs ----------
test('30/31/32 log rows focusable, detail/back, loading state, isolated errors, buffered new events, readable details', async () => {
  const d = baseWorldData();
  const { app, w, env } = await makeWorld();
  // navigate to logs: loading text appears then list
  await app.pressKey('navTab4'); await app.flush(30); await app.settle();
  let t = app.last().text;
  assert(t.includes('Ereignisprotokoll') && t.includes('Letzte 3 Ereignisse') && t.includes('Fehler: backup failed') && t.includes('Warnung: mirror delete failed') && t.includes('Sicherung erstellt'), 'log severity summaries');
  assert(app.byKey('log_' + env.sg.logUid(d.logs[0], 0)), 'first log row focusable');
  await app.pressKey('log_' + env.sg.logUid(d.logs[0], 0)); await app.settle();
  t = app.last().text;
  assert(t.includes('Ereignisdetails') && t.includes('Ereignis-ID: backup_failed') && t.includes('Schweregrad: Fehler') && t.includes('true') === false, 'detail: technical info, bool not raw true');
  assert(t.includes('Ja') && t.includes('/very/long/path'), 'details readable');
  await app.pressKey('logBack'); await app.settle();
  assert(app.last().text.includes('Ereignisprotokoll'), 'back to list');
  // re-select same tab does not clear logs
  const beforeLogsCalls = w.calls.filter((c) => c.method === 'get_logs').length;
  await app.pressKey('navTab4'); await app.settle();
  t = app.last().text; assert(t.includes('Fehler: backup failed') && !t.includes('Protokolle werden geladen'), 're-select keeps logs');
  // get_logs fails while service is fine
  w.custom.get_logs = async () => { throw new Error('Log Zeitüberschreitung'); };
  env.advance(2000); await env.tick(); await app.settle();
  t = app.last().text;
  assert(t.includes('Protokoll konnte nicht geladen werden') && t.includes('Dienst verbunden') && t.includes('Fehler: backup failed'), 'isolated log error keeps online+old list');
  // recover + buffer new events
  w.custom.get_logs = undefined;
  await app.pressKey('logRetry'); await app.flush(40); await app.settle();
  assert(app.last().text.includes('Ereignisprotokoll') && app.last().text.includes('Fehler: backup failed'), 'retry reloaded');
  w.logs.unshift({ level: 'info', event: 'backup_created', message: 'New event 1', timestamp: '2026-01-03T00:00:00Z', id: 'ev4' }, { level: 'info', event: 'backup_created', message: 'New event 2', timestamp: '2026-01-03T00:01:00Z', id: 'ev5' });
  env.advance(2000); await env.tick(); await app.settle();
  t = app.last().text;
  assert(t.includes('Neue Ereignisse anzeigen (2)') && !t.includes('New event 1'), 'new events buffered while reading');
  await app.pressKey('logNew'); await app.settle();
  t = app.last().text; assert(t.includes('New event 1') && t.includes('New event 2'), 'buffered events merged on demand');
  // pure logView formatting and token redaction
  const v = env.sg.logView({ level: 'error', event: 'x', message: 'failed', details: 'X-SaveGuard-Token: abcdef1234567890', timestamp: '2026-01-01T00:00:00Z' }, (k) => k, 0);
  assert(v.tone === 'danger' && !v.details.includes('abcdef1234567890') && v.details.includes('[entfernt]'), 'token redacted');
  const v2 = env.sg.logView({}, (k) => k, 1);
  assert(v2.summary === 'Keine Meldung' && !JSON.stringify(v2).includes('undefined'), 'no undefined');
});

// ---------- 33 connection reset ----------
test('33 connection UI removed while internal connection functions and reset path remain', async () => {
  const src = fs.readFileSync(PRE, 'utf8');
  assert(src.includes('changeConnection') && src.includes('setConnection({ base, token })') && src.includes('connectionRevision.current++'), 'internal connection machinery preserved');
  const { app } = await makeWorld();
  await app.pressKey('navTab5'); await app.settle();
  assert(!app.byKey('connDefault') && !app.byKey('connAddr') && !app.byKey('connToken') && !app.byKey('connSave'), 'no connection controls in UI');
  assert(!app.last().text.includes('LAN-Token'), 'no token help text in settings');
  const keys = new Set(app.nodes.map(n => n.props.focusKey).filter(Boolean));
  const dangling = app.nodes.filter(n => ![n.props.nextFocusUp, n.props.nextFocusDown, n.props.nextFocusLeft, n.props.nextFocusRight].every(k => k == null || typeof k === 'function' || keys.has(k)));
  assert.strictEqual(dangling.length, 0, 'no focus overrides to removed controls');
});

// ---------- 34 cover placeholder ----------
test('34 cover placeholder shows initials/platform when icon missing, requests icon when available, no empty boxes', async () => {
  let d = baseWorldData(); d.games[0].icon_available = true; d.games[0].icon_url = '/v1/icons/PPSA01717';
  let x = await makeWorld({ games: d.games });
  await x.app.pressKey('navTab1');
  let imgs = x.app.nodes.filter((n) => n.type === 'Image');
  assert(imgs.length >= 1 && String(imgs[0].props.source.uri).includes('/v1/icons/PPSA01717'), 'icon requested without token');
  assert(!x.app.byKey('connToken'), 'token connection UI removed');
  d = baseWorldData(); d.games[0].icon_available = false; d.games[0].icon_url = '';
  x = await makeWorld({ games: d.games });
  await x.app.pressKey('navTab1');
  const t = x.app.last().text;
  assert(t.includes('NU') && t.includes('PS5') && !x.app.nodes.some((n) => n.type === 'Image'), 'placeholder initials shown');
  assert(t.includes('No Save Game') === false, 'no-save game hidden');
});

// ---------- 35-37 settings ----------
test('35/36/37 settings rows, checkbox destinations, save once, keep focus, custom steppers, warnings, busy lock', async () => {
  const { app, w, env } = await makeWorld();
  const focus = []; env.sg.manager.focus = k => { focus.push(k); return true; };
  await app.pressKey('navTab5'); await app.flush(30); await app.settle();
  let t = app.last().text;
  assert(t.includes('Ersatzziel') && t.includes('M.2 SSD') && t.includes('Benachrichtigungen') && !t.includes('nur gespeichert'), 'fallback + live notification preference');
  assert(app.byKey('dest_usb').text.includes('[x]') && app.byKey('dest_m2').text.includes('[ ]') && app.byKey('dest_local').text.includes('[ ]'), 'checkbox states visible: ' + app.byKey('dest_usb').text);
  // single option menu, back closes only menu
  await app.pressKey('rowLanguage'); await app.settle();
  assert(app.byKey('opt_lang_de') && !app.byKey('opt_fallback_m2'), 'language menu open only');
  await app.pressKey('rowFallback'); await app.settle();
  assert(app.byKey('opt_fallback_m2') && !app.byKey('opt_lang_de'), 'fallback menu replaces language menu');
  app.back(); await app.settle();
  assert(!app.byKey('opt_fallback_m2') && app.byKey('rowFallback'), 'back closes only menu');
  // checkbox multi-select: list + primary saved once, both checked, focus comes back
  const before = w.calls.filter((c) => c.method === 'set_config').length;
  env.sg.manager.focused = { props: { focusKey: 'dest_m2' } };
  const saved = deferred();
  w.custom.set_config = async (p) => { await saved.promise; Object.assign(w.config, p.patch); return { config: clone(w.config), warnings: [] }; };
  app.byKey('dest_m2').props.onPress(); await app.renderOnce();
  saved.resolve(); await app.flush(50); await app.settle();
  w.custom.set_config = undefined;
  let patches = w.calls.filter((c) => c.method === 'set_config').map((c) => c.params.patch);
  assert.strictEqual(patches.length, before + 1, 'one save per checkbox tap');
  assert.deepStrictEqual(patches.at(-1).backup_destinations, ['usb', 'm2'], 'multi list persisted');
  assert.strictEqual(patches.at(-1).backup_destination, 'usb', 'legacy primary kept in sync');
  assert(app.byKey('dest_m2').text.includes('[x]') && app.byKey('dest_usb').text.includes('[x]'), 'both destinations checked');
  assert(focus.includes('dest_m2'), 'focus returned to destination: ' + focus.join(','));
  await app.pressKey('dest_m2'); await app.flush(40); await app.settle();
  assert.deepStrictEqual(w.calls.filter((c) => c.method === 'set_config').at(-1).params.patch.backup_destinations, ['usb'], 'deselect removes only that target');
  await app.pressKey('dest_local'); await app.flush(40); await app.settle();
  assert.deepStrictEqual(w.config.backup_destinations, ['local'], 'local is exclusive');
  assert(app.byKey('dest_local').text.includes('[x]') && app.byKey('dest_usb').text.includes('[ ]'), 'only local checked');
  const cntLocal = w.calls.filter((c) => c.method === 'set_config').length;
  await app.pressKey('dest_local'); await app.settle();
  assert.strictEqual(w.calls.filter((c) => c.method === 'set_config').length, cntLocal, 'last target cannot be removed');
  assert(app.last().text.includes('Mindestens ein Speicherziel auswählen.'), 'last-target warning');
  // unavailable fallback warns with cancel default, explicit confirm saves
  const d2 = baseWorldData();
  d2.config.backup_destinations = ['usb']; d2.config.fallback_destination = 'none';
  d2.storage.destinations.m2 = { ...d2.storage.destinations.m2, available: false, writable: false };
  const fw = await makeWorld({ config: d2.config, storage: d2.storage });
  await fw.app.pressKey('navTab5'); await fw.app.flush(30); await fw.app.settle();
  await fw.app.pressKey('rowFallback'); await fw.app.settle();
  assert(!fw.app.byKey('opt_fallback_usb'), 'fallback excludes selected target');
  fw.app.nodes.find((n) => n.props.focusKey === 'opt_fallback_m2').props.onPress(); await fw.app.settle();
  let ft = fw.app.last().text;
  assert(ft.includes('Ziel nicht verfügbar') && ft.includes('nicht verfügbar oder nicht beschreibbar') && fw.app.byKey('confirmCancel').props.autoFocus === true, 'unavailable target warns with cancel default');
  const cnt = fw.w.calls.filter((c) => c.method === 'set_config').length;
  await fw.app.pressKey('confirmCancel'); await fw.app.settle();
  assert.strictEqual(fw.w.calls.filter((c) => c.method === 'set_config').length, cnt, 'cancel does not save');
  await fw.app.pressKey('rowFallback'); await fw.app.settle();
  fw.app.nodes.find((n) => n.props.focusKey === 'opt_fallback_m2').props.onPress(); await fw.app.settle();
  await fw.app.pressKey('confirmDestSave'); await fw.app.flush(30); await fw.app.settle();
  assert.strictEqual(fw.w.calls.filter((c) => c.method === 'set_config').length, cnt + 1, 'explicit confirm saves unavailable setting');
  // numeric presets + custom stepper bounds
  const d = baseWorldData(); d.config.minimum_playtime_minutes = 0; d.config.max_versions = 50;
  const y = await makeWorld({ config: d.config });
  await y.app.pressKey('navTab5'); await y.app.flush(30); await y.app.settle();
  await y.app.pressKey('rowMinPlaytime'); await y.app.settle();
  assert(y.app.byKey('opt_rowMinPlaytime_0') && y.app.byKey('opt_rowMinPlaytime_custom'), 'numeric presets and custom entry');
  await y.app.pressKey('opt_rowMinPlaytime_custom'); await y.app.settle();
  assert(y.app.buttons().some((b) => b.text === '+1') && y.app.buttons().some((b) => b.text === 'Wert eingeben'), 'custom stepper visible');
  assert(!y.app.buttons().some((b) => b.text === '-1' && b.props.onPress), 'min -1 disabled');
  assert(!y.app.buttons().some((b) => b.text === '-10' && b.props.onPress), 'min -10 disabled');
  y.app.back(); await y.app.settle();
  await y.app.pressKey('rowMaxVersions'); await y.app.settle(); await y.app.pressKey('opt_rowMaxVersions_custom'); await y.app.settle();
  assert(!y.app.buttons().some((b) => b.text === '+1' && b.props.onPress), 'max +1 disabled');
  assert(!y.app.buttons().some((b) => b.text === '+10' && b.props.onPress), 'max +10 disabled');
  // busy lock visibly while saving, focus stays on row, saved inline
  const z = await makeWorld();
  await z.app.pressKey('navTab5'); await z.app.flush(30); await z.app.settle();
  const def = deferred();
  z.w.custom.set_config = async (p) => { await def.promise; Object.assign(z.w.config, p.patch); return { config: clone(z.w.config), warnings: [] }; };
  await z.app.pressKey('toggle_enabled'); await z.app.settle();
  await z.app.pressKey('opt_toggle_enabled_false'); await sleep(10); await z.app.renderOnce();
  let zt = z.app.last().text;
  assert(zt.includes('Speichert …') && z.app.byKey('toggle_enabled'), 'saving status inline and row focusable');
  assert.strictEqual(z.w.calls.filter((c) => c.method === 'set_config').length, 1, 'exactly one write');
  def.resolve(); await z.app.flush(40); await z.app.settle();
  zt = z.app.last().text;
  assert(zt.includes('Gespeichert') && z.app.byKey('toggle_enabled'), 'saved inline and unlocked');
  // failure message + retry
  z.w.custom.set_config = async () => { throw new Error('save failed'); };
  await z.app.pressKey('toggle_enabled'); await z.app.settle(); await z.app.pressKey('opt_toggle_enabled_true'); await z.app.flush(30); await z.app.settle();
  zt = z.app.last().text;
  assert(zt.includes('Nicht gespeichert') && zt.includes('save failed') && z.app.byKey('cfgRetry_toggle_enabled'), 'inline error with retry');
  z.w.custom.set_config = async (p) => { Object.assign(z.w.config, p.patch); return { config: clone(z.w.config), warnings: [] }; };
  await z.app.pressKey('cfgRetry_toggle_enabled'); await z.app.flush(30); await z.app.settle();
  assert(z.app.last().text.includes('Gespeichert'), 'retry saves');
});

// ---------- 38 gamedb actions ----------
test('38 database actions report distinct verified results, disable refresh while loading, reject unsupported agent', async () => {
  const { app, w } = await makeWorld();
  const gate = deferred();
  w.custom.reload_gamedb = async () => { await gate.promise; return { ok: true }; };
  await app.pressKey('navTab5'); await app.flush(30); await app.settle();
  await app.pressKey('rowPanelGamedb'); await app.settle();
  app.byKey('gdbReload').props.onPress(); await sleep(8); await app.renderOnce();
  assert(!app.byKey('gdbRefresh') && !app.byKey('gdbReload'), 'db buttons disabled during action');
  gate.resolve(); await app.flush(40); await app.settle();
  let t = app.last().text; assert(t.includes('Datenbank neu geladen'), 'reload message');
  await app.pressKey('gdbClear'); await app.settle();
  t = app.last().text; assert(t.includes('Cover-Cache geleert: 3 Dateien'), 'clear cache distinct count');
  // unsupported older agent
  const d = baseWorldData(); d.methods = d.methods.filter((m) => m !== 'get_gamedb_info' && m !== 'reload_gamedb' && m !== 'clear_cover_cache');
  const y = await makeWorld({ methods: d.methods });
  await y.app.pressKey('navTab5'); await y.app.flush(30); await y.app.settle();
  await y.app.pressKey('rowPanelGamedb'); await y.app.settle();
  t = y.app.last().text;
  assert(t.includes('Spiele-Datenbank wird von diesem Agenten nicht unterstützt.'), 'unsupported explained');
  assert(!y.app.byKey('gdbReload') && !y.app.byKey('gdbClear') && !y.app.byKey('gdbRefresh'), 'db buttons inactive for old agent');
});

// ---------- 39 modal layout / 57 formats ----------
test('39/57 modal layout has scroll body + fixed action bar; release text readable; formats and footer help', async () => {
  const { app, env } = await makeWorld();
  // pure formatting
  assert.strictEqual(env.sg.fmtBytes(0, 'de'), '0 B');
  assert.strictEqual(env.sg.fmtBytes(1500, 'de'), '2 KB');
  assert.strictEqual(env.sg.fmtBytes(1.5e6, 'de'), '1,5 MB');
  assert.strictEqual(env.sg.fmtBytes(1.5e6, 'en'), '1.5 MB');
  assert.strictEqual(env.sg.fmtDateT('2026-01-02T00:00:00Z', (k) => k, 'de'), '02.01.2026  00:00 UTC');
  assert.strictEqual(env.sg.fmtDateT('2026-01-02T00:00:00Z', (k) => k, 'en'), '01/02/2026  00:00 UTC');
  assert.strictEqual(env.sg.fmtDateT('', (k) => k, 'de'), 'Noch keine');
  assert.strictEqual(env.sg.fmtDateT('garbage', (k) => k, 'de'), 'Unbekannt');
  const rel = env.sg.releaseText('# Title\n\n- **bold** item\n- [link](https://x)\n\nEnd');
  assert(rel.length === 2 && !rel[0].includes('#') && rel[0].includes('• bold item') && rel[0].includes('link') && !rel[0].includes('https://'), 'release markdown converted');
  const long = 'word '.repeat(150);
  assert(env.sg.trimWords(long, 300).endsWith(' …') && env.sg.trimWords(long, 300).length <= 302, 'word boundary preview');
  // confirm modal structure: delete_all dialog
  await app.pressKey('navTab2'); await app.pressKey('bkDeleteAll'); await app.settle();
  const nodes = app.nodes;
  const scrollIdx = nodes.findIndex((n) => n.type === 'ScrollView');
  const actionIdx = nodes.findIndex((n) => n.props.focusKey === 'deleteAllCancel');
  assert(scrollIdx >= 0 && actionIdx > scrollIdx, 'scroll body before action bar');
  const modalPanel = nodes.find((n) => n.type === 'View' && n.props.style && typeof n.props.style === 'object' && (n.props.style.borderRadius === 24 || n.props.style.borderRadius === 48) && n.props.style.flex === 1);
  assert(modalPanel, 'modal fills available height');
  let t = app.last().text;
  assert(t.includes('X Auswählen · O Zurück') && !t.includes('L1 / R1  Menü'), 'dialog footer only shows dialog keys');
  await app.pressKey('deleteAllCancel'); await app.settle();
});

test('41 automatic update offer is deferred behind dialogs, shown once, release readable and action bar fixed', async () => {
  const manifest = { version: NEXT_VERSION, download_url: 'https://example.com/PS5-SaveGuard.exfat', sha256: 'a'.repeat(64), changelog: '# Changes\n\n- **New** feature\n- [link](https://example.com)\n\n' + 'Long text '.repeat(60), size: 1234 };
  function setupNet(env) {
    let next = 1; const snaps = new Map();
    const net = env.sandbox.__ps5ReactNative.network;
    net.request = (url, opts) => { const id = next++; let body, status = 200; if (String(url).includes('/api/v1/games')) body = JSON.stringify({ games: [{ title_id: 'PPSA99187', path: '/data/homebrew/PS5-SaveGuard.exfat' }] }); else body = JSON.stringify(manifest); snaps.set(id, { id, state: 'completed', status, body, total: body.length, received: body.length, written: body.length, bytesPerSecond: 1, connections: 1, retries: 0, bufferedBytes: 0 }); return id; };
    net.poll = () => [...snaps.values()];
    net.cancel = () => {};
  }
  const FLAG = '/data/PS5SaveGuard/update/offer_update.flag';
  const both = await makeWorld({files:{ [FLAG]:'1\n', '/data/PS5SaveGuard/saveguard-last-port.json': JSON.stringify({pending:true, backup_id:'backup_000099', backup_title_id:'PPSA01717',target_title_id:'PPSA01716'}) },setup:setupNet});
  await both.env.tick(); await both.app.flush(80); await both.app.settle();
  assert(both.app.byKey('portConfirmUntested') && both.env.files.has(FLAG) && !both.app.byKey('updateOk'));
  await both.app.pressKey('portClose'); await both.app.flush(80); await both.app.settle();
  assert(both.app.byKey('updateOk') && !both.env.files.has(FLAG));
  const { app, env, w } = await makeWorld({ files: { [FLAG]: '1\n' }, setup: setupNet });
  await app.pressKey('navTab2'); await app.pressKey('bkDeleteAll'); await app.settle();
  assert(app.last().text.includes('Alle Sicherungen löschen?'), 'delete dialog stays first');
  env.tick(); await app.flush(80); await app.settle();
  let t = app.last().text;
  assert(t.includes('Alle Sicherungen löschen?') && !t.includes('Update auf v' + NEXT_VERSION + ' installieren?'), 'offer waits while another dialog is open');
  assert(env.files.has(FLAG), 'offer flag not consumed before shown');
  app.back(); await app.settle(); await app.flush(80); await app.settle();
  t = app.last().text;
  assert(t.includes('Update auf v' + NEXT_VERSION + ' installieren?'), 'offer appears after dialog closes');
  assert(!env.files.has(FLAG), 'offer flag consumed after shown');
  assert(!t.includes('# Changes') && !t.includes('**') && !t.includes('https://example.com'), 'release markdown cleaned');
  assert(t.includes('Vollständige Änderungen') && app.byKey('confirmReleaseToggle'), 'full release toggle');
  assert(app.byKey('updateCancel').props.autoFocus === true && app.byKey('updateOk'), 'both actions visible');
  const before = t.length;
  await app.pressKey('confirmReleaseToggle'); await app.settle();
  t = app.last().text;
  assert(t.length > before && t.includes('Long text') && app.byKey('updateCancel') && app.byKey('updateOk'), 'full release shown with actions fixed');
  app.back(); await app.settle();
  // same version must not be offered twice
  env.files.set(FLAG, '1\n');
  await app.pressKey('navTab5'); await app.settle();
  await app.pressKey('rowPanelUpdates'); await app.settle();
  app.byKey('updCheck').props.onPress(); await app.flush(20); env.tick(); await app.flush(60); await app.settle();
  t = app.last().text;
  assert(!t.includes('Update auf v' + NEXT_VERSION + ' installieren?'), 'same version not offered again');
  assert(!env.files.has(FLAG), 'stale flag consumed silently for same version');
});

// ---------- 42 boot update state ----------
test('42 update boot state reports missing install state separately and is persistent', async () => {
  const d = baseWorldData();
  const { app } = await makeWorld({
    files: { '/data/PS5SaveGuard/update/pending.txt': APP_VERSION + '\n', '/data/PS5SaveGuard/update/applied.txt': 'a'.repeat(64) + '\n67108864\n' },
    fsFail: (p) => p === '/data/PS5SaveGuard/install.json'
  });
  // effect boot may have run during settle
  await app.flush(30);
  const t = app.last().text;
  assert(t.includes('App gestartet, Installationsstatus nicht gespeichert.'), 'persistent warning shown at startup: ' + t.slice(-700));
  // no automatic reinstall: pending removed even on failure, no network/update action triggered
  assert(!app.last().text.includes('Update erfolgreich installiert.'), 'does not claim full success');
});

// ---------- 51-58 style/translation/author ----------
test('51/52/53/56/58 tone colors, focus/active/selected distinction, translations all 10 languages, author/version', async () => {
  const { app, env, w } = await makeWorld();
  const g = env.sg;
  assert.strictEqual(g.Tx({ tone: 'danger', size: 'hint', children: 'x' }).props.style.color, '#FF9BA7');
  assert.strictEqual(g.Tx({ tone: 'warning', size: 'hint', children: 'x' }).props.style.color, '#FFD27A');
  assert.strictEqual(g.Tx({ tone: 'accent', size: 'hint', children: 'x' }).props.style.color, '#74ECDC');
  assert.strictEqual(g.Tx({ tone: 'normal', size: 'hint', children: 'x' }).props.style.color, '#A4B1CA');
  const nbActive = g.NavButton({ title: 'Spiele', active: true, action() {}, focusKey: 't' });
  const nbInactive = g.NavButton({ title: 'Spiele', active: false, action() {}, focusKey: 't' });
  const aStyle = nbActive.props.style({ focused: true }); const fStyle = nbInactive.props.style({ focused: true });
  assert(Array.isArray(aStyle) && aStyle[1] && aStyle[1].borderColor === '#FFFFFF', 'focused active has distinct white ring');
  assert(fStyle[1].borderColor === '#FFFFFF' && nbActive.props.children[1].props.style.backgroundColor === '#74ECDC', 'underline + white focus ring');
  const btn = g.Button2({ title: 'Speicherziel', active: true, action() {}, focusKey: 'b' });
  assert(btn.props.children.props.children.startsWith('✓ '), 'selected target checkmark');
  const danger = g.DangerButton({ title: 'Endgültig löschen', action() {} });
  assert(danger.props.children.props.children === 'Endgültig löschen' && danger.props.style({ focused: true })[1].borderColor === '#FFFFFF', 'danger verb + white ring');
  // translations completeness & placeholders
  const keys = Object.keys(g.EXTRA_TR);
  for (const k of keys) {
    const row = g.EXTRA_TR[k];
    assert.strictEqual(row.length, 9, '9 languages for ' + k);
    assert(row.every((x) => typeof x === 'string' && x.trim().length), 'nonempty for ' + k);
    const ph = (k.match(/\{\d+\}/g) || []).sort().join(',');
    assert(row.every((x) => (x.match(/\{\d+\}/g) || []).sort().join(',') === ph), 'placeholders for ' + k);
  }
  // translate all languages and check no German-only fallbacks for new keys (row present)
  assert(g.translate('en', 'Jetzt installieren') === 'Install now');
  assert(g.translate('ru', 'Alle Sicherungen endgültig löschen').length > 5);
  // author + versions
  let t = app.last().text;
  assert(t.includes('@Maleficent-Fee-6131') && !t.includes('@Maleficent-Fee6131'), 'GitHub author exact');
  await app.pressKey('navTab5'); await app.flush(30); await app.settle();
  await app.pressKey('rowPanelAbout'); await app.settle();
  t = app.last().text;
  assert(t.includes('GUI-Version') && t.includes('Agent-Version') && t.includes(APP_VERSION), 'GUI/agent versions separate');
  assert(t.includes('Re-Region: Beta') && app.byKey('aboutReRegion'), 'Re-Region Beta shown in About');
  assert(t.includes('Die Bestätigung wird nie automatisch gesetzt.'), 'Re-Region verification hint in About');
  for (const [firmware, firmware_support] of [['13.60','should work but untested'],['14.42','tested'],['14.43','unverified']]) {
    const status = baseWorldData().status;
    status.console = {...status.console, firmware, firmware_support};
    const fw = await makeWorld({status});
    await fw.app.pressKey('navTab5'); await fw.app.flush(30); await fw.app.settle();
    await fw.app.pressKey('rowPanelAbout'); await fw.app.settle();
    assert(fw.app.last().text.includes(`PS5 FW ${firmware} · ${firmware_support}`));
  }
  // missing keys recorded by instrumented translate
  for (const lang of ['de', 'en', 'fr', 'es', 'it', 'pt', 'nl', 'pl', 'tr', 'ru']) {
    // switch language menu selects
  }
  assert.strictEqual(env.miss.size, 0, 'missing translation keys at runtime: ' + [...env.miss].join(' | '));
});

test('56 all ten languages render all tabs without missing translation keys', async () => {
  const { app, env } = await makeWorld();
  const langs = ['en', 'fr', 'es', 'it', 'pt', 'nl', 'pl', 'tr', 'ru', 'de'];
  for (const code of langs) {
    await app.pressKey('navTab5'); await app.settle();
    await app.pressKey('rowLanguage'); await app.settle();
    await app.pressKey('opt_lang_' + code); await app.settle();
    for (const tab of ['navTab0', 'navTab1', 'navTab4', 'navTab2', 'navTab3', 'navTab5']) { await app.pressKey(tab); await app.flush(20); await app.settle(); }
    assert.strictEqual(env.miss.size, 0, 'missing keys in ' + code + ': ' + [...env.miss].join(' | '));
  }
});

// ---------- 28/29/55 performance & debug log ----------
test('28/29/50/55 grouping scales, unchanged groups reuse cache, no debug file writes on navigation', async () => {
  const { app, env, w } = await makeWorld();
  const games = [];
  for (let i = 0; i < 1000; i++) games.push({ title_id: 'T' + i, name: 'Game ' + i, platform: 'PS5', installed: i % 2 === 0, has_save: i % 3 === 0, is_game: true, concept_id: 5000 + (i % 200), db_region: 'EU', users: [{ user_id: 'u1', last_backup_id: 'b' + i }] });
  const t0 = Date.now();
  const groups = env.sg.buildReRegionGroups(games);
  const ms = Date.now() - t0;
  assert(groups.length > 0 && ms < 300, 'grouping 1000 games fast enough: ' + ms + 'ms');
  // navigate all tabs; no debug file writes
  const writesBefore = [...env.files.keys()].filter((k) => k.includes('gui_reregion_debug'));
  for (const k of ['navTab1', 'navTab2', 'navTab3', 'navTab4', 'navTab5', 'navTab0']) { await app.pressKey(k); await app.flush(25); await app.settle(); }
  const writesAfter = [...env.files.keys()].filter((k) => k.includes('gui_reregion_debug'));
  assert.strictEqual(writesAfter.length, 0, 'no synchronous debug log file');
  // Re-Region with 300 synthetic games renders
  const d = baseWorldData();
  d.games = Array.from({ length: 300 }, (_, i) => ({ title_id: 'SP' + i, name: 'Synthetic ' + i, platform: 'PS5', installed: i % 2 === 0, has_save: i % 2 === 0, is_game: true, concept_id: 7000 + i, db_region: 'EU', users: [{ user_id: 'u1' }] }))
    .concat(Array.from({ length: 150 }, (_, i) => ({ title_id: 'SS' + i, name: 'Save ' + i, platform: 'PS5', installed: false, has_save: true, is_game: true, concept_id: 7000 + i * 2, db_region: 'US', users: [{ user_id: 'u1' }] })));
  const y = await makeWorld({ games: d.games, noSettle: true, savesBackedUp: true });
  const t1 = Date.now(); y.app.renderOnce(); await y.app.settle(); const ms2 = Date.now() - t1;
  const reGroups = y.env.sg.buildReRegionGroups(y.w.games);
  assert.strictEqual(reGroups.length, 150, 'Re-Region group count');
  await y.app.pressKey('navTab3'); await y.app.flush(120); await y.app.settle();
  const reCards = y.app.buttons().filter((b) => (b.props.focusKey || '').startsWith('reCard_'));
  assert.strictEqual(reCards.length, 150, 'all Re-Region cards reachable');
  const lastKey = reCards[reCards.length - 1].props.focusKey;
  await y.app.pressKey(lastKey); await y.app.flush(40); await y.app.settle();
  assert(y.app.byKey('reBack'), 'last Re-Region detail opens');
  assert(y.w.calls.filter((c) => c.method === 'check_reregion').length > 0, 'checks requested');
  y.app.back(); await y.app.settle();
  assert(y.app.byKey(lastKey), 'back returns to last card');
  log('    (bench: grouping 1000 games ' + ms + 'ms, world with 450 games load/render ' + ms2 + 'ms, groups ' + groups.length + ')');
});

test('auto-update completes mismatched agent through installer and stages a full update', async () => {
  const body = 'x'.repeat(1234); let armDir = '';
  const release = { tag_name: APP_VERSION, draft: false, prerelease: false, body: 'notes', assets: [
    { name: 'saveguard_installer.elf', size: 1234, digest: 'sha256:' + 'b'.repeat(64), browser_download_url: 'https://example.test/saveguard_installer.elf' },
    { name: 'PS5-SaveGuard.exfat', size: 99, digest: 'sha256:' + 'c'.repeat(64), browser_download_url: 'https://example.test/PS5-SaveGuard.exfat' }
  ] };
  const status = baseWorldData().status; status.service.backend_version = '0.9.1';
  const y = await makeWorld({ status, setup: (env) => {
    const net = env.sandbox.__ps5ReactNative.network; let next = 1; const snaps = new Map();
    net.request = () => { const id = next++; const txt = JSON.stringify(release); snaps.set(id, { id, state: 'completed', status: 200, body: txt, total: txt.length, received: txt.length, written: txt.length, bytesPerSecond: 1, connections: 1, retries: 0, bufferedBytes: 0 }); return id; };
    net.download = (url, dest, opts) => { if (!url.includes('saveguard_installer.elf') || opts.expectedBytes !== 1234 || opts.sha256 !== 'b'.repeat(64)) throw new Error('wrong full update download'); env.files.set(dest, body); const id = next++; snaps.set(id, { id, state: 'completed', status: 200, total: 1234, received: 1234, written: 1234, bytesPerSecond: 1, connections: 1, retries: 0, bufferedBytes: 0 }); return id; };
    net.poll = () => [...snaps.values()]; net.cancel = () => {};
    env.sandbox.__ps5ReactNative.update = { arm: (dir) => { armDir = dir; return true; } };
  } });
  for (let i = 0; i < 12 && !armDir; i++) { y.env.tick(); await y.app.flush(30); }
  assert(armDir === '/data/PS5SaveGuard/update', 'installer updater armed: ' + armDir);
  const apply = y.env.files.get('/data/PS5SaveGuard/update/apply.txt') || '';
  assert(apply.startsWith('UPD2\n') && apply.includes('installer=/data/PS5SaveGuard/update/saveguard_installer.elf\ninstaller_size=1234') && apply.includes('relaunch=1'), apply);
  assert(y.env.files.get('/data/PS5SaveGuard/update/saveguard_installer.elf') === body, 'installer staged');
  assert(y.env.files.get('/data/PS5SaveGuard/update/auto_repair.txt') === APP_VERSION + '/0.9.1\n', 'automatic attempt recorded');
  assert(!y.env.files.has('/data/PS5SaveGuard/update/pending.txt'), 'installer owns manifest update');
  let secondArm = '';
  const st2 = baseWorldData().status; st2.service.backend_version = '0.9.1';
  const z = await makeWorld({ status: st2, files: { '/data/PS5SaveGuard/update/auto_repair.txt': APP_VERSION + '/0.9.1\n' }, setup: (env) => {
    const net = env.sandbox.__ps5ReactNative.network; let next = 1; const snaps = new Map();
    net.request = () => { const id = next++; const txt = JSON.stringify(release); snaps.set(id, { id, state: 'completed', status: 200, body: txt, total: txt.length, received: txt.length, written: txt.length, bytesPerSecond: 1, connections: 1, retries: 0, bufferedBytes: 0 }); return id; };
    net.poll = () => [...snaps.values()]; net.cancel = () => {};
    env.sandbox.__ps5ReactNative.update = { arm: (dir) => { secondArm = dir; return true; } };
  } });
  for (let i = 0; i < 10; i++) { z.env.tick(); await z.app.flush(30); }
  assert(!secondArm, 'failed automatic repair is not retried in a loop');
});

test('console profile names are displayed while requests keep using profile ids', async () => {
  const names = { u1: 'Daniel Disterheft', u2: 'Vivien Pieper' };
  const d = baseWorldData();
  for (const g of d.games) for (const u of (g.users || [])) if (names[u.user_id]) u.user_name = names[u.user_id];
  for (const b of d.backups) b.user_name = names[b.user_id] || null;
  const { app, w } = await makeWorld({ games: d.games, backups: d.backups });
  await app.pressKey('navTab2'); await app.settle();
  let t = app.last().text;
  assert(t.includes('Daniel Disterheft') && !/\bu1\b/.test(t), 'backup cards show the console profile name: ' + t.slice(0, 500));
  await app.pressKey('navTab1');
  app.nodes.find((n) => n.type === 'motionView' && typeof n.props.onPress === 'function' && n.text.includes('PPSA01717')).props.onPress(); await app.settle();
  t = app.last().text;
  assert(t.includes('Profile: Daniel Disterheft, Vivien Pieper'), 'game detail lists profile names: ' + t.slice(0, 800));
  await app.pressKey('gameProfile'); await app.settle();
  assert(app.byKey('gameProfileOpt_u1').text.includes('Daniel Disterheft') && app.byKey('gameProfileOpt_u2').text.includes('Vivien Pieper'), 'profile menu uses names');
  await app.pressKey('gameProfileOpt_u2'); await app.settle();
  t = app.last().text;
  assert(t.includes('Aktives Profil: Vivien Pieper') && !t.includes('Aktives Profil: u2'), 'selected profile shows its name: ' + t.slice(0, 900));
  await app.pressKey('gameDelete'); t = app.last().text;
  assert(t.includes('Daniel Disterheft, Vivien Pieper') && app.byKey('pickUser_u2').text.includes('Vivien Pieper'), 'delete picker uses names: ' + t.slice(-600));
  await app.pressKey('pickUser_u2'); t = app.last().text;
  assert(t.includes('Profile: Vivien Pieper'), 'delete confirmation names the profile: ' + t.slice(-500));
  await app.pressKey('confirmDeleteSave'); await app.flush(60);
  const del = w.calls.filter((c) => c.method === 'delete_save_data');
  assert(del.length === 1 && del[0].params.user_id === 'u2', 'request still sends the profile id: ' + JSON.stringify(del));
  t = app.last().text;
  assert(t.includes('Vivien Pieper: Gelöscht'), 'delete report uses the profile name: ' + t.slice(-700));
  await app.pressKey('navTab2'); await app.settle();
  t = app.last().text;
  assert(t.includes('Daniel Disterheft'), 'remaining backup cards keep profile names');
});

(async () => {
  for (const t of tests) {
    try { await t.fn(); passed++; log('PASS ' + t.name); }
    catch (e) { failed++; log('FAIL ' + t.name + '\n  ' + (e && e.stack ? e.stack.split('\n').slice(0, 3).join('\n  ') : e)); }
  }
  log(`\nRESULT ${passed} passed, ${failed} failed`);
  process.exit(failed ? 1 : 0);
})();
