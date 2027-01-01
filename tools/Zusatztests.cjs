// Nur für die Offline-Testumgebung in tools, keine PS5-Verbindung.
// node Zusatztests.cjs A.pre.js <Pfad zum tools-Ordner>
const fs=require('fs'), path=require('path'), assert=require('node:assert/strict');
const root=path.resolve(process.argv[3]||'tools');
const setup=fs.readFileSync(path.join(root,'gui_audit_tests.cjs'),'utf8').split("\ntest('")[0]
.replace("require('./gui_audit_check.cjs')","require("+JSON.stringify(path.join(root,'gui_audit_check.cjs'))+")");
const {makeWorld,baseWorldData:base,deferred}=new Function('require',setup+'\nreturn {makeWorld,baseWorldData,deferred}')(require);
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
await probe('T01 Ohne USB und M.2 keine aktive externe Sicherung',async()=>{
 const d=base();Object.assign(d.storage,{active_destination:null,fallback_active:false});Object.assign(d.storage.destinations.m2,{available:false,writable:false});
 const {app}=await makeWorld(d);const rows=app.last().lines.split('\n').filter(s=>/Aktiv|externe|nicht verfügbar|Ziel fehlt/.test(s));return [!rows.includes('Aktiv'),rows]});
await probe('T02 Fehler beim ersten Laden der Sicherungen sichtbar',async()=>{
 const {app,w}=await makeWorld();w.custom.get_backups=fail;await go(app,2);await app.flush(45);
 const t=app.last().text;return [/Fehler|fehlgeschlagen|nicht geladen|test_list_failure/i.test(t),t.slice(0,320)]});
await probe('T03 Nach Listenfehler keine Sammellöschung mit Altdaten',async()=>{
 const y=await makeWorld();await go(y.app,2);y.w.custom.get_backups=fail;await poll(y);const enabled=btn(y.app,'bkDeleteAll');return [!enabled,{enabled}]});
await probe('T04 Fehlgeschlagener Spieleabruf bleibt bis zum Erfolg sichtbar',async()=>{
 const y=await makeWorld();y.w.custom.get_games=fail;await poll(y);const a=y.app.last().text.includes('nicht vollständig');await y.env.tick();await y.app.flush(20);const b=y.app.last().text.includes('nicht vollständig');return [a&&b,{before:a,after:b}]});
await probe('T05 Letztes Profil verschwindet während Löschdialog',async()=>{
 const y=await makeWorld();const {app:a,w}=y;await openGame(a);await a.pressKey('gameDelete');await a.pressKey('pickUser_u2');Object.assign(w.games[0],{users:[],has_save:false});await poll(y);if(btn(a,'confirmDeleteSave'))await a.pressKey('confirmDeleteSave');const r=calls(w,'delete_save_data');return [!r.length,r]});
for(const [id,key,method,change] of [['T06','bkRestore','restore_backup',{integrity_status:'corrupt',payload_available:false}],['T07','bkDelete','delete_backup',{protected:true}]]){
 await probe(id+' Statuswechsel im Einzeldialog '+method,async()=>{
 const y=await makeWorld(),{app:a,w}=y;await go(a,2);await a.pressKey('bk_backup_000003');await a.pressKey(key);Object.assign(w.backups[0],change);await poll(y);if(btn(a,'confirmOk'))await a.pressKey('confirmOk');const r=calls(w,method);return [!r.length,r]})}
await probe('T08 Neu geschützte Sicherung aus Löschplan ausschließen',async()=>{
 const y=await makeWorld(),{app:a,w}=y;await go(a,2);await a.pressKey('bkDeleteAll');w.backups[0].protected=true;await poll(y);if(btn(a,'confirmDeleteAll'))await a.pressKey('confirmDeleteAll');const r=calls(w,'delete_backup');return [!r.some(x=>x.backup_id==='backup_000003'),r]});
await probe('T09 Doppelte IDs bei Seitenwechsel',async()=>{
 const {env}=await makeWorld();const b=base().backups[0];let r;try{r=await env.sg.fetchAllBackups(async()=>({total:2,backups:[b]}),{})}catch{return [true,'blocked']}return [r.backups.length===1&&!!r.incomplete,r.backups.map(x=>x.backup_id)]});
await probe('T10 Unvollständige Liste bei vorzeitig leerer Seite',async()=>{
 const {env}=await makeWorld();let r;try{r=await env.sg.fetchAllBackups(async(_,p)=>({total:4,backups:p.offset?[]:base().backups}),{})}catch{return [true,'blocked']}return [!!r.incomplete,{rows:r.backups.length,total:r.total}]});
