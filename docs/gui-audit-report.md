# SaveGuard GUI 0.7.0 - Audit-Abschlussbericht

## Dritte GUI-Prüfung (final, SaveGuard-Audit-ef2b958c.zip)

Grundlage: `SaveGuard-Audit-ef2b958c.zip` (SHA-256 `41B3232CDCABD08A9D9AE40C2BD7AE1B4D5D9F7DA4E18DB3DFB40444370A50F7`, 30 Arbeitspunkte: 6 P0, 21 P1, 3 P2; 48 neue Sonderfälle). Ausgangsstand war `ef2b958c…`.

### Ergebnis
- **Finales Image:** `gui-fixes-v0.7.0/PS5_SaveGuard_GUI_v0.7.0_Motion.exfat`
  - SHA-256 `a2382f0ad502d6f2d01b72b14f0d14741d91119a3539d4eb7e02392cb87e0732`, CRC32 `27b29259`
  - 67.108.864 Byte; Slack A 69 Byte / C 36 Byte; eBoot `98c2ceadbcff8a43a59e6840a15e22eba4ac73e4f05c779fff70924b5a1c54b3`
- **Installer:** `installer/dist/saveguard_installer.elf`, 15.041.776 Byte, SHA-256 `91ae809134b950f4a0b62cba6c8c6a2a29f28527a080353fcdc2e75ed919805e` (enthält dasselbe Image).
- **Agent unverändert:** 5.082.056 Byte, SHA-256 `58b7602fbc93725adb469ed61f6a7fe47c8d025f57a59f9ef903f12c828e6fbd`.
- **Offline:** `tools/gui_audit_tests.cjs` 36/36 für A und C (verschärft, inkl. echter Re-Region-Funktionsprüfung und auflösungsunabhängiger 4K-Erkennung); `tools/Zusatztests.cjs` 37/37 A/C; `tools/Sonderfaelle.cjs` **48/48 A/C**; Negativkontrollen (defektes Raster, fehlende letzte Gruppe, verlorene Prüfantwort) schlagen gezielt fehl; Python-Suite **122 Tests, 121 OK, 1 skipped**; `verify_examples.py` OK.
- **PS5 / Remote Play:** Remote Play ist über die PS5Upload-Engine gepaart (Nutzer `disterstift`, `can_stream`/`can_wake`), ffmpeg 9.0.2 in der Engine installiert. Finales Image deployed und laufend (PID 457), `/data/PS5SaveGuard/install.json` verweist auf `a2382f0a…`. Der vollständige Funktionstest an der echten GUI ist in [gui-functional-test.md](gui-functional-test.md) dokumentiert: Übersicht, Spiele (Suche/Filter/Profile/Notiz/Backup/Ausschluss/Dialoge), Sicherungen (Suche/Filter/Schutz/Prüfung/Restore-Dialog/Externe Suche/Vorschauen), Re-Region (Prüfung/Varianten/Überschreiben/Rollback-Dialog), Protokoll, Einstellungen (Ziele/Ersatz/Automatik/Sprache/Verbindung/Datenbank/Updates/Über) sowie alle Fokuspfade. Zwölf erst dabei gefundene Fehler wurden behoben und erneut geprüft (Kopfzeilen-Layout, Ausschluss-Vergleich, Notizentwurf, Tab-/Detailfokus, Fokusverlust nach Aktionen, Filter-/Profilmenü-Fokus, Info-Panel-Erreichbarkeit, sicherer Seitenfokus in Vorschauen, Gamedb-„Aktualisieren“-Fokus, leere Fußzeile nach Abbruch, Spiele-Leerzustand bei Suche). Nachtest Runde 2: Seiten 1–9 beider Vorschauen, Verbindungsvalidierung, Ziel-Tauschdialog, Russisch-Umschaltung, 24 Tab-Wechsel und 20-faches Scrollen ohne Fehler; 3840×2160-Streamanfrage wurde auf 1080p begrenzt. Testbackup und alle Testartefakte restlos entfernt; Endstand 72 Sicherungen, 0 geschützt, Konfiguration identisch zur Baseline. Stream danach beendet.

