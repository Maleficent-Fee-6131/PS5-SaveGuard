# SaveGuard GUI 0.7.0 – Destruktive Tests, Live-Update und Bildratenmessung

Stand: 01.01.2027. Durchgeführt auf der realen PS5 (FW 14.42) über Remote Play (1920×1080).
Vor der destruktiven Runde wurden zwei Sicherheitsstände angelegt. Der
[Nachtest](gui-nachtest.md) dokumentiert den Kopienvergleich und die Grenzen der Messungen.

## Sicherungen vor den Tests

- **Repository-Sicherung 0 (Baseline, 72 Backups):**
  - `/data/PS5SaveGuard_safety0/backups` (Kopie des lokalen Repositories)
  - `/mnt/ext1/PS5SaveGuard_safety0` (Kopie der M.2-Spiegel)
  - zusätzlich `config.json`, `state.json`, `install.json`, `activity.txt`, `installer.log`
- **Frische Vollsicherung über die GUI:** Spiele → Alle sichern → „Alle Spielstände (68)“.
  Ergebnis im GUI-Bericht: **68 erfolgreich, 0 übersprungen, 0 fehlgeschlagen, 0 unklar**;
  insgesamt **74 neue Profil-Sicherungen** (146 statt 72 Backups, 18,2 GB).
- **Repository-Sicherung 1 (nach Vollsicherung, 146 Backups):**
  - `/data/PS5SaveGuard_safety1/backups`
  - `/mnt/ext1/PS5SaveGuard_safety1`
  - `config.json`, `state.json`, `install.json`
- **Endstand auf der Konsole:** 146 verifizierte Backups (72 Baseline + 74 frische
  Sicherungen), 0 geschützt; beide Sicherungskopien (safety0/safety1) bleiben auf der Konsole
  erhalten. Die Test-Snapshots aus Löschen/Portierung liegen unter
  `/data/PS5SaveGuard/reregion_safety/`.

## Ergebnisse

