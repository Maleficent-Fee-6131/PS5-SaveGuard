// Offline acceptance harness for the audited SaveGuard GUI (0.7.0 audit fixes).
// Loads the pre-minified bundle with mocked host/network/React hooks; no console access.
// Usage: node tools/gui_audit_check.cjs <path-to-v070_gdb_A.pre.js>
const fs = require('fs'), vm = require('vm'), assert = require('assert');

function makeHookRuntime() {
  const contexts = new Map();
  let current = null;
  const changed = { dirty: false };
  function ctxFor(key) {
    let c = contexts.get(key);
    if (!c) { c = { hooks: [], cleanups: [], pending: [], index: 0 }; contexts.set(key, c); }
    return c;
  }
  const react = {
    useState(init) {
      const c = current, i = c.index++;
      if (!(i in c.hooks)) c.hooks[i] = typeof init === 'function' ? init() : init;
      const set = (v) => {
        const old = c.hooks[i];
        const next = typeof v === 'function' ? v(old) : v;
        if (next !== old) { c.hooks[i] = next; changed.dirty = true; }
      };
      return [c.hooks[i], set];
    },
    useRef(init) {
      const c = current, i = c.index++;
      if (!(i in c.hooks)) c.hooks[i] = { current: init };
      return c.hooks[i];
    },
    useEffect(fn, deps) {
      const c = current, i = c.index++;
      const prev = c.hooks[i];
      const changedDeps = !prev || !deps || deps.length !== prev.deps.length || deps.some((d, k) => !Object.is(d, prev.deps[k]));
      if (changedDeps) {
        if (prev && typeof prev.cleanup === 'function') { try { prev.cleanup(); } catch (e) {} }
        c.hooks[i] = { deps: deps || null };
        c.pending.push({ fn, slot: i });
      }
    },
    useLayoutEffect(fn, deps) { this.useEffect(fn, deps); },
    useImperativeHandle() {},
  };
  return {
    react, changed, contexts,
    begin(key) { current = ctxFor(key); current.index = 0; current.pending = []; return current; },
    end() { current = null; },
    withChild(key, fn) {
      const saved = current;
      const c = ctxFor(key); current = c; c.index = 0; c.pending = [];
      try {
        const out = fn();
        const list = c.pending; c.pending = [];
        for (const { fn: eff } of list) { try { eff(); } catch (e) {} }
        return out;
      } finally { current = saved; }
    },
    runEffects(c, onEffect) {
      const list = c.pending; c.pending = [];
      for (const { fn, slot } of list) {
        if (onEffect) onEffect(fn); else { const r = fn(); if (typeof r === 'function') { const e = c.hooks[slot]; if (e) e.cleanup = r; c.cleanups.push(r); } }
      }
    },
  };
}

