# Build PS5 SaveGuard GUI 0.7.0 (fixed6) from fixed4 (byte-patch, both bundles 1080p + 4K).
#
# Changes over 0.4.0 (fixed4):
#  - Automatic self-update from the newest stable GitHub release (GitHub latest-release API):
#    version compare, asset selection, SHA-256/size verification, resumable download, updater.elf
#    handoff, boot confirmation (booted.txt), result/rollback detection on the next start.
#  - "Über SaveGuard" is the first panel in the settings.
#  - Top tab bar: L1 / R1 key caps beside the tabs (same style as L2 / R2 on the Games tab);
#    the dark blue tab bar is narrowed so the key caps sit on its left and right.
#  - "Sicherungen": the two header actions (Alle wiederherstellen / Alle Sicherungen löschen) are
#    reachable with Up from the grid and skipped with Down from the top tab bar.
# Changes over 0.5.0 (fixed5):
#  - The updater records the SHA-256/size of the applied image in <update>/applied.txt; after the new
#    build booted successfully it writes /data/PS5SaveGuard/install.json for the installer.
#  - First open after an installation: if /data/PS5SaveGuard/update/offer_update.flag is present and the
#    automatic update check finds a newer release, the update confirmation dialog opens immediately.
import pathlib, os, json, subprocess, hashlib, zlib, struct, re, sys, datetime

base = pathlib.Path(os.environ['TEMP']) / 'opencode' / 'review_v030'
proj = pathlib.Path(__file__).resolve().parent.parent
fix4dir = proj / 'gui-fixes-v0.4.0'
outdir = proj / 'gui-fixes-v0.7.0'
sys.path.insert(0, str(proj / 'tools'))
import exfat_add  # noqa: E402

VERSION = (proj / 'VERSION').read_text(encoding='ascii').strip()
S1, E1 = 27373728, 27921712
S2, E2 = 27921728, 28469735

# ---------------------------------------------------------------------------
# replacement blocks
# ---------------------------------------------------------------------------
NEW_UPD_TEXT = 'var UPD_TEXT = { idle: "Noch nicht geprüft.", not_configured: "Update-Quelle nicht konfiguriert.", checking: "Suche nach Updates …", uptodate: "SaveGuard ist auf dem neuesten Stand.", available: "Update verfügbar.", no_internet: "Keine Internetverbindung.", failed: "Update fehlgeschlagen.", downloading: "Update wird heruntergeladen …", verifying: "Update wird überprüft …", installing: "Update wird installiert …", installed: "Update erfolgreich installiert." };'