| Test | Ausführung | Ergebnis / Nachweis |
|---|---|---|
| **Alle sichern** | GUI: Alle Sicherungen → Alle Spielstände (68) | 68/68 erfolgreich; 74 neue Profil-Backups; `Vorgang abgeschlossen`; Bericht 9 Seiten, 0 Fehler. |
| **Alle wiederherstellen** | GUI: Vorschau „74 wiederherzustellen“, „Seite 1 von 10“, ausgeführt mit „Alle wiederherstellen“ | 74 erfolgreich, 0 übersprungen, 0 fehlgeschlagen, 0 unklar. 74 `restore_completed` im Log. Alle 74 `pre_restore`-Hashes entsprachen den frischen Sicherungen. Beide Vergleichsstände stammen von vor dem Restore. |
| **Spielstand löschen** | GUI: A Way Out (PS4, `CUSA08004`), Profil `user_1b651ec6`, Endgültig löschen bestätigt | GUI-Bericht: „Löschen von Spielständen · 1 von 1 gelöscht“; Snapshot `/data/PS5SaveGuard/reregion_safety/delete_CUSA08004_1b651ec6_176_34`; Detail zeigte danach nur noch `user_1b651ec7`. Danach per `rollback_deleted_save` aus dem Snapshot wiederhergestellt: `rows_restored: 3`, `files_restored: 6`, beide Profile wieder vorhanden. ZIP-Inhalt (6 Einträge, CRC32/SHA-256 je Datei) einer neuen Sicherung war identisch mit der Sicherung vor dem Löschen. |
| **Portieren** | GUI: Re-Region → NFS Unbound, Ziel US `PPSA01716`, Quelle EU `PPSA01717`, Backup `backup_000305`, Überschreiben Ja, „Portieren“ | „Portierung abgeschlossen“: Status `technically_installed_unconfirmed`, `Im Spiel bestätigt: Nein`, Snapshot `/data/PS5SaveGuard/reregion_safety/PPSA01716_176_40`; 5 Primary-Slots, 2 Mirrors übersprungen. Es wurde **nicht** „Im Spiel bestätigt“ geklickt (kein falsches Bestätigen); Dialog mit „Schließen“ beendet. |
| **Portierung zurückrollen** | GUI: Re-Region → Portierung zurückrollen → Rollback ausführen | Fußzeile „Portierung zurückgerollt.“; Letzte-Portierung-Hinweis verschwand, Rollback-Button deaktiviert. Neue Sicherung des Zielspielstands hatte im ZIP (8 Einträge, CRC32/SHA-256 je Datei) identischen Inhalt wie die Sicherung vor der Portierung; Quell-Backup blieb unverändert. |
| **Alle Sicherungen löschen** | GUI: Vorschau „222 Sicherungen · 27,6 GB“ (28 Seiten), „Alle Sicherungen endgültig löschen“ bestätigt | GUI-Bericht: **222 von 222 gelöscht**, geschätzt 27,6 GB freigegeben, verbleibend 0; lokales Repository leer, M.2-Spiegeldateien entfernt. Alle 70 Titel mit Spielstand und deren Profile waren anschließend unverändert vorhanden. Danach Repository und M.2-Spiegel aus `safety1` zurückkopiert, SaveGuard-Agent neu gestartet (RAM-Index) und mit **146 verifizierten Backups** sowie identischer Konfiguration verifiziert. |
| **Live-Update-Installation** | Lokaler Test-Update-Server (PC 192.168.178.26:18080), Testimage 0.7.1 aus dem jeweiligen Quellstand gebaut; GUI: Einstellungen → Updates → Nach Updates suchen → Jetzt aktualisieren → Jetzt installieren | Erster Lauf (aus 0.7.0-Build g7) installierte 0.7.1 erfolgreich (`result.txt outcome=applied`, `booted.txt=0.7.1`, GUI „GUI v0.7.1 · Backend 0.7.0“, 146 Backups erhalten), deckte aber auf: `install.json` verlor nach dem Update `agent_sha256`/`agent_size`. **Bug in 0.7.0 behoben:** Updater übernimmt bestehende Manifestfelder. Zweiter Lauf aus dem korrigierten Build: `outcome=applied`, `version=0.7.1`, `booted.txt=0.7.1`, GUI 0.7.1, **install.json behielt `agent_sha256` und `agent_size`**. Testimage 0.7.1 SHA-256 `73a30c2bd09284088546fd78ffb62a6ee945d4dd6f0be08799c2e7ba24aa44cf`. Danach finales 0.7.0-Image und Manifest wiederhergestellt. |
| **20×-Last** | Diagnose-Image 0.7.2, 120 R1-Eingaben gesendet. Einzelne Tabwechsel nicht mitgezählt. | `onFrame`: Leerlauf 60,0/s, kumulativ inklusive Leerlauf 59,2–59,3/s (4380 in 74,017 s, 5457 in 92,017 s), Minimum über 2 s 56,5/s, längste Lücke 66,7 ms. Keine HDMI-Messung. Diagnose entfernt. |
| **4K-Stream** | `rp_start` mit `3840×2160` | Konsole begrenzte den Stream auf **1920×1080**; echte 4K-Gerätebildprüfung bleibt offen. |

## Endkontrolle

- Finales Image: `gui-fixes-v0.7.0/PS5_SaveGuard_GUI_v0.7.0_Motion.exfat`
  SHA-256 `a2382f0ad502d6f2d01b72b14f0d14741d91119a3539d4eb7e02392cb87e0732`,
  CRC32 `27b29259`, Slack A 69 / C 36 Byte.
- Installer: SHA-256 `91ae809134b950f4a0b62cba6c8c6a2a29f28527a080353fcdc2e75ed919805e`,
  15.041.776 Byte; Agent unverändert `58b7602f…`.
- App läuft nach Wiederherstellung (PID 457), GUI/Backend 0.7.0,
  `install.json` enthält Version, Image- und Agent-Felder.
- 146 verifizierte Backups, 0 geschützt, 0 fehlerhaft/fehlend; Konfiguration identisch zur
  Baseline (inkl. `update_url`), Dienst aktiv; Testserver/Stream beendet.
- 70 Titel mit Spielstand und alle Profilzuordnungen identisch zur Baseline.

## Offen

- Visuelle 4K-Darstellung auf echtem 4K-Ausgabegerät (Stream liefert max. 1080p).
- Die Bildratenmessung erfolgte bei 1080p; eine 4K-Messung ist ohne 4K-Ausgabe nicht möglich.
- `rollback_deleted_save` ist im Backend vorhanden und wurde für die Wiederherstellung genutzt;
  die GUI zeigt den Snapshot-Pfad, hat aber weiterhin keinen eigenen Rollback-Button für
  gelöschte Spielstände.