await probe('T11 Abbruch der Vorschau durch Tabwechsel respektieren',async()=>{
 const {app:a,w}=await makeWorld(),d=deferred();await go(a,2);w.custom.get_backups=()=>d.promise;await a.pressKey('bkRestoreAll');await go(a,4);d.resolve({backups:w.backups,total:w.backups.length});await a.flush(70);return [!btn(a,'confirmRestoreAll'),{modal:btn(a,'confirmRestoreAll')}]});
await probe('T12 Re-Region bei gleicher Region und anderer ID (Produktentscheidung)',async()=>{
 const d=base();d.games[1].db_region='EU';const {app:a}=await makeWorld({...d,savesBackedUp:true});await go(a,3);const card=a.byKey('reCard_PPSA01717');return [!!card&&!card.text.includes('Abweichend')&&/Title-ID/i.test(card.text),card?.text]});
await probe('T13 Aufwärts/Abwärts-Ziel in Re-Region bei Prüffehler',async()=>{
 const {app:a,w}=await makeWorld({savesBackedUp:true});w.custom.check_reregion=fail;await go(a,3);await a.flush(50);await a.pressKey('reCard_PPSA01717');const key=a.byKey('reBack').props.nextFocusDown;return [!key||btn(a,key),{key,exists:btn(a,key),retry:btn(a,'reRetry_0')}]});
await probe('T14 Bestätigung für Stopp verschwindet nach Ende des Löschens',async()=>{
 const d=deferred(),{app:a,w}=await makeWorld({backups:[base().backups[0]]});w.custom.delete_backup=()=>d.promise;await go(a,2);await a.pressKey('bkDeleteAll');await a.pressKey('confirmDeleteAll');await a.pressKey('batchCancel');d.resolve({deleted:true});await a.flush(60);return [!btn(a,'batchStopConfirm'),{modal:btn(a,'batchStopConfirm')}]});
await probe('T15 Falscher Erfolg bei deleted=false',async()=>{
 const {app:a,w}=await makeWorld({backups:[base().backups[0]]});w.custom.delete_backup=()=>({deleted:false});await go(a,2);await a.pressKey('bkDeleteAll');await a.pressKey('confirmDeleteAll');await a.flush(60);const t=a.last().text;return [!t.includes('Gelöscht: 1 von 1'),t.match(/Gelöscht: .{0,80}/g)]});
await probe('T16 450 Spiele, 150 Gruppen und letzte Detailseite',async()=>{
 const games=[];const [g,s]=base().games;for(let i=0;i<150;i++){const f={concept_id:1000+i,db_game_key:'k'+i};games.push({...g,...f,title_id:'INST'+i},{...s,...f,title_id:'SRC'+i},{...g,...f,title_id:'EMPTY'+i,installed:false,has_save:false})}
 const {app:a,w}=await makeWorld({games,savesBackedUp:true});await go(a,3);await a.flush(200);const n=a.buttons().filter(x=>x.props.focusKey?.startsWith('reCard_')).length;await a.pressKey('reCard_INST149');const detail=btn(a,'reBack');a.back();await a.settle();return [n===150&&detail&&btn(a,'reCard_INST149'),{n,detail,queries:calls(w,'check_reregion').length}]});
await probe('T17 Sicherungsdetails aus Spiele öffnen',async()=>{
 const {app:a}=await makeWorld();await openGame(a);await a.pressKey('bk_backup_000002');return [btn(a,'bkBack')&&btn(a,'bkVerify'),{detail:btn(a,'bkBack'),game:btn(a,'gameBack'),list:btn(a,'bk_backup_000002')}]});
await probe('T18 Verbindungs- und Bewegungsoptionen entfernt, lokale Einstellungen offline erreichbar',async()=>{
 const {app:a}=await makeWorld({setup:(_,w)=>{w.offline=true}});await go(a,5);return [!btn(a,'connDefault')&&!btn(a,'connAddr')&&!btn(a,'connToken')&&!btn(a,'rowReduceMotion')&&btn(a,'rowLanguage')&&btn(a,'rowPanelAbout'),{language:btn(a,'rowLanguage'),about:btn(a,'rowPanelAbout'),conn:btn(a,'connAddr'),motion:btn(a,'rowReduceMotion')}]});
await probe('T19 Bereits vorhandene externe Dateien sind kein Neufund',async()=>{
 const {app:a}=await makeWorld();await go(a,2);await a.pressKey('bkRestoreAll');await a.flush(40);return [!a.last().text.includes('Neu gefundene externe'),{imported:0,newLabel:a.last().text.includes('Neu gefundene externe')}]});