NEW_UPD_FUNCS = r'''var UPD_DIR = "/data/PS5SaveGuard/update";
var UPD_OFFER = "/data/PS5SaveGuard/update/offer_update.flag";
var UPD_ASSET = "PS5-SaveGuard.exfat";
var UPD_SUMS = "SHA256SUMS.txt";
var UPD_TITLE = "PPSA99187";
var UPD_SHADOW = "http://127.0.0.1:10101/api/v1/games";
var UPD_DEFAULT_URL = "https://api.github.com/repos/Maleficent-Fee-6131/PS5-SaveGuard/releases/latest";
var normVer = (v) => {
const m = semver(v);
return m ? m[0] + "." + m[1] + "." + m[2] : "";
};
var parseSums = (text, name) => {
const want = String(name || "").toLowerCase();
for (const line of String(text || "").split(/\r?\n/)) {
const m = /^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$/.exec(line.trim());
if (m && m[2].replace(/^\.\//, "").toLowerCase() === want) return m[1].toLowerCase();
}
return "";
};
var pickAsset = (assets, name) => {
if (!Array.isArray(assets)) return null;
const want = String(name).toLowerCase();
for (const a of assets) if (a && typeof a.name === "string" && a.name.toLowerCase() === want) return a;
return null;
};
var parseRelease = (j) => {
if (!j || typeof j !== "object" || Array.isArray(j)) return null;
if (j.draft === true || j.prerelease === true) return null;
const tag = typeof j.tag_name === "string" ? j.tag_name.trim() : "";
if (!semver(tag)) return null;
const asset = pickAsset(j.assets, UPD_ASSET);
if (!asset) return null;
const url = typeof asset.browser_download_url === "string" ? asset.browser_download_url : "";
if (!/^https?:\/\/[^\s]+$/.test(url)) return null;
const size = Number(asset.size);
let sha = typeof asset.digest === "string" && /^sha256:[0-9a-fA-F]{64}$/.test(asset.digest.trim()) ? asset.digest.trim().slice(7).toLowerCase() : "";
const sums = pickAsset(j.assets, UPD_SUMS);
const sumsUrl = sums && typeof sums.browser_download_url === "string" && /^https?:\/\/[^\s]+$/.test(sums.browser_download_url) ? sums.browser_download_url : "";
return { latest: tag, changelog: typeof j.body === "string" ? j.body.slice(0, 1500) : "", download_url: url, sha256: sha, size: Number.isFinite(size) && size > 0 ? size : 0, sums_url: sumsUrl };
};
var parseManifest = (j) => {
if (Array.isArray(j)) {
let best = null;
for (const r of j) {
const m = parseRelease(r);
if (m && (!best || verCmp(m.latest, best.latest) > 0)) best = m;
}
return best;
}
if (!j || typeof j !== "object") return null;
if (Array.isArray(j.assets) || typeof j.tag_name === "string") return parseRelease(j);
const latest = typeof j.version === "string" ? j.version.trim() : "";
const url = typeof j.download_url === "string" ? j.download_url : typeof j.url === "string" ? j.url : "";
const sha = typeof j.sha256 === "string" ? j.sha256.toLowerCase() : "";
if (!semver(latest) || !/^https?:\/\/[^\s]+$/.test(url) || !/^[0-9a-f]{64}$/.test(sha) || typeof j.changelog !== "string") return null;
return { latest, download_url: url, sha256: sha, changelog: j.changelog.slice(0, 1500), size: Number.isFinite(Number(j.size)) && Number(j.size) > 0 ? Number(j.size) : 0, sums_url: "" };
};
var httpGet = async (url, maxBytes, timeoutMs) => {
let id;
try {
id = host().network.request(url, { method: "GET", maxBytes: maxBytes || 1048576 });
} catch (e) {
throw Object.assign(e instanceof Error ? e : new Error(String(e)), { offline: true });
}
const task = networkTask(id, "Http.request");
let timer;
try {
const limit = new Promise((_, reject) => {
timer = setTimeout(() => reject(Object.assign(new Error("timeout"), { offline: true })), timeoutMs || 8000);
});
return await Promise.race([task.done, limit]);
} catch (e) {
task.cancel();
if (!e || !e.offline) throw Object.assign(e instanceof Error ? e : new Error(String(e)), { offline: true });
throw e;
} finally {
clearTimeout(timer);
}
};
var findInstalledImage = async () => {
const res = await Http.request(UPD_SHADOW, { method: "POST", headers: { "Content-Type": "application/json", Accept: "application/json" }, body: "{}" });
if (!res.ok) throw new Error("ShadowMount HTTP " + res.status);
const j = await res.json();
const games = Array.isArray(j && j.games) ? j.games : [];
for (const g of games) {
if (g && g.title_id === UPD_TITLE && typeof g.path === "string" && /^\/.+\.exfat$/i.test(g.path) && g.path.indexOf("..") < 0) return g.path;
}
return "";
};
'''

