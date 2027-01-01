# SaveGuard GUI 0.7.0 – Funktionstest an der echten GUI (Remote Play)

Stand: 31.12.2026. Getestet wurde das finale Image `gui-fixes-v0.7.0/PS5_SaveGuard_GUI_v0.7.0_Motion.exfat`
(SHA-256 `a2382f0ad502d6f2d01b72b14f0d14741d91119a3539d4eb7e02392cb87e0732`, CRC32 `27b29259`,
Slack A 69 / C 36 Byte im nachfolgenden Update-Fix) auf der realen PS5 (FW 14.42, Nutzer `disterstift`) über Remote Play
(1920×1080, ffmpeg 9.0.2, PS5Upload-Engine). Jede Aktion wurde per Controller (`rp_sequence`,
`rp_input`, `rp_keyboard`) ausgeführt und mit den von Remote Play gelieferten Bildschirmfotos
geprüft. Schreibende Tests wurden ausschließlich mit eigenem Testmaterial durchgeführt.

## Ergebnis

- **Alle real getesteten Funktionen bestanden** nach Behebung der unten aufgeführten, erst im
  echten GUI-Durchlauf gefundenen Fehler.
- **Ausgangslage wiederhergestellt:** 72 Sicherungen, 0 geschützte Sicherungen, 105 Spiele,
  Einstellungen identisch zum Baseline-JSON (`config diffs []`), Dienst aktiv (`paused False`).
  Das eigene Test-Backup (`backup_000214`, ASTRO BOT, Notiz `ClearTest2`, zuvor `backup_000210`
  mit `GUI-Testnotiz`) und alle dabei entstandenen Zwischenstände wurden restlos über die GUI
  entfernt. Keine echte Spielstandsicherung und kein fremdes Backup wurde verändert oder gelöscht.
- **Nicht ausgeführt (bewusst):** „Alle wiederherstellen“, „Alle Sicherungen löschen“,
  „Spielstand löschen“, „Portieren“, „Portierung zurückrollen“, Live-Update-Installation.
  Diese Funktionen wurden nur bis zur Vorschau/ Bestätigungsdialog geprüft und abgebrochen.
- **Weiter offen:** visuelle 4K-Geräteprüfung (Remote Play lieferte 1080p) und 20×-Stresstest mit
  Bildratenmessung; siehe `KNOWN_ISSUES.md`.

## Im echten GUI-Test gefundene und behobene Fehler