### Funktionstest an der echten GUI (Remote Play)
- Kompletter Durchlauf auf der realen PS5 (FW 14.42, Remote Play 1920×1080) mit Controller und Systemtastatur; Details und Einzelresultate: [gui-functional-test.md](gui-functional-test.md).
- Gefundene und behobene Punkte: (1) Sicherungs-Kopfzeile stapelt Titel und Aktionen; (2) `excluded_games`-Bestätigung nutzt zusätzlich `sameJson`; (3) Notizentwurf wird nach bestätigter Sicherung geleert; (4) Tab-/Detailfokus (aktiver Nav-Tab, `gameBack`/`bkBack`); (5) Fokuswiederherstellung nach asynchronen Aktionen und „Meldung schließen“; (6) `nextFocusDown` für Filterpanel und Profilmenü; (7) Info-Panels fokussieren ihre erste Aktion, „Über SaveGuard“ hat „Schließen“; (8) Vorschau-Pagination setzt den Fokus nie auf die destruktive Aktion; (9) Gamedb-„Aktualisieren“ stellt den Fokus wieder her; (10) Dialog-Abbruch leert die Fußzeile; (11) Spiele-Leerzustand zeigt bei aktiver Suche „Keine Einträge.“; (12) Updater erhält `agent_sha256`/`agent_size` in `install.json`.
- Verifikation: Pausieren/Fortsetzen behält Fokus; „Integrität prüfen“ → Fokus zurück; „Meldung schließen“ → Fokus zurück; manuelle Update-Suche → Fokus zurück; Backup → Fokus zurück; Filter-/Profilmenü direkt per Down erreichbar; Über-Panel sichtbar und schließbar. Eigene Testbackups `backup_000210`–`backup_000214` über die GUI angelegt/geprüft und restlos gelöscht; Endstand 72 Sicherungen / 0 geschützt / Konfig-Baseline.
- Destruktiv-/Update-/FPS-Runde mit vorherigen Sicherungen: Vollsicherung 68/68 Titel (74 Profil-Backups), Restore-all 74/74 (Inhalte identisch), Delete-Save + Rollback, NFS-Port + GUI-Rollback (Inhalt identisch), Delete-all 222/222 (27,6 GB) + Wiederherstellung aus Sicherungskopie, Live-Update 0.7.0 -> 0.7.1 inkl. Fix der Manifestfeld-Erhaltung (`agent_sha256`/`agent_size`), echte 1080p-Bildratenmessung (Leerlauf 60,0 fps; 20×-Last Ø 59,2–59,3 fps, schlechtestes 2-s-Fenster 56,5 fps, max. Abstand 66,7 ms). Endstand 146 verifizierte Backups, `safety0`/`safety1` erhalten; Details [gui-destructive-test.md](gui-destructive-test.md).
- Offen: 4K-Gerätebild (Stream max. 1080p) und 4K-Bildratenmessung; die 1080p-Messung unter 20×-Last ist in [gui-destructive-test.md](gui-destructive-test.md) dokumentiert.

### Status der 30 Punkte
- **#01–#25:** implementiert und durch die 48 Sonderfälle (A/C) belegt: u. a. „Externe Sicherungen suchen“ in der Sicherungsliste (getrennt von Wiederherstellen), getrennte Anzeige letzte Sicherung / belegter externer Erfolg / Ziel, „Zielstatus unbekannt“ bei Speicherfehler, Ziel-Tausch mit Verfügbarkeitswarnung, Fokus nur bei Ebenenwechsel, gemeinsame Dialog-/Fokusregeln, gegenseitiger Ausschluss von Menü/Panel, lokale Optionen offline, Serverwert-Abgleich mit Fehler/Retry, reduzierte Bewegung ohne Fokusversatz, R2 nur in der Spieleliste, Notizentwürfe je Profil, Freigabe-/Stale-Prüfung für Löschen/Restore/Version, strukturierte Fehlerklassifikation (auch englisch), strengere Bestandsprüfung, betroffene IDs in Löschvorschau, korrekte Richtungsziele nach Listenfehler, begrenzte Re-Region-Prüfwarteschlange (3 parallel) mit Generationsschutz, stabile Protokoll-IDs und Fokus nach Übernahme, seitenweise Updatehinweise.
- **#26:** kompakte Suche/Filter für Sicherungen (Begriff, Geschützt/Probleme, Ziel, Sortierung Datum/Name, Trefferzahl, Zurücksetzen) und Spiele (Begriff, Sortierung Name), Zustand je Tab, globale Aktionen klar getrennt („Filter aktiv – Aktionen für alle.“).
- **#27:** 4K-/1080p-Rahmen und Kartenbreiten automatisiert geprüft; visuelle 1080p-Prüfung per Remote Play durchgeführt. **Offen:** 4K-Darstellung auf echtem 4K-Ausgabegerät (Remote Play lieferte 1920×1080).
- **#28:** Scrollen/Richtungswechsel per Remote Play 1080p stichprobenartig geprüft; **offen:** 20 Wiederholungen je Auflösung auf Hardware mit Bildratenmessung.
- **#29:** Testmodell bereinigt (Effekt-Cleanup je Slot, auflösungsunabhängige Prüfung), echte Re-Region-Funktionsprüfung im Lasttest, `Sonderfaelle.cjs`/`Zusatztests.cjs` aufgenommen, Negativkontrollen für kaputtes Raster, fehlende letzte Gruppe und verlorene Antwort.
- **#30:** Übersicht mit den drei Zeilen „Letzte geprüfte Kopie“, „Nächstes Ziel“, „Handlungsbedarf“, Unsicherheitsanzeige bei fehlenden Daten und direktem Sprung zu den Sicherungen, wenn kein externer Erfolg belegt ist.