NEW_CHECK_UPDATE = r'''const checkUpdate = async (auto) => {
const url = ((data.config || {}).update_url || "").trim() || UPD_DEFAULT_URL;
if (updBusy.current) return;
const keepInstalled = auto === true && updRef.current.status === "installed";
updBusy.current = true;
setSafe(() => setUpd((u) => ({ ...u, status: "checking" })));
setMessage(t(UPD_TEXT.checking));
try {
let res;
try {
res = await httpGet(url, 2 * 1024 * 1024, 8000);
} catch (e) {
throw Object.assign(new Error("offline"), { offline: true });
}
if (!(res.status >= 200 && res.status < 300)) throw new Error("HTTP " + res.status);
let payload;
try { payload = JSON.parse(res.body); } catch (e) { throw new Error("Ungültige Update-Quelle"); }
const m = parseManifest(payload);
if (!m) throw new Error("Ungültige Update-Quelle");
const now = Date.now(), status = verCmp(m.latest, APP_VERSION) > 0 ? "available" : keepInstalled ? "installed" : "uptodate";
setSafe(() => setUpd((u) => ({ ...u, status, latest: m.latest, changelog: m.changelog, lastCheck: now, download_url: m.download_url, sha256: m.sha256, size: m.size, sums_url: m.sums_url, percent: 0, error: "" })));
setMessage(t(status === "available" ? UPD_TEXT.available : status === "installed" ? UPD_TEXT.installed : UPD_TEXT.uptodate));
let offer = false;
try { offer = FileSystem.exists(UPD_OFFER); } catch (e) {}
if (offer) {
try { FileSystem.remove(UPD_OFFER); } catch (e) {}
if (status === "available") {
const offerVer = normVer(m.latest);
setSafe(() => setConfirm((c) => c || ({ method: "update_install", b: { backup_id: "__update__", game_name: "v" + offerVer, user_id: "", created_at: "" } })));
}
}
} catch (e) {
if (mounted.current) setUpd((u) => ({ ...u, status: e && e.offline ? "no_internet" : "failed", error: e && e.message ? String(e.message) : "" }));
setMessage(e && e.offline ? t(UPD_TEXT.no_internet) : t(UPD_TEXT.failed) + (e && e.message ? " " + e.message : ""));
} finally {
updBusy.current = false;
}
};
const runUpdate = async () => {
const info = updRef.current;
if (updBusy.current) return;
if (!info || info.status !== "available" || !info.download_url || !semver(info.latest) || verCmp(info.latest, APP_VERSION) <= 0) {
setMessage(t("Kein Update verfügbar."));
return;
}
if (mutation.current || operation.current || batch || data.status?.active_operation) {
setMessage(t("Bitte kurz warten, ein Vorgang läuft"));
return;
}
updBusy.current = true;
let armed = false;
const phase = (status, percent) => setSafe(() => setUpd((u) => ({ ...u, status, percent: percent == null ? u.percent : percent, error: "" })));
try {
phase("checking", 0);
setMessage(t(UPD_TEXT.checking));
let sha = /^[0-9a-f]{64}$/.test(info.sha256 || "") ? info.sha256 : "";
if (!sha && info.sums_url) {
let sr;
try { sr = await httpGet(info.sums_url, 512 * 1024, 8000); } catch (e) { throw Object.assign(new Error("offline"), { offline: true }); }
if (!(sr.status >= 200 && sr.status < 300)) throw new Error("Prüfsummen-HTTP " + sr.status);
sha = parseSums(sr.body, UPD_ASSET);
}
if (!/^[0-9a-f]{64}$/.test(sha)) throw new Error(t("Prüfsumme nicht verfügbar"));
const size = Number(info.size);
if (!(size > 0)) throw new Error(t("Dateigröße nicht verfügbar"));
const version = normVer(info.latest);
let target = "";
try { target = await findInstalledImage(); } catch (e) { throw new Error(t("Installationspfad nicht gefunden") + ": " + (e && e.message ? e.message : e)); }
if (!target) throw new Error(t("Installationspfad nicht gefunden"));
const staged = target.replace(/\.exfat$/i, "") + ".update.stage";
if (/\.exfat$/i.test(staged)) throw new Error(t("Ungültiger Bereitstellungspfad"));
try { FileSystem.mkdir(UPD_DIR, { recursive: true }); } catch (e) {}
for (const p of [UPD_DIR + "/apply.txt", UPD_DIR + "/apply.txt.tmp", UPD_DIR + "/pending.txt", UPD_DIR + "/applied.txt", UPD_DIR + "/result.txt", staged, staged + ".part", staged + ".resume", staged + ".complete"]) { try { FileSystem.remove(p); } catch (e) {} }
phase("downloading", 0);
setMessage(t("Update wird heruntergeladen … {0} %", 0));
const taskId = host().network.download(info.download_url, staged, { sha256: sha, expectedBytes: size, rejectHtml: true, resume: false, connections: 8 });
const task = networkTask(taskId, "Downloads.enqueue", staged);
let lastPct = -1;
const unsub = task.subscribe((s) => {
const total = Number(s.total) > 0 ? Number(s.total) : size;
const got = Math.max(Number(s.written) || 0, Number(s.received) || 0);
const pct = Math.max(0, Math.min(100, Math.floor(got * 100 / total)));
if (pct !== lastPct) { lastPct = pct; setSafe(() => setUpd((u) => u.status === "downloading" ? { ...u, percent: pct } : u)); setMessage(t("Update wird heruntergeladen … {0} %", pct)); }
});
try { await task.done; } finally { unsub(); }
const st = FileSystem.stat(staged);
if (!st || Number(st.size) !== size) throw new Error(t("Größe der heruntergeladenen Datei stimmt nicht"));
phase("verifying", 100);
setMessage(t(UPD_TEXT.verifying));
await new Promise((resolve2) => setTimeout(resolve2, 400));
const applyText = ["UPD1", "version=" + version, "target=" + target, "staged=" + staged, "size=" + size, "relaunch=1"].join("\n") + "\n";
FileSystem.writeFile(UPD_DIR + "/apply.txt.tmp", applyText, { sync: true });
try { FileSystem.remove(UPD_DIR + "/apply.txt"); } catch (e) {}
FileSystem.rename(UPD_DIR + "/apply.txt.tmp", UPD_DIR + "/apply.txt");
FileSystem.writeFile(UPD_DIR + "/pending.txt", version + "\n", { sync: true });
FileSystem.writeFile(UPD_DIR + "/applied.txt", sha + "\n" + size + "\n", { sync: true });
phase("installing", 100);
setMessage(t(UPD_TEXT.installing));
await new Promise((resolve2) => setTimeout(resolve2, 300));
let res;
try { res = SelfUpdate.arm(UPD_DIR); } catch (e) { res = e && e.message ? String(e.message) : String(e); }
if (res !== true) throw new Error(typeof res === "string" && res ? res : t("Update-Updater nicht verfügbar"));
armed = true;
await new Promise((resolve2) => setTimeout(resolve2, 1500));
host().exit(false);
} catch (e) {
if (!armed) for (const p of [UPD_DIR + "/apply.txt", UPD_DIR + "/apply.txt.tmp", UPD_DIR + "/pending.txt", UPD_DIR + "/applied.txt"]) { try { FileSystem.remove(p); } catch (x) {} }
const offline = !!(e && e.offline);
if (mounted.current) setUpd((u) => ({ ...u, status: offline ? "no_internet" : "failed", error: offline ? "" : e && e.message ? String(e.message) : String(e) }));
setMessage(offline ? t(UPD_TEXT.no_internet) : t(UPD_TEXT.failed) + (e && e.message ? " " + e.message : ""));
if (!armed) updBusy.current = false;
}
};
(0, import_react24.useEffect)(() => {
const url = ((data.config || {}).update_url || "").trim() || UPD_DEFAULT_URL;
if (!data.config || lastAutoUrl.current === url) return;
lastAutoUrl.current = url;
if (updBusy.current) return;
const timer = setTimeout(() => {
checkUpdate(true);
}, 400);
return () => clearTimeout(timer);
}, [!!data.config, data.config?.update_url]);
'''

