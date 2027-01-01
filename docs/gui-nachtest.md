# Unabhängiger Nachtest – 01.01.2027

**Folgestand:** [Korrekturen und erneuter Gerätetest](gui-zwischenstand.md).
Die folgenden Befunde beschreiben das frühere Image `a2382f0a…`.

PS5 FW 14.42, GUI und Agent 0.7.0. Vorberichte: [Bedienung](gui-functional-test.md),
[Schreibtests](gui-destructive-test.md), [Audit](gui-audit-report.md), [Grenzen](../KNOWN_ISSUES.md).

## Bestätigt

- Übersicht → Pausieren → „Automatik prüfen“ öffnet Einstellungen mit Fokus auf
  „Automatische Sicherung“. Das dort sichtbare „Ein“ bezeichnet die Konfiguration;
  die Laufzeitpause wird separat auf der Übersicht aufgehoben. Fortsetzen ausgeführt.
- RPC: alle Konfigurationsfelder wie vor dem Test, `paused=false`, 105 Titel,
  76 Titel-Profil-Paare wie zuvor. Von 70 Titeln mit Daten sind YouTube und
  das Ratchet-&-Clank-Bonusmaterial als Nichtspiele markiert. Damit sind 68 Spiele
  und 74 Spielprofil-Sicherungen plausibel.
- 146 eindeutige IDs (138–209 und 215–288); Titel, Profil und hinterlegte Prüfsumme
  passen für 72/72 Alt- und 74/74 Neusicherungen zu den beiden Referenzlisten.
  Wiederholbar mit `python "$env:TEMP\opencode\sg_check27.py"` auf dem Test-PC.
- Persistentes Log: 74 `restore_completed`. `job_000367` folgte auf den letzten
  Restore um 23:15:36 UTC: um 23:15:47 wurde die GUI selbst (`PPSA99187`)
  nach 2041 Sekunden als `game_exit` eingereiht und scheiterte mit E003.
  Das ist ein eigener Fehler der Automatik. Die `pre_restore`-Hashes vergleichen
  zwei Vorherstände; ein vollständiger Nachhervergleich aller Saves fehlt.

- PS5Upload `files_hash`: aktives Image CRC32 `27b29259`. Alle 728 ZIP-Dateien
  direkt auf der PS5 gelesen und pro ID nach BLAKE3 und Größe verglichen:
  72 × 6 (aktiv, safety0, safety1 jeweils intern und M.2), 74 × 4 (aktiv und
  safety1 jeweils intern und M.2). Keine Abweichung. Das belegt die Gleichheit
  der Kopien, keine ZIP-Extraktion oder Prüfung der laufenden Spielstände.
- Französisch, Spanisch, Italienisch, Portugiesisch, Niederländisch, Polnisch,
  Türkisch nacheinander gewählt. Tabs, Verbindungsbereich und Speichermeldung
  wechseln sichtbar die Sprache. Zurück auf Systemsprache Deutsch.
- Sicherungen: bis zur unvollständigen letzten Zeile gescrollt. Letzte Karte
  öffnet `backup_000138`, Circle zurück auf dieselbe Karte. 20 × hoch/runter
  (650 ms je Richtung) mit Bildern im ersten und letzten Durchlauf. Remote Play
  1080p60, 20 Stichproben `stats.frames` 53–60, `frames_lost` jeweils 0.
  Das sind Streamwerte, keine Messung der GUI- oder HDMI-Bildrate.
- Re-Region: sieben Gruppen, letzte Zeile nur Stray. 20 × hoch/runter, anschließend
  Stray geöffnet, EU PPSA02101 → US PPSA02100, Circle zurück zur richtigen Karte.

## Reproduzierte Probleme

- Einstellungen → Lokale Adresse ändern → `http://127.0.0.1:65534` (Text setzen
  und getrennt bestätigen). Nach Timeout `get_status` ist die Inhaltsfläche
  leer. Down bringt sie zurück. Offline alle sechs Tabs durchlaufen: Spiele hat
  beim Wechsel mit R1/L1 den weißen Fokus auf dem zuvor aktiven Tab. Sicherungen
  und Protokoll zeigen auch beim zweiten Besuch Ladehinweise. Schreibaktionen
  ausgegraut. „Standardverbindung“ stellt 8799 wieder her, danach zunächst kein
  Fokusrahmen im sichtbaren Bereich. Tabwechsel zeigt wieder alle 146 Backups.
- Über SaveGuard → Schließen fokussiert; Down springt direkt zur ersten
  Einstellung. Unterer Inhalt bleibt außerhalb des sichtbaren Bereichs.

## Weitere Ergebnisse und Übergabe

- Neun Schalter über die GUI geändert und zurückgesetzt: Automatik, Spielende,
  Wechsel, Absturz, nur geänderte Saves, wöchentlich, monatlich, Integrität,
  Protokoll. „Deaktiviert“ auf der Übersicht geprüft. Das testet das Speichern
  der Optionen, keinen echten Absturz oder Ablauf eines Aufbewahrungszeitraums.
  Letztes der 30 Ereignisse geöffnet und zur selben Zeile zurückgekehrt.
- Die Übersicht zählt 59 Spiele nach `concept_id || title_id`. Der Agent meldet
  68 verschiedene Title-IDs mit Sicherungen. Alle 74 Spielprofilpaare abgedeckt.
- `python -m unittest tests.test_gui_audit -v`: 8/8 inklusive Neubau,
  Negativkontrolle und je 39 + 37 + 48 Prüfungen für A und C. Neue Tests in
  `tools/gui_audit_tests.cjs`: Stoppen während des ersten Restore- bzw. Delete-
  Auftrags lässt diesen abschließen und startet keinen weiteren; Update erhält
  Agent- und Zusatzfelder. Alle drei Tests verwenden simulierte Antworten.
- Abschluss: Remote Play 12 beendet, Übersicht aktiv, 146 verifiziert, 0 geschützt,
  keine Konfigurationsdifferenz, Automatik aktiv. Beide Sicherheitsstände erhalten.
  Neubau und Root-Image SHA-256 `a2382f0ad502d6f2d01b72b14f0d14741d91119a3539d4eb7e02392cb87e0732`.

## Offen

1. Offline-Layout, Fokus, Ladeanzeigen und Über-Panel korrigieren und am Gerät
   nachprüfen. Automatik für die GUI selbst separat im Agenten untersuchen.
   Produktcode und Agent wurden in dieser Runde nicht geändert.
2. 4K-Ausgabe und tatsächliche HDMI-Bildrate erfordern externe Messung.
   Im vorigen Lauf wurden 120 R1-Eingaben gesendet; die Zahl der dargestellten
   Tabwechsel wurde nicht einzeln geprüft. Die 59,2–59,3 `onFrame`-Aufrufe/s
   enthalten Leerlauf. Eine isolierte Messung unter Last fehlt.
3. Echte Unterbrechungen während Restore/Delete, Stromverlust, voller Datenträger,
   USB-Abziehen, Fremdarchive und Restore in ein leeres Profil nur auf entbehrlichem
   Testmaterial prüfen. Weitere Backend-Grenzen siehe `KNOWN_ISSUES.md` §1.
