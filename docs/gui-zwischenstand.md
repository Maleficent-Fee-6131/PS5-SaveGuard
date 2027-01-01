# Übergabe – Fehlerkorrekturen nach PS5-Nachtest, 01.01.2027

Ausgangslage: [Nachtest](gui-nachtest.md). 0.7.0, EXFAT `a2382f0a…`,
Installer `91ae8091…`, MIT-Agent `58b7602f…`. PS5 192.168.178.25, 146 Backups,
Automatik aktiv, `safety0` und `safety1` intern und auf M.2 erhalten.
Kein Commit, Push oder Release. Keine Spielstände für diese Korrekturen verändern.

## Plan und Arbeitsstand

- Analyse abgeschlossen: `gui-fixes-v0.7.0/build_gui_fix7.py`, Block `AUDIT_APP`,
  ist die Quelle. Die frühere Hilfsdatei `%TEMP%\opencode\new_app.js` nicht
  zurückkopieren. Gemeinsame Start-/Resetwerte und Fokushilfen schaffen Platz
  ohne Kürzung der Übersetzungen. Freier Platz A/C jetzt 575/542 Byte.
- Umgesetzt: Scrollbereich der Einstellungen bei Adresswechsel und Wechsel
  der Konfigurationsverfügbarkeit neu aufbauen, Fokus auf `connDefault`.
- Umgesetzt: offline statt Ladeanzeige eine erneute Verbindung für Sicherungen
  und Protokoll anbieten. Spiele ohne sichtbare Karten fokussieren den aktiven Tab.
- Umgesetzt: Über-Panel mit zwei Schließen-Aktionen, fokussierbarer Backend-Sprache
  und einzeln fokussierbaren Konfigurationswarnungen.
- PS5: Vorher `get_config` gesichert und zurückgelesen:
  `%TEMP%\opencode\sg_pre_exclusion_20270101.json`. `excluded_games` von `[]`
  auf `["PPSA99187"]` gesetzt. `get_config` sonst identisch, `get_games` bestätigt
  `excluded:true`. `sg_engine.c` prüft den Ausschluss vor der Mindestspielzeit.
  Nach App-Ende `auto_backup_skipped` mit `reason:excluded` im Log bestätigt.
  Rückweg: nur diese ID aus der aktuellen Liste entfernen. Bei Konfigurationsreset
  oder Neuinstallation ohne alte Konfiguration erneut hinzufügen. Agent unverändert.
- Sicherung von Generator, EXFAT, SHA256SUMS, Manifest und Installer vor der Änderung:
  `%TEMP%\opencode\sg_before_h1`. Bei Rückkehr zu diesem Build müssen EXFAT und
  Manifest zusammen passen. Keine Wiederherstellung der Backup-Repositorys nötig.

## Installierter Stand

Nach Nutzerfreigabe GUI gestoppt, Image ausgehängt, Root-EXFAT übertragen,
CRC32 auf der PS5 geprüft, `install.json` mit erhaltenen Agent-Feldern aktualisiert.
Der erste Start meldete `0x80940033`. Prozessliste leer, Fehlerdialog bestätigt,
zweiter Start erfolgreich (PID 462). Version bleibt 0.7.0. Remote Play 13 beendet.

| Datei | SHA-256 |
|---|---|
| Root-EXFAT und GUI-Build, 67.108.864 Byte, CRC32 `519ae0b0` | `3198803d59faa518b3fc0ffefd69d82f5466909f39c773e37a80d95daed489a1` |
| eBoot | `4f537e685aaf16ac3ba96f4bbb4eb7cb4f13a82d7bcb5959051041ee14af194d` |
| `installer/dist/saveguard_installer.elf`, 15.041.776 Byte | `5fe17c96213ba9c930f3fb28ecdbc2ba60ba77bae1f242aaaa5138538db1c58e` |
| `payload/dist/ps5_saveguard_agent.elf` | `58b7602fbc93725adb469ed61f6a7fe47c8d025f57a59f9ef903f12c828e6fbd` |

### Realer Nachtest, 1080p

1. Lokale Adresse auf `http://127.0.0.1:65534` gesetzt. Beim Verbindungsaufbau
   und nach `get_status`-Timeout blieb „Standardverbindung“ sichtbar und fokussiert.
2. R1 und L1 auf Spiele: beide Male Fokus auf dem aktiven Tab. Sicherungen und
   Protokoll zeigten „Erneut verbinden“, keine laufende Ladeanzeige.
3. Standardverbindung 8799 wiederhergestellt, Fokus sichtbar, API mit 38 Methoden.
   Protokoll 30 Ereignisse, Sicherungen 146, Spiele wieder mit Kartenfokus.
4. Über-Panel: Down vom oberen Schließen zur Backend-Sprache, nochmals Down zum
   unteren Schließen. Hinweise zu ZIP und Benachrichtigungen vollständig lesbar.
   Cross zurück zur Über-Zeile. Zusätzliche Konfigurationswarnungen lagen nicht vor.
5. Abschluss: Übersicht, Dienst aktiv, 146 verifiziert, alle 76 Titel-Profil-Paare
   wie vorher. 72 alte und 74 frische Sicherungs-IDs mit passenden Metadaten.
   Einzige Konfigurationsänderung ist der beabsichtigte Selbstausschluss.

### Tests und offene Grenzen

- Tests in `tools/gui_audit_tests.cjs` und `tests/test_gui_audit.py` erweitert.
  42 + 37 + 48 Fälle pro Variante. `tools/verify_examples.py` erfolgreich.
  Im ersten Gesamtlauf war noch das vorige Image im Installer eingebettet.
  Installer danach neu gebaut und `test_built_installer_is_self_contained` bestanden.
  Wiederholung `python -m unittest discover -s tests -t .`: 122 Tests, 121 bestanden,
  1 übersprungen, 0 Fehler. Die einzelne `FAIL`-Zeile des absichtlich manipulierten
  Test-Installers gehört zur Negativkontrolle.
- Kein echter 4K-Bildschirmtest, keine isolierte HDMI-Messung, keine provozierten
  Strom- oder Datenträgerausfälle. Vorgehen: 4K-Ausgabe mit externer Aufnahme
  vermessen; Unterbrechungen nur mit separatem Testmedium und Testprofil.
  Die älteren Vorher-Archive belegen keine nachträgliche Vollprüfung der Saves.
  Für einen zukünftigen Restore-Test vorher und nachher je Profil neu sichern
  und entpackte Einträge vergleichen. Keine weitere Löschrunde erforderlich.

## Wiederaufnahme

Aus `ps5-saveguard`: `python -m unittest tests.test_gui_audit -v` baut das
Image erneut und prüft beide Bundles; danach `python installer/build_installer.py`.
PC-Hilfsskript `python "$env:TEMP\opencode\sg_check27.py"` vergleicht den
Bestand mit der ursprünglichen Referenz. Zugangsdaten nicht protokollieren.