BOOT_EFFECT = r'''(0, import_react24.useEffect)(() => {
let cancelled = false;
(async () => {
try { FileSystem.mkdir(UPD_DIR, { recursive: true }); } catch (e) {}
try { FileSystem.writeFile(UPD_DIR + "/booted.txt", APP_VERSION, { sync: true }); } catch (e) {}
let pending = "";
try { pending = String(FileSystem.readFile(UPD_DIR + "/pending.txt")).trim(); } catch (e) {}
if (!pending) return;
const ok = !!semver(pending) && verCmp(pending, APP_VERSION) === 0;
try { FileSystem.remove(UPD_DIR + "/pending.txt"); } catch (e) {}
if (cancelled) return;
if (ok) {
try {
const applied = String(FileSystem.readFile(UPD_DIR + "/applied.txt")).trim().split(/\r?\n/);
const sha = (applied[0] || "").trim().toLowerCase(), size2 = Number(applied[1]);
if (/^[0-9a-f]{64}$/.test(sha) && Number.isFinite(size2) && size2 > 0) {
FileSystem.writeFile("/data/PS5SaveGuard/install.json", JSON.stringify({ version: pending, exfat_sha256: sha, exfat_size: size2 }) + "\n", { sync: true });
}
} catch (e) {}
try { FileSystem.remove(UPD_DIR + "/applied.txt"); } catch (e) {}
setSafe(() => setUpd((u) => ({ ...u, status: "installed", latest: pending, lastCheck: Date.now(), percent: 100, error: "" })));
setMessage(t(UPD_TEXT.installed));
} else {
try { FileSystem.remove(UPD_DIR + "/applied.txt"); } catch (e) {}
let reason = "";
try { const r = String(FileSystem.readFile(UPD_DIR + "/result.txt")); const m = /^reason=(.*)$/m.exec(r); if (m) reason = m[1].trim().slice(0, 180); } catch (e) {}
setSafe(() => setUpd((u) => ({ ...u, status: "failed", error: reason })));
}
})();
return () => { cancelled = true; };
}, []);
'''

NEW_ABOUT = r'''(0, import_jsx_runtime.jsxs)(Panel, { children: [
(0, import_jsx_runtime.jsx)(Tx, { size: "section", children: t("Über SaveGuard") }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Aktuelle Version"), ": v", APP_VERSION] }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Verfügbare Version"), ": ", upd.latest ? "v" + updVer : "–"] }),
(0, import_jsx_runtime.jsxs)(Tx, { tone: upd.status === "available" || upd.status === "uptodate" || upd.status === "installed" ? "accent" : upd.status === "failed" || upd.status === "no_internet" ? "danger" : "normal", size: "hint", children: [t("Status"), ": ", updStatusText] }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Letzte Update-Prüfung"), ": ", upd.lastCheck ? fmtEpoch(upd.lastCheck) : t("Nie")] }),
upd.status === "downloading" && (0, import_jsx_runtime.jsx)(ProgressTrack, { percent: upd.percent || 0 }),
upd.changelog && (upd.status === "available" || upd.status === "installed") && (0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Änderungen in v{0}", updVer), ": ", upd.changelog] }),
upd.status === "failed" && upd.error && (0, import_jsx_runtime.jsxs)(Tx, { tone: "danger", size: "hint", children: [t("Details"), ": ", upd.error] }),
upd.status === "no_internet" && (0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: t("Prüfe die Internetverbindung der Konsole und versuche es erneut.") }),
upd.status === "available" && (0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: t("Das Update wird heruntergeladen, überprüft und anschließend installiert. SaveGuard startet danach neu.") }),
(0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", gap: ~18~, flexWrap: "wrap" }, children: [
upd.status === "checking" || updBusyNow ? (0, import_jsx_runtime.jsx)(DimButton, { title: t(updBusyNow ? updText : "Suche nach Updates …") }) : (0, import_jsx_runtime.jsx)(Button2, { title: t("Nach Updates suchen"), action: () => { checkUpdate(); } }),
upd.status === "available" && !updLocked ? (0, import_jsx_runtime.jsx)(Button2, { title: t("Jetzt aktualisieren"), focusKey: "updInstall", action: () => { setConfirm({ method: "update_install", b: { backup_id: "__update__", game_name: "v" + updVer, user_id: "", created_at: "" } }); } }) : (0, import_jsx_runtime.jsx)(DimButton, { title: t("Jetzt aktualisieren") })
] })
] }),
'''