await probe('T20 Bei Restore-Plan ohne exakt zugehöriges Profil kein Auftrag',async()=>{
 const {app:a,w}=await makeWorld({backups:[base().backups[0]]});await go(a,2);await a.pressKey('bkRestoreAll');await a.flush(40);w.backups[0].user_id='u9';await a.pressKey('confirmRestoreAll');await a.flush(40);const r=calls(w,'restore_backup');return [!r.length,r]});
await probe('T21 Bei Verlust des letzten Profils Filter zurücknehmen',async()=>{
 const y=await makeWorld(),{app:a,w}=y;await openGame(a);await a.pressKey('gameProfile');const before=a.byKey('gameProfile').text;Object.assign(w.games[0],{users:[],has_save:false});await poll(y);const after=a.byKey('gameProfile').text;return [after==='Alle Profile',{before,after}]});
await probe('T22 Bei jedem Kurzabruf im Spieldetail die Liste unverändert lassen',async()=>{
 const y=await makeWorld(),{app:a,w}=y;await openGame(a);w.calls=[];for(let i=0;i<3;i++){await y.env.tick();await a.flush(20)}const n=calls(w,'get_backups').length;return [!n,{shortPolls:3,listCalls:n}]});
await probe('T23 Prüfergebnis nach Aktualisieren bei gleichen Spieldaten',async()=>{
 const {app:a,w}=await makeWorld({savesBackedUp:true});await go(a,3);await a.flush(35);const before=calls(w,'check_reregion').length;await a.pressKey('reRefresh');await a.flush(40);await a.pressKey('reCard_PPSA01717');return [!a.last().text.includes('Wird geprüft'),{before,after:calls(w,'check_reregion').length,waiting:a.last().text.includes('Wird geprüft')}]});
await probe('T24 Bei leerem Bestand und Offlinezustand handlungsfähig bleiben',async()=>{
 const {app:a}=await makeWorld({setup:(_,w)=>{w.offline=true}});await go(a,3);return [!a.last().text.includes('Spiele werden geladen'),{loading:a.last().text.includes('Spiele werden geladen'),retry:btn(a,'reLoadingRefresh')}]});
await probe('T25 Eindeutige Statusanzeige für fehlende Sicherungsdatei',async()=>{
 const b={...base().backups[0],payload_available:false};const {app:a}=await makeWorld({backups:[b]});await go(a,2);const card=a.byKey('bk_'+b.backup_id);const n=a.nodes.find(x=>x.text.includes('Datei fehlt')&&x.props.style?.color);return [n?.props.style?.color!=='#74ECDC',{text:card.text,color:n?.props.style?.color}]});
await probe('T26 Abschlussbericht nach unsicherem Löschversuch benennt den Eintrag',async()=>{
 const {app:a,w}=await makeWorld();w.custom.delete_backup=()=>{throw Object.assign(new Error('TIMEOUT'),{code:'TIMEOUT'})};await go(a,2);await a.pressKey('bkDeleteAll');await a.pressKey('confirmDeleteAll');await a.flush(50);await go(a,0);const t=a.last().text;return [t.includes('backup_000003'),{unclear:t.includes('unklar'),id:t.includes('backup_000003'),calls:calls(w,'delete_backup').length}]});
await probe('T27 Kein erneuter Start nach Konflikt mit laufendem Auftrag',async()=>{
 const {app:a,w}=await makeWorld();w.custom.create_backup=()=>{throw Object.assign(new Error('E011 already active'),{code:'E011'})};await go(a,1);await a.pressKey('backupAll');await a.pressKey('batchSelectAll');await a.flush(50);const n=calls(w,'create_backup').length;return [n===1,{requests:n}]});
await probe('T28 Restore-Vorschau behält gesicherte Version bei späterem Neuzugang',async()=>{
 const {app:a,w}=await makeWorld({backups:[base().backups[0]]});await go(a,2);await a.pressKey('bkRestoreAll');await a.flush(40);w.backups.unshift({...w.backups[0],backup_id:'backup_000099',created_at:'2026-02-02T03:04:05Z'});await a.pressKey('confirmRestoreAll');await a.flush(40);const r=calls(w,'restore_backup');return [r.length===1&&r[0].backup_id==='backup_000003',r]});