Grundlage Runde 1: `SaveGuard-GUI-Audit.zip` (58 Befunde, P0/P1/P2). Umfang: alle Befunde beheben, **außer 21** (Re-Region-Filter bleibt bewusst "andere Title-ID", nicht "andere Region").
Grundlage Runde 2: `SaveGuard-GUI-Audit.zip` (82.904 Byte, SHA-256 `6b9811b94f8c7afa6ff62fd9ef7908b6060329d0420129522f956ddd52f22b4a`, 45 Arbeitspunkte / 37 Zusatztests).

## Ergebnis (final nach zweiter Audit-Runde)

- Reproduzierbarer Generator: `gui-fixes-v0.7.0/build_gui_fix7.py` (Basis `build_gui_fix6.py`, danach Audit-Patch und Minifizierung mit esbuild `--minify --charset=utf8`).
- Offline-Tests: `node tools/gui_audit_tests.cjs <pre.js>` - **36 Testgruppen, 0 Fehler** für A (1080p) und C (4K).
- Zweite Audit-Runde: `node tools/Zusatztests.cjs <pre.js> tools` - **37/37 bestanden** für A und C (alle 37 Zusatzproben T01-T37); Negativkontrolle (absichtlich defekte Grid-Kopie) lässt T16 gezielt fehlschlagen.
- Python-Tests: `python -m unittest discover -s tests -t .` - **120 Tests, 119 OK, 1 skipped**; `python tools/verify_examples.py` - OK.
- Finales Image: `gui-fixes-v0.7.0/PS5_SaveGuard_GUI_v0.7.0_Motion.exfat`
  - SHA-256 `ef2b958c335a9b41d8c22be1095a50bf73809e8bff7f719eeaf97753ee6bbf91`, CRC32 `1094c985`
  - 67.108.864 Byte; Slack A 3.453 Byte / C 3.420 Byte; eBoot `6b56476fd59f84b1e2ef141a877dedad5ab2fcb801fb55cb3f14f9c6663138bc` (41.186.313 Byte)