NEW_CONFIRM_HINT = r'''confirm.method === "update_install" && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
(0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: t("SaveGuard wird heruntergeladen, überprüft und anschließend installiert. Die App startet danach neu. Schlägt das Update fehl, bleibt die aktuelle Version erhalten.") }),
upd.changelog && (0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Änderungen in v{0}", updVer), ": ", upd.changelog] }),
(0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: t("Während der Installation nicht die Konsole ausschalten.") })
] }),
'''

NEW_CONFIRM_BUTTONS = r'''confirm.method === "update_install" ? (0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", gap: ~24~, flexWrap: "wrap" }, children: [
(0, import_jsx_runtime.jsx)(Button2, { title: t("Abbrechen"), autoFocus: true, focusKey: "updateCancel", action: () => setConfirm(null) }),
(0, import_jsx_runtime.jsx)(Button2, { title: t("Jetzt installieren"), focusKey: "updateOk", action: () => { setConfirm(null); runUpdate(); } })
] }) : '''


def build_bundle(text, nm):
    text = text.rstrip(' \n')
    is_c = nm == 'C'
    N = (lambda x: x * 2) if is_c else (lambda x: x)
    def S(s):
        return re.sub(r'~(\d+)~', lambda m: str(N(int(m.group(1)))), s)
    def rep(old, new, cnt=1):
        nonlocal text
        old_s = S(old)
        c = text.count(old_s)
        if c != cnt:
            raise SystemExit(f'{nm}: expected {cnt} got {c} for: {old_s[:180]!r}')
        text = text.replace(old_s, S(new))
    def cut(start, end, new, cnt=1):
        nonlocal text
        if text.count(start) != cnt:
            raise SystemExit(f'{nm}: start marker count {text.count(start)} != {cnt}: {start[:120]!r}')
        i = text.index(start)
        j = text.find(end, i + len(start))
        if j < 0:
            raise SystemExit(f'{nm}: end marker not found: {end[:120]!r}')
        text = text[:i] + S(new) + text[j:]

    # ---- module-level update helpers -------------------------------------------------
    rep('var APP_VERSION = "0.4.0";', f'var APP_VERSION = "{VERSION}";')
    rep('var UPD_TEXT = { idle: "Noch nicht geprüft.", not_configured: "Update-Quelle nicht konfiguriert.", checking: "Suche nach Updates …", uptodate: "SaveGuard ist auf dem neuesten Stand.", available: "Update verfügbar.", no_internet: "Keine Internetverbindung.", failed: "Update fehlgeschlagen." };',
        NEW_UPD_TEXT)
    cut('var parseManifest = (j) => {', 'var fmtEpoch = (ms) => {', NEW_UPD_FUNCS)

    # ---- state / refs ----------------------------------------------------------------
    rep('const [upd, setUpd] = (0, import_react24.useState)({ status: "idle", latest: null, changelog: "", lastCheck: null });',
        'const [upd, setUpd] = (0, import_react24.useState)({ status: "idle", latest: null, changelog: "", lastCheck: null, percent: 0, error: "" });\nconst updRef = (0, import_react24.useRef)(upd);\nupdRef.current = upd;\nconst lastAutoUrl = (0, import_react24.useRef)(null);')

    # ---- keep the update dialog open across refreshes --------------------------------
    rep('old.method !== "delete_all" && !entries.backups.some',
        'old.method !== "delete_all" && old.method !== "update_install" && !entries.backups.some')

    # ---- polling pauses while an update request owns the single network worker --------
    rep('const refresh = async (requestFull = false) => {\nif (requestFull) queuedFull.current = true;',
        'const refresh = async (requestFull = false) => {\nif (updBusy.current) return;\nif (requestFull) queuedFull.current = true;')
    rep('} catch (error) {\nif (stillCurrent()) {\nconnected.current = false;\nlastFull.current = 0;\nsetOnline(false);\nsetMessage(error.message);\n}\n} finally {',
        '} catch (error) {\nif (stillCurrent() && !(updBusy.current && (error.code === "TIMEOUT" || /queue is full/.test(String(error.message || ""))))) {\nconnected.current = false;\nlastFull.current = 0;\nsetOnline(false);\nsetMessage(error.message);\n}\n} finally {')

    # ---- confirm focus ---------------------------------------------------------------
    rep('key = confirm.method === "backup_select" ? "batchSelectFirst" : confirm.method === "delete_all" ? "deleteAllCancel" : "confirmCancel";',
        'key = confirm.method === "backup_select" ? "batchSelectFirst" : confirm.method === "delete_all" ? "deleteAllCancel" : confirm.method === "update_install" ? "updateCancel" : "confirmCancel";')

    # ---- boot marker + pending update detection --------------------------------------
    rep('(0, import_react24.useEffect)(() => {\nrefresh(true);\n}, [viewKey]);',
        BOOT_EFFECT + '(0, import_react24.useEffect)(() => {\nrefresh(true);\n}, [viewKey]);')

    # ---- update check + install ------------------------------------------------------
    cut('const checkUpdate = async () => {', 'const changeConnection = (base, token) => {', NEW_CHECK_UPDATE)

    # ---- derived values --------------------------------------------------------------
    rep('''const updUrl = ((config || {}).update_url || "").trim();
const updText = t(updUrl ? UPD_TEXT[upd.status] || UPD_TEXT.idle : "Update-Quelle nicht konfiguriert.");''',
        '''const updUrl = ((config || {}).update_url || "").trim() || UPD_DEFAULT_URL;
const updBusyNow = upd.status === "downloading" || upd.status === "verifying" || upd.status === "installing";
const updVer = upd.latest ? String(upd.latest).replace(/^v/, "") : "";
const updText = t(UPD_TEXT[upd.status] || UPD_TEXT.idle);
const updStatusText = upd.status === "downloading" ? t("Update wird heruntergeladen … {0} %", upd.percent || 0) : updText;
const updLocked = !!(busy || active || updBusyNow);
const bkGrid = tab === 2 && !selected && !game && viewReady && data.backups.length > 0;
const bkFirstKey = bkGrid ? "bk_" + data.backups[0].backup_id : void 0;''')

    # ---- focus key forwarding on shared components -----------------------------------
    rep('var Button2 = ({ title, action, active = false, autoFocus = false, focusKey }) => (0, import_jsx_runtime.jsx)(motion.View, { autoFocus, focusKey, onPress: action,',
        'var Button2 = ({ title, action, active = false, autoFocus = false, focusKey, nextFocusDown, nextFocusUp, nextFocusLeft, nextFocusRight }) => (0, import_jsx_runtime.jsx)(motion.View, { autoFocus, focusKey, nextFocusDown, nextFocusUp, nextFocusLeft, nextFocusRight, onPress: action,')
    rep('var NavButton = ({ title, action, active }) => (0, import_jsx_runtime.jsxs)(motion.View, { onPress: action, whileFocus: lift, whilePress: press, transition: focusTransition,',
        'var NavButton = ({ title, action, active, focusKey, nextFocusDown }) => (0, import_jsx_runtime.jsxs)(motion.View, { focusKey, nextFocusDown, onPress: action, whileFocus: lift, whilePress: press, transition: focusTransition,')
    rep('var DeleteAllButton = ({ title, action, disabled }) => (0, import_jsx_runtime.jsxs)(motion.View, { onPress: disabled ? void 0 : action, focusable: !disabled, whileFocus: lift, whilePress: press,',
        'var DeleteAllButton = ({ title, action, disabled, focusKey, nextFocusDown, nextFocusUp }) => (0, import_jsx_runtime.jsxs)(motion.View, { focusKey, nextFocusDown, nextFocusUp, onPress: disabled ? void 0 : action, focusable: !disabled, whileFocus: lift, whilePress: press,')
    rep('var BackupCard = ({ b, open, t }) => (0, import_jsx_runtime.jsxs)(motion.View, { onPress: open, whileFocus: { x: 4 }, whilePress: press,',
        'var BackupCard = ({ b, open, t, focusKey, nextFocusUp, nextFocusDown }) => (0, import_jsx_runtime.jsxs)(motion.View, { focusKey, nextFocusUp, nextFocusDown, onPress: open, whileFocus: { x: 4 }, whilePress: press,')

    # ---- tab bar: L1/R1 key caps, Down skips the backups header actions into the grid --
    NEW_TAB_BAR = '''!confirm && (0, import_jsx_runtime.jsx)(View2, { style: { flexDirection: "row", alignItems: "center", gap: ~18~ }, children: [
(0, import_jsx_runtime.jsx)(KeyCap, { label: "L1" }),
(0, import_jsx_runtime.jsx)(View2, { style: { flex: 1, flexDirection: "row", gap: ~12~, backgroundColor: "#111525", borderRadius: ~24~, padding: ~12~, borderWidth: ~2~, borderColor: "#323A50" }, children: tabs.map((label, i) => (0, import_jsx_runtime.jsx)(NavButton, { title: t(label), active: i === tab, action: () => navigate(i), focusKey: "navTab" + i, nextFocusDown: bkFirstKey }, label)) }),
(0, import_jsx_runtime.jsx)(KeyCap, { label: "R1" })
] }),'''
    cut('!confirm && (0, import_jsx_runtime.jsx)(View2, { style: { flexDirection: "row", gap: ',
        '\n(0, import_jsx_runtime.jsx)(ScrollView2, { key: tab, style:{ flex: 1 }', NEW_TAB_BAR)

    # ---- backups grid: Up on the first row lands on the header actions ---------------
    rep('renderItem: ({ item }) => (0, import_jsx_runtime.jsx)(BackupCard, { b: item, open: () => setBackup(item), t }) })',
        'renderItem: ({ item, index }) => (0, import_jsx_runtime.jsx)(BackupCard, { b: item, open: () => setBackup(item), t, focusKey: "bk_" + item.backup_id, nextFocusUp: !game && !locked && data.backups.length > 0 && index < 3 ? "bkRestoreAll" : void 0 }) })')

    # ---- backups header actions: keys + Down returns to the grid ---------------------
    rep('(0, import_jsx_runtime.jsx)(Button2, { title: t("Alle wiederherstellen"), action: () => confirmAction("restore_all",',
        '(0, import_jsx_runtime.jsx)(Button2, { title: t("Alle wiederherstellen"), focusKey: "bkRestoreAll", nextFocusDown: bkFirstKey, action: () => confirmAction("restore_all",')
    rep('(0, import_jsx_runtime.jsx)(DeleteAllButton, { title: t("Alle Sicherungen löschen"), disabled: locked || !viewReady || data.backups.length === 0, action:',
        '(0, import_jsx_runtime.jsx)(DeleteAllButton, { title: t("Alle Sicherungen löschen"), focusKey: "bkDeleteAll", nextFocusDown: bkFirstKey, disabled: locked || !viewReady || data.backups.length === 0, action:')

    # ---- settings: move "Über SaveGuard" to the top and replace its content ----------
    about_start = '(0, import_jsx_runtime.jsxs)(Panel, { children: [\n(0, import_jsx_runtime.jsx)(Tx, { size: "section", children: t("Über SaveGuard") }),'
    connection_start = '(0, import_jsx_runtime.jsxs)(Panel, { children: [\n(0, import_jsx_runtime.jsx)(Tx, { size: "section", children: t("Verbindung") }),'
    if text.count(about_start) != 1:
        raise SystemExit(f'{nm}: about block start count {text.count(about_start)}')
    i0 = text.index(about_start)
    i1 = text.find(connection_start, i0)
    if i1 < 0:
        raise SystemExit(f'{nm}: connection panel not found after about block')
    text = text[:i0] + text[i1:]
    hero = '(0, import_jsx_runtime.jsx)(Tx, { size: "hero", children: t("Einstellungen") }),\n'
    if text.count(hero) != 1:
        raise SystemExit(f'{nm}: settings hero count {text.count(hero)}')
    text = text.replace(hero, hero + S(NEW_ABOUT))

    # ---- confirm dialog: update installation -----------------------------------------
    rep(': confirm.method === "delete_all" ? t("Alle Sicherungen löschen?") : t("Sicherung endgültig löschen?")',
        ': confirm.method === "delete_all" ? t("Alle Sicherungen löschen?") : confirm.method === "update_install" ? t("Update auf v{0} installieren?", updVer) : t("Sicherung endgültig löschen?")')
    rep('confirm.method !== "batch_cancel" && confirm.method !== "backup_select" && confirm.method !== "delete_all" && (0, import_jsx_runtime.jsxs)(Tx, { children: [\nconfirm.b.game_name,',
        'confirm.method !== "batch_cancel" && confirm.method !== "backup_select" && confirm.method !== "delete_all" && confirm.method !== "update_install" && (0, import_jsx_runtime.jsxs)(Tx, { children: [\nconfirm.b.game_name,')
    rep('confirm.method !== "restore_all" && confirm.method !== "batch_cancel" && confirm.method !== "backup_select" && confirm.method !== "delete_all" && (0, import_jsx_runtime.jsx)(Tx, { children: formatDate2(confirm.b.created_at) }),',
        'confirm.method !== "restore_all" && confirm.method !== "batch_cancel" && confirm.method !== "backup_select" && confirm.method !== "delete_all" && confirm.method !== "update_install" && (0, import_jsx_runtime.jsx)(Tx, { children: formatDate2(confirm.b.created_at) }),')
    rep('confirm.method === "backup_select" || confirm.method === "delete_all" ? null : (0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: confirm.method === "batch_cancel"',
        'confirm.method === "backup_select" || confirm.method === "delete_all" || confirm.method === "update_install" ? null : (0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: confirm.method === "batch_cancel"')
    rep('confirm.method === "delete_all" && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [\n(0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: t("Möchtest du wirklich alle mit SaveGuard erstellten Sicherungen löschen?',
        NEW_CONFIRM_HINT + 'confirm.method === "delete_all" && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [\n(0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: t("Möchtest du wirklich alle mit SaveGuard erstellten Sicherungen löschen?')
    rep('confirm.method === "backup_select" ? (0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", gap: ~24~, flexWrap: "wrap" }, children: [\n(0, import_jsx_runtime.jsx)(Button2, { title: t("Nur installierte Spiele ({0})", batchInstalled.length),',
        NEW_CONFIRM_BUTTONS + 'confirm.method === "backup_select" ? (0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", gap: ~24~, flexWrap: "wrap" }, children: [\n(0, import_jsx_runtime.jsx)(Button2, { title: t("Nur installierte Spiele ({0})", batchInstalled.length),')

    # ---- size check -------------------------------------------------------------------
    nb = text.encode('utf-8')
    orig_len = (E1 - S1) if nm == 'A' else (E2 - S2)
    if len(nb) > orig_len - 1:
        raise SystemExit(f'{nm}: bundle grew too much: {len(nb)} > {orig_len}')
    slack = orig_len - len(nb)
    nb = nb + b'\n' + b' ' * (slack - 1)
    return nb, slack


