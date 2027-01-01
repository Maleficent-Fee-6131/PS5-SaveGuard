// Nur für die Offline-Testumgebung in tools, keine PS5-Verbindung.
// node Sonderfaelle.cjs A.pre.js <Pfad zum tools-Ordner>
const fs=require('fs'), path=require('path'), assert=require('node:assert/strict');
const root=path.resolve(process.argv[3]||'tools');
const setup=fs.readFileSync(path.join(root,'gui_audit_tests.cjs'),'utf8').split("\ntest('")[0]
.replace("require('./gui_audit_check.cjs')","require("+JSON.stringify(path.join(root,'gui_audit_check.cjs'))+")");
const {makeWorld,baseWorldData:base,deferred,NEXT_VERSION}=new Function('require',setup+'\nreturn {makeWorld,baseWorldData,deferred,NEXT_VERSION}')(require);
let failures=0,passed=0,errors=0;
async function probe(id,fn){
 try{const [ok,detail]=await fn();if(ok)passed++;else failures++;console.log(ok?'OK':'ABWEICHUNG',id,JSON.stringify(detail));}
 catch(e){errors++;console.log('TESTFEHLER',id,e.message)}
}
const go=(a,i)=>a.pressKey('navTab'+i), btn=(a,k)=>!!a.byKey(k)?.props.onPress;
const poll=async({env,app})=>{env.advance(10000);await env.tick();await app.flush(35)};
const openGame=async a=>{await go(a,1);await a.pressText('NFS Unbound')};
const calls=(w,m)=>w.calls.filter(c=>c.method===m).map(c=>c.params);
const fail=()=>{throw new Error('test_list_failure')};
(async()=>{

const listen=y=>{const out=[];y.env.sg.manager.focus=(k)=>{out.push(k);return true};return out};
const text=a=>a.last().text;
const press=async(a,...keys)=>{for(const k of keys)await a.pressKey(k)};
const failMsg=msg=>()=>{throw new Error(msg)};
await probe('N01 Plus eins behält den Fokus',async()=>{
 const y=await makeWorld(),a=y.app,f=listen(y);await press(a,'navTab5','rowMinPlaytime','opt_rowMinPlaytime_custom');await a.flush(25);f.length=0;await a.pressKey('num_rowMinPlaytime_p1');await a.flush(25);return [!f.includes('num_rowMinPlaytime_save'),{focusRequests:f,writes:calls(y.w,'set_config').length}]});
await probe('N02 Kreis aus Eigener Wert zurück zur Option',async()=>{
 const y=await makeWorld(),a=y.app,f=listen(y);await press(a,'navTab5','rowMinPlaytime','opt_rowMinPlaytime_custom');await a.flush(25);f.length=0;a.back();await a.flush(25);return [f.includes('opt_rowMinPlaytime_custom'),f]});
await probe('N03 Auswahl und Aktionsgruppe schließen sich gegenseitig',async()=>{
 const {app:a}=await makeWorld();await press(a,'navTab5','rowPanelUpdates','rowNotify');return [!btn(a,'updCheck'),{updates:btn(a,'updCheck'),notify:btn(a,'opt_rowNotify_all')}]});
await probe('N04 Offline-Kaltstart lässt lokale Optionen zu, entfernte Optionen fehlen',async()=>{
 const {app:a}=await makeWorld({setup:(_,w)=>{w.offline=true}});await go(a,5);const keys=['rowLanguage','rowPanelUpdates','rowPanelAbout'];return [keys.every(k=>btn(a,k))&&!btn(a,'rowReduceMotion')&&!btn(a,'connAddr'),{present:keys.filter(k=>btn(a,k)),removed:!btn(a,'rowReduceMotion')&&!btn(a,'connAddr')}]});
await probe('N05 Weniger Bewegung entfernt, Animationen bleiben aktiv',async()=>{
 const {app:a,env}=await makeWorld();await press(a,'navTab5');const removed=!btn(a,'rowReduceMotion')&&!text(a).includes('Weniger Bewegung');await go(a,2);const f=a.byKey('bk_backup_000003').props.whileFocus;return [removed&&f&&f.y!==0&&!env.files.has('/data/PS5SaveGuard/saveguard-motion.json'),{removed,focus:f}]});
await probe('N06 Bestätigter Wert stimmt mit Serverantwort überein',async()=>{
 const {app:a,w}=await makeWorld();w.custom.set_config=()=>({config:w.config,warnings:[]});await press(a,'navTab5','rowMinPlaytime','opt_rowMinPlaytime_30');await a.flush(50);return [!a.last().lines.split('\n').includes('Gespeichert'),{row:a.byKey('rowMinPlaytime').text,msg:a.last().lines.split('\n').filter(l=>l.includes('gespeichert')||l.includes('Gespeichert')).slice(-4)}]});
await probe('N07 Ausgefallene Speicherabfrage zeigt keine positive Bereitschaft',async()=>{
 const y=await makeWorld();y.w.custom.get_storage_info=fail;await poll(y);const lines=y.app.last().lines.split('\n').filter(x=>/^(Aktiv|Status:|Daten sind|Daten konnten)/.test(x));return [!lines.includes('Aktiv'),lines]});
await probe('N08 Lokale Prüfung genügt bei ungeprüftem Spiegel nicht',async()=>{
 const d=base();d.backups[0].mirror={destination:'usb',verified:false};const {app:a}=await makeWorld(d);const msg=a.last().lines.split('\n').filter(x=>/externe Sicherung|Spiegel/i.test(x));return [!text(a).includes('Letzte externe Sicherung:'),msg]});
await probe('N09 Neueste lokale Sicherung verdeckt ältere geprüfte M.2-Kopie nicht',async()=>{
 const d=base();Object.assign(d.backups[0],{destination:'local',mirror:null});Object.assign(d.backups[1],{destination:'m2',mirror:{destination:'m2',verified:true},integrity_status:'verified',payload_available:true});const {app:a}=await makeWorld(d);return [!text(a).includes('Keine externe Sicherung nachgewiesen'),a.last().lines.split('\n').filter(x=>/externe Sicherung/i.test(x))]});
await probe('N10 Fehlende Profilabfrage verhindert Löschen im offenen Dialog',async()=>{
 const y=await makeWorld(),a=y.app;await openGame(a);await press(a,'gameDelete','pickUser_u2');y.w.custom.get_games=fail;await poll(y);if(btn(a,'confirmDeleteSave'))await a.pressKey('confirmDeleteSave');const r=calls(y.w,'delete_save_data');return [!r.length,r]});
for(const [id,key,method] of [['N11','bkRestore','restore_backup'],['N12','bkDelete','delete_backup']]){
 await probe(id+' Version der Sicherung im Einzeldialog geändert',async()=>{
 const y=await makeWorld(),a=y.app;await press(a,'navTab2','bk_backup_000003',key);Object.assign(y.w.backups[0],{checksum:'different',size_bytes:7777,created_at:'2026-04-04T00:00:00Z'});await poll(y);if(btn(a,'confirmOk'))await a.pressKey('confirmOk');const r=calls(y.w,method);return [!r.length,r]})}
await probe('N13 Verschwundenes Versionsmerkmal beim Sammellöschen',async()=>{
 const {app:a,w}=await makeWorld({backups:[base().backups[0]]});await press(a,'navTab2','bkDeleteAll');Object.assign(w.backups[0],{checksum:null,size_bytes:7777});await a.pressKey('confirmDeleteAll');const r=calls(w,'delete_backup');return [!r.length,r]});
await probe('N14 Beschäftigter Dienst vor Profilbestätigung',async()=>{
 const y=await makeWorld(),a=y.app;await openGame(a);await press(a,'gameDelete','pickUser_u2');y.w.status.active_operation={operation_id:'job_busy',state:'running'};y.w.custom.get_progress=()=>({operation:y.w.status.active_operation});await poll(y);if(btn(a,'confirmDeleteSave'))await a.pressKey('confirmDeleteSave');const r=calls(y.w,'delete_save_data');return [!r.length,r]});
await probe('N15 Konflikt bei erstem Profil stoppt weitere Löschanfragen',async()=>{
 const {app:a,w}=await makeWorld();await openGame(a);w.custom.delete_save_data=()=>{throw Object.assign(new Error('already active'),{code:'E011'})};await press(a,'gameDelete','pickAll','confirmDeleteSave');const r=calls(w,'delete_save_data');return [r.length===1,r]});
await probe('N16 Einzelaktion mit deleted=false meldet keinen Erfolg',async()=>{
 const {app:a,w}=await makeWorld();w.custom.delete_backup=()=>({deleted:false});await press(a,'navTab2','bk_backup_000003','bkDelete','confirmOk');await a.flush(40);return [!text(a).includes('Änderung gespeichert'),a.last().lines.split('\n').slice(-2)]});
await probe('N17 Netzwerkfehler in englischer Sprache stoppt Stapel',async()=>{
 const {app:a,w}=await makeWorld();w.custom.create_backup=failMsg('Network request failed');await press(a,'navTab1','backupAll','batchSelectAll');await a.flush(40);const r=calls(w,'create_backup');return [r.length===1,r]});
await probe('N18 Fortschritt nach verschwundener Auftrags-ID unklar',async()=>{
 const {app:a,w}=await makeWorld();w.custom.create_backup=()=>({operation_id:'job_1'});w.custom.get_progress=()=>{throw Object.assign(new Error('unknown operation'),{code:'E014'})};await press(a,'navTab1','backupAll','batchSelectAll');await a.flush(40);const r=calls(w,'create_backup');return [r.length===1,r]});
await probe('N19 Null als Gesamtzahl nicht als vollständige Seite werten',async()=>{
 const {env}=await makeWorld();const r=await env.sg.fetchAllBackups(async()=>({backups:base().backups,total:null}),{});return [!!r.incomplete,{count:r.backups.length,total:r.reportedTotal,incomplete:r.incomplete}]});
await probe('N20 Tabfilter im Spieldetail gesperrt',async()=>{
 const {app:a}=await makeWorld();await openGame(a);const r=a.action('r2');await a.settle();return [!r,{handled:r,stillInDetail:btn(a,'gameBack')}]});
await probe('N21 Profilwahl bleibt nach Änderung erreichbar',async()=>{
 const {app:a}=await makeWorld();await openGame(a);await press(a,'gameProfile','gameProfileOpt_u2');const row=a.byKey('gameProfile');return [row?.text.includes('u2')&&!btn(a,'gameProfileOpt_all'),row?.text]});
await probe('N22 Löschvorschau listet betroffene IDs',async()=>{
 const {app:a,w}=await makeWorld();await press(a,'navTab2','bkDeleteAll');const entries=w.backups.filter(x=>!x.protected).map(b=>b.backup_id);return [entries.every(id=>text(a).includes(id)),{expected:entries,visible:entries.filter(id=>text(a).includes(id))}]});
await probe('N23 Alle zwölf Absätze der Updatehinweise lesbar',async()=>{
 const manifest={version:NEXT_VERSION,download_url:'https://example.invalid/PS5-SaveGuard.exfat',sha256:'a'.repeat(64),size:1234,changelog:Array.from({length:12},(_,i)=>'Kapitel_'+(i+1)+'_ '+('Information '.repeat(5))).join('\n\n')};
 const y=await makeWorld({files:{'/data/PS5SaveGuard/update/offer_update.flag':'1\n'},setup:env=>{const net=env.sandbox.__ps5ReactNative.network;let i=0;const rs=[];net.request=()=>{const body=JSON.stringify(manifest);rs.push({id:++i,state:'completed',status:200,body,total:body.length,received:body.length,written:body.length,bytesPerSecond:1,connections:1,retries:0,bufferedBytes:0});return i};net.poll=()=>rs;net.cancel=()=>{}}});
 await y.env.tick();const a=y.app;await a.flush(120);if(btn(a,'confirmReleaseToggle'))await a.pressKey('confirmReleaseToggle');let pages=0;const seen=new Set();do{pages++;for(let m of text(a).matchAll(/Kapitel_(\d+)_/g))seen.add(m[1]);if(!btn(a,'confirmRelPageNext'))break;await a.pressKey('confirmRelPageNext')}while(pages<8);assert(seen.size>0,'kein Text geladen');return [seen.size===12,{pages,seen:[...seen]}]});
await probe('N24 Eigener Zahlenwert wird bei Abbruch verworfen',async()=>{
 const {app:a,w}=await makeWorld();await press(a,'navTab5','rowMaxVersions','opt_rowMaxVersions_custom','num_rowMaxVersions_p1');a.back();await a.settle();a.back();await a.settle();return [!calls(w,'set_config').length&&btn(a,'rowMaxVersions'),{value:a.byKey('rowMaxVersions')?.text}]});
await probe('N25 Parallele Statusabfragen bei 80 Gruppen begrenzt',async()=>{
 const [g,s]=base().games,games=[];for(let i=0;i<80;i++){const f={concept_id:300+i,db_game_key:'n'+i};games.push({...g,...f,title_id:'I'+i},{...s,...f,title_id:'S'+i})}
 const {app:a,w}=await makeWorld({games,savesBackedUp:true});const d=deferred();w.custom.check_reregion=()=>d.promise;await go(a,3);const count=calls(w,'check_reregion').length;d.resolve({status:'unknown',transfer_supported:false});await a.flush(40);return [count>0&&count<=4,{openBeforeFirstAnswer:count}]});
await probe('N26 Kein toter Aufwärtspfeil nach Listenfehler',async()=>{
 const y=await makeWorld();await go(y.app,2);y.w.custom.get_backups=fail;await poll(y);const key=y.app.byKey('bk_backup_000003')?.props.nextFocusUp;return [!key||btn(y.app,key),{key,target:btn(y.app,key)}]});
await probe('N27 Neue Ereignisse verändern den Schlüssel älterer Zeilen ohne ID nicht',async()=>{
 const {env}=await makeWorld();const ev={event:'backup_created',message:'example',timestamp:'2026-01-02T03:04:05Z'};return [env.sg.logUid(ev,0)===env.sg.logUid(ev,2),[env.sg.logUid(ev,0),env.sg.logUid(ev,2)]]});
await probe('N28 Fokusauftrag nach Übernahme neuer Protokolleinträge',async()=>{
 const y=await makeWorld(),f=listen(y);await go(y.app,4);y.w.logs.unshift({...y.w.logs[0],id:'ev9',message:'new'});await y.env.tick();await y.app.flush(30);f.length=0;await y.app.pressKey('logNew');await y.app.flush(45);return [f.some(x=>x.startsWith('log_')),f]});
await probe('N29 UI-Sprache im geöffneten Zahlenmenü und Warnungen',async()=>{
 const y=await makeWorld();const {app:a,env}=y;await press(a,'navTab5','rowLanguage','opt_lang_en','rowMinPlaytime','opt_rowMinPlaytime_custom');a.back();await a.settle();a.back();await a.settle();await press(a,'rowPanelAbout','rowPanelUpdates','rowPanelGamedb','rowFallback','dest_internal','dest_local','rowNotify','toggle_logging');return [env.miss.size===0,[...env.miss].slice(0,20)]});
await probe('N30 Ungültige Sicherungs-ID nicht Bestandteil der Restore-Auswahl',async()=>{
 const d=base();d.backups[0].backup_id='invalid';const {app:a}=await makeWorld(d);await press(a,'navTab2','bkRestoreAll');await a.flush(40);return [!text(a).includes('invalid'),{shown:text(a).includes('invalid'),confirm:btn(a,'confirmRestoreAll')}]});
await probe('N31 Veraltete Sicherungsdaten geben kein falsches OK bei aktiver Liste',async()=>{
 const y=await makeWorld();await press(y.app,'navTab2','bk_backup_000003');y.w.custom.get_backups=fail;await poll(y);return [!btn(y.app,'bkRestore')&&!btn(y.app,'bkDelete'),{restore:btn(y.app,'bkRestore'),del:btn(y.app,'bkDelete')}]});
await probe('N32 Erneut aufgerufenes Protokoll verliert keine ungelesenen Ereignisse',async()=>{
 const y=await makeWorld();await go(y.app,4);y.w.logs.unshift({...y.w.logs[0],id:'ev9',message:'new'});await y.env.tick();await y.app.flush(20);const before=btn(y.app,'logNew');await go(y.app,4);return [before&&btn(y.app,'logNew'),{before,after:btn(y.app,'logNew')}]});
await probe('N33 Unveränderte Menüauswahl vermeidet Schreibzugriff',async()=>{
 const y=await makeWorld();await press(y.app,'navTab5','rowNotify','opt_rowNotify_errors','rowMinPlaytime','opt_rowMinPlaytime_10','toggle_enabled','opt_toggle_enabled_true');const r=calls(y.w,'set_config');return [r.length===0,r]});
await probe('N34 Nicht verfügbares Ersatzziel zeigt Hinweis',async()=>{
 const d=base();d.config.fallback_destination='none';d.config.backup_destinations=['usb'];d.storage.destinations.m2.available=false;d.storage.destinations.m2.writable=false;const {app:a}=await makeWorld(d);await press(a,'navTab5','rowFallback','opt_fallback_m2');return [/nicht verfügbar|nicht angeschlossen|nicht beschreibbar|nur lesbar/i.test(text(a)),text(a).slice(52,345)]});
await probe('N35 Neue Übersicht bei fehlender Konfiguration mit gültigem Sprungziel',async()=>{
 const {app:a}=await makeWorld({setup:(_,w)=>{w.offline=true}});const jump=btn(a,'ovGoStorage');if(jump)await a.pressKey('ovGoStorage');return [!!jump&&btn(a,'rowPanelGamedb'),{jump,panel:btn(a,'rowPanelGamedb'),old:btn(a,'rowDest')}]});
await probe('N36 Mehrfaches Öffnen der Menüzeilen ohne Doppelbelegung',async()=>{
 const {app:a}=await makeWorld();await go(a,5);const rows=a.buttons().map(x=>x.props.focusKey).filter(k=>k&&/^(toggle_|row)/.test(k));const bad=[];for(let k of rows){await a.pressKey(k);const ks=a.buttons().map(x=>x.props.focusKey).filter(Boolean);if(new Set(ks).size!==ks.length)bad.push(k);a.back();await a.settle()}return [rows.length>12&&!bad.length,{rows:rows.length,bad}]});
await probe('N37 Nach Wiederbetreten der Re-Region-Ansicht wird die wartende Zeile fertig',async()=>{
 // Simuliert nur hier die Bereinigung eines React-Effekts beim Wechsel der Abhängigkeiten.
 const y=await makeWorld({savesBackedUp:true});const {app:a,w,env}=y;const clean=new Map();env.hook.runEffects=(c)=>{const todo=c.pending;c.pending=[];for(const {slot,fn} of todo){if(clean.has(slot))clean.get(slot)();const stop=fn();if(typeof stop==='function')clean.set(slot,stop);else clean.delete(slot)}};
 const d=deferred();w.custom.check_reregion=()=>d.promise;await go(a,3);await go(a,4);await go(a,3);d.resolve({status:'unknown',transfer_supported:false});await a.flush(80);await a.pressKey('reCard_PPSA01717');await poll(y);await a.flush(40);return [!text(a).includes('Wird geprüft'),{waiting:text(a).includes('Wird geprüft'),checks:calls(w,'check_reregion').length}]});
await probe('N38 Entfernte Bewegungsoption schreibt keine Datei und lässt Fokusanimationen aktiv',async()=>{
 const y=await makeWorld(),a=y.app;await go(a,5);const removed=!btn(a,'rowReduceMotion');await press(a,'rowLanguage');a.back();await a.settle();await go(a,2);const f=a.byKey('bk_backup_000003').props.whileFocus;return [removed&&f&&f.y!==0&&![...y.env.files.keys()].some(k=>k.includes('saveguard-motion')),{removed,focus:f}]});
await probe('N39 Zielwarnung beim Abbrechen zurück auf Ausgangszeile',async()=>{
 const d=base();d.config.fallback_destination='none';d.config.backup_destinations=['usb'];d.storage.destinations.m2.available=false;d.storage.destinations.m2.writable=false;
 const y=await makeWorld(d),f=listen(y),a=y.app;await press(a,'navTab5','rowFallback');await a.pressKey('opt_fallback_m2');await a.settle();assert(btn(a,'confirmDestSave'));f.length=0;a.back();await a.settle();await a.flush(40);return [f.includes('rowFallback'),f]});
await probe('N40 Auswahl für eigenen Wert ohne Tastatur bleibt nutzbar',async()=>{
 const {app:a,w}=await makeWorld();await press(a,'navTab5','rowMinPlaytime','opt_rowMinPlaytime_custom','num_rowMinPlaytime_p1','num_rowMinPlaytime_p1','num_rowMinPlaytime_save');const r=calls(w,'set_config');return [r.length===1&&r[0].patch.minimum_playtime_minutes===12,r]});
await probe('N41 Leere Liste, USB nachträglich angeschlossen',async()=>{
 const y=await makeWorld({backups:[]}),{app:a,w}=y;w.custom.import_backups=()=>{w.backups=[base().backups[0]];return {imported:1,backup_ids:['backup_000003']}};await go(a,2);Object.assign(w.storage.destinations.usb,{available:true,writable:true,mount:'/mnt/usb0'});await a.pressKey('bkEmptyRefresh');await poll(y);const find=a.buttons().find(b=>/externe.*(suchen|importieren)|sicherungen.*einlesen/i.test(b.text));return [!!find||btn(a,'bk_backup_000003'),{importCalls:calls(w,'import_backups').length,restore:btn(a,'bkRestoreAll'),find:!!find}]});
await probe('N42 R2 schließt keine Sicherungsdetails unter Spiele',async()=>{
 const {app:a}=await makeWorld();await openGame(a);await a.pressKey('bk_backup_000002');const before=btn(a,'bkBack');a.action('r2');await a.settle();return [before&&btn(a,'bkBack'),{before,after:btn(a,'bkBack')}]});
await probe('N43 Liste bleibt nach gelöschter Detailkarte fokussierbar',async()=>{
 const {app:a}=await makeWorld();await press(a,'navTab2','bk_backup_000003','bkDelete','confirmOk');await a.flush(40);return [!btn(a,'bk_backup_000003')&&btn(a,'bk_backup_000002'),{remaining:a.buttons().filter(b=>b.props.focusKey?.startsWith('bk_backup_')).length}]});
await probe('N44 Gleichzeitige Eingaben auf einen Wert senden einen Auftrag',async()=>{
 const {app:a,w}=await makeWorld(),d=deferred();w.custom.set_config=()=>d.promise;await press(a,'navTab5','rowMinPlaytime');const fn=a.byKey('opt_rowMinPlaytime_30').props.onPress;fn();fn();await a.settle();d.resolve({config:w.config});await a.flush(50);return [calls(w,'set_config').length===1,{requests:calls(w,'set_config').length}]});
await probe('N45 Keine irreführende Abschlussmeldung bei fehlendem Fortschritt',async()=>{
 const y=await makeWorld(),{app:a,w}=y;w.status.active_operation={operation_id:'job_x',state:'running'};w.custom.get_progress=failMsg('progress_unreachable');await poll(y);return [/progress_unreachable|Fortschritt.*(fehl|nicht)|Status.*unklar/i.test(text(a)),a.last().lines.split('\n').filter(l=>/verbunden|Fortschritt|progress_unreachable|unklar|Status:/.test(l)).slice(0,5)]});
await probe('N46 Fehlende oder beschädigte neueste Version nennt ältere Alternative klar',async()=>{
 const d=base();d.backups=[{...d.backups[0],integrity_status:'corrupt'},{...d.backups[0],created_at:'2025-02-01T10:00:00Z',backup_id:'backup_000001'}];const {app:a}=await makeWorld(d);await press(a,'navTab2','bkRestoreAll');await a.flush(50);return [/ältere|frühere|Ersatzversion/i.test(text(a)),{olderID:text(a).includes('backup_000001'),canConfirm:btn(a,'confirmRestoreAll')}]});
await probe('N47 Offene Spielnotiz wird nicht unbemerkt auf anderes Profil übertragen',async()=>{
 const y=await makeWorld(),{app:a,w,env}=y;env.sandbox.__mockKeyboard.available=true;env.sandbox.__mockKeyboard.open=async()=>({status:'done',text:'Notiz von u1'});await openGame(a);await press(a,'gameProfile','gameProfileOpt_u1','gameNote');assert(text(a).includes('Notiz von u1'));await press(a,'gameProfile','gameProfileOpt_u2');if(btn(a,'gameBackup'))await a.pressKey('gameBackup');const r=calls(w,'create_backup');return [!r.some(x=>x.user_id==='u2'&&x.note==='Notiz von u1'),r]});
await probe('N48 Keine veraltete Löschfreigabe nach beschädigtem Listenstatus',async()=>{
 const y=await makeWorld(),a=y.app;await press(a,'navTab2','bk_backup_000003','bkDelete');y.w.custom.get_backups=fail;await poll(y);return [!btn(a,'confirmOk'),{ready:btn(a,'confirmOk')}]});
console.log({passed,failures,errors});process.exit(errors?2:failures?1:0);
})();