function loadBundle(srcPath) {
  let src = fs.readFileSync(srcPath, 'utf8');
  const hook = makeHookRuntime();
  const files = new Map();
  const fsMock = {
    dataDir: '/data/PS5SaveGuard',
    readFile: (p) => { if (!files.has(p)) throw new Error('ENOENT ' + p); return files.get(p); },
    writeFile: (p, v) => { files.set(p, String(v)); },
    rename: (a, b) => { files.set(b, files.get(a)); files.delete(a); },
    remove: (p) => { files.delete(p); },
    exists: (p) => files.has(p),
    mkdir: () => {},
    stat: (p) => ({ size: (files.get(p) || '').length }),
  };
  const state = { handler: async () => ({}), rpcCalls: [] };
  const mockHttp = { request: async (url, opts) => {
    let req = {};
    try { req = JSON.parse(opts && opts.body ? opts.body : '{}'); } catch (e) {}
    state.rpcCalls.push({ method: req.method, params: req.params || {} });
    let result, error = null;
    try { result = await state.handler(req.method, req.params || {}); }
    catch (e) { error = { code: e.code || -32000, message: e.message || String(e), data: e.data || undefined }; }
    return { ok: true, status: 200, json: async () => error ? { jsonrpc: '2.0', id: req.id, error } : { jsonrpc: '2.0', id: req.id, result } };
  } };
  const mockDevice = { get: () => ({ language: 'de' }) };
  const mockFonts = { setLanguage() {} };
  const mockKeyboard = { available: false, open: async () => ({ status: 'done', text: '' }) };
  const mockNativeUI = new Proxy({ scrollTo: () => [0, 0, 0, 0] }, { get: (t, k) => t[k] || (() => 0) });
  const intervals = [];
  const sandbox = {
    console, setTimeout: (fn, ms, ...a) => setTimeout(fn, Number(ms) > 1000 ? Number(ms) : Math.min(Number(ms) || 0, 10), ...a), clearTimeout, setInterval: (fn, ms) => { intervals.push(fn); return intervals.length; }, clearInterval: () => {},
    __miss: new Set(),
    __mockReact: hook.react, __mockHttp: mockHttp, __mockFS: fsMock, __mockDevice: mockDevice, __mockFonts: mockFonts, __mockKeyboard: mockKeyboard,
    NativeUI: mockNativeUI,
    __ps5ReactNative: { platform: 'ps5', device: { info: () => ({ language: 'de' }), utcOffset: () => 0 }, fs: fsMock, text: { setLanguage() {} }, network: { request: () => { throw new Error('offline'); }, download: () => { throw new Error('offline'); }, cancel() {}, status: () => ({ state: 'failed' }) }, app: { exit() {} } },
  };
  sandbox.globalThis = sandbox;
  src = src.replace('var import_react24 = __toESM(require_react(), 1);', 'var import_react24 = globalThis.__mockReact;');
  src = src.replace('function translate(lang, key, ...values) {', 'function translate(lang, key, ...values) { try { var __li = T_LANGS.indexOf(lang); var __row = __li >= 0 ? translations[key] : null; if (globalThis.__miss && __li >= 0 && (!__row || __row[__li] == null)) globalThis.__miss.add(key); } catch (e) {}');
  const mockBlock = `
Text2 = "Text"; View2 = "View"; Image2 = "Image"; Image3 = "Image";
motion = { View: "motionView", Text: "motionText", Image: "motionImage" };
FocusScope = function(props) { (globalThis.__scopes = globalThis.__scopes || []).push(props); return props.children; };
ScrollView2 = "ScrollView"; VirtualList = "VirtualList";
Http = globalThis.__mockHttp; FileSystem = globalThis.__mockFS; DeviceInfo = globalThis.__mockDevice; Fonts = globalThis.__mockFonts;
if (typeof Keyboard !== "undefined") { try { Keyboard = globalThis.__mockKeyboard; } catch (e) {} }
`;
  const appMark = 'function App() {';
  assert(src.includes(appMark));
  src = src.replace(appMark, mockBlock + '\n' + appMark);
  src = src.replace('AppRegistry.registerComponent("saveguard", () => App);',
    'globalThis.__sg = { App, FocusManager, manager, translate, translations, EXTRA_TR, buildReRegionGroups, fmtBytes, fmtDateT, logView, logUid, logKey, releaseText, trimWords, errorText, formatBytes, formatDate, destination, integrity, UPD_TEXT, languages, fetchAllBackups, sameJson, Tx, Button2, NavButton, SubTab, Row3, DangerButton, DimButton, StorageCard, MetricCard, GameIcon, GameCard, BackupCard, ReRegionCard, Panel };');
  const RealDate = Date;
  sandbox.__timeOffset = 0;
  sandbox.Date = class extends RealDate { static now() { return RealDate.now() + (sandbox.__timeOffset || 0); } };
  const ctx = vm.createContext(sandbox);
  vm.runInNewContext(src, ctx, { timeout: 5000 });
  return { sg: sandbox.__sg, sandbox, hook, files, mockHttp, state, miss: sandbox.__miss, tick: async () => { for (const fn of intervals.slice()) { try { fn(); } catch (e) {} } }, advance: (ms) => { sandbox.__timeOffset += ms; } };
}