def main():
    global VERSION
    app_version = VERSION
    out_path = None
    args = sys.argv[1:]
    while args:
        if args[0] == '--app-version':
            app_version = args[1]
            args = args[2:]
        elif args[0] == '--out':
            out_path = pathlib.Path(args[1])
            args = args[2:]
        else:
            raise SystemExit(f'unknown argument: {args[0]}')
    app_version = app_version.strip()
    if not re.fullmatch(r'\d+\.\d+\.\d+', app_version):
        raise SystemExit(f'invalid app version: {app_version!r}')
    VERSION = app_version
    src_img = fix4dir / 'PS5_SaveGuard_GUI_v0.4.0_Motion.exfat'
    img = bytearray(src_img.read_bytes())
    bs = img[:512]
    fat_off, fat_len, heap_off, cluster_count, root_cluster = struct.unpack_from('<IIIII', bs, 80)
    bsz = 1 << bs[108]; cbytes = bsz * (1 << bs[109]); baseoff = heap_off * bsz
    co5 = baseoff + (5 - 2) * cbytes
    eb = bytes(img[co5:co5 + 41186313])
    new_eb = bytearray(eb)
    report = {}
    for nm, s, e in [('A', S1, E1), ('C', S2, E2)]:
        cur = eb[s:e].decode('utf-8')
        nb, slack = build_bundle(cur, nm)
        assert len(nb) == (e - s)
        new_eb[s:e] = nb
        outjs = base / f'bundle{nm}_fix5.js'
        outjs.write_bytes(nb)
        r = subprocess.run(['node', '--check', str(outjs)], capture_output=True, encoding='utf-8')
        if r.returncode != 0:
            raise SystemExit(f'{nm} node --check failed: {r.stderr[:1600]}')
        report[nm] = {'slack': slack}
    new_eb = bytes(new_eb)
    (base / 'eboot_fix5.bin').write_bytes(new_eb)
    img[co5:co5 + len(new_eb)] = new_eb
    outdir.mkdir(exist_ok=True)
    outimg = out_path or (outdir / f'PS5_SaveGuard_GUI_v{app_version}_Motion.exfat')
    if outimg.parent and not outimg.parent.exists():
        outimg.parent.mkdir(parents=True, exist_ok=True)
    outimg.write_bytes(img)
    # ship the updater helpers in the image root (/app0/updater.elf, /app0/relauncher.elf); reproducible mtime
    exfat_add.FIXED_TIME = datetime.datetime(2026, 12, 30, tzinfo=datetime.timezone.utc)
    exfat_add.add_files(outimg, [(proj / 'payload' / 'dist' / 'updater.elf', 'updater.elf'),
                                 (proj / 'payload' / 'dist' / 'relauncher.elf', 'relauncher.elf')])
    img = outimg.read_bytes()
    report['app_version'] = app_version
    report['image'] = {'file': str(outimg), 'crc32': '%08x' % (zlib.crc32(img) & 0xffffffff), 'sha256': hashlib.sha256(img).hexdigest(), 'size': len(img)}
    report['eboot'] = {'size': len(new_eb), 'sha256': hashlib.sha256(new_eb).hexdigest()}
    report['helpers'] = {}
    for name in ('updater.elf', 'relauncher.elf'):
        p = proj / 'payload' / 'dist' / name
        report['helpers'][name] = {'size': p.stat().st_size, 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
    print(json.dumps(report, indent=1))


if __name__ == '__main__':
    main()