await probe('T29 Große Protokollserie verliert keine ungesehenen Zeilen ohne Hinweis',async()=>{
 const y=await makeWorld(),{app:a,w}=y;await go(a,4);for(let i=0;i<3;i++){w.logs=Array.from({length:30},(_,j)=>({...base().logs[0],id:'neu'+i+'_'+j,message:'Ereignis'+i+'_'+j}));await y.env.tick();await a.flush(20)}
 const label=a.byKey('logNew')?.text;return [/90/.test(label)||/verworfen|gekürzt|ausgelassen/i.test(a.last().text),{arrived:90,label}]});
await probe('T30 Laden einer leeren Bibliothek sperrt Sammelaktionen',async()=>{
 const {app:a}=await makeWorld({games:[],backups:[]});await go(a,1);const games=btn(a,'backupAll');await go(a,2);const restore=btn(a,'bkRestoreAll'),del=btn(a,'bkDeleteAll');return [!games&&!restore&&!del,{games,restore,del}]});
await probe('T31 Interne Konsole ist kein externes Ziel',async()=>{
 const d=base();Object.assign(d.config,{backup_destination:'internal',backup_destinations:['internal'],fallback_enabled:false});Object.assign(d.storage,{preferred_destination:'internal',active_destination:'internal',fallback_active:false,fallback_enabled:false});
 const {app:a}=await makeWorld(d);const row=a.last().lines.split('\n').find(x=>x.startsWith('Externe Kopie'));return [!!row&&!row.includes('Verfügbar · /data'),row]});
await probe('T32 Nur konfiguriertes Ersatzziel ist nicht aktiv',async()=>{
 const d=base();d.status.automation.fallback_destination='m2';Object.assign(d.storage,{active_destination:'usb',fallback_active:false});Object.assign(d.storage.destinations.usb,{available:true,writable:true,mount:'/mnt/usb0'});
 const {app:a}=await makeWorld(d);const row=a.last().lines.split('\n').find(x=>x.includes('Ersatzziel aktiv'));return [!row,{row:row||null}]});
await probe('T33 Keine erneute Bestätigung nach Abbruch eines Einzellöschdialogs',async()=>{
 const {app:a,w}=await makeWorld();await go(a,2);await a.pressKey('bk_backup_000003');await a.pressKey('bkDelete');a.back();await a.settle();return [!btn(a,'confirmOk')&&btn(a,'bkBack')&&!calls(w,'delete_backup').length,{back:btn(a,'bkBack'),calls:calls(w,'delete_backup').length}]});
await probe('T34 Mehrfachauswahl speichert ohne Doppelziel und hält den Fokus',async()=>{
 const y=await makeWorld(),a=y.app,w=y.w,f=[],d=deferred();y.env.sg.manager.focus=k=>{f.push(k);return true};await go(a,5);
 w.custom.set_config=async p=>{await d.promise;Object.assign(w.config,p.patch);return {config:JSON.parse(JSON.stringify(w.config)),warnings:[]}};
 y.env.sg.manager.focused={props:{focusKey:'dest_internal'}};a.byKey('dest_internal').props.onPress();await a.renderOnce();
 const n=calls(w,'set_config').length,p=calls(w,'set_config')[0]?.patch;d.resolve();await a.flush(50);await a.settle();
 return [n===1&&p?.backup_destinations?.join(',')==='usb,internal'&&p?.backup_destination==='usb'&&btn(a,'dest_internal')&&f.includes('dest_internal'),{requests:n,patch:p,focus:f}]});
await probe('T35 Erster Druck auf eine Ja/Nein-Zeile öffnet nur eine Auswahl',async()=>{
 const {app:a,w}=await makeWorld();await go(a,5);await a.pressKey('toggle_only_changed_saves');const n=calls(w,'set_config').length;return [!n,{requests:n}]});
await probe('T36 Erster Druck auf Benachrichtigungen ändert nichts',async()=>{
 const {app:a,w}=await makeWorld();await go(a,5);await a.pressKey('rowNotify');const n=calls(w,'set_config').length;return [!n,{requests:n}]});
await probe('T37 Referenzmenü schließt mit Kreis ohne Schreibzugriff',async()=>{
 const {app:a,w}=await makeWorld();await go(a,5);await a.pressKey('rowFallback');const open=btn(a,'opt_fallback_none');a.back();await a.settle();const n=calls(w,'set_config').length;return [open&&!btn(a,'opt_fallback_none')&&!n&&btn(a,'rowFallback'),{open,requests:n,closed:!btn(a,'opt_fallback_none')}]});
console.log({passed,failures,errors});process.exit(errors?2:failures?1:0);
})();