| # | Befund | Korrektur | Verifikation |
|---|---|---|---|
| 1 | Kopfzeile „Alle Sicherungen“ brach den Titel durch die daneben liegenden Aktionsbuttons um. | Kopfzeile als Spalte: Titel/Untertitel oben, Aktionszeile darunter. | Screenshot Sicherungen (final): Titel einzeilig, Aktionen darunter. |
| 2 | „Von Automatik ausschließen“ zeigte trotz erfolgreicher Speicherung einen Fehler (Array-Vergleich `===` auf `excluded_games`). | Bestätigungsvergleich nutzt zusätzlich `sameJson(...)`. | Ausschließen → „Gespeichert“ und „Von der Automatik ausgeschlossen“; Erlauben → zurück auf Baseline; Backend `excluded_games: []`. |
| 3 | Notizentwurf blieb nach erfolgreich abgeschlossener Sicherung erhalten (Audit #12). | Entwurf wird nur nach `completed` einer Sicherung für das betroffene Spiel/Profil geleert; bei Fehlern bleibt er erhalten. | `ClearTest2` eingegeben, „Jetzt sichern“ → „Vorgang abgeschlossen“, Button wieder „Notiz hinzufügen“, Notizzeile weg. |
| 4 | Falscher Fokus nach Tab-/Detailwechsel: R1/L1 ließ den Rahmen auf dem alten/ersten Tab; Öffnen von Spiel- oder Sicherungsdetail fokussierte nicht „Zurück“. | `navigate(index)` fokussiert den aktiven Nav-Tab (Tab 1 weiterhin die gemerkte Spielkarte); `openGame` → `gameBack`, `openBackup` → `bkBack`; `bkBack2`/`gameBack` bleiben erreichbar. | Nav-Rahmen deckt sich mit aktivem Tab; Spiel-/Backup-Detail startet auf „Zurück“; Zurück führt zur Karte/zum Spiel. |
| 5 | Fokusverlust nach asynchronen Aktionen (Pausieren/Fortsetzen, Prüfen, Schützen, Backup, Update-Suche, externe Suche, DB-Aktionen, Konfig-Schalter): Rahmen sprang auf einen Nav-Tab oder eine benachbarte Zeile. | Auslöser-Fokuskey wird gesichert und nach Abschluss/Fehler wiederhergestellt, solange dieselbe Ansicht aktiv ist; „Meldung schließen“ setzt den Fokus auf die Auslöseraktion zurück. | Auf Gerät geprüft: Pausieren → Fokus bleibt „Fortsetzen“; Fortsetzen → Fokus bleibt „Pausieren“; Integrität prüfen → Fokus zurück auf „Integrität prüfen“; Meldung schließen → Fokus zurück; Update-Suche → Fokus zurück auf „Nach Updates suchen“; Backup → Fokus zurück auf „Jetzt sichern“. |
| 6 | Filterpanel und Profilmenü waren per D-Pad nicht direkt erreichbar: „Suchen und filtern“ sprang nach unten auf den Subtab, das Profilmenü hinter „Alle Sicherungen“. | `nextFocusDown` für Spiele-/Sicherungsfilter auf das Suchfeld und für das Profilmenü auf die erste Option, nur solange das Panel offen ist. | Spiele- und Sicherungsfilter: Cross öffnet, Down fokussiert sofort „Suchbegriff“; Profilmenü: Cross öffnet, Down fokussiert „Alle Profile“. |
| 7 | Info-Panels öffneten unterhalb des sichtbaren Bereichs; das Über-Panel hatte kein fokussierbares Element, sodass sein Inhalt mit Controller nicht erreichbar war. | Öffnen setzt den Fokus auf die erste Panel-Aktion (`gdbRefresh`, `updCheck`, `aboutClose`); „Über SaveGuard“ hat nun oben „Schließen“. | Updates-Panel öffnet sichtbar mit Fokus „Nach Updates suchen“; Gamedb-Panel mit Fokus „Aktualisieren“; Über-Panel mit Fokus „Schließen“ und sichtbarem Inhalt. |

| 8 | Auf der letzten Seite der Restore-/Delete-Vorschau fiel der Fokus auf die destruktive Aktion („Alle wiederherstellen“ bzw. „Alle Sicherungen endgültig löschen“), sobald „Nächste Seite“ deaktiviert wurde. | Seitennavigation setzt den Fokus sicher: vorwärts bleibt er auf „Nächste Seite“, auf der letzten Seite auf „Vorherige Seite“, zurück auf Seite 1 auf „Nächste Seite“. | 9 Seiten in Restore- und Delete-Vorschau durchgeblättert; Seite 2 (Einträge 9–16) und Seite 9 (Einträge 65–71 bzw. letzte Seite) geprüft; Fokus auf Seite 9 lag auf „Vorherige Seite“, nicht auf der destruktiven Aktion. |
| 9 | „Aktualisieren“ im Spiele-Datenbank-Panel verlor den Fokus an die Zeile „Spiele-Datenbank“. | Panel-Aktualisierung setzt den Fokus auf den Auslöser zurück; `gdb.infoLoading` ist in der Fokus-Wiederherstellung berücksichtigt. | „Aktualisieren“ → Fokus bleibt auf „Aktualisieren“; „Datenbank neu laden“ und „Cover-Cache leeren“ behalten ihren Fokus ebenfalls. |
| 10 | Nach Abbruch einer Vorschau blieb die Fußzeile „Vorschau bereit: 71 Sicherungen werden wiederhergestellt.“ stehen – sogar im Delete-Dialog und in den Einstellungen. | Abbrechen von Bestätigungsdialogen leert die Statuszeile. | Nach Circle im Restore- und Delete-Dialog ist die Fußzeile leer; kein irreführender Vorschau-Hinweis mehr. |
| 11 | Bei aktiver Suche ohne Treffer behauptete der Spiele-Leerzustand „Keine nicht installierten Spiele mit Spielstand.“, obwohl 51 Spiele vorhanden waren. | Bei gesetztem Suchbegriff erscheint „Keine Einträge.“. | Suchfall `GTA` auf nicht installiert ergab 0 von 51; Meldung im finalen Build korrigiert, Offline-Suiten grün. |

Zusätzlich wurde ein langer Bestätigungstext (Ziel-Tausch) in den neun Übersetzungen gekürzt,
damit die Korrekturen in das 512-KB-Bundle passen; alle Platzhalter und Aussagen bleiben erhalten.

## Geprüfte Funktionen je Bereich

### Übersicht
- Statuskarte mit drei Zeilen: „Letzte geprüfte Kopie“, „Nächstes Ziel“, „Handlungsbedarf“;
  Werte 31.12.2026 20:12 UTC · M.2 SSD · Geprüft, Mindestspielzeit/Auslöser korrekt.
- „Speicherziel prüfen“ springt in die Einstellungen zur Zeile „Speicherziel“.
- „Aktualisieren“ lädt neu, Fokus bleibt auf dem Button.
- Karten „Sicherungen“ (73, 73 geprüft), „Gesicherte Spiele“ (59, 8,9 GB belegt),
  „Letztes Backup“ (31.12.2026, 20:12 UTC, M.2 SSD).
- Speicherkarten: M.2 SSD „Verbunden · Primärziel“ mit Belegt/Frei; USB „Nicht angeschlossen“;
  Interner Speicher „Verbunden“ mit Belegt/Frei. Klick auf M.2 SSD öffnet Einstellungen bei „Speicherziel“.
- „Pausieren“ → Status „Pausiert“, Button „Fortsetzen“, zusätzlicher Button „Automatik prüfen“
  erscheint; „Fortsetzen“ → „Aktiv“; Fokus bleibt jeweils auf dem Aktionsbutton.
- „Automatik prüfen“ ist im pausierten Zustand sichtbar (Sprungziel Einstellungen/Automatik;
  nicht separat ausgelöst, da der Zustand direkt danach fortgesetzt wurde).

### Spiele
- L2/R2 wechseln zwischen „Installierte Spiele mit Spielstand (17)“ und „Nicht installierte
  Spiele mit Spielstand (51)“, Fokus landet auf der ersten Karte; Listen scrollen per D-Pad.
- „Suchen und filtern“: Panel mit Suchbegriff, Name, Filter zurücksetzen, Trefferzahl.
  Negativsuche `NFS` auf nicht installiert → 0 von 51, Leerzustand; Positivsuche `ASTRO` auf
  installiert → 2 von 17 (ASTRO BOT, ASTRO's PLAYROOM); Zurücksetzen → 17 von 17; Down ins Panel
  fokussiert nach Fix sofort „Suchbegriff“.
- Spielkarten öffnen korrekt das jeweilige Spiel (kein Karten-/Indexversatz; auch nach neu
  hinzugekommenem Backup geprüft: sichtbarer Fokus und geöffnete Karte stimmten überein).
- ASTRO BOT: ein Profil; „Jetzt sichern“ mit Notiz → Fortschritt in der Fußzeile, Abschluss
  „Vorgang abgeschlossen“, neue Sicherung erscheint; Notizentwurf wird geleert.
- Notiz setzen/ändern per Systemtastatur, Abbrechen mit Circle lässt den Entwurf unverändert.
- „Von Automatik ausschließen“ → Inline „Gespeichert“ und Hinweis „Von der Automatik ausgeschlossen“;
  „Automatik erlauben“ stellt den Ausgangszustand wieder her.
- „Alle Sicherungen“ springt zum Tab Sicherungen und fokussiert den aktiven Tab.
- ASTRO's PLAYROOM (2 Profile): Profilmenü mit „Alle Profile“, `user_1b651ec6`, `user_1b651ec7`;
  alle drei Optionen ausgewählt, Button/„Aktives Profil“ und Backup-Liste passten sich an;
  Rückkehr auf „Alle Profile“ zeigt wieder beide Sicherungen. Menü per Down direkt erreichbar.
- „Alle sichern“-Dialog: „Welche Spielstände möchtest du sichern?“ mit „Nur installierte Spiele (17)“
  und „Alle Spielstände (68)“; Abbrechen → Fokus zurück, keine Sicherung gestartet.
- A Way Out (PS4, 2 Profile): „Spielstand löschen“ öffnet Profilauswahl mit Warnung und Optionen
  `user_1b651ec6`, `user_1b651ec7`, „Alle Profile (2)“; Abbrechen → Fokus zurück, nichts gelöscht.
- Backup-Detail aus dem Spiel heraus: Kartenfokus und Öffnen von `backup_000214` korrekt,
  Zurück-Pfeil und Kartenfokus stimmen.

### Sicherungen
- Kopfzeile und Aktionen einzeilig; Liste mit 73 (später wieder 72) Einträgen, Scrollen über
  mehrere Zeilen, Zurück zur gleichen Karte.
- Filter: Suchbegriff `ASTRO` → 4 von 73; Modus „Geschützt“ ohne Schutz → 0, mit geschütztem
  Testbackup → 1; „Probleme“ → 0; Ziel „M.2 SSD“ mit `ASTRO` → 4, „USB“ → 0, „Interner Speicher“ → 0,
  „Lokales Repository“ → 0; Zurücksetzen → 73 von 73 und Filterbanner weg; Sortierung „Name“ ändert
  die Reihenfolge; „Datum“ stellt sie wieder her; Leerzustand „Keine Einträge.“.
- Eigene Sicherung `backup_000214` (ASTRO BOT, `user_1b651ec6`, Notiz `ClearTest2`):
  - Detailansicht mit Prüfstatus, Profil, Datum, Größe, Ziel, Auslöser, Notiz, SHA-256, Spiegel.
  - „Integrität prüfen“ → „Vorgang abgeschlossen“, SHA-256 Ja · Archiv Ja · Spiegel Ja;
    Fokus kehrt auf „Integrität prüfen“ zurück, „Meldung schließen“ kehrt ebenfalls dorthin zurück.
  - „Schützen“ → Status „Geschützt“, Löschen deaktiviert; „Schutz entfernen“ → wieder löschbar.
  - „Wiederherstellen“-Bestätigungsdialog mit Sicherheitshinweis; Abbrechen ohne Aktion.
    (Ein echter Einzel-Restore wurde zuvor mit dem eigenen Backup `backup_000210` vollständig
    ausgeführt; dabei entstand automatisch `backup_000211` als `pre_restore`-Sicherung. Beide
    Testartefakte wurden später restlos entfernt.)
  - „Sicherung löschen“ → Bestätigungsdialog mit Name/Profil/Datum und Warnung; Bestätigen löschte
    ausschließlich das eigene Testbackup, Zähler 73 → 72, Fokus lag danach auf der nächsten Karte.
- „Externe Sicherungen suchen“ → „Keine externen Sicherungen gefunden.“, Zähler unverändert 73.
- „Alle wiederherstellen“ → Vorschau: 71 wiederherzustellende Sicherungen, „Seite 1 von 9“,
  Einträge mit Spiel/Profil/Datum/Ziel/Backup-ID, Abbrechen ohne Wiederherstellung.
- „Alle Sicherungen löschen“:
  - ohne Schutz: Vorschau 73 Sicherungen und 8,9 GB, 10 Seiten, Abbrechen ohne Löschung;
  - mit geschütztem Testbackup: Vorschau 72 Sicherungen, Hinweis „Geschützte Sicherungen
    übersprungen: 1 · backup_000214“, Abbrechen ohne Löschung.
- Keine fremde Sicherung wurde geöffnet, verändert, geschützt oder gelöscht. Der Zählerstand
  ist wieder bei 72.

### Re-Region
- Liste mit 6 Gruppen (u. a. DIRT5, ELDEN RING, GTA V, GTA VI, NFS Unbound, Sackboy) und
  Status „Abweichend“ bzw. „Andere Title-ID“; Kopfzeile „Letzte Portierung:
  PPSA01288 → PPSA01289 · 31.12.2026 16:14 UTC“.
- „Aktualisieren“ führt die Prüfungen erneut aus, Fokus bleibt auf dem Button.
- „Portierung zurückrollen“ öffnet den Bestätigungsdialog mit Ziel `PPSA01289` und
  Snapshot-Pfad `/data/PS5SaveGuard/reregion_safety/PPSA01289_176_32`; Abbrechen ohne Rollback.
- GTA V (Detail „Andere Title-ID · ebenfalls EU“): Portieren-Dialog mit Quelle `PPSA01721`,
  Ziel `PPSA04263`, Hinweis „noch nicht im Spiel getestet“, vorhandener Zielspielstand-Warnung,
  Schalter „Vorhandenen Spielstand überschreiben: Nein/Ja“ (Ja blendet „Portieren“ ein);
  „Andere Version wählen“ zeigt 5 Varianten; Auswahl `US PPSA04264` aktualisiert das Ziel und
  meldet „Zielspiel nicht in der Spieleliste“ gefunden; Abbrechen, nichts portiert.
- NFS Unbound: Detail zeigt „Bestätigt“ mit Testdetail (Backup `backup_000193`, native
  Re-Regionierung EU `PPSA01717` → US `PPSA01716`, 5 Primary-Slots, 2 Mirrors übersprungen,
  im Spiel bestätigt). Kein Portiervorgang gestartet.
- Fehler-/Retry-Darstellung wurde nicht künstlich am Gerät erzeugt; sie ist durch die
  Offline-Suiten abgedeckt.

### Protokoll
- 30 Ereignisse geladen; Ereignisdetails mit Schweregrad, Zeit, Betroffen, Zusammenfassung,
  Ereignis-ID und Details; Circle führt fokussiert zum selben Ereignis zurück.
- „Neue Ereignisse anzeigen (3)“ sammelte drei neue Ereignisse ein (33 gesamt), Fokus blieb
  auf dem zuvor gewählten Eintrag. Keine Detailfehler oder hängenden Ladezustände.

### Einstellungen
- Speicherziel-Menü mit `M.2 SSD` und `USB · Nicht verfügbar`; Wahl von USB öffnet
  Verfügbarkeitswarnung („M.2 SSD: Verfügbar · USB: Nicht verfügbar“), Circle bricht ab und
  kehrt zur Zeile zurück; „Trotzdem speichern“ setzt das Ziel; „Ersatzziel verwenden“ Ein/Aus;
  Ziel/Ersatz-Ziel-Tauschdialog mit gekürztem Hinweistext; alle Werte danach wieder auf Baseline.
- Mindestspielzeit: `+1`/`+2` im Custom-Stepper (Fokus bleibt auf `+1`), Circle zurück,
  erneutes Circle schließt; Systemtastatur mit ungültiger/abgebrochener Eingabe; Speichern von
  12 und Zurückstellen auf 10.
- Max. Versionen 5 → 10 → 5; Benachrichtigungen Alle → Nur Fehler → Alle; Sprache English →
  Systemsprache/Deutsch; „Weniger Bewegung“ Ein → Aus → Ein.
- Verbindung: Zeile `http://127.0.0.1:8799 · Token nicht gesetzt`, API 1.0 · 38 Methoden;
  „Lokale Adresse ändern“ öffnet Systemtastatur mit vorausgefüllter Adresse; „Token eingeben“
  öffnet leere Passworttastatur (Titel „Vorhandener LAN-Token“); „Standardverbindung“ verbindet
  neu und bleibt fokussiert. Die Systemtastatur ließ sich im Remote-Play-Tastaturmodus mit
  Circle nicht schließen; Schließen mit leerer Übernahme führte zur selben Adresse/demselben
  Token und stellte die Verbindung wieder her (Remote-Play-Bedienquirk, kein Datenwechsel).
- Speicherinformationen: gewähltes/aktives Ziel, externe Kopie `/mnt/ext1/PS5SaveGuard`,
  lokales Repository 73 Sicherungen / 8,9 GB, letzter Spiegel.
- Spiele-Datenbank-Panel: Status Verfügbar, Pfad, Version 2026.12.31.1, Schema 1, Quelle
  andshrew/PlayStation-Titles (MIT), 35,5 MB, 19373 Spiele / 72327 Releases / 91700 Titel,
  Cover-Cache 0 Dateien/0 B; „Datenbank neu laden“ → „Datenbank neu geladen“ ohne Änderung
  der Kennzahlen; „Cover-Cache leeren“ → „Cover-Cache geleert: 0 Dateien“. Panel öffnet mit
  Fokus auf „Aktualisieren“.
- Updates-Panel: GUI 0.7.0, Agent 0.7.0, verfügbar v0.7.0, Status „SaveGuard ist auf dem
  neuesten Stand.“, „Letzte Update-Prüfung“ 31.12.2026 20:11 UTC, Hinweis „App-Update gilt nur
  für diese lokale App-Installation.“; manuelle Suche „Nach Updates suchen“ lief bis
  20:43 UTC, Fokus kehrte auf den Button zurück; „Jetzt aktualisieren“ blieb deaktiviert;
  „Vollständige Änderungen“ klappte den langen Changelogtext auf.
- Über-SaveGuard-Panel: GUI-Version, Agent-Version; nach Fix mit fokussierbarem „Schließen“
  und sichtbarem Inhalt; Schließen per Button setzt den Fokus auf die Über-Zeile zurück.
- Offline: gegenseitiger Panel-Ausschluss, blockierte Verbindungsknoten, Fehler-/Retry-Pfade
  und alle Übersetzungen werden zusätzlich durch die 36/37/48-Suiten geprüft.

## Testdaten und Bereinigung

- Eigenes Testbackup `backup_000214` (ASTRO BOT, `user_1b651ec6`, Notiz `ClearTest2`, M.2,
  ungeschützt) über die GUI angelegt, geprüft, geschützt, Schutz entfernt und über die GUI
  endgültig gelöscht.
- Frühere eigene Testartefakte `backup_000210`–`backup_000213` (ASTRO BOT, Notiz
  `GUI-Testnotiz`/`ClearTest`, inkl. `pre_restore`-Sicherung aus dem Einzel-Restore) wurden
  ebenfalls restlos entfernt.
- Endkontrolle per RPC: 72 Sicherungen, 0 geschützt, `backup_000214` nicht vorhanden,
  `paused False`, alle geprüften Konfigurationsschlüssel identisch zur Baseline.
- Remote-Play-Stream wurde nach der Prüfung beendet; die finale App läuft weiter
  (PID 457), `/data/PS5SaveGuard/install.json` verweist auf
  `a2382f0ad502d6f2d01b72b14f0d14741d91119a3539d4eb7e02392cb87e0732`.

## Nachtest Runde 2 – Restfunktionen und Belastung

- **Vorschau-Seiten:** Restore-Vorschau (71 Einträge, 9 Seiten) und Delete-Vorschau (72 Einträge, 9 Seiten) von Seite 1 bis Seite 9 durchgeblättert; Einträge 9–16 auf Seite 2 und 65–71 auf Seite 9 der Restore-Vorschau stimmen; „Nächste Seite“ ist auf Seite 9 deaktiviert und der Fokus landet sicher auf „Vorherige Seite“. Abbrechen setzt Fokus zurück und leert die Fußzeile.
- **Verbindung:** „Lokale Adresse ändern“ mit `http://example.com:80` → „Nur lokale IPv4-HTTP-Adresse mit Port zulässig“, Adresse bleibt `http://127.0.0.1:8799`; „Token eingeben“ mit `abc` → „Ungültiger Token“, Token bleibt nicht gesetzt; Fokus bleibt jeweils auf dem Auslöser. „Standardverbindung“ verbindet neu.
- **Ziel-Tausch:** Ersatzziel auf „Interner Speicher“ gesetzt (Inline „Gespeichert“), danach Speicherziel „Interner Speicher“ → Dialog „Ziele tauschen?“ mit M.2 SSD → Interner Speicher / Interner Speicher → M.2 SSD und Verfügbarkeitszeile; Abbrechen ohne Änderung. Ersatzziel über „USB · Nicht verfügbar“ → Warnung „Ziel nicht verfügbar“ → „Trotzdem speichern“ auf Baseline `usb` zurückgesetzt.
- **Sprache:** Zusätzlich zu Deutsch/Englisch wurde `Русский` gewählt: alle sechs Tabs, Verbindung, Datenbank-/Update-/Über-Bereich, Fußzeile und Dialoge wurden kyrillisch dargestellt; danach über das Menü auf „Systemsprache (automatisch) · Deutsch“ zurückgestellt.
- **Datenbank/Über:** Gamedb-Panel geöffnet (Fokus „Aktualisieren“), „Aktualisieren“ (Fokus bleibt), „Datenbank neu laden“ (Fußzeile „Datenbank neu geladen“, Fokus bleibt), „Cover-Cache leeren“ (Fußzeile „Cover-Cache geleert: 0 Dateien“, Fokus bleibt). Über-Panel geöffnet (Fokus „Schließen“) und per Cross geschlossen (Fokus zurück auf „Über SaveGuard“). Der untere Teil des Über-Panels liegt bei 1080p unterhalb des sichtbaren Bereichs und enthält keine weiteren fokussierbaren Elemente; die vollständigen Inhalte sind durch die Offline-Suiten abgedeckt.
- **Spiele:** Nicht-installiert-Suche `GTA` → 0 von 51 (Leerzustand), `Grand` → 3 von 51 (GTA V, GTA VI, GTA Vice City), Filter zurücksetzen → 51 von 51; L2/R2-Wechsel weiterhin korrekt. Profilwechsel auf `user_1b651ec6` filtert die Sicherungsliste auf eine Karte; „Notiz hinzufügen“/Notizentwurf und Fokus bleiben korrekt.
- **Dienst:** Pausieren → „Pausiert“/„Fortsetzen“ (Fokus bleibt), Fortsetzen → „Aktiv“/„Pausieren“ (Fokus bleibt); Endzustand aktiv. „Automatik prüfen“ erscheint im pausierten Zustand als zusätzlicher Button; der Sprung wurde nicht separat ausgelöst (gleiche Funktion wie „Speicherziel prüfen“, Offline-Tests decken sie ab).
- **Belastungslauf:** 24 Tab-Wechsel (vier vollständige Runden über alle sechs Tabs) und 20-faches Scrollen abwärts/aufwärts im Spiele-Raster ohne Absturz, leere Seite oder hängenden Fokus; danach Übersicht/Spiele weiter korrekt bedienbar. Eine echte Bildratenmessung ist über Remote Play nicht möglich; die 4K-Anfrage `3840×2160` an den Stream wurde vom Konsolen-Stream auf `1920×1080` begrenzt.
- **Endkontrolle:** 72 Sicherungen, 0 geschützt, `paused False`, alle Konfigurationsschlüssel identisch zur Baseline, keine Testartefakte.

## Nachfolgende destruktive Testrunde

Die zuvor bewusst nicht ausgeführten destruktiven Aktionen, die Live-Update-Installation und die Bildratenmessung wurden anschließend mit vorherigen Vollsicherungen real ausgeführt und zurückgespielt: [gui-destructive-test.md](gui-destructive-test.md). Aktueller Endstand nach dieser Runde: **146 verifizierte Backups** (72 Baseline + 74 frische Vollsicherungen), Sicherungskopien `safety0`/`safety1` auf Intern und M.2, Konfiguration Baseline, 0 geschützt.

## Offene Gerätegrenzen

- 4K-Darstellung auf einem echten 4K-Ausgabegerät (Remote Play streamte 1920×1080).
- Isolierte Bildratenmessung unter Last je Auflösung (#28).
- [Unabhängiger Nachtest](gui-nachtest.md): Kopienvergleich, Offline-Fehler,
  Fokus, weitere Sprachen, Abbruchtests und aktueller Übergabestand.