- Installer: `installer/dist/saveguard_installer.elf`, 15.041.776 Byte, SHA-256 `2160bd3e3259467de28e9f5b743baefc8f68ddec51a4de359065269d00763646` (enthält dasselbe finale Image).
- Agent unverändert: 5.082.056 Byte, SHA-256 `58b7602fbc93725adb469ed61f6a7fe47c8d025f57a59f9ef903f12c828e6fbd` (`get_native_reregion_progress`, `delete_save_data`, `rollback_deleted_save`).
- Konsolen-Selbsttest (injizierte Testkopie, echte Daten; finales Image danach sauber installiert, PID 380, Agent-PID 176): `ready` 103 Spiele / 72 Sicherungen, Konfiguration/Speicher/letztes Backup geladen; alle 6 Tabs in 0,6-1,2 s; Spieledetail, Sicherungsdetail + Zurückfokus `bk_backup_000209`, Löschdialog `deleteAllCancel`; Re-Region 7 Gruppen / 8 Prüfungen, Portierungsmodal `phase=target`, Ziel `PPSA01552`, 1 Variante, Zurückfokus `reCard_PPSA01552`; Einstellungen: Menüs `rowLanguage`, `rowDest`, `rowFallback`, `toggle_enabled`, Fokus `opt_lang_auto`, `opt_dest_m2`, `opt_fallback_usb`, `opt_toggle_enabled_true`, Rückkehr `toggle_enabled`; eigener Wert `num_rowMinPlaytime_save` -> `rowMinPlaytime`; Gamedb-Panel `rowMinPlaytime`; Log 1.147 Byte. `/data/PS5SaveGuard/install.json` auf finales Image aktualisiert.
- Offen auf Gerät (kein Remote Play/Controller): physische TV-/Augenprüfung 1080p/4K, reales Scroll-/Animationstempo (#41 Belastungstest), Live-Update-Installationspfad (nur gemockt), destruktive Aktionen (nur gemockt; Backend-Pfade früher live getestet).

## Zweite Audit-Runde (45 Arbeitspunkte, 37 Zusatztests)

- **Einstellungen (Pflichtpaket):** Zeilen öffnen ein einheitliches Optionsmenü; `X` auf neuem Wert speichert genau einmal, `X` auf aktuellem Wert schließt ohne Schreiben, `Kreis` schließt nur das Menü; Fokus bleibt bei der Zeile, Inline-Status `Speichert …` / `Gespeichert` / `Nicht gespeichert` mit `Erneut versuchen`; ein Fokus-Koordinator mit Generation/Stale-Schutz; feste IDs (`rowDest`, `rowFallback`, `rowNotify`, `rowMinPlaytime`, `rowMaxVersions`, `toggle_*`, `rowLanguage`, `rowReduceMotion`, `rowPanel*`). Listen springen bei Auswahl nicht nach oben (Scroll-Key ohne Menüzustand).
- **Struktur:** Sektionen Automatik / Speicher / Aufbewahrung / Bedienung und Sprache / Verbindung / Datenbank, Updates und Über; einklappbare Panels (`rowPanelGamedb`, `rowPanelUpdates`, `rowPanelAbout`); Verbindungsdaten offline änderbar (`connDefault`, `connAddr`, `connToken`); Ziel-Tausch mit Bestätigung (`swap_targets`); `Weniger Bewegung` lokal persistiert (`saveguard-motion.json`, Seitenbewegung dann 0 ms/Versatz 0, Seitenübergang 160 ms nur bei echtem Tabwechsel).
- **Daten/Fehler:** `fetchAllBackups` erkennt doppelte/fehlende IDs, leere Seiten und Gesamtwechsel (`incomplete`, ein Retry); Quellfehler bleiben bis zum erfolgreichen Neuladen sichtbar; Backup-Liste zeigt Laden/Fehler/veraltet/unvollständig mit Retry und sperrt Sammelaktionen; kurze Polls im Spieldetail laden die Liste nicht neu.
- **Sicherheit/Status:** Übersicht bewertet Automatik nur mit tatsächlich nutzbarem `active_destination` (kein "Aktiv" ohne Medium, kein internes/lokales Ziel als "Externe Kopie", Ersatzziel nur wenn wirklich aktiv); letztes Backup mit Datum+Uhrzeit+Ziel; interne Konsole klar getrennt; Backup-/Re-Region-Karten mit eindeutiger Priorität und `+N weitere`.
- **Spiele/Sicherungen:** Fehler-/Lade-/Offline-Zustände mit Retry; Profil-Auswahlmenü mit Häkchen und Rückfall auf `Alle Profile` bei Profilverlust; Sicherungsdetail aus Spiele öffnen; Stale-Guards für Restore/Löschen/Lösch-Spielstand; Löschvorschau mit frischer Vorprüfung (geschützte/entfernte/geänderte IDs überspringen), `deleted===true`-Vertrag, Bericht mit IDs; Stapel pausiert bei E011/Timeout/unklarem Status ohne automatische Wiederholung; Fortschritt „x von y abgeschlossen“, Item-% nur gemessen, kein vorzeitiges 100 %.
- **Restore:** Vorschau an Tab/Sitzung gebunden und abbrechbar; Import nutzt `imported`/`backup_ids` (vorhandene Dateien kein Neufund); vollständige Identität (ID, Titel, Profil, Datum, Größe, Prüfsumme) wird vor Ausführung erneut geprüft; Plan-IDs bleiben trotz späterer Neuzugänge erhalten; unvollständige Liste blockiert; Bericht normalisiert.
- **Bestätigungen/Fokus:** Seitenweise Listen (Restore-Plan, geschützte IDs, Update-Text, Berichte), `X Auswählen · O Zurück` in Dialogen, `O`-Hilfe nur mit gültigen Tasten, Fokusrückkehr zum Auslöser, Zurück über aktuelle ID/Reihenfolge; Re-Region-Aktualisierung prüft auch bei gleichen Spieldaten neu (`reRefreshTick`, `reStale`), Fehler-Retry-Ziel nur wenn vorhanden; Protokoll kürzt ältere ungelesene Ereignisse mit Hinweis und stabilem UID; Details fokussierbar.
- **4K/Renderer:** Alle Maße in `new_app.js` nutzen `~n~`-Skalierung; Root A 1920×1080 / C 3840×2160, Ränder 60/120, Sicherungskarten 584/1168 (3 Karten passen in beide Raster); VirtualList-Skalierung unverändert; Renderer werden bei Kontextänderung (Sprache, Sperre, online, laufende Spiele, Verbindung, Listenfehler …) neu aufgebaut und lesen Aktionen über `liveRef`.
- **Tests/Übersetzungen:** Alte 36 Gruppen auf neuen Einstellungsvertrag aktualisiert und verschärft (Menüzyklus, genau ein Schreibzugriff, Fokus, Retry, Tauschdialog, 4K-Maße); `tools/Zusatztests.cjs` aufgenommen; Negativkontrolle für defektes Raster; alle neuen Texte in 9 Sprachen (Platzhalter geprüft).

## Befunde 01–58 (Kurzstatus)

| ID | Prio | Status | Umsetzung / Nachweis |
|---|---|---|---|
| 01 | P1 | behoben | Verbindungszustand (`connecting/connected/offline`), Last-OK-Zeit, Lade-Platzhalter statt 0/Keine; Test 01/42 |
| 02 | P0 | behoben | Speicherziel, aktives Ziel, externe Kopie, lokales Repository und letzter Spiegel getrennt; kein lokaler Pfad als externer Ersatz; Test 02 |
| 03 | P1 | behoben | „Letztes Backup“ nutzt Datum + Ziel desselben Backup-Datensatzes; Test 03 |
| 04 | P1 | behoben | Betriebsbereitschaft getrennt (Aktiv/Pausiert/Deaktiviert/Ziel fehlt/Kein Auslöser/Nur lokale Kopie/Ohne Mindestspielzeit), Auslöser genannt; Test 04 |
| 05 | P2 | behoben | Karten sagen Status nur einmal, Belegt/Frei beschriftet, Primär-/Ersatzziel als Text, Karten fokussierbar, unterer Rand; Test 05 |
| 06 | P1 | behoben | Benannte Einheiten („Titel mit Spielstand“), Tab- und Aktionszähler aus demselben Plan (laufende Spiele ausgeschlossen); Test 06/08 |
| 07 | P1 | behoben | Spieldetails bleiben im Spiele-Kontext, Zurück stellt Untertab/Profil wieder her, „Alle Sicherungen“ ist bewusster Wechsel; L1/R1 relativ zum sichtbaren Tab; Test 07 |
| 08 | P1 | behoben | „Alle sichern“ deaktiviert mit Grund (offline/beschäftigt/0 geeignete/Update läuft), keine leere Zweitauswahl; Test 06/08 |
| 09 | P1 | behoben | Details stammen aus der aktuellen Liste (stabile ID), entferntes Spiel/Profil mit Meldung, Profilprüfung vor Löschbestätigung; Test 09/10 |
| 10 | P0 | behoben | Getrennter Gefahrenbereich, Profilauswahl-Dialog (einzeln oder ausdrücklich „Alle Profile“), vollständige Angaben, Abbrechen vorfokussiert; Test 10 |
| 11 | P0 | behoben | Ergebnis je Profil mit Snapshot/Fehler, Mischbericht bleibt bis Schließen, Timeout = Ergebnis unbekannt + keine automatische Wiederholung; Test 10/11 |
| 12 | P1 | behoben | Notiz und Einstellungsmenü getrennt (`settingsMenu`), „dest“/„fallback“ sind normale Notizen; Test 12 |
| 13 | P0 | behoben | `fetchAllBackups` liest alle Seiten (limit/offset), 0/1/999/1000/1001/2005 getestet; Löschplan mit vollständiger ID-Liste; Test 13 |
| 14 | P0 | behoben | Löschvorschau hält erlaubte IDs fest, geschützte separat übersprungen, nachträglich hinzugekommene Sicherungen werden nie aufgenommen; geschätzte Freigabe + Warnungen getrennt; Test 13/14 |
| 15 | P0 | behoben | Restore-Vorschau plant vorab (Import, neueste geprüfte je Titel/Profil, laufend/fehlend getrennt),bestätigt exakt diese IDs, Revalidierung vor Ausführung; Kreis löst nichts aus; Test 15 |
| 16 | P1 | behoben | Aktionen erst bei `viewReady`; während Laden DimButton + Grund; Test 16 |
| 17 | P1 | behoben | Feste Statuszeile für Integrität/Schutz/Datei fehlt/Spiel läuft, Name begrenzt, Details vollständig; loses Leerzeichen entfernt; Test 17 |
| 18 | P1 | behoben | Stapelbericht je Eintrag (erfolgreich/übersprungen/fehlgeschlagen/unklar/ausstehend) mit Ursache, laufende Spiele als übersprungen, Pause bei unklarem Status; Test 18 |
| 19 | P1 | behoben | Gesamtfortschritt monoton aus abgeschlossenen + aktuellem Anteil, getrennte Anzeige Gesamt/Aktuell, „Nach diesem Spiel/Eintrag stoppen“; Test 19 |
| 20 | P1 | behoben | Vollständiger blätterbarer Bericht (8 Zeilen/Seite), Warnungen separat, global nach Tabwechsel erreichbar, „Alle gelöscht“ nur nach Abgleich; Test 20 |
| 21 | P1 | **bewusst nicht geändert** | Nutzerentscheidung: Filter bleibt „andere Title-ID“; keine Regionsprüfung |
| 22 | P0 | behoben | Root-FocusScope reicht `onBack` an Root-Scope weiter, Fokusmanager-Back ohne Fokus; Lade-/Leer-/Fehlerstände haben bedienbare Ziele; Test 22 |
| 23 | P1 | behoben | Keine Fokus-Overrides auf nicht registrierte Ziele; DimButton ohne Key; Test 23 |
| 24 | P1 | behoben | Re-Region-Liste mit VirtualList, Rückkehr stellt Karte per Index/Fallback wieder her, ungültige Auswahl wird gelöscht; Test 25 + Konsolen-Selbsttest (Fokus `reCard_PPSA01552`) |
| 25 | P1 | behoben | Prüfungen parallel je Zeile, sofortige Einzel-Updates, Fehler mit „Erneut versuchen“, Epoch-/Sitzungsschutz gegen alte Antworten, Dedupe; Test 25 |
| 26 | P1 | behoben | Portierung als Job mit eigener ID, Auswahl während Lauf gesperrt, „Im Hintergrund weiter“ + Banner, Ergebnis nur zur Job-ID, unbekannter Status blockiert Wiederholung; Test 26 |
| 27 | P1 | behoben | Titel flexibel auf 2 Zeilen + vollständig im Inhalt, Zurück fest, Zielregion nur einmal, Karten kompakt; Test 25/27 |
| 28 | P1 | behoben | Gruppen-Cache nach Spieldatenreferenz, Index-Maps in `buildReRegionGroups`, VirtualList im Re-Region-Raster; Benchmark + Test 28 |
| 29 | P1 | behoben | Kein synchrones Diagnose-Log mehr beim Navigieren; Fehlergrenze für Re-Region + Tab-Fehlerbereich mit Zurück; Test 28/29 |
| 30 | P1 | behoben | Fokussierbare Protokollzeilen, Detailansicht, Zurück, „Letzte N Ereignisse“ + Ladehinweis; Test 30 |
| 31 | P1 | behoben | Erneutes Anwählen leert nicht, get_logs-Fehler nur im Tab + letzte Liste bleibt, Dienststatus unabhängig, neue Ereignisse gepuffert; Test 30/31 |
| 32 | P1 | behoben | Schweregrad/Titel/Kurzmeldung, Details separat, boolesche Werte als Ja/Nein, Token geschwärzt, keine undefined-Werte; Test 30/32 |
| 33 | P0 | behoben | Verbindungswechsel setzt alle konsolenbezogenen Zustände zurück, Epoch-Schutz für späte Antworten, lokale App-Updates gekennzeichnet; Test 33 |
| 34 | P1 | behoben | Platzhalter mit Initialen + Plattform (auch bei Token), Reset bei Verbindung/URL/Token; Test 34 |
| 35 | P1 | behoben | Ein gemeinsames Einstellungsmenü, Fokus auf aktuellem Wert, Zurück schließt nur dieses Menü; Test 35 |
| 36 | P1 | behoben | Grenztasten deaktiviert, gleiche Ziele blockiert, nicht verfügbares Ziel mit Warnung vor Speichern, Benachrichtigung als gespeicherte Präferenz gekennzeichnet; Test 35/36 |
| 37 | P1 | behoben | Speichern sichtbar gesperrt, Fehler/Rückkehr zum gültigen Wert sichtbar, keine stillen Änderungen; Test 37 |
| 38 | P1 | behoben | Getrennte Meldungen (neu geladen / Cover-Cache mit Dateizahl), Info-Button während Laden/Aktion deaktiviert, alte Agenten erklärt, Request-ID gegen späte Antworten; Test 38 |
| 39 | P1 | behoben | Modale mit fester Überschrift, scrollbarem Inhalt, fester Aktionsleiste; Release-Text als Absätze, Vorschau an Wortgrenze, vollständige Details separat; Test 39/41 |
| 40 | P1 | behoben | Update-Status Teil der globalen Sperre, konkurrierende Aktionen gesperrt, Fortschritt/Warnung außerhalb Einstellungen sichtbar; Code + Test 39/41 |
| 41 | P1 | behoben | Updateangebot versioniert vorgemerkt, erst nach sichtbarem Dialog verbraucht, nie über anderem Dialog, gleiche Version nicht erneut; Test 41 |
| 42 | P1 | behoben | App-Version und Installationsstand getrennt; Schreibfehler → dauerhafter Hinweis + `install_state_error.txt`, keine automatische Neuinstallation; Test 42 |
| 43 | P0 | behoben | Modal eigener FocusScope mit `trap`, Hintergrund nicht gerendert, alte Fehlermeldung erst nach Dialog, Abbrechen vorfokussiert, kein 120-ms-Fokus-Timer; Test 22/43 |
| 44 | P1 | behoben | Kein Timer-Fokusklau mehr; `batchCancel` nur wenn vorhanden; Stopptaste im Footer/Statusbereich; Test 22/19 |
| 45 | P1 | behoben | Backup-Karten verweisen nur auf existierende Kopfaktionen, virtuelles Raster, Zurück setzt Karte per ID/Index; Test 23 + Konsolen-Selbsttest `bk_backup_000209` |
| 46 | P1 | behoben | Einmalige Fokus-Anforderung nach Layout, `VirtualList` bricht Pending ab, wenn der Nutzer selbst navigiert; Test 23 + Quellprüfung |
| 47 | P1 | behoben | Scrollschlüssel enthält Backup-ID/Spiel/Profil/Detailzustand; Detail startet oben, Zurück fokussiert Ursprungskarte; Test 17 + Konsolen-Selbsttest |
| 48 | P1 | behoben | L1/R1-Rundlauf bleibt; Wrap nur vertikal in Einstellungen, horizontal begrenzt, Sprung ans Ende sofort; Test 22/48 (Quellprüfung) |
| 49 | P1 | behoben | Größere virtuelle Zeilenhöhe (146 logisch), Textbereich schrumpfbar, Metadaten gebündelt, kein zweiter Skalierungsfaktor; Test 05/17/Stilprüfung |
| 50 | P1 | behoben | Stabile Renderer (`useRef`), gleiche Array-Referenzen bei unveränderten Daten, VirtualList-Memo, Listenabruf nicht bei jedem Poll, Ansichtswechsel ohne Vollabruf; Test 50 + Benchmark |
| 51 | P1 | behoben | `Tx` trennt Größe und Farbrolle: Grau/Fehler/Warnung/Akzent; Test 51 |
| 52 | P1 | behoben | Aktiver Tab mit Unterstreichung, Fokus mit weißem Ring, gewähltes Ziel mit Häkchen, Gefahrenaktion mit klarem Verb; Test 51/52 |
| 53 | P2 | behoben | Tabs/Untertabs zweizeilig, flexible Breiten, L1/R1 reserviert, Aktionsgruppen umbrechend, keine Auslassung bei Sicherheitslabels; Test 51/53 |
| 54 | P2 | behoben | Ein Seitenübergangsmuster, Karten ohne Wiedereintrittsanimation, einheitliches Fokus-/Pressverhalten; Test 51/54 |
| 55 | P2 | behoben | Siehe 28/50; keine Änderung der Scrollphysik, Pending-Fokus-Schutz; Benchmark + offene Hardware-Messung dokumentiert |
| 56 | P1 | behoben | Alle direkten und dynamischen UI-Schlüssel in 9 Zielsprachen + Deutsch, Platzhalterprüfung, alle 10 Sprachen durch alle Tabs gerendert; Test 51/56 |
| 57 | P2 | behoben | `fmtDateT` (DE/EN-Reihenfolge, UTC, Fallbacks), `fmtBytes` (0 B, lokales Dezimaltrennzeichen), Prozent ganzzahlig, Fußzeile ohne 200-Zeichen-Schnitt, Tastenhilfe je Zustand; Test 39/57 |
| 58 | P2 | behoben | GitHub-Kennung `@Maleficent-Fee-6131`, GUI-/Agent-Version getrennt im Info-Bereich; Test 51/58 |

## Tests

### Offline (Mock, keine echte Konsole/Dateisystemaktion)

- `node tools/gui_audit_tests.cjs %TEMP%\opencode\review_v030\v070_gdb_A.pre.js` → **36 passed, 0 failed**
- `node tools/gui_audit_tests.cjs %TEMP%\opencode\review_v030\v070_gdb_C.pre.js` → **36 passed, 0 failed**
- Abgedeckt: 01–20, 22–58 (21 ausgenommen), inkl. aller P0-Fälle: 02, 10, 11, 13, 14, 15, 22, 33, 43.
- Beide Bundles: `node --check` nach esbuild-Minifizierung; keine `toISOString`-Nutzung; 10-Sprachen-Renderlauf ohne fehlende Übersetzungsschlüssel.
- Benchmarks (PC, Node 26): `buildReRegionGroups` mit 1.000 Spielen ~3–5 ms; Render-/Ladepfad mit 450 synthetischen Spielen ~16–27 ms.

### Konsolen-Selbsttest (echte PS5, echte Daten, kein Speichern/Löschen/Schreiben)

Testvariante mit injiziertem Selbsttest (nicht das finale Image) wurde auf der PS5 gestartet und schrieb ein Protokoll nach
`/data/PS5SaveGuard/update/gui_selftest.log` (real: 103 Spiele, 72 Backups, 30 Protokolleinträge, 7 Re-Region-Gruppen, 8 Prüfungen):

- Verbindung: `online=true`, `config=true`, `storage=true`, `games=103`, Backups `72`, Logs `30`.
- Alle 6 Tabs geladen; Sicherungen-Liste `viewReady=true` (72), Re-Region `groups=7`, `checks=8`, Protokoll `logsLoaded=true` (30).
- Spieldetail geöffnet; Lösch-Profil-Dialog geöffnet mit Fokus `confirmCancel`, mit Kreis geschlossen (kein Löschaufruf).
- Backup-Detail geöffnet/geschlossen; Fokus kehrt zurück auf `bk_backup_000209`; Löschdialog-Fokus `deleteAllCancel`.
- Re-Region-Detail geöffnet; Portierungsdialog geladen mit `platform=PS5`, `phase=target`, `target=PPSA01552`, `variants=1`; zurück mit Fokus `reCard_PPSA01552`.
- Protokolldetail geöffnet/geschlossen; Einstellungsmenüs: Sprache → Fokus `opt_lang_auto`, Ziel → `opt_dest_m2`, Schließen → `rowDest`.
- Keine synchronen Diagnose-Schreibzugriffe (`gui_reregion_debug.log` unverändert; Selbsttestprotokoll wächst im finalen Image nicht mehr).
- Finales Image anschließend installiert und gestartet (Prozess `eboot.bin` PPSA99187 läuft, `install.json` zeigt finale SHA-256).

### Offene Punkte / ehrliche Grenzen

- Physische Sichtprüfung am Fernseher (1080p/4K, sehr lange Titel in allen Sprachen, Scroll-/Animationseindruck, Controller-Gefühl) konnte nicht per Fernsteuerung durchgeführt werden (kein Remote-Play-Pairing); die Konsolenprüfung erfolgte über den injizierten Selbsttest mit echten Daten und Fokusprotokoll. Bitte am Gerät sichten.
- Update-Download/-Installation wurde nicht live ausgeführt (Audit-Vorgabe: kein Live-Updateversuch); Updateangebot, Dialog, Release-Darstellung und Boot-Installationsstatus sind mit Mocks getestet.
- Schreibende Aktionen (Sicherung löschen, Restore, Spielstand löschen, Portierung) wurden in diesem Audit nur mit Mocks getestet; die Backend-Pfade `delete_save_data`/`rollback_deleted_save`/Portierung waren bereits zuvor live getestet. Keine echten Saves/Backups wurden für dieses Audit gelöscht oder überschrieben.
- Befund 21 bleibt auf ausdrücklichen Wunsch unverändert (Filter „andere Title-ID“).
