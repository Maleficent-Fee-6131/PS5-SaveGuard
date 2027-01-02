# Build PS5 SaveGuard GUI with the Re-Region tab, native transfer flow,
# compatibility confirmation, snapshot rollback and game-database settings.
# Starts from the v0.7.0 GUI (built by build_gui_fix6.py) and patches both JS
# bundles (1080p A, 4K C) in place inside the EXFAT eboot. Reproducible.
import pathlib, os, json, subprocess, hashlib, zlib, struct, re, sys, tempfile

HERE = pathlib.Path(__file__).resolve().parent
PROJ = HERE.parent
TEMP = pathlib.Path(os.environ.get('TEMP', tempfile.gettempdir())) / 'opencode' / 'review_v030'
S1, E1 = 27373728, 27921712
S2, E2 = 27921728, 28469735
EBOOT_SIZE = 41186313

NEW_HELPERS = r'''var profileNames = {};
var learnProfiles = (list) => { if (!Array.isArray(list)) return; for (const u of list) { if (u && typeof u === "object" && typeof u.user_id === "string" && u.user_id && typeof u.user_name === "string" && u.user_name) profileNames[u.user_id] = u.user_name; } };
var profileLabel = (id) => { if (typeof id !== "string" || !id) return ""; return profileNames[id] || profileNames["user_" + id] || id; };
var regionName = (r) => { r = String(r || "").toUpperCase(); return r === "AS" ? "ASIA" : r; };
var compatTone = (s) => s === "confirmed" ? "accent" : (s === "incompatible" || s === "unsupported") ? "danger" : "normal";
var compatLabel = (s, t) => ({ confirmed: t("Bestätigt"), partial: t("Teilweise"), unknown: t("Unbekannt"), incompatible: t("Inkompatibel"), unsupported: t("Nicht unterstützt"), identical_version: t("Gleiche Version"), untested: t("Nicht im Spiel getestet") }[s] || s || t("Unbekannt"));
var rpcReason = (e) => e && e.rpcError && e.rpcError.data && e.rpcError.data.reason ? e.rpcError.data.reason : (e && e.message ? e.message : String(e));
var portStageLabel = (s, t) => ({ prepare: t("Vorbereitung"), extract: t("Sicherung wird entpackt"), patch: t("Spielstände werden angepasst"), snapshot: t("Sicherung wird erstellt"), install: t("Spielstände werden installiert"), finalize: t("Abschluss"), done: t("Fertig"), error: t("Fehler") }[s] || s || t("Vorbereitung"));
var reasonLabel = (r, t) => {
if (!r) return "";
if (r === "native_reregion_available") return t("Portierung verfügbar (Beta)");
if (r === "compatibility_incompatible") return t("Dieses Spielpaar ist als inkompatibel markiert und blockiert.");
if (r === "not_a_native_reregion_candidate" || r === "compatibility_unsupported") return t("Dieses Spielpaar ist für die Portierung nicht geeignet.");
if (r === "database_unavailable") return t("Datenbank nicht verfügbar");
if (r === "title_not_in_database") return t("Ungetestet");
if (r.indexOf("target_save_exists") === 0 || r.indexOf("target_save_db_row_exists") === 0) return t("Für das Ziel existiert bereits ein Spielstand. Bitte Überschreiben bestätigen.");
if (r === "target_game_running") return t("Das Zielspiel läuft gerade und muss zuerst geschlossen werden.");
if (r.indexOf("reregion_pair_rejected:compatibility_") === 0) return t("Dieses Spielpaar ist als inkompatibel markiert und blockiert.");
if (r.indexOf("reregion_pair_rejected:") === 0) return t("Dieses Spielpaar ist für die Portierung nicht geeignet.");
if (r === "native_mount_services_unavailable") return t("Native Speicherdienste sind nicht verfügbar.");
if (r.indexOf("Zeitüberschreitung") === 0) return t("Zeitüberschreitung bei der Kompatibilitätsprüfung");
return r;
};
var fmtSaveTime = (sec) => { var n = Number(sec); if (!n) return "–"; return fmtEpoch(n * 1000); };
var ymdNow = () => { var m = /^(\d{2})\.(\d{2})\.(\d{4})/.exec(fmtEpoch(Date.now())); return m ? m[3] + "-" + m[2] + "-" + m[1] : "1970-01-01"; };
var PORT_HINT = "Bestätige, um SaveGuard zu schließen. Starte dann das Zielspiel und lade den Spielstand. Öffne SaveGuard danach erneut und melde das Ergebnis.";
var portPath = (fs, base) => fs.dataDir + "/saveguard-last-port" + (!base || base === defaultBase ? "" : "-" + base.replace(/[^a-zA-Z0-9.]/g, "_")) + ".json";
var readLastPortState = (fs, path) => {
if (!fs.exists(path)) return { value: null, corrupt: false };
try {
var raw = fs.readFile(path);
var v = JSON.parse(raw);
if (!v || typeof v !== "object" || Array.isArray(v) || (v.earlier != null && !Array.isArray(v.earlier))) throw Error();
return { value: v, corrupt: false };
} catch (e) { return { value: null, corrupt: true }; }
};
var readLastPort = (fs, path) => {
var st = readLastPortState(fs, path);
if (st.corrupt) throw Error();
return st.value;
};
var portKey = (v) => JSON.stringify([v.id, v.backup_id, v.backup_title_id, v.target_title_id, v.user_id, v.snapshot_dir, v.created_at]);
var pendingPorts = (v) => v ? [...(v.earlier || []), v].filter(x => x && x.pending === true && typeof x.backup_id === "string" && x.backup_id && typeof x.backup_title_id === "string" && typeof x.target_title_id === "string" && x.backup_title_id && x.target_title_id && x.backup_title_id !== x.target_title_id) : [];
var writeLastPort = (fs, p, v, previous) => {
var s = JSON.stringify(v);
if (JSON.stringify(readLastPort(fs, p)) !== JSON.stringify(previous)) throw Error();
fs.writeFile(p + ".tmp", s, { sync: true });
if (fs.readFile(p + ".tmp") !== s) throw Error();
fs.rename(p + ".tmp", p);
if (fs.readFile(p) !== s) throw Error();
};
var compatRequest = async (method, url, payload, timeoutMs) => {
var opts = { method, headers: { Accept: "application/json", "User-Agent": "SaveGuard/" + APP_VERSION }, maxBytes: 2 * 1024 * 1024 };
if (payload) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(payload); }
var id = host().network.request(url, opts);
var task = networkTask(id, "Http.request");
var timer = null;
try {
var limit = new Promise((_, reject) => { timer = setTimeout(() => reject(new Error("timeout")), timeoutMs || 20000); });
return await Promise.race([task.done, limit]);
} catch (e) { task.cancel(); throw e; }
finally { clearTimeout(timer); }
};
var GDB_BASE_URL = "https://raw.githubusercontent.com/Maleficent-Fee-6131/PS5-SaveGuard/main/gamedb/";
var GDB_MANIFEST_URL = GDB_BASE_URL + "gamedb_manifest.json";
var GDB_DIR = "/data/PS5SaveGuard/gamedb";
var GDB_STAGE = GDB_DIR + "/games.db.new";
var reCompatInfo = (c) => {
if (!c) return { state: "loading", canPort: false, tone: "normal" };
if (c.available === false || c.reason_key === "database_unavailable" || c.native_transfer?.reason_key === "database_unavailable") return { state: "unavailable", canPort: false, tone: "warning" };
if (c.status === "error") return { state: "error", canPort: false, tone: "danger" };
if (c.status === "incompatible" || c.status === "unsupported") return { state: "unsupported", canPort: false, tone: "danger" };
if (c.transfer_supported && c.native_transfer?.supported !== false) return { state: c.status === "confirmed" ? "supported" : "unknown", canPort: true, tone: c.status === "confirmed" ? "accent" : "warning" };
return { state: "unknown", canPort: false, tone: "warning" };
};
var reCompatLabel = (st, t) => st === "supported" ? t("Unterstützt") : st === "unsupported" ? t("Nicht unterstützt") : st === "unavailable" ? t("Datenbank nicht verfügbar") : st === "error" ? t("Prüfung fehlgeschlagen") : st === "loading" ? t("Wird geprüft …") : t("Ungetestet");
var buildReRegionGroups = (games) => {
const list = (games || []).filter((g) => g && g.is_game !== false);
const byConcept = new Map(), byKey = new Map();
for (const g of list) {
if (!g.has_save) continue;
const gr = String(g.db_region || g.region || "UNK").toUpperCase();
if (!gr) continue;
const saves = Array.isArray(g.users) && g.users.length ? g.users.map((u) => ({ title_id: g.title_id, name: g.name || g.db_canonical_name || g.title_id, platform: g.platform, region: gr, user_id: u.user_id || "", save_mtime: Number(u.save_mtime) || 0, save_size_bytes: Number(u.save_size_bytes) || 0, last_backup_id: u.last_backup_id || "" })) : [{ title_id: g.title_id, name: g.name || g.db_canonical_name || g.title_id, platform: g.platform, region: gr, user_id: "", save_mtime: 0, save_size_bytes: Number(g.save_size_bytes) || 0, last_backup_id: g.last_backup_id || "" }];
if (g.concept_id) { const k = String(g.concept_id); if (!byConcept.has(k)) byConcept.set(k, []); const a = byConcept.get(k); for (const s of saves) a.push(s); }
if (g.db_game_key) { if (!byKey.has(g.db_game_key)) byKey.set(g.db_game_key, []); const a = byKey.get(g.db_game_key); for (const s of saves) a.push(s); }
}
const out = [], seen = new Set();
for (const inst of list) {
if (!inst.installed || seen.has(inst.title_id)) continue;
seen.add(inst.title_id);
const ir = String(inst.db_region || inst.region || "UNK").toUpperCase();
const saves = [], seenS = new Set();
const add = (arr) => { for (const s of arr || []) { if (s.title_id === inst.title_id) continue; const k = s.title_id + "|" + s.user_id + "|" + s.region; if (seenS.has(k)) continue; seenS.add(k); saves.push(s); } };
if (inst.concept_id) add(byConcept.get(String(inst.concept_id)));
if (inst.db_game_key) add(byKey.get(inst.db_game_key));
if (saves.length) out.push({ installed: inst, ir, name: inst.name || inst.db_canonical_name || inst.title_id, saves });
}
return out;
};
var fmtNum = (v, lang) => { var s = String(v); return lang === "en" ? s : s.replace(".", ","); };
var fmtBytes = (n, lang) => { n = Number(n); if (!isFinite(n) || n < 0) return ""; if (n < 1e3) return Math.round(n) + " B"; if (n >= 1e12) return fmtNum((n / 1e12).toFixed(2), lang) + " TB"; if (n >= 1e9) return fmtNum((n / 1e9).toFixed(1), lang) + " GB"; if (n >= 1e6) return fmtNum((n / 1e6).toFixed(1), lang) + " MB"; return Math.round(n / 1e3) + " KB"; };
var fmtDateT = (s, t, lang) => {
if (!s) return t("Noch keine");
const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(String(s));
if (!m) return t("Unbekannt");
return (lang === "en" ? m[2] + "/" + m[3] + "/" + m[1] : m[3] + "." + m[2] + "." + m[1]) + "  " + m[4] + ":" + m[5] + " UTC";
};
var fetchAllBackups = async (cli, params) => {
let all = [], seen = new Set(), offset = 0, reported = null, incomplete = false, duplicates = 0, totalMissing = 0, invalid = 0, pages = 0;
let retried = false;
const validId = (id) => typeof id === "string" && /^backup_[0-9]+$/.test(id);
for (;;) {
all = []; seen = new Set(); offset = 0; reported = null; incomplete = false; duplicates = 0; totalMissing = 0; invalid = 0; pages = 0;
let changed = false, guard = 0;
while (guard++ < 500) {
const r = await cli("get_backups", Object.assign({ limit: 1000, offset }, params || {}));
const page = Array.isArray(r && r.backups) ? r.backups : [];
pages++;
const rawTotal = r && r.total;
const totalOk = typeof rawTotal === "number" && Number.isInteger(rawTotal) && rawTotal >= 0;
let total = totalOk ? rawTotal : page.length + offset;
if (!totalOk) { totalMissing++; incomplete = true; }
if (r && r.offset !== undefined && r.offset !== null && Number(r.offset) !== offset) { totalMissing++; incomplete = true; }
if (reported === null) reported = total; else if (total !== reported) { changed = true; incomplete = true; reported = total; }
if (total < offset + page.length) incomplete = true;
let added = 0;
for (const b of page) {
const id = b && validId(b.backup_id) ? b.backup_id : "";
const okRec = !!id && typeof b.title_id === "string" && b.title_id !== "" && typeof b.user_id === "string" && b.user_id !== "";
if (!id || seen.has(id)) { if (!id) invalid++; else { duplicates++; incomplete = true; } continue; }
if (!okRec) { invalid++; continue; }
seen.add(id); all.push(b); added++;
}
if (changed && !retried) break;
if (!page.length) { if (all.length + invalid < reported) incomplete = true; break; }
offset += page.length;
if (all.length + invalid >= reported) break;
if (added === 0) { incomplete = true; break; }
}
if (changed && !retried) { retried = true; continue; }
if (reported === null) reported = all.length;
if (all.length + invalid < Math.max(reported, 0)) incomplete = true;
if (duplicates || totalMissing) incomplete = true;
return { backups: all, total: Math.max(reported, all.length + invalid), incomplete, duplicates, invalid, pages, reportedTotal: reported };
}
};
var sameJson = (a, b) => { try { return JSON.stringify(a) === JSON.stringify(b); } catch (e) { return false; } };
var gameKey = (g) => g.title_id;
var bkKey = (b) => b.backup_id;
var reKey = (g) => g.installed.title_id;
var logKey = (l) => String((l && (l.id || l.log_id || l.event_id || l.seq)) || "") + "|" + String((l && (l.timestamp || l.created_at || l.ts)) || "") + "|" + String((l && l.event) || "") + "|" + String((l && (l.message || l.msg || "")) || "");
var __logUidMap = typeof WeakMap !== "undefined" ? new WeakMap() : null;
var __logUidSeq = 0;
var logUid = (l, i) => { if (!l || typeof l !== "object") return "x" + String(i); const id = l.id !== undefined && l.id !== null && String(l.id) !== "" ? l.id : (l.log_id !== undefined && l.log_id !== null && String(l.log_id) !== "" ? l.log_id : (l.event_id !== undefined && l.event_id !== null && String(l.event_id) !== "" ? l.event_id : l.seq)); if (id !== undefined && id !== null && String(id) !== "") return "id:" + String(id) + "|" + logKey(l); if (__logUidMap) { let u = __logUidMap.get(l); if (!u) { u = "u" + (++__logUidSeq); __logUidMap.set(l, u); } return u; } return logKey(l); };
var cleanDeep = (v, t) => {
if (v === undefined || v === null || v === "") return "–";
if (typeof v === "boolean") return v ? t("Ja") : t("Nein");
if (Array.isArray(v)) return v.map((x) => cleanDeep(x, t));
if (typeof v === "object") { const o = {}; for (const k of Object.keys(v)) o[k] = cleanDeep(v[k], t); return o; }
return String(v).replace(/(X-SaveGuard-Token|Authorization|Bearer|token)\s*[:=]?\s*[A-Za-z0-9_\-\.]{8,}/gi, "$1: [entfernt]");
};
var cleanVal = (v, t) => {
if (v === undefined || v === null || v === "") return "–";
if (typeof v === "boolean") return v ? t("Ja") : t("Nein");
if (typeof v === "object") { try { return JSON.stringify(cleanDeep(v, t)); } catch (e) { return String(v); } }
return cleanDeep(v, t);
};
var logView = (l, t, i) => {
const event = String((l && l.event) || "").trim();
const raw = String((l && (l.message || l.msg || l.text)) || "");
let lvl = String((l && (l.level || l.severity || l.status)) || "").toLowerCase();
if (!lvl) lvl = /fail|error|fehler|crash|abort/i.test(event + " " + raw) ? "error" : /warn|skip/i.test(event + " " + raw) ? "warning" : "info";
let tone = (lvl === "error" || lvl === "failed" || lvl === "critical") ? "danger" : (lvl === "warning" || lvl === "warn") ? "warning" : "normal";
let summary = raw.replace(/\s+/g, " ").trim();
if (/^(true|false)$/i.test(summary)) summary = summary.toLowerCase() === "true" ? t("Ja") : t("Nein");
if (!summary) summary = t(event ? "Ereignis" : "Keine Meldung");
const known = { service_paused: "Dienst pausiert", service_resumed: "Dienst fortgesetzt", backup_deleted: "Sicherung gelöscht", backup_created: "Sicherung erstellt", backup_restored: "Sicherung wiederhergestellt", config_updated: "Einstellungen gespeichert", auto_backup_skipped: "Automatische Sicherung übersprungen" };
const title = (lvl === "error" ? t("Fehler") + ": " : lvl === "warning" ? t("Warnung") + ": " : "") + (known[event] ? t(known[event]) : event ? event.replace(/_/g, " ") : t("Ereignis"));
const det = l && l.details !== undefined && l.details !== null ? cleanVal(l.details, t) : "";
const hay = (event + " " + raw + " " + (l && l.details !== undefined && l.details !== null ? JSON.stringify(l.details) : "")).toLowerCase();
let next = "";
if (/no space|enospc|disk full|speicher voll|storage full/.test(hay)) next = t("Speicherplatz prüfen und erneut versuchen.");
else if (/not_connected|destination|unavailable|e001|mount|laufwerk|usb|ziel|mirror_delete|console copy/.test(hay)) next = t("Ziel oder Laufwerk prüfen und erneut versuchen.");
else if (/timeout|verbindung|connection|network|offline|e011|already active|verbindung/.test(hay)) next = t("Verbindung prüfen und Status abgleichen, bevor du wiederholst.");
else if (tone === "danger") next = t("Status prüfen; nicht automatisch wiederholen.");
else if (tone === "warning") next = t("Hinweis prüfen.");
const affected = (l && ((l.title_id ? l.title_id : "") + (l.user_id ? (l.title_id ? " · " : "") + l.user_id : ""))) || (l && l.details && typeof l.details === "object" && l.details.title_id ? String(l.details.title_id) + (l.details.user_id ? " · " + l.details.user_id : "") : "");
return { uid: logUid(l, i), tone, title, summary, time: (l && (l.timestamp || l.created_at || l.ts)) || "", event: event || "–", level: lvl || "info", details: det, raw, next, affected };
};
var releaseText = (text) => {
let s = String(text || "").replace(/\r/g, "");
s = s.replace(/^#{1,6}\s*/gm, "").replace(/\*\*([^*]+)\*\*/g, "$1").replace(/`([^`]+)`/g, "$1").replace(/\[([^\]]+)\]\(([^)]+)\)/g, "$1").replace(/^\s*[-*]\s+/gm, "• ");
return s.split(/\n{2,}/).map((x) => x.trim()).filter(Boolean);
};
var trimWords = (s, n) => { s = String(s || ""); if (s.length <= n) return s; const cut = s.slice(0, n); const sp = cut.lastIndexOf(" "); return (sp > n * 0.5 ? cut.slice(0, sp) : cut) + " …"; };
var toneColor = (tone, size) => tone === "danger" ? "#FF9BA7" : tone === "warning" ? "#FFD27A" : tone === "accent" || tone === "success" ? "#74ECDC" : size === "hint" ? "#A4B1CA" : "#fff";
Tx = ({ children, tone = "normal", size = "body", lines }) => (0, import_jsx_runtime.jsx)(Text2, { numberOfLines: lines, style: size === "hero" ? { fontFamily: "Inter-Regular", fontSize: ~57~, color: toneColor(tone, "hero"), flexShrink: 1 } : size === "section" ? { fontFamily: "Inter-Regular", fontSize: ~38~, color: toneColor(tone, "section"), flexShrink: 1 } : size === "metric" ? { fontFamily: "Inter-Regular", fontSize: ~54~, color: toneColor(tone, "metric") } : size === "hint" ? { fontFamily: "Inter-Regular", fontSize: ~23~, color: toneColor(tone, "hint"), flexShrink: 1 } : { fontFamily: "Inter-Regular", fontSize: ~29~, color: toneColor(tone, "body"), flexShrink: 1 }, children });
Button2 = ({ title, action, active = false, autoFocus = false, focusKey, nextFocusDown, nextFocusUp, nextFocusLeft, nextFocusRight, disabled = false }) => (0, import_jsx_runtime.jsx)(motion.View, { autoFocus, focusKey, nextFocusDown, nextFocusUp, nextFocusLeft, nextFocusRight, onPress: disabled ? void 0 : action, focusable: !disabled, whileFocus: disabled ? void 0 : lift, whilePress: disabled ? void 0 : press, transition: focusTransition, style: (st) => { const base = { borderRadius: ~18~, paddingHorizontal: ~30~, paddingVertical: ~18~, backgroundColor: active ? "#1B2740" : "#171D30", borderWidth: 3, borderColor: active ? "#2F8F86" : "#323A50", opacity: disabled ? 0.45 : 1 }; return !disabled && st.focused ? [base, { backgroundColor: active ? "#24375A" : "#283950", borderColor: "#FFFFFF" }] : base; }, children: (0, import_jsx_runtime.jsx)(Tx, { tone: active ? "accent" : "normal", children: (active && String(title).indexOf("[x]") !== 0 ? "✓ " : "") + title }) });
DangerButton = ({ title, action, autoFocus = false, focusKey, nextFocusDown }) => (0, import_jsx_runtime.jsx)(motion.View, { autoFocus, focusKey, nextFocusDown, onPress: action, whileFocus: lift, whilePress: press, transition: focusTransition, style: (st) => [{ borderRadius: ~18~, paddingHorizontal: ~30~, paddingVertical: ~18~, backgroundColor: "#2A1620", borderWidth: 3, borderColor: "#FF9BA7" }, st.focused ? { backgroundColor: "#3A1C28", borderColor: "#FFFFFF" } : null], children: (0, import_jsx_runtime.jsx)(Tx, { tone: "danger", children: title }) });
Row3 = ({ label, value, action, focusKey, disabled = false, selected = false }) => (0, import_jsx_runtime.jsxs)(motion.View, { focusKey, onPress: disabled ? void 0 : action, focusable: !disabled, whileFocus: disabled ? void 0 : lift, transition: focusTransition, style: (st) => [{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", borderRadius: ~18~, borderWidth: 3, borderColor: "#323A50", backgroundColor: "#171D30", paddingHorizontal: ~30~, paddingVertical: ~18~, gap: ~18~, opacity: disabled ? 0.55 : 1 }, !disabled && st.focused ? { borderColor: "#FFFFFF", backgroundColor: "#283950" } : null], children: [
(0, import_jsx_runtime.jsx)(View2, { style: { flex: 1, minWidth: 0 }, children: (0, import_jsx_runtime.jsx)(Tx, { children: label }) }),
(0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", alignItems: "center", gap: ~18~, flexShrink: 0 }, children: [
(0, import_jsx_runtime.jsx)(Tx, { tone: "accent", children: (selected ? "✓ " : "") + String(value) }),
(0, import_jsx_runtime.jsx)(Text2, { style: { fontFamily: "Inter-Regular", fontSize: ~29~, color: "#72829D" }, children: "\u203A" })
] })
] });
NumericSetting = ({ label, value, min, max, edit, change, unit = "", disabled = false }) => (0, import_jsx_runtime.jsxs)(Panel, { children: [
(0, import_jsx_runtime.jsx)(Row3, { label, value: unit ? `${value} ${unit}` : value, action: edit, disabled }),
(0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", gap: ~18~, flexWrap: "wrap" }, children: [
(disabled || value <= min) ? (0, import_jsx_runtime.jsx)(DimButton, { title: "-10" }) : (0, import_jsx_runtime.jsx)(Button2, { title: "-10", action: () => change(Math.max(min, value - 10)) }),
(disabled || value <= min) ? (0, import_jsx_runtime.jsx)(DimButton, { title: "-1" }) : (0, import_jsx_runtime.jsx)(Button2, { title: "-1", action: () => change(Math.max(min, value - 1)) }),
(disabled || value >= max) ? (0, import_jsx_runtime.jsx)(DimButton, { title: "+1" }) : (0, import_jsx_runtime.jsx)(Button2, { title: "+1", action: () => change(Math.min(max, value + 1)) }),
(disabled || value >= max) ? (0, import_jsx_runtime.jsx)(DimButton, { title: "+10" }) : (0, import_jsx_runtime.jsx)(Button2, { title: "+10", action: () => change(Math.min(max, value + 10)) })
] })
] });
StorageCard = ({ id, label, storage, t, bytes, primary, fallback, loading, nextFocusUp, nextFocusDown, nextFocusLeft, nextFocusRight }) => {
const fraction = storage && storage.available && Number.isFinite(storage.total_bytes) && storage.total_bytes > 0 && Number.isFinite(storage.free_bytes) ? Math.max(0, Math.min(1, 1 - storage.free_bytes / storage.total_bytes)) : null;
const ok = !!(storage && storage.available), writable = !!(storage && storage.writable);
const status = loading ? t("Lädt …") : !storage ? t("Unbekannt") : !ok ? t("Nicht angeschlossen") : !writable ? t("Nur lesbar") : fraction === null ? t("Unbekannt") : t("Verbunden");
const role = primary ? t("Primärziel") : fallback ? t("Ersatzziel") : "";
const used = fraction !== null ? Math.max(0, storage.total_bytes - storage.free_bytes) : 0;
const pct = fraction !== null ? Math.round(fraction * 100) : null;
return (0, import_jsx_runtime.jsxs)(motion.View, { focusKey: "storage_" + id, nextFocusUp, nextFocusDown, nextFocusLeft, nextFocusRight, style: (st) => [{ flex: 1, borderRadius: ~24~, backgroundColor: "#171D30", borderWidth: 3, borderColor: primary ? "#74ECDC" : fallback ? "#FFD27A" : "#323A50", padding: ~24~, gap: ~12~ }, st.focused ? { borderColor: "#FFFFFF" } : null], children: [
(0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", alignItems: "center", gap: ~18~ }, children: [
(0, import_jsx_runtime.jsx)(View2, { style: { width: ~48~, height: ~30~, borderRadius: ~9~, backgroundColor: "#111525", borderWidth: 3, borderColor: "#72829D", justifyContent: "flex-end", padding: ~6~ }, children: (0, import_jsx_runtime.jsx)(View2, { style: ok ? { width: ~12~, height: ~6~, borderRadius: 14999, backgroundColor: "#74ECDC" } : { width: ~12~, height: ~6~, borderRadius: 14999, backgroundColor: "#FF9BA7" } }) }),
(0, import_jsx_runtime.jsx)(View2, { style: { flex: 1, minWidth: 0 }, children: (0, import_jsx_runtime.jsx)(Tx, { children: label }) })
] }),
(0, import_jsx_runtime.jsx)(Tx, { tone: !storage || loading ? "normal" : ok ? (writable ? "accent" : "warning") : "danger", size: "hint", children: status }),
role ? (0, import_jsx_runtime.jsx)(Tx, { tone: primary ? "accent" : "warning", size: "hint", children: role }) : null,
(0, import_jsx_runtime.jsx)(View2, { style: { height: ~12~, borderRadius: 14999, backgroundColor: "#111525", overflow: "hidden" }, children: (0, import_jsx_runtime.jsx)(View2, { style: [{ height: ~12~, borderRadius: 14999, backgroundColor: fraction === null ? "#323A50" : fraction > 0.9 ? "#FF9BA7" : "#A4A6FF" }, { width: `${(fraction ?? 0) * 100}%` }] }) }),
!loading && ok && fraction !== null ? (0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: [t("Belegt"), ": ", bytes(used), " / ", bytes(storage.total_bytes), " (", pct, " %) · ", t("Frei"), ": ", bytes(storage.free_bytes)] }) : null
] });
};
MetricCard = ({ label, value, info }) => (0, import_jsx_runtime.jsxs)(View2, { style: { flex: 1, borderRadius: ~24~, borderWidth: 2, borderColor: "#323A50", padding: ~24~, gap: ~12~, backgroundGradient: { type: "linear", to: "bottom right", stops: [{ color: "#202B40", offset: 0 }, { color: "#171D30", offset: 1 }] } }, children: [
(0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: label }),
(0, import_jsx_runtime.jsx)(Text2, { numberOfLines: 1, style: { fontFamily: "Inter-Regular", fontSize: ~54~, color: "#fff" }, children: String(value) }),
info ? (0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: info }) : null
] });
GameIcon = ({ game, base, token, large = false }) => {
const [failed, setFailed] = (0, import_react24.useState)(false);
const uri = game && game.icon_url;
(0, import_react24.useEffect)(() => setFailed(false), [base, uri, token, game && game.title_id]);
const box = large ? { width: ~168~, height: ~168~, borderRadius: ~18~ } : { width: ~120~, height: ~120~, borderRadius: ~12~ };
const initials = String((game && (game.name || game.title_id)) || "?").split(/\s+/).filter(Boolean).slice(0, 2).map((s) => s[0].toUpperCase()).join("") || "?";
if (!failed && !token && game && game.icon_available && typeof uri === "string" && uri.startsWith("/v1/icons/")) return (0, import_jsx_runtime.jsx)(Image2, { loading: "lazy", resizeMode: "cover", source: { uri: `${base}${uri}` }, onError: () => setFailed(true), style: { ...box, backgroundColor: "#111525" } });
return (0, import_jsx_runtime.jsxs)(View2, { style: { ...box, backgroundColor: "#202440", alignItems: "center", justifyContent: "center", gap: ~4~ }, children: [
(0, import_jsx_runtime.jsx)(Text2, { style: { fontFamily: "Inter-Regular", fontSize: large ? ~54~ : ~38~, color: "#74ECDC" }, children: initials }),
(0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: String((game && game.platform) || "PS5") })
] });
};
GameCard = ({ g, base, token, open, t, bytes, onFocus, focusKey, nextFocusUp }) => (0, import_jsx_runtime.jsxs)(motion.View, { focusKey, nextFocusUp, onPress: open, onFocus, whileFocus: lift, whilePress: press, transition: focusTransition, style: (st) => [{ width: ~584~, flexDirection: "row", alignItems: "flex-start", gap: ~18~, borderRadius: ~24~, backgroundColor: "#171D30", borderWidth: 3, borderColor: "#323A50", padding: ~18~ }, st.focused ? { borderColor: "#FFFFFF", backgroundColor: "#283950" } : null], children: [
(0, import_jsx_runtime.jsx)(GameIcon, { large: true, game: g, base, token }),
(0, import_jsx_runtime.jsxs)(View2, { style: { flex: 1, minWidth: 0, gap: ~8~ }, children: [
(0, import_jsx_runtime.jsx)(Text2, { numberOfLines: 2, style: { fontFamily: "Inter-Regular", fontSize: ~29~, color: "#fff", flexShrink: 1 }, children: g.name }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [g.platform, " · ", g.title_id] }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", tone: "accent", children: [t(g.backup_count === 1 ? "{0} Sicherung" : "{0} Sicherungen", g.backup_count || 0), " · ", g.running ? t("Spiel läuft") : g.has_save ? bytes(g.save_size_bytes) : t("Kein Spielstand")] })
] })
] });
BackupCard = ({ b, open, t, bytes, lang, focusKey, nextFocusUp, nextFocusDown, running = false }) => {
const missing = b.payload_available === false || b.integrity_status === "missing";
const corrupt = b.integrity_status === "corrupt";
const primary = missing ? "Datei fehlt" : corrupt ? "Beschädigt" : b.integrity_status === "verified" ? "Geprüft" : "Ungeprüft";
const parts = [primary];
if (missing && corrupt) parts.push("Beschädigt");
parts.push(b.protected ? "Geschützt" : "Löschschutz inaktiv");
if (running) parts.push("Spiel läuft");
const bad = missing || corrupt;
const good = !bad && b.integrity_status === "verified";
const barColor = bad ? "#FF9BA7" : good ? "#74ECDC" : "#FFD27A";
return (0, import_jsx_runtime.jsxs)(motion.View, { focusKey, nextFocusUp, nextFocusDown, onPress: open, whileFocus: lift, whilePress: press, transition: focusTransition, style: (st) => [{ width: ~584~, height: ~250~, flexDirection: "row", alignItems: "center", backgroundColor: "#171D30", borderRadius: ~24~, borderWidth: 3, borderColor: "#323A50", paddingHorizontal: ~18~, paddingVertical: ~14~, gap: ~14~ }, st.focused ? { borderColor: "#FFFFFF", backgroundColor: "#283950" } : null], children: [
(0, import_jsx_runtime.jsx)(View2, { style: { width: ~12~, height: ~180~, borderRadius: ~12~, backgroundColor: barColor, flexShrink: 0 } }),
(0, import_jsx_runtime.jsxs)(View2, { style: { flex: 1, minWidth: 0, gap: ~5~ }, children: [
(0, import_jsx_runtime.jsx)(Text2, { numberOfLines: 1, style: { fontFamily: "Inter-Regular", fontSize: ~29~, color: "#fff", flexShrink: 1 }, children: b.game_name }),
(0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", alignItems: "flex-start", gap: ~8~ }, children: [
(0, import_jsx_runtime.jsx)(View2, { style: { width: ~12~, height: ~12~, borderRadius: 14999, backgroundColor: barColor, flexShrink: 0, marginTop: ~7~ } }),
(0, import_jsx_runtime.jsx)(View2, { style: { flex: 1, minWidth: 0 }, children: (0, import_jsx_runtime.jsx)(Tx, { size: "hint", tone: bad ? "danger" : good ? "accent" : "warning", lines: 2, children: parts.map((p) => t(p)).join(" · ") }) })
] }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", lines: 2, children: [fmtDateT(b.created_at, t, lang), " · ", profileLabel(b.user_id) || "–"] }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", lines: 1, children: [t(typeLabel[b.backup_type] || b.backup_type), " · ", bytes(b.size_bytes), " · ", t(destination(b.destination))] })
] })
] });
};
NavButton = ({ title, action, active, focusKey, nextFocusDown }) => (0, import_jsx_runtime.jsxs)(motion.View, { focusKey, nextFocusDown, onPress: action, whileFocus: lift, whilePress: press, transition: focusTransition, style: (st) => { const base = { flex: 1, minWidth: 0, borderRadius: ~18~, paddingHorizontal: ~12~, paddingVertical: ~10~, gap: ~8~, backgroundColor: active ? "#1B2740" : "#111525", borderWidth: 3, borderColor: active ? "#2F8F86" : "#111525" }; return active ? [base, st.focused ? { backgroundColor: "#24375A", borderColor: "#FFFFFF" } : null] : [base, st.focused ? { backgroundColor: "#283950", borderColor: "#FFFFFF" } : null]; }, children: [
(0, import_jsx_runtime.jsx)(Text2, { numberOfLines: 2, style: { fontFamily: "Inter-Regular", fontSize: ~25~, color: active ? "#74ECDC" : "#fff", textAlign: "center", flexShrink: 1 }, children: title }),
(0, import_jsx_runtime.jsx)(View2, { style: { height: ~6~, borderRadius: 14999, backgroundColor: active ? "#74ECDC" : "transparent" } })
] });
SubTab = ({ title, active }) => (0, import_jsx_runtime.jsxs)(View2, { style: [{ flex: 1, minWidth: 0, borderRadius: ~18~, paddingHorizontal: ~14~, paddingVertical: ~10~, gap: ~8~, backgroundColor: active ? "#1B2740" : "#111525", borderWidth: 3, borderColor: active ? "#2F8F86" : "#323A50" }], children: [
(0, import_jsx_runtime.jsx)(Text2, { numberOfLines: 2, style: { fontFamily: "Inter-Regular", fontSize: ~25~, color: active ? "#74ECDC" : "#fff", textAlign: "center", flexShrink: 1 }, children: title }),
(0, import_jsx_runtime.jsx)(View2, { style: { height: ~6~, borderRadius: 14999, backgroundColor: active ? "#74ECDC" : "transparent" } })
] });
ReRegionCard = ({ g, index = 0, t, base, token, checks, locked, onOpen, nextUp }) => {
const inst = g.installed, saves = g.saves || [];
const installedReg = regionName(g.ir);
const knownInst = !!installedReg && installedReg !== "UNK";
const otherRegs = Array.from(new Set(saves.map((s) => regionName(s.region)).filter((r) => r && r !== "UNK" && r !== installedReg)));
const sameReg = knownInst && saves.some((s) => regionName(s.region) === installedReg);
const regionSummary = (knownInst && otherRegs.length) ? t("Abweichend: {0}", otherRegs.slice(0, 2).join(", ") + (otherRegs.length > 2 ? " +" + t("+{0} weitere", otherRegs.length - 2) : "")) : (knownInst && sameReg) ? t("Andere Title-ID · ebenfalls {0}", installedReg) : t("Andere Title-ID · Region unbekannt");
const warn = knownInst && otherRegs.length > 0;
return (0, import_jsx_runtime.jsxs)(motion.View, { focusKey: "reCard_" + inst.title_id, nextFocusUp: index < 3 ? nextUp : void 0, onPress: onOpen, whileFocus: lift, whilePress: press, transition: focusTransition, style: (st) => [{ width: ~584~, height: ~250~, flexDirection: "row", alignItems: "flex-start", gap: ~16~, borderRadius: ~24~, backgroundColor: "#171D30", borderWidth: 3, borderColor: "#323A50", padding: ~18~ }, st.focused ? { borderColor: "#FFFFFF", backgroundColor: "#283950" } : null], children: [
(0, import_jsx_runtime.jsx)(GameIcon, { large: true, game: inst, base, token }),
(0, import_jsx_runtime.jsxs)(View2, { style: { flex: 1, minWidth: 0, gap: ~7~ }, children: [
(0, import_jsx_runtime.jsx)(Text2, { numberOfLines: 2, style: { fontFamily: "Inter-Regular", fontSize: ~29~, color: "#fff", flexShrink: 1 }, children: g.name }),
(0, import_jsx_runtime.jsx)(Tx, { size: "hint", lines: 1, children: t("Installiert: {0}", installedReg || t("Unbekannt")) }),
(0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", alignItems: "flex-start", gap: ~8~ }, children: [
(0, import_jsx_runtime.jsx)(View2, { style: { width: ~12~, height: ~12~, borderRadius: 9999, backgroundColor: warn ? "#FFD27A" : "#74ECDC", marginTop: ~7~, flexShrink: 0 } }),
(0, import_jsx_runtime.jsx)(View2, { style: { flex: 1, minWidth: 0 }, children: (0, import_jsx_runtime.jsx)(Tx, { tone: warn ? "warning" : "normal", size: "hint", lines: 2, children: regionSummary }) })
] })
] })
] });
};
'''

APP_FUNCS = r'''const dbgLog = (msg) => { try { var dir = "/data/PS5SaveGuard/update"; var p = dir + "/gui_reregion_debug.log"; try { FileSystem.mkdir(dir, { recursive: true }); } catch (e) {} var prev = ""; try { prev = String(FileSystem.readFile(p) || ""); } catch (e) {} var line = String(Date.now()) + " " + msg + "\n"; if (prev.length > 12000) prev = prev.slice(-6000); FileSystem.writeFile(p, prev + line, { sync: true }); } catch (e) {} console.log("[SaveGuard][ReRegion] " + msg); };
const gdbHas = (m) => !data.capabilities?.methods || data.capabilities.methods.includes(m);
const loadGdbInfo = async () => {
setGdb((g) => ({ ...g, infoLoading: true, infoError: "" }));
try { const info = await client.current("get_gamedb_info"); setGdb((g) => ({ ...g, info, infoLoading: false, infoError: "" })); }
catch (e) { setGdb((g) => ({ ...g, infoLoading: false, infoError: reasonLabel(rpcReason(e), t) })); }
};
const runGdbAction = async (method) => {
if (!online || mutation.current) { setMessage(!online ? t("Sicherungsdienst nicht erreichbar") : t("Bitte kurz warten, ein Vorgang läuft")); return; }
mutation.current = true; setBusy(true); setMessage(t("Bitte warten …"));
try { await client.current(method); setMessage(t("Datenbank aktualisiert")); await loadGdbInfo(); }
catch (e) { setMessage(reasonLabel(rpcReason(e), t)); }
finally { mutation.current = false; setSafe(() => setBusy(false)); refresh(true); }
};
const runDeleteSave = async (c) => {
if (!c || !c.game || mutation.current) return;
if (!online) { setMessage(t("Sicherungsdienst nicht erreichbar")); return; }
const users = c.users && c.users.length ? c.users : (c.game.users || []).map((u) => u.user_id);
if (!users.length) { setMessage(t("Kein Spielstand vorhanden.")); return; }
mutation.current = true; setBusy(true);
let ok = 0, fail = 0, lastSnap = "", errors = [];
try {
for (let i = 0; i < users.length; i++) {
setMessage(t("Löschen läuft …") + " " + (i + 1) + "/" + users.length);
try {
const r = await longClient.current("delete_save_data", { title_id: c.game.title_id, user_id: users[i], platform: c.game.platform || "PS5" });
ok++; lastSnap = r.snapshot_dir || lastSnap;
dbgLog("deleted save " + c.game.title_id + " " + users[i] + " rows=" + r.rows_deleted + " snapshot=" + (r.snapshot_dir || ""));
} catch (e) {
fail++; errors.push(reasonLabel(rpcReason(e), t));
dbgLog("delete failed " + c.game.title_id + " " + users[i] + ": " + rpcReason(e));
}
}
if (ok) setMessage(t("Spielstand gelöscht") + " (" + ok + ")" + (lastSnap ? " · " + t("Snapshot") + ": " + lastSnap : ""));
else setMessage(t("Löschen fehlgeschlagen") + (errors.length ? ": " + errors[0] : ""));
setGame(null); setProfile(null); navigate(1);
} finally { mutation.current = false; setSafe(() => setBusy(false)); refresh(true); }
};
const openPort = async (b, presetTarget) => {
if (!b || b.platform !== "PS5") { setMessage(t("Nur PS5-Sicherungen können portiert werden.")); return; }
if (!gdbHas("native_reregion_backup")) { setMessage(t("Native Portierung wird vom Backend nicht unterstützt.")); return; }
setConfirm(null);
setPort({ backup: b, loading: true, variants: [], checks: {}, target: null, error: "", result: null, overwrite: false });
try {
const v = await client.current("get_game_variants", { title_id: b.title_id, limit: 50 });
const all = (v.variants || []).filter((x) => x.platform === "PS5" && x.title_id !== b.title_id);
const checks = {};
for (const x of all) {
try { checks[x.title_id] = await client.current("check_reregion", { source_title_id: b.title_id, target_title_id: x.title_id }); }
catch (e) { checks[x.title_id] = { status: "unknown", transfer_supported: false, reason_key: rpcReason(e), native_transfer: { supported: false, reason_key: rpcReason(e) } }; }
}
const target = presetTarget ? all.find((x) => x.title_id === presetTarget) || null : null;
setSafe(() => setPort((p) => p ? { ...p, loading: false, variants: all, checks, target } : p));
} catch (e) {
setSafe(() => setPort((p) => p ? { ...p, loading: false, error: reasonLabel(rpcReason(e), t) } : p));
}
};
const runPort = async () => {
const p = portRef.current;
if (!p || !p.target || mutation.current) return;
const targetGame = (data.games || []).find((g) => g.title_id === p.target.title_id);
if (targetGame && targetGame.running) { setPort((x) => ({ ...x, error: t("Das Zielspiel läuft gerade und muss zuerst geschlossen werden.") })); return; }
const params = { backup_id: p.backup.backup_id, target_title_id: p.target.title_id };
if (p.overwrite) params.overwrite = true;
mutation.current = true; setBusy(true); setMessage(t("Portierung läuft …"));
setPort((x) => x ? { ...x, progress: { active: true, percent: 0, stage: "prepare", step: 0, total: 0 } } : x);
let done = false;
const poll = (async () => {
while (!done) {
try {
const pr = await client.current("get_native_reregion_progress");
if (!done) setSafe(() => setPort((x) => x ? { ...x, progress: pr } : x));
} catch (e) {}
await new Promise((resolve2) => setTimeout(resolve2, 320));
}
})();
try {
let r = null, callErr = null;
try { r = await longClient.current("native_reregion_backup", params); } catch (e) { callErr = e; }
done = true;
await poll.catch(() => {});
if (callErr) throw callErr;
const rec = { backup_id: p.backup.backup_id, backup_title_id: p.backup.title_id, target_title_id: p.target.title_id, user_id: r.user_id || p.backup.user_id || "", snapshot_dir: r.snapshot_dir || "", created_at: fmtEpoch(Date.now()), slots: r.slots_installed || 0, st: r.slots_total || 0, ms: r.mirrors_skipped || 0, ow: !!r.target_overwritten, gn: p.backup.game_name || p.backup.name || p.backup.title_id, tn: (p.target && (p.target.name || p.target.canonical_name)) || p.target.title_id, pending: true };
setLastPort(rec); writeLastPort(FileSystem, rec);
setPort((x) => x ? { ...x, result: r, error: "", progress: null } : x);
setMessage(t("Portierung abgeschlossen – bitte im Spiel prüfen."));
} catch (e) {
done = true;
const msg = reasonLabel(rpcReason(e), t);
setPort((x) => x ? { ...x, error: msg, progress: null } : x); setMessage(msg);
} finally { done = true; mutation.current = false; setSafe(() => setBusy(false)); refresh(true); }
};
const submitPortCompat = async (status) => {
const p = portRef.current;
if (!p || !p.result || mutation.current) return;
mutation.current = true; setBusy(true);
try {
const today = ymdNow();
const limitations = status === "confirmed" ? "GUI: Nutzer hat den Spielstand im Zielspiel geladen und bestätigt." : "GUI: Nutzer meldet, dass der Spielstand im Zielspiel nicht funktioniert.";
await client.current("set_save_compatibility", { source_title_id: p.backup.title_id, target_title_id: p.target.title_id, status, tested_at: today, user_confirmed: true, source: "gui_user_in_game_test", limitations, notes: "Backup " + p.backup.backup_id + " -> " + p.target.title_id });
setMessage(status === "confirmed" ? t("Im Spiel bestätigt.") : t("Als nicht kompatibel gespeichert."));
await loadGdbInfo();
setPort((x) => x && x.result ? { ...x, result: { ...x.result, _confirmed: status } } : x);
} catch (e) { setMessage(reasonLabel(rpcReason(e), t)); }
finally { mutation.current = false; setSafe(() => setBusy(false)); refresh(true); }
};
const skipPortFeedback = () => {
const p = portRef.current;
if (!p || !p.result || mutation.current) return;
const stored = readLastPort(FileSystem);
if (stored && p.result.snapshot_dir && stored.snapshot_dir === p.result.snapshot_dir) {
const upd = { ...stored, feedback_pending: false, feedback: "untested" };
setLastPort(upd); writeLastPort(FileSystem, upd);
}
setMessage(t("Nicht im Spiel getestet"));
setPort((x) => x && x.result ? { ...x, result: { ...x.result, _dismissed: true } } : x);
};
const runRollback = async (b) => {
if (!b || !b.snapshot_dir || mutation.current) return;
mutation.current = true; setBusy(true); setMessage(t("Rollback läuft …"));
try {
await longClient.current("rollback_native_reregion", { snapshot_dir: b.snapshot_dir, target_title_id: b.target_title_id, user_id: b.user_id || "" });
setMessage(t("Portierung zurückgerollt."));
if (lastPort && lastPort.snapshot_dir === b.snapshot_dir) { setLastPort(null); writeLastPort(FileSystem, null); }
setPort(null);
await loadGdbInfo();
} catch (e) { setMessage(reasonLabel(rpcReason(e), t)); }
finally { mutation.current = false; setSafe(() => setBusy(false)); refresh(true); }
};
const renderPort = () => {
const p = port;
if (!p) return null;
const targetGame = p.target ? (data.games || []).find((g) => g.title_id === p.target.title_id) : null;
const check = p.target ? (p.checks || {})[p.target.title_id] : null;
return (0, import_jsx_runtime.jsxs)(Panel, { children: [
(0, import_jsx_runtime.jsx)(Tx, { size: "hero", children: t("Save in andere Version portieren") }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [p.backup.game_name, " · ", p.backup.title_id, " · ", p.backup.backup_id, " · ", profileLabel(p.backup.user_id) || "–"] }),
p.loading && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
(0, import_jsx_runtime.jsx)(Tx, { children: t("Varianten und Kompatibilität werden geladen …") }),
(0, import_jsx_runtime.jsx)(Button2, { title: t("Abbrechen"), autoFocus: true, focusKey: "portCancel", action: () => setPort(null) })
] }),
p.error && (0, import_jsx_runtime.jsx)(Tx, { tone: "danger", size: "hint", children: p.error }),
p.result ? (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
(0, import_jsx_runtime.jsx)(Tx, { tone: "accent", size: "section", children: t("Portierung abgeschlossen") }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Slots installiert"), ": ", p.result.slots_installed, "/", p.result.slots_total, " · ", t("Mirrors übersprungen"), ": ", p.result.mirrors_skipped || 0, " · ", t("Ziel überschrieben"), ": ", p.result.target_overwritten ? t("Ja") : t("Nein")] }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Status"), ": ", p.result.compatibility_status || "technically_installed_unconfirmed", " · ", t("Im Spiel bestätigt"), ": ", p.result.in_game_confirmed ? t("Ja") : t("Nein")] }),
p.result.snapshot_dir && (0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Snapshot"), ": ", p.result.snapshot_dir] }),
(0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: t(PORT_HINT) }),
p.result._confirmed && (0, import_jsx_runtime.jsxs)(Tx, { tone: p.result._confirmed === "confirmed" ? "accent" : "danger", size: "hint", children: [t("Gespeichert"), ": ", compatLabel(p.result._confirmed, t)] }),
(0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", gap: ~18~, flexWrap: "wrap" }, children: [
!p.result._confirmed && !locked && (0, import_jsx_runtime.jsx)(Button2, { title: t("Im Spiel bestätigt"), focusKey: "portConfirmOk", action: () => submitPortCompat("confirmed") }),
!p.result._confirmed && !locked && (0, import_jsx_runtime.jsx)(Button2, { title: t("Hat nicht funktioniert"), action: () => submitPortCompat("incompatible") }),
(0, import_jsx_runtime.jsx)(Button2, { title: t("Schließen"), action: () => setPort(null) })
] })
] }) : (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
!p.target && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
(0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: t("Zielversion auswählen") }),
p.variants && p.variants.length ? p.variants.map((v) => {
const c = (p.checks || {})[v.title_id] || {};
const ok = !!c.transfer_supported;
return (0, import_jsx_runtime.jsxs)(motion.View, { onPress: () => { if (!ok) { setPort((x) => ({ ...x, error: reasonLabel(c.native_transfer?.reason_key || c.reason_key || "not_a_native_reregion_candidate", t) })); return; } setPort((x) => ({ ...x, target: v, error: "", overwrite: false })); }, whileFocus: { x: 3 }, transition: focusTransition, style: (st) => [{ borderRadius: ~18~, borderWidth: ~3~, borderColor: "#323A50", backgroundColor: "#171D30", paddingHorizontal: ~24~, paddingVertical: ~14~, gap: ~6~ }, st.focused ? { borderColor: "#74ECDC", backgroundColor: "#283950" } : null], children: [
(0, import_jsx_runtime.jsxs)(Tx, { children: [v.name || v.canonical_name || v.title_id, " · ", v.region, " · ", v.title_id] }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", tone: compatTone(c.status), children: [compatLabel(c.status, t), " · ", ok ? t("Portierung verfügbar (Beta)") : reasonLabel(c.native_transfer?.reason_key || c.reason_key || "not_a_native_reregion_candidate", t)] })
] }, v.title_id);
}) : !p.loading && (0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: t("Keine andere PS5-Variante dieses Spiels in der Datenbank gefunden.") }),
!p.loading && (0, import_jsx_runtime.jsx)(Button2, { title: t("Abbrechen"), action: () => setPort(null) })
] }),
p.target && !p.result && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
(0, import_jsx_runtime.jsxs)(Tx, { children: [t("Ziel"), ": ", p.target.name, " · ", p.target.region, " · ", p.target.title_id] }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Kompatibilität"), ": ", compatLabel(check?.status, t), " · ", check?.native_transfer?.reason_key ? reasonLabel(check.native_transfer.reason_key, t) : ""] }),
check?.compatibility_record && (0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Test"), ": ", check.compatibility_record.tested_at || "–", " · ", check.compatibility_record.limitations || ""] }),
check?.status === "unknown" && (0, import_jsx_runtime.jsx)(Tx, { tone: "danger", size: "hint", children: t("Dieses Paar wurde noch nicht im Spiel getestet. Die Portierung kann funktionieren, muss aber nicht.") }),
(0, import_jsx_runtime.jsx)(Tx, { tone: targetGame?.running ? "danger" : "normal", size: "hint", children: targetGame?.running ? t("Das Zielspiel läuft gerade und muss zuerst geschlossen werden.") : targetGame ? (targetGame.installed ? t("Zielspiel ist installiert.") : t("Zielspiel ist nicht installiert.")) : t("Zielspiel nicht in der Spieleliste gefunden.") }),
p.progress && p.progress.active && (0, import_jsx_runtime.jsxs)(View2, { style: { gap: ~6~ }, children: [
(0, import_jsx_runtime.jsx)(ProgressTrack, { percent: p.progress.percent || 0 }),
(0, import_jsx_runtime.jsxs)(Tx, { tone: "accent", size: "hint", children: [t("Portierung läuft …"), " ", p.progress.percent || 0, " % · ", portStageLabel(p.progress.stage, t), p.progress.total > 0 ? " · " + t("Slot {0}/{1}", Math.min(p.progress.step || 1, p.progress.total), p.progress.total) : ""] })
] }),
targetGame?.has_save && (0, import_jsx_runtime.jsx)(Tx, { tone: "danger", size: "hint", children: t("Für die Zielversion existiert bereits ein Spielstand. Er wird nur mit ausdrücklicher Bestätigung ersetzt; vorher wird ein vollständiger Snapshot angelegt.") }),
(0, import_jsx_runtime.jsx)(Button2, { title: t("Vorhandenen Spielstand überschreiben") + ": " + (p.overwrite ? t("Ja") : t("Nein")), active: !!p.overwrite, action: () => setPort((x) => ({ ...x, overwrite: !x.overwrite })) }),
(0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: t("Die Quellsicherung bleibt unverändert. Der Installationsstatus ist zunächst „technisch installiert, nicht bestätigt“.") }),
(0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", gap: ~18~, flexWrap: "wrap" }, children: [
!locked && !targetGame?.running && !(targetGame?.has_save && !p.overwrite) && (0, import_jsx_runtime.jsx)(Button2, { title: t("Portieren"), focusKey: "portRun", action: () => runPort() }),
(0, import_jsx_runtime.jsx)(Button2, { title: t("Andere Version wählen"), action: () => setPort((x) => ({ ...x, target: null, error: "", overwrite: false })) }),
(0, import_jsx_runtime.jsx)(Button2, { title: t("Abbrechen"), action: () => setPort(null) })
] })
] })
] })
] });
};
const renderGamedbSettings = () => {
const gi = gdb.info;
return (0, import_jsx_runtime.jsxs)(Panel, { children: [
(0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: ~18~ }, children: [
(0, import_jsx_runtime.jsx)(Tx, { size: "section", children: t("Spiele-Datenbank") }),
(0, import_jsx_runtime.jsx)(Button2, { title: t("Aktualisieren"), action: () => loadGdbInfo() })
] }),
gdb.infoLoading && (0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: t("Datenbank wird geladen …") }),
gdb.infoError && (0, import_jsx_runtime.jsx)(Tx, { tone: "danger", size: "hint", children: gdb.infoError }),
gi && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
(0, import_jsx_runtime.jsxs)(Tx, { tone: gi.available ? "accent" : "danger", size: "hint", children: [t("Status"), ": ", gi.available ? t("Verfügbar") : t("Nicht verfügbar"), gi.path ? " · " + gi.path : ""] }),
gi.available && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Version"), ": ", gi.db_version || "–", " · ", t("Schema"), ": ", gi.schema_version || "–", " · ", t("Erstellt"), ": ", gi.generated_at || "–"] }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Quelle"), ": ", gi.source?.name || "–", " (", gi.source?.license || "–", ") · ", t("Größe"), ": ", formatBytes2(gi.database_size_bytes || 0)] }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Spiele"), ": ", gi.counts?.games ?? "–", " · ", t("Releases"), ": ", gi.counts?.releases ?? "–", " · ", t("Titel"), ": ", gi.counts?.titles ?? "–"] }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Cover-Cache"), ": ", gi.cover_cache?.files ?? 0, " ", t("Dateien"), " · ", formatBytes2(gi.cover_cache?.bytes || 0)] })
] }),
(0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", gap: ~18~, flexWrap: "wrap" }, children: [
!locked && gdbHas("reload_gamedb") && (0, import_jsx_runtime.jsx)(Button2, { title: t("Datenbank neu laden"), action: () => runGdbAction("reload_gamedb") }),
!locked && gdbHas("clear_cover_cache") && (0, import_jsx_runtime.jsx)(Button2, { title: t("Cover-Cache leeren"), action: () => runGdbAction("clear_cover_cache") })
] })
] })
] });
};
const renderReRegion = () => {
const groups = buildReRegionGroups(data.games || []);
const sel = reSel ? groups.find((g) => g.installed.title_id === reSel) : null;
if (sel) {
const inst = sel.installed;
return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
(0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: ~24~ }, children: [
(0, import_jsx_runtime.jsx)(Tx, { size: "hero", children: sel.name }),
(0, import_jsx_runtime.jsx)(Button2, { title: t("Zurück zur Liste"), autoFocus: true, focusKey: "reBack", action: () => { dbgLog("back to list"); setReSel(null); } })
] }),
(0, import_jsx_runtime.jsxs)(Panel, { children: [
(0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", gap: ~24~, alignItems: "flex-start" }, children: [
(0, import_jsx_runtime.jsx)(GameIcon, { large: true, game: inst, base: connection.base, token: connection.token }),
(0, import_jsx_runtime.jsxs)(View2, { style: { flex: 1, minWidth: 0, gap: ~8~ }, children: [
(0, import_jsx_runtime.jsxs)(Tx, { tone: "accent", children: [t("Zielregion"), ": ", regionName(sel.ir)] }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Installierte Region: {0}", regionName(sel.ir)), " · ", inst.title_id, " · ", inst.platform] })
] })
] }),
(0, import_jsx_runtime.jsx)(Tx, { size: "section", children: t("Spielstände mit anderer Title-ID") })
] }),
sel.saves.map((s, idx) => {
const k = s.title_id + "|" + inst.title_id;
const c = reChecks[k];
const ri = reCompatInfo(c);
const tone = ri.tone;
const statusText = reCompatLabel(ri.state, t) + (ri.state === "unsupported" && c && (c.native_transfer?.reason_key || c.reason_key) ? " · " + reasonLabel(c.native_transfer?.reason_key || c.reason_key, t) : "");
const backup = s.last_backup_id ? { backup_id: s.last_backup_id, title_id: s.title_id, game_name: s.name, user_id: s.user_id, platform: s.platform } : null;
return (0, import_jsx_runtime.jsxs)(Panel, { children: [
(0, import_jsx_runtime.jsxs)(Tx, { children: [t("Herkunftsregion"), ": ", regionName(s.region), " · ", t("Title-ID"), ": ", s.title_id, s.user_id ? " · " + profileLabel(s.user_id) : ""] }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Datum und Uhrzeit"), ": ", fmtSaveTime(s.save_mtime), " · ", t("Speichergröße"), ": ", formatBytes2(s.save_size_bytes)] }),
(0, import_jsx_runtime.jsxs)(Tx, { tone, size: "hint", children: [t("Kompatibilitätsstatus"), ": ", statusText, c && !ok && !failed && c.native_transfer?.reason_key ? " · " + reasonLabel(c.native_transfer.reason_key, t) : ""] }),
c && c.compatibility_record?.limitations && (0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Test"), ": ", c.compatibility_record.tested_at || "–", " · ", c.compatibility_record.limitations] }),
(0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", gap: ~18~, flexWrap: "wrap", alignItems: "center" }, children: [
ok && !locked && backup && (0, import_jsx_runtime.jsx)(Button2, { title: t("Portieren"), action: () => openPort(backup, inst.title_id) }),
ok && !backup && (0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: t("Keine Sicherung vorhanden – bitte zuerst eine Sicherung dieses Spielstands erstellen.") }),
!ok && c && !failed && (0, import_jsx_runtime.jsx)(Tx, { tone: "danger", size: "hint", children: t("Nicht unterstützte Konvertierung") })
] })
] }, s.title_id + "|" + s.user_id + "|" + idx);
}),
lastPort && (0, import_jsx_runtime.jsxs)(Panel, { children: [
(0, import_jsx_runtime.jsx)(Tx, { size: "section", children: t("Letzte Portierung") }),
(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [lastPort.backup_title_id, " → ", lastPort.target_title_id, " · ", lastPort.created_at || "", " · Snapshot: ", lastPort.snapshot_dir || "–"] }),
!locked && lastPort.snapshot_dir && (0, import_jsx_runtime.jsx)(Button2, { title: t("Portierung zurückrollen"), action: () => setConfirm({ method: "rollback_region", b: lastPort }) })
] })
] });
}
const reFirstKey = groups.length ? "reCard_" + groups[0].installed.title_id : void 0;
const reHasRollback = !!(lastPort && lastPort.snapshot_dir);
return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
(0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: ~24~ }, children: [
(0, import_jsx_runtime.jsxs)(View2, { style: { gap: ~6~, flex: 1, minWidth: 0 }, children: [
(0, import_jsx_runtime.jsx)(Tx, { size: "hero", children: t("Re-Region") }),
reHasRollback && (0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [t("Letzte Portierung"), ": ", lastPort.backup_title_id || "", " → ", lastPort.target_title_id || "", " · ", lastPort.created_at || ""] })
] }),
(0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", alignItems: "center", gap: ~18~, flexWrap: "wrap" }, children: [
!locked ? (0, import_jsx_runtime.jsx)(Button2, { title: t("Aktualisieren"), focusKey: "reRefresh", nextFocusDown: reFirstKey, action: () => refresh(true) }) : (0, import_jsx_runtime.jsx)(DimButton, { title: t("Aktualisieren") }),
(!locked && reHasRollback) ? (0, import_jsx_runtime.jsx)(Button2, { title: t("Portierung zurückrollen"), focusKey: "reRollback", nextFocusDown: reFirstKey, action: () => setConfirm({ method: "rollback_region", b: lastPort }) }) : (0, import_jsx_runtime.jsx)(DimButton, { title: t("Portierung zurückrollen") })
] })
] }),
!data.games ? (0, import_jsx_runtime.jsx)(Panel, { children: (0, import_jsx_runtime.jsx)(Tx, { children: t("Spiele werden geladen …") }) }) : groups.length ? (0, import_jsx_runtime.jsx)(View2, { style: { flexDirection: "row", flexWrap: "wrap", gap: ~16~ }, children: groups.map((g, gi) => {
const ivals = Array.from(new Set(g.saves.map((s) => regionName(s.region))));
return (0, import_jsx_runtime.jsxs)(motion.View, { focusKey: "reCard_" + g.installed.title_id, nextFocusUp: gi < 3 ? "reRefresh" : void 0, onPress: () => { try { dbgLog("select " + g.installed.title_id); setReSel(g.installed.title_id); } catch (e) { dbgLog("select failed " + (e && e.message ? e.message : String(e))); } }, whileFocus: { y: -4 }, whilePress: press, transition: focusTransition, style: (st) => [{ width: ~584~, minHeight: ~244~, flexDirection: "row", alignItems: "flex-start", gap: ~18~, borderRadius: ~24~, backgroundColor: "#171D30", borderWidth: ~3~, borderColor: "#323A50", padding: ~22~ }, st.focused ? { borderColor: "#74ECDC", backgroundColor: "#283950" } : null], children: [
(0, import_jsx_runtime.jsx)(GameIcon, { large: true, game: g.installed, base: connection.base, token: connection.token }),
(0, import_jsx_runtime.jsxs)(View2, { style: { flex: 1, minWidth: 0, gap: ~10~ }, children: [
(0, import_jsx_runtime.jsx)(Text2, { numberOfLines: 3, style: { fontFamily: "Inter-Regular", fontSize: ~29~, color: "#fff", flexShrink: 1 }, children: g.name }),
(0, import_jsx_runtime.jsx)(View2, { style: { flexShrink: 1 }, children: (0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: t("Installierte Region: {0}", regionName(g.ir)) }) }),
(0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", alignItems: "flex-start", gap: ~8~ }, children: [
(0, import_jsx_runtime.jsx)(View2, { style: { width: ~14~, height: ~14~, borderRadius: 9999, backgroundColor: "#FF9BA7", marginTop: ~6~, flexShrink: 0 } }),
(0, import_jsx_runtime.jsx)(View2, { style: { flex: 1, minWidth: 0 }, children: (0, import_jsx_runtime.jsx)(Tx, { tone: "danger", size: "hint", children: t("Abweichende Spielstände: {0}", ivals.join(", ")) }) })
] })
] })
] }, g.installed.title_id);
}) }) : (0, import_jsx_runtime.jsx)(Panel, { children: (0, import_jsx_runtime.jsx)(Tx, { children: t("Keine Spielstände mit abweichender Title-ID gefunden.") }) })
] });
};
const renderReRegionSafe = () => {
try { return renderReRegion(); }
catch (e) {
dbgLog("render error " + (e && e.message ? e.message : String(e)));
return (0, import_jsx_runtime.jsx)(Panel, { children: (0, import_jsx_runtime.jsxs)(View2, { style: { gap: ~12~ }, children: [
(0, import_jsx_runtime.jsx)(Tx, { tone: "danger", children: t("Detailansicht konnte nicht geladen werden.") }),
(0, import_jsx_runtime.jsx)(Button2, { title: t("Zurück zur Liste"), autoFocus: true, focusKey: "reBack", action: () => setReSel(null) })
] }) });
}
};
(0, import_react24.useEffect)(() => {
dbgLog("app ready tabs=" + tabs.length);
}, []);
(0, import_react24.useEffect)(() => {
dbgLog("tab " + tab);
}, [tab]);
(0, import_react24.useEffect)(() => {
if (reSel) dbgLog("detail shown " + reSel);
}, [reSel]);
(0, import_react24.useEffect)(() => {
if (tab === 5 && !gdbRef.current.info && !gdbRef.current.infoLoading) loadGdbInfo();
}, [tab]);
(0, import_react24.useEffect)(() => {
if (tab !== 3 || !data.games) return;
const groups = buildReRegionGroups(data.games);
const need = [];
for (const g of groups) for (const s of g.saves) {
const k = s.title_id + "|" + g.installed.title_id;
if (!(k in reChecksRef.current)) need.push([k, s.title_id, g.installed.title_id]);
}
if (!need.length || reLoadingRef.current) return;
reLoadingRef.current = true;
dbgLog("checks start " + need.length);
(async () => {
const upd = {};
for (const [k, src, dst] of need) {
try { upd[k] = await client.current("check_reregion", { source_title_id: src, target_title_id: dst }); }
catch (e) { const why = rpcReason(e); dbgLog("check failed " + k + ": " + why); upd[k] = { status: "error", transfer_supported: false, reason_key: why, native_transfer: { supported: false, reason_key: why } }; }
}
const next = { ...reChecksRef.current, ...upd };
reChecksRef.current = next; reLoadingRef.current = false;
dbgLog("checks loaded " + Object.keys(upd).length);
setSafe(() => setReChecks(next));
})();
}, [tab, data.games]);
'''

EXTRA_TR = {
"Ja": ["Yes", "Oui", "Sí", "Sì", "Sim", "Ja", "Tak", "Evet", "Да"],
"Nein": ["No", "Non", "No", "No", "Não", "Nee", "Nie", "Hayır", "Нет"],
"Status": ["Status", "Statut", "Estado", "Stato", "Status", "Status", "Status", "Durum", "Статус"],
"Bestätigt": ["Confirmed", "Confirmé", "Confirmado", "Confermato", "Confirmado", "Bevestigd", "Potwierdzone", "Onaylandı", "Подтверждено"],
"Teilweise": ["Partial", "Partiel", "Parcial", "Parziale", "Parcial", "Gedeeltelijk", "Częściowo", "Kısmi", "Частично"],
"Unbekannt": ["Unknown", "Inconnu", "Desconocido", "Sconosciuto", "Desconhecido", "Onbekend", "Nieznane", "Bilinmiyor", "Неизвестно"],
"Inkompatibel": ["Incompatible", "Incompatible", "Incompatible", "Incompatibile", "Incompatível", "Niet compatibel", "Niekompatybilne", "Uyumsuz", "Несовместимо"],
"Nicht unterstützt": ["Unsupported", "Non pris en charge", "No compatible", "Non supportato", "Não suportado", "Niet ondersteund", "Nieobsługiwane", "Desteklenmiyor", "Не поддерживается"],
"Gleiche Version": ["Same version", "Même version", "Misma versión", "Stessa versione", "Mesma versão", "Zelfde versie", "Ta sama wersja", "Aynı sürüm", "Та же версия"],
"Zielversion auswählen": ["Select target version", "Choisir la version cible", "Seleccionar versión de destino", "Seleziona versione di destinazione", "Selecionar versão de destino", "Doelversie selecteren", "Wybierz wersję docelową", "Hedef sürümü seç", "Выберите целевую версию"],
"Portierung verfügbar (Beta)": ["Transfer available (Beta)", "Transfert disponible (bêta)", "Transferencia disponible (beta)", "Trasferimento disponibile (Beta)", "Transferência disponível (Beta)", "Overdracht beschikbaar (bèta)", "Transfer dostępny (Beta)", "Aktarım kullanılabilir (Beta)", "Перенос доступен (бета)"],
"Portierung abgeschlossen": ["Transfer complete", "Transfert terminé", "Transferencia completada", "Trasferimento completato", "Transferência concluída", "Overdracht voltooid", "Transfer zakończony", "Aktarım tamamlandı", "Перенос завершён"],
"Slots installiert": ["Slots installed", "Emplacements installés", "Ranuras instaladas", "Slot installati", "Slots instalados", "Slots geïnstalleerd", "Zainstalowane sloty", "Yuvalar yüklendi", "Слоты установлены"],
"Mirrors übersprungen": ["Mirrors skipped", "Miroirs ignorés", "Espejos omitidos", "Mirror saltati", "Espelhos ignorados", "Mirrors overgeslagen", "Pominięte kopie", "Yansımalar atlandı", "Зеркала пропущены"],
"Ziel überschrieben": ["Target overwritten", "Cible écrasée", "Destino sobrescrito", "Destinazione sovrascritta", "Destino substituído", "Doel overschreven", "Cel nadpisany", "Hedefin üzerine yazıldı", "Цель перезаписана"],
"Im Spiel bestätigt": ["Confirmed in game", "Confirmé en jeu", "Confirmado en el juego", "Confermato nel gioco", "Confirmado no jogo", "Bevestigd in het spel", "Potwierdzone w grze", "Oyunda onaylandı", "Подтверждено в игре"],
"Snapshot": ["Snapshot", "Instantané", "Instantánea", "Istantanea", "Instantâneo", "Momentopname", "Migawka", "Anlık görüntü", "Снимок"],
"Bitte starte das Zielspiel und prüfe, ob der Spielstand geladen wird. Die Bestätigung wird nie automatisch gesetzt.": ["Start the target game and check whether the save loads. Confirmation is never set automatically.", "Lancez le jeu cible et vérifiez si la sauvegarde se charge. La confirmation n'est jamais automatique.", "Inicia el juego de destino y comprueba si se carga la partida. La confirmación nunca es automática.", "Avvia il gioco di destinazione e verifica se il salvataggio si carica. La conferma non è mai automatica.", "Inicie o jogo de destino e verifique se o save carrega. A confirmação nunca é automática.", "Start het doelspel en controleer of de save laadt. Bevestiging wordt nooit automatisch gezet.", "Uruchom grę docelową i sprawdź, czy zapis się wczytuje. Potwierdzenie nigdy nie jest automatyczne.", "Hedef oyunu başlatıp kaydın yüklenip yüklenmediğini kontrol edin. Onay asla otomatik verilmez.", "Запустите целевую игру и проверьте загрузку сохранения. Подтверждение никогда не ставится автоматически."],
"Gespeichert": ["Saved", "Enregistré", "Guardado", "Salvato", "Guardado", "Opgeslagen", "Zapisano", "Kaydedildi", "Сохранено"],
"Hat nicht funktioniert": ["Did not work", "N'a pas fonctionné", "No funcionó", "Non ha funzionato", "Não funcionou", "Werkt niet", "Nie zadziałało", "Çalışmadı", "Не сработало"],
"Schließen": ["Close", "Fermer", "Cerrar", "Chiudi", "Fechar", "Sluiten", "Zamknij", "Kapat", "Закрыть"],
"Ziel": ["Target", "Cible", "Destino", "Destinazione", "Destino", "Doel", "Cel", "Hedef", "Цель"],
"Kompatibilität": ["Compatibility", "Compatibilité", "Compatibilidad", "Compatibilità", "Compatibilidade", "Compatibiliteit", "Zgodność", "Uyumluluk", "Совместимость"],
"Test": ["Test", "Test", "Prueba", "Test", "Teste", "Test", "Test", "Test", "Тест"],
"Dieses Paar wurde noch nicht im Spiel getestet. Die Portierung kann funktionieren, muss aber nicht.": ["This pair has not been tested in game yet. The transfer may work, but does not have to.", "Cette combinaison n'a pas encore été testée en jeu. Le transfert peut fonctionner, mais ce n'est pas garanti.", "Este par aún no se ha probado en el juego. La transferencia puede funcionar, pero no es seguro.", "Questa coppia non è ancora stata testata nel gioco. Il trasferimento può funzionare, ma non è garantito.", "Este par ainda não foi testado no jogo. A transferência pode funcionar, mas não é garantido.", "Dit paar is nog niet in het spel getest. De overdracht kan werken, maar is niet gegarandeerd.", "Ta para nie została jeszcze przetestowana w grze. Transfer może zadziałać, ale nie musi.", "Bu eşleşme henüz oyunda test edilmedi. Aktarım çalışabilir ancak garanti değildir.", "Эта пара ещё не проверена в игре. Перенос может сработать, но не обязательно."],
"Das Zielspiel läuft gerade und muss zuerst geschlossen werden.": ["The target game is running and must be closed first.", "Le jeu cible est en cours d'exécution et doit d'abord être fermé.", "El juego de destino está en ejecución y debe cerrarse primero.", "Il gioco di destinazione è in esecuzione e deve essere chiuso prima.", "O jogo de destino está em execução e deve ser fechado primeiro.", "Het doelspel draait en moet eerst worden gesloten.", "Gra docelowa jest uruchomiona i trzeba ją najpierw zamknąć.", "Hedef oyun çalışıyor ve önce kapatılmalı.", "Целевая игра запущена, её нужно сначала закрыть."],
"Zielspiel ist installiert.": ["Target game is installed.", "Le jeu cible est installé.", "El juego de destino está instalado.", "Il gioco di destinazione è installato.", "O jogo de destino está instalado.", "Doelspel is geïnstalleerd.", "Gra docelowa jest zainstalowana.", "Hedef oyun yüklü.", "Целевая игра установлена."],
"Zielspiel ist nicht installiert.": ["Target game is not installed.", "Le jeu cible n'est pas installé.", "El juego de destino no está instalado.", "Il gioco di destinazione non è installato.", "O jogo de destino não está instalado.", "Doelspel is niet geïnstalleerd.", "Gra docelowa nie jest zainstalowana.", "Hedef oyun yüklü değil.", "Целевая игра не установлена."],
"Zielspiel nicht in der Spieleliste gefunden.": ["Target game not found in the game list.", "Jeu cible introuvable dans la liste des jeux.", "Juego de destino no encontrado en la lista.", "Gioco di destinazione non trovato nell'elenco.", "Jogo de destino não encontrado na lista.", "Doelspel niet gevonden in de spellijst.", "Nie znaleziono gry docelowej na liście.", "Hedef oyun oyun listesinde bulunamadı.", "Целевая игра не найдена в списке."],
"Für die Zielversion existiert bereits ein Spielstand. Er wird nur mit ausdrücklicher Bestätigung ersetzt; vorher wird ein vollständiger Snapshot angelegt.": ["A save already exists for the target version. It is replaced only with explicit confirmation; a full snapshot is created first.", "Une sauvegarde existe déjà pour la version cible. Elle n'est remplacée qu'avec une confirmation explicite ; un instantané complet est créé avant.", "Ya existe una partida para la versión de destino. Solo se reemplaza con confirmación explícita; antes se crea una instantánea completa.", "Esiste già un salvataggio per la versione di destinazione. Viene sostituito solo con conferma esplicita; prima viene creata un'istantanea completa.", "Já existe um save para a versão de destino. Só é substituído com confirmação explícita; antes é criado um instantâneo completo.", "Er bestaat al een save voor de doelversie. Die wordt alleen na uitdrukkelijke bevestiging vervangen; vooraf wordt een volledige momentopname gemaakt.", "Dla wersji docelowej istnieje już zapis. Zostanie zastąpiony tylko po wyraźnym potwierdzeniu; wcześniej powstanie pełna migawka.", "Hedef sürüm için zaten bir kayıt var. Yalnızca açık onayla değiştirilir; önce tam bir anlık görüntü oluşturulur.", "Для целевой версии уже есть сохранение. Оно заменяется только после явного подтверждения; сначала создаётся полный снимок."],
"Vorhandenen Spielstand überschreiben": ["Overwrite existing save", "Écraser la sauvegarde existante", "Sobrescribir partida existente", "Sovrascrivi salvataggio esistente", "Substituir save existente", "Bestaande save overschrijven", "Nadpisz istniejący zapis", "Mevcut kaydın üzerine yaz", "Перезаписать существующее сохранение"],
"Die Quellsicherung bleibt unverändert. Der Installationsstatus ist zunächst „technisch installiert, nicht bestätigt“.": ["The source backup stays unchanged. Installation status starts as technically installed, unconfirmed.", "La sauvegarde source reste inchangée. L'état initial est techniquement installé, non confirmé.", "La copia de origen no se modifica. El estado inicial es instalado técnicamente, sin confirmar.", "Il backup di origine resta invariato. Lo stato iniziale è installato tecnicamente, non confermato.", "O backup de origem permanece inalterado. O estado inicial é instalado tecnicamente, não confirmado.", "De bronback-up blijft ongewijzigd. De status start als technisch geïnstalleerd, niet bevestigd.", "Kopia źródłowa pozostaje bez zmian. Status początkowy: zainstalowane technicznie, niepotwierdzone.", "Kaynak yedek değişmez. Durum başlangıçta teknik olarak yüklendi, onaylanmadı.", "Исходная копия не изменяется. Статус изначально: технически установлено, не подтверждено."],
"Portieren": ["Transfer", "Transférer", "Transferir", "Trasferisci", "Transferir", "Overdragen", "Przenieś", "Aktar", "Перенести"],
"Andere Version wählen": ["Choose another version", "Choisir une autre version", "Elegir otra versión", "Scegli un'altra versione", "Escolher outra versão", "Andere versie kiezen", "Wybierz inną wersję", "Başka sürüm seç", "Выбрать другую версию"],
"Keine andere PS5-Variante dieses Spiels in der Datenbank gefunden.": ["No other PS5 variant of this game found in the database.", "Aucune autre variante PS5 de ce jeu trouvée dans la base de données.", "No se encontró otra variante PS5 de este juego en la base de datos.", "Nessun'altra variante PS5 di questo gioco trovata nel database.", "Nenhuma outra variante PS5 deste jogo encontrada no banco de dados.", "Geen andere PS5-variant van dit spel gevonden in de database.", "Nie znaleziono innej wersji PS5 tej gry w bazie danych.", "Bu oyunun başka bir PS5 varyantı veritabanında bulunamadı.", "Другой вариант PS5 этой игры не найден в базе данных."],
"Varianten und Kompatibilität werden geladen …": ["Loading variants and compatibility …", "Chargement des variantes et de la compatibilité …", "Cargando variantes y compatibilidad …", "Caricamento varianti e compatibilità …", "Carregando variantes e compatibilidade …", "Varianten en compatibiliteit laden …", "Ładowanie wariantów i zgodności …", "Varyantlar ve uyumluluk yükleniyor …", "Загрузка вариантов и совместимости …"],
"Save in andere Version portieren": ["Transfer save to another version", "Transférer la sauvegarde vers une autre version", "Transferir partida a otra versión", "Trasferisci salvataggio in un'altra versione", "Transferir save para outra versão", "Save naar andere versie overdragen", "Przenieś zapis do innej wersji", "Kaydı başka sürüme aktar", "Перенести сохранение в другую версию"],
"Portierung zurückrollen?": ["Roll back transfer?", "Annuler le transfert ?", "¿Revertir transferencia?", "Annullare il trasferimento?", "Reverter transferência?", "Overdracht terugdraaien?", "Cofnąć transfer?", "Aktarım geri alınsın mı?", "Отменить перенос?"],
"Der Zielspielstand wird auf den Snapshot vor der Portierung zurückgesetzt (Rows und Dateien). Der Snapshot bleibt erhalten.": ["The target save is restored to the snapshot created before the transfer (rows and files). The snapshot is kept.", "La sauvegarde cible est restaurée depuis l'instantané créé avant le transfert (lignes et fichiers). L'instantané est conservé.", "La partida de destino se restaura desde la instantánea creada antes de la transferencia (filas y archivos). La instantánea se conserva.", "Il salvataggio di destinazione viene ripristinato dall'istantanea creata prima del trasferimento (righe e file). L'istantanea viene mantenuta.", "O save de destino é restaurado a partir do instantâneo criado antes da transferência (linhas e arquivos). O instantâneo é mantido.", "De doelsave wordt hersteld vanuit de momentopname van vóór de overdracht (rijen en bestanden). De momentopname blijft bewaard.", "Zapis docelowy zostaje przywrócony z migawki sprzed transferu (wiersze i pliki). Migawka zostaje zachowana.", "Hedef kayıt aktarımdan önce alınan anlık görüntüden geri yüklenir (satırlar ve dosyalar). Anlık görüntü korunur.", "Целевое сохранение восстанавливается из снимка до переноса (строки и файлы). Снимок сохраняется."],
"Rollback ausführen": ["Run rollback", "Exécuter le retour arrière", "Ejecutar reversión", "Esegui ripristino", "Executar reversão", "Rollback uitvoeren", "Wykonaj przywracanie", "Geri almayı çalıştır", "Выполнить откат"],
"Bitte kurz warten, ein Vorgang läuft": ["Please wait, an operation is running", "Veuillez patienter, une opération est en cours", "Espera, hay una operación en curso", "Attendi, un'operazione è in corso", "Aguarde, há uma operação em andamento", "Even geduld, een bewerking loopt", "Poczekaj, trwa operacja", "Lütfen bekleyin, bir işlem sürüyor", "Подождите, операция выполняется"],
"Sicherungsdienst nicht erreichbar": ["Backup service unreachable", "Service de sauvegarde injoignable", "Servicio de copias no disponible", "Servizio di backup non raggiungibile", "Serviço de backup inacessível", "Back-upservice niet bereikbaar", "Usługa kopii niedostępna", "Yedekleme hizmetine ulaşılamıyor", "Служба резервного копирования недоступна"],
"Bitte warten …": ["Please wait …", "Veuillez patienter …", "Espera …", "Attendi …", "Aguarde …", "Even geduld …", "Poczekaj …", "Lütfen bekleyin …", "Подождите …"],
"Datenbank aktualisiert": ["Database updated", "Base de données mise à jour", "Base de datos actualizada", "Database aggiornato", "Banco de dados atualizado", "Database bijgewerkt", "Baza danych zaktualizowana", "Veritabanı güncellendi", "База данных обновлена"],
"Nur PS5-Sicherungen können portiert werden.": ["Only PS5 backups can be transferred.", "Seules les sauvegardes PS5 peuvent être transférées.", "Solo se pueden transferir copias de PS5.", "È possibile trasferire solo backup PS5.", "Apenas backups de PS5 podem ser transferidos.", "Alleen PS5-back-ups kunnen worden overgedragen.", "Można przenieść tylko kopie PS5.", "Yalnızca PS5 yedekleri aktarılabilir.", "Переносить можно только резервные копии PS5."],
"Native Portierung wird vom Backend nicht unterstützt.": ["Native transfer is not supported by the backend.", "Le transfert natif n'est pas pris en charge par le backend.", "El backend no admite la transferencia nativa.", "Il trasferimento nativo non è supportato dal backend.", "O backend não suporta transferência nativa.", "Native overdracht wordt niet ondersteund door de backend.", "Backend nie obsługuje natywnego transferu.", "Arka uç yerel aktarımı desteklemiyor.", "Сервер не поддерживает нативный перенос."],
"Portierung läuft …": ["Transfer running …", "Transfert en cours …", "Transferencia en curso …", "Trasferimento in corso …", "Transferência em andamento …", "Overdracht bezig …", "Transfer trwa …", "Aktarım sürüyor …", "Перенос выполняется …"],
"Portierung abgeschlossen – bitte im Spiel prüfen.": ["Transfer complete – please verify in game.", "Transfert terminé – vérifiez dans le jeu.", "Transferencia completada – compruébalo en el juego.", "Trasferimento completato – verifica nel gioco.", "Transferência concluída – verifique no jogo.", "Overdracht voltooid – controleer in het spel.", "Transfer zakończony – sprawdź w grze.", "Aktarım tamamlandı – lütfen oyunda kontrol edin.", "Перенос завершён – проверьте в игре."],
"Im Spiel bestätigt.": ["Confirmed in game.", "Confirmé en jeu.", "Confirmado en el juego.", "Confermato nel gioco.", "Confirmado no jogo.", "Bevestigd in het spel.", "Potwierdzono w grze.", "Oyunda onaylandı.", "Подтверждено в игре."],
"Als nicht kompatibel gespeichert.": ["Stored as incompatible.", "Enregistré comme incompatible.", "Guardado como incompatible.", "Salvato come incompatibile.", "Salvo como incompatível.", "Opgeslagen als niet compatibel.", "Zapisano jako niekompatybilne.", "Uyumsuz olarak kaydedildi.", "Сохранено как несовместимое."],
"Rollback läuft …": ["Rollback running …", "Retour arrière en cours …", "Reversión en curso …", "Ripristino in corso …", "Reversão em andamento …", "Rollback bezig …", "Przywracanie trwa …", "Geri alma sürüyor …", "Откат выполняется …"],
"Portierung zurückgerollt.": ["Transfer rolled back.", "Transfert annulé.", "Transferencia revertida.", "Trasferimento annullato.", "Transferência revertida.", "Overdracht teruggedraaid.", "Transfer cofnięty.", "Aktarım geri alındı.", "Перенос отменён."],
"Spieledatenbank nicht verfügbar.": ["Game database not available.", "Base de données de jeux indisponible.", "Base de datos de juegos no disponible.", "Database giochi non disponibile.", "Banco de dados de jogos indisponível.", "Speldatabase niet beschikbaar.", "Baza gier niedostępna.", "Oyun veritabanı kullanılamıyor.", "База данных игр недоступна."],
"Spiele-Datenbank": ["Game database", "Base de données des jeux", "Base de datos de juegos", "Database giochi", "Banco de dados de jogos", "Speldatabase", "Baza gier", "Oyun veritabanı", "База данных игр"],
"Aktualisieren": ["Refresh", "Actualiser", "Actualizar", "Aggiorna", "Atualizar", "Vernieuwen", "Odśwież", "Yenile", "Обновить"],
"Datenbank wird geladen …": ["Loading database …", "Chargement de la base de données …", "Cargando base de datos …", "Caricamento database …", "Carregando banco de dados …", "Database laden …", "Ładowanie bazy danych …", "Veritabanı yükleniyor …", "Загрузка базы данных …"],
"Verfügbar": ["Available", "Disponible", "Disponible", "Disponibile", "Disponível", "Beschikbaar", "Dostępna", "Kullanılabilir", "Доступно"],
"Nicht verfügbar": ["Unavailable", "Indisponible", "No disponible", "Non disponibile", "Indisponível", "Niet beschikbaar", "Niedostępna", "Kullanılamıyor", "Недоступно"],
"Version": ["Version", "Version", "Versión", "Versione", "Versão", "Versie", "Wersja", "Sürüm", "Версия"],
"Schema": ["Schema", "Schéma", "Esquema", "Schema", "Esquema", "Schema", "Schemat", "Şema", "Схема"],
"Erstellt": ["Created", "Créé", "Creado", "Creato", "Criado", "Gemaakt", "Utworzono", "Oluşturuldu", "Создано"],
"Quelle": ["Source", "Source", "Fuente", "Origine", "Fonte", "Bron", "Źródło", "Kaynak", "Источник"],
"Größe": ["Size", "Taille", "Tamaño", "Dimensione", "Tamanho", "Grootte", "Rozmiar", "Boyut", "Размер"],
"Spiele": ["Games", "Jeux", "Juegos", "Giochi", "Jogos", "Spellen", "Gry", "Oyunlar", "Игры"],
"Releases": ["Releases", "Versions", "Lanzamientos", "Versioni", "Lançamentos", "Uitgaven", "Wydania", "Sürümler", "Релизы"],
"Titel": ["Titles", "Titres", "Títulos", "Titoli", "Títulos", "Titels", "Tytuły", "Başlıklar", "Названия"],
"Cover-Cache": ["Cover cache", "Cache de couvertures", "Caché de carátulas", "Cache copertine", "Cache de capas", "Covercache", "Pamięć podręczna okładek", "Kapak önbelleği", "Кэш обложек"],
"Dateien": ["files", "fichiers", "archivos", "file", "arquivos", "bestanden", "pliki", "dosya", "файлы"],
"Datenbank neu laden": ["Reload database", "Recharger la base de données", "Recargar base de datos", "Ricarica database", "Recarregar banco de dados", "Database herladen", "Załaduj bazę ponownie", "Veritabanını yeniden yükle", "Перезагрузить базу данных"],
"Cover-Cache leeren": ["Clear cover cache", "Vider le cache des couvertures", "Vaciar caché de carátulas", "Svuota cache copertine", "Limpar cache de capas", "Covercache legen", "Wyczyść pamięć okładek", "Kapak önbelleğini temizle", "Очистить кэш обложек"],
"Re-Region": ["Re-Region", "Re-Region", "Re-Región", "Re-Region", "Re-Região", "Re-Region", "Re-Region", "Re-Region", "Re-Region"],
"Installierte Region: {0}": ["Installed region: {0}", "Région installée : {0}", "Región instalada: {0}", "Regione installata: {0}", "Região instalada: {0}", "Geïnstalleerde regio: {0}", "Zainstalowany region: {0}", "Yüklü bölge: {0}", "Установленный регион: {0}"],
"Abweichende Spielstände: {0}": ["Different saves: {0}", "Sauvegardes différentes : {0}", "Partidas diferentes: {0}", "Salvataggi diversi: {0}", "Saves diferentes: {0}", "Afwijkende saves: {0}", "Różne zapisy: {0}", "Farklı kayıtlar: {0}", "Отличающиеся сохранения: {0}"],
"Prüfung fehlgeschlagen": ["Check failed", "Vérification échouée", "Comprobación fallida", "Verifica fallita", "Verificação falhou", "Controle mislukt", "Sprawdzanie nie powiodło się", "Kontrol başarısız", "Проверка не удалась"],
"Zeitüberschreitung bei der Kompatibilitätsprüfung": ["Timeout during compatibility check", "Délai dépassé lors de la vérification de compatibilité", "Tiempo de espera agotado en la comprobación de compatibilidad", "Timeout durante il controllo di compatibilità", "Tempo esgotado na verificação de compatibilidade", "Time-out bij compatibiliteitscontrole", "Przekroczono limit czasu sprawdzania zgodności", "Uyumluluk kontrolünde zaman aşımı", "Тайм-аут при проверке совместимости"],
"Detailansicht konnte nicht geladen werden.": ["Detail view could not be loaded.", "Impossible de charger la vue détaillée.", "No se pudo cargar la vista de detalles.", "Impossibile caricare la vista dettagli.", "Não foi possível carregar a visualização de detalhes.", "Detailweergave kon niet worden geladen.", "Nie udało się załadować widoku szczegółów.", "Ayrıntı görünümü yüklenemedi.", "Не удалось загрузить подробный вид."],
"Spielstand löschen": ["Delete save", "Supprimer la sauvegarde", "Eliminar partida", "Elimina salvataggio", "Excluir save", "Save verwijderen", "Usuń zapis", "Kaydı sil", "Удалить сохранение"],
"Spielstand löschen?": ["Delete save?", "Supprimer la sauvegarde ?", "¿Eliminar partida?", "Eliminare il salvataggio?", "Excluir save?", "Save verwijderen?", "Usunąć zapis?", "Kayıt silinsin mi?", "Удалить сохранение?"],
"Der aktuelle Spielstand wird dauerhaft von der Konsole gelöscht. Vorher wird ein vollständiger Sicherungs-Snapshot angelegt.": ["The current save is permanently deleted from the console. A full safety snapshot is created first.", "La sauvegarde actuelle est supprimée définitivement de la console. Un instantané de sécurité complet est créé au préalable.", "La partida actual se elimina permanentemente de la consola. Antes se crea una instantánea de seguridad completa.", "Il salvataggio attuale viene eliminato definitivamente dalla console. Prima viene creata un'istantanea di sicurezza completa.", "O save atual é excluído permanentemente do console. Antes é criado um instantâneo de segurança completo.", "De huidige save wordt permanent van de console verwijderd. Vooraf wordt een volledige veiligheidsmomentopname gemaakt.", "Bieżący zapis zostanie trwale usunięty z konsoli. Wcześniej tworzona jest pełna migawka bezpieczeństwa.", "Mevcut kayıt konsoldan kalıcı olarak silinir. Önce tam bir güvenlik anlık görüntüsü oluşturulur.", "Текущее сохранение безвозвратно удаляется с консоли. Сначала создаётся полный защитный снимок."],
"Löschen läuft …": ["Deleting …", "Suppression …", "Eliminando …", "Eliminazione …", "Excluindo …", "Verwijderen …", "Usuwanie …", "Siliniyor …", "Удаление …"],
"Spielstand gelöscht": ["Save deleted", "Sauvegarde supprimée", "Partida eliminada", "Salvataggio eliminato", "Save excluído", "Save verwijderd", "Zapis usunięty", "Kayıt silindi", "Сохранение удалено"],
"Löschen fehlgeschlagen": ["Delete failed", "Échec de la suppression", "Error al eliminar", "Eliminazione fallita", "Falha ao excluir", "Verwijderen mislukt", "Usuwanie nie powiodło się", "Silme başarısız", "Ошибка удаления"],
"Endgültig löschen": ["Delete permanently", "Supprimer définitivement", "Eliminar definitivamente", "Elimina definitivamente", "Excluir definitivamente", "Permanent verwijderen", "Usuń trwale", "Kalıcı olarak sil", "Удалить навсегда"],
"Kein Spielstand vorhanden.": ["No save present.", "Aucune sauvegarde présente.", "No hay partida.", "Nessun salvataggio presente.", "Nenhum save presente.", "Geen save aanwezig.", "Brak zapisu.", "Kayıt yok.", "Сохранение отсутствует."],
"Alle Profile": ["All profiles", "Tous les profils", "Todos los perfiles", "Tutti i profili", "Todos os perfis", "Alle profielen", "Wszystkie profile", "Tüm profiller", "Все профили"],
"Profile": ["Profiles", "Profils", "Perfiles", "Profili", "Perfis", "Profielen", "Profile", "Profiller", "Профили"],
"Protokolle werden geladen …": ["Loading logs …", "Chargement des journaux …", "Cargando registros …", "Caricamento log …", "Carregando logs …", "Logbestanden laden …", "Ładowanie dziennika …", "Günlükler yükleniyor …", "Загрузка журналов …"],
"Slot {0}/{1}": ["Slot {0}/{1}", "Emplacement {0}/{1}", "Ranura {0}/{1}", "Slot {0}/{1}", "Slot {0}/{1}", "Slot {0}/{1}", "Slot {0}/{1}", "Yuva {0}/{1}", "Слот {0}/{1}"],
"Vorbereitung": ["Preparation", "Préparation", "Preparación", "Preparazione", "Preparação", "Voorbereiding", "Przygotowanie", "Hazırlık", "Подготовка"],
"Sicherung wird entpackt": ["Extracting backup", "Extraction de la sauvegarde", "Extrayendo copia", "Estrazione del backup", "Extraindo backup", "Back-up uitpakken", "Rozpakowywanie kopii", "Yedek açılıyor", "Распаковка копии"],
"Spielstände werden angepasst": ["Patching saves", "Mise à jour des sauvegardes", "Aplicando cambios a las partidas", "Applicazione modifiche ai salvataggi", "Aplicando alterações aos saves", "Saves aanpassen", "Modyfikowanie zapisów", "Kayıtlar düzenleniyor", "Изменение сохранений"],
"Sicherung wird erstellt": ["Creating snapshot", "Création de l'instantané", "Creando instantánea", "Creazione istantanea", "Criando instantâneo", "Momentopname maken", "Tworzenie migawki", "Anlık görüntü oluşturuluyor", "Создание снимка"],
"Spielstände werden installiert": ["Installing saves", "Installation des sauvegardes", "Instalando partidas", "Installazione salvataggi", "Instalando saves", "Saves installeren", "Instalowanie zapisów", "Kayıtlar yükleniyor", "Установка сохранений"],
"Abschluss": ["Finalizing", "Finalisation", "Finalizando", "Finalizzazione", "Finalizando", "Afronden", "Finalizacja", "Tamamlanıyor", "Завершение"],
"Fertig": ["Done", "Terminé", "Hecho", "Fatto", "Concluído", "Klaar", "Gotowe", "Tamamlandı", "Готово"],
"Fehler": ["Error", "Erreur", "Error", "Errore", "Erro", "Fout", "Błąd", "Hata", "Ошибка"],
"Keine Spielstände mit abweichender Title-ID gefunden.": ["No saves with a different Title ID found.", "Aucune sauvegarde avec un autre Title ID trouvée.", "No se encontraron partidas con otro Title ID.", "Nessun salvataggio con un altro Title ID trovato.", "Nenhum save com outro Title ID encontrado.", "Geen saves met een andere Title ID gevonden.", "Nie znaleziono zapisów z innym Title ID.", "Farklı Title ID'ye sahip kayıt bulunamadı.", "Сохранения с другим Title ID не найдены."],
"Zielregion": ["Target region", "Région cible", "Región de destino", "Regione di destinazione", "Região de destino", "Doelregio", "Region docelowy", "Hedef bölge", "Целевой регион"],
"Herkunftsregion": ["Source region", "Région d'origine", "Región de origen", "Regione di origine", "Região de origem", "Bronregio", "Region źródłowy", "Kaynak bölge", "Исходный регион"],
"Title-ID": ["Title ID", "ID de titre", "ID de título", "Title ID", "ID do título", "Title-ID", "Title ID", "Başlık kimliği", "Title ID"],
"Datum und Uhrzeit": ["Date and time", "Date et heure", "Fecha y hora", "Data e ora", "Data e hora", "Datum en tijd", "Data i godzina", "Tarih ve saat", "Дата и время"],
"Speichergröße": ["Save size", "Taille de la sauvegarde", "Tamaño de partida", "Dimensione salvataggio", "Tamanho do save", "Savegrootte", "Rozmiar zapisu", "Kayıt boyutu", "Размер сохранения"],
"Kompatibilitätsstatus": ["Compatibility status", "Statut de compatibilité", "Estado de compatibilidad", "Stato di compatibilità", "Status de compatibilidade", "Compatibiliteitsstatus", "Status zgodności", "Uyumluluk durumu", "Статус совместимости"],
"Wird geprüft …": ["Checking …", "Vérification …", "Comprobando …", "Verifica …", "Verificando …", "Controleren …", "Sprawdzanie …", "Kontrol ediliyor …", "Проверка …"],
"Nicht im Spiel getestet": ["Not tested in game", "Non testé en jeu", "No probado en el juego", "Non testato nel gioco", "Não testado no jogo", "Niet in het spel getest", "Nietestowane w grze", "Oyunda test edilmedi", "Не проверено в игре"],
"Keine Sicherung vorhanden – bitte zuerst eine Sicherung dieses Spielstands erstellen.": ["No backup available – please create a backup of this save first.", "Aucune sauvegarde disponible – créez d'abord une sauvegarde de cette sauvegarde de jeu.", "No hay copia disponible: crea primero una copia de esta partida.", "Nessun backup disponibile – crea prima un backup di questo salvataggio.", "Nenhum backup disponível – crie primeiro um backup deste save.", "Geen back-up beschikbaar – maak eerst een back-up van deze save.", "Brak kopii – najpierw utwórz kopię tego zapisu.", "Yedek yok – lütfen önce bu kaydın yedeğini oluşturun.", "Нет резервной копии – сначала создайте копию этого сохранения."],
"Nicht unterstützte Konvertierung": ["Unsupported conversion", "Conversion non prise en charge", "Conversión no compatible", "Conversione non supportata", "Conversão não suportada", "Niet-ondersteunde conversie", "Nieobsługiwana konwersja", "Desteklenmeyen dönüştürme", "Неподдерживаемое преобразование"],
"Zurück zur Liste": ["Back to list", "Retour à la liste", "Volver a la lista", "Torna all'elenco", "Voltar à lista", "Terug naar lijst", "Powrót do listy", "Listeye dön", "Назад к списку"],
"Spielstände mit anderer Title-ID": ["Saves with a different Title ID", "Sauvegardes avec un autre Title ID", "Partidas con otro Title ID", "Salvataggi con un altro Title ID", "Saves com outro Title ID", "Saves met een andere Title ID", "Zapisy z innym Title ID", "Farklı Title ID'ye sahip kayıtlar", "Сохранения с другим Title ID"],
"Letzte Portierung": ["Last transfer", "Dernier transfert", "Última transferencia", "Ultimo trasferimento", "Última transferência", "Laatste overdracht", "Ostatni transfer", "Son aktarım", "Последний перенос"],
"Portierung zurückrollen": ["Roll back transfer", "Annuler le transfert", "Revertir transferencia", "Annulla trasferimento", "Reverter transferência", "Overdracht terugdraaien", "Cofnij transfer", "Aktarımı geri al", "Отменить перенос"],
"Für das Ziel existiert bereits ein Spielstand. Bitte Überschreiben bestätigen.": ["A save already exists for the target. Please confirm overwrite.", "Une sauvegarde existe déjà pour la cible. Veuillez confirmer l'écrasement.", "Ya existe una partida en el destino. Confirma la sobrescritura.", "Esiste già un salvataggio per la destinazione. Conferma la sovrascrittura.", "Já existe um save no destino. Confirme a substituição.", "Er bestaat al een save voor het doel. Bevestig overschrijven.", "W miejscu docelowym istnieje już zapis. Potwierdź nadpisanie.", "Hedefte zaten bir kayıt var. Lütfen üzerine yazmayı onaylayın.", "В цели уже есть сохранение. Подтвердите перезапись."],
"Dieses Spielpaar ist als inkompatibel markiert und blockiert.": ["This game pair is marked incompatible and blocked.", "Cette paire de jeux est marquée incompatible et bloquée.", "Este par de juegos está marcado como incompatible y bloqueado.", "Questa coppia di giochi è segnata come incompatibile e bloccata.", "Este par de jogos está marcado como incompatível e bloqueado.", "Dit spellenpaar is als niet compatibel gemarkeerd en geblokkeerd.", "Ta para gier jest oznaczona jako niekompatybilna i zablokowana.", "Bu oyun çifti uyumsuz olarak işaretlendi ve engellendi.", "Эта пара игр помечена как несовместимая и заблокирована."],
"Dieses Spielpaar ist für die Portierung nicht geeignet.": ["This game pair is not suitable for transfer.", "Cette paire de jeux n'est pas adaptée au transfert.", "Este par de juegos no es apto para transferencia.", "Questa coppia di giochi non è adatta al trasferimento.", "Este par de jogos não é adequado para transferência.", "Dit spellenpaar is niet geschikt voor overdracht.", "Ta para gier nie nadaje się do transferu.", "Bu oyun çifti aktarım için uygun değil.", "Эта пара игр не подходит для переноса."],
"Native Speicherdienste sind nicht verfügbar.": ["Native save services are unavailable.", "Les services de sauvegarde natifs sont indisponibles.", "Los servicios de guardado nativos no están disponibles.", "I servizi di salvataggio nativi non sono disponibili.", "Os serviços de save nativos não estão disponíveis.", "Native save-diensten zijn niet beschikbaar.", "Natywne usługi zapisu są niedostępne.", "Yerel kayıt hizmetleri kullanılamıyor.", "Нативные службы сохранения недоступны."],
"Abweichend: {0}": ["Different: {0}", "Différent : {0}", "Diferente: {0}", "Diverso: {0}", "Diferente: {0}", "Afwijkend: {0}", "Różny: {0}", "Farklı: {0}", "Отличается: {0}"],
"Aktuelle Version": ["Current version", "Version actuelle", "Versión actual", "Versione attuale", "Versão atual", "Huidige versie", "Bieżąca wersja", "Mevcut sürüm", "Текущая версия"],
"Alle Sicherungen endgültig löschen": ["Delete all backups permanently", "Supprimer définitivement toutes les sauvegardes", "Eliminar definitivamente todas las copias", "Elimina definitivamente tutti i backup", "Excluir definitivamente todos os backups", "Alle back-ups definitief verwijderen", "Trwale usuń wszystkie kopie", "Tüm yedekleri kalıcı olarak sil", "Удалить все резервные копии навсегда"],
"Alle Sicherungen gelöscht": ["All backups deleted", "Toutes les sauvegardes supprimées", "Todas las copias eliminadas", "Tutti i backup eliminati", "Todos os backups excluídos", "Alle back-ups verwijderd", "Wszystkie kopie usunięte", "Tüm yedekler silindi", "Все резервные копии удалены"],
"Alle Sicherungen löschen": ["Delete all backups", "Supprimer toutes les sauvegardes", "Eliminar todas las copias", "Elimina tutti i backup", "Excluir todos os backups", "Alle back-ups verwijderen", "Usuń wszystkie kopie", "Tüm yedekleri sil", "Удалить все резервные копии"],
"Alle Sicherungen löschen?": ["Delete all backups?", "Supprimer toutes les sauvegardes ?", "¿Eliminar todas las copias?", "Eliminare tutti i backup?", "Excluir todos os backups?", "Alle back-ups verwijderen?", "Usunąć wszystkie kopie?", "Tüm yedekler silinsin mi?", "Удалить все резервные копии?"],
"Alle Spielstände": ["All saves", "Toutes les sauvegardes de jeu", "Todas las partidas", "Tutti i salvataggi", "Todos os saves", "Alle saves", "Wszystkie zapisy", "Tüm kayıtlar", "Все сохранения"],
"Alle Spielstände ({0})": ["All saves ({0})", "Toutes les sauvegardes ({0})", "Todas las partidas ({0})", "Tutti i salvataggi ({0})", "Todos os saves ({0})", "Alle saves ({0})", "Wszystkie zapisy ({0})", "Tüm kayıtlar ({0})", "Все сохранения ({0})"],
"Belegt": ["Used", "Utilisé", "Usado", "Usato", "Usado", "Gebruikt", "Zajęte", "Kullanılan", "Занято"],
"Das Update wird heruntergeladen, überprüft und anschließend installiert. SaveGuard startet danach neu.": ["The update is downloaded, verified and then installed. SaveGuard restarts afterwards.", "La mise à jour est téléchargée, vérifiée puis installée. SaveGuard redémarre ensuite.", "La actualización se descarga, se verifica y se instala. SaveGuard se reinicia después.", "L'aggiornamento viene scaricato, verificato e installato. SaveGuard si riavvia dopo.", "A atualização é baixada, verificada e instalada. O SaveGuard reinicia depois.", "De update wordt gedownload, gecontroleerd en geïnstalleerd. SaveGuard start daarna opnieuw.", "Aktualizacja zostanie pobrana, zweryfikowana i zainstalowana. SaveGuard uruchomi się ponownie.", "Güncelleme indirilir, doğrulanır ve kurulur. SaveGuard ardından yeniden başlar.", "Обновление загружается, проверяется и устанавливается. Затем SaveGuard перезапускается."],
"Dateigröße nicht verfügbar": ["File size not available", "Taille du fichier indisponible", "Tamaño de archivo no disponible", "Dimensione file non disponibile", "Tamanho do arquivo indisponível", "Bestandsgrootte niet beschikbaar", "Rozmiar pliku niedostępny", "Dosya boyutu kullanılamıyor", "Размер файла недоступен"],
"Details": ["Details", "Détails", "Detalles", "Dettagli", "Detalhes", "Details", "Szczegóły", "Ayrıntılar", "Подробности"],
"Frei": ["Free", "Libre", "Libre", "Libero", "Livre", "Vrij", "Wolne", "Boş", "Свободно"],
"Gelöscht: {0} Sicherungen, {1} freigegeben": ["Deleted: {0} backups, {1} freed", "Supprimées : {0} sauvegardes, {1} libérés", "Eliminadas: {0} copias, {1} liberados", "Eliminati: {0} backup, {1} liberati", "Excluídos: {0} backups, {1} liberados", "Verwijderd: {0} back-ups, {1} vrijgemaakt", "Usunięto: {0} kopii, zwolniono {1}", "Silindi: {0} yedek, {1} boşaltıldı", "Удалено: {0} копий, освобождено {1}"],
"Größe der heruntergeladenen Datei stimmt nicht": ["Downloaded file size does not match", "La taille du fichier téléchargé ne correspond pas", "El tamaño del archivo descargado no coincide", "La dimensione del file scaricato non corrisponde", "O tamanho do arquivo baixado não corresponde", "Grootte van gedownload bestand klopt niet", "Rozmiar pobranego pliku nie zgadza się", "İndirilen dosya boyutu eşleşmiyor", "Размер загруженного файла не совпадает"],
"Installationspfad nicht gefunden": ["Installation path not found", "Chemin d'installation introuvable", "Ruta de instalación no encontrada", "Percorso di installazione non trovato", "Caminho de instalação não encontrado", "Installatiepad niet gevonden", "Nie znaleziono ścieżki instalacji", "Kurulum yolu bulunamadı", "Путь установки не найден"],
"Installiert: {0}": ["Installed: {0}", "Installé : {0}", "Instalado: {0}", "Installato: {0}", "Instalado: {0}", "Geïnstalleerd: {0}", "Zainstalowano: {0}", "Yüklü: {0}", "Установлено: {0}"],
"Installierte Spiele": ["Installed games", "Jeux installés", "Juegos instalados", "Giochi installati", "Jogos instalados", "Geïnstalleerde spellen", "Zainstalowane gry", "Yüklü oyunlar", "Установленные игры"],
"Jetzt aktualisieren": ["Update now", "Mettre à jour", "Actualizar ahora", "Aggiorna ora", "Atualizar agora", "Nu bijwerken", "Zaktualizuj teraz", "Şimdi güncelle", "Обновить сейчас"],
"Jetzt installieren": ["Install now", "Installer maintenant", "Instalar ahora", "Installa ora", "Instalar agora", "Nu installeren", "Zainstaluj teraz", "Şimdi kur", "Установить сейчас"],
"Kein Update verfügbar.": ["No update available.", "Aucune mise à jour disponible.", "No hay actualización disponible.", "Nessun aggiornamento disponibile.", "Nenhuma atualização disponível.", "Geen update beschikbaar.", "Brak dostępnej aktualizacji.", "Kullanılabilir güncelleme yok.", "Обновление недоступно."],
"Keine installierten Spiele mit Spielstand.": ["No installed games with a save.", "Aucun jeu installé avec sauvegarde.", "No hay juegos instalados con partida.", "Nessun gioco installato con salvataggio.", "Nenhum jogo instalado com save.", "Geen geïnstalleerde spellen met save.", "Brak zainstalowanych gier z zapisem.", "Kayıtlı yüklü oyun yok.", "Нет установленных игр с сохранением."],
"Keine nicht installierten Spiele mit Spielstand.": ["No non-installed games with a save.", "Aucun jeu non installé avec sauvegarde.", "No hay juegos no instalados con partida.", "Nessun gioco non installato con salvataggio.", "Nenhum jogo não instalado com save.", "Geen niet-geïnstalleerde spellen met save.", "Brak niezainstalowanych gier z zapisem.", "Kayıtlı yüklü olmayan oyun yok.", "Нет неустановленных игр с сохранением."],
"Letzte Update-Prüfung": ["Last update check", "Dernière recherche de mise à jour", "Última comprobación de actualización", "Ultimo controllo aggiornamenti", "Última verificação de atualização", "Laatste updatecontrole", "Ostatnie sprawdzenie aktualizacji", "Son güncelleme denetimi", "Последняя проверка обновлений"],
"Löschen mit Hinweisen": ["Deletion with notes", "Suppression avec remarques", "Eliminación con avisos", "Eliminazione con avvisi", "Exclusão com avisos", "Verwijderen met opmerkingen", "Usuwanie z uwagami", "Notlarla silme", "Удаление с примечаниями"],
"Möchtest du wirklich alle mit SaveGuard erstellten Sicherungen löschen? Dieser Vorgang kann nicht rückgängig gemacht werden. Deine originalen Spielstände bleiben erhalten.": ["Do you really want to delete all backups created with SaveGuard? This cannot be undone. Your original saves are kept.", "Voulez-vous vraiment supprimer toutes les sauvegardes créées avec SaveGuard ? Cette action est irréversible. Vos sauvegardes de jeu d'origine sont conservées.", "¿Seguro que quieres eliminar todas las copias creadas con SaveGuard? Esta acción no se puede deshacer. Tus partidas originales se conservan.", "Vuoi davvero eliminare tutti i backup creati con SaveGuard? L'operazione non è reversibile. I salvataggi originali restano intatti.", "Tem certeza de que deseja excluir todos os backups criados pelo SaveGuard? Isso não pode ser desfeito. Seus saves originais são mantidos.", "Wil je echt alle back-ups verwijderen die met SaveGuard zijn gemaakt? Dit kan niet ongedaan worden gemaakt. Je originele saves blijven behouden.", "Czy na pewno chcesz usunąć wszystkie kopie utworzone przez SaveGuard? Tej operacji nie można cofnąć. Twoje oryginalne zapisy pozostaną nienaruszone.", "SaveGuard ile oluşturulan tüm yedekleri silmek istediğinizden emin misiniz? Bu işlem geri alınamaz. Orijinal kayıtlarınız korunur.", "Вы действительно хотите удалить все копии, созданные SaveGuard? Это действие необратимо. Исходные сохранения останутся нетронутыми."],
"Nach Updates suchen": ["Check for updates", "Rechercher des mises à jour", "Buscar actualizaciones", "Cerca aggiornamenti", "Procurar atualizações", "Controleren op updates", "Sprawdź aktualizacje", "Güncellemeleri denetle", "Проверить обновления"],
"Nicht angeschlossen": ["Not connected", "Non connecté", "No conectado", "Non collegato", "Não conectado", "Niet aangesloten", "Nie podłączono", "Bağlı değil", "Не подключено"],
"Nicht installierte Spiele": ["Not installed games", "Jeux non installés", "Juegos no instalados", "Giochi non installati", "Jogos não instalados", "Niet-geïnstalleerde spellen", "Niezainstalowane gry", "Yüklü olmayan oyunlar", "Неустановленные игры"],
"Nie": ["Never", "Jamais", "Nunca", "Mai", "Nunca", "Nooit", "Nigdy", "Asla", "Никогда"],
"Nur installierte Spiele": ["Only installed games", "Jeux installés uniquement", "Solo juegos instalados", "Solo giochi installati", "Apenas jogos instalados", "Alleen geïnstalleerde spellen", "Tylko zainstalowane gry", "Yalnızca yüklü oyunlar", "Только установленные игры"],
"Nur installierte Spiele ({0})": ["Only installed games ({0})", "Jeux installés uniquement ({0})", "Solo juegos instalados ({0})", "Solo giochi installati ({0})", "Apenas jogos instalados ({0})", "Alleen geïnstalleerde spellen ({0})", "Tylko zainstalowane gry ({0})", "Yalnızca yüklü oyunlar ({0})", "Только установленные игры ({0})"],
"Nur lesbar": ["Read only", "Lecture seule", "Solo lectura", "Sola lettura", "Somente leitura", "Alleen-lezen", "Tylko do odczytu", "Salt okunur", "Только чтение"],
"Primärziel": ["Primary target", "Cible principale", "Destino principal", "Destinazione principale", "Destino principal", "Primair doel", "Cel główny", "Birincil hedef", "Основная цель"],
"Prüfe die Internetverbindung der Konsole und versuche es erneut.": ["Check the console's internet connection and try again.", "Vérifiez la connexion Internet de la console et réessayez.", "Comprueba la conexión a Internet de la consola e inténtalo de nuevo.", "Controlla la connessione Internet della console e riprova.", "Verifique a conexão à Internet do console e tente novamente.", "Controleer de internetverbinding van de console en probeer het opnieuw.", "Sprawdź połączenie internetowe konsoli i spróbuj ponownie.", "Konsolun internet bağlantısını kontrol edip yeniden deneyin.", "Проверьте подключение консоли к интернету и повторите попытку."],
"Prüfsumme nicht verfügbar": ["Checksum not available", "Somme de contrôle indisponible", "Suma de verificación no disponible", "Somma di controllo non disponibile", "Soma de verificação indisponível", "Controlesom niet beschikbaar", "Suma kontrolna niedostępna", "Sağlama toplamı kullanılamıyor", "Контрольная сумма недоступна"],
"SaveGuard wird heruntergeladen, überprüft und anschließend installiert. Die App startet danach neu. Schlägt das Update fehl, bleibt die aktuelle Version erhalten.": ["SaveGuard is downloaded, verified and then installed. The app restarts afterwards. If the update fails, the current version is kept.", "SaveGuard est téléchargé, vérifié puis installé. L'application redémarre ensuite. Si la mise à jour échoue, la version actuelle est conservée.", "SaveGuard se descarga, se verifica y se instala. La aplicación se reinicia después. Si la actualización falla, se conserva la versión actual.", "SaveGuard viene scaricato, verificato e installato. L'app si riavvia dopo. Se l'aggiornamento fallisce, la versione attuale viene mantenuta.", "O SaveGuard é baixado, verificado e instalado. O aplicativo reinicia depois. Se a atualização falhar, a versão atual é mantida.", "SaveGuard wordt gedownload, gecontroleerd en geïnstalleerd. De app start daarna opnieuw. Als de update mislukt, blijft de huidige versie behouden.", "SaveGuard zostanie pobrany, zweryfikowany i zainstalowany. Aplikacja uruchomi się ponownie. Jeśli aktualizacja się nie powiedzie, bieżąca wersja zostanie zachowana.", "SaveGuard indirilir, doğrulanır ve kurulur. Uygulama ardından yeniden başlar. Güncelleme başarısız olursa mevcut sürüm korunur.", "SaveGuard загружается, проверяется и устанавливается. Затем приложение перезапускается. Если обновление не удалось, текущая версия сохраняется."],
"Sicherung wird gelöscht: {0}": ["Deleting backup: {0}", "Suppression de la sauvegarde : {0}", "Eliminando copia: {0}", "Eliminazione backup: {0}", "Excluindo backup: {0}", "Back-up verwijderen: {0}", "Usuwanie kopii: {0}", "Yedek siliniyor: {0}", "Удаление копии: {0}"],
"Sicherungen werden gelöscht …": ["Deleting backups …", "Suppression des sauvegardes …", "Eliminando copias …", "Eliminazione backup …", "Excluindo backups …", "Back-ups verwijderen …", "Usuwanie kopii …", "Yedekler siliniyor …", "Удаление резервных копий …"],
"Ungültiger Bereitstellungspfad": ["Invalid staging path", "Chemin de préparation invalide", "Ruta de preparación no válida", "Percorso di preparazione non valido", "Caminho de preparação inválido", "Ongeldig voorbereidingspad", "Nieprawidłowa ścieżka przygotowania", "Geçersiz hazırlama yolu", "Недопустимый путь подготовки"],
"Update auf v{0} installieren?": ["Install update to v{0}?", "Installer la mise à jour v{0} ?", "¿Instalar la actualización v{0}?", "Installare l'aggiornamento v{0}?", "Instalar a atualização v{0}?", "Update naar v{0} installeren?", "Zainstalować aktualizację v{0}?", "v{0} güncellemesi kurulsun mu?", "Установить обновление v{0}?"],
"Update wird heruntergeladen … {0} %": ["Downloading update … {0} %", "Téléchargement de la mise à jour … {0} %", "Descargando actualización … {0} %", "Download aggiornamento … {0} %", "Baixando atualização … {0} %", "Update downloaden … {0} %", "Pobieranie aktualizacji … {0} %", "Güncelleme indiriliyor … {0} %", "Загрузка обновления … {0} %"],
"Update-Updater nicht verfügbar": ["Update updater not available", "Programme de mise à jour indisponible", "Actualizador no disponible", "Aggiornatore non disponibile", "Atualizador indisponível", "Update-updater niet beschikbaar", "Program aktualizujący niedostępny", "Güncelleme yükleyicisi kullanılamıyor", "Средство обновления недоступно"],
"Verbunden": ["Connected", "Connecté", "Conectado", "Collegato", "Conectado", "Verbonden", "Połączono", "Bağlı", "Подключено"],
"Verfügbare Version": ["Available version", "Version disponible", "Versión disponible", "Versione disponibile", "Versão disponível", "Beschikbare versie", "Dostępna wersja", "Kullanılabilir sürüm", "Доступная версия"],
"Warnung": ["Warning", "Avertissement", "Advertencia", "Avviso", "Aviso", "Waarschuwing", "Ostrzeżenie", "Uyarı", "Предупреждение"],
"Welche Spielstände möchtest du sichern?": ["Which saves do you want to back up?", "Quelles sauvegardes voulez-vous sauvegarder ?", "¿Qué partidas quieres guardar?", "Quali salvataggi vuoi sottoporre a backup?", "Quais saves você deseja copiar?", "Welke saves wil je back-uppen?", "Które zapisy chcesz zabezpieczyć?", "Hangi kayıtların yedeklenmesini istiyorsunuz?", "Какие сохранения вы хотите сохранить?"],
"Während der Installation nicht die Konsole ausschalten.": ["Do not turn off the console during installation.", "Ne pas éteindre la console pendant l'installation.", "No apagues la consola durante la instalación.", "Non spegnere la console durante l'installazione.", "Não desligue o console durante a instalação.", "Schakel de console niet uit tijdens de installatie.", "Nie wyłączaj konsoli podczas instalacji.", "Kurulum sırasında konsolu kapatmayın.", "Не выключайте консоль во время установки."],
"{0} Fehler": ["{0} errors", "{0} erreurs", "{0} errores", "{0} errori", "{0} erros", "{0} fouten", "{0} błędów", "{0} hata", "Ошибок: {0}"],
"{0} Sicherungen konnten nicht gelöscht werden.": ["{0} backups could not be deleted.", "{0} sauvegardes n'ont pas pu être supprimées.", "No se pudieron eliminar {0} copias.", "Non è stato possibile eliminare {0} backup.", "Não foi possível excluir {0} backups.", "{0} back-ups konden niet worden verwijderd.", "Nie udało się usunąć {0} kopii.", "{0} yedek silinemedi.", "Не удалось удалить копий: {0}."],
"{0} Sicherungen · {1}": ["{0} backups · {1}", "{0} sauvegardes · {1}", "{0} copias · {1}", "{0} backup · {1}", "{0} backups · {1}", "{0} back-ups · {1}", "{0} kopii · {1}", "{0} yedek · {1}", "{0} копий · {1}"],
"Änderungen in v{0}": ["Changes in v{0}", "Nouveautés de la v{0}", "Cambios en v{0}", "Novità nella v{0}", "Alterações na v{0}", "Wijzigingen in v{0}", "Zmiany w wersji v{0}", "v{0} sürümündeki değişiklikler", "Изменения в v{0}"],
"Über SaveGuard": ["About SaveGuard", "À propos de SaveGuard", "Acerca de SaveGuard", "Informazioni su SaveGuard", "Sobre o SaveGuard", "Over SaveGuard", "O SaveGuard", "SaveGuard hakkında", "О SaveGuard"],
"Noch nicht geprüft.": ["Not checked yet.", "Pas encore vérifié.", "Aún no comprobado.", "Non ancora controllato.", "Ainda não verificado.", "Nog niet gecontroleerd.", "Jeszcze nie sprawdzono.", "Henüz denetlenmedi.", "Ещё не проверено."],
"Update-Quelle nicht konfiguriert.": ["Update source not configured.", "Source de mise à jour non configurée.", "Fuente de actualización no configurada.", "Sorgente aggiornamenti non configurata.", "Fonte de atualização não configurada.", "Updatebron niet geconfigureerd.", "Nie skonfigurowano źródła aktualizacji.", "Güncelleme kaynağı yapılandırılmadı.", "Источник обновлений не настроен."],
"Suche nach Updates …": ["Checking for updates …", "Recherche de mises à jour …", "Buscando actualizaciones …", "Ricerca aggiornamenti …", "Procurando atualizações …", "Controleren op updates …", "Sprawdzanie aktualizacji …", "Güncellemeler denetleniyor …", "Поиск обновлений …"],
"SaveGuard ist auf dem neuesten Stand.": ["SaveGuard is up to date.", "SaveGuard est à jour.", "SaveGuard está actualizado.", "SaveGuard è aggiornato.", "O SaveGuard está atualizado.", "SaveGuard is up-to-date.", "SaveGuard jest aktualny.", "SaveGuard güncel.", "SaveGuard обновлён."],
"Update verfügbar.": ["Update available.", "Mise à jour disponible.", "Actualización disponible.", "Aggiornamento disponibile.", "Atualização disponível.", "Update beschikbaar.", "Aktualizacja dostępna.", "Güncelleme mevcut.", "Доступно обновление."],
"Keine Internetverbindung.": ["No internet connection.", "Pas de connexion Internet.", "Sin conexión a Internet.", "Nessuna connessione Internet.", "Sem conexão à Internet.", "Geen internetverbinding.", "Brak połączenia z Internetem.", "İnternet bağlantısı yok.", "Нет подключения к интернету."],
"Update fehlgeschlagen.": ["Update failed.", "Échec de la mise à jour.", "La actualización falló.", "Aggiornamento non riuscito.", "Falha na atualização.", "Update mislukt.", "Aktualizacja nie powiodła się.", "Güncelleme başarısız.", "Ошибка обновления."],
"Update wird heruntergeladen …": ["Downloading update …", "Téléchargement de la mise à jour …", "Descargando actualización …", "Download aggiornamento …", "Baixando atualização …", "Update downloaden …", "Pobieranie aktualizacji …", "Güncelleme indiriliyor …", "Загрузка обновления …"],
"Update wird überprüft …": ["Verifying update …", "Vérification de la mise à jour …", "Verificando actualización …", "Verifica aggiornamento …", "Verificando atualização …", "Update controleren …", "Weryfikowanie aktualizacji …", "Güncelleme doğrulanıyor …", "Проверка обновления …"],
"Update wird installiert …": ["Installing update …", "Installation de la mise à jour …", "Instalando actualización …", "Installazione aggiornamento …", "Instalando atualização …", "Update installeren …", "Instalowanie aktualizacji …", "Güncelleme kuruluyor …", "Установка обновления …"],
"Update erfolgreich installiert.": ["Update installed successfully.", "Mise à jour installée avec succès.", "Actualización instalada correctamente.", "Aggiornamento installato correttamente.", "Atualização instalada com sucesso.", "Update geïnstalleerd.", "Aktualizacja zainstalowana.", "Güncelleme başarıyla kuruldu.", "Обновление успешно установлено."],
"M.2 SSD": ["M.2 SSD", "SSD M.2", "SSD M.2", "SSD M.2", "SSD M.2", "M.2 SSD", "Dysk M.2 SSD", "M.2 SSD", "M.2 SSD"],
"USB": ["USB", "USB", "USB", "USB", "USB", "USB", "USB", "USB", "USB"],
"Datei fehlt": ["File missing", "Fichier manquant", "Falta el archivo", "File mancante", "Arquivo ausente", "Bestand ontbreekt", "Brak pliku", "Dosya eksik", "Файл отсутствует"],
"Dienst pausiert": ["Service paused", "Service en pause", "Servicio pausado", "Servizio in pausa", "Serviço pausado", "Service gepauzeerd", "Usługa wstrzymana", "Hizmet duraklatıldı", "Служба приостановлена"],
"Dienst fortgesetzt": ["Service resumed", "Service repris", "Servicio reanudado", "Servizio ripreso", "Serviço retomado", "Service hervat", "Usługa wznowiona", "Hizmet sürdürüldü", "Служба возобновлена"],
"Sicherung gelöscht": ["Backup deleted", "Sauvegarde supprimée", "Copia eliminada", "Backup eliminato", "Backup excluído", "Back-up verwijderd", "Kopia usunięta", "Yedek silindi", "Копия удалена"],
"Sicherung erstellt": ["Backup created", "Sauvegarde créée", "Copia creada", "Backup creato", "Backup criado", "Back-up gemaakt", "Kopia utworzona", "Yedek oluşturuldu", "Копия создана"],
"Sicherung wiederhergestellt": ["Backup restored", "Sauvegarde restaurée", "Copia restaurada", "Backup ripristinato", "Backup restaurado", "Back-up hersteld", "Kopia przywrócona", "Yedek geri yüklendi", "Копия восстановлена"],
"Einstellungen gespeichert": ["Settings saved", "Paramètres enregistrés", "Ajustes guardados", "Impostazioni salvate", "Configurações salvas", "Instellingen opgeslagen", "Ustawienia zapisane", "Ayarlar kaydedildi", "Настройки сохранены"],
"Automatische Sicherung übersprungen": ["Automatic backup skipped", "Sauvegarde automatique ignorée", "Copia automática omitida", "Backup automatico saltato", "Backup automático ignorado", "Automatische back-up overgeslagen", "Pominięto automatyczną kopię", "Otomatik yedek atlandı", "Автоматическое сохранение пропущено"],
"Abgebrochen": ["Cancelled", "Annulé", "Cancelado", "Annullato", "Cancelado", "Geannuleerd", "Anulowano", "İptal edildi", "Отменено"],
"Absturzsicherung (experimentell)": ["Crash backup (experimental)", "Sauvegarde après plantage (expérimental)", "Copia tras cierre (experimental)", "Backup dopo crash (sperimentale)", "Backup após falha (experimental)", "Crashback-up (experimenteel)", "Kopia po awarii (eksperymentalna)", "Çökme yedeği (deneysel)", "Сохранение при сбое (экспериментально)"],
"Agent-Version": ["Agent version", "Version de l'agent", "Versión del agente", "Versione agente", "Versão do agente", "Agentversie", "Wersja agenta", "Aracı sürümü", "Версия агента"],
"Aktives Ziel": ["Active target", "Cible active", "Destino activo", "Destinazione attiva", "Destino ativo", "Actief doel", "Aktywny cel", "Etkin hedef", "Активная цель"],
"Aktuell": ["Current", "Actuel", "Actual", "Attuale", "Atual", "Huidig", "Bieżące", "Güncel", "Текущий"],
"App gestartet, Installationsstatus nicht gespeichert.": ["App started, install state not saved.", "Application démarrée, état d'installation non enregistré.", "App iniciada, estado de instalación no guardado.", "App avviata, stato di installazione non salvato.", "App iniciado, estado de instalação não salvo.", "App gestart, installatiestatus niet opgeslagen.", "Aplikacja uruchomiona, stan instalacji niezapisany.", "Uygulama başladı, kurulum durumu kaydedilmedi.", "Приложение запущено, статус установки не сохранён."],
"App-Update gilt nur für diese lokale App-Installation.": ["App update applies only to this local app installation.", "La mise à jour ne s'applique qu'à cette installation locale de l'application.", "La actualización solo se aplica a esta instalación local de la app.", "L'aggiornamento vale solo per questa installazione locale dell'app.", "A atualização vale apenas para esta instalação local do app.", "De app-update geldt alleen voor deze lokale app-installatie.", "Aktualizacja dotyczy tylko tej lokalnej instalacji aplikacji.", "Uygulama güncellemesi yalnızca bu yerel uygulama kurulumu için geçerlidir.", "Обновление применяется только к этой локальной установке приложения."],
"App-Update läuft": ["App update in progress", "Mise à jour de l'application en cours", "Actualización de la app en curso", "Aggiornamento app in corso", "Atualização do app em andamento", "App-update bezig", "Trwa aktualizacja aplikacji", "Uygulama güncellemesi sürüyor", "Обновление приложения выполняется"],
"Ausgeschlossen (Datei fehlt oder nicht geprüft): {0}": ["Excluded (file missing or unverified): {0}", "Exclus (fichier manquant ou non vérifié) : {0}", "Excluidos (archivo ausente o no verificado): {0}", "Esclusi (file mancante o non verificato): {0}", "Excluídos (arquivo ausente ou não verificado): {0}", "Uitgesloten (bestand ontbreekt of niet gecontroleerd): {0}", "Wykluczone (brak pliku lub niezweryfikowane): {0}", "Hariç (dosya eksik veya doğrulanmadı): {0}", "Исключено (файл отсутствует или не проверено): {0}"],
"Ausgeschlossen (Spiel läuft): {0}": ["Excluded (game running): {0}", "Exclus (jeu en cours) : {0}", "Excluidos (juego en ejecución): {0}", "Esclusi (gioco in esecuzione): {0}", "Excluídos (jogo em execução): {0}", "Uitgesloten (spel draait): {0}", "Wykluczone (gra uruchomiona): {0}", "Hariç (oyun çalışıyor): {0}", "Исключено (игра запущена): {0}"],
"Auslöser: {0}": ["Trigger: {0}", "Déclencheur : {0}", "Disparador: {0}", "Trigger: {0}", "Gatilho: {0}", "Trigger: {0}", "Wyzwalacz: {0}", "Tetikleyici: {0}", "Триггер: {0}"],
"Ausstehend": ["Pending", "En attente", "Pendiente", "In attesa", "Pendente", "In afwachting", "Oczekuje", "Bekliyor", "Ожидает"],
"Auswahl ist während der Portierung gesperrt. Der Vorgang läuft im Hintergrund weiter.": ["Selection is locked during the transfer. The job continues in the background.", "La sélection est verrouillée pendant le transfert. L'opération continue en arrière-plan.", "La selección está bloqueada durante la transferencia. La operación continúa en segundo plano.", "La selezione è bloccata durante il trasferimento. L'operazione continua in background.", "A seleção fica bloqueada durante a transferência. A operação continua em segundo plano.", "De selectie is vergrendeld tijdens de overdracht. De taak loopt op de achtergrond verder.", "Wybór jest zablokowany podczas transferu. Operacja trwa w tle.", "Aktarım sırasında seçim kilitlidir. İşlem arka planda devam eder.", "Во время переноса выбор заблокирован. Операция продолжается в фоне."],
"Automatik eingeschaltet · Ziel fehlt": ["Automation on · target missing", "Automatique activée · cible manquante", "Automática activada · falta destino", "Automatica attiva · destinazione mancante", "Automático ativado · falta destino", "Automatisch aan · doel ontbreekt", "Automat włączony · brak celu", "Otomatik açık · hedef yok", "Автоматика включена · нет цели"],
"Benachrichtigungen": ["Notifications", "Notifications", "Notificaciones", "Notifiche", "Notificações", "Meldingen", "Powiadomienia", "Bildirimler", "Уведомления"],
"Bitte Status prüfen und bei Bedarf erneut versuchen.": ["Check the status and retry if needed.", "Vérifiez l'état et réessayez si nécessaire.", "Comprueba el estado y reintenta si es necesario.", "Controlla lo stato e riprova se necessario.", "Verifique o status e tente novamente se necessário.", "Controleer de status en probeer opnieuw indien nodig.", "Sprawdź stan i w razie potrzeby spróbuj ponownie.", "Durumu kontrol edin ve gerekirse yeniden deneyin.", "Проверьте статус и при необходимости повторите."],
"Cover-Cache geleert": ["Cover cache cleared", "Cache des jaquettes vidé", "Caché de carátulas vaciado", "Cache copertine svuotata", "Cache de capas limpo", "Covercache geleegd", "Wyczyszczono pamięć okładek", "Kapak önbelleği temizlendi", "Кэш обложек очищен"],
"Cover-Cache geleert: {0} Dateien": ["Cover cache cleared: {0} files", "Cache des jaquettes vidé : {0} fichiers", "Caché de carátulas vaciado: {0} archivos", "Cache copertine svuotata: {0} file", "Cache de capas limpo: {0} arquivos", "Covercache geleegd: {0} bestanden", "Wyczyszczono pamięć okładek: {0} plików", "Kapak önbelleği temizlendi: {0} dosya", "Кэш обложек очищен: {0} файлов"],
"Das Löschen entfernt den Original-Spielstand dauerhaft von der Konsole. Vorher wird ein Sicherheits-Snapshot angelegt.": ["Deletion permanently removes the original save from the console. A safety snapshot is created first.", "La suppression retire définitivement la sauvegarde d'origine de la console. Un instantané de sécurité est créé avant.", "Eliminar quita definitivamente la partida original de la consola. Antes se crea una instantánea de seguridad.", "L'eliminazione rimuove definitivamente il salvataggio originale dalla console. Prima viene creata un'istantanea di sicurezza.", "Excluir remove definitivamente o save original do console. Antes é criado um instantâneo de segurança.", "Verwijderen haalt de originele save definitief van de console. Eerst wordt een veiligheidsmomentopname gemaakt.", "Usunięcie trwale usuwa oryginalny zapis z konsoli. Wcześniej tworzona jest migawka bezpieczeństwa.", "Silme, orijinal kaydı konsoldan kalıcı olarak kaldırır. Önce bir güvenlik anlık görüntüsü alınır.", "Удаление навсегда убирает исходное сохранение с консоли. Сначала создаётся снимок безопасности."],
"Das Profil ist nicht mehr vorhanden.": ["The profile no longer exists.", "Le profil n'existe plus.", "El perfil ya no existe.", "Il profilo non esiste più.", "O perfil não existe mais.", "Het profiel bestaat niet meer.", "Profil już nie istnieje.", "Profil artık mevcut değil.", "Профиль больше не существует."],
"Das Spiel ist nicht mehr in der Liste.": ["The game is no longer in the list.", "Le jeu n'est plus dans la liste.", "El juego ya no está en la lista.", "Il gioco non è più nell'elenco.", "O jogo não está mais na lista.", "Het spel staat niet meer in de lijst.", "Gry nie ma już na liście.", "Oyun artık listede değil.", "Игры больше нет в списке."],
"Das Spiel läuft gerade und muss zuerst geschlossen werden.": ["The game is running and must be closed first.", "Le jeu est en cours et doit d'abord être fermé.", "El juego está en ejecución y debe cerrarse primero.", "Il gioco è in esecuzione e va chiuso prima.", "O jogo está em execução e deve ser fechado primeiro.", "Het spel draait en moet eerst worden gesloten.", "Gra jest uruchomiona i trzeba ją najpierw zamknąć.", "Oyun çalışıyor ve önce kapatılmalı.", "Игра запущена, её нужно сначала закрыть."],
"Das gewählte Ziel ist nicht verfügbar oder nicht beschreibbar. Soll die Einstellung trotzdem gespeichert werden?": ["The selected target is unavailable or not writable. Save the setting anyway?", "La cible choisie est indisponible ou non inscriptible. Enregistrer quand même ?", "El destino elegido no está disponible o no admite escritura. ¿Guardar la opción igualmente?", "La destinazione scelta non è disponibile o non scrivibile. Salvare comunque?", "O destino escolhido está indisponível ou não gravável. Salvar mesmo assim?", "Het gekozen doel is niet beschikbaar of niet beschrijfbaar. Instelling toch opslaan?", "Wybrany cel jest niedostępny lub tylko do odczytu. Zapisać mimo to?", "Seçilen hedef kullanılamıyor veya yazılamıyor. Ayar yine de kaydedilsin mi?", "Выбранная цель недоступна или не для записи. Всё равно сохранить настройку?"],
"Das gewählte Ziel ist nicht verfügbar.": ["The selected target is unavailable.", "La cible choisie est indisponible.", "El destino elegido no está disponible.", "La destinazione scelta non è disponibile.", "O destino escolhido está indisponível.", "Het gekozen doel is niet beschikbaar.", "Wybrany cel jest niedostępny.", "Seçilen hedef kullanılamıyor.", "Выбранная цель недоступна."],
"Das gewählte Ziel ist nur lesbar.": ["The selected target is read-only.", "La cible choisie est en lecture seule.", "El destino elegido es de solo lectura.", "La destinazione scelta è di sola lettura.", "O destino escolhido é somente leitura.", "Het gekozen doel is alleen-lezen.", "Wybrany cel jest tylko do odczytu.", "Seçilen hedef salt okunur.", "Выбранная цель только для чтения."],
"Daten konnten nicht vollständig geladen werden: {0}": ["Data could not be loaded completely: {0}", "Les données n'ont pas pu être chargées complètement : {0}", "No se pudieron cargar todos los datos: {0}", "Impossibile caricare tutti i dati: {0}", "Não foi possível carregar todos os dados: {0}", "Gegevens konden niet volledig worden geladen: {0}", "Nie udało się w pełni wczytać danych: {0}", "Veriler tam olarak yüklenemedi: {0}", "Не удалось полностью загрузить данные: {0}"],
"Datenbank neu geladen": ["Database reloaded", "Base de données rechargée", "Base de datos recargada", "Database ricaricato", "Banco de dados recarregado", "Database opnieuw geladen", "Baza danych przeładowana", "Veritabanı yeniden yüklendi", "База данных перезагружена"],
"Der aktuelle Eintrag wird noch abgeschlossen. Danach werden keine weiteren Sicherungen gelöscht.": ["The current entry is finished first. No further backups are deleted afterwards.", "L'entrée en cours se termine d'abord. Aucune autre sauvegarde n'est supprimée ensuite.", "La entrada actual se termina primero. Después no se eliminarán más copias.", "La voce corrente viene completata. Poi non vengono eliminati altri backup.", "O item atual é concluído primeiro. Depois nenhum outro backup é excluído.", "Het huidige item wordt eerst afgerond. Daarna worden geen back-ups meer verwijderd.", "Bieżąca pozycja zostanie dokończona. Potem żadne kopie nie będą już usuwane.", "Geçerli öğe tamamlanır. Sonrasında başka yedek silinmez.", "Текущий элемент сначала завершается. После этого копии больше не удаляются."],
"Der aktuelle Spielstand wird dauerhaft von der Konsole gelöscht. Vorher wird ein vollständiger Sicherungs-Snapshot angelegt. Wähle ein Profil oder ausdrücklich alle Profile.": ["The current save is permanently removed from the console. A full safety snapshot is created first. Choose a profile or explicitly all profiles.", "La sauvegarde actuelle est retirée définitivement de la console. Un instantané complet est créé avant. Choisissez un profil ou tous les profils explicitement.", "La partida actual se elimina definitivamente de la consola. Antes se crea una instantánea completa. Elige un perfil o explícitamente todos.", "Il salvataggio attuale viene rimosso definitivamente dalla console. Prima viene creata un'istantanea completa. Scegli un profilo o tutti i profili.", "O save atual é removido definitivamente do console. Antes é criado um instantâneo completo. Escolha um perfil ou todos os perfis.", "De huidige save wordt definitief van de console verwijderd. Eerst wordt een volledige momentopname gemaakt. Kies een profiel of uitdrukkelijk alle profielen.", "Bieżący zapis zostanie trwale usunięty z konsoli. Najpierw powstanie pełna migawka. Wybierz profil lub wyraźnie wszystkie profile.", "Geçerli kayıt konsoldan kalıcı olarak kaldırılır. Önce tam bir güvenlik anlık görüntüsü alınır. Bir profil veya açıkça tüm profilleri seçin.", "Текущее сохранение навсегда удаляется с консоли. Сначала создаётся полный снимок. Выберите профиль или явно все профили."],
"Die Auswahl ist fest mit dieser Vorschau verbunden. Ändert sich die Sicherungsliste, wird erneut bestätigt.": ["The selection is tied to this preview. If the backup list changes, confirmation is required again.", "La sélection est liée à cet aperçu. Si la liste change, une nouvelle confirmation est nécessaire.", "La selección está vinculada a esta vista previa. Si cambia la lista, habrá que confirmar de nuevo.", "La selezione è legata a questa anteprima. Se la lista cambia, serve una nuova conferma.", "A seleção está vinculada a esta prévia. Se a lista mudar, será preciso confirmar novamente.", "De selectie hoort bij deze voorvertoning. Verandert de lijst, dan is opnieuw bevestigen nodig.", "Wybór jest powiązany z tym podglądem. Jeśli lista się zmieni, wymagane będzie ponowne potwierdzenie.", "Seçim bu önizlemeye bağlıdır. Liste değişirse yeniden onay gerekir.", "Выбор привязан к этому предпросмотру. Если список изменится, потребуется новое подтверждение."],
"Die Profilauswahl hat sich geändert – bitte erneut prüfen.": ["The profile selection has changed – please check again.", "La sélection des profils a changé – veuillez vérifier à nouveau.", "La selección de perfiles ha cambiado; vuelve a comprobar.", "La selezione dei profili è cambiata: controlla di nuovo.", "A seleção de perfis mudou – verifique novamente.", "De profielselectie is gewijzigd – controleer opnieuw.", "Wybór profili się zmienił – sprawdź ponownie.", "Profil seçimi değişti – lütfen yeniden kontrol edin.", "Выбор профилей изменился – проверьте снова."],
"Die Sicherungsdatei fehlt – Wiederherstellen ist nicht möglich.": ["The backup file is missing – restore is not possible.", "Le fichier de sauvegarde manque – restauration impossible.", "Falta el archivo de copia: no se puede restaurar.", "Il file di backup manca: ripristino impossibile.", "O arquivo de backup está ausente – não é possível restaurar.", "Het back-upbestand ontbreekt – herstellen is niet mogelijk.", "Brak pliku kopii – przywrócenie jest niemożliwe.", "Yedek dosyası eksik – geri yükleme yapılamıyor.", "Файл копии отсутствует – восстановление невозможно."],
"Die automatische Sicherung wird vom Backend-Dienst gesteuert. Einstellungen dazu findest du unter Einstellungen.": ["Automatic backup is controlled by the backend service. Settings are under Settings.", "La sauvegarde automatique est gérée par le service backend. Les réglages se trouvent dans Paramètres.", "La copia automática la controla el servicio backend. Los ajustes están en Ajustes.", "Il backup automatico è gestito dal servizio backend. Le impostazioni sono in Impostazioni.", "O backup automático é controlado pelo serviço backend. As configurações estão em Configurações.", "Automatische back-up wordt beheerd door de backenddienst. Instellingen staan onder Instellingen.", "Automatyczną kopią zarządza usługa backendu. Ustawienia są w sekcji Ustawienia.", "Otomatik yedeklemeyi arka uç hizmeti yönetir. Ayarlar, Ayarlar bölümündedir.", "Автоматическим сохранением управляет сервис backend. Настройки находятся в разделе «Настройки»."],
"Einstellungen werden gespeichert …": ["Saving settings …", "Enregistrement des paramètres …", "Guardando ajustes …", "Salvataggio impostazioni …", "Salvando configurações …", "Instellingen opslaan …", "Zapisywanie ustawień …", "Ayarlar kaydediliyor …", "Сохранение настроек …"],
"Endgültige Löschung bestätigen": ["Confirm permanent deletion", "Confirmer la suppression définitive", "Confirmar eliminación definitiva", "Conferma eliminazione definitiva", "Confirmar exclusão definitiva", "Definitief verwijderen bevestigen", "Potwierdź trwałe usunięcie", "Kalıcı silmeyi onayla", "Подтвердите окончательное удаление"],
"Ereignis-ID": ["Event ID", "ID d'événement", "ID de evento", "ID evento", "ID do evento", "Gebeurtenis-ID", "ID zdarzenia", "Olay kimliği", "ID события"],
"Ereignisdetails": ["Event details", "Détails de l'événement", "Detalles del evento", "Dettagli evento", "Detalhes do evento", "Gebeurtenisdetails", "Szczegóły zdarzenia", "Olay ayrıntıları", "Подробности события"],
"Erfolgreich": ["Successful", "Réussi", "Correcto", "Riuscito", "Bem-sucedido", "Geslaagd", "Udane", "Başarılı", "Успешно"],
"Erfolgreich: {0} · Übersprungen: {1} · Fehlgeschlagen: {2} · Unklar: {3} · Ausstehend: {4}": ["Successful: {0} · Skipped: {1} · Failed: {2} · Unknown: {3} · Pending: {4}", "Réussis : {0} · Ignorés : {1} · Échoués : {2} · Incertains : {3} · En attente : {4}", "Correctos: {0} · Omitidos: {1} · Fallidos: {2} · Inciertos: {3} · Pendientes: {4}", "Riusciti: {0} · Saltati: {1} · Falliti: {2} · Incerti: {3} · In attesa: {4}", "Bem-sucedidos: {0} · Ignorados: {1} · Falhos: {2} · Incertos: {3} · Pendentes: {4}", "Geslaagd: {0} · Overgeslagen: {1} · Mislukt: {2} · Onzeker: {3} · In afwachting: {4}", "Udane: {0} · Pominięte: {1} · Nieudane: {2} · Niepewne: {3} · Oczekujące: {4}", "Başarılı: {0} · Atlanan: {1} · Başarısız: {2} · Belirsiz: {3} · Bekleyen: {4}", "Успешно: {0} · Пропущено: {1} · Ошибок: {2} · Неясно: {3} · Ожидает: {4}"],
"Ergebnis unbekannt": ["Result unknown", "Résultat inconnu", "Resultado desconocido", "Esito sconosciuto", "Resultado desconhecido", "Uitkomst onbekend", "Wynik nieznany", "Sonuç bilinmiyor", "Результат неизвестен"],
"Ergebnis unbekannt – bitte Status prüfen und nicht sofort wiederholen.": ["Result unknown – check status and do not repeat immediately.", "Résultat inconnu – vérifiez l'état et ne répétez pas tout de suite.", "Resultado desconocido: comprueba el estado y no repitas de inmediato.", "Esito sconosciuto: controlla lo stato e non ripetere subito.", "Resultado desconhecido – verifique o status e não repita imediatamente.", "Uitkomst onbekend – controleer de status en herhaal niet meteen.", "Wynik nieznany – sprawdź stan i nie powtarzaj od razu.", "Sonuç bilinmiyor – durumu kontrol edin ve hemen tekrarlamayın.", "Результат неизвестен – проверьте статус и не повторяйте сразу."],
"Erneut laden": ["Reload", "Recharger", "Recargar", "Ricarica", "Recarregar", "Opnieuw laden", "Wczytaj ponownie", "Yeniden yükle", "Загрузить снова"],
"Erneut verbinden": ["Reconnect", "Se reconnecter", "Reconectar", "Riconnetti", "Reconectar", "Opnieuw verbinden", "Połącz ponownie", "Yeniden bağlan", "Подключиться снова"],
"Erneut versuchen": ["Try again", "Réessayer", "Reintentar", "Riprova", "Tentar novamente", "Opnieuw proberen", "Spróbuj ponownie", "Yeniden dene", "Повторить"],
"Ersatz": ["Fallback", "Secours", "Respaldo", "Sostitutivo", "Alternativo", "Terugval", "Zapasowy", "Yedek", "Резервная"],
"Ersatzziel aktiv: {0}": ["Fallback target active: {0}", "Cible de secours active : {0}", "Destino de respaldo activo: {0}", "Destinazione sostitutiva attiva: {0}", "Destino alternativo ativo: {0}", "Terugvaldoel actief: {0}", "Aktywny cel zapasowy: {0}", "Yedek hedef etkin: {0}", "Активна резервная цель: {0}"],
"Es werden ausschließlich die {0} hier bestätigten Sicherungen gelöscht. Nachträglich hinzugekommene Sicherungen werden nicht berücksichtigt.": ["Only the {0} backups confirmed here are deleted. Backups added later are not included.", "Seules les {0} sauvegardes confirmées ici sont supprimées. Celles ajoutées ensuite sont ignorées.", "Solo se eliminan las {0} copias confirmadas aquí. Las añadidas después no se incluyen.", "Vengono eliminati solo i {0} backup confermati qui. Quelli aggiunti dopo non sono inclusi.", "Apenas os {0} backups confirmados aqui são excluídos. Backups adicionados depois não entram.", "Alleen de {0} hier bevestigde back-ups worden verwijderd. Later toegevoegde back-ups tellen niet mee.", "Usunięte zostaną tylko {0} potwierdzone tutaj kopie. Później dodane kopie nie są uwzględniane.", "Yalnızca burada onaylanan {0} yedek silinir. Sonradan eklenen yedekler dâhil edilmez.", "Удаляются только подтверждённые здесь копии: {0}. Добавленные позже не учитываются."],
"Es werden höchstens 30 Einträge geladen.": ["At most 30 entries are loaded.", "Au maximum 30 entrées sont chargées.", "Se cargan como máximo 30 entradas.", "Vengono caricati al massimo 30 voci.", "São carregadas no máximo 30 entradas.", "Er worden maximaal 30 items geladen.", "Wczytywane jest maksymalnie 30 wpisów.", "En fazla 30 kayıt yüklenir.", "Загружается не более 30 записей."],
"Externe Kopie": ["External copy", "Copie externe", "Copia externa", "Copia esterna", "Cópia externa", "Externe kopie", "Kopia zewnętrzna", "Harici kopya", "Внешняя копия"],
"Fehlgeschlagen": ["Failed", "Échoué", "Fallido", "Fallito", "Falhou", "Mislukt", "Nieudane", "Başarısız", "Ошибка"],
"Fertig: {0} erfolgreich, {1} übersprungen, {2} fehlgeschlagen": ["Done: {0} successful, {1} skipped, {2} failed", "Terminé : {0} réussis, {1} ignorés, {2} échoués", "Hecho: {0} correctos, {1} omitidos, {2} fallidos", "Fatto: {0} riusciti, {1} saltati, {2} falliti", "Concluído: {0} bem-sucedidos, {1} ignorados, {2} falhos", "Klaar: {0} geslaagd, {1} overgeslagen, {2} mislukt", "Gotowe: {0} udanych, {1} pominiętych, {2} nieudanych", "Tamamlandı: {0} başarılı, {1} atlandı, {2} başarısız", "Готово: успешно {0}, пропущено {1}, ошибок {2}"],
"GUI-Version": ["GUI version", "Version de l'interface", "Versión de la GUI", "Versione GUI", "Versão da GUI", "GUI-versie", "Wersja GUI", "GUI sürümü", "Версия GUI"],
"Gefahrenbereich": ["Danger zone", "Zone dangereuse", "Zona de peligro", "Zona pericolosa", "Zona de perigo", "Gevarenzone", "Strefa zagrożenia", "Tehlikeli bölge", "Опасная зона"],
"Gelöscht": ["Deleted", "Supprimé", "Eliminado", "Eliminato", "Excluído", "Verwijderd", "Usunięto", "Silindi", "Удалено"],
"Gelöscht: {0} von {1} Sicherungen, geschätzt freigegeben: {2}": ["Deleted: {0} of {1} backups, estimated freed: {2}", "Supprimées : {0} sur {1} sauvegardes, libérés estimés : {2}", "Eliminadas: {0} de {1} copias, liberados estimados: {2}", "Eliminati: {0} di {1} backup, liberati stimati: {2}", "Excluídos: {0} de {1} backups, liberados estimados: {2}", "Verwijderd: {0} van {1} back-ups, geschat vrijgemaakt: {2}", "Usunięto: {0} z {1} kopii, szacunkowo zwolniono: {2}", "Silindi: {1} yedeğin {0} tanesi, tahmini boşaltılan: {2}", "Удалено: {0} из {1} копий, освобождено примерно: {2}"],
"Gelöscht: {0} von {1} Sicherungen, {2} fehlgeschlagen": ["Deleted: {0} of {1} backups, {2} failed", "Supprimées : {0} sur {1} sauvegardes, {2} échouées", "Eliminadas: {0} de {1} copias, {2} fallidas", "Eliminati: {0} di {1} backup, {2} falliti", "Excluídos: {0} de {1} backups, {2} falharam", "Verwijderd: {0} van {1} back-ups, {2} mislukt", "Usunięto: {0} z {1} kopii, {2} nieudanych", "Silindi: {1} yedeğin {0} tanesi, {2} başarısız", "Удалено: {0} из {1} копий, ошибок: {2}"],
"Gelöschte Spielstände sind dauerhaft von der Konsole entfernt. Eine Wiederherstellung ist nur über den jeweiligen Sicherheits-Snapshot möglich, solange dessen Dateien vorhanden sind.": ["Deleted saves are permanently removed from the console. Restoring is only possible via the respective safety snapshot while its files exist.", "Les sauvegardes supprimées sont retirées définitivement de la console. Une restauration n'est possible que via l'instantané de sécurité tant que ses fichiers existent.", "Las partidas eliminadas se quitan definitivamente de la consola. Solo se pueden restaurar mediante la instantánea de seguridad mientras existan sus archivos.", "I salvataggi eliminati sono rimossi definitivamente dalla console. Il ripristino è possibile solo tramite la relativa istantanea di sicurezza finché i file esistono.", "Os saves excluídos são removidos definitivamente do console. A restauração só é possível pelo respectivo instantâneo de segurança enquanto os arquivos existirem.", "Verwijderde saves zijn definitief van de console verwijderd. Herstellen kan alleen via de bijbehorende veiligheidsmomentopname zolang de bestanden bestaan.", "Usunięte zapisy są trwale usunięte z konsoli. Przywrócenie jest możliwe tylko przez odpowiednią migawkę bezpieczeństwa, dopóki jej pliki istnieją.", "Silinen kayıtlar konsoldan kalıcı olarak kaldırılır. Geri yükleme yalnızca ilgili güvenlik anlık görüntüsü dosyaları mevcut olduğu sürece mümkündür.", "Удалённые сохранения навсегда убираются с консоли. Восстановить их можно только через соответствующий снимок безопасности, пока его файлы существуют."],
"Gesamt": ["Total", "Total", "Total", "Totale", "Total", "Totaal", "Razem", "Toplam", "Всего"],
"Geschützte Sicherungen übersprungen: {0}": ["Protected backups skipped: {0}", "Sauvegardes protégées ignorées : {0}", "Copias protegidas omitidas: {0}", "Backup protetti saltati: {0}", "Backups protegidos ignorados: {0}", "Beschermde back-ups overgeslagen: {0}", "Pominięte chronione kopie: {0}", "Korumalı yedekler atlandı: {0}", "Защищённые копии пропущены: {0}"],
"Gestoppt": ["Stopped", "Arrêté", "Detenido", "Fermato", "Parado", "Gestopt", "Zatrzymano", "Durduruldu", "Остановлено"],
"Gewähltes Ziel": ["Selected target", "Cible choisie", "Destino elegido", "Destinazione scelta", "Destino escolhido", "Gekozen doel", "Wybrany cel", "Seçilen hedef", "Выбранная цель"],
"Hinweis prüfen; keine Aktion erforderlich.": ["Check the notice; no action required.", "Vérifiez l'avis ; aucune action requise.", "Revisa el aviso; no se requiere acción.", "Controlla l'avviso; nessuna azione necessaria.", "Verifique o aviso; nenhuma ação necessária.", "Controleer de melding; geen actie nodig.", "Sprawdź komunikat; żadne działanie nie jest wymagane.", "Bildirimi kontrol edin; işlem gerekmiyor.", "Проверьте уведомление; действий не требуется."],
"Im Hintergrund weiter": ["Continue in background", "Continuer en arrière-plan", "Continuar en segundo plano", "Continua in background", "Continuar em segundo plano", "Doorgaan op de achtergrond", "Kontynuuj w tle", "Arka planda devam et", "Продолжить в фоне"],
"Information": ["Information", "Information", "Información", "Informazione", "Informação", "Informatie", "Informacja", "Bilgi", "Информация"],
"Installierte Spiele mit Spielstand ({0})": ["Installed games with save ({0})", "Jeux installés avec sauvegarde ({0})", "Juegos instalados con partida ({0})", "Giochi installati con salvataggio ({0})", "Jogos instalados com save ({0})", "Geïnstalleerde spellen met save ({0})", "Zainstalowane gry z zapisem ({0})", "Kayıtlı yüklü oyunlar ({0})", "Установленные игры с сохранением ({0})"],
"Kein Auslöser aktiv": ["No trigger active", "Aucun déclencheur actif", "Ningún disparador activo", "Nessun trigger attivo", "Nenhum gatilho ativo", "Geen trigger actief", "Brak aktywnego wyzwalacza", "Etkin tetikleyici yok", "Нет активного триггера"],
"Kein externes Ziel verfügbar": ["No external target available", "Aucune cible externe disponible", "No hay destino externo disponible", "Nessuna destinazione esterna disponibile", "Nenhum destino externo disponível", "Geen extern doel beschikbaar", "Brak dostępnego celu zewnętrznego", "Harici hedef yok", "Внешняя цель недоступна"],
"Keine geeigneten Spiele mit Spielstand gefunden.": ["No suitable games with a save found.", "Aucun jeu approprié avec sauvegarde trouvé.", "No se encontraron juegos aptos con partida.", "Nessun gioco adatto con salvataggio trovato.", "Nenhum jogo adequado com save encontrado.", "Geen geschikte spellen met save gevonden.", "Nie znaleziono odpowiednich gier z zapisem.", "Kayıtlı uygun oyun bulunamadı.", "Подходящие игры с сохранением не найдены."],
"Keine löschbaren Sicherungen vorhanden.": ["No deletable backups available.", "Aucune sauvegarde supprimable disponible.", "No hay copias eliminables disponibles.", "Nessun backup eliminabile disponibile.", "Nenhum backup excluível disponível.", "Geen verwijderbare back-ups beschikbaar.", "Brak kopii możliwych do usunięcia.", "Silinebilir yedek yok.", "Нет копий, доступных для удаления."],
"LAN-Token wird nur im Arbeitsspeicher gehalten. Bei Token-Verbindung werden Platzhalter mit Initialen für Spielcover angezeigt.": ["The LAN token is kept in memory only. With token connections, placeholders with initials are shown for game covers.", "Le jeton LAN est conservé uniquement en mémoire. Avec une connexion par jeton, des vignettes avec initiales remplacent les jaquettes.", "El token LAN solo se mantiene en memoria. Con conexión por token se muestran marcadores con iniciales para las carátulas.", "Il token LAN resta solo in memoria. Con connessione token, per le copertine giochi vengono mostrati segnaposto con iniziali.", "O token LAN fica apenas na memória. Com conexão por token, são exibidos marcadores com iniciais para as capas.", "Het LAN-token wordt alleen in het geheugen bewaard. Bij tokenverbindingen worden placeholders met initialen voor gamecovers getoond.", "Token LAN jest przechowywany tylko w pamięci. Przy połączeniu z tokenem okładki gier są zastępowane inicjałami.", "LAN belirteci yalnızca bellekte tutulur. Belirteçli bağlantıda oyun kapakları için baş harfli yer tutucular gösterilir.", "LAN-токен хранится только в памяти. При подключении с токеном вместо обложек показываются заглушки с инициалами."],
"Letzte {0} Ereignisse": ["Last {0} events", "{0} derniers événements", "Últimos {0} eventos", "Ultimi {0} eventi", "Últimos {0} eventos", "Laatste {0} gebeurtenissen", "Ostatnie {0} zdarzeń", "Son {0} olay", "Последние события: {0}"],
"Letzter Spiegel": ["Last mirror", "Dernier miroir", "Último espejo", "Ultimo mirror", "Último espelho", "Laatste mirror", "Ostatnie lustro", "Son yansıma", "Последшее зеркало"],
"Löschbericht": ["Deletion report", "Rapport de suppression", "Informe de eliminación", "Rapporto eliminazione", "Relatório de exclusão", "Verwijderrapport", "Raport usuwania", "Silme raporu", "Отчёт об удалении"],
"Löschen abgeschlossen: {0} von {1} gelöscht": ["Deletion finished: {0} of {1} deleted", "Suppression terminée : {0} sur {1} supprimées", "Eliminación completada: {0} de {1} eliminadas", "Eliminazione completata: {0} di {1} eliminati", "Exclusão concluída: {0} de {1} excluídos", "Verwijderen klaar: {0} van {1} verwijderd", "Usuwanie zakończone: {0} z {1} usunięto", "Silme tamamlandı: {1} kayıttan {0} tanesi silindi", "Удаление завершено: {0} из {1}"],
"Löschen von Spielständen": ["Deleting saves", "Suppression de sauvegardes", "Eliminación de partidas", "Eliminazione salvataggi", "Exclusão de saves", "Saves verwijderen", "Usuwanie zapisów", "Kayıtları silme", "Удаление сохранений"],
"Nach diesem Eintrag stoppen": ["Stop after this entry", "Arrêter après cette entrée", "Detener tras esta entrada", "Ferma dopo questa voce", "Parar após este item", "Stoppen na dit item", "Zatrzymaj po tej pozycji", "Bu öğeden sonra durdur", "Остановить после этого элемента"],
"Nach diesem Spiel stoppen": ["Stop after this game", "Arrêter après ce jeu", "Detener tras este juego", "Ferma dopo questo gioco", "Parar após este jogo", "Stoppen na dit spel", "Zatrzymaj po tej grze", "Bu oyundan sonra durdur", "Остановить после этой игры"],
"Neu gefundene externe Sicherungen sind in der Vorschau enthalten.": ["Newly found external backups are included in the preview.", "Les sauvegardes externes nouvellement trouvées sont incluses dans l'aperçu.", "Las copias externas recién encontradas están incluidas en la vista previa.", "I backup esterni appena trovati sono inclusi nell'anteprima.", "Backups externos recém-encontrados estão incluídos na prévia.", "Nieuw gevonden externe back-ups zijn opgenomen in de voorvertoning.", "Nowo znalezione kopie zewnętrzne są uwzględnione w podglądzie.", "Yeni bulunan harici yedekler önizlemeye dâhil edildi.", "Новые внешние копии включены в предпросмотр."],
"Neue Ereignisse anzeigen ({0})": ["Show new events ({0})", "Afficher les nouveaux événements ({0})", "Mostrar eventos nuevos ({0})", "Mostra nuovi eventi ({0})", "Mostrar novos eventos ({0})", "Nieuwe gebeurtenissen tonen ({0})", "Pokaż nowe zdarzenia ({0})", "Yeni olayları göster ({0})", "Показать новые события ({0})"],
"Nicht ausgeführt": ["Not executed", "Non exécuté", "No ejecutado", "Non eseguito", "Não executado", "Niet uitgevoerd", "Nie wykonano", "Çalıştırılmadı", "Не выполнено"],
"Nicht geprüft": ["Unverified", "Non vérifié", "No verificado", "Non verificato", "Não verificado", "Niet gecontroleerd", "Niezweryfikowane", "Doğrulanmadı", "Не проверено"],
"Nicht gespeichert": ["Not saved", "Non enregistré", "No guardado", "Non salvato", "Não salvo", "Niet opgeslagen", "Nie zapisano", "Kaydedilmedi", "Не сохранено"],
"Nicht installierte Spiele mit Spielstand ({0})": ["Not installed games with save ({0})", "Jeux non installés avec sauvegarde ({0})", "Juegos no instalados con partida ({0})", "Giochi non installati con salvataggio ({0})", "Jogos não instalados com save ({0})", "Niet-geïnstalleerde spellen met save ({0})", "Niezainstalowane gry z zapisem ({0})", "Kayıtlı yüklü olmayan oyunlar ({0})", "Неустановленные игры с сохранением ({0})"],
"Nur lokale Kopie": ["Local copy only", "Copie locale uniquement", "Solo copia local", "Solo copia locale", "Apenas cópia local", "Alleen lokale kopie", "Tylko kopia lokalna", "Yalnızca yerel kopya", "Только локальная копия"],
"Nur lokale Kopie – keine externe Sicherung.": ["Local copy only – no external backup.", "Copie locale uniquement – aucune sauvegarde externe.", "Solo copia local: no hay copia externa.", "Solo copia locale: nessun backup esterno.", "Apenas cópia local – sem backup externo.", "Alleen lokale kopie – geen externe back-up.", "Tylko kopia lokalna – brak kopii zewnętrznej.", "Yalnızca yerel kopya – harici yedek yok.", "Только локальная копия – внешней резервной копии нет."],
"Nur lokales Ziel": ["Local target only", "Cible locale uniquement", "Solo destino local", "Solo destinazione locale", "Apenas destino local", "Alleen lokaal doel", "Tylko cel lokalny", "Yalnızca yerel hedef", "Только локальная цель"],
"Nächste Seite": ["Next page", "Page suivante", "Página siguiente", "Pagina successiva", "Próxima página", "Volgende pagina", "Następna strona", "Sonraki sayfa", "Следующая страница"],
"O Zurück": ["O Back", "O Retour", "O Atrás", "O Indietro", "O Voltar", "O Terug", "O Wstecz", "O Geri", "O Назад"],
"Ohne Mindestspielzeit": ["No minimum playtime", "Sans durée de jeu minimale", "Sin tiempo mínimo de juego", "Senza tempo minimo di gioco", "Sem tempo mínimo de jogo", "Zonder minimale speelduur", "Bez minimalnego czasu gry", "Minimum oynama süresi yok", "Без минимального времени игры"],
"Plattform": ["Platform", "Plateforme", "Plataforma", "Piattaforma", "Plataforma", "Platform", "Platforma", "Platform", "Платформа"],
"Portierung": ["Transfer", "Transfert", "Transferencia", "Trasferimento", "Transferência", "Overdracht", "Transfer", "Aktarım", "Перенос"],
"Portierung anzeigen": ["Show transfer", "Afficher le transfert", "Mostrar transferencia", "Mostra trasferimento", "Mostrar transferência", "Overdracht tonen", "Pokaż transfer", "Aktarımı göster", "Показать перенос"],
"Portierung läuft … {0} %": ["Transfer running … {0} %", "Transfert en cours … {0} %", "Transferencia en curso … {0} %", "Trasferimento in corso … {0} %", "Transferência em andamento … {0} %", "Overdracht bezig … {0} %", "Transfer trwa … {0} %", "Aktarım sürüyor … {0} %", "Перенос выполняется … {0} %"],
"Protokoll konnte nicht geladen werden: {0}": ["Log could not be loaded: {0}", "Impossible de charger le journal : {0}", "No se pudo cargar el registro: {0}", "Impossibile caricare il registro: {0}", "Não foi possível carregar o log: {0}", "Logboek kon niet worden geladen: {0}", "Nie udało się wczytać dziennika: {0}", "Günlük yüklenemedi: {0}", "Не удалось загрузить журнал: {0}"],
"Prüfe die Verbindung zum Sicherungsdienst und versuche es erneut.": ["Check the connection to the backup service and try again.", "Vérifiez la connexion au service de sauvegarde et réessayez.", "Comprueba la conexión con el servicio de copias e inténtalo de nuevo.", "Controlla la connessione al servizio di backup e riprova.", "Verifique a conexão com o serviço de backup e tente novamente.", "Controleer de verbinding met de back-updienst en probeer het opnieuw.", "Sprawdź połączenie z usługą kopii i spróbuj ponownie.", "Yedekleme hizmetine bağlantıyı kontrol edip yeniden deneyin.", "Проверьте подключение к службе резервного копирования и повторите попытку."],
"Saves mit abweichender Title-ID zur installierten Version": ["Saves with a different Title ID than the installed version", "Sauvegardes avec un Title ID différent de la version installée", "Partidas con Title ID distinto a la versión instalada", "Salvataggi con Title ID diverso dalla versione installata", "Saves com Title ID diferente da versão instalada", "Saves met een andere Title-ID dan de geïnstalleerde versie", "Zapisy z innym Title ID niż zainstalowana wersja", "Yüklü sürümden farklı Title ID'li kayıtlar", "Сохранения с другим Title ID, чем у установленной версии"],
"Schlüssel": ["Key", "Clé", "Clave", "Chiave", "Chave", "Sleutel", "Klucz", "Anahtar", "Ключ"],
"Schweregrad": ["Severity", "Gravité", "Gravedad", "Gravità", "Gravidade", "Ernst", "Waga", "Önem", "Важность"],
"Seite {0} von {1}": ["Page {0} of {1}", "Page {0} sur {1}", "Página {0} de {1}", "Pagina {0} di {1}", "Página {0} de {1}", "Pagina {0} van {1}", "Strona {0} z {1}", "Sayfa {0} / {1}", "Страница {0} из {1}"],
"Sicherungen dieses Spiels": ["Backups of this game", "Sauvegardes de ce jeu", "Copias de este juego", "Backup di questo gioco", "Backups deste jogo", "Back-ups van dit spel", "Kopie tej gry", "Bu oyunun yedekleri", "Копии этой игры"],
"Sicherungsbericht": ["Backup report", "Rapport de sauvegarde", "Informe de copias", "Rapporto backup", "Relatório de backup", "Back-uprapport", "Raport kopii", "Yedekleme raporu", "Отчёт о копировании"],
"Sicherungsliste hat sich geändert – bitte Vorschau erneut öffnen.": ["The backup list has changed – please open the preview again.", "La liste des sauvegardes a changé – veuillez rouvrir l'aperçu.", "La lista de copias ha cambiado; vuelve a abrir la vista previa.", "La lista dei backup è cambiata: riapri l'anteprima.", "A lista de backups mudou – abra a prévia novamente.", "De back-uplijst is gewijzigd – open de voorvertoning opnieuw.", "Lista kopii się zmieniła – otwórz podgląd ponownie.", "Yedek listesi değişti – lütfen önizlemeyi yeniden açın.", "Список копий изменился – откройте предпросмотр заново."],
"Spiel": ["Game", "Jeu", "Juego", "Gioco", "Jogo", "Spel", "Gra", "Oyun", "Игра"],
"Spiel nicht mehr in der Liste": ["Game no longer in list", "Jeu absent de la liste", "Juego ya no está en la lista", "Gioco non più nell'elenco", "Jogo não está mais na lista", "Spel niet meer in de lijst", "Gry nie ma już na liście", "Oyun artık listede değil", "Игры больше нет в списке"],
"Spiele konnten nicht geladen werden.": ["Games could not be loaded.", "Impossible de charger les jeux.", "No se pudieron cargar los juegos.", "Impossibile caricare i giochi.", "Não foi possível carregar os jogos.", "Spellen konden niet worden geladen.", "Nie udało się wczytać gier.", "Oyunlar yüklenemedi.", "Не удалось загрузить игры."],
"Spiele-Datenbank wird von diesem Agenten nicht unterstützt.": ["Game database is not supported by this agent.", "Base de données des jeux non prise en charge par cet agent.", "Este agente no admite la base de datos de juegos.", "Database giochi non supportato da questo agente.", "Este agente não suporta o banco de dados de jogos.", "Speldatabase wordt niet ondersteund door deze agent.", "Ten agent nie obsługuje bazy gier.", "Bu aracı oyun veritabanını desteklemiyor.", "Этот агент не поддерживает базу данных игр."],
"Spielstand vorhanden": ["Save present", "Sauvegarde présente", "Partida presente", "Salvataggio presente", "Save presente", "Save aanwezig", "Zapis obecny", "Kayıt mevcut", "Сохранение есть"],
"Trotzdem speichern": ["Save anyway", "Enregistrer quand même", "Guardar de todos modos", "Salva comunque", "Salvar mesmo assim", "Toch opslaan", "Zapisz mimo to", "Yine de kaydet", "Всё равно сохранить"],
"Ungültige Sicherungs-IDs übersprungen: {0}": ["Invalid backup IDs skipped: {0}", "ID de sauvegarde invalides ignorés : {0}", "ID de copia no válidos omitidos: {0}", "ID backup non validi saltati: {0}", "IDs de backup inválidos ignorados: {0}", "Ongeldige back-up-ID's overgeslagen: {0}", "Pominięto nieprawidłowe ID kopii: {0}", "Geçersiz yedek kimlikleri atlandı: {0}", "Недопустимые ID копий пропущены: {0}"],
"Ungültige Update-Quelle": ["Invalid update source", "Source de mise à jour invalide", "Fuente de actualización no válida", "Sorgente aggiornamenti non valida", "Fonte de atualização inválida", "Ongeldige updatebron", "Nieprawidłowe źródło aktualizacji", "Geçersiz güncelleme kaynağı", "Недопустимый источник обновлений"],
"Unklarer Status – pausiert": ["Unclear status – paused", "État incertain – en pause", "Estado incierto: pausado", "Stato incerto: in pausa", "Status incerto – pausado", "Onzekere status – gepauzeerd", "Niepewny stan – wstrzymano", "Belirsiz durum – duraklatıldı", "Неясный статус – приостановлено"],
"Update läuft – andere Aktionen sind gesperrt.": ["Update running – other actions are locked.", "Mise à jour en cours – autres actions verrouillées.", "Actualización en curso: otras acciones bloqueadas.", "Aggiornamento in corso: altre azioni bloccate.", "Atualização em andamento – outras ações bloqueadas.", "Update bezig – andere acties zijn vergrendeld.", "Aktualizacja trwa – inne działania są zablokowane.", "Güncelleme sürüyor – diğer işlemler kilitli.", "Обновление выполняется – другие действия заблокированы."],
"Verbindung verloren": ["Connection lost", "Connexion perdue", "Conexión perdida", "Connessione persa", "Conexão perdida", "Verbinding verbroken", "Utracono połączenie", "Bağlantı kesildi", "Соединение потеряно"],
"Verbleibende Sicherungen nach Abgleich: {0}": ["Remaining backups after check: {0}", "Sauvegardes restantes après contrôle : {0}", "Copias restantes tras la comprobación: {0}", "Backup rimasti dopo il controllo: {0}", "Backups restantes após conferência: {0}", "Resterende back-ups na controle: {0}", "Pozostałe kopie po sprawdzeniu: {0}", "Kontrol sonrası kalan yedekler: {0}", "Оставшиеся копии после сверки: {0}"],
"Vollständige Änderungen": ["Full changes", "Modifications complètes", "Cambios completos", "Modifiche complete", "Alterações completas", "Volledige wijzigingen", "Pełne zmiany", "Tüm değişiklikler", "Все изменения"],
"Von der Automatik ausgeschlossen": ["Excluded from automation", "Exclu de l'automatique", "Excluido de la automática", "Escluso dall'automatica", "Excluído do automático", "Uitgesloten van automatiek", "Wykluczone z automatu", "Otomatikten hariç", "Исключено из автоматики"],
"Vorherige Seite": ["Previous page", "Page précédente", "Página anterior", "Pagina precedente", "Página anterior", "Vorige pagina", "Poprzednia strona", "Önceki sayfa", "Предыдущая страница"],
"Vorschau anzeigen": ["Show preview", "Afficher l'aperçu", "Mostrar vista previa", "Mostra anteprima", "Mostrar prévia", "Voorvertoning tonen", "Pokaż podgląd", "Önizlemeyi göster", "Показать предпросмотр"],
"Vorschau bereit: {0} Sicherungen werden wiederhergestellt.": ["Preview ready: {0} backups will be restored.", "Aperçu prêt : {0} sauvegardes seront restaurées.", "Vista previa lista: se restaurarán {0} copias.", "Anteprima pronta: verranno ripristinati {0} backup.", "Prévia pronta: {0} backups serão restaurados.", "Voorvertoning klaar: {0} back-ups worden hersteld.", "Podgląd gotowy: przywróconych zostanie {0} kopii.", "Önizleme hazır: {0} yedek geri yüklenecek.", "Предпросмотр готов: будет восстановлено копий: {0}."],
"Vorschau wird vorbereitet …": ["Preparing preview …", "Préparation de l'aperçu …", "Preparando vista previa …", "Preparazione anteprima …", "Preparando prévia …", "Voorvertoning voorbereiden …", "Przygotowywanie podglądu …", "Önizleme hazırlanıyor …", "Подготовка предпросмотра …"],
"Welches Profil soll gelöscht werden?": ["Which profile should be deleted?", "Quel profil doit être supprimé ?", "¿Qué perfil debe eliminarse?", "Quale profilo deve essere eliminato?", "Qual perfil deve ser excluído?", "Welk profiel moet worden verwijderd?", "Który profil ma zostać usunięty?", "Hangi profil silinsin?", "Какой профиль удалить?"],
"Wiederherstellungsbericht": ["Restore report", "Rapport de restauration", "Informe de restauración", "Rapporto ripristino", "Relatório de restauração", "Herstelrapport", "Raport przywracania", "Geri yükleme raporu", "Отчёт о восстановлении"],
"Wähle aus, welche Spielstände gesichert werden sollen. Es werden nur Titel mit Spielstand berücksichtigt, die nicht gerade laufen.": ["Choose which saves to back up. Only titles with a save that are not running are included.", "Choisissez les sauvegardes à sauvegarder. Seuls les titres avec sauvegarde non en cours sont inclus.", "Elige qué partidas guardar. Solo se incluyen títulos con partida que no estén en ejecución.", "Scegli quali salvataggi salvare. Sono inclusi solo titoli con salvataggio non in esecuzione.", "Escolha quais saves copiar. Apenas títulos com save que não estejam em execução são incluídos.", "Kies welke saves je back-upt. Alleen titels met save die niet draaien worden meegenomen.", "Wybierz zapisy do zabezpieczenia. Uwzględniane są tylko gry z zapisem, które nie są uruchomione.", "Hangi kayıtların yedekleneceğini seçin. Yalnızca çalışmayan ve kaydı olan oyunlar dâhil edilir.", "Выберите, какие сохранения копировать. Учитываются только игры с сохранением, которые не запущены."],
"X Auswahl · O Zurück": ["X Select · O Back", "X Sélectionner · O Retour", "X Seleccionar · O Atrás", "X Seleziona · O Indietro", "X Selecionar · O Voltar", "X Kiezen · O Terug", "X Wybór · O Wstecz", "X Seç · O Geri", "X Выбрать · O Назад"],
"Ziel nicht verfügbar": ["Target unavailable", "Cible indisponible", "Destino no disponible", "Destinazione non disponibile", "Destino indisponível", "Doel niet beschikbaar", "Cel niedostępny", "Hedef kullanılamıyor", "Цель недоступна"],
"Ziel unbekannt": ["Target unknown", "Cible inconnue", "Destino desconocido", "Destinazione sconosciuta", "Destino desconhecido", "Doel onbekend", "Cel nieznany", "Hedef bilinmiyor", "Цель неизвестна"],
"Ziel und Ersatzziel müssen verschieden sein.": ["Target and fallback target must be different.", "La cible et la cible de secours doivent être différentes.", "El destino y el destino de respaldo deben ser distintos.", "Destinazione e destinazione sostitutiva devono essere diverse.", "Destino e destino alternativo devem ser diferentes.", "Doel en terugvaldoel moeten verschillend zijn.", "Cel i cel zapasowy muszą być różne.", "Hedef ve yedek hedef farklı olmalıdır.", "Цель и резервная цель должны различаться."],
"Zielregion: {0}": ["Target region: {0}", "Région cible : {0}", "Región de destino: {0}", "Regione di destinazione: {0}", "Região de destino: {0}", "Doelregio: {0}", "Region docelowy: {0}", "Hedef bölge: {0}", "Целевой регион: {0}"],
"Zuletzt verbunden: {0}": ["Last connected: {0}", "Dernière connexion : {0}", "Última conexión: {0}", "Ultima connessione: {0}", "Última conexão: {0}", "Laatst verbonden: {0}", "Ostatnie połączenie: {0}", "Son bağlantı: {0}", "Последнее подключение: {0}"],
"{0} Sicherungen mit unklarem Ergebnis.": ["{0} backups with an unclear result.", "{0} sauvegardes au résultat incertain.", "{0} copias con resultado incierto.", "{0} backup con esito incerto.", "{0} backups com resultado incerto.", "{0} back-ups met onzekere uitkomst.", "{0} kopii z niepewnym wynikiem.", "{0} yedeğin sonucu belirsiz.", "Копий с неясным результатом: {0}."],
"{0} Sicherungen · geschätzt {1}": ["{0} backups · estimated {1}", "{0} sauvegardes · estimé {1}", "{0} copias · estimado {1}", "{0} backup · stimato {1}", "{0} backups · estimado {1}", "{0} back-ups · geschat {1}", "{0} kopii · szacunkowo {1}", "{0} yedek · tahmini {1}", "{0} копий · примерно {1}"],
"{0} Titel mit Spielstand": ["{0} titles with a save", "{0} titres avec sauvegarde", "{0} títulos con partida", "{0} titoli con salvataggio", "{0} títulos com save", "{0} titels met save", "{0} tytułów z zapisem", "Kayıtlı {0} oyun", "Игр с сохранением: {0}"],
"{0} Warnungen (Spiegel/Dateien)": ["{0} warnings (mirrors/files)", "{0} avertissements (miroirs/fichiers)", "{0} advertencias (espejos/archivos)", "{0} avvisi (mirror/file)", "{0} avisos (espelhos/arquivos)", "{0} waarschuwingen (mirrors/bestanden)", "{0} ostrzeżeń (lustra/pliki)", "{0} uyarı (yansıma/dosya)", "Предупреждений (зеркала/файлы): {0}"],
"{0} ausstehend": ["{0} pending", "{0} en attente", "{0} pendientes", "{0} in attesa", "{0} pendentes", "{0} in afwachting", "{0} oczekuje", "{0} bekliyor", "{0} ожидает"],
"{0} fehlgeschlagen": ["{0} failed", "{0} échoués", "{0} fallidos", "{0} falliti", "{0} falharam", "{0} mislukt", "{0} nieudanych", "{0} başarısız", "Ошибок: {0}"],
"{0} unklar": ["{0} unclear", "{0} incertains", "{0} inciertos", "{0} incerti", "{0} incertos", "{0} onzeker", "{0} niepewnych", "{0} belirsiz", "Неясно: {0}"],
"{0} verbleiben": ["{0} remaining", "{0} restantes", "{0} restantes", "{0} rimasti", "{0} restantes", "{0} resterend", "{0} pozostało", "{0} kaldı", "Осталось: {0}"],
"{0} von {1} gelöscht": ["{0} of {1} deleted", "{0} sur {1} supprimés", "{0} de {1} eliminados", "{0} di {1} eliminati", "{0} de {1} excluídos", "{0} van {1} verwijderd", "{0} z {1} usunięto", "{1} kayıttan {0} tanesi silindi", "Удалено {0} из {1}"],
"{0} wiederherzustellen": ["{0} to restore", "{0} à restaurer", "{0} a restaurar", "{0} da ripristinare", "{0} a restaurar", "{0} te herstellen", "{0} do przywrócenia", "Geri yüklenecek: {0}", "К восстановлению: {0}"],
"Übersprungen": ["Skipped", "Ignoré", "Omitido", "Saltato", "Ignorado", "Overgeslagen", "Pominięte", "Atlandı", "Пропущено"],
"Die angezeigten Daten sind möglicherweise veraltet.": ["The displayed data may be outdated.", "Les données affichées peuvent être obsolètes.", "Los datos mostrados pueden estar desactualizados.", "I dati mostrati potrebbero non essere aggiornati.", "Os dados exibidos podem estar desatualizados.", "De getoonde gegevens kunnen verouderd zijn.", "Wyświetlane dane mogą być nieaktualne.", "Gösterilen veriler güncel olmayabilir.", "Отображаемые данные могут быть устаревшими."],
}
EXTRA_TR.update({'Sicherungsliste unvollständig – bitte erneut prüfen.': ['Backup list incomplete – please check again.', 'Liste des sauvegardes incomplète – veuillez vérifier à nouveau.', 'Lista de copias incompleta: vuelve a comprobarla.', 'Elenco dei backup incompleto: controlla di nuovo.', 'Lista de backups incompleta – verifica novamente.', 'Back-uplijst onvolledig – controleer opnieuw.', 'Lista kopii zapasowych niepełna – sprawdź ponownie.', 'Yedek listesi eksik – lütfen tekrar kontrol edin.', 'Список резервных копий неполон — проверьте ещё раз.'], 'Konfiguration konnte nicht geladen werden.': ['Configuration could not be loaded.', 'Impossible de charger la configuration.', 'No se pudo cargar la configuración.', 'Impossibile caricare la configurazione.', 'Não foi possível carregar a configuração.', 'Configuratie kon niet worden geladen.', 'Nie udało się wczytać konfiguracji.', 'Yapılandırma yüklenemedi.', 'Не удалось загрузить конфигурацию.'], 'Nicht mehr vorhanden': ['No longer present', 'Plus présent', 'Ya no existe', 'Non più presente', 'Já não existe', 'Niet meer aanwezig', 'Już niedostępne', 'Artık yok', 'Больше не существует'], 'Sicherung hat sich geändert': ['Backup has changed', 'La sauvegarde a changé', 'La copia ha cambiado', 'Il backup è cambiato', 'O backup mudou', 'Back-up is gewijzigd', 'Kopia zapasowa się zmieniła', 'Yedek değişti', 'Резервная копия изменилась'], 'Löschung nicht bestätigt': ['Deletion not confirmed', 'Suppression non confirmée', 'Eliminación no confirmada', 'Eliminazione non confermata', 'Exclusão não confirmada', 'Verwijdering niet bevestigd', 'Usunięcie niepotwierdzone', 'Silme onaylanmadı', 'Удаление не подтверждено'], 'Sicherung hat sich geändert – bitte erneut prüfen.': ['Backup has changed – please check again.', 'La sauvegarde a changé – veuillez vérifier à nouveau.', 'La copia ha cambiado: vuelve a comprobarla.', 'Il backup è cambiato: controlla di nuovo.', 'O backup mudou – verifique novamente.', 'Back-up is gewijzigd – controleer opnieuw.', 'Kopia zapasowa się zmieniła – sprawdź ponownie.', 'Yedek değişti – lütfen tekrar kontrol edin.', 'Резервная копия изменилась — проверьте ещё раз.'], 'Nur interner Speicher': ['Internal storage only', 'Stockage interne uniquement', 'Solo almacenamiento interno', 'Solo memoria interna', 'Apenas armazenamento interno', 'Alleen interne opslag', 'Tylko pamięć wewnętrzna', 'Yalnızca dahili depolama', 'Только внутренняя память'], 'Nur interner Speicher – keine externe Sicherung.': ['Internal storage only – no external backup.', 'Stockage interne uniquement – pas de sauvegarde externe.', 'Solo almacenamiento interno: sin copia externa.', 'Solo memoria interna: nessun backup esterno.', 'Apenas armazenamento interno – sem backup externo.', 'Alleen interne opslag – geen externe back-up.', 'Tylko pamięć wewnętrzna – brak kopii zewnętrznej.', 'Yalnızca dahili depolama – harici yedek yok.', 'Только внутренняя память — внешних копий нет.'], 'Abgleich der verbleibenden Sicherungen nicht möglich.': ['Could not reconcile remaining backups.', 'Impossible de vérifier les sauvegardes restantes.', 'No se pudieron comprobar las copias restantes.', 'Impossibile verificare i backup rimasti.', 'Não foi possível verificar os backups restantes.', 'Resterende back-ups konden niet worden gecontroleerd.', 'Nie można zweryfikować pozostałych kopii.', 'Kalan yedekler doğrulanamadı.', 'Не удалось сверить оставшиеся копии.'], 'Konfiguration': ['Configuration', 'Configuration', 'Configuración', 'Configurazione', 'Configuração', 'Configuratie', 'Konfiguracja', 'Yapılandırma', 'Конфигурация'], 'Speicherinformationen': ['Storage information', 'Informations de stockage', 'Información de almacenamiento', 'Informazioni di archiviazione', 'Informações de armazenamento', 'Opslaginformatie', 'Informacje o pamięci', 'Depolama bilgileri', 'Сведения о памяти'], 'Keine Verbindung zum Sicherungsdienst': ['No connection to the backup service', 'Aucune connexion au service de sauvegarde', 'Sin conexión con el servicio de copias', 'Nessuna connessione al servizio di backup', 'Sem conexão com o serviço de backup', 'Geen verbinding met de back-upservice', 'Brak połączenia z usługą kopii', 'Yedekleme hizmetine bağlantı yok', 'Нет подключения к службе резервного копирования'], 'Daten sind unvollständig geladen': ['Data is not fully loaded', 'Données incomplètement chargées', 'Datos cargados de forma incompleta', 'Dati caricati in modo incompleto', 'Dados carregados de forma incompleta', 'Gegevens zijn onvolledig geladen', 'Dane wczytano niekompletnie', 'Veriler eksik yüklendi', 'Данные загружены не полностью'], 'Sicherungsstatus': ['Backup status', 'État des sauvegardes', 'Estado de las copias', 'Stato dei backup', 'Estado dos backups', 'Back-upstatus', 'Stan kopii zapasowych', 'Yedekleme durumu', 'Состояние резервного копирования'], 'Letzte externe Sicherung: {0}': ['Last external backup: {0}', 'Dernière sauvegarde externe : {0}', 'Última copia externa: {0}', 'Ultimo backup esterno: {0}', 'Último backup externo: {0}', 'Laatste externe back-up: {0}', 'Ostatnia kopia zewnętrzna: {0}', 'Son harici yedek: {0}', 'Последняя внешняя копия: {0}'], 'Keine externe Sicherung nachgewiesen.': ['No external backup verified.', 'Aucune sauvegarde externe confirmée.', 'Ninguna copia externa verificada.', 'Nessun backup esterno verificato.', 'Nenhum backup externo verificado.', 'Geen externe back-up geverifieerd.', 'Nie potwierdzono kopii zewnętrznej.', 'Doğrulanmış harici yedek yok.', 'Внешняя копия не подтверждена.'], 'Keine Mindestspielzeit': ['No minimum play time', 'Aucune durée de jeu minimale', 'Sin tiempo mínimo de juego', 'Nessuna durata minima di gioco', 'Sem tempo mínimo de jogo', 'Geen minimale speelduur', 'Brak minimalnego czasu gry', 'Minimum oynama süresi yok', 'Без минимального времени игры'], 'Auch unveränderte Spielstände werden gesichert.': ['Unchanged saves are backed up too.', 'Les sauvegardes inchangées sont aussi sauvegardées.', 'También se copian las partidas sin cambios.', 'Vengono salvati anche i salvataggi invariati.', 'Saves inalterados também são copiados.', 'Ook ongewijzigde saves worden geback-upt.', 'Kopie zapasowe obejmują też niezmienione zapisy.', 'Değişmeyen kayıtlar da yedeklenir.', 'Неизменённые сохранения тоже копируются.'], 'Speicherziel prüfen': ['Check storage target', 'Vérifier la cible de stockage', 'Comprobar destino de almacenamiento', 'Controlla destinazione di archiviazione', 'Verificar destino de armazenamento', 'Opslagdoel controleren', 'Sprawdź nośnik docelowy', 'Depolama hedefini kontrol et', 'Проверить хранилище'], 'Automatik prüfen': ['Check automation', "Vérifier l'automatisme", 'Comprobar automatización', 'Controlla automazione', 'Verificar automatização', 'Automatisering controleren', 'Sprawdź automatyzację', 'Otomasyonu kontrol et', 'Проверить автоматизацию'], 'Sicherungen konnten nicht geladen werden.': ['Backups could not be loaded.', 'Impossible de charger les sauvegardes.', 'No se pudieron cargar las copias.', 'Impossibile caricare i backup.', 'Não foi possível carregar os backups.', 'Back-ups konden niet worden geladen.', 'Nie udało się wczytać kopii zapasowych.', 'Yedekler yüklenemedi.', 'Не удалось загрузить резервные копии.'], 'Angezeigte Sicherungen sind möglicherweise veraltet.': ['Displayed backups may be outdated.', 'Les sauvegardes affichées peuvent être obsolètes.', 'Las copias mostradas pueden estar desactualizadas.', 'I backup mostrati potrebbero essere obsoleti.', 'Os backups exibidos podem estar desatualizados.', 'Getoonde back-ups zijn mogelijk verouderd.', 'Wyświetlane kopie mogą być nieaktualne.', 'Gösterilen yedekler güncel olmayabilir.', 'Показанные копии могут быть устаревшими.'], 'Historischer Prüfstatus': ['Recorded check status', 'État de vérification enregistré', 'Estado de verificación registrado', 'Stato di verifica registrato', 'Estado de verificação registado', 'Vastgelegde controlestatus', 'Zapisany stan weryfikacji', 'Kayıtlı doğrulama durumu', 'Сохранённый статус проверки'], 'Profil': ['Profile', 'Profil', 'Perfil', 'Profilo', 'Perfil', 'Profiel', 'Profil', 'Profil', 'Профиль'], 'Die Sicherung ist beschädigt – Wiederherstellen ist nicht möglich.': ['The backup is corrupted – restore is not possible.', 'La sauvegarde est corrompue – restauration impossible.', 'La copia está dañada: no se puede restaurar.', 'Il backup è danneggiato: ripristino impossibile.', 'O backup está corrompido – não é possível restaurar.', 'De back-up is beschadigd – herstellen is niet mogelijk.', 'Kopia jest uszkodzona – przywrócenie niemożliwe.', 'Yedek bozuk – geri yükleme yapılamaz.', 'Копия повреждена — восстановление невозможно.'], 'Sicherung löschen': ['Delete backup', 'Supprimer la sauvegarde', 'Eliminar copia', 'Elimina backup', 'Excluir backup', 'Back-up verwijderen', 'Usuń kopię zapasową', 'Yedeği sil', 'Удалить копию'], 'Aktives Profil': ['Active profile', 'Profil actif', 'Perfil activo', 'Profilo attivo', 'Perfil ativo', 'Actief profiel', 'Aktywny profil', 'Etkin profil', 'Активный профиль'], 'unvollständig': ['incomplete', 'incomplet', 'incompleta', 'incompleto', 'incompleta', 'onvolledig', 'niepełna', 'eksik', 'неполный'], 'Wird aktualisiert …': ['Updating …', 'Mise à jour …', 'Actualizando …', 'Aggiornamento …', 'A atualizar …', 'Bijwerken …', 'Aktualizowanie …', 'Güncelleniyor …', 'Обновление …'], 'Speichert …': ['Saving …', 'Enregistrement …', 'Guardando …', 'Salvataggio …', 'A guardar …', 'Opslaan …', 'Zapisywanie …', 'Kaydediliyor …', 'Сохранение …'], 'Eigener Wert': ['Custom value', 'Valeur personnalisée', 'Valor personalizado', 'Valore personalizzato', 'Valor personalizado', 'Eigen waarde', 'Wartość niestandardowa', 'Özel değer', 'Своё значение'], 'Wert eingeben': ['Enter value', 'Saisir la valeur', 'Introducir valor', 'Inserisci valore', 'Introduzir valor', 'Waarde invoeren', 'Wpisz wartość', 'Değer girin', 'Ввести значение'], 'Übernehmen': ['Apply', 'Appliquer', 'Aplicar', 'Applica', 'Aplicar', 'Toepassen', 'Zastosuj', 'Uygula', 'Применить'], 'Updates': ['Updates', 'Mises à jour', 'Actualizaciones', 'Aggiornamenti', 'Atualizações', 'Updates', 'Aktualizacje', 'Güncellemeler', 'Обновления'], 'Nur lesbar – Verbindung fehlt': ['Read-only – no connection', 'Lecture seule – pas de connexion', 'Solo lectura: sin conexión', 'Sola lettura: nessuna connessione', 'Apenas leitura – sem conexão', 'Alleen-lezen – geen verbinding', 'Tylko do odczytu – brak połączenia', 'Salt okunur – bağlantı yok', 'Только чтение — нет подключения'], 'Eigener Wert …': ['Custom value …', 'Valeur personnalisée …', 'Valor personalizado …', 'Valore personalizzato …', 'Valor personalizado …', 'Eigen waarde …', 'Wartość niestandardowa …', 'Özel değer …', 'Своё значение …'], 'Speicher': ['Storage', 'Stockage', 'Almacenamiento', 'Archiviazione', 'Armazenamento', 'Opslag', 'Pamięć', 'Depolama', 'Хранилище'], 'Aufbewahrung': ['Retention', 'Conservation', 'Conservación', 'Conservazione', 'Retenção', 'Bewaring', 'Przechowywanie', 'Saklama', 'Хранение'], 'Bedienung und Sprache': ['Controls and language', 'Commandes et langue', 'Controles e idioma', 'Comandi e lingua', 'Controlos e idioma', 'Bediening en taal', 'Obsługa i język', 'Kullanım ve dil', 'Управление и язык'], 'Weniger Bewegung': ['Reduce motion', 'Réduire les animations', 'Reducir movimiento', 'Riduci movimento', 'Reduzir movimento', 'Minder beweging', 'Ogranicz ruch', 'Hareketi azalt', 'Меньше движения'], 'Adresse geändert – Token muss neu eingegeben werden.': ['Address changed – token must be entered again.', 'Adresse modifiée – le jeton doit être saisi à nouveau.', 'Dirección cambiada: introduce el token de nuevo.', 'Indirizzo cambiato: inserisci di nuovo il token.', 'Endereço alterado – o token tem de ser introduzido novamente.', 'Adres gewijzigd – token moet opnieuw worden ingevoerd.', 'Adres zmieniony – token trzeba wpisać ponownie.', 'Adres değişti – belirteç yeniden girilmeli.', 'Адрес изменён — токен нужно ввести заново.'], 'Datenbank, Updates und Über': ['Database, updates and about', 'Base de données, mises à jour et à propos', 'Base de datos, actualizaciones y acerca de', 'Database, aggiornamenti e info', 'Base de dados, atualizações e sobre', 'Database, updates en over', 'Baza danych, aktualizacje i informacje', 'Veritabanı, güncellemeler ve hakkında', 'База данных, обновления и о программе'], 'Betroffen': ['Affected', 'Concerné', 'Afectado', 'Interessato', 'Afetado', 'Betrokken', 'Dotyczy', 'Etkilenen', 'Затронуто'], 'Ältere ungelesene Ereignisse wurden gekürzt ({0}).': ['Older unread events were truncated ({0}).', 'Des événements plus anciens non lus ont été tronqués ({0}).', 'Se truncaron eventos antiguos no leídos ({0}).', 'Eventi più vecchi non letti sono stati troncati ({0}).', 'Eventos antigos não lidos foram truncados ({0}).', 'Oudere ongelezen gebeurtenissen zijn ingekort ({0}).', 'Starsze nieprzeczytane zdarzenia zostały skrócone ({0}).', 'Daha eski okunmamış olaylar kısaltıldı ({0}).', 'Старые непрочитанные события сокращены ({0}).'], 'Spielstand ersetzen?': ['Replace save?', 'Remplacer la sauvegarde ?', '¿Reemplazar partida?', 'Sostituire il salvataggio?', 'Substituir save?', 'Save vervangen?', 'Zastąpić zapis?', 'Kayıt değiştirilsin mi?', 'Заменить сохранение?'], 'Ziele tauschen?': ['Swap targets?', 'Échanger les cibles ?', '¿Intercambiar destinos?', 'Scambiare le destinazioni?', 'Trocar destinos?', 'Doelen wisselen?', 'Zamienić nośniki?', 'Hedefler yer değiştirsin mi?', 'Поменять местами?'], 'Automatischer Import externer Sicherungen wird von diesem Agenten nicht unterstützt.': ['External import is not supported by this agent.', 'Import externe non pris en charge par cet agent.', 'Este agente no admite importación externa.', 'Import esterno non supportato da questo agente.', 'Importação externa não suportada por este agente.', 'Externe import wordt niet ondersteund door deze agent.', 'Import zewnetrzny nieobslugiwany przez tego agenta.', 'Harici içe aktarma bu ajan tarafından desteklenmiyor.', 'Внешний импорт не поддерживается этим агентом.'], 'Externe Sicherungen wurden geprüft; bereits vorhandene Einträge sind kein Neufund.': ['External backups were checked; existing entries are not new finds.', 'Les sauvegardes externes ont été vérifiées ; les entrées existantes ne sont pas de nouvelles trouvailles.', 'Se comprobaron las copias externas; las entradas existentes no son nuevos hallazgos.', 'I backup esterni sono stati controllati; le voci esistenti non sono nuovi ritrovamenti.', 'Os backups externos foram verificados; entradas existentes não são novas descobertas.', 'Externe back-ups zijn gecontroleerd; bestaande items zijn geen nieuwe vondsten.', 'Sprawdzono kopie zewnętrzne; istniejące wpisy nie są nowymi znaleziskami.', 'Harici yedekler kontrol edildi; mevcut kayıtlar yeni bulgu değil.', 'Внешние копии проверены; существующие записи не являются новыми находками.'], 'Neu gefundene Einträge ohne geprüfte Wiederherstellung: {0}': ['Newly found entries without verified restore: {0}', 'Nouvelles entrées sans restauration vérifiée : {0}', 'Entradas nuevas sin restauración verificada: {0}', 'Nuove voci senza ripristino verificato: {0}', 'Novas entradas sem restauração verificada: {0}', 'Nieuw gevonden items zonder geverifieerd herstel: {0}', 'Nowe wpisy bez zweryfikowanego przywrócenia: {0}', 'Doğrulanmış geri yükleme olmadan yeni bulunan kayıtlar: {0}', 'Новые записи без подтверждённого восстановления: {0}'], 'Das neue Speicherziel ist bisher als Ersatzziel eingetragen. Beide Ziele werden getauscht, damit sie verschieden bleiben.': ['New target is fallback; both targets will be swapped.', 'Nouvelle cible = secours ; les deux cibles seront échangées.', 'Nuevo destino = alternativo; ambos destinos se intercambiarán.', 'Nuova destinazione = riserva; le due destinazioni verranno scambiate.', 'Novo destino = alternativo; os dois destinos serão trocados.', 'Nieuw doel = reserve; beide doelen worden omgewisseld.', 'Nowy nosnik = zapasowy; oba nosniki zostana zamienione.', 'Yeni hedef = yedek; iki hedef değiştirilecek.', 'Новая цель — запасная; обе цели будут заменены.'], 'Ziele tauschen': ['Swap targets', 'Échanger les cibles', 'Intercambiar destinos', 'Scambia destinazioni', 'Trocar destinos', 'Doelen wisselen', 'Zamień nośniki', 'Hedefleri değiştir', 'Поменять местами'], 'Sicherung': ['Backup', 'Sauvegarde', 'Copia', 'Backup', 'Backup', 'Back-up', 'Kopia zapasowa', 'Yedek', 'Резервная копия'], 'Wiederherstellung': ['Restore', 'Restauration', 'Restauración', 'Ripristino', 'Restauro', 'Herstel', 'Przywracanie', 'Geri yükleme', 'Восстановление'], 'X Auswählen': ['X Select', 'X Sélectionner', 'X Seleccionar', 'X Seleziona', 'X Selecionar', 'X Selecteren', 'X Wybierz', 'X Seç', 'X Выбрать'], 'X Auswählen · O Zurück': ['X Select · O Back', 'X Sélectionner · O Retour', 'X Seleccionar · O Volver', 'X Seleziona · O Indietro', 'X Selecionar · O Voltar', 'X Selecteren · O Terug', 'X Wybierz · O Wróć', 'X Seç · O Geri', 'X Выбрать · O Назад'], 'L1 / R1  Menü · L2 / R2  Filter · X  Auswahl · O  Zurück · Options  Einstellungen': ['L1 / R1  Menu · L2 / R2  Filter · X  Select · O  Back · Options  Settings', 'L1 / R1  Menu · L2 / R2  Filtre · X  Sélectionner · O  Retour · Options  Réglages', 'L1 / R1  Menú · L2 / R2  Filtro · X  Seleccionar · O  Volver · Options  Ajustes', 'L1 / R1  Menu · L2 / R2  Filtro · X  Seleziona · O  Indietro · Options  Impostazioni', 'L1 / R1  Menu · L2 / R2  Filtro · X  Selecionar · O  Voltar · Options  Definições', 'L1 / R1  Menu · L2 / R2  Filter · X  Selecteren · O  Terug · Options  Instellingen', 'L1 / R1  Menu · L2 / R2  Filtr · X  Wybór · O  Wróć · Options  Ustawienia', 'L1 / R1  Menü · L2 / R2  Filtre · X  Seç · O  Geri · Options  Ayarlar', 'L1 / R1  Меню · L2 / R2  Фильтр · X  Выбор · O  Назад · Options  Настройки'], 'L1 / R1  Menü · X  Auswählen · O  Zurück': ['L1 / R1  Menu · X  Select · O  Back', 'L1 / R1  Menu · X  Sélectionner · O  Retour', 'L1 / R1  Menú · X  Seleccionar · O  Volver', 'L1 / R1  Menu · X  Seleziona · O  Indietro', 'L1 / R1  Menu · X  Selecionar · O  Voltar', 'L1 / R1  Menu · X  Selecteren · O  Terug', 'L1 / R1  Menu · X  Wybierz · O  Wróć', 'L1 / R1  Menü · X  Seç · O  Geri', 'L1 / R1  Меню · X  Выбрать · O  Назад'], 'L1 / R1  Menü · X  Auswahl · O  Zurück · Options  Einstellungen': ['L1 / R1  Menu · X  Select · O  Back · Options  Settings', 'L1 / R1  Menu · X  Sélectionner · O  Retour · Options  Réglages', 'L1 / R1  Menú · X  Seleccionar · O  Volver · Options  Ajustes', 'L1 / R1  Menu · X  Seleziona · O  Indietro · Options  Impostazioni', 'L1 / R1  Menu · X  Selecionar · O  Voltar · Options  Definições', 'L1 / R1  Menu · X  Selecteren · O  Terug · Options  Instellingen', 'L1 / R1  Menu · X  Wybór · O  Wróć · Options  Ustawienia', 'L1 / R1  Menü · X  Seç · O  Geri · Options  Ayarlar', 'L1 / R1  Меню · X  Выбор · O  Назад · Options  Настройки'], 'Vorgang aktiv': ['Operation active', 'Opération en cours', 'Operación activa', 'Operazione attiva', 'Operação ativa', 'Bewerking actief', 'Operacja w toku', 'İşlem etkin', 'Операция выполняется'], '{0} von {1} abgeschlossen': ['{0} of {1} completed', '{0} sur {1} terminés', '{0} de {1} completados', '{0} di {1} completati', '{0} de {1} concluídos', '{0} van {1} voltooid', '{0} z {1} ukończono', '{1} / {0} tamamlandı', 'Завершено {0} из {1}']})
EXTRA_TR.update({'Verbindung prüfen und Status abgleichen, bevor du wiederholst.': ['Check connection and reconcile status before retrying.', "Vérifiez la connexion et l'état avant de réessayer.", 'Comprueba la conexión y el estado antes de reintentar.', 'Controlla connessione e stato prima di riprovare.', 'Verifique a ligação e o estado antes de tentar novamente.', 'Controleer verbinding en status voordat u opnieuw probeert.', 'Sprawdź połączenie i stan przed ponowieniem.', 'Yeniden denemeden önce bağlantıyı ve durumu kontrol edin.', 'Проверьте подключение и состояние перед повтором.'], 'Ziel oder Laufwerk prüfen und erneut versuchen.': ['Check target or drive and try again.', 'Vérifiez la cible ou le lecteur et réessayez.', 'Comprueba el destino o la unidad e inténtalo de nuevo.', 'Controlla destinazione o unità e riprova.', 'Verifique o destino ou a unidade e tente novamente.', 'Controleer doel of schijf en probeer opnieuw.', 'Sprawdź nośnik lub dysk i spróbuj ponownie.', 'Hedefi veya sürücüyü kontrol edip tekrar deneyin.', 'Проверьте назначение или диск и повторите попытку.']})
EXTRA_TR.update({'Speicherplatz prüfen und erneut versuchen.': ['Check free space and try again.', "Vérifiez l'espace libre et réessayez.", 'Comprueba el espacio libre e inténtalo de nuevo.', 'Controlla lo spazio libero e riprova.', 'Verifique o espaço livre e tente novamente.', 'Controleer vrije ruimte en probeer opnieuw.', 'Sprawdź wolne miejsce i spróbuj ponownie.', 'Boş alanı kontrol edip tekrar deneyin.', 'Проверьте свободное место и повторите попытку.'], 'Status prüfen; nicht automatisch wiederholen.': ['Check status; do not retry automatically.', "Vérifiez l'état ; ne réessayez pas automatiquement.", 'Comprueba el estado; no reintentar automáticamente.', 'Controlla lo stato; non riprovare automaticamente.', 'Verifique o estado; não repetir automaticamente.', 'Controleer status; niet automatisch opnieuw proberen.', 'Sprawdź stan; nie powtarzaj automatycznie.', 'Durumu kontrol edin; otomatik tekrarlamayın.', 'Проверьте состояние; не повторяйте автоматически.'], 'Hinweis prüfen.': ['Check notice.', "Vérifiez l'avis.", 'Comprueba el aviso.', "Controlla l'avviso.", 'Verifique o aviso.', 'Controleer melding.', 'Sprawdź komunikat.', 'Bildirimi kontrol edin.', 'Проверьте уведомление.'], 'Andere Title-ID · ebenfalls {0}': ['Other title ID · also {0}', 'Autre ID de titre · aussi {0}', 'Otro ID de título · también {0}', 'Altro ID titolo · anche {0}', 'Outro ID de título · também {0}', 'Andere titel-ID · ook {0}', 'Inny identyfikator tytułu · też {0}', 'Başka başlık kimliği · ayrıca {0}', 'Другой Title-ID · также {0}'], 'Andere Title-ID · Region unbekannt': ['Other title ID · region unknown', 'Autre ID de titre · région inconnue', 'Otro ID de título · región desconocida', 'Altro ID titolo · regione sconosciuta', 'Outro ID de título · região desconhecida', 'Andere titel-ID · regio onbekend', 'Inny identyfikator tytułu · region nieznany', 'Başka başlık kimliği · bölge bilinmiyor', 'Другой Title-ID · регион неизвестен']})
EXTRA_TR.update({"+{0} weitere": ["+{0} more", "+{0} autres", "+{0} más", "+{0} altre", "+{0} mais", "+{0} meer", "+{0} więcej", "+{0} daha", "ещё +{0}"]})

for _k in ['Datenbank aktualisiert', 'Spieledatenbank nicht verfügbar.', 'Installierte Region: {0}', 'Abweichende Spielstände: {0}', 'Spielstand gelöscht', 'Löschen fehlgeschlagen', 'Zielregion', 'Aktuelle Version', 'Gelöscht: {0} Sicherungen, {1} freigegeben', 'Installierte Spiele', 'Nicht installierte Spiele', '{0} Fehler', '{0} Sicherungen · {1}', 'Bitte Status prüfen und bei Bedarf erneut versuchen.', 'Die automatische Sicherung wird vom Backend-Dienst gesteuert. Einstellungen dazu findest du unter Einstellungen.', 'Hinweis prüfen; keine Aktion erforderlich.', 'O Zurück', 'X Auswahl · O Zurück', 'Leer', 'Letzte externe Sicherung: {0}', 'Letzter externer Erfolg: {0}']: EXTRA_TR.pop(_k, None)
EXTRA_TR.update({'Wert nicht übernommen': ['Value not applied', 'Valeur non reprise', 'Valor no aplicado', 'Valore non applicato', 'Valor não aplicado', 'Waarde niet overgenomen', 'Wartość nie została przyjęta', 'Değer uygulanmadı', 'Значение не применено'], 'Zielstatus unbekannt': ['Target status unknown', 'État de la cible inconnu', 'Estado del destino desconocido', 'Stato destinazione sconosciuto', 'Estado do destino desconhecido', 'Doelstatus onbekend', 'Stan nośnika docelowego nieznany', 'Hedef durumu bilinmiyor', 'Состояние назначения неизвестно'], 'Zuletzt gültig: {0}': ['Last valid: {0}', 'Dernière valeur valide : {0}', 'Último valor válido: {0}', 'Ultimo valore valido: {0}', 'Último valor válido: {0}', 'Laatst geldig: {0}', 'Ostatnio poprawne: {0}', 'Son geçerli: {0}', 'Последнее действительное: {0}'], 'Nur {0} von {1} Sicherungen geprüft.': ['Only {0} of {1} backups checked.', 'Seules {0} sauvegardes sur {1} vérifiées.', 'Solo {0} de {1} copias comprobadas.', 'Solo {0} backup su {1} controllati.', 'Apenas {0} de {1} backups verificados.', 'Slechts {0} van {1} back-ups gecontroleerd.', 'Sprawdzono tylko {0} z {1} kopii.', '{1} yedekten yalnızca {0} tanesi kontrol edildi.', 'Проверено только {0} из {1} копий.'], 'Externe Sicherungen suchen': ['Find external backups', 'Rechercher des sauvegardes externes', 'Buscar copias externas', 'Cerca backup esterni', 'Procurar backups externos', 'Externe back-ups zoeken', 'Szukaj kopii zewnętrznych', 'Harici yedekleri ara', 'Искать внешние копии'], 'Externe Sicherungen gefunden: {0}': ['External backups found: {0}', 'Sauvegardes externes trouvées : {0}', 'Copias externas encontradas: {0}', 'Backup esterni trovati: {0}', 'Backups externos encontrados: {0}', 'Externe back-ups gevonden: {0}', 'Znaleziono kopie zewnętrzne: {0}', 'Harici yedek bulundu: {0}', 'Найдено внешних копий: {0}'], 'Keine externen Sicherungen gefunden.': ['No external backups found.', 'Aucune sauvegarde externe trouvée.', 'No se encontraron copias externas.', 'Nessun backup esterno trovato.', 'Nenhum backup externo encontrado.', 'Geen externe back-ups gevonden.', 'Nie znaleziono kopii zewnętrznych.', 'Harici yedek bulunamadı.', 'Внешние копии не найдены.'], 'Ältere geprüfte Version': ['Older verified version', 'Version vérifiée plus ancienne', 'Versión verificada anterior', 'Versione verificata precedente', 'Versão verificada mais antiga', 'Oudere geverifieerde versie', 'Starsza zweryfikowana wersja', 'Daha eski doğrulanmış sürüm', 'Более ранняя проверенная версия'], 'Letzter externer Erfolg: {0}': ['Last external success: {0}', 'Dernier succès externe : {0}', 'Último éxito externo: {0}', 'Ultimo successo esterno: {0}', 'Último sucesso externo: {0}', 'Laatste externe succes: {0}', 'Ostatni sukces zewnętrzny: {0}', 'Son harici başarı: {0}', 'Последний внешний успех: {0}']})
EXTRA_TR.update({'Letzte geprüfte Kopie': ['Last verified copy', 'Dernière copie vérifiée', 'Última copia verificada', 'Ultima copia verificata', 'Última cópia verificada', 'Laatst geverifieerde kopie', 'Ostatnia zweryfikowana kopia', 'Son doğrulanmış kopya', 'Последняя проверенная копия'], 'Nächstes Ziel': ['Next target', 'Prochaine cible', 'Próximo destino', 'Prossima destinazione', 'Próximo destino', 'Volgend doel', 'Następny nośnik', 'Sonraki hedef', 'Следующее назначение'], 'Handlungsbedarf': ['Action needed', 'Action requise', 'Acción necesaria', 'Azione necessaria', 'Ação necessária', 'Actie nodig', 'Wymagane działanie', 'İşlem gerekli', 'Требуется действие'], 'Suchen und filtern': ['Search and filter', 'Rechercher et filtrer', 'Buscar y filtrar', 'Cerca e filtra', 'Procurar e filtrar', 'Zoeken en filteren', 'Szukaj i filtruj', 'Ara ve filtrele', 'Поиск и фильтр'], 'Suchbegriff': ['Search term', 'Terme de recherche', 'Término de búsqueda', 'Termine di ricerca', 'Termo de pesquisa', 'Zoekterm', 'Szukana fraza', 'Arama terimi', 'Поисковый запрос'], 'Probleme': ['Problems', 'Problèmes', 'Problemas', 'Problemi', 'Problemas', 'Problemen', 'Problemy', 'Sorunlar', 'Проблемы'], 'Datum': ['Date', 'Date', 'Fecha', 'Data', 'Data', 'Datum', 'Data', 'Tarih', 'Дата'], 'Name': ['Name', 'Nom', 'Nombre', 'Nome', 'Nome', 'Naam', 'Nazwa', 'Ad', 'Имя'], 'Filter zurücksetzen': ['Reset filter', 'Réinitialiser le filtre', 'Restablecer filtro', 'Reimposta filtro', 'Repor filtro', 'Filter wissen', 'Wyczyść filtr', 'Filtreyi sıfırla', 'Сбросить фильтр'], 'Treffer: {0} von {1}': ['Matches: {0} of {1}', 'Résultats : {0} sur {1}', 'Coincidencias: {0} de {1}', 'Corrispondenze: {0} di {1}', 'Correspondências: {0} de {1}', 'Treffers: {0} van {1}', 'Trafienia: {0} z {1}', 'Eşleşme: {1} / {0}', 'Совпадений: {0} из {1}'], "Filter aktiv – Aktionen für alle.": ["Filter active – actions for all.", "Filtre actif – actions pour tout.", "Filtro activo – acciones para todo.", "Filtro attivo – azioni per tutti.", "Filtro ativo – ações para todos.", "Filter actief – acties voor alles.", "Filtr aktywny – akcje dla wszystkich.", "Filtre etkin – işlemler herkes için.", "Фильтр – действия для всех."], 'Ziel': ['Target', 'Cible', 'Destino', 'Destinazione', 'Destino', 'Doel', 'Cel', 'Hedef', 'Назначение'], 'Leer': ['Empty', 'Vide', 'Vacío', 'Vuoto', 'Vazio', 'Leeg', 'Puste', 'Boş', 'Пусто']})
EXTRA_TR["Portierungsdaten nicht gespeichert. Bitte erneut versuchen."] = ["Port data not saved. Please retry.", "Données de transfert non enregistrées. Réessayez.", "Datos de transferencia sin guardar. Vuelve a intentarlo.", "Dati di trasferimento non salvati. Riprova.", "Dados da transferência não guardados. Tenta novamente.", "Overdrachtsgegevens niet opgeslagen. Probeer opnieuw.", "Nie zapisano danych przenoszenia. Spróbuj ponownie.", "Aktarım verileri kaydedilmedi. Tekrar deneyin.", "Данные переноса не сохранены. Повторите попытку."]
EXTRA_TR["Portierungsdatei beschädigt"] = ["Port file damaged", "Fichier de transfert endommagé", "Archivo de transferencia dañado", "File di trasferimento danneggiato", "Arquivo de transferência danificado", "Overdrachtsbestand beschadigd", "Plik transferu uszkodzony", "Aktarım dosyası bozuk", "Файл переноса повреждён"]
EXTRA_TR["Sichern, neu beginnen"] = ["Back up, start over", "Sauver, recommencer", "Guardar, reiniciar", "Salva, ricomincia", "Guardar, recomeçar", "Opslaan, opnieuw", "Zapisz, od nowa", "Yedekle, yeniden", "Сохранить, заново"]
EXTRA_TR["Hat der Spielstand im Zielspiel funktioniert?"] = ["Did the save work in the target game?", "La sauvegarde a-t-elle fonctionné dans le jeu cible ?", "¿Funcionó la partida en el juego de destino?", "Il salvataggio ha funzionato nel gioco di destinazione?", "O jogo guardado funcionou no jogo de destino?", "Werkte de opgeslagen voortgang in het doelspel?", "Czy zapis działał w grze docelowej?", "Kayıt hedef oyunda çalıştı mı?", "Сохранение заработало в целевой игре?"]
EXTRA_TR["Inaktiv"] = ["Inactive", "Inactive", "Inactiva", "Inattiva", "Inativa", "Inactief", "Nieaktywna", "Etkin değil", "Неактивно"]
EXTRA_TR["Aktiv ({0})"] = ["Active ({0})", "Active ({0})", "Activa ({0})", "Attiva ({0})", "Ativa ({0})", "Actief ({0})", "Aktywna ({0})", "Etkin ({0})", "Активно ({0})"]
EXTRA_TR["Inaktiv ({0} nicht vorhanden)"] = ["Inactive ({0} not available)", "Inactive ({0} non détecté)", "Inactiva ({0} no disponible)", "Inattiva ({0} non presente)", "Inativa ({0} não disponível)", "Inactief ({0} niet aanwezig)", "Nieaktywna ({0} niedostępny)", "Etkin değil ({0} yok)", "Неактивно ({0} не найден)"]
EXTRA_TR["Speicherziele prüfen"] = ["Check storage targets", "Vérifier les cibles de stockage", "Comprobar destinos de almacenamiento", "Controlla destinazioni di archiviazione", "Verificar destinos de armazenamento", "Opslagdoelen controleren", "Sprawdź nośniki docelowe", "Depolama hedeflerini kontrol et", "Проверить целевые хранилища"]
EXTRA_TR["Speicherziele"] = ["Storage targets", "Cibles de stockage", "Destinos de almacenamiento", "Destinazioni di archiviazione", "Destinos de armazenamento", "Opslagdoelen", "Nośniki docelowe", "Depolama hedefleri", "Целевые хранилища"]
EXTRA_TR["Mindestens ein Speicherziel auswählen."] = ["Select at least one storage target.", "Sélectionnez au moins une cible de stockage.", "Selecciona al menos un destino de almacenamiento.", "Seleziona almeno una destinazione di archiviazione.", "Selecione pelo menos um destino de armazenamento.", "Selecteer minstens één opslagdoel.", "Wybierz co najmniej jeden nośnik docelowy.", "En az bir depolama hedefi seçin.", "Выберите хотя бы одно целевое хранилище."]
EXTRA_TR["Datenbank aktualisieren"] = ["Update database", "Mettre à jour la base de données", "Actualizar base de datos", "Aggiorna database", "Atualizar banco de dados", "Database bijwerken", "Zaktualizuj bazę danych", "Veritabanını güncelle", "Обновить базу данных"]
EXTRA_TR["Datenbank aktualisiert"] = ["Database updated", "Base de données mise à jour", "Base de datos actualizada", "Database aggiornato", "Banco de dados atualizado", "Database bijgewerkt", "Baza danych zaktualizowana", "Veritabanı güncellendi", "База данных обновлена"]
EXTRA_TR["Datenbank ist aktuell"] = ["Database is up to date", "La base de données est à jour", "La base de datos está actualizada", "Il database è aggiornato", "O banco de dados está atualizado", "Database is up-to-date", "Baza danych jest aktualna", "Veritabanı güncel", "База данных актуальна"]
EXTRA_TR["Datenbank konnte nicht aktualisiert werden"] = ["Database could not be updated", "Impossible de mettre à jour la base de données", "No se pudo actualizar la base de datos", "Impossibile aggiornare il database", "Não foi possível atualizar o banco de dados", "Database kon niet worden bijgewerkt", "Nie udało się zaktualizować bazy danych", "Veritabanı güncellenemedi", "Не удалось обновить базу данных"]
EXTRA_TR["Suchen"] = ["Search", "Rechercher", "Buscar", "Cerca", "Procurar", "Zoeken", "Szukaj", "Ara", "Искать"]
EXTRA_TR["Suche beenden"] = ["End search", "Terminer la recherche", "Finalizar búsqueda", "Termina ricerca", "Terminar pesquisa", "Zoeken beëindigen", "Zakończ wyszukiwanie", "Aramayı bitir", "Завершить поиск"]
EXTRA_TR["Sicherungen werden geladen, bitte warten"] = ["Loading backups, please wait", "Chargement des sauvegardes, veuillez patienter", "Cargando copias, espera por favor", "Caricamento backup, attendere", "A carregar backups, aguarde", "Back-ups laden, even geduld", "Wczytywanie kopii, poczekaj", "Yedekler yükleniyor, lütfen bekleyin", "Загрузка копий, подождите"]
EXTRA_TR["Bitte erst alle Spielstände vollständig sichern."] = ["Please back up all saves completely first.", "Sauvegardez d'abord toutes les sauvegardes.", "Primero guarda todas las partidas por completo.", "Prima salva tutti i salvataggi per intero.", "Primeiro guarde todos os saves por completo.", "Maak eerst een volledige back-up van alle saves.", "Najpierw zapisz wszystkie zapisy w całości.", "Önce tüm kayıtları tamamen yedekleyin.", "Сначала полностью сохраните все сохранения."]
EXTRA_TR["Kopien reparieren"] = ["Repair copies", "Réparer copies", "Reparar copias", "Ripara copie", "Reparar cópias", "Kopieen herstellen", "Napraw kopie", "Kopyaları onar", "Починить копии"]
EXTRA_TR["Datenbank nicht verfügbar"] = ["Database not available", "Base de données indisponible", "Base de datos no disponible", "Database non disponibile", "Banco de dados indisponível", "Database niet beschikbaar", "Baza danych niedostępna", "Veritabanı kullanılamıyor", "База данных недоступна"]
EXTRA_TR["Ungetestet"] = ["Untested", "Non testé", "No probado", "Non testato", "Não testado", "Niet getest", "Niesprawdzone", "Test edilmedi", "Не проверено"]
EXTRA_TR["Unterstützt"] = ["Supported", "Pris en charge", "Compatible", "Supportato", "Compatível", "Ondersteund", "Obsługiwane", "Destekleniyor", "Поддерживается"]
EXTRA_TR["Die Datenbankdatei ist ungültig. Die bisherige Datenbank bleibt erhalten."] = ["The database file is invalid. The previous database is kept.", "Le fichier de base de données est invalide. La base précédente est conservée.", "El archivo de base de datos no es válido. Se conserva la base anterior.", "Il file del database non è valido. Il database precedente viene conservato.", "O arquivo do banco de dados é inválido. O banco de dados anterior é mantido.", "Het databasebestand is ongeldig. De vorige database blijft behouden.", "Plik bazy danych jest nieprawidłowy. Poprzednia baza danych zostaje zachowana.", "Veritabanı dosyası geçersiz. Önceki veritabanı korunur.", "Файл базы данных недействителен. Предыдущая база данных сохранена."]
EXTRA_TR["Die Datenbank konnte nicht ersetzt werden. Die bisherige Datenbank bleibt erhalten."] = ["The database could not be replaced. The previous database is kept.", "La base de données n'a pas pu être remplacée. La base précédente est conservée.", "No se pudo reemplazar la base de datos. Se conserva la base anterior.", "Non è stato possibile sostituire il database. Il database precedente viene conservato.", "Não foi possível substituir o banco de dados. O banco de dados anterior é mantido.", "De database kon niet worden vervangen. De vorige database blijft behouden.", "Nie udało się zastąpić bazy danych. Poprzednia baza danych zostaje zachowana.", "Veritabanı değiştirilemedi. Önceki veritabanı korunur.", "Не удалось заменить базу данных. Предыдущая база данных сохранена."]
EXTRA_TR["Bestätige, um SaveGuard zu schließen. Starte dann das Zielspiel und lade den Spielstand. Öffne SaveGuard danach erneut und melde das Ergebnis."] = [
    "Confirm to close SaveGuard. Start the target game and load the save. Reopen SaveGuard to report the result.",
    "Confirmez pour fermer SaveGuard. Lancez le jeu cible et chargez la sauvegarde. Rouvrez SaveGuard pour indiquer le résultat.",
    "Confirma para cerrar SaveGuard. Inicia el juego de destino y carga la partida. Vuelve a abrir SaveGuard e indica el resultado.",
    "Conferma per chiudere SaveGuard. Avvia il gioco di destinazione e carica il salvataggio. Riapri SaveGuard e indica il risultato.",
    "Confirme para fechar o SaveGuard. Inicie o jogo de destino e carregue o save. Reabra o SaveGuard e informe o resultado.",
    "Bevestig om SaveGuard te sluiten. Start het doelspel en laad de save. Open SaveGuard opnieuw om het resultaat te melden.",
    "Potwierdź zamknięcie SaveGuard. Uruchom grę docelową i wczytaj zapis. Otwórz ponownie SaveGuard i zgłoś wynik.",
    "SaveGuard'ı kapatmak için onayla. Hedef oyunu başlat ve kaydı yükle. SaveGuard'ı tekrar aç ve sonucu bildir.",
    "Подтвердите выход из SaveGuard. Запустите целевую игру и загрузите сохранение. Снова откройте SaveGuard и сообщите результат."]
EXTRA_TR["Kein Start des Zielspiels erkannt."] = ["No target game launch detected.", "Aucun lancement du jeu cible détecté.", "No se detectó el inicio del juego de destino.", "Avvio del gioco di destinazione non rilevato.", "Início do jogo de destino não detectado.", "Geen start van het doelspel gedetecteerd.", "Nie wykryto uruchomienia gry docelowej.", "Hedef oyunun açıldığı algılanmadı.", "Запуск целевой игры не обнаружен."]
TR_JS = 'var EXTRA_TR = ' + json.dumps(EXTRA_TR, ensure_ascii=False, separators=(',', ':')) + ';\nfor (var __k in EXTRA_TR) { if (!translations[__k]) translations[__k] = EXTRA_TR[__k]; }\n'


AUDIT_APP = r'''function App() {
const J = import_jsx_runtime, h = J.jsx, hs = J.jsxs, F = J.Fragment;
const [languagePreference, setLanguagePreference] = (0, import_react24.useState)(() => readPreference(FileSystem));
const [systemTag, setSystemTag] = (0, import_react24.useState)(() => { try { return DeviceInfo.get().language; } catch (e) { return null; } });
const lang = resolveLanguage(languagePreference, systemTag);
const t = (key, ...values) => translate(lang, key, ...values);
const gdbHas = (m) => !data.capabilities?.methods || data.capabilities.methods.includes(m);
const messageText = (m) => localizeMessage(lang, m);
const formatBytes2 = (n) => (n === null || n === undefined || !isFinite(Number(n))) ? t("Unbekannt") : fmtBytes(n, lang);
const formatDate2 = (s) => fmtDateT(s, t, lang);
const integrity2 = (s) => t(integrity(s));
const yes = (v) => t(rawYes(v));
const destination2 = (s) => t(destination(s));
const cleanError = (e) => { let s = e && e.message ? String(e.message) : errorText(e); s = s.replace(/^-?\d+:\s*/, ""); return messageText(s); };
const jobText2 = (job) => {
if (job && job.state === "completed" && job.operation === "backup" && job.result && job.result.partial) {
const n = (job.result.backups || []).reduce((a, b) => a + ((b.failed_targets && b.failed_targets.length) || 0), 0);
return t("Teilweise") + ": " + t("Sicherung erstellt") + (n ? " · " + t("{0} fehlgeschlagen", n) : "");
}
return jobText(job);
};
const frame2 = (p) => p;
const versionSame = (a, b) => !!(a && b) && a.backup_id === b.backup_id && a.title_id === b.title_id && a.user_id === b.user_id && a.created_at === b.created_at && Number(a.size_bytes) === Number(b.size_bytes) && String(a.checksum || "") === String(b.checksum || "");
const provenExternal = (b) => {
if (!b || b.integrity_status !== "verified" || b.payload_available === false) return false;
const ext = (d) => d === "m2" || d === "usb";
if (b.mirror) return b.mirror.verified === true && ext(b.mirror.destination);
return ext(b.destination);
};
(0, import_react24.useEffect)(() => { try { Fonts.setLanguage(lang); } catch (e) {} }, [lang]);
(0, import_react24.useEffect)(() => {
const timer = setInterval(() => { try { setSystemTag(DeviceInfo.get().language); } catch (e) {} }, 5000);
return () => clearInterval(timer);
}, []);
// core state
const [tab, setTab] = (0, import_react24.useState)(0);
const [gameId, setGameId] = (0, import_react24.useState)(null);
const [backup, setBackup] = (0, import_react24.useState)(null);
const emptyData = () => ({ status: null, config: null, storage: null, storageAt: 0, games: null, backups: [], total: 0, logs: [], logsLoaded: false, logsError: "", viewKey: null, warnings: [], version: null, capabilities: null, errors: { config: "", storage: "", games: "", backups: "", lastBackup: "", status: "" }, backupsError: "", backupsErrorKey: "", backupsIncomplete: false, backupsAt: 0, lastBackup: null, lastExternal: null, lastExtScan: null });
const [data, setData] = (0, import_react24.useState)(emptyData);
const [message, setMessage] = (0, import_react24.useState)(t("Verbindung zum Sicherungsdienst wird hergestellt …"));
const [online, setOnline] = (0, import_react24.useState)(false);
const [connState, setConnState] = (0, import_react24.useState)("connecting");
const [lastOkAt, setLastOkAt] = (0, import_react24.useState)(0);
const [busy, setBusy] = (0, import_react24.useState)(false);
const [confirm, setConfirm] = (0, import_react24.useState)(null);
const [op, setOp] = (0, import_react24.useState)(null);
const [batch, setBatch] = (0, import_react24.useState)(null);
const [profile, setProfile] = (0, import_react24.useState)(null);
const [backupPage, setBackupPage] = (0, import_react24.useState)(0);
const [subTab, setSubTab] = (0, import_react24.useState)(0);
const [note, setNote] = (0, import_react24.useState)("");
const [settingsMenu, setSettingsMenu] = (0, import_react24.useState)(null);
const [settingsPanel, setSettingsPanel] = (0, import_react24.useState)(null);
const [customEdit, setCustomEdit] = (0, import_react24.useState)(null);
const [cfgStatus, setCfgStatus] = (0, import_react24.useState)({ row: "", state: "", message: "" });
const [configBusy, setConfigBusy] = (0, import_react24.useState)(false);
const [confirmPage, setConfirmPage] = (0, import_react24.useState)(0);
const [reRefreshTick, setReRefreshTick] = (0, import_react24.useState)(0);
const [reStale, setReStale] = (0, import_react24.useState)(false);
const [logDropped, setLogDropped] = (0, import_react24.useState)(0);
const [gameProfileMenu, setGameProfileMenu] = (0, import_react24.useState)(false);
const [stopRequested, setStopRequested] = (0, import_react24.useState)(false);
const [reduceMotion, setReduceMotion] = (0, import_react24.useState)(false);
try { lift.y = reduceMotion ? 0 : -3; press.y = reduceMotion ? 0 : 1; focusTransition.duration = reduceMotion ? 0 : 0.14; } catch (e) {}
const [deleteReport, setDeleteReport] = (0, import_react24.useState)(null);
const [deleteReportPage, setDeleteReportPage] = (0, import_react24.useState)(0);
const [batchReport, setBatchReport] = (0, import_react24.useState)(null);
const [batchReportPage, setBatchReportPage] = (0, import_react24.useState)(0);
const [deleteSaveReport, setDeleteSaveReport] = (0, import_react24.useState)(null);
const [gdb, setGdb] = (0, import_react24.useState)({ info: null, infoLoading: false, infoError: "" });
const gdbRef = (0, import_react24.useRef)(gdb); gdbRef.current = gdb;
const compatSyncBusy = (0, import_react24.useRef)(false);
const compatSyncAgain = (0, import_react24.useRef)(false);
const gdbUpdateRef = (0, import_react24.useRef)(false);
const [port, setPort] = (0, import_react24.useState)(null);
const portRef = (0, import_react24.useRef)(port); portRef.current = port;
const [portHidden, setPortHidden] = (0, import_react24.useState)(false);
const diskPort = (0, import_react24.useRef)(null);
const portFile = (0, import_react24.useRef)(portPath(FileSystem));
const [lastPort, setLastPort] = (0, import_react24.useState)(() => {
const st = readLastPortState(FileSystem, portFile.current);
if (st.corrupt) return undefined;
return diskPort.current = st.value;
});
const [portCorrupt, setPortCorrupt] = (0, import_react24.useState)(() => readLastPortState(FileSystem, portFile.current).corrupt);
const [portDirty, setPortDirty] = (0, import_react24.useState)(() => readLastPortState(FileSystem, portFile.current).corrupt);
const fbOffered = (0, import_react24.useRef)([]);
const portError = t("Portierungsdaten nicht gespeichert. Bitte erneut versuchen.");
const savePort = (v) => {
setLastPort(v);
try {
writeLastPort(FileSystem, portFile.current, v, diskPort.current);
diskPort.current = v;
setPortDirty(false);
return true;
} catch { setPortDirty(true); setMessage(portError); return false; }
};
const retryPort = () => {
const st = readLastPortState(FileSystem, portFile.current);
if (st.corrupt) {
diskPort.current = undefined; setPortCorrupt(true); setLastPort(undefined); setPortDirty(true);
setMessage(t("Portierungsdatei beschädigt"));
return;
}
setPortCorrupt(false);
if (lastPort === undefined) {
diskPort.current = st.value; setLastPort(st.value); setPortDirty(false); setMessage("");
return;
}
try {
if (JSON.stringify(st.value) === JSON.stringify(lastPort)) {
diskPort.current = st.value; setLastPort(st.value); setPortDirty(false);
} else if (!savePort(lastPort)) return;
setMessage("");
} catch { setMessage(portError); }
};
const recoverPortFile = () => {
try {
const src = portFile.current;
FileSystem.rename(src, src + ".corrupt-" + Date.now());
if (FileSystem.exists(src)) throw Error();
diskPort.current = null; setLastPort(null); setPortCorrupt(false); setPortDirty(false); setMessage("");
} catch (e) { setMessage(t("Nicht gespeichert")); }
};
const [reSel, setReSel] = (0, import_react24.useState)(null);
const [reChecks, setReChecks] = (0, import_react24.useState)({});
const [reRetryTick, setReRetryTick] = (0, import_react24.useState)(0);
const reChecksRef = (0, import_react24.useRef)(reChecks); reChecksRef.current = reChecks;
const emptyUpdate = () => ({ status: "idle", latest: null, changelog: "", lastCheck: null, percent: 0, error: "", installStateSaved: true, installStateError: "", installer_url: "", installer_size: 0, installer_sha256: "", installer_sums_url: "" });
const fullUpdateAsset = (payload, version) => {
const list = Array.isArray(payload) ? payload : [payload];
const release = list.find((r) => r && !r.draft && !r.prerelease && normVer(String(r.tag_name || "")) === normVer(String(version || "")));
if (!release || !Array.isArray(release.assets)) return null;
const asset = release.assets.find((a) => a && String(a.name || "").toLowerCase() === "saveguard_installer.elf");
if (!asset || !/^https?:\/\/[^\s]+$/.test(String(asset.browser_download_url || ""))) return null;
const size = Number(asset.size), digest = String(asset.digest || "").trim().toLowerCase();
const sums = release.assets.find((a) => a && String(a.name || "").toLowerCase() === "sha256sums.txt");
return { url: String(asset.browser_download_url), size: Number.isFinite(size) && size > 0 ? size : 0, sha256: /^sha256:[0-9a-f]{64}$/.test(digest) ? digest.slice(7) : "", sums_url: sums && /^https?:\/\/[^\s]+$/.test(String(sums.browser_download_url || "")) ? String(sums.browser_download_url) : "" };
};
const [upd, setUpd] = (0, import_react24.useState)(emptyUpdate);
const updRef = (0, import_react24.useRef)(upd); updRef.current = upd;
const mismatchCheckedRef = (0, import_react24.useRef)("");
const autoCompleteRef = (0, import_react24.useRef)("");
const [connection, setConnection] = (0, import_react24.useState)({ base: defaultBase, token: "" });
const [logSel, setLogSel] = (0, import_react24.useState)(null);
const [logPending, setLogPending] = (0, import_react24.useState)([]);
const [planBusy, setPlanBusy] = (0, import_react24.useState)(false);
const [showFullRelease, setShowFullRelease] = (0, import_react24.useState)(false);
const [gameOrigin, setGameOrigin] = (0, import_react24.useState)(null);
const emptyFilters = () => ({ b: { q: "", mode: "all", target: "all", sort: "date" }, g: { q: "", sort: "name" }, r: { q: "", sort: "name" } });
const [filters, setFilters] = (0, import_react24.useState)(emptyFilters);
const [filterOpen, setFilterOpen] = (0, import_react24.useState)("");
// refs
const pending2 = (0, import_react24.useRef)(false), mutation = (0, import_react24.useRef)(false), mounted = (0, import_react24.useRef)(true), operation = (0, import_react24.useRef)(null), connected = (0, import_react24.useRef)(false), lastFull = (0, import_react24.useRef)(0), queuedFull = (0, import_react24.useRef)(false), connectionRevision = (0, import_react24.useRef)(0), client = (0, import_react24.useRef)(connect(defaultBase)), cancelBatch = (0, import_react24.useRef)(false), subSel = (0, import_react24.useRef)([null, null]), subList = (0, import_react24.useRef)(null), bkListRef = (0, import_react24.useRef)(null), reListRef = (0, import_react24.useRef)(null), updBusy = (0, import_react24.useRef)(false), longClient = (0, import_react24.useRef)(connect(defaultBase, "", 180000));
const viewKey = JSON.stringify([tab, gameId || null, profile, backupPage]);
const filter = (0, import_react24.useRef)({ key: viewKey, game: null, profile: null, page: 0, tab: 0 });
filter.current = { key: viewKey, game: gameId ? { title_id: gameId } : null, profile, page: backupPage, tab };
const setSafe = (fn) => { if (mounted.current) fn(); };
const portReq = (0, import_react24.useRef)(0), reChecksEpoch = (0, import_react24.useRef)(0), reLoadingRef = (0, import_react24.useRef)(false), logPendingRef = (0, import_react24.useRef)([]), gdbReq = (0, import_react24.useRef)(0), queuedAny = (0, import_react24.useRef)(false), lastListKey = (0, import_react24.useRef)('');
const focusAfterRef = (0, import_react24.useRef)(null), gameReturnRef = (0, import_react24.useRef)(null), backupReturnRef = (0, import_react24.useRef)(null), reReturnRef = (0, import_react24.useRef)(null), offeredVersionRef = (0, import_react24.useRef)(null), pendingOfferRef = (0, import_react24.useRef)(null), lastAutoUrl = (0, import_react24.useRef)(null);
const lastGlobalKey = (0, import_react24.useRef)(''), restoreReq = (0, import_react24.useRef)(0), logDroppedRef = (0, import_react24.useRef)(0), bgRefNext = (0, import_react24.useRef)(1), reNeedAllRef = (0, import_react24.useRef)(false), lastActErrorRef = (0, import_react24.useRef)(''), cfgLastPatchRef = (0, import_react24.useRef)(null), focusTimerRef = (0, import_react24.useRef)(null), focusGenRef = (0, import_react24.useRef)(0), confirmTriggerRef = (0, import_react24.useRef)(''), prevSettingsMenuRef = (0, import_react24.useRef)(null), prevGameListRef = (0, import_react24.useRef)({ tab: 0, subTab: 0, had: false }), autoPendingRef = (0, import_react24.useRef)(false), pendingAutoRef = (0, import_react24.useRef)(null), reCheckSeq = (0, import_react24.useRef)(0), reInFlightRef = (0, import_react24.useRef)({}), pageAnimTabRef = (0, import_react24.useRef)(-1), settingsBackRef = (0, import_react24.useRef)(''), noteDraftsRef = (0, import_react24.useRef)({}), prevCustomSigRef = (0, import_react24.useRef)(''), pendingBkReturnRef = (0, import_react24.useRef)(null), pendingNoteClearRef = (0, import_react24.useRef)(null), opFocusRef = (0, import_react24.useRef)(''), gameEntrySeqRef = (0, import_react24.useRef)(0);
const liveRef = (0, import_react24.useRef)({}), gameRenderRef = (0, import_react24.useRef)(null), bkRenderRef = (0, import_react24.useRef)(null), reRenderRef = (0, import_react24.useRef)(null), reGroupsCache = (0, import_react24.useRef)({ src: null, groups: [] }), renderCtxRef = (0, import_react24.useRef)('');

const selectLanguage = (value) => {
setSettingsMenu(null);
setLanguagePreference(value);
try { writePreference(FileSystem, value); } catch (e) { setMessage(t("Sprache konnte nicht gespeichert werden")); }
};

const refresh = async (requestFull = false) => {
if (requestFull) queuedFull.current = true;
if (pending2.current || mutation.current || !mounted.current) { queuedAny.current = true; return; }
const fullRequested = queuedFull.current || Date.now() - lastFull.current >= 8000;
queuedFull.current = false;
queuedAny.current = false;
pending2.current = true;
const current = filter.current, epoch = connectionRevision.current, rpc = client.current;
const stillCurrent = () => mounted.current && epoch === connectionRevision.current;
let full = fullRequested;
let statusOk = false;
try {
let status2;
try {
status2 = await rpc("get_status");
if (!stillCurrent()) return;
if (status2.service?.api_version !== "1.0") throw new Error("API-Version 1.0 wird benötigt");
statusOk = true;
} catch (e) {
if (stillCurrent()) { connected.current = false; lastFull.current = 0; setOnline(false); setConnState("offline"); setMessage(cleanError(e)); }
return;
}
const delta = { status: status2 };
if (!connected.current) {
try {
delta.version = await rpc("get_version");
delta.capabilities = await rpc("get_capabilities");
if (delta.version.api_version !== "1.0" || delta.capabilities.api_version !== "1.0") throw new Error("Backend-Schnittstelle wird nicht unterstützt");
full = true;
} catch (e) {
if (stillCurrent()) { connected.current = false; lastFull.current = 0; setOnline(false); setConnState("offline"); setMessage(cleanError(e)); }
return;
}
}
if (!stillCurrent()) return;
const active2 = status2.active_operation;
if (operation.current || active2?.operation_id) {
operation.current = operation.current || active2.operation_id;
try {
const { operation: item } = await rpc("get_progress", { operation_id: operation.current });
if (!stillCurrent()) return;
setOp(item || null);
if (item && terminal(item.state)) {
operation.current = null; full = true;
delta.status = { ...status2, active_operation: null };
setMessage(jobText2(item));
if (item.operation === "backup" && pendingNoteClearRef.current) {
const pc = pendingNoteClearRef.current; pendingNoteClearRef.current = null;
if (item.state === "completed") {
noteDraftsRef.current[pc.key] = "";
try { if (noteKeyOf(liveRef.current.gameId, liveRef.current.profile) === pc.key) setNote(""); } catch (e) {}
}
}
if (opFocusRef.current) focusAfterRef.current = { keys: [opFocusRef.current] };
}
} catch (e) {
if (e.code === "E014") { operation.current = null; setSafe(() => setOp(null)); full = true; } else throw e;
}
}
const derr = { status: "" };
if (full) {
try { const cfg = await rpc("get_config"); delta.config = cfg.config; delta.warnings = cfg.warnings || []; derr.config = ""; } catch (e) { derr.config = cleanError(e); }
if (!stillCurrent()) return;
try { delta.storage = await rpc("get_storage_info"); delta.storageAt = Date.now(); derr.storage = ""; } catch (e) { derr.storage = cleanError(e); }
if (!stillCurrent()) return;
try { const gamesRes = await rpc("get_games"); delta._games = gamesRes.games; learnProfiles(gamesRes.users); for (const lg of (gamesRes.games || [])) learnProfiles(lg && lg.users); derr.games = ""; } catch (e) { derr.games = cleanError(e); }
if (!stillCurrent()) return;
}
const needGlobalLast = full || (current.tab === 0 && lastGlobalKey.current !== current.key) || (data.lastBackup === undefined);
if (needGlobalLast) {
try {
const lb = await rpc("get_backups", { limit: 100 });
if (!stillCurrent()) return;
const arr = lb && Array.isArray(lb.backups) ? lb.backups : [];
learnProfiles(arr);
delta.lastBackup = arr[0] || null;
delta.lastExternal = arr.find(provenExternal) || null;
const tot = lb && typeof lb.total === "number" && Number.isInteger(lb.total) && lb.total >= 0 ? lb.total : arr.length;
delta.lastExtScan = { scanned: arr.length, total: tot };
lastGlobalKey.current = current.key; derr.lastBackup = "";
} catch (e) { derr.lastBackup = cleanError(e); }
}
if (!stillCurrent()) return;
setData((old) => {
const next = { ...old, ...delta };
delete next._games;
if (delta._games !== undefined) next.games = old.games && sameJson(old.games, delta._games) ? old.games : delta._games;
next.errors = { ...(old.errors || {}), ...derr };
if (current.key === filter.current.key && !(current.tab === 2 || current.game)) next.viewKey = current.key;
return next;
});
if (full) lastFull.current = Date.now();
lastOkAtUpdate();
if (!connected.current) {
connected.current = true;
setMessage((previous) => (previous === t("Verbindung wird hergestellt …") || previous === t("Verbindung zum Sicherungsdienst wird hergestellt …") || previous === "Sicherungsdienst verbunden" || previous === t("Verbindung verloren") ? t("Sicherungsdienst verbunden") : previous));
}
setOnline(true); setConnState("connected");
if (current.key !== filter.current.key) { queuedAny.current = true; return; }
const wantList = current.tab === 2 || !!current.game;
if (wantList && (full || lastListKey.current !== current.key)) {
lastListKey.current = current.key;
const args = {};
if (current.game) args.title_id = current.game.title_id;
if (current.profile) args.user_id = current.profile;
let entries = null, listErr = "";
try { entries = await fetchAllBackups(rpc, args); }
catch (e) { listErr = cleanError(e); }
if (!stillCurrent()) return;
if (entries && current.key === filter.current.key) {
learnProfiles(entries.backups);
if (entries.incomplete) listErr = t("Sicherungsliste unvollständig – bitte erneut prüfen.");
setData((old) => ({ ...old, backups: sameJson(old.backups, entries.backups) && old.viewKey === current.key ? old.backups : entries.backups, total: entries.total, viewKey: current.key, backupsError: listErr, backupsErrorKey: listErr ? current.key : "", backupsIncomplete: !!entries.incomplete, backupsAt: Date.now(), errors: { ...(old.errors || {}), backups: listErr } }));
setBackup((old) => old && !entries.backups.some((b) => b.backup_id === old.backup_id) ? null : old);
if (pendingBkReturnRef.current && current.tab === 2 && !current.game) {
const retBk = pendingBkReturnRef.current; pendingBkReturnRef.current = null;
const ids2 = entries.backups.map((b) => b.backup_id);
let ix2 = ids2.indexOf(retBk.id);
if (ix2 < 0) ix2 = Math.min(entries.backups.length ? retBk.index : 0, Math.max(0, entries.backups.length - 1));
focusAfterRef.current = { list: "bk", index: ix2, keys: ["bkRestoreAll", "bkDeleteAll"] };
}
} else if (listErr && current.key === filter.current.key) {
setData((old) => ({ ...old, backupsError: listErr, backupsErrorKey: current.key, backupsIncomplete: false, errors: { ...(old.errors || {}), backups: listErr } }));
} else if (!entries && !listErr && current.key !== filter.current.key) queuedAny.current = true;
}
if (current.tab === 4) {
try {
const res = await rpc("get_logs", { limit: 30 });
if (stillCurrent() && current.key === filter.current.key) {
const incoming = Array.isArray(res && res.logs) ? res.logs : [];
setData((old) => {
if (!old.logsLoaded || !old.logs.length) return { ...old, logs: incoming, logsLoaded: true, logsError: "" };
const seenKey = new Set(old.logs.map((l) => logKey(l)));
const fresh = incoming.filter((l) => !seenKey.has(logKey(l)));
if (fresh.length) {
const have = new Set(logPendingRef.current.map((l) => logKey(l)));
const add = fresh.filter((l) => !have.has(logKey(l)));
if (add.length) {
const merged = add.concat(logPendingRef.current);
const LIMIT = 60;
if (merged.length > LIMIT) { logDroppedRef.current += merged.length - LIMIT; setLogDropped(logDroppedRef.current); }
logPendingRef.current = merged.slice(0, LIMIT); setLogPending(logPendingRef.current);
}
}
return { ...old, logsError: "" };
});
}
} catch (e) {
if (stillCurrent() && current.key === filter.current.key) setData((old) => ({ ...old, logsLoaded: true, logsError: cleanError(e) }));
}
}
} catch (error) {
if (stillCurrent()) {
if (statusOk) setData((old) => ({ ...old, errors: { ...(old.errors || {}), status: cleanError(error) } }));
else { connected.current = false; lastFull.current = 0; setOnline(false); setConnState("offline"); setMessage(cleanError(error)); }
}
} finally {
pending2.current = false;
if ((queuedFull.current || queuedAny.current) && !mutation.current && mounted.current) setTimeout(() => refresh(false), 0);
}
};
const lastOkAtUpdate = () => { if (mounted.current) setLastOkAt(Date.now()); };
(0, import_react24.useEffect)(() => {
mounted.current = true;
const timer = setInterval(() => refresh(false), 1200);
return () => { mounted.current = false; clearInterval(timer); };
}, []);
(0, import_react24.useEffect)(() => {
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
let saved = true, saveErr = "";
try {
const applied = String(FileSystem.readFile(UPD_DIR + "/applied.txt")).trim().split(/\r?\n/);
const sha = (applied[0] || "").trim().toLowerCase(), size2 = Number(applied[1]);
if (/^[0-9a-f]{64}$/.test(sha) && Number.isFinite(size2) && size2 > 0) {
let cur = {}; try { cur = JSON.parse(FileSystem.readFile("/data/PS5SaveGuard/install.json")); } catch (e) {}
if (!cur || typeof cur !== "object") cur = {};
FileSystem.writeFile("/data/PS5SaveGuard/install.json", JSON.stringify({ ...cur, version: pending, exfat_sha256: sha, exfat_size: size2 }) + "\n", { sync: true });
} else { saved = false; saveErr = "SHA-256 oder Größe der Installation fehlt"; }
} catch (e) { saved = false; saveErr = e && e.message ? String(e.message) : String(e); }
try { FileSystem.remove(UPD_DIR + "/applied.txt"); } catch (e) {}
if (saved) {
setSafe(() => setUpd((u) => ({ ...u, status: "installed", latest: pending, lastCheck: Date.now(), percent: 100, error: "", installStateSaved: true, installStateError: "" })));
setMessage(t(UPD_TEXT.installed));
} else {
try { FileSystem.writeFile(UPD_DIR + "/install_state_error.txt", saveErr + "\n", { sync: true }); } catch (e) {}
setSafe(() => setUpd((u) => ({ ...u, status: "installed", latest: pending, lastCheck: Date.now(), percent: 100, error: "", installStateSaved: false, installStateError: saveErr })));
setMessage(t("App gestartet, Installationsstatus nicht gespeichert.") + (saveErr ? " " + saveErr : ""));
}
} else {
try { FileSystem.remove(UPD_DIR + "/applied.txt"); } catch (e) {}
let reason = "";
try { const r = String(FileSystem.readFile(UPD_DIR + "/result.txt")); const m = /^reason=(.*)$/m.exec(r); if (m) reason = m[1].trim().slice(0, 180); } catch (e) {}
setSafe(() => setUpd((u) => ({ ...u, status: "failed", error: reason })));
}
})();
return () => { cancelled = true; };
}, []);
(0, import_react24.useEffect)(() => { refresh(false); }, [viewKey]);

const ROW_FOR_KEY = { enabled: "toggle_enabled", backup_on_game_exit: "toggle_backup_on_game_exit", backup_on_game_switch: "toggle_backup_on_game_switch", backup_on_crash: "toggle_backup_on_crash", only_changed_saves: "toggle_only_changed_saves", fallback_enabled: "toggle_fallback_enabled", minimum_playtime_minutes: "rowMinPlaytime", backup_destination: "rowDest", fallback_destination: "rowFallback", max_versions: "rowMaxVersions", keep_weekly_backup: "toggle_keep_weekly_backup", keep_monthly_backup: "toggle_keep_monthly_backup", verify_integrity: "toggle_verify_integrity", notifications: "rowNotify", logging: "toggle_logging" };
const actRaw = async (method, params = {}, configMode = false, rowId = "") => {
const fk0 = currentFocus();
const anchor = fk0 === "confirmOk" ? (confirmTriggerRef.current || fk0) : fk0;
if (configMode) {
if (configBusy || mutation.current) return false;
if (!online || updBusyNow || data.errors?.config) { const why = !online ? t("Sicherungsdienst nicht erreichbar") : updBusyNow ? t("Update läuft – andere Aktionen sind gesperrt.") : t("Konfiguration konnte nicht geladen werden."); setMessage(why); setCfgStatus({ row: rowId, state: "failed", message: why }); return false; }
if (operation.current || data.status?.active_operation) { const why = t("Bitte kurz warten, ein Vorgang läuft"); setMessage(why); setCfgStatus({ row: rowId, state: "failed", message: why }); return false; }
if (data.capabilities?.methods && !data.capabilities.methods.includes("set_config")) { const why = t("Methode vom Backend nicht unterstützt: {0}", "set_config"); setMessage(why); setCfgStatus({ row: rowId, state: "failed", message: why }); return false; }
setConfigBusy(true);
setCfgStatus({ row: rowId, state: "saving", message: "" });
mutation.current = true; setBusy(true);
const patch = params.patch || {};
try {
const result = await client.current("set_config", { patch });
const ok = !!(result && result.config && Object.keys(patch).every((k) => result.config[k] === patch[k] || (typeof patch[k] === "number" && Number(result.config[k]) === patch[k]) || sameJson(result.config[k], patch[k])));
if (ok) {
setData((old) => ({ ...old, config: result.config, warnings: result.warnings || [], errors: { ...(old.errors || {}), config: "" } }));
if (mounted.current) setCfgStatus({ row: rowId, state: "saved", message: "" });
if (result.warnings?.length) setMessage(result.warnings.map((x) => typeof x === "string" ? x : errorText(x)).join(" | "));
return true;
}
const why = t("Wert nicht übernommen");
if (mounted.current) setCfgStatus({ row: rowId, state: "failed", message: why });
setMessage(t("Nicht gespeichert") + ": " + why);
return false;
} catch (e) {
const msg = cleanError(e);
if (mounted.current) setCfgStatus({ row: rowId, state: "failed", message: msg });
setMessage(t("Nicht gespeichert") + ": " + msg);
return false;
} finally {
mutation.current = false;
if (anchor) focusAfterRef.current = { keys: [anchor] };
if (mounted.current) { setBusy(false); setConfigBusy(false); }
refresh(true);
}
}
if (!online || mutation.current || operation.current || data.status?.active_operation || updBusyNow) {
const why = !online ? t("Sicherungsdienst nicht erreichbar") : updBusyNow ? t("Update läuft – andere Aktionen sind gesperrt.") : t("Bitte kurz warten, ein Vorgang läuft");
setMessage(why); return false;
}
if (data.capabilities?.methods && !data.capabilities.methods.includes(method)) {
setMessage(t("Methode vom Backend nicht unterstützt: {0}", method)); return false;
}
mutation.current = true; setBusy(true);
setMessage(t("Vorgang wird gestartet …"));
try {
const deadline = Date.now() + 6000;
while (pending2.current && mounted.current && Date.now() < deadline) await new Promise((r) => setTimeout(r, 50));
if (!mounted.current) return false;
if (pending2.current) throw new Error("Aktualisierung dauert zu lange; bitte erneut versuchen");
if (!connected.current) throw new Error("Verbindung verloren; bitte erneut verbinden");
if (operation.current) throw new Error("Ein Vorgang läuft bereits");
const result = await client.current(method, params);
if (result && result.operation_id) {
operation.current = result.operation_id;
opFocusRef.current = anchor;
setOp({ operation_id: result.operation_id, state: "queued", progress_percent: 0 });
} else {
if (method === "delete_backup") {
const okDel = !!(result && result.deleted === true && result.backup_id === params.backup_id);
const wmsg = result && result.warnings?.length ? result.warnings.map((x) => typeof x === "string" ? x : errorText(x)).join(" | ") : "";
if (!okDel) { setMessage((result && result.deleted === false ? t("Löschung nicht bestätigt") : t("Ergebnis unbekannt")) + (wmsg ? " · " + wmsg : "")); return false; }
const retBk = backupReturnRef.current; setBackup(null); backupReturnRef.current = null; pendingBkReturnRef.current = retBk && retBk.id ? retBk : null;
setMessage(wmsg || t("Änderung gespeichert"));
return true;
}
if (result && result.config) setData((old) => ({ ...old, config: result.config, warnings: result.warnings || [] }));
setMessage(result && result.warnings?.length ? result.warnings.map((x) => typeof x === "string" ? x : errorText(x)).join(" | ") : t("Änderung gespeichert"));
}
return true;
} catch (e) {
const msg = cleanError(e);
if (e && e.code === "TIMEOUT") setMessage(t("Nicht gespeichert") + ": " + msg + " " + t("Ergebnis unbekannt; Status vor Wiederholung prüfen."));
else setMessage(msg);
return false;
} finally {
mutation.current = false;
if (anchor) focusAfterRef.current = { keys: [anchor] };
setSafe(() => setBusy(false));
refresh(true);
}
};
const act = (method, params = {}) => actRaw(method, params, false);
const patchConfig = async (key, value, row = "") => {
if (configBusy) return false;
const rowId = row || ROW_FOR_KEY[key] || (key === "backup_destination" ? "rowDest" : key === "fallback_destination" ? "rowFallback" : "");
cfgLastPatchRef.current = { key, value, row: rowId };
return actRaw("set_config", { patch: { [key]: value } }, true, rowId);
};
const patchConfigPatch = async (patch, row = "") => {
if (configBusy) return false;
const keys = Object.keys(patch || {});
const rowId = row || (keys.length ? (ROW_FOR_KEY[keys[0]] || "") : "");
cfgLastPatchRef.current = { patch, row: rowId };
return actRaw("set_config", { patch: patch || {} }, true, rowId);
};
const waitJob = async (opId, onPercent) => {
const deadline = Date.now() + 15 * 60 * 1000;
while (mounted.current && Date.now() < deadline) {
let r;
try { r = await client.current("get_progress", { operation_id: opId }); }
catch (e) { return { state: "unknown", message: cleanError(e), unknown: true }; }
const item = r && r.operation;
if (item) {
setSafe(() => setOp(item));
if (onPercent) onPercent(Number(item.progress_percent) || 0);
if (terminal(item.state)) { if (item.state === "failed" && (item.error_code === "TIMEOUT" || /timeout/i.test(String(item.message || "")))) item.unknown = true; return item; }
}
await new Promise((r2) => setTimeout(r2, 250));
}
return { state: "unknown", message: "TIMEOUT", unknown: true };
};
const planGames = (scope) => {
const seen = new Set(), out = [];
for (const g of (data.games || [])) {
if (!g || g.is_game === false || !g.has_save || g.running) continue;
if (scope === "installed" && !g.installed) continue;
if (seen.has(g.title_id)) continue;
seen.add(g.title_id); out.push({ title_id: g.title_id, name: g.name || g.title_id, platform: g.platform });
}
return out;
};
const backupPlan = { installed: planGames("installed"), all: planGames("all") };
let backupSelectDisabled = "";
const updateBatchProgress = (kind, scope, idx, total, name, itemPercent, user, measured) => {
setBatch((b) => {
const within = measured ? Math.max(0, Math.min(99, Number(itemPercent) || 0)) : 0;
const done = Math.max(0, idx - 1);
const overall = total > 0 ? Math.floor(((done + (measured ? within / 100 : 0)) / total) * 100) : 0;
const pct = Math.min(99, Math.max(b && b.kind === kind ? (b.percent || 0) : 0, overall));
return { ...(b || {}), kind, scope, name: name || "", user: user || "", index: idx, total, done, itemPercent: measured ? within : 0, itemMeasured: !!measured, percent: pct };
});
};
const finishBatchReport = (kind, scope, results, stopped) => {
const norm = results.map((r) => ({ ...r, name: r.name || r.game_name || r.title_id || r.backup_id || "–", user: r.user_id || r.user || "" }));
const ok = norm.filter((r) => r.status === "ok").length;
const skipped = norm.filter((r) => r.status === "skipped").length;
const failed = norm.filter((r) => r.status === "failed").length;
const unknown = norm.filter((r) => r.status === "unknown").length;
const pending = norm.filter((r) => r.status === "pending").length;
const rep = { kind, scope, results: norm, ok, skipped, failed, unknown, pending, partial: norm.filter(r => r.status === "partial").length, stopped: !!stopped };
setBatchReport(rep); setBatchReportPage(0);
let msg = t("Fertig: {0} erfolgreich, {1} übersprungen, {2} fehlgeschlagen", ok, skipped, failed);
if (rep.partial) msg += " · " + t("Teilweise") + ": " + rep.partial;
if (unknown) msg += " · " + t("{0} unklar", unknown);
if (pending) msg += " · " + t("{0} ausstehend", pending);
setMessage(msg);
};
const classifyUnknownError = (e) => {
const code = String((e && e.code) || "");
const why = cleanError(e);
const hay = why + " " + String((e && e.message) || "");
const conflict = code === "E011" || /e011|already active|operation_already_active|ein vorgang l(ä|ae)uft|job.*(läuft|active)/i.test(hay);
const timeout = code === "TIMEOUT" || /timeout|zeit(ü|ue)berschreitung/i.test(hay);
const net = code === "E014" || /network|fetch|offline|connection|verbindung verloren|verbindung|unknown operation/i.test(hay);
return { why, unk: conflict || timeout || net || (e && e.name === "AbortError") };
};
const runBatch = async (kind, scope) => {
if (kind === "restore_all") return;
if (!online || mutation.current || operation.current || data.status?.active_operation) { setMessage(!online ? t("Sicherungsdienst nicht erreichbar") : t("Bitte kurz warten, ein Vorgang läuft")); return; }
if (updBusyNow) { setMessage(t("Update läuft – andere Aktionen sind gesperrt.")); return; }
if (data.errors?.games) { setMessage(t("Spiele konnten nicht geladen werden.")); return; }
const plan = planGames(scope);
if (!plan.length) { setMessage(t("Keine geeigneten Spiele mit Spielstand gefunden.")); return; }
const bid = bgRefNext.current++;
mutation.current = true; cancelBatch.current = false; setStopRequested(false); setBusy(true); setBatchReport(null); setBatchReportPage(0);
setBatch({ id: bid, kind, scope, name: "", user: "", index: 0, total: plan.length, done: 0, percent: 0, itemPercent: 0, itemMeasured: false });
const results = []; let stopped = false, paused = false;
try {
const skippedRunning = (data.games || []).filter((g) => g && g.is_game !== false && g.has_save && g.running && (scope !== "installed" || g.installed)).map((g) => ({ title_id: g.title_id, name: g.name || g.title_id, platform: g.platform, user: t("Alle Profile"), status: "skipped", reason: t("Spiel läuft") }));
const deadline = Date.now() + 6000;
while (pending2.current && mounted.current && Date.now() < deadline) await new Promise((r) => setTimeout(r, 50));
if (!mounted.current) return;
if (pending2.current) throw new Error("Aktualisierung dauert zu lange; bitte erneut versuchen");
if (!connected.current) throw new Error("Verbindung verloren; bitte erneut verbinden");
for (let i = 0; i < plan.length; i++) {
if (paused) { results.push({ ...plan[i], user: t("Alle Profile"), status: "pending", reason: t("Unklarer Status – pausiert") }); continue; }
if (cancelBatch.current) { for (let j = i; j < plan.length; j++) results.push({ ...plan[j], user: t("Alle Profile"), status: "skipped", reason: t("Gestoppt") }); stopped = true; break; }
const g = plan[i];
updateBatchProgress(kind, scope, i + 1, plan.length, g.name, 0, t("Alle Profile"), false);
try {
const r = await client.current("create_backup", { title_id: g.title_id, notify: false });
const item = await waitJob(r.operation_id, (pct) => updateBatchProgress(kind, scope, i + 1, plan.length, g.name, pct, t("Alle Profile"), true));
if (item.state === "completed" && item.result && item.result.partial) results.push({ ...g, user: t("Alle Profile"), status: "partial", reason: t("Sicherung erstellt") + " · " + (item.result.backups || []).map(b => (b.failed_targets || []).map(x => destination2(x.destination)).join(", ")).join(" ") });
else if (item.state === "completed") results.push({ ...g, user: t("Alle Profile"), status: "ok" });
else if (item.state === "cancelled") results.push({ ...g, user: t("Alle Profile"), status: "skipped", reason: t("Abgebrochen") });
else if (item.unknown || item.state === "unknown") { results.push({ ...g, user: t("Alle Profile"), status: "unknown", reason: item.message || t("Ergebnis unbekannt") }); paused = true; }
else {
const code = String((item.error && item.error.code) || item.error_code || "");
const conflict = code === "E011" || /E011|already active|operation_already_active|Ein Vorgang läuft/i.test(String(item.message || ""));
results.push({ ...g, user: t("Alle Profile"), status: conflict ? "unknown" : "failed", reason: messageText(errorText(item.error || { code: item.error_code, message: item.message, message_key: item.message_key })) });
if (conflict) paused = true;
}
} catch (e) {
const { why, unk } = classifyUnknownError(e);
results.push({ ...g, user: t("Alle Profile"), status: unk ? "unknown" : "failed", reason: why });
if (unk) paused = true;
}
setSafe(() => setOp(null));
}
finishBatchReport(kind, scope, results.concat(skippedRunning), stopped);
} catch (e) {
finishBatchReport(kind, scope, results, stopped);
setMessage(cleanError(e));
} finally {
cancelBatch.current = false; mutation.current = false;
setSafe(() => { setBusy(false); setOp(null); setBatch(null); setStopRequested(false); setConfirm((c) => c && c.method === "batch_cancel" && c.batchId === bid ? null : c); });
refresh(true);
}
};
const runDeleteAll = async (plan) => {
if (!plan || !plan.ids || !plan.ids.length) { setMessage(t("Keine löschbaren Sicherungen vorhanden.")); return; }
if (!online || mutation.current || operation.current || data.status?.active_operation || updBusyNow) { setMessage(!online ? t("Sicherungsdienst nicht erreichbar") : t("Bitte kurz warten, ein Vorgang läuft")); return; }
const bid = bgRefNext.current++;
const total = plan.ids.length;
mutation.current = true; cancelBatch.current = false; setStopRequested(false); setBusy(true); setDeleteReport(null); setDeleteReportPage(0);
setBatch({ id: bid, kind: "delete_all", name: "", user: "", index: 0, total, done: 0, percent: 0, itemPercent: 0, itemMeasured: false });
let ok = 0, fail = 0, unknownN = 0, freed = 0, stopped = false, paused = false;
const errors = [], warnings = [], entries = [];
try {
const deadline = Date.now() + 6000;
while (pending2.current && mounted.current && Date.now() < deadline) await new Promise((r) => setTimeout(r, 50));
if (!mounted.current) return;
if (pending2.current) throw new Error("Aktualisierung dauert zu lange; bitte erneut versuchen");
if (!connected.current) throw new Error("Verbindung verloren; bitte erneut verbinden");
let fresh;
try { const fr = await fetchAllBackups(client.current, {}); if (fr.incomplete) throw new Error(t("Sicherungsliste unvollständig – bitte erneut prüfen.")); fresh = fr.backups; }
catch (e) { throw e; }
const freshMap = {}; for (const b of fresh) if (b && b.backup_id) freshMap[b.backup_id] = b;
const allowed = [];
for (const pb of plan.items || []) {
const id = pb.backup_id;
const f = freshMap[id];
if (!f) { entries.push({ id, name: pb.game_name || id, user: pb.user_id || "", status: "skipped", reason: t("Nicht mehr vorhanden") }); continue; }
if (f.protected) { entries.push({ id, name: f.game_name || pb.game_name || id, user: f.user_id || pb.user_id || "", status: "skipped", reason: t("Geschützt") }); continue; }
if (!versionSame(pb, f)) { entries.push({ id, name: f.game_name || pb.game_name || id, user: f.user_id || pb.user_id || "", status: "skipped", reason: t("Sicherung hat sich geändert") }); continue; }
allowed.push(f);
}
let processed = entries.length;
for (let i = 0; i < allowed.length; i++) {
const b = allowed[i];
if (paused) { entries.push({ id: b.backup_id, name: b.game_name || b.backup_id, user: b.user_id || "", status: "pending", reason: t("Unklarer Status – pausiert") }); continue; }
if (cancelBatch.current) { stopped = true; for (let j = i; j < allowed.length; j++) { const bj = allowed[j]; entries.push({ id: bj.backup_id, name: bj.game_name || bj.backup_id, user: bj.user_id || "", status: "pending", reason: t("Gestoppt") }); } break; }
setBatch((bb) => bb ? { ...bb, name: b.game_name || b.backup_id, user: b.user_id || "", index: Math.min(total, processed + 1), done: processed, percent: Math.min(99, Math.floor(processed / Math.max(1, total) * 100)) } : bb);
try {
const r = await client.current("delete_backup", { backup_id: b.backup_id });
if (r && r.deleted === true && r.backup_id === b.backup_id) {
ok++; entries.push({ id: b.backup_id, name: b.game_name || b.backup_id, user: b.user_id || "", status: "ok" });
if (b.payload_available !== false) freed += Number(b.size_bytes) || 0;
for (const x of (Array.isArray(r.warnings) ? r.warnings : [])) warnings.push({ id: b.backup_id, msg: typeof x === "string" ? x : cleanVal(x, t) });
} else {
unknownN++; entries.push({ id: b.backup_id, name: b.game_name || b.backup_id, user: b.user_id || "", status: "unknown", reason: t("Löschung nicht bestätigt") });
paused = true;
}
} catch (e) {
const { why, unk } = classifyUnknownError(e);
if (unk) { unknownN++; entries.push({ id: b.backup_id, name: b.game_name || b.backup_id, user: b.user_id || "", status: "unknown", reason: why }); paused = true; }
else { fail++; entries.push({ id: b.backup_id, name: b.game_name || b.backup_id, user: b.user_id || "", status: "failed", reason: why }); errors.push({ id: b.backup_id, msg: why }); }
}
processed++;
setBatch((bb) => bb ? { ...bb, done: processed, percent: Math.min(99, Math.floor(processed / Math.max(1, total) * 100)) } : bb);
}
let remaining = null, reconcileError = "";
try { const after = await fetchAllBackups(client.current, {}); if (after.incomplete) throw new Error(t("Sicherungsliste unvollständig – bitte erneut prüfen.")); remaining = after.backups.length; } catch (e) { remaining = null; reconcileError = cleanError(e); }
const complete = fail === 0 && unknownN === 0 && !stopped && !paused && remaining === 0 && warnings.length === 0;
setDeleteReport({ planned: total, ok, fail, unknown: unknownN, stopped, paused, skippedProtected: plan.protected || [], invalid: plan.invalid || 0, errors, warnings, freed, remaining, reconcileError, complete, entries });
setMessage(complete ? t("Alle Sicherungen gelöscht") : t("Gelöscht: {0} von {1} Sicherungen, {2} fehlgeschlagen", ok, total, fail) + (unknownN ? " · " + t("{0} unklar", unknownN) : "") + (remaining !== null ? " · " + t("{0} verbleiben", remaining) : ""));
} catch (e) {
const msg = cleanError(e);
setMessage(msg);
setDeleteReport({ planned: total, ok, fail, unknown: unknownN, stopped, paused, skippedProtected: plan.protected || [], invalid: plan.invalid || 0, errors: errors.concat([{ id: "", msg }]), warnings, freed, remaining: null, reconcileError: msg, complete: false, entries });
} finally {
cancelBatch.current = false; mutation.current = false;
setSafe(() => { setBusy(false); setBatch(null); setStopRequested(false); setConfirm((c) => c && c.method === "batch_cancel" && c.batchId === bid ? null : c); });
refresh(true);
}
};
const searchExternalBackups = async () => {
if (!online || locked || mutation.current || planBusy) { setMessage(!online ? t("Sicherungsdienst nicht erreichbar") : t("Bitte kurz warten, ein Vorgang läuft")); return; }
if (data.capabilities?.methods && !data.capabilities.methods.includes("import_backups")) { setMessage(t("Automatischer Import externer Sicherungen wird von diesem Agenten nicht unterstützt.")); return; }
mutation.current = true; setBusy(true); setMessage(t("Sicherungen werden geladen …"));
try {
const r = await client.current("import_backups");
const n = r && typeof r.imported === "number" ? r.imported : (Array.isArray(r && r.backup_ids) ? r.backup_ids.length : 0);
setMessage(n > 0 ? t("Externe Sicherungen gefunden: {0}", n) : t("Externe Sicherungen wurden geprüft; bereits vorhandene Einträge sind kein Neufund."));
} catch (e) {
if (e && (e.code === -32601 || e.code === "-32601")) setMessage(t("Automatischer Import externer Sicherungen wird von diesem Agenten nicht unterstützt."));
else setMessage(cleanError(e));
} finally { mutation.current = false; focusAfterRef.current = { keys: ["bkFindExternal"] }; setSafe(() => setBusy(false)); refresh(true); }
};
const prepareRestoreAll = async () => {
if (!online || locked || planBusy || mutation.current) { setMessage(!online ? t("Sicherungsdienst nicht erreichbar") : t("Bitte kurz warten, ein Vorgang läuft")); return; }
if (data.errors?.games) { setMessage(t("Spiele konnten nicht geladen werden.")); return; }
const reqId = ++restoreReq.current, ep = connectionRevision.current, reqKey = viewKey;
const triggerKey = currentFocus() || "bkRestoreAll";
setPlanBusy(true); mutation.current = true; setBusy(true); setMessage(t("Vorschau wird vorbereitet …"));
try {
const deadline = Date.now() + 6000;
while (pending2.current && mounted.current && Date.now() < deadline) await new Promise((r) => setTimeout(r, 50));
if (reqId !== restoreReq.current || ep !== connectionRevision.current || !mounted.current || filter.current.key !== reqKey) return;
const allRes = await fetchAllBackups(client.current, {});
if (reqId !== restoreReq.current || ep !== connectionRevision.current || !mounted.current || filter.current.key !== reqKey) return;
if (allRes.incomplete) throw new Error(t("Sicherungsliste unvollständig – bitte erneut prüfen."));
const all = allRes.backups;
const gamesRes = await client.current("get_games");
if (reqId !== restoreReq.current || ep !== connectionRevision.current || !mounted.current || filter.current.key !== reqKey) return;
const games = gamesRes.games || [];
const chosen = {}, invSeen = {}, badSeen = {}, items = [], excludedRunning = [], excludedInvalid = [];
for (const b of all) {
if (!b || !b.backup_id) continue;
const key = String(b.save_title_id || b.title_id) + "|" + String(b.user_id);
if (chosen[key]) continue;
if (b.integrity_status !== "verified" || b.payload_available === false) {
const whyBad = b.payload_available === false ? t("Datei fehlt") : t("Nicht geprüft");
if (!badSeen[key]) badSeen[key] = { backup_id: b.backup_id, reason: whyBad };
if (!invSeen[key]) { invSeen[key] = 1; excludedInvalid.push({ backup_id: b.backup_id, game_name: b.game_name || b.title_id, title_id: b.title_id, user_id: b.user_id, reason: whyBad }); }
continue;
}
chosen[key] = 1;
const g = games.find((x) => x && (x.title_id === b.title_id || (b.save_title_id && x.save_title_id === b.save_title_id)));
const item = { backup_id: b.backup_id, game_name: b.game_name || (g && g.name) || b.title_id, title_id: b.title_id, user_id: b.user_id, created_at: b.created_at || "", size_bytes: Number(b.size_bytes) || 0, checksum: b.checksum || "", destination: b.destination || "", integrity_status: b.integrity_status, payload_available: b.payload_available, olderFallback: !!badSeen[key], replaced: badSeen[key] || null };
item.save_title_id = b.save_title_id || b.title_id;
if (games.some(x => x && x.running && (x.title_id === b.title_id || (x.save_title_id || x.title_id) === item.save_title_id))) excludedRunning.push({ ...item, reason: t("Spiel läuft") });
else items.push(item);
}
const plan = { items, excludedRunning, excludedInvalid };
if (reqId !== restoreReq.current || ep !== connectionRevision.current || !mounted.current || filter.current.key !== reqKey) return;
confirmTriggerRef.current = triggerKey || "bkRestoreAll";
setConfirmPage(0);
setConfirm({ method: "restore_all", b: { backup_id: "__all__", game_name: t("Alle Spiele und Profile"), user_id: "", created_at: "" }, plan, users: [] });
setMessage(t("Vorschau bereit: {0} Sicherungen werden wiederhergestellt.", items.length));
} catch (e) { if (reqId === restoreReq.current && ep === connectionRevision.current && mounted.current) setMessage(cleanError(e)); }
finally { mutation.current = false; setSafe(() => { setBusy(false); setPlanBusy(false); }); if (ep === connectionRevision.current) refresh(true); }
};
const runRestorePlan = async (plan) => {
if (!plan || !plan.items || !plan.items.length) { setMessage(t("Keine geprüften Sicherungen gefunden.")); return; }
if (!online || mutation.current || operation.current || data.status?.active_operation || updBusyNow) { setMessage(!online ? t("Sicherungsdienst nicht erreichbar") : t("Bitte kurz warten, ein Vorgang läuft")); return; }
const bid = bgRefNext.current++;
mutation.current = true; cancelBatch.current = false; setStopRequested(false); setBusy(true); setBatchReport(null); setBatchReportPage(0);
const primary = plan.items.slice();
setBatch({ id: bid, kind: "restore_all", scope: "all", name: "", user: "", index: 0, total: primary.length, done: 0, percent: 0, itemPercent: 0, itemMeasured: false });
const results = []; let stopped = false, paused = false;
for (const x of (plan.excludedRunning || [])) results.push({ ...x, status: "skipped", reason: t("Spiel läuft") });
for (const x of (plan.excludedInvalid || [])) results.push({ ...x, status: "skipped", reason: x.reason || t("Nicht geprüft") });
try {
let latestRes;
try { latestRes = await fetchAllBackups(client.current, {}); } catch (e) { throw e; }
if (latestRes.incomplete) throw new Error(t("Sicherungsliste unvollständig – bitte erneut prüfen."));
const latest = latestRes.backups;
const map = {}; for (const b of latest) if (b && b.backup_id) map[b.backup_id] = b;
for (const it of plan.items) {
const cur = map[it.backup_id];
if (!cur || (cur.save_title_id || cur.title_id) !== it.save_title_id || cur.integrity_status !== "verified" || cur.payload_available === false || !versionSame(it, cur)) {
setMessage(t("Sicherungsliste hat sich geändert – bitte Vorschau erneut öffnen.")); return;
}
}
const gamesNow = (await client.current("get_games")).games || [];
for (let i = 0; i < primary.length; i++) {
const it = primary[i];
if (paused) { results.push({ ...it, status: "pending", reason: t("Unklarer Status – pausiert") }); continue; }
if (cancelBatch.current) { stopped = true; for (let j = i; j < primary.length; j++) results.push({ ...primary[j], status: "pending", reason: t("Gestoppt") }); break; }
const g = gamesNow.find((x) => x && x.running && (x.title_id === it.title_id || (x.save_title_id || x.title_id) === it.save_title_id));
if (g && g.running) { results.push({ ...it, status: "skipped", reason: t("Spiel läuft") }); continue; }
updateBatchProgress("restore_all", "all", i + 1, primary.length, it.game_name || it.name, 0, it.user_id || "", false);
try {
const r = await client.current("restore_backup", { backup_id: it.backup_id, user_id: it.user_id });
const item = await waitJob(r.operation_id, (pct) => updateBatchProgress("restore_all", "all", i + 1, primary.length, it.game_name || it.name, pct, it.user_id || "", true));
if (item.state === "completed") results.push({ ...it, status: "ok" });
else if (item.state === "cancelled") results.push({ ...it, status: "skipped", reason: t("Abgebrochen") });
else if (item.unknown || item.state === "unknown") { results.push({ ...it, status: "unknown", reason: item.message || t("Ergebnis unbekannt") }); paused = true; }
else {
const code = String((item.error && item.error.code) || item.error_code || "");
const conflict = code === "E011" || /E011|already active|operation_already_active|Ein Vorgang läuft/i.test(String(item.message || ""));
results.push({ ...it, status: conflict ? "unknown" : "failed", reason: messageText(errorText(item.error || { code: item.error_code, message: item.message, message_key: item.message_key })) });
if (conflict) paused = true;
}
} catch (e) {
const { why, unk } = classifyUnknownError(e);
results.push({ ...it, status: unk ? "unknown" : "failed", reason: why });
if (unk) paused = true;
}
setSafe(() => setOp(null));
}
finishBatchReport("restore_all", "all", results, stopped);
} catch (e) { setMessage(cleanError(e)); }
finally { cancelBatch.current = false; mutation.current = false; setSafe(() => { setBusy(false); setOp(null); setBatch(null); setStopRequested(false); setConfirm((c) => c && c.method === "batch_cancel" && c.batchId === bid ? null : c); }); refresh(true); }
};
const checkUpdate = async (auto) => {
const url = ((data.config || {}).update_url || "").trim() || UPD_DEFAULT_URL;
if (updBusy.current) return;
const ep = connectionRevision.current;
const keepInstalled = auto === true && updRef.current.status === "installed";
updBusy.current = true;
setSafe(() => setUpd((u) => ({ ...u, status: "checking", error: "" })));
if (auto !== true) setMessage(t(UPD_TEXT.checking));
try {
let res;
try { res = await httpGet(url, 2 * 1024 * 1024, 8000); } catch (e) { throw Object.assign(new Error("offline"), { offline: true }); }
if (!(res.status >= 200 && res.status < 300)) throw new Error("HTTP " + res.status);
let payload;
try { payload = JSON.parse(res.body); } catch (e) { throw new Error(t("Ungültige Update-Quelle")); }
const m = parseManifest(payload);
if (!m) throw new Error(t("Ungültige Update-Quelle"));
if (!mounted.current || ep !== connectionRevision.current) return;
const full = fullUpdateAsset(payload, m.latest);
const backendVer = normVer(String(data.status?.service?.backend_version || ""));
const mismatch = !!backendVer && backendVer !== APP_VERSION;
const fullAvailable = !!(full && full.url && full.size > 0);
const now = Date.now(), status = verCmp(m.latest, APP_VERSION) > 0 ? "available" : (mismatch && fullAvailable && verCmp(m.latest, APP_VERSION) >= 0 ? "available" : keepInstalled ? "installed" : "uptodate");
setSafe(() => setUpd((u) => ({ ...u, status, latest: m.latest, changelog: m.changelog, lastCheck: now, download_url: m.download_url, sha256: m.sha256, size: m.size, sums_url: m.sums_url, installer_url: full ? full.url : "", installer_size: full ? full.size : 0, installer_sha256: full ? full.sha256 : "", installer_sums_url: full ? full.sums_url : "", percent: 0, error: "" })));
if (auto !== true) setMessage(t(status === "available" ? UPD_TEXT.available : status === "installed" ? UPD_TEXT.installed : UPD_TEXT.uptodate));
let offer = false;
try { offer = FileSystem.exists(UPD_OFFER); } catch (e) {}
if (offer && status === "available") {
const offerVer = normVer(m.latest);
if (offeredVersionRef.current === offerVer) { try { FileSystem.remove(UPD_OFFER); } catch (e) {} }
else pendingOfferRef.current = { version: offerVer };
}
} catch (e) {
if (mounted.current && ep === connectionRevision.current) {
const off = !!(e && e.offline);
setUpd((u) => ({ ...u, status: off ? "no_internet" : "failed", error: off ? "" : (e && e.message ? String(e.message) : "") }));
if (auto !== true) setMessage(off ? t(UPD_TEXT.no_internet) : t(UPD_TEXT.failed) + (e && e.message ? " " + e.message : ""));
}
} finally {
updBusy.current = false;
const pend = pendingAutoRef.current;
pendingAutoRef.current = null;
if (pend && lastAutoUrl.current !== pend) { lastAutoUrl.current = pend; setTimeout(() => { checkUpdate(true); }, 200); }
if (auto !== true) focusAfterRef.current = { keys: ["updCheck"] };
}
};
const runUpdate = async () => {
const info = updRef.current;
if (updBusy.current) return;
const backendMismatch = !!normVer(String(data.status?.service?.backend_version || "")) && normVer(String(data.status?.service?.backend_version || "")) !== APP_VERSION;
const fullMode = !!(info && info.installer_url) && !!info && semver(info.latest) && (verCmp(info.latest, APP_VERSION) > 0 || backendMismatch);
const newer = !!(info && semver(info.latest) && verCmp(info.latest, APP_VERSION) > 0);
if (!info || info.status !== "available" || !semver(info.latest) || (!newer && !fullMode) || (!fullMode && !info.download_url)) { setMessage(t("Kein Update verfügbar.")); return; }
if (mutation.current || operation.current || batch || data.status?.active_operation || busy) { setMessage(t("Bitte kurz warten, ein Vorgang läuft")); return; }
const ep = connectionRevision.current;
updBusy.current = true;
let armed = false;
const phase = (status, percent) => setSafe(() => setUpd((u) => ({ ...u, status, percent: percent == null ? u.percent : percent, error: "" })));
try {
phase("checking", 0); setMessage(t(UPD_TEXT.checking));
const version = normVer(info.latest);
const assetName = fullMode ? "saveguard_installer.elf" : UPD_ASSET;
let sha = fullMode && /^[0-9a-f]{64}$/.test(info.installer_sha256 || "") ? info.installer_sha256 : (!fullMode && /^[0-9a-f]{64}$/.test(info.sha256 || "") ? info.sha256 : "");
const sumsUrl = fullMode ? (info.installer_sums_url || info.sums_url) : info.sums_url;
if (!sha && sumsUrl) {
let sr;
try { sr = await httpGet(sumsUrl, 512 * 1024, 8000); } catch (e) { throw Object.assign(new Error("offline"), { offline: true }); }
if (!(sr.status >= 200 && sr.status < 300)) throw new Error("Prüfsummen-HTTP " + sr.status);
sha = parseSums(sr.body, assetName);
}
if (!/^[0-9a-f]{64}$/.test(sha)) throw new Error(t("Prüfsumme nicht verfügbar"));
const size = Number(fullMode ? info.installer_size : info.size);
if (!(size > 0)) throw new Error(t("Dateigröße nicht verfügbar"));
try { FileSystem.mkdir(UPD_DIR, { recursive: true }); } catch (e) {}
let target = "", staged = "";
if (fullMode) staged = UPD_DIR + "/saveguard_installer.elf";
else {
try { target = await findInstalledImage(); } catch (e) { throw new Error(t("Installationspfad nicht gefunden") + ": " + (e && e.message ? e.message : e)); }
if (!target) throw new Error(t("Installationspfad nicht gefunden"));
staged = target.replace(/\.exfat$/i, "") + ".update.stage";
if (/\.exfat$/i.test(staged)) throw new Error(t("Ungültiger Bereitstellungspfad"));
}
for (const p of [UPD_DIR + "/apply.txt", UPD_DIR + "/apply.txt.tmp", UPD_DIR + "/pending.txt", UPD_DIR + "/applied.txt", UPD_DIR + "/result.txt", staged, staged + ".part", staged + ".resume", staged + ".complete"]) { try { FileSystem.remove(p); } catch (e) {} }
phase("downloading", 0); setMessage(t("Update wird heruntergeladen … {0} %", 0));
const taskId = host().network.download(fullMode ? info.installer_url : info.download_url, staged, { sha256: sha, expectedBytes: size, rejectHtml: true, resume: false, connections: 8 });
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
phase("verifying", 100); setMessage(t(UPD_TEXT.verifying));
await new Promise((r) => setTimeout(r, 400));
const applyText = (fullMode ? ["UPD2", "version=" + version, "installer=" + staged, "installer_size=" + size, "relaunch=1"] : ["UPD1", "version=" + version, "target=" + target, "staged=" + staged, "size=" + size, "relaunch=1"]).join("\n") + "\n";
FileSystem.writeFile(UPD_DIR + "/apply.txt.tmp", applyText, { sync: true });
try { FileSystem.remove(UPD_DIR + "/apply.txt"); } catch (e) {}
FileSystem.rename(UPD_DIR + "/apply.txt.tmp", UPD_DIR + "/apply.txt");
if (!fullMode) {
FileSystem.writeFile(UPD_DIR + "/pending.txt", version + "\n", { sync: true });
FileSystem.writeFile(UPD_DIR + "/applied.txt", sha + "\n" + size + "\n", { sync: true });
}
phase("installing", 100); setMessage(t(UPD_TEXT.installing));
await new Promise((r) => setTimeout(r, 300));
let res;
try { res = SelfUpdate.arm(UPD_DIR); } catch (e) { res = e && e.message ? String(e.message) : String(e); }
if (res !== true) throw new Error(typeof res === "string" && res ? res : t("Update-Updater nicht verfügbar"));
armed = true;
await new Promise((r) => setTimeout(r, 1500));
host().exit(false);
} catch (e) {
if (!armed) for (const p of [UPD_DIR + "/apply.txt", UPD_DIR + "/apply.txt.tmp", UPD_DIR + "/pending.txt", UPD_DIR + "/applied.txt"]) { try { FileSystem.remove(p); } catch (x) {} }
const offline = !!(e && e.offline);
if (mounted.current && ep === connectionRevision.current) {
setUpd((u) => ({ ...u, status: offline ? "no_internet" : "failed", error: offline ? "" : (e && e.message ? String(e.message) : String(e)) }));
setMessage(offline ? t(UPD_TEXT.no_internet) : t(UPD_TEXT.failed) + (e && e.message ? " " + e.message : ""));
}
if (!armed) updBusy.current = false;
}
};
(0, import_react24.useEffect)(() => {
const url = ((data.config || {}).update_url || "").trim() || UPD_DEFAULT_URL;
if (!data.config || lastAutoUrl.current === url) return;
const timer = setTimeout(() => {
if (updBusy.current) { pendingAutoRef.current = url; return; }
if (lastAutoUrl.current === url) return;
lastAutoUrl.current = url;
checkUpdate(true);
}, 400);
return () => clearTimeout(timer);
}, [!!data.config, data.config?.update_url]);
(0, import_react24.useEffect)(() => {
const bv = normVer(String(data.status?.service?.backend_version || ""));
if (!online || !data.config || !bv || bv === APP_VERSION || updBusy.current) return;
const key = APP_VERSION + "/" + bv + "/" + (((data.config || {}).update_url || "").trim() || UPD_DEFAULT_URL);
if (mismatchCheckedRef.current === key) return;
mismatchCheckedRef.current = key;
const timer = setTimeout(() => { if (!updBusy.current) checkUpdate(true); }, 500);
return () => clearTimeout(timer);
}, [online, !!data.config, data.config?.update_url, data.status?.service?.backend_version]);
(0, import_react24.useEffect)(() => {
if (!online || upd.status !== "available" || !upd.installer_url) return;
const bv = normVer(String(data.status?.service?.backend_version || ""));
if (!bv || bv === APP_VERSION || normVer(upd.latest) !== APP_VERSION) return;
if (updBusy.current || confirm || port || busy || batch || mutation.current || planBusy || settingsMenu || settingsPanel || customEdit || configBusy || data.status?.active_operation) return;
const key = APP_VERSION + "/" + bv;
if (autoCompleteRef.current === key) return;
const guardPath = UPD_DIR + "/auto_repair.txt";
let attempted = ""; try { attempted = String(FileSystem.readFile(guardPath)).trim(); } catch (e) {}
if (attempted === key) return;
try { FileSystem.writeFile(guardPath, key + "\n", { sync: true }); if (String(FileSystem.readFile(guardPath)).trim() !== key) return; } catch (e) { return; }
autoCompleteRef.current = key;
runUpdate();
}, [online, upd.status, upd.latest, upd.installer_url, data.status?.service?.backend_version, confirm, port, busy, batch, planBusy, settingsMenu, settingsPanel, customEdit, configBusy, data.status?.active_operation]);
(0, import_react24.useEffect)(() => {
const off = pendingOfferRef.current;
if (online && data.games && pendingPorts(lastPort).some(x => !fbOffered.current.includes(portKey(x)))) return;
if (!off || portDirty || confirm || (port && !portHidden) || busy || batch || mutation.current || planBusy || (port && port.phase === "running") || upd.status !== "available" || settingsMenu || settingsPanel || customEdit || configBusy || data.status?.active_operation) return;
if (offeredVersionRef.current === off.version) { pendingOfferRef.current = null; return; }
offeredVersionRef.current = off.version;
pendingOfferRef.current = null;
try { if (FileSystem.exists(UPD_OFFER)) FileSystem.remove(UPD_OFFER); } catch (e) {}
setConfirm({ method: "update_install", b: { backup_id: "__update__", game_name: "v" + off.version, user_id: "", created_at: "" }, users: [] });
}, [confirm, port, portHidden, portDirty, busy, batch, planBusy, upd.status, upd.latest, settingsMenu, settingsPanel, customEdit, configBusy, data.status?.active_operation]);
(0, import_react24.useEffect)(() => {
if (!online || !data.games || portDirty || confirm || port || busy || batch || planBusy || mutation.current || settingsPanel || settingsMenu || customEdit || configBusy || data.status?.active_operation) return;
let lp = pendingPorts(lastPort).find(x => !fbOffered.current.includes(portKey(x)));
if (!lp) return;
if (lp.launches === null) {
const count = data.games.find(g => g.title_id === lp.target_title_id)?.launches;
if (Number.isSafeInteger(count) && count >= 0) {
const fixed = { ...lp, launches: count };
const updated = portKey(lastPort) === portKey(lp) ? fixed : { ...lastPort, earlier: lastPort.earlier.map(x => portKey(x) === portKey(lp) ? fixed : x) };
if (!savePort(updated)) return;
lp = fixed;
}
}
fbOffered.current.push(portKey(lp));
setPort({ record: lp, backup: { backup_id: lp.backup_id, title_id: lp.backup_title_id, user_id: lp.user_id || "", game_name: lp.gn || lp.backup_title_id }, phase: "done", target: { title_id: lp.target_title_id }, result: { slots_installed: lp.slots || 0, slots_total: lp.st || 0, mirrors_skipped: lp.ms || 0, target_overwritten: !!lp.ow, snapshot_dir: lp.snapshot_dir || "" } });
}, [lastPort, online, data.games, confirm, port, busy, portDirty, batch, planBusy, settingsPanel, settingsMenu, customEdit, configBusy, data.status?.active_operation, upd.status]);
const resetConsoleState = () => {
setData(emptyData());
setGdb({ info: null, infoLoading: false, infoError: "" });
setPort(null); setPortHidden(false); setReSel(null); setReChecks({}); reChecksRef.current = {}; reLoadingRef.current = false; reChecksEpoch.current++; portReq.current++; restoreReq.current++;
logPendingRef.current = []; setLogPending([]); setLogSel(null); logDroppedRef.current = 0; setLogDropped(0);
setLastPort(null); setDeleteReport(null); setDeleteReportPage(0); setBatchReport(null); setBatchReportPage(0); setDeleteSaveReport(null);
setBackup(null); pendingBkReturnRef.current = null; setConfirm(null); setGameId(null); setProfile(null); setNote(""); setSubTab(0); setBackupPage(0); setFilters(emptyFilters()); setFilterOpen(""); setSettingsMenu(null); setSettingsPanel(null); setCustomEdit(null); setGameOrigin(null); setGameProfileMenu(false); setConfirmPage(0); setCfgStatus({ row: "", state: "", message: "" }); setStopRequested(false);
setOp(null); setBatch(null); setPlanBusy(false); setConfigBusy(false); setShowFullRelease(false); setReRefreshTick(0); reNeedAllRef.current = false;
setUpd(emptyUpdate());
setLastOkAt(0); setOnline(false); setConnState("connecting");
lastAutoUrl.current = null; offeredVersionRef.current = null; pendingOfferRef.current = null; gdbReq.current++; lastGlobalKey.current = ""; autoPendingRef.current = false; pendingAutoRef.current = null;
noteDraftsRef.current = {}; pendingNoteClearRef.current = null; subSel.current = [null, null]; gameReturnRef.current = null; backupReturnRef.current = null; reReturnRef.current = null; focusAfterRef.current = null; cfgLastPatchRef.current = null; lastActErrorRef.current = "";
focusGenRef.current++; if (focusTimerRef.current) { clearTimeout(focusTimerRef.current); focusTimerRef.current = null; }
prevSettingsMenuRef.current = null; prevGameListRef.current = { tab: 0, subTab: 0, had: false }; confirmTriggerRef.current = ""; pageAnimTabRef.current = -1; reInFlightRef.current = {}; bgRefNext.current = 1;
};
const changeConnection = (base, token) => {
if (portDirty) { setMessage(portError); return; }
if (mutation.current || operation.current || data.status?.active_operation || updBusyNow) { setMessage(t("Verbindung während eines Vorgangs nicht ändern")); return; }
connectionRevision.current++;
connected.current = false; lastFull.current = 0; pending2.current = false; queuedFull.current = false; queuedAny.current = false; lastListKey.current = ""; gdbReq.current++;
client.current = connect(base, token);
longClient.current = connect(base, token, 180000);
setConnection({ base, token });
resetConsoleState();
portFile.current = portPath(FileSystem, base);
{
const st = readLastPortState(FileSystem, portFile.current);
if (st.corrupt) {
diskPort.current = undefined; setPortCorrupt(true); setLastPort(undefined); setPortDirty(true);
} else {
diskPort.current = st.value; setPortCorrupt(false); setPortDirty(false);
if (base !== connection.base) { fbOffered.current = []; setLastPort(st.value); }
}
}
setMessage(t("Verbindung wird hergestellt …"));
refresh(true);
};
const enterText = async (options, callback) => {
try {
if (!Keyboard.available) { setMessage(t("Systemtastatur nicht verfügbar")); return; }
const r = await Keyboard.open({ ...options, title: t(options.title) });
if (r.status === "done") callback(r.text);
} catch (e) { setMessage(e.message); }
};
const enterNumber = (title, value, min, max, key) => enterText({ title, text: String(value), type: "number", maxLength: 4 }, (text) => {
if (!/^\d+$/.test(text) || Number(text) < min || Number(text) > max) { setMessage(t("Erlaubt: {0} bis {1}", min, max)); return; }
patchConfig(key, Number(text));
});
const navigate = (index) => {
if (port?.phase === "exit") return;
focusGenRef.current++; if (focusTimerRef.current) { clearTimeout(focusTimerRef.current); focusTimerRef.current = null; } focusAfterRef.current = null;
restoreReq.current++;
if (planBusy) setPlanBusy(false);
setSettingsMenu(null); setSettingsPanel(null); setCustomEdit(null); setConfirm(null); setGameProfileMenu(false); setFilterOpen("");
if (!(port && (port.phase === "running" || portHidden))) { setPort(null); setPortHidden(false); }
setReSel(null); setBackup(null); pendingBkReturnRef.current = null; setGameId(null); setProfile(null); setNote(""); setBackupPage(0); setLogSel(null); setGameOrigin(null);
if (index === 4 && tab !== 4) { logPendingRef.current = []; logDroppedRef.current = 0; setLogPending([]); setLogDropped(0); setData((old) => ({ ...old, logs: [], logsLoaded: false, logsError: "" })); }
if (index !== 4) { logPendingRef.current = []; logDroppedRef.current = 0; setLogPending([]); setLogDropped(0); }
setBackupPage(0);
if (index !== 1 || !gameView(subGames).length) focusAfterRef.current = { keys: ["navTab" + index] };
setTab(index);
};
const closeBackup = () => {
const ret = backupReturnRef.current || {};
const curIds = (data.backups || []).map((x) => x.backup_id);
let idx = curIds.indexOf(ret.id);
if (idx < 0) idx = Math.min(typeof ret.index === "number" ? ret.index : 0, Math.max(0, curIds.length - 1));
focusAfterRef.current = { list: "bk", index: idx, keys: ["bkRestoreAll", "bkDeleteAll"] };
setBackup(null);
};
const closeRe = () => {
const ret = reReturnRef.current || {};
let idx = (reView || []).findIndex((g) => g.installed.title_id === ret.id);
if (idx < 0) idx = Math.min(ret.index || 0, Math.max(0, (reView || []).length - 1));
focusAfterRef.current = { list: "re", index: idx, keys: ["reRefresh", "reRollback"] };
setReSel(null);
};
const closeGame = () => {
if (gameId) noteDraftsRef.current[noteKeyOf(gameId, profile)] = note;
const origin = gameOrigin;
const list = (origin && origin.subTab === 1 ? notInstalledGames : installedGames) || [];
let idx = list.findIndex((g) => g.title_id === gameId);
if (idx < 0) idx = 0;
if (list.length) focusAfterRef.current = { list: "games", index: idx, keys: ["backupAll", "gameFilterOpen"] };
setGameProfileMenu(false);
setGameId(null); setBackup(null); setBackupPage(0);
if (origin) { if (typeof origin.profile === "string" || origin.profile === null) setProfile(origin.profile); if (origin.subTab === 0 || origin.subTab === 1) setSubTab(origin.subTab); }
setGameOrigin(null);
};
const closeFilter = (clearName) => {
const which = filterOpen;
if (!which) return false;
const opener = which === "g" ? "gameFilterOpen" : which === "b" ? "bkFilterOpen" : "reFilterOpen";
if (clearName) setFilters((old) => which === "g" ? { ...old, g: { ...old.g, q: "" } } : which === "b" ? { ...old, b: { ...old.b, q: "" } } : { ...old, r: { ...(old.r || { q: "", sort: "name" }), q: "" } });
setFilterOpen("");
focusAfterRef.current = { keys: [opener] };
return true;
};
const back = () => {
if (confirm) { const trig = confirmTriggerRef.current; setConfirm(null); setConfirmPage(0); setMessage(""); if (trig) focusAfterRef.current = { keys: [trig] }; return true; }
if (port && !portHidden) { if (port.phase === "running" || port.phase === "exit") return true; setPort(null); return true; }
if (logSel) { setLogSel(null); focusAfterRef.current = { keys: ["log_" + logSel.uid] }; return true; }
if (customEdit) { settingsBackRef.current = "opt_" + customEdit.row + "_custom"; setCustomEdit(null); return true; }
if (settingsMenu) { setSettingsMenu(null); return true; }
if (settingsPanel) { const p = settingsPanel; setSettingsPanel(null); focusAfterRef.current = { keys: [p === "gamedb" ? "rowPanelGamedb" : p === "updates" ? "rowPanelUpdates" : "rowPanelAbout"] }; return true; }
if (gameProfileMenu) { setGameProfileMenu(false); focusAfterRef.current = { keys: ["gameProfile"] }; return true; }
if (backup) { closeBackup(); return true; }
if (gameId) { closeGame(); return true; }
if (reSel) { closeRe(); return true; }
if (filterOpen) { closeFilter(false); return true; }
if (tab !== 0) { navigate(0); return true; }
return false;
};
const switchSub = (v) => { if (v === subTab) return; setSubTab(v); setBackup(null); const next = v === 0 ? gameView(installedGames) : gameView(notInstalledGames); focusAfterRef.current = { list: next.length ? "games" : null, index: 0, keys: ["gameFilterOpen"] }; };
const openGame = (g) => {
setGameOrigin({ subTab, profile, titleId: g.title_id });
setGameId(g.title_id);
setNote(noteDraftsRef.current[noteKeyOf(g.title_id, null)] || ""); setProfile(null); setBackupPage(0); setBackup(null); focusAfterRef.current = { keys: ["gameBack"] };
if (tab !== 1) setTab(1);
};
const openSettingsAt = (rowKey, panel) => {
navigate(5);
if (panel) setSettingsPanel(panel); else setSettingsPanel(null);
focusAfterRef.current = { keys: [rowKey] };
};
const currentFocus = () => manager.focused?.props?.focusKey || "";
const confirmAction = (method, b) => { confirmTriggerRef.current = currentFocus(); setConfirmPage(0); setConfirm({ method, b, users: [] }); };
const openConfirm = (c) => { const f = currentFocus(); if (f) confirmTriggerRef.current = f; setConfirmPage(0); setConfirm(c); };
const onAction = (action) => {
if (confirm || (port && !portHidden)) return false;
if (tab === 1 && !gameId && !backup && !gameProfileMenu && action === "l2") { switchSub(0); return true; }
if (tab === 1 && !gameId && !backup && !gameProfileMenu && action === "r2") { switchSub(1); return true; }
if (action === "l1") { navigate((tab - 1 + tabs.length) % tabs.length); return true; }
if (action === "r1") { navigate((tab + 1) % tabs.length); return true; }
if (action === "options") { if (tab !== 5) navigate(5); return true; }
return false;
};

// derived
const status = data.status, config = data.config, counts = status?.backups?.counts || {};
const active = op && !terminal(op.state) ? op : status?.active_operation;
const updBusyNow = upd.status === "downloading" || upd.status === "verifying" || upd.status === "installing";
const locked = !!(busy || active || !online || updBusyNow);
const viewReady = data.viewKey === viewKey;
const selected = backup && viewReady ? data.backups.find((b) => b.backup_id === backup.backup_id) : null;
const visibleGames = (data.games || []).filter((g) => g && g.has_save && g.is_game !== false);
const installedGames = visibleGames.filter((g) => g.installed);
const notInstalledGames = visibleGames.filter((g) => !g.installed);
const subGames = subTab === 0 ? installedGames : notInstalledGames;
const savedGameCount = new Set((data.games || []).filter((g) => g && g.is_game !== false && (g.backup_count || 0) > 0).map((g) => g.concept_id || g.title_id)).size;
const fullBackupReady = (() => {
if (!data.games) return false;
for (const g of data.games) {
if (!g || g.is_game === false || !g.has_save) continue;
const users = Array.isArray(g.users) && g.users.length ? g.users : [g];
for (const u of users) {
const cnt = Number(u.backup_count);
const has = !!u.last_backup_id || (Number.isFinite(cnt) && cnt > 0);
const integ = u.last_backup_integrity;
if (!has || (integ && integ !== "verified")) return false;
}
}
return true;
})();
const fullBackupMessage = t("Bitte erst alle Spielstände vollständig sichern.");
const gameLive = gameId ? (data.games || []).find((g) => g.title_id === gameId) || null : null;
const gameMissing = !!gameId && !!data.games && !gameLive;
const game = gameLive;
const updVer = upd.latest ? String(upd.latest).replace(/^v/, "") : "";
const updText = t(UPD_TEXT[upd.status] || UPD_TEXT.idle);
const updStatusText = upd.status === "downloading" ? t("Update wird heruntergeladen … {0} %", upd.percent || 0) : updText;
const updLocked = !!(busy || active || updBusyNow);
backupSelectDisabled = !online ? t("Sicherungsdienst nicht erreichbar") : updBusyNow ? t("Update läuft – andere Aktionen sind gesperrt.") : locked ? t("Bitte kurz warten, ein Vorgang läuft") : (!backupPlan.all.length ? t("Keine geeigneten Spiele mit Spielstand gefunden.") : "");
const modalOpen = !!(confirm || (port && !portHidden));
const offline = connState === "offline";
const scrollKey = tab + ":" + (reSel || "") + ":" + (backup ? backup.backup_id : "") + ":" + (gameId || "") + ":" + (profile || "") + ":" + (logSel ? logSel.uid : "") + ":" + (backupPage || 0) + (tab === 5 ? ":" + connectionRevision.current + !!config : "");
// Reanchor after the settings list shrinks on reset or grows on reconnect.
(0, import_react24.useEffect)(() => {
if (tab === 5 && connectionRevision.current > 0) focusAfterRef.current = { keys: ["rowPanelGamedb"] };
}, [connectionRevision.current, !!config]);
const lastBk = data.lastBackup || null;
const storage = data.storage;
const errors = data.errors || {};
const dataIncomplete = !!(errors.config || errors.storage || errors.games || errors.backups || errors.lastBackup || errors.status);
const listErrorActive = !!(data.backupsError && data.backupsErrorKey === viewKey);
const selDest = (config && config.backup_destination) || storage?.preferred_destination || storage?.active_destination || "";
const selDestInfo = selDest ? storage?.destinations?.[selDest] : null;
const activeDest = storage?.active_destination || null;
const activeDestInfo = activeDest ? storage?.destinations?.[activeDest] : null;
const activeDestUsable = !!(activeDest && activeDestInfo && activeDestInfo.available && activeDestInfo.writable);
const isExternalTarget = (id) => id === "m2" || id === "usb";
const externalActive = !!(isExternalTarget(activeDest) && activeDestInfo && activeDestInfo.available && activeDestInfo.writable);
const externalUnavailableText = t("Kein externes Ziel verfügbar");
const backupPathText = !storage ? t("Lädt …") : activeDest === "local" ? t("Nur lokales Ziel") : externalActive ? ((activeDestInfo.mount || "") + "/PS5SaveGuard") : externalUnavailableText;
const localRepoPath = storage?.local?.path || "/data/PS5SaveGuard/backups";

// focus restore effect (list / row returns; cancelled when a newer request or input replaces it)
(0, import_react24.useEffect)(() => {
const f = focusAfterRef.current;
if (!f) return;
let cancelled = false, tries = 0, timer = null;
const tick = () => {
if (cancelled || focusAfterRef.current !== f) return;
const keys = f.keys || [];
let listRef = null;
if (f.list === "re") listRef = reListRef.current; else if (f.list === "bk") listRef = bkListRef.current; else if (f.list === "games") listRef = subList.current;
if (f.list) {
if (listRef && f.index != null && listRef.focusIndex(f.index)) { focusAfterRef.current = null; return; }
if (++tries < 15) { timer = setTimeout(tick, 40); return; }
}
for (const k of keys) { if (k && manager.focus(k)) { focusAfterRef.current = null; return; } }
if (++tries < 12) timer = setTimeout(tick, 40); else focusAfterRef.current = null;
};
timer = setTimeout(tick, 0);
return () => { cancelled = true; clearTimeout(timer); };
}, [scrollKey, tab, subTab, reSel, backup && backup.backup_id, gameId, profile, settingsPanel, settingsMenu, filterOpen, logSel ? logSel.uid : "", confirm && confirm.method, port && portHidden, data.games, data.viewKey, data.logs, data.backups, gameProfileMenu, busy, configBusy, op && op.state, upd.status, confirmPage, gdb.infoLoading]);

// settings menu focus coordinator: one timer, generation checked, never steals after input
(0, import_react24.useEffect)(() => {
const prev = prevSettingsMenuRef.current;
const prevC = prevCustomSigRef.current;
const customSig = customEdit ? customEdit.row + "|" + customEdit.key : "";
prevSettingsMenuRef.current = settingsMenu;
prevCustomSigRef.current = customSig;
const gen = ++focusGenRef.current;
if (focusTimerRef.current) { clearTimeout(focusTimerRef.current); focusTimerRef.current = null; }
let target = "";
if (!settingsMenu && prev) target = prev;
else if (settingsMenu && customSig !== prevC) {
if (customEdit) target = "num_" + customEdit.row + "_save";
else if (settingsBackRef.current) { target = settingsBackRef.current; settingsBackRef.current = ""; }
else if (prevC) target = "opt_" + settingsMenu + "_custom";
else target = settingsFocusKeyFor(settingsMenu, null);
} else if (settingsMenu && !customSig && !prevC && prev !== settingsMenu) target = settingsFocusKeyFor(settingsMenu, null);
if (!target) return;
focusTimerRef.current = setTimeout(() => {
focusTimerRef.current = null;
if (gen !== focusGenRef.current) return;
if (!manager.focus(target)) { const row = settingsMenu || prev; if (row) manager.focus(row); }
}, 0);
return () => { if (focusTimerRef.current) { clearTimeout(focusTimerRef.current); focusTimerRef.current = null; } };
}, [settingsMenu, customEdit ? customEdit.row + "|" + customEdit.key : ""]);

// view / focus effects
(0, import_react24.useEffect)(() => {
if (online && !gdbRef.current.info && !gdbRef.current.infoLoading && gdbHas("get_gamedb_info")) loadGdbInfo();
}, [tab, online]);
(0, import_react24.useEffect)(() => {
const list = subTab === 0 ? installedGames : notInstalledGames;
const seq = gameEntrySeqRef.current;
const has = !!(tab === 1 && !gameId && data.games && list.length);
const prev = prevGameListRef.current;
const entering = has && (prev.tab !== 1 || prev.subTab !== subTab || !prev.had);
prevGameListRef.current = { tab, subTab, had: has };
if (!entering || focusAfterRef.current) return;
const saved = subSel.current[subTab];
let idx = list.findIndex((g) => g.title_id === saved);
if (idx < 0) idx = 0;
let tries = 0; let cancelled = false; let timer = null;
const tick = () => { if (cancelled || gameEntrySeqRef.current !== seq) return; if (subList.current && subList.current.focusIndex(idx)) return; if (++tries < 12) timer = setTimeout(tick, 40); };
timer = setTimeout(tick, 20);
return () => { cancelled = true; clearTimeout(timer); };
}, [tab, subTab, gameId, !!data.games, subGames.length]);
(0, import_react24.useEffect)(() => {
if (gameId && data.games) {
if (!gameLive) setMessage(t("Das Spiel ist nicht mehr in der Liste."));
}
if (profile && gameLive) {
const ids = (gameLive.users || []).map((u) => u.user_id).filter(Boolean);
if (!ids.includes(profile)) { noteDraftsRef.current[noteKeyOf(gameId, profile)] = note; setProfile(null); setNote(noteDraftsRef.current[noteKeyOf(gameId, null)] || ""); setMessage(t("Das Profil ist nicht mehr vorhanden.")); }
} else if (profile && !gameId) {
setProfile(null);
}
if (gameProfileMenu && gameLive && !(gameLive.users || []).length) setGameProfileMenu(false);
}, [data.games, gameId, profile, gameProfileMenu]);
// stale dialog / profile guard
(0, import_react24.useEffect)(() => {
if (!confirm) return;
const m = confirm.method;
if (m === "delete_save" || m === "delete_save_pick") {
if (!online || data.errors?.games || data.status?.active_operation || !data.games) {
if (m === "delete_save") { setConfirm(null); setMessage(t("Die Profilauswahl hat sich geändert – bitte erneut prüfen.")); }
return;
}
const g = (confirm.game && (data.games || []).find((x) => x.title_id === confirm.game.title_id)) || null;
const liveUsers = g ? (g.users || []).map((u) => u.user_id).filter(Boolean) : [];
const platformOk = !!(g && (g.platform || "PS5") === (confirm.game.platform || "PS5"));
if (!g || !platformOk || !g.has_save || g.running || !liveUsers.length || (confirm.users || []).some((u) => !liveUsers.includes(u))) {
setConfirm(null); setMessage(t("Die Profilauswahl hat sich geändert – bitte erneut prüfen."));
}
} else if (m === "restore_backup" || m === "delete_backup") {
if (!data.backups || !online || listErrorActive || data.backupsIncomplete) { if (m === "delete_backup" || m === "restore_backup") setConfirm(null); return; }
const b = data.backups.find((x) => x.backup_id === confirm.b?.backup_id);
const same = versionSame(confirm.b, b);
if (m === "restore_backup") {
const g = (data.games || []).find((x) => x && x.running && (x.title_id === confirm.b?.title_id || (confirm.b?.save_title_id && x.save_title_id === confirm.b.save_title_id)));
if (!same || !b || b.integrity_status !== "verified" || b.payload_available === false || g) { setConfirm(null); setMessage(t("Sicherung hat sich geändert – bitte erneut prüfen.")); }
} else if (!same || !b || b.protected) { setConfirm(null); setMessage(t("Sicherung hat sich geändert – bitte erneut prüfen.")); }
}
}, [data.games, data.backups, data.errors, data.status, online, listErrorActive, data.backupsIncomplete, confirm]);

// Re-Region groups cache + selection validity
const getReGroups = () => {
const src = data.games || [];
if (reGroupsCache.current.src !== src) {
const groups = buildReRegionGroups(src);
reGroupsCache.current = { src, groups };
}
return reGroupsCache.current.groups;
};
const reGroups = getReGroups();
(0, import_react24.useEffect)(() => {
if (reSel && data.games && !reGroups.some((g) => g.installed.title_id === reSel)) { setReSel(null); }
}, [data.games, reSel]);
const reSig = (function () { try { return (data.games || []).map((g) => [g.title_id, g.platform, g.db_region, g.region, g.has_save, g.installed, (g.users || []).map((u) => u.user_id + ":" + u.last_backup_id).join(",")].join("/")).join("|"); } catch (e) { return ""; } })();
const prevReSigRef = (0, import_react24.useRef)(null);
(0, import_react24.useEffect)(() => {
if (prevReSigRef.current !== null && prevReSigRef.current !== reSig) {
reChecksEpoch.current++; reChecksRef.current = {}; reLoadingRef.current = false; setReChecks({});
}
prevReSigRef.current = reSig;
}, [reSig]);
(0, import_react24.useEffect)(() => {
if (tab !== 3 || !data.games) return;
const forceAll = reNeedAllRef.current;
reNeedAllRef.current = false;
const groups = reGroups;
const selId = reSel || "";
const need = [], seen = new Set();
for (const g of groups) for (const s of g.saves) {
const k = s.title_id + "|" + g.installed.title_id;
if (seen.has(k)) continue;
seen.add(k);
if (forceAll || !(k in reChecksRef.current)) need.push([k, s.title_id, g.installed.title_id, g.installed.title_id === selId ? 0 : 1]);
}
need.sort((a, b) => a[3] - b[3]);
if (!need.length) { if (reStale) setSafe(() => setReStale(false)); return; }
const epoch = reChecksEpoch.current, ep = connectionRevision.current;
let stopped = false;
const started = [], tokens = new Map();
const setCheck = (k, v) => { const next = { ...reChecksRef.current, [k]: v }; reChecksRef.current = next; setSafe(() => setReChecks(next)); };
let qi = 0;
const worker = async () => {
while (!stopped) {
while (qi < need.length && (stopped || reInFlightRef.current[need[qi][0]])) qi++;
if (stopped || qi >= need.length) return;
const [k, src, dst] = need[qi++];
const tok = ++reCheckSeq.current;
reInFlightRef.current[k] = tok; tokens.set(k, tok);
let v;
try { v = await client.current("check_reregion", { source_title_id: src, target_title_id: dst }); }
catch (e) { const why = rpcReason(e); v = { status: "error", transfer_supported: false, reason_key: why, native_transfer: { supported: false, reason_key: why } }; }
if (reInFlightRef.current[k] === tok) delete reInFlightRef.current[k];
if (stopped || epoch !== reChecksEpoch.current || ep !== connectionRevision.current || !mounted.current) continue;
setCheck(k, v);
}
};
const LIMIT = 3;
for (let w = 0; w < LIMIT && w < need.length; w++) started.push(worker());
Promise.allSettled(started).then(() => {
if (!stopped && epoch === reChecksEpoch.current && ep === connectionRevision.current && mounted.current) setSafe(() => setReStale(false));
});
return () => {
stopped = true;
for (const [k, tok] of tokens) if (reInFlightRef.current[k] === tok) delete reInFlightRef.current[k];
};
}, [tab, data.games, reSig, reRetryTick, reRefreshTick]);

// renderers (rebuilt when display context changes)
const buildGameRenderer = () => ({ item, index }) => {
const c = liveRef.current;
return h(GameCard, { g: item, base: c.connection.base, token: c.connection.token, open: () => c.openGame(item), t: c.t, bytes: c.formatBytes2, focusKey: "game_" + item.title_id, nextFocusUp: index < 3 ? "gameFilterOpen" : void 0, onFocus: () => { c.subSel.current[c.subTab] = item.title_id; } });
};
const buildBkRenderer = () => ({ item, index }) => {
const c = liveRef.current;
const running = (c.data.games || []).some((g) => g && g.running && (g.title_id === item.title_id || (item.save_title_id && g.save_title_id === item.save_title_id)));
const showUp = c.tab === 2 && !c.gameId && !c.locked && !c.planBusy && c.online && c.viewReady && !c.listErrorActive && !c.data.backupsIncomplete && c.data.backups.length > 0 && index < 3;
const upKey = c.tab === 2 && !c.gameId && c.listErrorActive && index < 3 ? "bkRetryList" : showUp ? "bkRestoreAll" : void 0;
return h(BackupCard, { b: item, t: c.t, bytes: c.formatBytes2, lang: c.lang, open: () => c.openBackup(item), focusKey: "bk_" + item.backup_id, nextFocusUp: upKey, running });
};
const buildReRenderer = () => ({ item, index }) => {
const c = liveRef.current;
return h(ReRegionCard, { g: item, index, t: c.t, base: c.connection.base, token: c.connection.token, checks: c.reChecks, locked: c.locked, onOpen: () => c.openRe(item, index), nextUp: "reFilterOpen" });
};
if (!gameRenderRef.current) { gameRenderRef.current = buildGameRenderer(); bkRenderRef.current = buildBkRenderer(); reRenderRef.current = buildReRenderer(); }

// functions using state
const noteKeyOf = (gid, prof) => connectionRevision.current + "|" + (gid || "") + "|" + (prof || "__all__");
const switchProfile = (next) => { const ck = noteKeyOf(gameId, profile); noteDraftsRef.current[ck] = note; setProfile(next); const nk = noteKeyOf(gameId, next); setNote(noteDraftsRef.current[nk] || ""); setBackupPage(0); setGameProfileMenu(false); focusAfterRef.current = { keys: ["gameProfile"] }; };
const openBackup = (b) => { const arr = data.backups || []; const i = arr.findIndex((x) => x.backup_id === b.backup_id); backupReturnRef.current = { id: b.backup_id, index: i < 0 ? 0 : i }; setBackup(b); setBackupPage(0); focusAfterRef.current = { keys: ["bkBack"] }; };
const openRe = (g, index) => { if (!fullBackupReady) { setMessage(fullBackupMessage); return; } reReturnRef.current = { id: g.installed.title_id, index }; setReSel(g.installed.title_id); };
const loadGdbInfo = async (force) => {
if (!gdbHas("get_gamedb_info")) { setGdb((g) => ({ ...g, infoLoading: false, infoError: t("Spiele-Datenbank wird von diesem Agenten nicht unterstützt.") })); return null; }
if (gdbRef.current.infoLoading && !force) return null;
const rid = ++gdbReq.current, ep = connectionRevision.current;
setGdb((g) => ({ ...g, infoLoading: true, infoError: "" }));
try {
const info = await client.current("get_gamedb_info");
if (rid === gdbReq.current && ep === connectionRevision.current && mounted.current) setGdb({ info, infoLoading: false, infoError: "" });
return info;
} catch (e) {
const raw = String(e && e.message ? e.message : e).slice(0, 500);
try {
const lp = "/data/PS5SaveGuard/gamedb_update_error.log";
let prev = ""; try { prev = String(FileSystem.readFile(lp) || ""); } catch (x) {}
FileSystem.writeFile(lp, (prev.length > 6000 ? prev.slice(-6000) : prev) + String(Date.now()) + " stage=info message=" + raw + "\n", { sync: true });
} catch (x) {}
if (rid === gdbReq.current && ep === connectionRevision.current && mounted.current) setGdb((g) => ({ ...g, infoLoading: false, infoError: t("Datenbank nicht verfügbar") }));
return null;
}
};
const runGdbAction = async (method) => {
const kf = currentFocus();
if (!online || mutation.current || !gdbHas(method)) { setMessage(!online ? t("Sicherungsdienst nicht erreichbar") : !gdbHas(method) ? t("Spiele-Datenbank wird von diesem Agenten nicht unterstützt.") : t("Bitte kurz warten, ein Vorgang läuft")); return; }
mutation.current = true; setBusy(true); setMessage(t("Bitte warten …"));
try {
await client.current(method);
const info = await loadGdbInfo(true);
if (method === "reload_gamedb") setMessage(t("Datenbank neu geladen"));
else { const files = info && info.cover_cache ? info.cover_cache.files : null; setMessage(files !== null && files !== undefined ? t("Cover-Cache geleert: {0} Dateien", files) : t("Cover-Cache geleert")); }
} catch (e) { setMessage(cleanError(e)); }
finally { mutation.current = false; if (kf) focusAfterRef.current = { keys: [kf] }; setSafe(() => setBusy(false)); refresh(true); }
};
const updateGamedb = async (auto) => {
if (gdbUpdateRef.current || !online || !gdbHas("install_gamedb_update")) return false;
if (mutation.current || busy || active || updBusyNow || batch || planBusy) return false;
gdbUpdateRef.current = true; mutation.current = true;
setSafe(() => setBusy(true));
const ep = connectionRevision.current;
setSafe(() => setGdb((g) => ({ ...g, infoLoading: true, infoError: "" })));
if (!auto) setMessage(t("Datenbank wird geladen …"));
let stage = "manifest";
const cleanupStage = () => { for (const x of [GDB_STAGE, GDB_STAGE + ".part", GDB_STAGE + ".resume", GDB_STAGE + ".complete"]) { try { FileSystem.remove(x); } catch (e) {} } };
try {
let mr;
try { mr = await httpGet(GDB_MANIFEST_URL, 256 * 1024, 8000); } catch (e) { throw Object.assign(new Error(t("Keine Internetverbindung.")), { offline: true, detail: "manifest_network" }); }
if (!(mr.status >= 200 && mr.status < 300)) throw Object.assign(new Error("HTTP " + mr.status), { userMsg: t("Datenbank konnte nicht aktualisiert werden"), detail: "manifest_http_" + mr.status });
let manifest = null;
try { manifest = JSON.parse(mr.body); } catch (e) {}
const dbm = manifest && manifest.database;
const file = dbm && typeof dbm.file === "string" ? dbm.file : "";
const sha = dbm && typeof dbm.sha256 === "string" ? dbm.sha256.toLowerCase() : "";
const size = dbm ? Number(dbm.size) : 0;
const dbver = manifest && typeof manifest.db_version === "string" ? manifest.db_version.trim() : "";
if (!dbm || !/^[A-Za-z0-9._-]+$/.test(file) || file === "." || file === ".." || !/^[0-9a-f]{64}$/.test(sha) || !(size > 0) || !dbver || Number(manifest.schema_version) !== 1) {
throw Object.assign(new Error("invalid manifest"), { userMsg: t("Ungültige Update-Quelle"), detail: "invalid_manifest" });
}
if (!auto && gdbRef.current.info && gdbRef.current.info.available && gdbRef.current.info.db_version === dbver) {
setMessage(t("Datenbank ist aktuell"));
setSafe(() => setGdb((g) => ({ ...g, infoLoading: false, infoError: "" })));
return true;
}
stage = "download";
try { FileSystem.mkdir(GDB_DIR, { recursive: true }); } catch (e) {}
cleanupStage();
const taskId = host().network.download(GDB_BASE_URL + file, GDB_STAGE, { sha256: sha, expectedBytes: size, rejectHtml: true, resume: false, connections: 4 });
const task = networkTask(taskId, "Downloads.enqueue", GDB_STAGE);
let lastPct = -1;
const unsub = task.subscribe((st) => {
const total = Number(st.total) > 0 ? Number(st.total) : size;
const got = Math.max(Number(st.written) || 0, Number(st.received) || 0);
const pct = Math.max(0, Math.min(100, Math.floor(got * 100 / total)));
if (pct !== lastPct) { lastPct = pct; setMessage(t("Datenbank wird geladen …") + " " + pct + " %"); }
});
try { await task.done; } finally { unsub(); }
const fst = FileSystem.stat(GDB_STAGE);
if (!fst || Number(fst.size) !== size) throw Object.assign(new Error(t("Größe der heruntergeladenen Datei stimmt nicht")), { userMsg: t("Größe der heruntergeladenen Datei stimmt nicht"), detail: "download_size_mismatch" });
stage = "install";
const installedInfo = await longClient.current("install_gamedb_update");
if (ep !== connectionRevision.current || !mounted.current) return false;
if (installedInfo && installedInfo.available === true) setSafe(() => setGdb({ info: installedInfo, infoLoading: false, infoError: "" }));
else await loadGdbInfo(true);
reChecksEpoch.current++; reChecksRef.current = {}; reInFlightRef.current = {}; reNeedAllRef.current = true; reLoadingRef.current = false;
setSafe(() => { setReChecks({}); setReStale(true); setReRefreshTick((v) => v + 1); });
setMessage(t("Datenbank aktualisiert"));
return true;
} catch (e) {
const offline = !!(e && e.offline);
const rsn = (e && e.rpcError && e.rpcError.data && e.rpcError.data.reason) || "";
let msg = offline ? t("Keine Internetverbindung.") : (e && e.userMsg) || t("Datenbank konnte nicht aktualisiert werden");
if (!offline && !(e && e.userMsg)) {
if (e && (e.code === -32601 || e.code === "-32601")) msg = t("Spiele-Datenbank wird von diesem Agenten nicht unterstützt.");
else if (/^(invalid_database|file_missing_or_size_invalid|sqlite_open_failed|quick_check_failed|schema_missing|schema_version_invalid|db_version_missing|counts_query_failed|counts_empty)$/.test(rsn)) msg = t("Die Datenbankdatei ist ungültig. Die bisherige Datenbank bleibt erhalten.");
else if (stage === "install" && rsn) msg = t("Die Datenbank konnte nicht ersetzt werden. Die bisherige Datenbank bleibt erhalten.");
}
cleanupStage();
try {
const p = "/data/PS5SaveGuard/gamedb_update_error.log";
let prev = ""; try { prev = String(FileSystem.readFile(p) || ""); } catch (x) {}
const line = String(Date.now()) + " stage=" + stage + " code=" + String((e && e.code) || "") + " reason=" + rsn + " detail=" + String((e && e.detail) || "") + " message=" + String((e && e.message) || e).slice(0, 500) + "\n";
FileSystem.writeFile(p, (prev.length > 6000 ? prev.slice(-6000) : prev) + line, { sync: true });
} catch (x) {}
if (mounted.current && ep === connectionRevision.current) { setSafe(() => setGdb((g) => ({ ...g, infoLoading: false, infoError: msg }))); setMessage(msg); }
return false;
} finally {
gdbUpdateRef.current = false; mutation.current = false;
if (mounted.current) { setSafe(() => setBusy(false)); refresh(true); }
}
};
(0, import_react24.useEffect)(() => { if (online && gdbHas("install_gamedb_update") && gdb.info && gdb.info.available === false && !gdbUpdateRef.current) updateGamedb(true); }, [online, gdb.info && gdb.info.available]);
const openDeleteSavePicker = (g) => {
if (!g) return;
const users = (g.users || []).map((u) => u.user_id).filter(Boolean);
if (!users.length || !g.has_save) { setMessage(t("Kein Spielstand vorhanden.")); return; }
if (g.running) { setMessage(t("Das Spiel läuft gerade und muss zuerst geschlossen werden.")); return; }
confirmTriggerRef.current = currentFocus() || "gameDelete";
setConfirmPage(0);
setConfirm({ method: "delete_save_pick", b: { backup_id: "__delete_save__", game_name: g.name, user_id: t("Alle Profile"), created_at: "" }, game: { title_id: g.title_id, platform: g.platform || "PS5", name: g.name }, users, preselect: profile });
};
const runDeleteSave = async (c) => {
if (!c || !c.game || mutation.current || operation.current) return;
if (!online) { setMessage(t("Sicherungsdienst nicht erreichbar")); return; }
if (data.errors?.games || !data.games) { setMessage(t("Spiele konnten nicht geladen werden.")); return; }
if (data.status?.active_operation || updBusyNow) { setMessage(t("Bitte kurz warten, ein Vorgang läuft")); return; }
const live = (data.games || []).find((g) => g.title_id === c.game.title_id);
if (!live || !live.has_save) { setMessage(t("Das Spiel ist nicht mehr in der Liste.")); return; }
if ((live.platform || "PS5") !== (c.game.platform || "PS5")) { setMessage(t("Das Spiel ist nicht mehr in der Liste.")); return; }
if (live.running) { setMessage(t("Das Spiel läuft gerade und muss zuerst geschlossen werden.")); return; }
const liveUsers = (live.users || []).map((u) => u.user_id).filter(Boolean);
const users = (c.users || []).filter((u) => u);
if (!users.length || !liveUsers.length) { setMessage(t("Kein Spielstand vorhanden.")); return; }
if (users.some((u) => !liveUsers.includes(u))) { setMessage(t("Die Profilauswahl hat sich geändert – bitte erneut prüfen.")); return; }
const platform = c.game.platform || live.platform || "PS5";
mutation.current = true; setBusy(true); setDeleteSaveReport(null);
const results = [];
let paused = false;
try {
for (let i = 0; i < users.length; i++) {
const uid = users[i];
if (paused) { results.push({ user: uid, status: "pending", error: t("Unklarer Status – pausiert"), snapshot: "" }); continue; }
setMessage(t("Löschen läuft …") + " " + (i + 1) + "/" + users.length);
try {
const r = await longClient.current("delete_save_data", { title_id: c.game.title_id, user_id: uid, platform });
results.push({ user: uid, status: "ok", snapshot: r.snapshot_dir || "", rows: r.rows_deleted || 0 });
} catch (e) {
const cls = classifyUnknownError(e);
const why = rpcReason(e);
results.push({ user: uid, status: cls.unk ? "unknown" : "failed", error: cls.unk ? cls.why : reasonLabel(why, t), snapshot: "" });
if (cls.unk) paused = true;
}
}
const okN = results.filter((r) => r.status === "ok").length, failN = results.filter((r) => r.status === "failed").length, unkN = results.filter((r) => r.status === "unknown").length, pendN = results.filter((r) => r.status === "pending").length;
setDeleteSaveReport({ title_id: c.game.title_id, game_name: live.name || c.game.name, platform, results, total: users.length, ok: okN, fail: failN, unknown: unkN, pending: pendN });
let msg = t("Löschen abgeschlossen: {0} von {1} gelöscht", okN, users.length);
if (failN) msg += " · " + t("{0} fehlgeschlagen", failN);
if (unkN) msg += " · " + t("{0} unklar", unkN);
if (pendN) msg += " · " + t("{0} ausstehend", pendN);
setMessage(msg);
} finally { mutation.current = false; setSafe(() => setBusy(false)); refresh(true); }
};
const openPort = async (b, presetTarget) => {
if (!fullBackupReady) { setMessage(fullBackupMessage); return; }
if (updBusyNow) { setMessage(t("Update läuft – andere Aktionen sind gesperrt.")); return; }
if (!b || b.platform !== "PS5") { setMessage(t("Nur PS5-Sicherungen können portiert werden.")); return; }
if (!gdbHas("native_reregion_backup")) { setMessage(t("Native Portierung wird vom Backend nicht unterstützt.")); return; }
const cur = portRef.current;
if (cur && (cur.loading || cur.phase === "running")) { setPortHidden(false); return; }
if (mutation.current) { setMessage(t("Bitte kurz warten, ein Vorgang läuft")); return; }
const reqId = ++portReq.current, ep = connectionRevision.current;
setConfirm(null); setPortHidden(false);
setPort({ jobId: reqId, backup: b, loading: true, phase: "loading", variants: [], checks: {}, target: presetTarget || null, error: "", result: null, overwrite: false, progress: null, unknown: false });
try {
const v = await client.current("get_game_variants", { title_id: b.title_id, limit: 50 });
const all = (v.variants || []).filter((x) => x.platform === "PS5" && x.title_id !== b.title_id);
const checks = {};
for (const x of all) {
if (reqId !== portReq.current || ep !== connectionRevision.current || !mounted.current) return;
try { checks[x.title_id] = await client.current("check_reregion", { source_title_id: b.title_id, target_title_id: x.title_id }); }
catch (e) { checks[x.title_id] = { status: "unknown", transfer_supported: false, reason_key: rpcReason(e), native_transfer: { supported: false, reason_key: rpcReason(e) } }; }
}
if (reqId !== portReq.current || ep !== connectionRevision.current || !mounted.current) return;
const target = presetTarget ? all.find((x) => x.title_id === presetTarget) || null : null;
setSafe(() => setPort((p) => p && p.jobId === reqId ? { ...p, loading: false, phase: target ? "target" : "select", variants: all, checks, target } : p));
} catch (e) { setSafe(() => setPort((p) => p && p.jobId === reqId ? { ...p, loading: false, phase: "error", error: reasonLabel(rpcReason(e), t) } : p)); }
};
const runPort = async () => {
if (!fullBackupReady) { setMessage(fullBackupMessage); return; }
const p = portRef.current;
if (!p || !p.target || p.phase === "running" || p.unknown || mutation.current) return;
if (portDirty) { setMessage(portError); return; }
const targetGame = (data.games || []).find((g) => g.title_id === p.target.title_id);
if (targetGame && targetGame.running) { setPort((x) => x ? { ...x, error: t("Das Zielspiel läuft gerade und muss zuerst geschlossen werden.") } : x); return; }
const jobId = p.jobId, ep = connectionRevision.current;
const params = { backup_id: p.backup.backup_id, target_title_id: p.target.title_id };
if (p.overwrite) params.overwrite = true;
const intent = { id: Date.now(), backup_id: p.backup.backup_id, backup_title_id: p.backup.title_id, target_title_id: p.target.title_id, user_id: p.backup.user_id || "", snapshot_dir: "", created_at: fmtEpoch(Date.now()), slots: 0, st: 0, ms: 0, ow: false, gn: p.backup.game_name || p.backup.name || p.backup.title_id, tn: (p.target && (p.target.name || p.target.canonical_name)) || p.target.title_id, pending: true, uncertain: true, launches: Number.isFinite(Number(targetGame?.launches)) ? Number(targetGame.launches) : 0 };
intent.earlier = pendingPorts(diskPort.current).map(({ earlier, ...item }) => item);
if (!savePort(intent)) { setMessage(portError); return; }
mutation.current = true; setBusy(true); setMessage(t("Portierung läuft …"));
setPort((x) => x && x.jobId === jobId ? { ...x, phase: "running", error: "", unknown: false, progress: { active: true, percent: 0, stage: "prepare", step: 0, total: 0 } } : x);
let done = false;
const poll = (async () => {
while (!done) {
try { const pr = await client.current("get_native_reregion_progress"); if (!done && ep === connectionRevision.current) setSafe(() => setPort((x) => x && x.jobId === jobId ? { ...x, progress: pr } : x)); } catch (e) {}
await new Promise((r) => setTimeout(r, 320));
}
})();
try {
let r = null, callErr = null;
try { r = await longClient.current("native_reregion_backup", params); } catch (e) { callErr = e; }
done = true; await poll.catch(() => {});
if (callErr) throw callErr;
if (ep !== connectionRevision.current || !mounted.current) return;
let freshLaunches = null;
try {
const freshGames = await client.current("get_games");
const freshTarget = (freshGames?.games || []).find((g) => g.title_id === p.target.title_id);
if (Number.isSafeInteger(freshTarget?.launches) && freshTarget.launches >= intent.launches) freshLaunches = freshTarget.launches;
} catch (e) {}
if (ep !== connectionRevision.current || !mounted.current) return;
const rec = { ...intent, user_id: r.user_id || p.backup.user_id || intent.user_id, snapshot_dir: r.snapshot_dir || "", slots: r.slots_installed || 0, st: r.slots_total || 0, ms: r.mirrors_skipped || 0, ow: !!r.target_overwritten, pending: true, uncertain: false, launches: freshLaunches };
rec.earlier = intent.earlier || [];
fbOffered.current.push(portKey(rec));
if (savePort(rec)) setMessage("");
setPortHidden(false);
setPort((x) => x && x.jobId === jobId ? { ...x, record: rec, phase: "exit", result: r, error: "", progress: null, unknown: false } : x);
} catch (e) {
done = true;
const why = rpcReason(e), msg = reasonLabel(why, t);
const unknown = !!(e && (e.code === "TIMEOUT" || /Zeitüberschreitung|TIMEOUT/i.test(why)));
const failedRec = { ...intent, uncertain: true };
fbOffered.current.push(portKey(failedRec));
savePort(failedRec);
setPort((x) => x && x.jobId === jobId ? { ...x, phase: unknown ? "unknown" : "error", error: msg, progress: null, unknown, record: failedRec, result: null } : x);
setMessage(msg);
} finally { done = true; mutation.current = false; setSafe(() => setBusy(false)); refresh(true); }
};
// Legacy records omit launches. Explicit null requires a new baseline first.
const needsLaunch = p => p.record?.launches !== undefined && (!Number.isSafeInteger(p.record.launches) || p.record.launches < 0 || !data.games?.some(g => g.title_id === p.record.target_title_id && Number.isSafeInteger(g.launches) && g.launches > p.record.launches));
const submitPortCompat = async (statusVal) => {
const p = portRef.current;
if (!p?.record || !p.result || p.result._confirmed || mutation.current || portDirty || !online) return;
if (p.phase === "exit" || (statusVal !== "untested" && needsLaunch(p))) return;
const key = portKey(p.record);
try {
if (JSON.stringify(readLastPort(FileSystem, portFile.current)) !== JSON.stringify(lastPort) || !pendingPorts(lastPort).some(x => portKey(x) === key)) throw Error();
} catch { setPort(x => x && ({ ...x, error: portError })); return; }
const ep = connectionRevision.current;
mutation.current = true; setBusy(true);
try {
if (statusVal !== "untested") {
const limitations = statusVal === "confirmed" ? "GUI: Nutzer hat den Spielstand im Zielspiel geladen und bestätigt." : "GUI: Nutzer meldet, dass der Spielstand im Zielspiel nicht funktioniert.";
await client.current("set_save_compatibility", { source_title_id: p.backup.title_id, target_title_id: p.target.title_id, status: statusVal, tested_at: ymdNow(), user_confirmed: true, source: "gui_user_in_game_test", limitations, notes: "Backup " + p.backup.backup_id + " -> " + p.target.title_id });
if (ep !== connectionRevision.current || !mounted.current) return;
reChecksEpoch.current++; reChecksRef.current = {}; setReChecks({}); setReRefreshTick(v => v + 1);
loadGdbInfo(true);
}
const upd = portKey(lastPort) === key ? { ...lastPort, pending: false, feedback: statusVal, uncertain: false } : { ...lastPort, earlier: lastPort.earlier.filter(x => portKey(x) !== key) };
savePort(upd);
if (statusVal !== "untested") syncCompat();
setPort((x) => x?.record === p.record ? { ...x, error: "", result: { ...x.result, _confirmed: statusVal } } : x);
} catch (e) { setMessage(reasonLabel(rpcReason(e), t)); }
finally { mutation.current = false; setSafe(() => setBusy(false)); refresh(true); }
};
const syncCompat = async () => {
if (compatSyncBusy.current) { compatSyncAgain.current = true; return; }
if (!online || !data.config || !data.config.compat_sync_url) return;
if (!gdbHas("export_save_compatibility_sync") || !gdbHas("apply_save_compatibility_sync")) return;
const url = String(data.config.compat_sync_url).trim().replace(/\/+$/, "");
if (!/^https?:\/\//.test(url)) return;
compatSyncBusy.current = true;
const ep = connectionRevision.current;
const applyOut = async (out, accepted, entries) => {
if (ep !== connectionRevision.current || !mounted.current) return false;
const a = await longClient.current("apply_save_compatibility_sync", { revision: Number(out.revision), accepted: accepted || [], entries: entries || [] });
if (ep !== connectionRevision.current || !mounted.current) return false;
if (a && a.ok === false) throw Error();
return true;
};
try {
let rejected = 0, after = 0, next = "";
for (let g = 0; g < 100; g++) {
const exp = await longClient.current("export_save_compatibility_sync", after ? { after_id: after } : {});
if (ep !== connectionRevision.current || !mounted.current) return;
const reports = (exp.reports || []).slice(0, 50);
if (g && !reports.length) break;
const res = await compatRequest("POST", url + "/v1/compat/sync", { reports, deletions: true });
const out = JSON.parse(res.body);
if (res.status < 200 || res.status >= 300 || !out.ok) throw Error();
if (!(await applyOut(out, out.accepted, g ? [] : out.entries))) return;
rejected += (out.rejected || []).length;
if (!g) next = out.next_cursor || "";
const last = Number(exp.last_id);
if (!(last > after) || reports.length < 50) break;
after = last;
}
const cursors = new Set();
while (next) {
if (typeof next !== "string" || next.length > 2048 || cursors.has(next) || cursors.size >= 1000) throw Error();
cursors.add(next);
const res = await compatRequest("GET", url + "/v1/compat?limit=250&cursor=" + encodeURIComponent(next) + "&deletions=1", null);
const out = JSON.parse(res.body);
if (res.status < 200 || res.status >= 300 || !out.ok) throw Error();
if (!(await applyOut(out, [], out.entries))) return;
next = out.next_cursor || "";
}
reChecksEpoch.current++; reChecksRef.current = {}; setReChecks({}); setReRefreshTick(v => v + 1);
loadGdbInfo(true);
if (rejected > 0) setMessage("Sync: " + t("{0} fehlgeschlagen", rejected));
} catch (e) { setMessage("Sync: " + t("Fehlgeschlagen")); } finally {
compatSyncBusy.current = false;
if (compatSyncAgain.current) { compatSyncAgain.current = false; syncCompat(); }
}
};
(0, import_react24.useEffect)(() => { if (online && data.config && data.config.compat_sync_url && gdbHas("export_save_compatibility_sync") && gdbHas("apply_save_compatibility_sync")) syncCompat(); }, [online, data.config && data.config.compat_sync_url, connectionRevision.current]);
const runRollback = async (b) => {
if (!b || !b.snapshot_dir || mutation.current || portDirty) return;
mutation.current = true; setBusy(true); setMessage(t("Rollback läuft …"));
try {
await longClient.current("rollback_native_reregion", { snapshot_dir: b.snapshot_dir, target_title_id: b.target_title_id, user_id: b.user_id || "" });
setMessage(t("Portierung zurückgerollt."));
if (lastPort && lastPort.snapshot_dir === b.snapshot_dir) savePort({ earlier: lastPort.earlier || [] });
setPort(null); setPortHidden(false);
await loadGdbInfo(true);
} catch (e) { setMessage(reasonLabel(rpcReason(e), t)); }
finally { mutation.current = false; setSafe(() => setBusy(false)); refresh(true); }
};
const closePort = () => { setPort(null); setPortHidden(false); };

// derived helpers for rendering
const getStorageInfo = () => {
const st = data.storage;
if (!st) return { lines: [t("Lädt …")], warning: "", activeList: [], inactiveList: [] };
const chosen = (config ? (Array.isArray(config.backup_destinations) && config.backup_destinations.length ? config.backup_destinations : [config.backup_destination]) : (st.selected_destinations || [st.preferred_destination || st.active_destination])).filter((d, i, a) => d && a.indexOf(d) === i);
const ok = (d) => d === "local" || !!(st.destinations?.[d]?.available && st.destinations[d].writable);
const al = chosen.filter(ok), il = chosen.filter((d) => !ok(d));
const fb = (config && config.fallback_destination) || st.fallback_destination || "none";
const fok = !!(il.length && (config ? config.fallback_enabled : st.fallback_enabled) && fb !== "none" && fb !== "local" && !chosen.includes(fb) && ok(fb));
const shown = al.length ? al : fok ? [fb] : [];
const lines = [], ext = shown.filter(isExternalTarget);
if (chosen.length === 1 && chosen[0] === "local") lines.push(t("Gewähltes Ziel") + ": " + t("Nur lokales Ziel"));
else if (!chosen.length) lines.push(t("Gewähltes Ziel") + ": " + t("Unbekannt"));
else lines.push(t("Gewähltes Ziel") + ": " + chosen.map((d) => { const si = st.destinations?.[d], av = d === "local" || !!si?.available; return destination2(d) + " · " + (av ? (d === "local" || si?.writable ? t("Verfügbar") : t("Nur lesbar")) : t("Nicht verfügbar")); }).join(" · "));
lines.push(t("Aktives Ziel") + ": " + (shown.length ? shown.map(destination2).join(" · ") + (al.length ? "" : " (" + t("Ersatz") + ")") : externalUnavailableText));
lines.push(t("Externe Kopie") + ": " + (ext.length ? ext.map((d) => destination2(d) + " · " + ((st.destinations?.[d]?.mount || "") + "/PS5SaveGuard")).join(" · ") : al.includes("internal") ? t("Nur interner Speicher") : externalUnavailableText));
lines.push(t("Lokales Repository") + ": " + ((st.local && st.local.path) || "/data/PS5SaveGuard/backups") + " · " + t("{0} Sicherungen", st.local?.backups_count ?? 0) + " · " + formatBytes2(st.local?.backups_bytes || 0));
lines.push(t("Letzter Spiegel") + ": " + (lastBk && lastBk.mirror ? [fmtDateT(lastBk.created_at, t, lang), destination2(lastBk.mirror.destination), t(lastBk.mirror.verified ? "Geprüft" : "Ungeprüft")].filter(Boolean).join(" · ") : t("Unbekannt")));
if (fok) lines.push(t("Ersatzziel aktiv: {0}", destination2(fb)));
let warning = "";
if (chosen.length === 1 && chosen[0] === "local") warning = t("Nur lokale Kopie – keine externe Sicherung.");
else if (chosen.length === 1 && chosen[0] === "internal") warning = t("Nur interner Speicher – keine externe Sicherung.");
else if (chosen.length === 1 && st.destinations?.[chosen[0]]?.available && !st.destinations[chosen[0]].writable) warning = t("Das gewählte Ziel ist nur lesbar.");
else if (il.length && !fok) warning = t("Das gewählte Ziel ist nicht verfügbar.");
return { lines, warning, activeList: al, inactiveList: il, fallbackReady: fok, fallbackDest: fb };
};

const pageButtons = (page, total, setPage, prefix, size = 8) => {
const pages = Math.max(1, Math.ceil(total / size));
if (pages <= 1) return null;
const pg = (p, k) => { setPage(p); focusAfterRef.current = { keys: [prefix + k] }; };
return hs(View2, { style: { flexDirection: "row", gap: ~18~, alignItems: "center", flexWrap: "wrap" }, children: [
page > 0 ? h(Button2, { title: t("Vorherige Seite"), focusKey: prefix + "Prev", action: () => pg(page - 1, page > 1 ? "Prev" : "Next") }) : h(DimButton, { title: t("Vorherige Seite") }),
h(Tx, { size: "hint", children: t("Seite {0} von {1}", page + 1, pages) }),
page < pages - 1 ? h(Button2, { title: t("Nächste Seite"), focusKey: prefix + "Next", action: () => pg(page + 1, page + 1 < pages - 1 ? "Next" : "Prev") }) : h(DimButton, { title: t("Nächste Seite") })
] });
};

const renderDeleteSaveReport = () => {
const r = deleteSaveReport; if (!r) return null;
const statusLabel = (s) => s === "ok" ? t("Gelöscht") : s === "failed" ? t("Fehlgeschlagen") : s === "unknown" ? t("Ergebnis unbekannt") : t("Nicht ausgeführt");
return h(Panel, { children: [
h(Tx, { size: "section", children: t("Löschen von Spielständen") }),
h(Tx, { tone: r.fail || r.unknown ? "danger" : "accent", children: t("{0} von {1} gelöscht", r.ok, r.total) + (r.fail ? " · " + t("{0} fehlgeschlagen", r.fail) : "") + (r.unknown ? " · " + t("{0} unklar", r.unknown) : "") }),
h(Tx, { size: "hint", children: r.game_name + " · " + r.platform + " · " + r.title_id }),
...(r.results || []).map((x, i) => h(Tx, { size: "hint", tone: x.status === "ok" ? "accent" : x.status === "failed" || x.status === "unknown" ? "danger" : "normal", children: profileLabel(x.user) + ": " + statusLabel(x.status) + (x.snapshot ? " · " + t("Snapshot") + ": " + x.snapshot : "") + (x.error ? " · " + x.error : "") }, i)),
h(Tx, { size: "hint", children: t("Gelöschte Spielstände sind dauerhaft von der Konsole entfernt. Eine Wiederherstellung ist nur über den jeweiligen Sicherheits-Snapshot möglich, solange dessen Dateien vorhanden sind.") }),
h(Button2, { title: t("Meldung schließen"), focusKey: "delSaveReportClose", action: () => setDeleteSaveReport(null) })
] });
};
const renderBatchReport = () => {
const r = batchReport; if (!r) return null;
const items = r.results || []; const start = batchReportPage * 8, slice = items.slice(start, start + 8);
const label = (s) => s === "partial" ? t("Teilweise") : s === "ok" ? t("Erfolgreich") : s === "skipped" ? t("Übersprungen") : s === "unknown" ? t("Ergebnis unbekannt") : s === "pending" ? t("Ausstehend") : t("Fehlgeschlagen");
const heading = r.kind === "backup_all" ? t("Sicherungsbericht") : t("Wiederherstellungsbericht");
return h(Panel, { children: [
h(Tx, { size: "section", children: heading }),
r.partial ? h(Tx, { tone: "warning", children: t("Teilweise") + ": " + r.partial }) : null,
h(Tx, { tone: r.failed || r.unknown || r.pending ? "danger" : r.partial ? "warning" : "accent", children: t("Erfolgreich: {0} · Übersprungen: {1} · Fehlgeschlagen: {2} · Unklar: {3} · Ausstehend: {4}", r.ok, r.skipped, r.failed, r.unknown, r.pending) }),
...slice.map((x, i) => h(Tx, { size: "hint", tone: x.status === "ok" ? "accent" : (x.status === "failed" || x.status === "unknown") ? "danger" : "normal", children: (x.name || x.title_id || "") + " · " + (profileLabel(x.user_id || x.user) || t("Alle Profile")) + " · " + label(x.status) + (x.reason ? " · " + x.reason : "") }, start + i)),
pageButtons(batchReportPage, items.length, setBatchReportPage, "batchRep"),
h(Button2, { title: t("Meldung schließen"), focusKey: "batchRepClose", action: () => { setBatchReport(null); setBatchReportPage(0); } })
] });
};
const renderDeleteReport = () => {
const r = deleteReport; if (!r) return null;
const entries = r.entries || [];
const entryLines = entries.map((e) => {
const st = e.status === "ok" ? t("Gelöscht") : e.status === "failed" ? t("Fehlgeschlagen") : e.status === "unknown" ? t("Ergebnis unbekannt") : e.status === "skipped" ? t("Übersprungen") : t("Ausstehend");
return { tone: e.status === "ok" ? "accent" : (e.status === "failed" || e.status === "unknown") ? "danger" : (e.status === "skipped" || e.status === "pending") ? "warning" : "normal", text: (e.id || "–") + " · " + (e.name || "–") + " · " + (profileLabel(e.user) || "–") + " · " + st + (e.reason ? " · " + e.reason : "") };
});
for (const id of (r.skippedProtected || [])) if (!entries.some((e) => e.id === id)) entryLines.push({ tone: "warning", text: id + " · " + t("Geschützt") + " · " + t("Übersprungen") });
const errLines = (r.errors || []).map((e) => ({ tone: "danger", text: (e.id ? e.id + ": " : "") + e.msg }));
const warnLines = (r.warnings || []).map((w) => ({ tone: "warning", text: t("Warnung") + ": " + (w.id ? w.id + ": " : "") + w.msg }));
const allLines = entryLines.length ? entryLines.concat(warnLines) : errLines.concat(warnLines);
const start = deleteReportPage * 8;
const slice = allLines.slice(start, start + 8);
const heading = r.complete ? t("Alle Sicherungen gelöscht") : (allLines.length || r.unknown || r.fail || r.remaining ? t("Löschen mit Hinweisen") : t("Löschbericht"));
return h(Panel, { children: [
h(Tx, { size: "section", children: heading }),
h(Tx, { tone: r.complete ? "accent" : "danger", children: t("Gelöscht: {0} von {1} Sicherungen, geschätzt freigegeben: {2}", r.ok, r.planned, formatBytes2(r.freed || 0)) }),
r.fail > 0 ? h(Tx, { tone: "danger", children: t("{0} Sicherungen konnten nicht gelöscht werden.", r.fail) }) : null,
r.unknown > 0 ? h(Tx, { tone: "danger", children: t("{0} Sicherungen mit unklarem Ergebnis.", r.unknown) }) : null,
r.skippedProtected && r.skippedProtected.length ? h(Tx, { tone: "warning", size: "hint", children: t("Geschützte Sicherungen übersprungen: {0}", r.skippedProtected.length) + " · " + r.skippedProtected.join(", ") }) : null,
r.invalid ? h(Tx, { tone: "warning", size: "hint", children: t("Ungültige Sicherungs-IDs übersprungen: {0}", r.invalid) }) : null,
r.remaining !== null && r.remaining !== undefined ? h(Tx, { size: "hint", children: t("Verbleibende Sicherungen nach Abgleich: {0}", r.remaining) }) : h(Tx, { tone: "warning", size: "hint", children: t("Abgleich der verbleibenden Sicherungen nicht möglich.") + (r.reconcileError ? " · " + r.reconcileError : "") }),
r.warnings && r.warnings.length ? h(Tx, { tone: "warning", size: "hint", children: t("{0} Warnungen (Spiegel/Dateien)", r.warnings.length) }) : null,
...slice.map((x, i) => h(Tx, { size: "hint", tone: x.tone, children: x.text }, start + i)),
pageButtons(deleteReportPage, allLines.length, setDeleteReportPage, "delRep"),
h(Button2, { title: t("Meldung schließen"), focusKey: "delRepClose", action: () => { setDeleteReport(null); setDeleteReportPage(0); } })
] });
};
const renderBanners = () => {
const elems = [];
if (portCorrupt) elems.push(h(Panel, { key: "portDiskCorrupt", children: [
h(Tx, { tone: "danger", children: t("Portierungsdatei beschädigt") }),
h(Tx, { size: "hint", children: portFile.current }),
h(Button2, { title: t("Erneut versuchen"), focusKey: "portRetryDisk", action: retryPort }),
h(Button2, { title: t("Sichern, neu beginnen"), focusKey: "portRecoverDisk", action: recoverPortFile })
] }));
else if (portDirty) elems.push(h(Panel, { key: "portDisk", children: [
h(Tx, { tone: "danger", children: portError }),
h(Button2, { title: t("Erneut versuchen"), focusKey: "portRetryDisk", action: retryPort })
] }));
if (port && portHidden) {
const p = port, running = p.phase === "running";
const text = running ? t("Portierung läuft … {0} %", (p.progress && p.progress.percent) || 0) : p.result ? t("Portierung abgeschlossen") : p.error ? t("Fehler") + ": " + p.error : t("Portierung");
elems.push(h(Panel, { key: "portBg", children: [
hs(View2, { style: { flexDirection: "row", alignItems: "center", gap: ~18~, flexWrap: "wrap" }, children: [
running || (p.progress && p.progress.active) ? h(ProgressTrack, { percent: p.progress?.percent || 0 }) : null,
h(Tx, { tone: p.error ? "danger" : "accent", children: text }),
h(Button2, { title: t("Portierung anzeigen"), focusKey: "portShow", action: () => setPortHidden(false) })
] })
] }));
}
if (updBusyNow) {
elems.push(h(Panel, { key: "updBanner", children: [
h(Tx, { size: "section", children: t("App-Update läuft") }),
hs(View2, { style: { flexDirection: "row", alignItems: "center", gap: ~18~ }, children: [
h(ProgressTrack, { percent: upd.percent || 0 }),
h(Tx, { tone: "accent", children: updStatusText })
] }),
h(Tx, { tone: "warning", size: "hint", children: t("Während der Installation nicht die Konsole ausschalten.") })
] }));
}
if (upd.status === "installed" && upd.installStateSaved === false) {
elems.push(h(Panel, { key: "instWarn", children: [h(Tx, { tone: "danger", children: t("App gestartet, Installationsstatus nicht gespeichert.") }), h(Tx, { size: "hint", children: upd.installStateError || "–" })] }));
}
const errParts = [];
if (errors.config) errParts.push(t("Konfiguration") + ": " + errors.config);
if (errors.storage) errParts.push(t("Speicherinformationen") + ": " + errors.storage);
if (errors.games) errParts.push(t("Spiele") + ": " + errors.games);
if (errors.backups) errParts.push(t("Sicherungen") + ": " + errors.backups);
if (errors.lastBackup) errParts.push(t("Letztes Backup") + ": " + errors.lastBackup);
if (errors.status) errParts.push(t("Status") + ": " + errors.status);
if (errParts.length) elems.push(h(Panel, { key: "dataErr", children: [h(Tx, { tone: "danger", size: "hint", children: t("Daten konnten nicht vollständig geladen werden: {0}", errParts.join(" · ")) })] }));
if (deleteSaveReport) elems.push(h(F, { key: "dsRep", children: renderDeleteSaveReport() }));
if (batchReport) elems.push(h(F, { key: "bRep", children: renderBatchReport() }));
if (deleteReport) elems.push(h(F, { key: "dRep", children: renderDeleteReport() }));
return elems.length ? hs(F, { children: elems }) : null;
};

const bkAll = data.backups || [];
const bkF = filters.b;
const bkActive = !!(bkF.q || bkF.mode !== "all" || bkF.target !== "all" || bkF.sort !== "date");
const bkView = bkAll.filter((b) => {
if (!b) return false;
const q = bkF.q.toLowerCase();
if (q && !((b.game_name || "") + " " + (b.name || "") + " " + (b.user_id || "") + " " + (b.user_name || profileLabel(b.user_id) || "") + " " + (b.backup_id || "")).toLowerCase().includes(q)) return false;
if (bkF.mode === "protected" && !b.protected) return false;
if (bkF.mode === "problems" && !(b.integrity_status !== "verified" || b.payload_available === false || (b.mirror && b.mirror.verified === false))) return false;
if (bkF.target !== "all" && b.destination !== bkF.target && !(b.mirror && b.mirror.destination === bkF.target)) return false;
return true;
}).sort((a, b) => bkF.sort === "name" ? String(a.game_name || "").localeCompare(String(b.game_name || "")) : String(b.created_at || "").localeCompare(String(a.created_at || "")));
const gF = filters.g;
const gActive = !!(gF.q || gF.sort !== "name");
const gameView = (list) => list.filter((g) => { const q = gF.q.toLowerCase(); return !q || ((g.name || "") + " " + (g.title_id || "") + " " + ((g.users || []).map((u) => u.user_id).join(" "))).toLowerCase().includes(q); }).sort((a, b) => String(a.name || "").localeCompare(String(b.name || "")));
const setBF = (patch) => setFilters((old) => ({ ...old, b: { ...old.b, ...patch } }));
const setGF = (patch) => setFilters((old) => ({ ...old, g: { ...old.g, ...patch } }));
const rF = filters.r || { q: "", sort: "name" };
const reActive = !!(rF.q || rF.sort !== "name");
const reGroupView = (list) => list.filter((g) => { const q = rF.q.trim().toLowerCase(); return !q || ((g.name || "") + " " + (g.installed.title_id || "") + " " + (g.saves || []).map((s) => (s.title_id || "") + " " + (s.name || "") + " " + (s.user_id || "")).join(" ")).toLowerCase().includes(q); }).sort((a, b) => String(a.name || "").localeCompare(String(b.name || "")));
const reView = reGroupView(reGroups);
const setRF = (patch) => setFilters((old) => ({ ...old, r: { ...(old.r || { q: "", sort: "name" }), ...patch } }));
const openFilter = (which) => { const opening = filterOpen !== which; setFilterOpen(opening ? which : ""); if (opening) setTimeout(() => { const first = which === "g" ? "gameFilterQ" : which === "b" ? "bkFilterQ" : "reFilterQ"; manager.focus(first); }, 0); };
const renderOverview = () => {
const st = data.storage;
const autoTrig = [];
if (config) {
if (config.backup_on_game_exit) autoTrig.push(t("Bei Spielende"));
if (config.backup_on_game_switch) autoTrig.push(t("Bei Spielwechsel"));
}
const info = getStorageInfo();
let autoLabel = t("Lädt …"), autoTone = "normal", autoDetail = "";
if (!online) { autoLabel = t("Nicht verbunden"); autoTone = "normal"; }
else if (!config || !status) { autoLabel = t("Lädt …"); autoTone = "normal"; }
else {
const paused = !!status.automation?.paused;
if (paused) { autoLabel = t("Pausiert"); autoTone = "warning"; }
else if (!config.enabled || status.automation?.enabled === false) { autoLabel = t("Deaktiviert"); autoTone = "normal"; }
else if (errors.storage) { autoLabel = t("Zielstatus unbekannt"); autoTone = "warning"; }
else {
const sa = (d) => d === "usb" ? "USB" : d === "m2" ? "M.2" : d === "internal" ? t("Nur interner Speicher") : destination2(d);
const miss = info.inactiveList.map(sa).join(", ");
if (!info.activeList.length && !info.fallbackReady) { autoLabel = miss ? t("Inaktiv ({0} nicht vorhanden)", miss) : t("Inaktiv"); autoTone = "danger"; }
else if (!autoTrig.length) { autoLabel = t("Kein Auslöser aktiv"); autoTone = "warning"; }
else if (info.fallbackReady) { autoLabel = t("Ersatzziel aktiv: {0}", destination2(info.fallbackDest)); autoTone = "warning"; }
else if (info.inactiveList.length) { autoLabel = t("Aktiv ({0})", info.activeList.map(sa).join(", ")) + " · " + t("Teilweise"); autoTone = "warning"; }
else if (info.activeList.length === 1 && info.activeList[0] === "local") { autoLabel = t("Nur lokale Kopie"); autoTone = "warning"; }
else if (info.activeList.length === 1 && info.activeList[0] === "internal") { autoLabel = t("Nur interner Speicher"); autoTone = "warning"; }
else { autoLabel = t("Aktiv ({0})", info.activeList.map(sa).join(", ")); autoTone = "accent"; }
}
autoDetail = autoTrig.length ? t("Auslöser: {0}", autoTrig.join(", ")) : t("Kein Auslöser aktiv");
}
const lastDate = (lastBk && lastBk.created_at) || status?.backups?.last_backup_at || "";
const lastDateFmt = lastDate ? fmtDateT(lastDate, t, lang) : "";
const dateParts = lastDateFmt.split("  ");
const lastDateOnly = dateParts[0] || "";
const lastTimeOnly = dateParts[1] || "";
const lastDest = lastBk ? destination2(lastBk.destination) : (lastDate ? t("Ziel unbekannt") : "");
const lastInfo = lastDate ? [lastTimeOnly, lastDest].filter(Boolean).join(" · ") : "";
const lastExt = data.lastExternal || null;
const lastExtScan = data.lastExtScan || null;
const lastExtTarget = lastExt ? [fmtDateT(lastExt.created_at, t, lang), destination2(lastExt.mirror && lastExt.mirror.verified === true && isExternalTarget(lastExt.mirror.destination) ? lastExt.mirror.destination : lastExt.destination), t("Geprüft")].filter(Boolean).join(" · ") : "";
const actionNeed = !online ? t("Keine Verbindung zum Sicherungsdienst") : (errors.config || errors.storage || errors.games || errors.lastBackup || errors.status) ? t("Daten sind unvollständig geladen") : autoLabel;
const showOvAuto = online && config && (autoTone === "danger" || autoTone === "warning");
const showOvBackups = (!lastExt || errors.lastBackup) && online;
const ovRows = [];
if (online) ovRows.push(["ovRefresh"]);
else if (connState === "offline") ovRows.push(["ovRetry"]);
const ovTop = ["ovGoStorage"];
if (showOvAuto) ovTop.push("ovGoAuto");
if (showOvBackups) ovTop.push("ovGoBackups");
ovRows.push(ovTop, ["ovSettings"], ["storage_m2", "storage_usb", "storage_internal"]);
const ovStay = () => false;
const ovNav = (key) => {
for (let r = 0; r < ovRows.length; r++) {
const row = ovRows[r], i = row.indexOf(key);
if (i < 0) continue;
const up = ovRows[r - 1], down = ovRows[r + 1];
return { nextFocusUp: up ? up[0] : "navTab0", nextFocusDown: down ? down[0] : void 0, nextFocusLeft: i > 0 ? row[i - 1] : ovStay, nextFocusRight: i < row.length - 1 ? row[i + 1] : ovStay };
}
return {};
};
return hs(F, { children: [
hs(View2, { style: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: ~24~ }, children: [
h(Tx, { size: "hero", children: t("Deine Spielstände") }),
online ? h(Button2, { title: t("Aktualisieren"), focusKey: "ovRefresh", ...ovNav("ovRefresh"), action: () => refresh(true) }) : h(DimButton, { title: t("Aktualisieren") })
] }),
!online && connState === "offline" ? h(Panel, { children: [
h(Tx, { tone: "danger", children: t("Dienst offline") }),
lastOkAt ? h(Tx, { size: "hint", children: t("Zuletzt verbunden: {0}", fmtEpoch(lastOkAt)) }) : null,
h(Tx, { size: "hint", children: t("Die angezeigten Daten sind möglicherweise veraltet.") }),
h(Tx, { size: "hint", children: t("Prüfe die Verbindung zum Sicherungsdienst und versuche es erneut.") }),
h(Button2, { title: t("Erneut verbinden"), focusKey: "ovRetry", ...ovNav("ovRetry"), action: () => refresh(true) })
] }) : null,
h(Panel, { children: [
h(Tx, { size: "section", children: t("Sicherungsstatus") }),
h(Tx, { tone: lastExt ? "accent" : "warning", children: t("Letzte geprüfte Kopie") + ": " + (errors.lastBackup ? t("Unbekannt") : lastExt ? lastExtTarget : t("Keine externe Sicherung nachgewiesen.") + (lastExtScan && lastExtScan.total > lastExtScan.scanned ? " · " + t("Nur {0} von {1} Sicherungen geprüft.", lastExtScan.scanned, lastExtScan.total) : "")) }),
h(Tx, { size: "hint", children: t("Nächstes Ziel") + ": " + (errors.storage || !storage ? t("Zielstatus unbekannt") : info.activeList.length ? info.activeList.map(destination2).join(" · ") : info.fallbackReady ? destination2(info.fallbackDest) + " (" + t("Ersatz") + ")" : t("Kein externes Ziel verfügbar")) }),
info.inactiveList && info.inactiveList.length ? h(Tx, { tone: "warning", size: "hint", children: t("Inaktiv ({0} nicht vorhanden)", info.inactiveList.map((d) => d === "usb" ? "USB" : d === "m2" ? "M.2" : destination2(d)).join(", ")) }) : null,
h(Tx, { size: "hint", tone: autoTone, children: t("Automatische Sicherung") + ": " + actionNeed }),
errors.storage && data.storageAt ? h(Tx, { size: "hint", children: t("Zuletzt gültig: {0}", fmtEpoch(data.storageAt)) }) : null,
config && status ? h(Tx, { size: "hint", children: [t("Mindestspielzeit"), ": ", config.minimum_playtime_minutes === 0 ? t("Keine Mindestspielzeit") : config.minimum_playtime_minutes + " " + t("Min."), " · ", config.only_changed_saves ? t("Nur geänderte Spielstände") : t("Auch unveränderte Spielstände werden gesichert."), " · ", autoDetail] }) : null,
hs(View2, { style: { flexDirection: "row", flexWrap: "wrap", gap: ~18~ }, children: [
h(Button2, { title: t("Speicherziele prüfen"), focusKey: "ovGoStorage", ...ovNav("ovGoStorage"), action: () => openSettingsAt(config && (config.backup_destinations?.[0] || config.backup_destination) ? "dest_" + (config.backup_destinations?.[0] || config.backup_destination) : "rowPanelGamedb") }),
showOvAuto ? h(Button2, { title: t("Automatik prüfen"), focusKey: "ovGoAuto", ...ovNav("ovGoAuto"), action: () => openSettingsAt("toggle_enabled") }) : null,
showOvBackups ? h(Button2, { title: t("Sicherungen"), focusKey: "ovGoBackups", ...ovNav("ovGoBackups"), action: () => navigate(2) }) : null
] })
] }),
hs(View2, { style: { flexDirection: "row", gap: ~24~ }, children: [
h(MetricCard, { label: t("Sicherungen"), value: status ? (counts.total ?? 0) : t("Lädt …"), info: status ? t("{0} geprüft", counts.verified ?? 0) : "" }),
h(MetricCard, { label: t("Gesicherte Spiele"), value: data.games ? savedGameCount : t("Lädt …"), info: status ? t("{0} belegt", formatBytes2(status?.backups?.total_bytes || 0)) : "" }),
h(MetricCard, { label: t("Letztes Backup"), value: lastDate ? lastDateOnly : (status ? t("Keine") : t("Lädt …")), info: lastDate ? lastInfo : "" })
] }),
hs(View2, { style: { borderRadius: ~24~, borderWidth: 2, borderColor: "#323A50", paddingHorizontal: ~30~, paddingVertical: ~24~, gap: ~18~, backgroundGradient: { type: "linear", to: "right", stops: [{ color: "#202440", offset: 0 }, { color: "#202B40", offset: 0.5 }, { color: "#171D30", offset: 1 }] } }, children: [
hs(View2, { style: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: ~24~, flexWrap: "wrap" }, children: [
hs(View2, { style: { flex: 1, minWidth: 0, gap: ~10~ }, children: [
h(Tx, { size: "section", children: t("Automatische Sicherung") }),
hs(View2, { style: { flexDirection: "row", alignItems: "center", gap: ~12~, flexWrap: "wrap" }, children: [
h(StatusDot, { online: !!(online && config && config.enabled && !status?.automation?.paused && autoTone === "accent") }),
h(Tx, { tone: autoTone, children: autoLabel })
] }),
config && status ? h(Tx, { size: "hint", children: config.minimum_playtime_minutes === 0 ? t("Ohne Mindestspielzeit") : t("Nach mindestens {0} Minuten Spielzeit", config.minimum_playtime_minutes) }) : h(Tx, { size: "hint", children: t("Lädt …") }),
config && status ? h(Tx, { size: "hint", tone: autoTrig.length ? "normal" : "warning", children: autoDetail }) : null,
config && status ? h(Tx, { size: "hint", children: config.only_changed_saves ? t("Nur geänderte Spielstände") : t("Auch unveränderte Spielstände werden gesichert.") }) : null,
config && status && info.fallbackReady ? h(Tx, { size: "hint", tone: "warning", children: t("Ersatzziel aktiv: {0}", destination2(info.fallbackDest)) }) : null
] }),
hs(View2, { style: { flexDirection: "row", flexWrap: "wrap", gap: ~18~ }, children: [
h(Button2, { title: t("Einstellungen"), focusKey: "ovSettings", ...ovNav("ovSettings"), action: () => navigate(5) })
] })
] })
] }),
h(View2, { style: { flexDirection: "row", gap: ~24~, flexWrap: "wrap" }, children: ["m2", "usb", "internal"].map((k) => {
const s = data.storage?.destinations?.[k];
return h(StorageCard, { key: k, id: k, label: destination2(k), storage: s, t, bytes: formatBytes2, loading: !data.storage, primary: (config?.backup_destinations?.length ? config.backup_destinations : [config?.backup_destination]).includes(k), fallback: info.fallbackReady ? info.fallbackDest === k : (data.storage?.active_destination === k && data.storage?.fallback_active && data.storage?.preferred_destination !== k), ...ovNav("storage_" + k) });
}) }),
h(Panel, { children: [
h(Tx, { size: "section", children: t("Backup-Speicherort") }),
...info.lines.map((l, i) => h(Tx, { size: "hint", children: l }, i)),
info.warning ? h(Tx, { tone: "warning", size: "hint", children: info.warning }) : null
] })
] });
};


const renderGamesList = () => {
const gamesErr = data.errors?.games || "";
const offlineNoGames = !data.games && connState === "offline";
return hs(F, { children: [
hs(View2, { style: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: ~24~, flexWrap: "wrap" }, children: [
hs(View2, { style: { flex: 1, minWidth: 0, gap: ~6~ }, children: [
h(Tx, { size: "hero", children: t("Spiele") }),
h(Tx, { size: "hint", children: t("{0} Titel mit Spielstand", visibleGames.length) }),
gActive ? h(Tx, { size: "hint", tone: "accent", children: t("Treffer: {0} von {1}", gameView(subGames).length, subGames.length) }) : null
] }),
hs(View2, { style: { flexDirection: "row", gap: ~18~, alignItems: "center", flexWrap: "wrap" }, children: [
h(Button2, { title: t("Suchen"), focusKey: "gameFilterOpen", nextFocusUp: "navTab1", nextFocusDown: focusFirstGame, action: () => openFilter("g") }),
!backupSelectDisabled && !gamesErr ? h(Button2, { title: t("Alle sichern"), focusKey: "backupAll", action: () => openConfirm({ method: "backup_select", b: { backup_id: "__batch__", game_name: "", user_id: "", created_at: "" }, users: [] }) }) : h(DimButton, { title: t("Alle sichern") })
] })
] }),
backupSelectDisabled || gamesErr ? h(Tx, { tone: "warning", size: "hint", children: gamesErr ? t("Spiele konnten nicht geladen werden.") + (gamesErr ? " · " + gamesErr : "") : backupSelectDisabled }) : null,
hs(View2, { style: { flexDirection: "row", alignItems: "center", gap: ~18~ }, children: [
h(KeyCap, { label: "L2" }),
h(SubTab, { title: t("Installierte Spiele mit Spielstand ({0})", installedGames.length), active: subTab === 0 }),
h(SubTab, { title: t("Nicht installierte Spiele mit Spielstand ({0})", notInstalledGames.length), active: subTab === 1 }),
h(KeyCap, { label: "R2" })
] }),
filterOpen === "g" ? h(Panel, { children: [
hs(View2, { style: { flexDirection: "row", gap: ~12~, flexWrap: "wrap" }, children: [
h(Button2, { title: t("Suchbegriff") + ": " + (gF.q || "–"), focusKey: "gameFilterQ", nextFocusDown: focusFirstGame, action: () => enterText({ title: t("Suchbegriff"), text: gF.q, maxLength: 60 }, (v) => setGF({ q: v.trim() })) }),
h(Button2, { title: t("Suche beenden"), focusKey: "gameFEnd", nextFocusDown: focusFirstGame, action: () => closeFilter(true) })
] })
] }) : null,
!data.games ? h(Panel, { children: [
h(Tx, { tone: gamesErr || offlineNoGames ? "danger" : "normal", children: gamesErr ? t("Spiele konnten nicht geladen werden.") + " · " + gamesErr : offlineNoGames ? t("Dienst offline") : t("Spiele werden geladen …") }),
offlineNoGames ? h(Tx, { size: "hint", children: t("Prüfe die Verbindung zum Sicherungsdienst und versuche es erneut.") }) : null,
h(Button2, { title: gamesErr || offlineNoGames ? t("Erneut versuchen") : t("Aktualisieren"), focusKey: "gamesRetry", action: () => refresh(true) })
] }) : gameView(subGames).length ? h(VirtualList, { ref: subList, data: gameView(subGames), keyExtractor: gameKey, numColumns: 3, itemHeight: 146, rowGap: 16, columnGap: 16, maxItemsPerFrame: 3, renderItem: gameRenderRef.current })
: h(Panel, { children: [h(Tx, { children: gF.q ? t("Keine Einträge.") : subTab === 0 ? t("Keine installierten Spiele mit Spielstand.") : t("Keine nicht installierten Spiele mit Spielstand.") }), h(Button2, { title: t("Aktualisieren"), focusKey: "gamesRetry2", action: () => refresh(true) })] }),
gamesErr && data.games ? h(Tx, { tone: "warning", size: "hint", children: t("Spiele konnten nicht geladen werden.") + " · " + gamesErr }) : null
] });
};

const renderBackupsList = (list) => {
const arr = list || data.backups || [];
const hasItems = arr.length > 0;
const filtered = data.backups.length > 0 && !hasItems;
const err = listErrorActive ? (data.backupsError || t("Sicherungen konnten nicht geladen werden.")) : "";
return hs(F, { children: [
listErrorActive ? h(Panel, { children: [
h(Tx, { tone: "danger", children: t("Sicherungen konnten nicht geladen werden.") + " · " + err }),
viewReady && hasItems && data.backupsAt ? h(Tx, { size: "hint", tone: "warning", children: t("Angezeigte Sicherungen sind möglicherweise veraltet.") + " · " + fmtEpoch(data.backupsAt) }) : null,
h(Button2, { title: t("Erneut versuchen"), focusKey: "bkRetryList", action: () => refresh(true) })
] }) : null,
!viewReady ? (listErrorActive ? null : offline ? offlineRetry() : h(Panel, { children: h(Tx, { children: t("Sicherungen werden geladen, bitte warten") }) }))
: hasItems ? h(VirtualList, { ref: bkListRef, data: arr, keyExtractor: bkKey, numColumns: 3, itemHeight: 170, rowGap: 16, columnGap: 16, maxItemsPerFrame: 3, renderItem: bkRenderRef.current })
: (!listErrorActive ? h(Panel, { children: [h(Tx, { children: filtered ? t("Keine Einträge.") : t("Keine Sicherungen vorhanden.") }), !filtered ? h(Button2, { title: t("Aktualisieren"), focusKey: "bkEmptyRefresh", action: () => refresh(true) }) : null] }) : null)
] });
};

const renderBackupDetail = (b) => {
if (!b) return null;
const running = (data.games || []).some((g) => g && g.running && (g.title_id === b.title_id || (b.save_title_id && g.save_title_id === b.save_title_id)));
const missing = b.payload_available === false || b.integrity_status === "missing";
const corrupt = b.integrity_status === "corrupt";
const primary = missing ? "Datei fehlt" : corrupt ? "Beschädigt" : b.integrity_status === "verified" ? "Geprüft" : "Ungeprüft";
const parts = [primary];
if (missing && corrupt) parts.push("Beschädigt");
parts.push(b.protected ? "Geschützt" : "Löschschutz inaktiv");
if (running) parts.push("Spiel läuft");
const bad = missing || corrupt;
const good = !bad && b.integrity_status === "verified";
const allMirrors = [];
if (b.mirror) allMirrors.push(b.mirror);
for (const m of (b.extra_mirrors || [])) if (m) allMirrors.push(m);
const hasBadMirror = b.mirror_errors?.length > 0 || allMirrors.some((m) => m.verified !== true);
const mirrorText = allMirrors.length ? allMirrors.map((m) => destination2(m.destination) + " · " + t(m.verified ? "Geprüft" : "Ungeprüft") + (m.fallback_from ? " (" + t("Ersatz") + " " + destination2(m.fallback_from) + ")" : "")).join(" · ") : t("Keiner");
const canMutate = !locked && !listErrorActive && !data.backupsIncomplete;
const canRestore = canMutate && !bad && b.integrity_status === "verified" && b.payload_available !== false && !running;
return hs(F, { children: [
hs(View2, { style: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: ~24~ }, children: [
h(View2, { style: { flex: 1, minWidth: 0 }, children: h(Tx, { size: "hero", lines: 2, children: b.game_name }) }),
h(Button2, { title: t("Zurück"), focusKey: "bkBack", action: closeBackup })
] }),
h(Panel, { children: [
hs(Tx, { children: [b.name || b.game_name, " · ", b.backup_id] }),
hs(Tx, { tone: bad ? "danger" : good ? "accent" : "warning", children: parts.map((p) => t(p)).join(" · ") }),
hs(Tx, { size: "hint", children: [t("Historischer Prüfstatus"), ": ", integrity2(b.integrity_status), " · ", t("Profil"), ": ", profileLabel(b.user_id) || "–"] }),
hs(Tx, { size: "hint", children: [formatDate2(b.created_at), " · ", b.platform || "PS5", " · ", b.title_id || "–"] }),
hs(Tx, { size: "hint", children: [formatBytes2(b.size_bytes), " · ", destination2(b.destination), " · ", t(typeLabel[b.backup_type] || b.backup_type)] }),
hs(Tx, { size: "hint", children: [t("Ursprüngliche Größe"), ": ", formatBytes2(b.size_uncompressed_bytes)] }),
hs(Tx, { size: "hint", children: [t("Auslöser"), ": ", b.trigger || t("Unbekannt"), " · ", t("Notiz"), ": ", b.note || t("Keine")] }),
hs(Tx, { size: "hint", children: ["SHA-256: ", b.checksum || t("Unbekannt")] }),
hs(Tx, { size: "hint", children: [t("Spiegel"), ": ", mirrorText] }),
Array.isArray(b.mirror_errors) && b.mirror_errors.length ? h(Tx, { tone: "warning", size: "hint", children: t("{0} fehlgeschlagen", b.mirror_errors.length) + " · " + b.mirror_errors.map((e) => destination2(e.destination) + " (" + e.error_code + ")").join(" · ") }) : null,
b.payload_available === false || b.integrity_status === "missing" ? h(Tx, { tone: "danger", size: "hint", children: t("Die Sicherungsdatei fehlt – Wiederherstellen ist nicht möglich.") }) : null,
b.integrity_status === "corrupt" ? h(Tx, { tone: "danger", size: "hint", children: t("Die Sicherung ist beschädigt – Wiederherstellen ist nicht möglich.") }) : null,
running ? h(Tx, { tone: "warning", size: "hint", children: t("Das Spiel läuft gerade und muss zuerst geschlossen werden.") }) : null,
listErrorActive ? h(Tx, { tone: "warning", size: "hint", children: t("Sicherungen konnten nicht geladen werden.") + " · " + (data.backupsError || "") }) : null,
hs(View2, { style: { flexDirection: "row", gap: ~18~, flexWrap: "wrap" }, children: [
canMutate ? h(Button2, { title: t("Integrität prüfen"), focusKey: "bkVerify", action: () => act("verify_backup", { backup_id: b.backup_id }) }) : h(DimButton, { title: t("Integrität prüfen") }),
canMutate && hasBadMirror && gdbHas("repair_backup_mirrors") ? h(Button2, { title: t("Kopien reparieren"), focusKey: "bkRepair", action: () => act("repair_backup_mirrors", { backup_id: b.backup_id }) }) : null,
canMutate ? h(Button2, { title: b.protected ? t("Schutz entfernen") : t("Schützen"), focusKey: "bkProtect", action: () => act("protect_backup", { backup_id: b.backup_id, protected: !b.protected }) }) : h(DimButton, { title: b.protected ? t("Schutz entfernen") : t("Schützen") }),
canRestore ? h(Button2, { title: t("Wiederherstellen"), focusKey: "bkRestore", action: () => confirmAction("restore_backup", b) }) : h(DimButton, { title: t("Wiederherstellen") }),
canMutate && !b.protected ? h(DangerButton, { title: t("Sicherung löschen"), focusKey: "bkDelete", action: () => confirmAction("delete_backup", b) }) : h(DimButton, { title: t("Sicherung löschen") }),
h(Button2, { title: t("Zurück"), focusKey: "bkBack2", action: closeBackup })
] })
] })
] });
};

const renderGameDetail = () => {
if (backup) return renderBackupDetail(selected || backup);
if (!game) {
return hs(F, { children: [
hs(View2, { style: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: ~24~ }, children: [
h(Tx, { size: "hero", children: gameMissing ? t("Spiel nicht mehr in der Liste") : t("Spiele") }),
h(Button2, { title: t("Zurück"), autoFocus: true, focusKey: "gameBack", action: closeGame })
] }),
h(Panel, { children: h(Tx, { tone: "danger", children: t("Das Spiel ist nicht mehr in der Liste.") }) })
] });
}
const userObjs = (game.users || []).filter((u) => u && u.user_id);
const users = userObjs.map((u) => u.user_id);
const running = !!game.running;
const excluded = config ? isExcluded(game, config.excluded_games) : false;
return hs(F, { children: [
hs(View2, { style: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: ~24~ }, children: [
h(View2, { style: { flex: 1, minWidth: 0 }, children: h(Tx, { size: "hero", lines: 2, children: game.name }) }),
h(Button2, { title: t("Zurück"), focusKey: "gameBack", action: closeGame })
] }),
h(Panel, { children: [
hs(View2, { style: { flexDirection: "row", gap: ~24~, alignItems: "flex-start" }, children: [
h(GameIcon, { large: true, game, base: connection.base, token: connection.token }),
hs(View2, { style: { flex: 1, minWidth: 0, gap: ~8~ }, children: [
h(Tx, { children: game.name }),
hs(Tx, { size: "hint", children: [game.platform, " · ", game.title_id, " · ", t("{0} Profile", users.length), " · ", formatBytes2(game.save_size_bytes)] }),
h(Tx, { tone: running ? "warning" : !game.has_save ? "normal" : "accent", size: "hint", children: running ? t("Spiel läuft") : game.has_save ? t("Spielstand vorhanden") : t("Kein Spielstand") }),
hs(Tx, { size: "hint", children: [t("Profile"), ": ", userObjs.length ? userObjs.map((u) => u.user_name || profileLabel(u.user_id) || u.user_id).join(", ") : "–"] }),
excluded ? h(Tx, { tone: "warning", size: "hint", children: t("Von der Automatik ausgeschlossen") }) : null
] })
] }),
hs(View2, { style: { flexDirection: "row", gap: ~18~, flexWrap: "wrap", alignItems: "center" }, children: [
h(Button2, { title: profile ? profileLabel(profile) : t("Alle Profile"), focusKey: "gameProfile", nextFocusDown: gameProfileMenu ? "gameProfileOpt_all" : void 0, active: !!profile, action: () => { setGameProfileMenu((v) => !v); } }),
h(Tx, { size: "hint", tone: profile ? "accent" : "normal", children: [t("Aktives Profil"), ": ", profile ? profileLabel(profile) : t("Alle Profile")] }),
!locked && game.has_save && !running ? h(Button2, { title: t("Jetzt sichern"), focusKey: "gameBackup", action: () => {
const nk = noteKeyOf(gameId, profile), ntxt = note.trim();
if (ntxt) pendingNoteClearRef.current = { key: nk };
act("create_backup", { title_id: game.title_id, ...(profile ? { user_id: profile } : {}), ...(ntxt ? { note: ntxt } : {}) }).then((ok) => { if (!ok && pendingNoteClearRef.current && pendingNoteClearRef.current.key === nk) pendingNoteClearRef.current = null; });
} }) : null,
!locked && game.has_save && !running ? h(Button2, { title: note ? t("Notiz ändern") : t("Notiz hinzufügen"), focusKey: "gameNote", action: () => enterText({ title: t("Optionale Sicherungsnotiz"), text: note, maxLength: 300 }, setNote) }) : null,
config && !locked ? h(Button2, { title: excluded ? t("Automatik erlauben") : t("Von Automatik ausschließen"), focusKey: "gameExclude", action: () => patchConfig("excluded_games", toggleExcluded(game, config.excluded_games)) }) : null,
h(Button2, { title: t("Alle Sicherungen"), focusKey: "gameAllBackups", action: () => navigate(2) })
] }),
gameProfileMenu ? hs(View2, { style: { gap: ~10~, paddingLeft: ~12~ }, children: [
h(Button2, { title: t("Alle Profile"), active: !profile, focusKey: "gameProfileOpt_all", action: () => switchProfile(null) }),
...userObjs.map((u) => h(Button2, { title: u.user_name || profileLabel(u.user_id) || u.user_id, active: profile === u.user_id, focusKey: "gameProfileOpt_" + u.user_id, action: () => switchProfile(u.user_id) }, u.user_id))
] }) : null,
note ? h(Tx, { size: "hint", tone: "accent", children: t("Notiz") + ": " + note }) : null,
listErrorActive ? h(Panel, { children: [h(Tx, { tone: "danger", children: t("Sicherungen konnten nicht geladen werden.") + " · " + (data.backupsError || "") }), h(Button2, { title: t("Erneut versuchen"), focusKey: "bkRetryList", action: () => refresh(true) })] }) : null
] }),
h(Tx, { size: "section", children: t("Sicherungen dieses Spiels") }),
renderBackupsList(),
hs(Panel, { children: [
h(Tx, { tone: "danger", size: "section", children: t("Gefahrenbereich") }),
h(Tx, { size: "hint", children: t("Das Löschen entfernt den Original-Spielstand dauerhaft von der Konsole. Vorher wird ein Sicherheits-Snapshot angelegt.") }),
running ? h(Tx, { tone: "warning", size: "hint", children: t("Das Spiel läuft gerade und muss zuerst geschlossen werden.") }) : null,
(!locked && game.has_save && gdbHas("delete_save_data") && (game.platform === "PS5" || game.platform === "PS4") && !running) ? h(DangerButton, { title: t("Spielstand löschen"), focusKey: "gameDelete", action: () => openDeleteSavePicker(game) }) : h(DimButton, { title: t("Spielstand löschen") })
] })
] });
};

const renderBackupsTab = () => {
if (selected || (backup && !viewReady)) return renderBackupDetail(selected || backup);
if (!viewReady && !listErrorActive && !offline) return h(Panel, { children: h(Tx, { children: t("Sicherungen werden geladen, bitte warten") }) });
const hasItems = data.backups.length > 0;
const restoreDisabledReason = !online ? t("Sicherungsdienst nicht erreichbar") : updBusyNow ? t("Update läuft – andere Aktionen sind gesperrt.") : planBusy ? t("Vorschau wird vorbereitet …") : locked ? t("Bitte kurz warten, ein Vorgang läuft") : listErrorActive ? t("Sicherungen konnten nicht geladen werden.") : data.backupsIncomplete ? t("Sicherungsliste unvollständig – bitte erneut prüfen.") : !viewReady ? t("Sicherungen werden geladen …") : !hasItems ? t("Keine Sicherungen vorhanden.") : "";
return hs(F, { children: [
hs(View2, { style: { flexDirection: "column", alignItems: "stretch", gap: ~14~ }, children: [
hs(View2, { style: { minWidth: 0, gap: ~6~ }, children: [
h(Tx, { size: "hero", children: t("Alle Sicherungen") }),
h(Tx, { size: "hint", children: viewReady ? t("{0} Sicherungen", data.total || data.backups.length) + (data.backupsIncomplete ? " · " + t("unvollständig") : "") : offline ? t("Dienst offline") : listErrorActive ? t("Sicherungen konnten nicht geladen werden.") : t("Lädt …") })
] }),
hs(View2, { style: { flexDirection: "row", alignItems: "center", gap: ~18~, flexWrap: "wrap" }, children: [
h(Button2, { title: t("Suchen"), focusKey: "bkFilterOpen", nextFocusUp: "navTab2", nextFocusDown: filterOpen === "b" ? "bkFilterQ" : void 0, action: () => openFilter("b") }),
(!locked && viewReady && online && !updBusyNow && !planBusy) ? h(Button2, { title: t("Externe Sicherungen suchen"), focusKey: "bkFindExternal", action: searchExternalBackups }) : h(DimButton, { title: t("Externe Sicherungen suchen") }),
!restoreDisabledReason ? h(Button2, { title: t("Alle wiederherstellen"), focusKey: "bkRestoreAll", action: prepareRestoreAll }) : h(DimButton, { title: t("Alle wiederherstellen") }),
h(DeleteAllButton, { title: t("Alle Sicherungen löschen"), focusKey: "bkDeleteAll", nextFocusDown: void 0, disabled: locked || !viewReady || !hasItems || listErrorActive || data.backupsIncomplete, action: () => {
if (locked || !viewReady || listErrorActive || data.backupsIncomplete) return;
const allowed = [], protectedIds = [], items = []; let invalid = 0, estimated = 0;
for (const b of data.backups) {
if (!b || typeof b.backup_id !== "string" || !/^backup_[0-9]+$/.test(b.backup_id)) { invalid++; continue; }
if (b.protected) { protectedIds.push(b.backup_id); continue; }
allowed.push(b.backup_id); items.push(b); estimated += Number(b.size_bytes) || 0;
}
setDeleteReport(null); setDeleteReportPage(0); openConfirm({ method: "delete_all", b: { backup_id: "__all_del__", game_name: "", user_id: "", created_at: "" }, plan: { ids: allowed, items, protected: protectedIds, invalid, estimated }, users: [] });
} })
] })
] }),
restoreDisabledReason && !modalOpen ? h(Tx, { tone: "warning", size: "hint", children: restoreDisabledReason }) : null,
bkActive ? h(Tx, { size: "hint", tone: "accent", children: t("Treffer: {0} von {1}", bkView.length, bkAll.length) + " · " + t("Filter aktiv – Aktionen für alle.") }) : null,
filterOpen === "b" ? h(Panel, { children: [
hs(View2, { style: { flexDirection: "row", gap: ~12~, flexWrap: "wrap" }, children: [
h(Button2, { title: t("Suchbegriff") + ": " + (bkF.q || "–"), focusKey: "bkFilterQ", action: () => enterText({ title: t("Suchbegriff"), text: bkF.q, maxLength: 60 }, (v) => setBF({ q: v.trim() })) }),
h(Button2, { title: t("Suche beenden"), focusKey: "bkFEnd", action: () => closeFilter(true) })
] })
] }) : null,
renderBackupsList(bkView)
] });
};


const renderReRegionDetail = (sel) => {
const inst = sel.installed;
let firstActionKey = "";
for (let i = 0; i < sel.saves.length; i++) {
const s = sel.saves[i], c = reChecks[s.title_id + "|" + inst.title_id];
const ri = reCompatInfo(c);
const backup = s.last_backup_id ? { backup_id: s.last_backup_id, title_id: s.title_id, game_name: s.name, user_id: s.user_id, platform: s.platform, region: s.region } : null;
if (ri.canPort && !locked && backup) { firstActionKey = "rePort_" + i; break; }
if (ri.state === "error") { firstActionKey = "reRetry_" + i; break; }
}
return hs(F, { children: [
hs(View2, { style: { flexDirection: "row", alignItems: "flex-start", justifyContent: "space-between", gap: ~24~ }, children: [
h(View2, { style: { flex: 1, minWidth: 0 }, children: h(Tx, { size: "hero", lines: 2, children: sel.name }) }),
h(View2, { style: { flexShrink: 0 }, children: h(Button2, { title: t("Zurück zur Liste"), autoFocus: true, focusKey: "reBack", action: closeRe, nextFocusDown: firstActionKey || void 0 }) })
] }),
hs(Panel, { children: [
hs(View2, { style: { flexDirection: "row", gap: ~24~, alignItems: "flex-start" }, children: [
h(GameIcon, { large: true, game: inst, base: connection.base, token: connection.token }),
hs(View2, { style: { flex: 1, minWidth: 0, gap: ~8~ }, children: [
h(Tx, { size: "hint", children: sel.name }),
h(Tx, { tone: "accent", children: t("Zielregion: {0}", regionName(sel.ir) || t("Unbekannt")) }),
hs(Tx, { size: "hint", children: [inst.title_id, " · ", inst.platform] })
] })
] }),
h(Tx, { size: "section", children: t("Spielstände mit anderer Title-ID") })
] }),
...sel.saves.map((s, idx) => {
const k = s.title_id + "|" + inst.title_id;
const c = reChecks[k];
const ri = reCompatInfo(c);
const tone = ri.tone;
const statusText = reCompatLabel(ri.state, t) + (ri.state === "unsupported" && c && (c.native_transfer?.reason_key || c.reason_key) ? " · " + reasonLabel(c.native_transfer?.reason_key || c.reason_key, t) : "");
const stale = reStale && !!c ? " · " + t("Wird aktualisiert …") : "";
const backup = s.last_backup_id ? { backup_id: s.last_backup_id, title_id: s.title_id, game_name: s.name, user_id: s.user_id, platform: s.platform, region: s.region } : null;
return h(View2, { style: { borderRadius: ~24~, borderWidth: 0, borderColor: "transparent" }, children: h(Panel, { children: [
hs(Tx, { children: [t("Herkunftsregion"), ": ", regionName(s.region) || t("Unbekannt"), " · ", t("Title-ID"), ": ", s.title_id, " · ", t("Profil"), ": ", profileLabel(s.user_id) || "–"] }),
hs(Tx, { size: "hint", children: [t("Datum und Uhrzeit"), ": ", fmtSaveTime(s.save_mtime), " · ", t("Speichergröße"), ": ", formatBytes2(s.save_size_bytes)] }),
hs(Tx, { tone, size: "hint", children: [t("Kompatibilitätsstatus"), ": ", statusText, stale] }),
c && c.compatibility_record?.limitations ? hs(Tx, { size: "hint", children: [t("Test"), ": ", c.compatibility_record.tested_at || "–", " · ", c.compatibility_record.limitations] }) : null,
hs(View2, { style: { flexDirection: "row", gap: ~18~, flexWrap: "wrap", alignItems: "center" }, children: [
ri.canPort && !locked && backup ? h(Button2, { title: t("Portieren"), focusKey: "rePort_" + idx, action: () => openPort(backup, inst.title_id) }) : null,
ri.canPort && !backup ? h(Tx, { size: "hint", children: t("Keine Sicherung vorhanden – bitte zuerst eine Sicherung dieses Spielstands erstellen.") }) : null,
ri.state === "error" ? h(Button2, { title: t("Erneut versuchen"), focusKey: "reRetry_" + idx, action: () => { const next = { ...reChecksRef.current }; delete next[k]; reChecksRef.current = next; setReChecks(next); setReRetryTick((v) => v + 1); } }) : null,
ri.state === "unavailable" ? h(Button2, { title: t("Datenbank aktualisieren"), focusKey: "reGdbUpdate_" + idx, action: () => updateGamedb(false) }) : null
] })
] }) }, s.title_id + "|" + s.user_id + "|" + idx);
})
] });
};
const renderReRegion = () => {
const groups = reView;
const sel = reSel && fullBackupReady ? groups.find((g) => g.installed.title_id === reSel) : null;
if (sel) return renderReRegionDetail(sel);
const reHasRollback = !!(!portDirty && lastPort && lastPort.snapshot_dir);
const regErr = data.errors?.games || "";
return hs(F, { children: [
hs(View2, { style: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: ~24~, flexWrap: "wrap" }, children: [
hs(View2, { style: { gap: ~6~, flex: 1, minWidth: 0 }, children: [
h(Tx, { size: "hero", children: t("Re-Region") }),
reHasRollback ? hs(Tx, { size: "hint", children: [t("Letzte Portierung"), ": ", lastPort.backup_title_id || "", " → ", lastPort.target_title_id || "", " · ", lastPort.created_at || ""] }) : h(Tx, { size: "hint", children: t("Saves mit abweichender Title-ID zur installierten Version") })
] }),
hs(View2, { style: { flexDirection: "row", alignItems: "center", gap: ~18~, flexWrap: "wrap" }, children: [
h(Button2, { title: t("Suchen"), focusKey: "reFilterOpen", nextFocusUp: "navTab3", nextFocusDown: focusFirstReRegion, nextFocusRight: !locked ? "reRefresh" : void 0, action: () => openFilter("r") }),
!locked ? h(Button2, { title: t("Aktualisieren"), focusKey: "reRefresh", nextFocusLeft: "reFilterOpen", action: () => { reChecksEpoch.current++; reInFlightRef.current = {}; reNeedAllRef.current = true; setReStale(true); setReRefreshTick((v) => v + 1); refresh(true); } }) : h(DimButton, { title: t("Aktualisieren") }),
(!locked && reHasRollback) ? h(Button2, { title: t("Portierung zurückrollen"), focusKey: "reRollback", action: () => openConfirm({ method: "rollback_region", b: lastPort, users: [] }) }) : h(DimButton, { title: t("Portierung zurückrollen") })
] })
] }),
reActive ? h(Tx, { size: "hint", tone: "accent", children: t("Treffer: {0} von {1}", reView.length, reGroups.length) }) : null,
filterOpen === "r" ? h(Panel, { children: [
hs(View2, { style: { flexDirection: "row", gap: ~12~, flexWrap: "wrap" }, children: [
h(Button2, { title: t("Suchbegriff") + ": " + (rF.q || "–"), focusKey: "reFilterQ", action: () => enterText({ title: t("Suchbegriff"), text: rF.q, maxLength: 60 }, (v) => setRF({ q: v.trim() })) }),
h(Button2, { title: t("Suche beenden"), focusKey: "reFEnd", action: () => closeFilter(true) })
] })
] }) : null,
data.games && !regErr && !fullBackupReady ? h(Panel, { children: [
h(Tx, { tone: "warning", children: fullBackupMessage }),
!backupSelectDisabled && !regErr ? h(Button2, { title: t("Alle sichern"), focusKey: "reFullBackup", action: () => setConfirm({ method: "backup_select", b: { backup_id: "__batch__", game_name: "", user_id: "", created_at: "" }, users: [] }) }) : h(DimButton, { title: t("Alle sichern") }),
backupSelectDisabled ? h(Tx, { size: "hint", children: backupSelectDisabled }) : null
] }) : null,
gdb.info && gdb.info.available === false ? h(Panel, { children: [
h(Tx, { tone: "warning", children: t("Datenbank nicht verfügbar") }),
h(Tx, { size: "hint", children: gdb.infoError || t("Datenbank nicht verfügbar") }),
online && gdbHas("install_gamedb_update") ? h(Button2, { title: t("Datenbank aktualisieren"), autoFocus: true, focusKey: "reGdbUpdate", action: () => updateGamedb(false) }) : null
] }) : !data.games ? h(Panel, { children: [
h(Tx, { tone: regErr || !online && connState === "offline", children: regErr ? t("Spiele konnten nicht geladen werden.") + " · " + regErr : (!online && connState === "offline") ? t("Dienst offline") : t("Spiele werden geladen …") }),
(!online && connState === "offline") ? h(Tx, { size: "hint", children: t("Prüfe die Verbindung zum Sicherungsdienst und versuche es erneut.") }) : null,
h(Button2, { title: regErr || (!online && connState === "offline") ? t("Erneut versuchen") : t("Aktualisieren"), focusKey: "reLoadingRefresh", action: () => refresh(true) })
] }) : !fullBackupReady ? null : groups.length ? h(VirtualList, { ref: reListRef, data: groups, keyExtractor: reKey, numColumns: 3, itemHeight: 182, rowGap: 16, columnGap: 16, maxItemsPerFrame: 3, renderItem: reRenderRef.current })
: h(Panel, { children: [h(Tx, { children: rF.q ? t("Keine Einträge.") : t("Keine Spielstände mit abweichender Title-ID gefunden.") }), h(Button2, { title: t("Aktualisieren"), focusKey: "reEmptyRefresh", action: () => refresh(true) })] })
] });
};

const renderReRegionSafe = () => {
try { return renderReRegion(); }
catch (e) {
return h(Panel, { children: hs(View2, { style: { gap: ~12~ }, children: [
h(Tx, { tone: "danger", children: t("Detailansicht konnte nicht geladen werden.") }),
h(Button2, { title: t("Zurück zur Liste"), autoFocus: true, focusKey: "reBack", action: () => setReSel(null) })
] }) });
}
};

const renderGamedbSettings = () => {
const gi = gdb.info;
const supported = gdbHas("get_gamedb_info");
return h(Panel, { children: [
hs(View2, { style: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: ~18~ }, children: [
h(Tx, { size: "section", children: t("Spiele-Datenbank") }),
!gdb.infoLoading && !locked && !configBusy && supported ? h(Button2, { title: t("Aktualisieren"), focusKey: "gdbRefresh", action: () => { const k = (manager.focused && manager.focused.props && manager.focused.props.focusKey) || ""; if (k) focusAfterRef.current = { keys: [k] }; loadGdbInfo(true); } }) : h(DimButton, { title: t("Aktualisieren") }),
!gdb.infoLoading && !locked && !configBusy && supported && gdbHas("install_gamedb_update") ? h(Button2, { title: t("Datenbank aktualisieren"), focusKey: "gdbUpdate", action: () => updateGamedb(false) }) : h(DimButton, { title: t("Datenbank aktualisieren") })
] }),
!supported ? h(Tx, { tone: "warning", size: "hint", children: t("Spiele-Datenbank wird von diesem Agenten nicht unterstützt.") }) : null,
gdb.infoLoading ? h(Tx, { size: "hint", children: t("Datenbank wird geladen …") }) : null,
gdb.infoError ? h(Tx, { tone: "danger", size: "hint", children: gdb.infoError }) : null,
gi ? hs(F, { children: [
hs(Tx, { tone: gi.available ? "accent" : "danger", size: "hint", children: [t("Status"), ": ", gi.available ? t("Verfügbar") : t("Nicht verfügbar"), gi.path ? " · " + gi.path : ""] }),
gi.available ? hs(F, { children: [
hs(Tx, { size: "hint", children: [t("Version"), ": ", gi.db_version || "–", " · ", t("Schema"), ": ", gi.schema_version || "–", " · ", t("Erstellt"), ": ", gi.generated_at || "–"] }),
hs(Tx, { size: "hint", children: [t("Quelle"), ": ", gi.source?.name || "–", " (", gi.source?.license || "–", ") · ", t("Größe"), ": ", formatBytes2(gi.database_size_bytes || 0)] }),
hs(Tx, { size: "hint", children: [t("Spiele"), ": ", gi.counts?.games ?? "–", " · ", t("Releases"), ": ", gi.counts?.releases ?? "–", " · ", t("Titel"), ": ", gi.counts?.titles ?? "–"] }),
gi.compat ? hs(Tx, { size: "hint", children: [t("Kompatibilität"), ": ", gi.compat.entries ?? 0, " · ", t("{0} ausstehend", gi.compat.sync_pending ?? 0)] }) : null,
hs(Tx, { size: "hint", children: [t("Cover-Cache"), ": ", gi.cover_cache?.files ?? 0, " ", t("Dateien"), " · ", formatBytes2(gi.cover_cache?.bytes || 0)] })
] }) : null,
hs(View2, { style: { flexDirection: "row", gap: ~18~, flexWrap: "wrap" }, children: [
!locked && !configBusy && supported && gdbHas("reload_gamedb") ? h(Button2, { title: t("Datenbank neu laden"), focusKey: "gdbReload", action: () => runGdbAction("reload_gamedb") }) : h(DimButton, { title: t("Datenbank neu laden") }),
!locked && !configBusy && supported && gdbHas("clear_cover_cache") ? h(Button2, { title: t("Cover-Cache leeren"), focusKey: "gdbClear", action: () => runGdbAction("clear_cover_cache") }) : h(DimButton, { title: t("Cover-Cache leeren") })
] })
] }) : null
] });
};

const destOptionNote = (opt) => {
if (opt === "none" || opt === "local") return "";
const info = data.storage?.destinations?.[opt];
if (!info) return t("Unbekannt");
if (!info.available) return t("Nicht verfügbar");
if (!info.writable) return t("Nur lesbar");
return "";
};

const chooseDest = (key, opt) => {
if (!config || configBusy) return;
if (opt === config[key]) { setSettingsMenu(null); return; }
const row = ROW_FOR_KEY[key] || (key === "backup_destination" ? "rowDest" : "rowFallback");
if (key === "backup_destination" && opt === config.fallback_destination && opt !== "none") {
confirmTriggerRef.current = row; setConfirmPage(0);
setConfirm({ method: "swap_targets", b: { backup_id: "__swap__", game_name: "", user_id: "", created_at: "" }, oldDest: config.backup_destination, newDest: opt, row, users: [] });
return;
}
if (key === "fallback_destination" && opt === config.backup_destination) { setMessage(t("Ziel und Ersatzziel müssen verschieden sein.")); return; }
const info = data.storage?.destinations?.[opt];
const isLocal = opt === "local" || opt === "none";
const unavailable = !isLocal && !(info && info.available && info.writable);
if (unavailable) { confirmTriggerRef.current = row; setConfirmPage(0); setConfirm({ method: "set_dest_unavailable", b: { backup_id: "__cfg__", game_name: opt, user_id: "", created_at: "" }, key, opt, row, users: [] }); }
else patchConfig(key, opt, row);
};

const optionKeyFor = (rowId, value) => rowId === "rowDest" ? "opt_dest_" + value : rowId === "rowFallback" ? "opt_fallback_" + value : rowId === "rowLanguage" ? "opt_lang_" + value : "opt_" + rowId + "_" + String(value);
const settingsFocusKeyFor = (menu, custom) => {
if (!menu) return "";
if (custom && custom.row === menu) return "num_" + menu + "_save";
if (menu === "rowLanguage") return "opt_lang_" + languagePreference;
if (menu === "rowDest") return "opt_dest_" + (config?.backup_destination || "");
if (menu === "rowFallback") return "opt_fallback_" + (config?.fallback_destination || "");
if (menu === "rowMinPlaytime") { const v = config?.minimum_playtime_minutes; return "opt_rowMinPlaytime_" + String(v); }
if (menu === "rowMaxVersions") { const v = config?.max_versions; return "opt_rowMaxVersions_" + String(v); }
if (menu === "rowNotify") return "opt_rowNotify_" + (config?.notifications || "");
if (menu.indexOf("toggle_") === 0) { const k = menu.slice(7); return "opt_" + menu + "_" + String(!!config?.[k]); }
if (menu === "rowReduceMotion") return "opt_rowReduceMotion_" + String(!!reduceMotion);
return "";
};

const pickSetting = (rowId, value, current) => {
if (configBusy) { setMessage(t("Einstellungen werden gespeichert …")); return; }
if (value === current) { setSettingsMenu(null); setCustomEdit(null); return; }
if (rowId === "rowLanguage") { setSettingsMenu(null); selectLanguage(value); return; }
if (rowId === "rowDest") { setSettingsMenu(null); chooseDest("backup_destination", value); return; }
if (rowId === "rowFallback") { setSettingsMenu(null); chooseDest("fallback_destination", value); return; }
if (rowId === "rowNotify") { setSettingsMenu(null); patchConfig("notifications", value, rowId); return; }
if (rowId === "rowReduceMotion") { setSettingsMenu(null); if (value === reduceMotion) return; try { FileSystem.writeFile(FileSystem.dataDir + "/saveguard-motion.json", JSON.stringify({ reduceMotion: !!value }), { sync: true }); setReduceMotion(value); setCfgStatus({ row: "rowReduceMotion", state: "saved", message: "" }); } catch (e) { setCfgStatus({ row: "rowReduceMotion", state: "failed", message: e && e.message ? String(e.message) : t("Nicht gespeichert") }); setMessage(t("Nicht gespeichert") + ": " + (e && e.message ? e.message : "")); } return; }
if (rowId === "rowMinPlaytime") { setSettingsMenu(null); patchConfig("minimum_playtime_minutes", Number(value), rowId); return; }
if (rowId === "rowMaxVersions") { setSettingsMenu(null); patchConfig("max_versions", Number(value), rowId); return; }
if (rowId.indexOf("toggle_") === 0) { const key = rowId.slice(7); setSettingsMenu(null); patchConfig(key, value, rowId); return; }
setSettingsMenu(null);
};

const focusHint = (key, children) => h(motion.View, { focusKey: key, onPress: () => {}, whileFocus: lift, transition: focusTransition, style: (st) => [{ borderRadius: ~18~, borderWidth: ~3~, borderColor: "transparent", padding: ~6~ }, st.focused ? { borderColor: "#FFFFFF" } : null], children: hs(Tx, { size: "hint", children }) }, key);
const renderSettings = () => h(FocusScope, { wrap: true, children: renderSettingsBody() });
const renderSettingsBody = () => {
const stInfo = getStorageInfo();
const selectedDests = config ? ((Array.isArray(config.backup_destinations) && config.backup_destinations.length ? config.backup_destinations : [config.backup_destination]).filter(Boolean)) : [];
const toggleDestination = (opt) => {
if (!config || configBusy) return;
let next = selectedDests.includes(opt) ? selectedDests.filter((x) => x !== opt) : selectedDests.concat([opt]);
if (!next.length) { setMessage(t("Mindestens ein Speicherziel auswählen.")); return; }
if (opt === "local") next = ["local"]; else next = next.filter((x) => x !== "local");
const kf = currentFocus(); setSettingsMenu(null);
patchConfigPatch({ backup_destinations: next, backup_destination: next[0] }, kf || ("dest_" + opt));
};
const relParas = releaseText(upd.changelog || "");
const preview = trimWords(relParas.join(" "), 360);
const supportedGdb = gdbHas("get_gamedb_info");
const connLocked = !!(busy || active || updBusyNow || configBusy);
const cfgBlockReason = !online ? t("Sicherungsdienst nicht erreichbar") : updBusyNow ? t("Update läuft – andere Aktionen sind gesperrt.") : (busy || active) ? t("Bitte kurz warten, ein Vorgang läuft") : data.errors?.config ? t("Konfiguration konnte nicht geladen werden.") : "";
const retryCfg = () => { const lp = cfgLastPatchRef.current; if (!lp) return; if (lp.patch) patchConfigPatch(lp.patch, lp.row); else patchConfig(lp.key, lp.value, lp.row); };
const rowStatus = (rowId) => {
const st = cfgStatus.row === rowId ? cfgStatus : null;
if (!st) return h(View2, { style: { minHeight: ~26~, justifyContent: "center" } });
if (st.state === "saving") return h(View2, { style: { minHeight: ~26~, justifyContent: "center" }, children: h(Tx, { size: "hint", tone: "warning", children: t("Speichert …") }) });
if (st.state === "saved") return h(View2, { style: { minHeight: ~26~, justifyContent: "center" }, children: h(Tx, { size: "hint", tone: "accent", children: t("Gespeichert") }) });
return h(View2, { style: { minHeight: ~26~, flexDirection: "row", alignItems: "center", gap: ~12~, flexWrap: "wrap" }, children: [
h(Tx, { size: "hint", tone: "danger", children: t("Nicht gespeichert") + (st.message ? " · " + st.message : "") }),
h(Button2, { title: t("Erneut versuchen"), focusKey: "cfgRetry_" + rowId, action: retryCfg })
] });
};
const rowAction = (rowId) => () => {
if (configBusy) { setMessage(t("Einstellungen werden gespeichert …")); return; }
if (cfgBlockReason) { setMessage(cfgBlockReason); return; }
if (settingsMenu === rowId) { setSettingsMenu(null); setCustomEdit(null); return; }
setCustomEdit(null); setSettingsPanel(null); setSettingsMenu(rowId);
};
const settingRow = (rowId, label, value, options) => {
const open = settingsMenu === rowId;
const custom = customEdit && customEdit.row === rowId;
return hs(View2, { style: { gap: ~4~ }, children: [
h(Row3, { label, value, focusKey: rowId, selected: true, action: rowAction(rowId) }),
open ? (custom ? renderCustomEdit(customEdit) : hs(View2, { style: { gap: ~10~, paddingLeft: ~12~, paddingRight: ~4~ }, children: options })) : null,
rowStatus(rowId)
] }, rowId);
};
const optButton = (rowId, value, label, current, note) => h(Button2, { title: label + (note ? " · " + note : ""), active: value === current, focusKey: optionKeyFor(rowId, value), action: () => pickSetting(rowId, value, current) }, String(value));
const boolOptions = (rowId, key) => [true, false].map((v) => optButton(rowId, v, yes(v), !!config[key]));
const renderCustomEdit = (ce) => {
const isMin = ce.key === "minimum_playtime_minutes";
const curVal = config ? config[ce.key] : "";
const setDraft = (v) => setCustomEdit((x) => x && x.row === ce.row ? { ...x, value: Math.max(x.min, Math.min(x.max, v)) } : x);
const saveDraft = () => {
if (configBusy) { setMessage(t("Einstellungen werden gespeichert …")); return; }
const val = ce.value; setCustomEdit(null); setSettingsMenu(null);
if (val === curVal) return;
patchConfig(ce.key, val, ce.row);
};
const cancelDraft = () => { setCustomEdit(null); setSettingsMenu(ce.row); };
return hs(View2, { style: { gap: ~10~, paddingLeft: ~12~, paddingRight: ~4~ }, children: [
h(Tx, { size: "hint", tone: "accent", children: t("Eigener Wert") + ": " + ce.value + (isMin ? " " + t("Min.") : "") + " · " + t("Erlaubt: {0} bis {1}", ce.min, ce.max) }),
hs(View2, { style: { flexDirection: "row", gap: ~10~, flexWrap: "wrap" }, children: [
ce.value <= ce.min ? h(DimButton, { title: "-10" }) : h(Button2, { title: "-10", focusKey: "num_" + ce.row + "_m10", action: () => setDraft(ce.value - 10) }),
ce.value <= ce.min ? h(DimButton, { title: "-1" }) : h(Button2, { title: "-1", focusKey: "num_" + ce.row + "_m1", action: () => setDraft(ce.value - 1) }),
ce.value >= ce.max ? h(DimButton, { title: "+1" }) : h(Button2, { title: "+1", focusKey: "num_" + ce.row + "_p1", action: () => setDraft(ce.value + 1) }),
ce.value >= ce.max ? h(DimButton, { title: "+10" }) : h(Button2, { title: "+10", focusKey: "num_" + ce.row + "_p10", action: () => setDraft(ce.value + 10) })
] }),
hs(View2, { style: { flexDirection: "row", gap: ~10~, flexWrap: "wrap" }, children: [
h(Button2, { title: t("Wert eingeben"), focusKey: "num_" + ce.row + "_kb", action: () => enterText({ title: isMin ? t("Mindestspielzeit in Minuten") : t("Versionen je Spiel und Profil"), text: String(ce.value), type: "number", maxLength: 4 }, (txt) => { if (!/^\d+$/.test(txt) || Number(txt) < ce.min || Number(txt) > ce.max) { setMessage(t("Erlaubt: {0} bis {1}", ce.min, ce.max)); return; } setDraft(Number(txt)); }) }),
h(Button2, { title: t("Übernehmen"), focusKey: "num_" + ce.row + "_save", action: saveDraft }),
h(Button2, { title: t("Abbrechen"), focusKey: "num_" + ce.row + "_cancel", action: cancelDraft })
] })
] });
};
const togglePanel = (id) => {
if (configBusy) return;
setSettingsMenu(null); setCustomEdit(null);
const closing = settingsPanel === id;
setSettingsPanel(closing ? null : id);
if (!closing) focusAfterRef.current = { keys: [id === "gamedb" ? "gdbRefresh" : id === "updates" ? "updCheck" : "aboutStart"] };
};
const panelRow = (id, rowKey, label, value) => hs(View2, { style: { gap: ~4~ }, children: [
h(Row3, { label, value, focusKey: rowKey, selected: false, action: () => togglePanel(id) }),
settingsPanel === id ? h(View2, { style: { gap: ~14~, paddingTop: ~6~ }, children: id === "gamedb" ? renderGamedbSettings() : id === "updates" ? renderUpdatesPanel() : renderAboutPanel() }) : null
] }, rowKey);
const renderUpdatesPanel = () => h(Panel, { children: [
h(Tx, { size: "section", children: t("Updates") }),
hs(Tx, { size: "hint", children: [t("GUI-Version"), ": v", APP_VERSION] }),
hs(Tx, { size: "hint", children: [t("Agent-Version"), ": ", status?.service?.backend_version || "–"] }),
hs(Tx, { size: "hint", children: [t("Verfügbare Version"), ": ", upd.latest ? "v" + updVer : "–"] }),
hs(Tx, { tone: upd.status === "available" || upd.status === "uptodate" || upd.status === "installed" ? "accent" : upd.status === "failed" || upd.status === "no_internet" ? "danger" : "normal", size: "hint", children: [t("Status"), ": ", updStatusText] }),
hs(Tx, { size: "hint", children: [t("Letzte Update-Prüfung"), ": ", upd.lastCheck ? fmtEpoch(upd.lastCheck) : t("Nie")] }),
h(Tx, { size: "hint", children: t("App-Update gilt nur für diese lokale App-Installation.") }),
updBusyNow ? hs(F, { children: [h(ProgressTrack, { percent: upd.percent || 0 }), h(Tx, { tone: "warning", size: "hint", children: t("Während der Installation nicht die Konsole ausschalten.") })] }) : null,
upd.status === "installed" && upd.installStateSaved === false ? h(Tx, { tone: "danger", size: "hint", children: t("App gestartet, Installationsstatus nicht gespeichert.") + (upd.installStateError ? " · " + upd.installStateError : "") }) : null,
upd.status === "failed" && upd.error ? hs(Tx, { tone: "danger", size: "hint", children: [t("Details"), ": ", upd.error] }) : null,
upd.status === "no_internet" ? h(Tx, { size: "hint", children: t("Prüfe die Internetverbindung der Konsole und versuche es erneut.") }) : null,
upd.status === "available" ? h(Tx, { size: "hint", children: t("Das Update wird heruntergeladen, überprüft und anschließend installiert. SaveGuard startet danach neu.") }) : null,
relParas.length ? hs(F, { children: [
h(Tx, { size: "hint", tone: "accent", children: t("Änderungen in v{0}", updVer) }),
...((showFullRelease ? relParas : [preview]).filter(Boolean).map((p, i) => h(Tx, { size: "hint", children: p }, i))),
relParas.join(" ").length > 360 ? h(Button2, { title: showFullRelease ? t("Vorschau anzeigen") : t("Vollständige Änderungen"), focusKey: "updReleaseToggle", action: () => setShowFullRelease((v) => !v) }) : null
] }) : null,
hs(View2, { style: { flexDirection: "row", gap: ~18~, flexWrap: "wrap" }, children: [
upd.status === "checking" || updBusyNow ? h(DimButton, { title: t(updBusyNow ? updText : "Suche nach Updates …") }) : h(Button2, { title: t("Nach Updates suchen"), focusKey: "updCheck", action: () => checkUpdate() }),
upd.status === "available" && !updLocked && !configBusy ? h(Button2, { title: t("Jetzt aktualisieren"), focusKey: "updInstall", action: () => setConfirm({ method: "update_install", b: { backup_id: "__update__", game_name: "v" + updVer, user_id: "", created_at: "" }, users: [] }) }) : h(DimButton, { title: t("Jetzt aktualisieren") })
] })
] });
const aboutClose = (key) => h(Button2, { title: t("Schließen"), focusKey: key, action: () => { setSettingsPanel(null); focusAfterRef.current = { keys: ["rowPanelAbout"] }; } });
const renderAboutPanel = () => h(Panel, { children: [
h(Tx, { size: "section", children: t("Über SaveGuard") }),
aboutClose("aboutStart"),
hs(Tx, { size: "hint", children: [t("GUI-Version"), ": v", APP_VERSION] }),
hs(Tx, { size: "hint", children: [t("Agent-Version"), ": ", status?.service?.backend_version || "–"] }),
status?.console?.firmware_support && hs(Tx, { size: "hint", tone: status.console.firmware_support === "tested" ? "accent" : "warning", children: ["PS5 FW ", status.console.firmware || "–", " · ", status.console.firmware_support] }),
...stInfo.lines.map((l, i) => h(Tx, { size: "hint", children: l }, i)),
stInfo.warning ? h(Tx, { tone: "warning", size: "hint", children: stInfo.warning }) : null,
focusHint("aboutReRegion", [t("Re-Region"), ": Beta · ", t("Bitte starte das Zielspiel und prüfe, ob der Spielstand geladen wird. Die Bestätigung wird nie automatisch gesetzt.")]),
data.warnings.length > 0 ? hs(F, { children: [
h(Tx, { tone: "danger", children: t("Konfigurationswarnungen") }),
...data.warnings.map((w, i) => focusHint("warning_" + i, [w.field || "", ": ", w.message || w.reason || JSON.stringify(w)]))
] }) : null,
aboutClose("aboutClose")
] });
return hs(F, { children: [
h(Tx, { size: "hero", children: t("Einstellungen") }),
h(Tx, { size: "section", children: t("Datenbank, Updates und Über") }),
config || !data.errors?.config ? panelRow("gamedb", "rowPanelGamedb", t("Spiele-Datenbank"), supportedGdb ? (gdb.info?.available ? t("Verfügbar") : gdb.infoLoading ? t("Lädt …") : t("Nicht verfügbar")) : t("Nicht unterstützt")) : null,
panelRow("updates", "rowPanelUpdates", t("Updates"), upd.status === "available" ? t("Verfügbar") + " · v" + updVer : upd.status === "checking" || upd.status === "downloading" ? updText + (upd.percent ? " " + upd.percent + " %" : "") : t("Installiert: {0}", "v" + APP_VERSION)),
panelRow("about", "rowPanelAbout", t("Über SaveGuard"), "GUI v" + APP_VERSION + " · " + t("Agent-Version") + " " + (status?.service?.backend_version || "-")),
!online || cfgBlockReason ? h(Tx, { tone: "warning", size: "hint", focusKey: "cfgBlockedHint", children: cfgBlockReason || t("Nur lesbar – Verbindung fehlt") }) : null,
h(Tx, { size: "section", children: t("Automatische Sicherung") }),
config ? hs(F, { children: [
settingRow("toggle_enabled", t("Automatische Sicherung"), yes(config.enabled), boolOptions("toggle_enabled", "enabled")),
settingRow("toggle_backup_on_game_exit", t("Bei Spielende"), yes(config.backup_on_game_exit), boolOptions("toggle_backup_on_game_exit", "backup_on_game_exit")),
settingRow("toggle_backup_on_game_switch", t("Bei Spielwechsel"), yes(config.backup_on_game_switch), boolOptions("toggle_backup_on_game_switch", "backup_on_game_switch")),
settingRow("toggle_only_changed_saves", t("Nur geänderte Spielstände"), yes(config.only_changed_saves), boolOptions("toggle_only_changed_saves", "only_changed_saves")),
settingRow("toggle_fallback_enabled", t("Ersatzziel verwenden"), yes(config.fallback_enabled), boolOptions("toggle_fallback_enabled", "fallback_enabled")),
settingRow("rowMinPlaytime", t("Mindestspielzeit"), config.minimum_playtime_minutes === 0 ? t("Keine Mindestspielzeit") : config.minimum_playtime_minutes + " " + t("Min."), [0, 5, 10, 15, 30, 60].concat([0, 5, 10, 15, 30, 60].includes(config.minimum_playtime_minutes) ? [] : [config.minimum_playtime_minutes]).map((v) => optButton("rowMinPlaytime", v, v === 0 ? t("Keine Mindestspielzeit") : v + " " + t("Min."), config.minimum_playtime_minutes)).concat([h(Button2, { title: t("Eigener Wert …"), focusKey: "opt_rowMinPlaytime_custom", action: () => { if (configBusy) return; setSettingsPanel(null); setCustomEdit({ row: "rowMinPlaytime", key: "minimum_playtime_minutes", min: 0, max: 1440, value: config.minimum_playtime_minutes }); } }, "custom")])),
h(Tx, { size: "section", children: t("Speicher") }),
h(Tx, { children: t("Speicherziele") }),
...targets.map((opt) => { const sel = selectedDests.includes(opt); return h(Button2, { key: "destOpt_" + opt, title: (sel ? "[x] " : "[ ] ") + destination2(opt), active: sel, focusKey: "dest_" + opt, action: () => toggleDestination(opt) }); }),
settingRow("rowFallback", t("Ersatzziel"), destination2(config.fallback_destination), ["none"].concat(targets.filter((x) => !selectedDests.includes(x))).map((opt) => optButton("rowFallback", opt, destination2(opt), config.fallback_destination, destOptionNote(opt)))),
selectedDests.includes(config.fallback_destination) ? h(Tx, { tone: "danger", size: "hint", children: t("Ziel und Ersatzziel müssen verschieden sein.") }) : null,
h(Panel, { children: [
h(Tx, { size: "section", children: t("Speicherinformationen") }),
...(data.errors?.storage ? [h(Tx, { tone: "danger", size: "hint", children: t("Nicht verfügbar") })] : ["m2", "usb", "internal", "local"].map((k) => {
const raw = data.storage?.destinations?.[k];
const sd = raw || (k === "local" && data.storage?.local ? { ...data.storage.local, available: true, writable: true } : null);
if (!sd) return h(Tx, { key: "si_" + k, size: "hint", children: [destination2(k), ": ", t("Unbekannt")] });
if (!sd.available) return h(Tx, { key: "si_" + k, size: "hint", children: [destination2(k), ": ", t("Nicht angeschlossen")] });
const tot = Number(sd.total_bytes), free = Number(sd.free_bytes);
if (!(tot > 0) || !Number.isFinite(free) || free < 0) return h(Tx, { key: "si_" + k, size: "hint", children: [destination2(k), ": ", t("Unbekannt")] });
const used = Math.max(0, Math.min(tot, tot - free)), pct = Math.max(0, Math.min(100, Math.round(used * 100 / tot)));
return hs(View2, { key: "si_" + k, style: { gap: ~6~ }, children: [
h(Tx, { children: destination2(k) }),
h(Tx, { size: "hint", children: [t("Gesamt"), ": ", formatBytes2(tot), " · ", t("Frei"), ": ", formatBytes2(free), " · ", t("Belegt"), ": ", formatBytes2(used), " (", pct, " %)"] }),
h(View2, { style: { height: ~10~, borderRadius: 9999, backgroundColor: "#111525", overflow: "hidden" }, children: h(View2, { style: { height: ~10~, borderRadius: 9999, backgroundColor: pct > 90 ? "#FF9BA7" : "#A4A6FF", width: pct + "%" } }) })
] });
})),
stInfo.warning ? h(Tx, { tone: "warning", size: "hint", children: stInfo.warning }) : null
] }),
h(Tx, { size: "section", children: t("Aufbewahrung") }),
settingRow("rowMaxVersions", t("Versionen je Spiel und Profil"), String(config.max_versions), [1, 3, 5, 10, 20, 50].concat([1, 3, 5, 10, 20, 50].includes(config.max_versions) ? [] : [config.max_versions]).map((v) => optButton("rowMaxVersions", v, String(v), config.max_versions)).concat([h(Button2, { title: t("Eigener Wert …"), focusKey: "opt_rowMaxVersions_custom", action: () => { if (configBusy) return; setSettingsPanel(null); setCustomEdit({ row: "rowMaxVersions", key: "max_versions", min: 1, max: 50, value: config.max_versions }); } }, "custom")])),
settingRow("toggle_keep_weekly_backup", t("Wöchentliche Version behalten"), yes(config.keep_weekly_backup), boolOptions("toggle_keep_weekly_backup", "keep_weekly_backup")),
settingRow("toggle_keep_monthly_backup", t("Monatliche Version behalten"), yes(config.keep_monthly_backup), boolOptions("toggle_keep_monthly_backup", "keep_monthly_backup")),
settingRow("toggle_verify_integrity", t("Integrität automatisch prüfen"), yes(config.verify_integrity), boolOptions("toggle_verify_integrity", "verify_integrity"))
] }) : h(Panel, { children: [h(Tx, { children: t("Konfiguration wird geladen oder Dienst nicht erreichbar.") }), h(Button2, { title: t("Aktualisieren"), focusKey: "cfgRetry", action: () => refresh(true) })] }),
h(Tx, { size: "section", children: t("Bedienung und Sprache") }),
config ? hs(F, { children: [
settingRow("rowNotify", t("Benachrichtigungen"), { all: t("Alle"), errors: t("Nur Fehler"), none: t("Aus") }[config.notifications] || config.notifications, [["all", t("Alle")], ["errors", t("Nur Fehler")], ["none", t("Aus")]].map(([v, label]) => optButton("rowNotify", v, label, config.notifications))),
settingRow("toggle_logging", t("Protokoll aktivieren"), yes(config.logging), boolOptions("toggle_logging", "logging"))
] }) : null,
hs(View2, { style: { gap: ~4~ }, children: [
h(Row3, { label: t("Sprache auswählen"), value: languagePreference === "auto" ? t("Systemsprache (automatisch)") + " · " + languages[lang] : languages[lang], focusKey: "rowLanguage", selected: true, action: () => { if (settingsMenu === "rowLanguage") { setSettingsMenu(null); return; } setCustomEdit(null); setSettingsPanel(null); setSettingsMenu("rowLanguage"); } }),
settingsMenu === "rowLanguage" ? hs(View2, { style: { gap: ~10~, paddingLeft: ~12~, paddingRight: ~4~ }, children: [
h(Button2, { title: t("Systemsprache (automatisch)"), active: languagePreference === "auto", focusKey: "opt_lang_auto", action: () => pickSetting("rowLanguage", "auto", languagePreference) }),
...Object.entries(languages).map(([code, name]) => h(Button2, { title: name, active: languagePreference === code, focusKey: "opt_lang_" + code, action: () => pickSetting("rowLanguage", code, languagePreference) }, code))
] }) : null
] }),
] });
};


const offlineRetry = () => h(Button2, { title: t("Erneut verbinden"), focusKey: "offlineRetry", action: () => refresh(true) });
const renderLogs = () => {
if (logSel) {
const v = logSel;
return hs(F, { children: [
hs(View2, { style: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: ~24~ }, children: [
h(Tx, { size: "hero", lines: 2, children: t("Ereignisdetails") }),
h(Button2, { title: t("Zurück zur Liste"), autoFocus: true, focusKey: "logBack", action: () => { setLogSel(null); focusAfterRef.current = { keys: ["log_" + v.uid] }; } })
] }),
h(Panel, { children: [
h(Tx, { tone: v.tone, children: v.title }),
hs(Tx, { size: "hint", children: [formatDate2(v.time), " · ", t("Schweregrad"), ": ", v.tone === "danger" ? t("Fehler") : v.tone === "warning" ? t("Warnung") : t("Information")] }),
v.affected ? hs(Tx, { size: "hint", children: [t("Betroffen"), ": ", v.affected] }) : null,
h(Tx, { children: v.summary }),
hs(Tx, { size: "hint", children: [t("Ereignis-ID"), ": ", v.event] }),
v.details && v.details !== "–" ? focusHint("logDetails", [t("Details"), ": ", v.details]) : null,
v.next ? h(Tx, { size: "hint", tone: "warning", children: v.next }) : null
] })
] });
}
const merged = logPending;
const logs = data.logs || [];
return hs(F, { children: [
h(Tx, { size: "hero", children: t("Ereignisprotokoll") }),
h(Tx, { size: "hint", children: t("Letzte {0} Ereignisse", logs.length) + " · " + t("Es werden höchstens 30 Einträge geladen.") }),
merged.length ? h(Button2, { title: t("Neue Ereignisse anzeigen ({0})", merged.length), focusKey: "logNew", action: () => {
const fk = currentFocus();
const anchor = (fk && fk.indexOf("log_") === 0 && fk !== "logNew") ? fk : (logs.length ? "log_" + logUid(logs[0], 0) : "");
const mergedRaw = logPendingRef.current.concat(data.logs || []);
const mergedLogs = mergedRaw.slice(0, 120);
const cut = mergedRaw.length - mergedLogs.length;
logPendingRef.current = []; setLogPending([]);
if (cut > 0) { logDroppedRef.current += cut; setLogDropped(logDroppedRef.current); }
if (anchor && anchor !== "logNew") focusAfterRef.current = { keys: [anchor] };
setData((old) => ({ ...old, logs: mergedLogs }));
} }) : null,
logDropped > 0 ? h(Tx, { tone: "warning", size: "hint", children: t("Ältere ungelesene Ereignisse wurden gekürzt ({0}).", logDropped) }) : null,
data.logsError ? h(Panel, { children: [
h(Tx, { tone: "danger", size: "hint", children: t("Protokoll konnte nicht geladen werden: {0}", data.logsError) }),
h(Button2, { title: t("Erneut laden"), focusKey: "logRetry", action: () => { setData((old) => ({ ...old, logsLoaded: false, logsError: "" })); refresh(true); } })
] }) : null,
!data.logsLoaded ? offline ? offlineRetry() : h(Panel, { children: [h(Tx, { children: t("Protokolle werden geladen …") }), h(Button2, { title: t("Zurück"), focusKey: "logLoadingBack", action: () => navigate(0) })] })
: (!logs.length && !data.logsError) ? h(Panel, { children: [h(Tx, { children: t("Keine Einträge.") }), h(Button2, { title: t("Erneut laden"), focusKey: "logReloadEmpty", action: () => refresh(true) })] })
: logs.map((l, i) => {
const v = logView(l, t, i);
const uid = logUid(l, i);
return h(motion.View, { focusKey: "log_" + uid, onPress: () => setLogSel({ ...v, uid }), whileFocus: lift, whilePress: press, transition: focusTransition, style: (st) => [{ borderRadius: ~18~, borderWidth: 3, borderColor: v.tone === "danger" ? "#5A2B36" : v.tone === "warning" ? "#5A4A2B" : "#323A50", backgroundColor: "#171D30", paddingHorizontal: ~24~, paddingVertical: ~16~, gap: ~6~ }, st.focused ? { borderColor: "#FFFFFF", backgroundColor: "#283950" } : null], children: [
hs(View2, { style: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: ~18~ }, children: [
h(Tx, { tone: v.tone, children: v.title }),
h(Tx, { size: "hint", children: formatDate2(v.time) })
] }),
h(Tx, { size: "hint", tone: v.tone === "danger" ? "danger" : "normal", lines: 2, children: v.summary })
] });
})
] });
};

const renderCurrentTab = () => {
try {
return tab === 0 ? renderOverview() : tab === 1 ? (gameId ? renderGameDetail() : renderGamesList()) : tab === 2 ? renderBackupsTab() : tab === 3 ? renderReRegionSafe() : tab === 4 ? renderLogs() : renderSettings();
} catch (e) {
return h(Panel, { children: hs(View2, { style: { gap: ~12~ }, children: [
h(Tx, { tone: "danger", children: t("Detailansicht konnte nicht geladen werden.") }),
h(Button2, { title: t("Zurück"), autoFocus: true, focusKey: "tabErrorBack", action: () => navigate(0) })
] }) });
}
};

const renderConfirm = () => {
const c = confirm; if (!c) return null;
const m = c.method;
const title = m === "batch_cancel" ? t("Batch-Vorgang abbrechen?") : m === "restore_all" ? t("Alle Spielstände wiederherstellen?") : m === "restore_backup" ? t("Spielstand ersetzen?") : m === "backup_select" ? t("Welche Spielstände möchtest du sichern?") : m === "delete_all" ? t("Alle Sicherungen löschen?") : m === "update_install" ? t("Update auf v{0} installieren?", updVer) : (m === "delete_save" || m === "delete_save_pick") ? t("Spielstand löschen?") : m === "rollback_region" ? t("Portierung zurückrollen?") : m === "set_dest_unavailable" ? t("Ziel nicht verfügbar") : m === "swap_targets" ? t("Ziele tauschen?") : t("Sicherung endgültig löschen?");
const body = [];
const PAGE = 8;
if (m === "delete_save_pick") {
const g = c.game || {};
const users = c.users || [];
body.push(h(Tx, { tone: "danger", children: t("Welches Profil soll gelöscht werden?") }));
body.push(hs(Tx, { size: "hint", children: [t("Spiel"), ": ", g.name || c.b.game_name || "–", " · ", t("Plattform"), ": ", g.platform || "–", " · ", t("Title-ID"), ": ", g.title_id || "–"] }));
body.push(hs(Tx, { size: "hint", children: [t("Profile"), ": ", users.map((u) => profileLabel(u)).join(", ")] }));
body.push(h(Tx, { size: "hint", children: t("Der aktuelle Spielstand wird dauerhaft von der Konsole gelöscht. Vorher wird ein vollständiger Sicherungs-Snapshot angelegt. Wähle ein Profil oder ausdrücklich alle Profile.") }));
} else if (m === "delete_save") {
const g = c.game || {};
const users = c.users || [];
body.push(h(Tx, { tone: "danger", children: t("Endgültige Löschung bestätigen") }));
body.push(hs(Tx, { size: "hint", children: [t("Spiel"), ": ", g.name || c.b.game_name || "–", " · ", t("Plattform"), ": ", g.platform || "–", " · ", t("Title-ID"), ": ", g.title_id || "–"] }));
body.push(hs(Tx, { size: "hint", children: [t("Profile"), ": ", users.map((u) => profileLabel(u)).join(", ")] }));
body.push(h(Tx, { size: "hint", children: t("Der aktuelle Spielstand wird dauerhaft von der Konsole gelöscht. Vorher wird ein vollständiger Sicherungs-Snapshot angelegt.") }));
body.push(h(Tx, { size: "hint", children: t("Gelöschte Spielstände sind dauerhaft von der Konsole entfernt. Eine Wiederherstellung ist nur über den jeweiligen Sicherheits-Snapshot möglich, solange dessen Dateien vorhanden sind.") }));
} else if (m === "delete_all") {
const plan = c.plan || { ids: [], protected: [], invalid: 0, estimated: 0 };
body.push(h(Tx, { tone: "danger", size: "hint", children: t("Möchtest du wirklich alle mit SaveGuard erstellten Sicherungen löschen? Dieser Vorgang kann nicht rückgängig gemacht werden. Deine originalen Spielstände bleiben erhalten.") }));
body.push(hs(Tx, { children: [t("{0} Sicherungen · geschätzt {1}", plan.ids.length, formatBytes2(plan.estimated || 0))] }));
const pitems = plan.items || [];
const istart = confirmPage * PAGE;
body.push(...pitems.slice(istart, istart + PAGE).map((it, i) => hs(Tx, { size: "hint", children: [it.game_name || it.title_id || "–", " · ", profileLabel(it.user_id) || "–", " · ", formatDate2(it.created_at), " · ", destination2(it.destination || "local"), " · ", it.backup_id] }, "delItem" + (istart + i))));
body.push(pageButtons(confirmPage, pitems.length, setConfirmPage, "confirmDelPage"));
const prot = plan.protected || [];
if (prot.length) {
body.push(h(Tx, { tone: "warning", size: "hint", children: t("Geschützte Sicherungen übersprungen: {0}", prot.length) }));
const pstart = confirmPage * PAGE;
body.push(h(Tx, { size: "hint", children: prot.slice(pstart, pstart + PAGE).join(", ") }, "prot" + pstart));
body.push(pageButtons(confirmPage, prot.length, setConfirmPage, "confirmProt"));
}
if (plan.invalid) body.push(h(Tx, { tone: "warning", size: "hint", children: t("Ungültige Sicherungs-IDs übersprungen: {0}", plan.invalid) }));
body.push(h(Tx, { size: "hint", children: t("Es werden ausschließlich die {0} hier bestätigten Sicherungen gelöscht. Nachträglich hinzugekommene Sicherungen werden nicht berücksichtigt.", plan.ids.length) }));
} else if (m === "restore_all") {
const plan = c.plan;
if (!plan) body.push(h(Tx, { children: t("Vorschau wird vorbereitet …") }));
else {
body.push(h(Tx, { size: "hint", children: t("Alle neuesten geprüften Sicherungen werden wiederhergestellt. Vorhandene Spielstände werden ersetzt.") }));
body.push(h(Tx, { tone: plan.items.length ? "accent" : "warning", children: t("{0} wiederherzustellen", plan.items.length) }));
const start = confirmPage * PAGE;
body.push(...plan.items.slice(start, start + PAGE).map((it, i) => hs(F, { children: [
hs(Tx, { size: "hint", children: [`${start + i + 1}. `, it.game_name, " · ", profileLabel(it.user_id) || "–", " · ", formatDate2(it.created_at), " · ", destination2(it.destination || "local"), " · ", it.backup_id] }),
(it.olderFallback || it.replaced) ? h(Tx, { tone: "warning", size: "hint", children: t("Ältere geprüfte Version") + (it.replaced ? " · " + it.replaced.backup_id + " (" + it.replaced.reason + ")" : "") }) : null
] }, it.backup_id)));
body.push(pageButtons(confirmPage, plan.items.length, setConfirmPage, "confirmRestorePage"));
if (plan.excludedRunning && plan.excludedRunning.length) body.push(h(Tx, { tone: "warning", size: "hint", children: t("Ausgeschlossen (Spiel läuft): {0}", plan.excludedRunning.map((x) => x.game_name + " / " + (profileLabel(x.user_id) || "–")).join(", ")) }));
if (plan.excludedInvalid && plan.excludedInvalid.length) body.push(h(Tx, { tone: "warning", size: "hint", children: t("Ausgeschlossen (Datei fehlt oder nicht geprüft): {0}", plan.excludedInvalid.map((x) => x.game_name + " / " + (profileLabel(x.user_id) || "–") + " (" + x.reason + ")").join(", ")) }));
body.push(h(Tx, { size: "hint", children: t("Die Auswahl ist fest mit dieser Vorschau verbunden. Ändert sich die Sicherungsliste, wird erneut bestätigt.") }));
}
} else if (m === "update_install") {
const relParas = releaseText(upd.changelog || "");
const preview = trimWords(relParas.join(" "), 360);
body.push(h(Tx, { size: "hint", children: t("SaveGuard wird heruntergeladen, überprüft und anschließend installiert. Die App startet danach neu. Schlägt das Update fehl, bleibt die aktuelle Version erhalten.") }));
if (relParas.length) {
body.push(h(Tx, { size: "hint", tone: "accent", children: t("Änderungen in v{0}", updVer) }));
if (showFullRelease) {
const relAll = [];
for (const p of relParas) { if (p.length > 420) { const parts = p.match(/[\s\S]{1,420}/g) || [p]; for (const q of parts) relAll.push(q); } else relAll.push(p); }
const start = confirmPage * 4;
body.push(...relAll.slice(start, start + 4).map((p, i) => h(Tx, { size: "hint", children: p }, "rel" + (start + i))));
body.push(pageButtons(confirmPage, relAll.length, setConfirmPage, "confirmRelPage", 4));
} else {
body.push(h(Tx, { size: "hint", children: preview }));
}
if (relParas.join(" ").length > 360) body.push(h(Button2, { title: showFullRelease ? t("Vorschau anzeigen") : t("Vollständige Änderungen"), focusKey: "confirmReleaseToggle", action: () => { setConfirmPage(0); setShowFullRelease((v) => !v); } }));
}
body.push(h(Tx, { size: "hint", children: t("Während der Installation nicht die Konsole ausschalten.") }));
} else if (m === "rollback_region") {
body.push(h(Tx, { size: "hint", children: t("Der Zielspielstand wird auf den Snapshot vor der Portierung zurückgesetzt (Rows und Dateien). Der Snapshot bleibt erhalten.") }));
body.push(hs(Tx, { size: "hint", children: [c.b.target_title_id || "", " · ", c.b.snapshot_dir || ""] }));
} else if (m === "set_dest_unavailable") {
body.push(h(Tx, { tone: "warning", size: "hint", children: t("Das gewählte Ziel ist nicht verfügbar oder nicht beschreibbar. Soll die Einstellung trotzdem gespeichert werden?") }));
body.push(hs(Tx, { size: "hint", children: [t("Ziel"), ": ", destination2(c.opt || ""), " · ", t("Schlüssel"), ": ", c.key || ""] }));
} else if (m === "swap_targets") {
body.push(h(Tx, { size: "hint", children: t("Das neue Speicherziel ist bisher als Ersatzziel eingetragen. Beide Ziele werden getauscht, damit sie verschieden bleiben.") }));
body.push(hs(Tx, { size: "hint", children: [t("Speicherziel"), ": ", destination2(c.oldDest || ""), " → ", destination2(c.newDest || "")] }));
body.push(hs(Tx, { size: "hint", children: [t("Ersatzziel"), ": ", destination2(c.newDest || ""), " → ", destination2(c.oldDest || "")] }));
const stTxt = (opt) => { if (opt === "none") return t("Aus"); const inf = data.storage?.destinations?.[opt]; return opt === "local" ? t("Verfügbar") : inf ? (inf.available ? (inf.writable ? t("Verfügbar") : t("Nur lesbar")) : t("Nicht verfügbar")) : t("Unbekannt"); };
body.push(hs(Tx, { size: "hint", children: [destination2(c.oldDest || ""), ": ", stTxt(c.oldDest), " · ", destination2(c.newDest || ""), ": ", stTxt(c.newDest)] }));
if (data.storage?.fallback_active && data.storage?.active_destination) body.push(h(Tx, { tone: "warning", size: "hint", children: t("Ersatzziel aktiv: {0}", destination2(data.storage.active_destination)) }));
} else if (m === "backup_select") {
body.push(h(Tx, { size: "hint", children: t("Wähle aus, welche Spielstände gesichert werden sollen. Es werden nur Titel mit Spielstand berücksichtigt, die nicht gerade laufen.") }));
body.push(hs(Tx, { size: "hint", children: [t("Nur installierte Spiele"), ": ", backupPlan.installed.length, " · ", t("Alle Spielstände"), ": ", backupPlan.all.length] }));
} else if (m === "batch_cancel") {
body.push(h(Tx, { size: "hint", children: batch && batch.kind === "delete_all" ? t("Der aktuelle Eintrag wird noch abgeschlossen. Danach werden keine weiteren Sicherungen gelöscht.") : t("Das laufende Spiel wird noch sicher abgeschlossen. Danach werden keine weiteren Spiele verarbeitet.") }));
} else if (m === "restore_backup" || m === "delete_backup") {
body.push(hs(Tx, { children: [c.b.game_name, " · ", profileLabel(c.b.user_id) || "–"] }));
body.push(h(Tx, { size: "hint", children: formatDate2(c.b.created_at) }));
body.push(h(Tx, { size: "hint", children: m === "restore_backup" ? t("Der aktuelle Spielstand wird ersetzt. Der Dienst erstellt zuerst eine Sicherheitskopie, sofern ein Spielstand vorhanden ist.") : t("Die Sicherung kann nach dem Löschen nicht wiederhergestellt werden.") }));
}
const closeAndFocus = () => { const trig = confirmTriggerRef.current; setConfirm(null); setConfirmPage(0); setMessage(""); if (trig) focusAfterRef.current = { keys: [trig] }; };
let actions = [];
const cancel = (key) => h(Button2, { title: t("Abbrechen"), autoFocus: true, focusKey: key || "confirmCancel", action: closeAndFocus });
if (m === "delete_save_pick") {
actions.push(cancel("confirmCancel"));
(c.users || []).map((u) => actions.push(h(Button2, { title: profileLabel(u), focusKey: "pickUser_" + u, active: c.preselect === u, action: () => setConfirm((cc) => cc ? { ...cc, method: "delete_save", users: [u], b: { ...cc.b, user_id: u } } : cc) }, u)));
if ((c.users || []).length > 1) actions.push(h(DangerButton, { title: t("Alle Profile") + " (" + (c.users || []).length + ")", focusKey: "pickAll", action: () => setConfirm((cc) => cc ? { ...cc, method: "delete_save", users: cc.users, b: { ...cc.b, user_id: t("Alle Profile") } } : cc) }));
} else if (m === "delete_save") {
actions.push(cancel("confirmCancel"));
actions.push(h(DangerButton, { title: t("Endgültig löschen"), focusKey: "confirmDeleteSave", action: () => { const cc = confirm; setConfirm(null); runDeleteSave(cc); } }));
} else if (m === "rollback_region") {
actions.push(cancel("confirmCancel"));
actions.push(h(DangerButton, { title: t("Rollback ausführen"), focusKey: "confirmRollback", action: () => { const cc = confirm; setConfirm(null); runRollback(cc.b); } }));
} else if (m === "update_install") {
actions.push(cancel("updateCancel"));
actions.push(h(Button2, { title: t("Jetzt installieren"), focusKey: "updateOk", action: () => { setConfirm(null); runUpdate(); } }));
} else if (m === "backup_select") {
actions.push(cancel("confirmCancel"));
actions.push(backupPlan.installed.length ? h(Button2, { title: t("Nur installierte Spiele ({0})", backupPlan.installed.length), focusKey: "batchSelectInstalled", action: () => { setConfirm(null); runBatch("backup_all", "installed"); } }) : h(DimButton, { title: t("Nur installierte Spiele ({0})", backupPlan.installed.length) }));
actions.push(backupPlan.all.length ? h(Button2, { title: t("Alle Spielstände ({0})", backupPlan.all.length), focusKey: "batchSelectAll", action: () => { setConfirm(null); runBatch("backup_all", "all"); } }) : h(DimButton, { title: t("Alle Spielstände ({0})", backupPlan.all.length) }));
} else if (m === "delete_all") {
actions.push(cancel("deleteAllCancel"));
const plan = c.plan || { ids: [] };
actions.push(plan.ids.length ? h(DangerButton, { title: t("Alle Sicherungen endgültig löschen"), focusKey: "confirmDeleteAll", action: () => { const cc = confirm; setConfirm(null); runDeleteAll(cc.plan); } }) : h(DimButton, { title: t("Alle Sicherungen endgültig löschen") }));
} else if (m === "restore_all") {
actions.push(cancel("confirmCancel"));
const plan = c.plan || { items: [] };
actions.push(plan.items.length ? h(DangerButton, { title: t("Alle wiederherstellen"), focusKey: "confirmRestoreAll", action: () => { const cc = confirm; setConfirm(null); runRestorePlan(cc.plan); } }) : h(DimButton, { title: t("Alle wiederherstellen") }));
} else if (m === "set_dest_unavailable") {
actions.push(cancel("confirmCancel"));
actions.push(h(DangerButton, { title: t("Trotzdem speichern"), focusKey: "confirmDestSave", action: () => { const cc = confirm; closeAndFocus(); patchConfig(cc.key, cc.opt, cc.row || ROW_FOR_KEY[cc.key] || ""); } }));
} else if (m === "swap_targets") {
actions.push(cancel("confirmCancel"));
actions.push(h(DangerButton, { title: t("Ziele tauschen"), focusKey: "confirmSwap", action: () => { const cc = confirm; closeAndFocus(); patchConfigPatch({ backup_destination: cc.newDest, fallback_destination: cc.oldDest }, "rowDest"); } }));
} else if (m === "batch_cancel") {
actions.push(h(Button2, { title: t("Fortsetzen"), autoFocus: true, focusKey: "batchResume", action: closeAndFocus }));
actions.push(h(DangerButton, { title: batch && batch.kind === "delete_all" ? t("Nach diesem Eintrag stoppen") : t("Nach diesem Spiel stoppen"), focusKey: "batchStopConfirm", action: () => { cancelBatch.current = true; setStopRequested(true); const bid = batch && batch.id; setConfirm((cc) => cc && cc.method === "batch_cancel" && cc.batchId === bid ? null : cc); } }));
} else {
actions.push(cancel("confirmCancel"));
const canConfirm = !locked && viewReady && !listErrorActive && !data.backupsIncomplete && (m === "restore_backup" ? selected : data.backups.some((b) => b.backup_id === c.b.backup_id));
if (canConfirm) actions.push(h(Button2, { title: t("Bestätigen"), focusKey: "confirmOk", action: () => {
const cc = confirm; const cur = (data.backups || []).find((x) => x.backup_id === cc.b.backup_id);
if (!cur || !versionSame(cc.b, cur) || listErrorActive || data.backupsIncomplete || (cc.method === "restore_backup" && (cur.integrity_status !== "verified" || cur.payload_available === false)) || (cc.method === "delete_backup" && cur.protected)) { setConfirm(null); setMessage(t("Sicherung hat sich geändert – bitte erneut prüfen.")); return; }
setConfirm(null); act(cc.method, { backup_id: cc.b.backup_id, ...(cc.method === "restore_backup" ? { user_id: cc.b.user_id } : {}) });
} }));
else actions.push(h(DimButton, { title: t("Bestätigen") }));
}
return h(FocusScope, { trap: true, children: h(View2, { style: { flex: 1, minHeight: 0, gap: ~14~, borderRadius: ~24~, backgroundColor: "#171D30", borderWidth: 2, borderColor: "#323A50", padding: ~24~ }, children: [
h(View2, { style: { flexShrink: 0 }, children: h(Tx, { size: "hero", lines: 2, children: title }) }),
J.jsx(ScrollView2, { style: { flex: 1, minHeight: 0 }, children: h(View2, { style: { gap: ~14~, paddingRight: ~8~ }, children: body }) }),
J.jsx(View2, { style: { flexShrink: 0, flexDirection: "row", gap: ~18~, flexWrap: "wrap", alignItems: "center", borderTopWidth: 2, borderColor: "#323A50", paddingTop: ~14~ }, children: actions })
] }) });
};

const renderPort = () => {
const p = port; if (!p) return null;
const running = p.phase === "running";
const unknown = p.unknown || p.phase === "unknown";
const targetGame = p.target ? (data.games || []).find((g) => g.title_id === p.target.title_id) : null;
const check = p.target ? (p.checks || {})[p.target.title_id] : null;
const body = [];
body.push(h(Tx, { size: "hint", children: [p.backup.game_name, " · ", p.backup.title_id, " → ", p.target?.title_id || "–", " · ", p.backup.backup_id, " · ", profileLabel(p.backup.user_id) || "–"] }));
if (p.loading) body.push(h(Tx, { children: t("Varianten und Kompatibilität werden geladen …") }));
if (p.error) body.push(h(Tx, { tone: "danger", size: "hint", children: p.error }));
if (unknown) body.push(h(Tx, { tone: "danger", size: "hint", children: t("Ergebnis unbekannt – bitte Status prüfen und nicht sofort wiederholen.") }));
if (p.result) {
const r = p.result;
const unclear = !!p.record?.uncertain;
body.push(h(Tx, { tone: unclear ? "warning" : "accent", size: "section", children: t(unclear ? "Ergebnis unbekannt" : "Portierung abgeschlossen") }));
if (unclear) body.push(h(Tx, { tone: "danger", size: "hint", children: t("Ergebnis unbekannt – bitte Status prüfen und nicht sofort wiederholen.") }));
if (p.record?.created_at) body.push(h(Tx, { size: "hint", children: p.record.created_at }));
body.push(hs(Tx, { size: "hint", children: [t("Slots installiert"), ": ", r.slots_installed, "/", r.slots_total, " · ", t("Mirrors übersprungen"), ": ", r.mirrors_skipped || 0, " · ", t("Ziel überschrieben"), ": ", r.target_overwritten ? t("Ja") : t("Nein")] }));
if (r.snapshot_dir) body.push(hs(Tx, { size: "hint", children: [t("Snapshot"), ": ", r.snapshot_dir] }));
if (portDirty) body.push(h(Tx, { tone: "danger", children: portError }));
else if (r._confirmed) body.push(hs(Tx, { tone: r._confirmed === "incompatible" ? "danger" : "accent", size: "hint", children: [t("Gespeichert"), ": ", compatLabel(r._confirmed, t)] }));
else body.push(h(Tx, { children: t(p.phase === "exit" ? PORT_HINT : needsLaunch(p) ? "Kein Start des Zielspiels erkannt." : "Hat der Spielstand im Zielspiel funktioniert?") }));
} else if (!p.target) {
body.push(h(Tx, { size: "hint", children: t("Zielversion auswählen") }));
if (p.variants && p.variants.length) {
p.variants.forEach((v) => {
const c = (p.checks || {})[v.title_id] || {};
const ok = !!c.transfer_supported;
body.push(h(motion.View, { focusKey: "portVar_" + v.title_id, onPress: () => { if (running) return; if (!ok) { setPort((x) => x ? { ...x, error: reasonLabel(c.native_transfer?.reason_key || c.reason_key || "not_a_native_reregion_candidate", t) } : x); return; } setPort((x) => x ? { ...x, target: v, phase: "target", error: "", overwrite: false, unknown: false } : x); }, whileFocus: { x: 3 }, transition: focusTransition, style: (st) => [{ borderRadius: ~18~, borderWidth: 3, borderColor: "#323A50", backgroundColor: "#171D30", paddingHorizontal: ~24~, paddingVertical: ~14~, gap: ~6~ }, st.focused ? { borderColor: "#FFFFFF", backgroundColor: "#283950" } : null], children: [
hs(Tx, { children: [v.name || v.canonical_name || v.title_id, " · ", v.region, " · ", v.title_id] }),
hs(Tx, { size: "hint", tone: compatTone(c.status), children: [compatLabel(c.status, t), " · ", ok ? t("Portierung verfügbar (Beta)") : reasonLabel(c.native_transfer?.reason_key || c.reason_key || "not_a_native_reregion_candidate", t)] })
] }, v.title_id));
});
} else if (!p.loading) body.push(h(Tx, { size: "hint", children: t("Keine andere PS5-Variante dieses Spiels in der Datenbank gefunden.") }));
} else if (!p.result) {
const tgt = p.target;
body.push(hs(Tx, { children: [t("Ziel"), ": ", tgt.name || tgt.title_id, " · ", tgt.region, " · ", tgt.title_id] }));
body.push(hs(Tx, { size: "hint", children: [t("Kompatibilität"), ": ", compatLabel(check?.status, t), " · ", check?.native_transfer?.reason_key ? reasonLabel(check.native_transfer.reason_key, t) : ""] }));
if (check?.compatibility_record) body.push(hs(Tx, { size: "hint", children: [t("Test"), ": ", check.compatibility_record.tested_at || "–", " · ", check.compatibility_record.limitations || ""] }));
if (check?.status === "unknown") body.push(h(Tx, { tone: "danger", size: "hint", children: t("Dieses Paar wurde noch nicht im Spiel getestet. Die Portierung kann funktionieren, muss aber nicht.") }));
body.push(h(Tx, { tone: targetGame?.running ? "danger" : "normal", size: "hint", children: targetGame?.running ? t("Das Zielspiel läuft gerade und muss zuerst geschlossen werden.") : targetGame ? (targetGame.installed ? t("Zielspiel ist installiert.") : t("Zielspiel ist nicht installiert.")) : t("Zielspiel nicht in der Spieleliste gefunden.") }));
if (p.progress && p.progress.active) {
body.push(h(ProgressTrack, { percent: p.progress.percent || 0 }));
body.push(hs(Tx, { tone: "accent", size: "hint", children: [t("Portierung läuft …"), " ", p.progress.percent || 0, " % · ", portStageLabel(p.progress.stage, t), p.progress.total > 0 ? " · " + t("Slot {0}/{1}", Math.min(p.progress.step || 1, p.progress.total), p.progress.total) : ""] }));
}
if (running) body.push(h(Tx, { tone: "warning", size: "hint", children: t("Auswahl ist während der Portierung gesperrt. Der Vorgang läuft im Hintergrund weiter.") }));
if (targetGame?.has_save && !running) body.push(h(Tx, { tone: "danger", size: "hint", children: t("Für die Zielversion existiert bereits ein Spielstand. Er wird nur mit ausdrücklicher Bestätigung ersetzt; vorher wird ein vollständiger Snapshot angelegt.") }));
if (!running && !unknown) {
body.push(h(Button2, { title: t("Vorhandenen Spielstand überschreiben") + ": " + (p.overwrite ? t("Ja") : t("Nein")), focusKey: "portOverwrite", active: !!p.overwrite, action: () => setPort((x) => x ? { ...x, overwrite: !x.overwrite } : x) }));
body.push(h(Tx, { size: "hint", children: t("Die Quellsicherung bleibt unverändert. Der Installationsstatus ist zunächst „technisch installiert, nicht bestätigt“.") }));
}
}
const actions = [];
if (running) {
actions.push(h(Button2, { title: t("Im Hintergrund weiter"), focusKey: "portBg", action: () => setPortHidden(true) }));
} else if (p.result) {
if (portDirty) actions.push(h(Button2, { title: t("Erneut versuchen"), autoFocus: true, focusKey: "portRetrySave", action: retryPort }));
else {
if (p.phase === "exit") actions.push(h(Button2, { title: "SaveGuard: " + t("Schließen"), autoFocus: true, focusKey: "portExit", action: () => {
try { host().exit(false); } catch { setPort(x => ({ ...x, error: t("Fehlgeschlagen") })); }
} }));
else if (!p.result._confirmed && !locked) {
if (!needsLaunch(p)) {
actions.push(h(Button2, { title: t("Im Spiel bestätigt"), focusKey: "portConfirmOk", action: () => submitPortCompat("confirmed") }));
actions.push(h(Button2, { title: t("Hat nicht funktioniert"), focusKey: "portConfirmBad", action: () => submitPortCompat("incompatible") }));
}
actions.push(h(Button2, { title: t("Nicht im Spiel getestet"), autoFocus: true, focusKey: "portConfirmUntested", action: () => submitPortCompat("untested") }));
}
}
if (p.phase !== "exit") actions.push(h(Button2, { title: t("Schließen"), focusKey: "portClose", action: closePort }));
} else if (p.loading) {
actions.push(h(Button2, { title: t("Abbrechen"), autoFocus: true, focusKey: "portCancel", action: closePort }));
} else if (p.target) {
const canRun = !locked && !portDirty && !targetGame?.running && !(targetGame?.has_save && !p.overwrite) && !unknown;
if (canRun) actions.push(h(Button2, { title: t("Portieren"), autoFocus: true, focusKey: "portRun", action: () => runPort() }));
actions.push(h(Button2, { title: t("Andere Version wählen"), focusKey: "portChange", action: () => setPort((x) => x ? { ...x, target: null, phase: "select", error: "", overwrite: false, unknown: false } : x) }));
actions.push(h(Button2, { title: t("Abbrechen"), focusKey: "portCancel", action: closePort }));
} else {
if (!p.loading && p.variants && p.variants.length) actions.push(h(Button2, { title: t("Abbrechen"), autoFocus: true, focusKey: "portCancel", action: closePort }));
else actions.push(h(Button2, { title: t("Schließen"), autoFocus: true, focusKey: "portCancel", action: closePort }));
}
return h(FocusScope, { trap: true, children: h(View2, { style: { flex: 1, minHeight: 0, gap: ~14~, borderRadius: ~24~, backgroundColor: "#171D30", borderWidth: 2, borderColor: "#323A50", padding: ~24~ }, children: [
h(View2, { style: { flexShrink: 0 }, children: h(Tx, { size: "hero", lines: 2, children: t("Save in andere Version portieren") }) }),
J.jsx(ScrollView2, { style: { flex: 1, minHeight: 0 }, children: h(View2, { style: { gap: ~14~, paddingRight: ~8~ }, children: body }) }),
J.jsx(View2, { style: { flexShrink: 0, flexDirection: "row", gap: ~18~, flexWrap: "wrap", alignItems: "center", borderTopWidth: 2, borderColor: "#323A50", paddingTop: ~14~ }, children: actions })
] }) });
};

const renderFooter = () => {
const b = batch;
const kindWord = b ? (b.kind === "backup_all" ? t("Sicherung") : b.kind === "delete_all" ? t("Löschen") : t("Wiederherstellung")) : "";
const cur = b ? (b.kind === "backup_all" ? t("Sicherung läuft: {0}", b.name || "…") : b.kind === "delete_all" ? (b.name ? t("Sicherung wird gelöscht: {0}", b.name) : t("Sicherungen werden gelöscht …")) : t("Wiederherstellung läuft: {0}", b.name || "…")) : "";
const scope = b && b.scope ? (b.scope === "installed" ? t("Nur installierte Spiele") : b.scope === "all" && b.kind !== "delete_all" ? t("Alle Spielstände") : "") : "";
let help;
if (modalOpen) help = (port && !portHidden && (port.phase === "running" || port.phase === "exit")) ? t("X Auswählen") : t("X Auswählen · O Zurück");
else if (b) help = t("X Auswählen · O Zurück");
else if (tab === 1 && !gameId) help = t("L1 / R1  Menü · L2 / R2  Filter · X  Auswahl · O  Zurück · Options  Einstellungen");
else if (tab === 5) help = t("L1 / R1  Menü · X  Auswählen · O  Zurück");
else help = t("L1 / R1  Menü · X  Auswahl · O  Zurück · Options  Einstellungen");
const done = b ? Math.max(0, Math.min(b.total || 0, Number(b.done) || 0)) : 0;
return hs(View2, { style: { borderTopWidth: 2, borderColor: "#323A50", paddingTop: ~18~, flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: ~24~ }, children: [
hs(View2, { style: { flex: 1, minWidth: 0, flexDirection: "row", alignItems: "center", gap: ~18~ }, children: [
b ? h(ProgressTrack, { percent: b.percent || 0 }) : active ? h(ProgressTrack, { percent: active.progress_percent || 0 }) : null,
hs(View2, { style: { flex: 1, minWidth: 0, gap: ~4~ }, children: [
b ? h(Tx, { lines: 2, children: cur }) : active ? h(Tx, { tone: "accent", children: typeof active.progress_percent === "number" ? t("Vorgang aktiv · {0} %", Math.round(active.progress_percent)) : t("Vorgang aktiv") }) : h(Tx, { size: "hint", lines: 2, children: messageText(message) }),
b && b.total > 0 ? hs(Tx, { size: "hint", lines: 2, children: [t("Gesamt"), ": ", t("{0} von {1} abgeschlossen", done, b.total), " · ", Math.round(b.percent || 0), " %", b.itemMeasured ? " · " + t("Aktuell") + " " + Math.round(b.itemPercent || 0) + " %" : "", b.user ? " · " + t("Profil") + ": " + profileLabel(b.user) : "", scope ? " · " + scope : ""] }) : null,
active && b ? h(Tx, { size: "hint", children: typeof active.progress_percent === "number" ? t("Vorgang aktiv · {0} %", Math.round(active.progress_percent)) : t("Vorgang aktiv") }) : null
] })
] }),
b && !modalOpen ? h(Button2, { title: b.kind === "delete_all" ? t("Nach diesem Eintrag stoppen") : t("Nach diesem Spiel stoppen"), focusKey: "batchCancel", action: () => { confirmTriggerRef.current = "batchCancel"; setConfirmPage(0); setConfirm({ method: "batch_cancel", batchId: b.id, b: { backup_id: "__cancel__", game_name: "", user_id: "", created_at: "" }, users: [] }); } }) : null,
h(Tx, { size: "hint", lines: 2, children: help })
] });
};

const focusFirstGame = () => {
gameEntrySeqRef.current++;
const list = data.games ? gameView(subGames) : [];
if (list.length) {
if (subList.current && subList.current.focusIndex(0)) return true;
if (manager.focus("game_" + list[0].title_id)) return true;
}
return manager.focus("gameFilterOpen");
};
const focusFirstReRegion = () => {
if (fullBackupReady && reView.length) {
if (reListRef.current && reListRef.current.focusIndex(0)) return true;
if (manager.focus("reCard_" + reView[0].installed.title_id)) return true;
}
if (manager.focus("reFilterOpen")) return true;
if (manager.focus("reFullBackup")) return true;
return false;
};
const navDown = tab === 0 ? (online ? "ovGoStorage" : (connState === "offline" ? "ovRetry" : "ovGoStorage")) : tab === 1 ? focusFirstGame : tab === 2 ? "bkFilterOpen" : tab === 3 ? focusFirstReRegion : void 0;
liveRef.current = { t, lang, data, online, locked, planBusy, reChecks, lastPort, connection, formatBytes2, tab, gameId, profile, viewReady, subTab, subSel, openGame, openBackup, openRe, errors, listErrorActive, reStale, reduceMotion };
const renderCtx = [lang, locked, online, planBusy, reduceMotion, connection.base, connection.token, listErrorActive, data.backupsIncomplete, viewReady, gameId || "", tab, errors.games || "", errors.backups || "", (data.games || []).filter((g) => g && g.running).map((g) => g.title_id).join(","), reStale, fullBackupReady].join("|");
if (renderCtxRef.current !== renderCtx) { renderCtxRef.current = renderCtx; gameRenderRef.current = buildGameRenderer(); bkRenderRef.current = buildBkRenderer(); reRenderRef.current = buildReRenderer(); }
const pageChanged = pageAnimTabRef.current !== tab;
if (pageChanged) pageAnimTabRef.current = tab;
const mainModal = modalOpen ? (confirm ? renderConfirm() : renderPort()) : null;
return h(FocusScope, { autoFocus: true, wrap: false, onAction, onBack: back, children: hs(View2, { style: { width: ~1920~, height: ~1080~, backgroundColor: "#090B16", paddingHorizontal: ~60~, paddingVertical: ~30~, gap: ~24~ }, children: [
h(View2, { pointerEvents: "none", style: { position: "absolute", top: 0, right: 0, bottom: 0, left: 0, backgroundGradient: { type: "linear", to: "bottom right", stops: [{ color: "#202440", offset: 0 }, { color: "#090B16", offset: 0.5 }, { color: "#090B16", offset: 1 }] } } }),
hs(View2, { style: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: ~36~ }, children: [
hs(View2, { style: { flexDirection: "row", gap: ~24~, alignItems: "center" }, children: [
h(Brand, {}),
hs(View2, { style: { gap: ~6~ }, children: [
h(Text2, { style: { fontFamily: "Inter-Regular", fontSize: ~45~, color: "#fff" }, children: "SaveGuard" }),
h(Tx, { size: "hint", children: "@Maleficent-Fee-6131" })
] })
] }),
hs(View2, { style: { alignItems: "flex-end", gap: ~6~ }, children: [
hs(View2, { style: { flexDirection: "row", gap: ~12~, alignItems: "center" }, children: [
h(StatusDot, { online }),
h(Tx, { tone: online ? "accent" : connState === "offline" ? "danger" : "warning", children: online ? (status?.service?.mode === "mock" ? t("Simulation verbunden") : t("Dienst verbunden")) : connState === "offline" ? t("Dienst offline") : t("Verbindung wird hergestellt …") })
] }),
hs(Tx, { size: "hint", tone: status?.service?.backend_version && status.service.backend_version !== APP_VERSION ? "warning" : "normal", children: ["GUI v", APP_VERSION, " · Backend ", status?.service?.backend_version || t("Unbekannt")] }),
!online && connState === "offline" && lastOkAt ? h(Tx, { size: "hint", children: t("Zuletzt verbunden: {0}", fmtEpoch(lastOkAt)) }) : null
] })
] }),
!modalOpen ? hs(F, { children: [
hs(View2, { style: { flexDirection: "row", alignItems: "center", gap: ~18~ }, children: [
h(KeyCap, { label: "L1" }),
h(View2, { style: { flex: 1, flexDirection: "row", gap: ~12~, backgroundColor: "#111525", borderRadius: ~24~, padding: ~12~, borderWidth: ~2~, borderColor: "#323A50" }, children: tabs.map((label, i) => h(NavButton, { title: t(label), active: i === tab, action: () => navigate(i), focusKey: "navTab" + i, nextFocusDown: navDown }, label)) }),
h(KeyCap, { label: "R1" })
] }),
!modalOpen ? J.jsx(ScrollView2, { key: scrollKey, style: { flex: 1, minHeight: 0 }, children: hs(motion.View, { initial: { x: reduceMotion || !pageChanged ? 0 : ~18~ }, animate: { x: 0 }, transition: { type: "tween", duration: reduceMotion || !pageChanged ? 0 : 0.16, ease: "easeOut" }, style: { gap: ~24~, paddingBottom: ~24~ }, children: [
renderBanners(),
!confirm && !port && op && terminal(op.state) && (op.state !== "completed" || op.operation === "verify") ? hs(Panel, { children: [
h(Tx, { size: "section", children: t("Letzter Vorgang") }),
h(Tx, { tone: op.state === "completed" ? "accent" : "danger", children: jobText2(op) }),
op.operation === "verify" && op.result ? hs(Tx, { size: "hint", children: ["SHA-256: ", op.result.checksum_ok ? t("Ja") : t("Nein"), " · ", t("Archiv"), ": ", op.result.archive_ok ? t("Ja") : t("Nein"), " · ", t("Spiegel"), ": ", op.result.mirror_ok ? t("Ja") : t("Nein"), op.result.warnings?.length ? " · " + op.result.warnings.map((x) => cleanVal(x, t)).join(", ") : ""] }) : null,
h(Button2, { title: t("Meldung schließen"), focusKey: "opClose", action: () => { const k = opFocusRef.current; opFocusRef.current = ""; setOp(null); if (k) focusAfterRef.current = { keys: [k] }; } })
] }) : null,
renderCurrentTab()
] }) }) : null
] }) : null,
mainModal ? h(View2, { style: { flex: 1, minHeight: 0 }, children: mainModal }) : null,
renderFooter()
] }) });
}
AppRegistry.registerComponent("saveguard", () => App);
'''


def audit_patch(text, nm, rep, block, is_c):
    """Audit 0.7.0 GUI fixes (findings 01-58 except 21)."""
    rep('manager.setProps(scope, props);\n});',
        'manager.setProps(scope, props);\nif (!parent) { manager.root.props.onBack = props.onBack; manager.root.props.onAction = props.onAction; }\n});')
    rep('if (override != null) return this.focus(override);',
        'if (override != null) return typeof override === "function" ? override(direction) : this.focus(override);')
    rep('''if (scope.props.ends?.includes(direction)) return false;
}
return false;
}
press() {''', '''if (scope.props.ends?.includes(direction)) return false;
}
const f = current.frame;
if (f && f.viewport && f.handle != null && (direction === "down" || direction === "up")) {
const y = Math.max(0, Math.min(NativeUI.scrollTo(f.handle, NaN, NaN)[3], f.y + (direction === "down" ? 1 : -1) * f.viewport.height));
if (y !== f.y) {
f.y = y;
NativeUI.scrollTo(f.handle, f.x, y);
f.notify();
return true;
}
}
return false;
}
press() {''')

    rep('const winner = nearest ?? (scope.props.wrap ? findWrap(from, candidates, direction) : null);',
        'const winner = nearest ?? (scope.props.wrap && (direction === "up" || direction === "down") ? findWrap(from, candidates, direction) : null);')
    rep("""frame.x = toX;
frame.y = toY;
frame.animate(fromX, fromY, toX, toY);
frame.notify();""",
        """frame.stop();
frame.x = toX;
frame.y = toY;
NativeUI.scrollTo(handle, Math.round(toX), Math.round(toY));
frame.position = [toX, toY];
frame.notify();""")
    rep('list2.pending = { row, column: target % columns, frames: 0 };',
        'list2.pending = { row, column: target % columns, frames: 0 };\nlist2.pendingFrom = manager.focused;')
    rep("""focusPending() {
const { row, column } = list2.pending;""",
        """focusPending() {
if (manager.focused !== list2.pendingFrom) { list2.endPending(); return; }
const { row, column } = list2.pending;""")
    block('function App() {', 'AppRegistry.registerComponent("saveguard", () => App);', AUDIT_APP, include_end=True)
    return text


def _find_esbuild():
    import shutil as _sh
    cands = [os.environ.get('ESBUILD'), _sh.which('esbuild'), str(PROJ / 'tools' / 'esbuild' / 'esbuild.exe'),
             str(pathlib.Path(tempfile.gettempdir()) / 'opencode' / 'esbuild_tmp' / 'node_modules' / '.bin' / 'esbuild.cmd'),
             str(pathlib.Path(tempfile.gettempdir()) / 'opencode' / 'esbuild_tmp' / 'node_modules' / '@esbuild' / 'win32-x64' / 'esbuild.exe')]
    for c in cands:
        if c and pathlib.Path(c).exists():
            return c
    return None


def minify_js(text, nm):
    """Minify the patched bundle with esbuild so the fixed 547,984-byte slot has ample slack.
    Falls back to the readable bundle (with a warning) when esbuild is not installed."""
    # Store nine translations per row with one-byte separators in the fixed-size
    # image slot. Expand before lookup, including in the bundle exercised by Node.
    marker = 'var EXTRA_TR = '
    start = text.index(marker) + len(marker)
    rows, length = json.JSONDecoder().raw_decode(text[start:])
    if all(isinstance(v, str) for v in rows.values()):
        if any(v.count('|') != 8 for v in rows.values()):
            raise ValueError('Packed translation row has unexpected separators')
    else:
        if any(len(row) != 9 or any('|' in value for value in row) for row in rows.values()):
            raise ValueError('Translation row cannot be packed losslessly')
        packed = json.dumps({k: '|'.join(v) for k, v in rows.items()}, ensure_ascii=False, separators=(',', ':'))
        text = text[:start] + packed + ';for(var kTr in EXTRA_TR) EXTRA_TR[kTr]=EXTRA_TR[kTr].split("|")' + text[start + length:]
    try:
        (TEMP / f'v070_gdb_{nm}.pre.js').write_text(text, encoding='utf-8')
    except Exception:
        pass
    exe = _find_esbuild()
    if not exe:
        print('WARNING: esbuild not found; bundle stays unminified', file=sys.stderr)
        return text
    r = subprocess.run([exe, '--minify', '--charset=utf8', '--loader=js', '--log-level=error'], input=text.encode('utf-8'), capture_output=True)
    if r.returncode != 0:
        raise SystemExit(f'{nm}: esbuild minify failed: ' + r.stderr.decode('utf-8', 'replace')[:2000])
    out = r.stdout.decode('utf-8').strip()
    rr = subprocess.run(['node', '--check'], input=out.encode('utf-8'), capture_output=True)
    if rr.returncode != 0:
        raise SystemExit(f'{nm}: node --check after minify failed: ' + rr.stderr.decode('utf-8', 'replace')[:2000])
    return out



BASE_DROP = ['Absturzsicherung', 'Abgebrochen: {0} Sicherungen erstellt, {1} fehlgeschlagen, {2} ausstehend', 'Abgebrochen: {0} wiederhergestellt, {1} fehlgeschlagen, {2} ausstehend', 'Fertig: {0} Sicherungen erstellt, {1} fehlgeschlagen', 'Fertig: {0} wiederhergestellt, {1} fehlgeschlagen', 'Keine Spiele mit Spielstand gefunden.', 'L1 / R1  Menü  ·  X  Auswahl  ·  O  Zurück', 'LAN-Token wird nur im Arbeitsspeicher gehalten. Bei LAN-Zugriff mit Token werden Platzhalter für Spielcover angezeigt.', 'Löschschutz aktiv', 'Nur Spiele mit Spielständen', 'Seite {0} / {1}', 'Sichere {0} von {1}: {2}', 'Spielstand wiederherstellen?', 'Spielstände sicher verwalten', 'Stelle {0} von {1} wieder her: {2}', 'Ungültige Antwort vom Sicherungsdienst', 'Weiter', 'Zeitüberschreitung bei {0}', '{0} Spiele', 'Letzter externer Erfolg: {0}', 'Benachrichtigungswunsch', 'Alle Spiele', 'Sprache', 'Leer']

def _prune_base_translations(text, drop):
    marker = 'var translations = '
    if marker not in text:
        return text
    s = text.index(marker) + len(marker)
    depth = 0; instr = False; esc = False; end = None
    for i in range(s, len(text)):
        ch = text[i]
        if instr:
            if esc: esc = False
            elif ch == '\\': esc = True
            elif ch == '"': instr = False
            continue
        if ch == '"': instr = True
        elif ch == '{': depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0: end = i + 1; break
    if end is None:
        return text
    obj = json.loads(text[s:end])
    for k in drop:
        obj.pop(k, None)
    return text[:s] + json.dumps(obj, ensure_ascii=False, separators=(',', ':')) + text[end:]


def _optimize_translations(text):
    """Pack base translation rows and drop EXTRA_TR keys that are not referenced anywhere else."""
    import json as _json
    bmark = 'var translations = '
    emark = 'var EXTRA_TR = '
    if bmark not in text or emark not in text:
        return text
    ba = text.index(bmark) + len(bmark)
    bobj, bn = _json.JSONDecoder().raw_decode(text[ba:])
    be = ba + bn
    ea = text.index(emark, be) + len(emark)
    eobj, en = _json.JSONDecoder().raw_decode(text[ea:])
    ee = ea + en
    rest = text[:ba] + text[be:ea] + text[ee:]
    packed = {}
    keep_base = {'Übersicht'}
    for k, row in bobj.items():
        if not isinstance(row, list) or len(row) != 9 or any('|' in x for x in row):
            return text
        if k in keep_base or (_json.dumps(k, ensure_ascii=False)[1:-1] in rest):
            packed[k] = '|'.join(row)
    kept = {}
    for k, row in eobj.items():
        if not isinstance(row, list) or len(row) != 9 or any('|' in x for x in row):
            return text
        # TR_JS never overwrites base rows, so duplicate EXTRA_TR rows are dead weight.
        if k not in packed and (_json.dumps(k, ensure_ascii=False)[1:-1] in rest):
            kept[k] = '|'.join(row)
    # Compress recurring words in translation values only. Keep keys untouched.
    words = ['destinazione', 'sauvegardes', 'salvataggio', 'sauvegarde', 'SaveGuard', 'backups',
             'destino', 'console', 'partida', 'backup', 'copias', 'Backup', 'worden', 'saves',
             'kopii', 'Title', 'gioco', 'copia', 'копии', 'save', 'back', 'niet', 'jogo',
             'Back', 'game', 'jour', 'está', 'Solo']
    unpack = 'function unpackRow(s){return s.replace(/~([0-9a-z])/g,(_,i)=>'+_json.dumps(words)+'[parseInt(i,36)]).split("|")}'
    for table in (packed, kept):
        for key, value in table.items():
            if '~' in value:
                raise ValueError('Reserved translation marker in ' + key)
            for i, word in enumerate(words):
                sym = '~' + (str(i) if i < 10 else chr(87 + i))
                value = value.replace(word, sym)
            table[key] = value
    return (text[:ba] + _json.dumps(packed, ensure_ascii=False, separators=(',', ':'))
            + ';' + unpack + 'for(var __bk in translations) translations[__bk]=unpackRow(translations[__bk]);'
            + text[be:ea] + _json.dumps(kept, ensure_ascii=False, separators=(',', ':'))
            + ';for(var __ek in EXTRA_TR) EXTRA_TR[__ek]=unpackRow(EXTRA_TR[__ek]);' + text[ee:])


def patch_bundle(text, nm):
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
    def block(start, end, new, include_end=False):
        nonlocal text
        ss, es = S(start), S(end)
        i = text.find(ss)
        if i < 0 or text.find(ss, i + 1) >= 0:
            raise SystemExit(f'{nm}: block start count != 1: {ss[:120]!r}')
        j = text.find(es, i)
        if j < 0:
            raise SystemExit(f'{nm}: block end not found: {es[:120]!r}')
        if include_end: j += len(es)
        text = text[:i] + S(new) + text[j:]
    # longer-timeout RPC client for native save operations
    rep('var connect = (url, token = "") => makeRpc((u, opts) => Http.request(u, opts), url, { token });',
        'var connect = (url, token = "", timeoutMs = 5e3) => makeRpc((u, opts) => Http.request(u, opts), url, { token, timeoutMs });')
    # extra translations after translation table
    marker = 'function translate(lang, key, ...values) {'
    if text.count(marker) != 1:
        raise SystemExit(f'{nm}: translate marker count')
    text = text.replace(marker, S(TR_JS) + marker)
    # tabs: new order with Re-Region at index 3, Settings at index 5
    rep('var tabs = ["\\xDCbersicht", "Spiele", "Sicherungen", "Einstellungen", "Protokoll"];',
        'var tabs = ["\\xDCbersicht", "Spiele", "Sicherungen", "Re-Region", "Protokoll", "Einstellungen"];')
    # helper components before App
    marker = 'function App() {'
    if text.count(marker) != 1:
        raise SystemExit(f'{nm}: App marker count')
    text = text.replace(marker, S(NEW_HELPERS) + marker)
    # state declarations
    rep('const [deleteReport, setDeleteReport] = (0, import_react24.useState)(null);',
        'const [deleteReport, setDeleteReport] = (0, import_react24.useState)(null);\nconst [gdb, setGdb] = (0, import_react24.useState)({ info: null, infoLoading: false, infoError: "" });\nconst gdbRef = (0, import_react24.useRef)(gdb);\ngdbRef.current = gdb;\nconst [port, setPort] = (0, import_react24.useState)(null);\nconst portRef = (0, import_react24.useRef)(port);\nportRef.current = port;\nconst [lastPort, setLastPort] = (0, import_react24.useState)(() => readLastPort(FileSystem));\nconst [reSel, setReSel] = (0, import_react24.useState)(null);\nconst [reChecks, setReChecks] = (0, import_react24.useState)({});\nconst reChecksRef = (0, import_react24.useRef)(reChecks);\nreChecksRef.current = reChecks;\nconst reLoadingRef = (0, import_react24.useRef)(false);')
    rep('subSel = (0, import_react24.useRef)([null, null]), subList = (0, import_react24.useRef)(null), updBusy = (0, import_react24.useRef)(false);',
        'subSel = (0, import_react24.useRef)([null, null]), subList = (0, import_react24.useRef)(null), updBusy = (0, import_react24.useRef)(false), longClient = (0, import_react24.useRef)(connect(defaultBase, "", 180000));')
    rep('client.current = connect(base, token);',
        'client.current = connect(base, token);\nlongClient.current = connect(base, token, 180000);')
    # keep confirm open for rollback config; refresh condition
    rep('old.method !== "delete_all" && old.method !== "update_install" && !entries.backups.some',
        'old.method !== "delete_all" && old.method !== "update_install" && old.method !== "rollback_region" && old.method !== "delete_save" && !entries.backups.some')
    # protocol loading state + logsLoaded
    rep('const [data, setData] = (0, import_react24.useState)({ status: null, config: null, storage: null, games: null, backups: [], total: 0, logs: [], viewKey: null, warnings: [], version: null, capabilities: null });',
        'const [data, setData] = (0, import_react24.useState)({ status: null, config: null, storage: null, games: null, backups: [], total: 0, logs: [], logsLoaded: false, viewKey: null, warnings: [], version: null, capabilities: null });')
    rep('setData({ status: null, config: null, storage: null, games: null, backups: [], total: 0, logs: [], viewKey: null, warnings: [], version: null, capabilities: null });',
        'setData({ status: null, config: null, storage: null, games: null, backups: [], total: 0, logs: [], logsLoaded: false, viewKey: null, warnings: [], version: null, capabilities: null });\nsetGdb({ info: null, infoLoading: false, infoError: "" });\nsetPort(null);\nsetReSel(null);\nsetReChecks({});\nreChecksRef.current = {};\nreLoadingRef.current = false;\nsetLastPort(null);\nsetDeleteReport(null);')
    # warning/error colors must not be lost for hint texts (C uses 45px hint in the base)
    if is_c:
        rep('size === "hint" ? { fontFamily: "Inter-Regular", fontSize: 45, color: "#A4B1CA" }',
            'size === "hint" ? { fontFamily: "Inter-Regular", fontSize: 45, color: tone === "danger" ? "#FF9BA7" : tone === "accent" ? "#74ECDC" : "#A4B1CA" }')
    else:
        rep('size === "hint" ? { fontFamily: "Inter-Regular", fontSize: 23, color: "#A4B1CA" }',
            'size === "hint" ? { fontFamily: "Inter-Regular", fontSize: 23, color: tone === "danger" ? "#FF9BA7" : tone === "accent" ? "#74ECDC" : "#A4B1CA" }')
    # do not focus a nonexistent batchCancel during delete_all
    rep('if (batch) key = confirm && confirm.method === "batch_cancel" ? "batchResume" : "batchCancel";',
        'if (batch) { if (batch.kind === "delete_all") key = null; else key = confirm && confirm.method === "batch_cancel" ? "batchResume" : "batchCancel"; }')
    rep('if (current.tab === 4) {\nconst logs = (await rpc("get_logs", { limit: 30 })).logs;\nif (stillCurrent() && current.key === filter.current.key) setData((old) => ({ ...old, logs }));\n}',
        'if (current.tab === 4) {\nconst logs = (await rpc("get_logs", { limit: 30 })).logs;\nif (stillCurrent() && current.key === filter.current.key) setData((old) => ({ ...old, logs, logsLoaded: true }));\n}')
    rep('data.logs.length ? data.logs.map((l, i) => (0, import_jsx_runtime.jsxs)(Panel, { children: [',
        '!data.logsLoaded ? (0, import_jsx_runtime.jsx)(Panel, { children: (0, import_jsx_runtime.jsx)(Tx, { children: t("Protokolle werden geladen …") }) }) : data.logs.length ? data.logs.map((l, i) => (0, import_jsx_runtime.jsxs)(Panel, { children: [')
    # navigate & back
    rep('setConfirm(null);\nsetBackup(null);\nsetGame(null);\nsetProfile(null);\nsetNote("");\nsetPage(0);\nsetBackupPage(0);\nsetTab(index);',
        'setConfirm(null);\nsetPort(null);\nsetReSel(null);\nsetBackup(null);\nsetGame(null);\nsetProfile(null);\nsetNote("");\nsetPage(0);\nsetBackupPage(0);\nif (index === 4) setData((old) => ({ ...old, logs: [], logsLoaded: false }));\nsetTab(index);')
    rep('if (confirm) {\nsetConfirm(null);\nreturn true;\n}\nif (backup) {',
        'if (confirm) {\nsetConfirm(null);\nreturn true;\n}\nif (port) {\nsetPort(null);\nreturn true;\n}\nif (backup) {')
    rep('if (game) {\nnavigate(1);\nreturn true;\n}\nif (tab !== 0) {',
        'if (game) {\nnavigate(1);\nreturn true;\n}\nif (reSel) {\nsetReSel(null);\nreturn true;\n}\nif (tab !== 0) {')
    rep('const onAction = (action) => {\nif (confirm) return false;',
        'const onAction = (action) => {\nif (confirm || port) return false;')
    # settings/re-region tab index switches
    rep('if (action === "options") {\nnavigate(3);\nreturn true;\n}',
        'if (action === "options") {\nnavigate(5);\nreturn true;\n}')
    rep('(0, import_jsx_runtime.jsx)(Button2, { title: t("Einstellungen"), action: () => navigate(3) })',
        '(0, import_jsx_runtime.jsx)(Button2, { title: t("Einstellungen"), action: () => navigate(5) })')
    # insert app functions before main return
    marker = 'return (0, import_jsx_runtime.jsx)(FocusScope, { autoFocus: true, wrap: true, onAction, onBack: back, children:'
    if text.count(marker) != 1:
        raise SystemExit(f'{nm}: main return marker count')
    text = text.replace(marker, S(APP_FUNCS) + marker)
    # hide tab bar/main content when port panel open
    rep('!confirm && (0, import_jsx_runtime.jsx)(View2, { style: { flexDirection: "row", alignItems: "center", gap: ~18~ }, children: [',
        '!confirm && !port && (0, import_jsx_runtime.jsx)(View2, { style: { flexDirection: "row", alignItems: "center", gap: ~18~ }, children: [')
    rep('confirm ? null : tab === 0 ?',
        '(confirm || port) ? null : tab === 0 ?')
    rep('(0, import_jsx_runtime.jsx)(ScrollView2, { key: tab, style:{ flex: 1 }, children:',
        '(0, import_jsx_runtime.jsx)(ScrollView2, { key: tab + ":" + (reSel || "") + ":" + (port ? "p" : ""), style:{ flex: 1 }, children:')
    # replace settings branch index 3 with Re-Region tab 3 and Settings tab 5
    rep(': tab === 3 ? (0, import_jsx_runtime.jsx)(FocusScope, { wrap: true, children: (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [\n(0, import_jsx_runtime.jsx)(Tx, { size: "hero", children: t("Einstellungen") }),',
        ': tab === 3 ? renderReRegionSafe() : tab === 5 ? (0, import_jsx_runtime.jsx)(FocusScope, { wrap: true, children: (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [\n(0, import_jsx_runtime.jsx)(Tx, { size: "hero", children: t("Einstellungen") }),')
    # port panel before confirm panel
    rep('confirm && (0, import_jsx_runtime.jsxs)(Panel, { children: [\n(0, import_jsx_runtime.jsx)(Tx, { size: "hero", children: confirm.method === "batch_cancel"',
        'port && !confirm && renderPort(),\nconfirm && (0, import_jsx_runtime.jsxs)(Panel, { children: [\n(0, import_jsx_runtime.jsx)(Tx, { size: "hero", children: confirm.method === "batch_cancel"')
    # settings DB panel before language panel
    rep('(0, import_jsx_runtime.jsxs)(Panel, { children: [\n(0, import_jsx_runtime.jsx)(Tx, { size: "section", children: t("Sprache") }),',
        'renderGamedbSettings(),\n(0, import_jsx_runtime.jsxs)(Panel, { children: [\n(0, import_jsx_runtime.jsx)(Tx, { size: "section", children: t("Sprache") }),')
    # delete-save button in the existing Spiele detail panel
    rep('] }),\n" ",\nconfig && !locked && (0, import_jsx_runtime.jsx)(Button2, { title: isExcluded(game, config.excluded_games)',
        '] }),\n!locked && game.has_save && gdbHas("delete_save_data") && (game.platform === "PS5" || game.platform === "PS4") && !(data.games || []).find((g) => g.title_id === game.title_id)?.running && (0, import_jsx_runtime.jsx)(Button2, { title: t("Spielstand löschen"), action: () => {\nconst targets = profile ? [profile] : (game.users || []).map((u) => u.user_id).filter(Boolean);\nif (!targets.length) { setMessage(t("Kein Spielstand vorhanden.")); return; }\nif (profile) setConfirm({ method: "delete_save", b: { backup_id: "__delete_save__", game_name: game.name, user_id: profile, created_at: "" }, game, users: [profile] });\nelse setConfirm({ method: "delete_save_pick", b: { backup_id: "__delete_save__", game_name: game.name, user_id: t("Alle Profile"), created_at: "" }, game, users: targets });\n} }),\n" ",\nconfig && !locked && (0, import_jsx_runtime.jsx)(Button2, { title: isExcluded(game, config.excluded_games)')
    # confirm dialog title and exclusions
    rep(': confirm.method === "update_install" ? t("Update auf v{0} installieren?", updVer) : t("Sicherung endgültig löschen?")',
        ': confirm.method === "update_install" ? t("Update auf v{0} installieren?", updVer) : (confirm.method === "delete_save" || confirm.method === "delete_save_pick") ? t("Spielstand löschen?") : confirm.method === "rollback_region" ? t("Portierung zurückrollen?") : t("Sicherung endgültig löschen?")')
    rep('confirm.method !== "batch_cancel" && confirm.method !== "backup_select" && confirm.method !== "delete_all" && confirm.method !== "update_install" && (0, import_jsx_runtime.jsxs)(Tx, { children: [\nconfirm.b.game_name,',
        'confirm.method !== "batch_cancel" && confirm.method !== "backup_select" && confirm.method !== "delete_all" && confirm.method !== "update_install" && confirm.method !== "delete_save" && confirm.method !== "delete_save_pick" && confirm.method !== "rollback_region" && (0, import_jsx_runtime.jsxs)(Tx, { children: [\nconfirm.b.game_name,')
    rep('confirm.method !== "restore_all" && confirm.method !== "batch_cancel" && confirm.method !== "backup_select" && confirm.method !== "delete_all" && confirm.method !== "update_install" && (0, import_jsx_runtime.jsx)(Tx, { children: formatDate2(confirm.b.created_at) }),',
        'confirm.method !== "restore_all" && confirm.method !== "batch_cancel" && confirm.method !== "backup_select" && confirm.method !== "delete_all" && confirm.method !== "update_install" && confirm.method !== "delete_save" && confirm.method !== "delete_save_pick" && confirm.method !== "rollback_region" && (0, import_jsx_runtime.jsx)(Tx, { children: formatDate2(confirm.b.created_at) }),')
    rep('confirm.method === "backup_select" || confirm.method === "delete_all" || confirm.method === "update_install" ? null : (0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: confirm.method === "batch_cancel"',
        'confirm.method === "backup_select" || confirm.method === "delete_all" || confirm.method === "update_install" || confirm.method === "delete_save" || confirm.method === "delete_save_pick" || confirm.method === "rollback_region" ? null : (0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: confirm.method === "batch_cancel"')
    rep('confirm.method === "delete_all" && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [\n(0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: t("Möchtest du wirklich alle mit SaveGuard erstellten Sicherungen löschen?',
        '(confirm.method === "delete_save" || confirm.method === "delete_save_pick") && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [\n(0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: t("Der aktuelle Spielstand wird dauerhaft von der Konsole gelöscht. Vorher wird ein vollständiger Sicherungs-Snapshot angelegt.") }),\n(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [confirm.b.game_name || "", " · ", confirm.b.user_id || "", " · ", t("Profile"), ": ", (confirm.users || []).length] })\n] }),\nconfirm.method === "rollback_region" && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [\n(0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: t("Der Zielspielstand wird auf den Snapshot vor der Portierung zurückgesetzt (Rows und Dateien). Der Snapshot bleibt erhalten.") }),\n(0, import_jsx_runtime.jsxs)(Tx, { size: "hint", children: [confirm.b.target_title_id || "", " · ", confirm.b.snapshot_dir || ""] })\n] }),\nconfirm.method === "delete_all" && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [\n(0, import_jsx_runtime.jsx)(Tx, { size: "hint", children: t("Möchtest du wirklich alle mit SaveGuard erstellten Sicherungen löschen?')
    rep('confirm.method === "update_install" ? (0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", gap: ~24~, flexWrap: "wrap" }, children: [\n(0, import_jsx_runtime.jsx)(Button2, { title: t("Abbrechen"), autoFocus: true, focusKey: "updateCancel"',
        'confirm.method === "delete_save_pick" ? (0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", gap: ~24~, flexWrap: "wrap" }, children: [\n(0, import_jsx_runtime.jsx)(Button2, { title: t("Abbrechen"), autoFocus: true, focusKey: "confirmCancel", action: () => setConfirm(null) }),\n(confirm.users || []).map((u) => (0, import_jsx_runtime.jsx)(Button2, { title: u, action: () => setConfirm((c) => c ? { ...c, method: "delete_save", users: [u], b: { ...c.b, user_id: u } } : c) }, u)),\n(confirm.users || []).length > 1 ? (0, import_jsx_runtime.jsx)(Button2, { title: t("Alle Profile") + " (" + (confirm.users || []).length + ")", action: () => setConfirm((c) => c ? { ...c, method: "delete_save", users: c.users, b: { ...c.b, user_id: t("Alle Profile") } } : c) }) : null\n] }) : confirm.method === "delete_save" ? (0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", gap: ~24~, flexWrap: "wrap" }, children: [\n(0, import_jsx_runtime.jsx)(Button2, { title: t("Abbrechen"), autoFocus: true, focusKey: "confirmCancel", action: () => setConfirm(null) }),\n(0, import_jsx_runtime.jsx)(DangerButton, { title: t("Endgültig löschen"), action: () => { const c = confirm; setConfirm(null); runDeleteSave(c); } })\n] }) : confirm.method === "rollback_region" ? (0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", gap: ~24~, flexWrap: "wrap" }, children: [\n(0, import_jsx_runtime.jsx)(Button2, { title: t("Abbrechen"), autoFocus: true, focusKey: "confirmCancel", action: () => setConfirm(null) }),\n(0, import_jsx_runtime.jsx)(DangerButton, { title: t("Rollback ausführen"), action: () => { const c = confirm; setConfirm(null); runRollback(c.b); } })\n] }) : confirm.method === "update_install" ? (0, import_jsx_runtime.jsxs)(View2, { style: { flexDirection: "row", gap: ~24~, flexWrap: "wrap" }, children: [\n(0, import_jsx_runtime.jsx)(Button2, { title: t("Abbrechen"), autoFocus: true, focusKey: "updateCancel"')
    audit_patch(text, nm, rep, block, is_c)
    text = _prune_base_translations(text, BASE_DROP)
    text = _optimize_translations(text)
    text = minify_js(text, nm)
    nb = text.encode('utf-8')
    limit = (E1 - S1) if nm == 'A' else (E2 - S2)
    if len(nb) > limit - 1:
        raise SystemExit(f'{nm}: bundle grew too much: {len(nb)} > {limit - 1}')
    slack = limit - len(nb)
    nb = nb + b'\n' + b' ' * (slack - 1)
    return nb, slack


def extract_eboot(img):
    bs = img[:512]
    fat_off, fat_len, heap_off, cluster_count, root_cluster = struct.unpack_from('<IIIII', bs, 80)
    bsz = 1 << bs[108]; cbytes = bsz * (1 << bs[109]); baseoff = heap_off * bsz
    co5 = baseoff + (5 - 2) * cbytes
    return co5, bytearray(img[co5:co5 + EBOOT_SIZE])


def main():
    version = (PROJ / 'VERSION').read_text(encoding='ascii').strip()
    base_out = TEMP / 'v070_base.exfat'
    TEMP.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([sys.executable, str(HERE / 'build_gui_fix6.py'), '--app-version', version, '--out', str(base_out)], capture_output=True, encoding='utf-8')
    if r.returncode != 0:
        raise SystemExit('fix6 base build failed: ' + r.stdout[-1200:] + r.stderr[-1200:])
    img = bytearray(base_out.read_bytes())
    co5, eb = extract_eboot(img)
    report = {}
    for nm, s, e in [('A', S1, E1), ('C', S2, E2)]:
        cur = eb[s:e].decode('utf-8')
        nb, slack = patch_bundle(cur, nm)
        assert len(nb) == (e - s)
        eb[s:e] = nb
        outjs = TEMP / f'v070_gdb_{nm}.js'
        outjs.write_bytes(nb)
        rr = subprocess.run(['node', '--check', str(outjs)], capture_output=True, encoding='utf-8')
        if rr.returncode != 0:
            raise SystemExit(f'{nm} node --check failed: {rr.stderr[:2000]}')
        report[nm] = {'slack': slack, 'used': len(nb.rstrip(b' \n'))}
    eb = bytes(eb)
    img[co5:co5 + len(eb)] = eb
    out = HERE / f'PS5_SaveGuard_GUI_v{version}_Motion.exfat'
    tmp_out = HERE / f'PS5_SaveGuard_GUI_v{version}_Motion.exfat.tmp'
    tmp_out.write_bytes(img)
    os.replace(tmp_out, out)
    report['app_version'] = version
    report['image'] = {'file': str(out), 'crc32': '%08x' % (zlib.crc32(bytes(img)) & 0xffffffff), 'sha256': hashlib.sha256(bytes(img)).hexdigest(), 'size': len(img)}
    report['eboot'] = {'size': len(eb), 'sha256': hashlib.sha256(eb).hexdigest()}
    print(json.dumps(report, indent=1, ensure_ascii=False))


if __name__ == '__main__':
    main()