function createApp(env) {
  const { sg, hook } = env;
  let tree = null, nodes = [], texts = [], nodeSeq = 0;
  function walk(x) {
    if (x === null || x === undefined || typeof x === 'boolean') return;
    if (typeof x === 'string' || typeof x === 'number') { texts.push(String(x)); return; }
    if (Array.isArray(x)) { x.forEach(walk); return; }
    if (!x || typeof x !== 'object' || x.type === undefined) return;
    const { type, props } = x;
    if (typeof type === 'function') { const nm = type.name || 'fn'; return walk(hook.withChild(nm + '#' + (props && props.focusKey || props && props.key || nodeSeq++), () => type(props))); }
    if (type === 'Fragment' || type === 'frag') { walk(props.children); return; }
    if (type === 'VirtualList') {
      const data = props.data || [];
      data.forEach((item, index) => {
        const r = props.renderItem ? props.renderItem({ item, index }) : null;
        walk(r);
      });
      return;
    }
    const node = { type, props, text: collectText(props.children) };
    nodes.push(node);
    walk(props.children);
  }
  function collectText(ch) {
    if (ch === null || ch === undefined || typeof ch === 'boolean') return '';
    if (typeof ch === 'string' || typeof ch === 'number') return String(ch);
    if (Array.isArray(ch)) return ch.map(collectText).join('');
    if (ch && typeof ch === 'object' && ch.props) return collectText(ch.props.children);
    return '';
  }
  function renderOnce() {
    nodeSeq = 0;
    hook.changed.dirty = false;
    env.sandbox.__scopes = [];
    hook.begin('App');
    const el = sg.App();
    hook.end();
    tree = el; nodes = []; texts = [];
    walk(el);
    return { nodes, texts };
  }
  async function settle(max = 30) {
    for (let i = 0; i < max; i++) {
      const c = hook.contexts.get('App');
      if (c) hook.runEffects(c);
      await new Promise((r) => setImmediate(r));
      await new Promise((r) => setTimeout(r, 8));
      renderOnce();
      const pendingFx = c && c.pending && c.pending.length > 0;
      if (!hook.changed.dirty && !pendingFx) { await new Promise((r) => setImmediate(r)); if (!hook.changed.dirty && !(c && c.pending && c.pending.length > 0)) break; }
    }
    return last();
  }
  function last() { const t = texts.join(''); return { nodes, texts, text: t, lines: texts.join('\n') }; }
  function buttons() { return nodes.filter((n) => typeof n.props.onPress === 'function'); }
  function byKey(key) { return nodes.find((n) => n.props.focusKey === key); }
  function buttonByText(txt, occurrence = 0) {
    const list = buttons().filter((n) => n.text.includes(txt));
    return list[occurrence];
  }
  async function pressKey(key) {
    const n = byKey(key); assert(n && typeof n.props.onPress === 'function', 'missing pressable focusKey ' + key + ' present keys: ' + nodes.map(x => x.props.focusKey).filter(Boolean).join(','));
    n.props.onPress();
    await settle();
  }
  async function pressText(txt, occurrence = 0) {
    const n = buttonByText(txt, occurrence); assert(n, 'missing pressable with text ' + txt);
    n.props.onPress();
    await settle();
  }
  async function flush(ms = 30) { await new Promise((r) => setTimeout(r, ms)); return settle(); }
  function back() { const sc = (env.sandbox.__scopes || []).filter((s) => typeof s.onBack === 'function'); assert(sc.length, 'no FocusScope onBack'); const r = sc[0].onBack(); return r; }
  function action(a) { const sc = (env.sandbox.__scopes || []).filter((s) => typeof s.onAction === 'function'); assert(sc.length, 'no FocusScope onAction'); return sc[0].onAction(a); }
  async function pressTextAll(txt) { const list = buttons().filter((n) => n.text.includes(txt)); assert(list.length, 'no button text ' + txt); return list; }
  return { renderOnce, settle, flush, last, buttons, byKey, buttonByText, pressKey, pressText, pressTextAll, back, action, get tree() { return tree; }, get nodes() { return nodes; } };
}

module.exports = { loadBundle, createApp, makeHookRuntime };
if (require.main === module) {
  const file = process.argv[2]; if (!file) { console.error('usage: node gui_audit_check.cjs <pre.js>'); process.exit(2); }
  const env = loadBundle(file);
  const app = createApp(env);
  app.renderOnce(); app.settle().then((r) => {
    console.log('text sample:', r.text.replace(/\n/g, ' | ').slice(0, 500));
    console.log('buttons:', app.buttons().map(b => b.props.focusKey || b.text.slice(0, 30)).slice(0, 30));
  }).catch((e) => { console.error(e); process.exitCode = 1; });
}
