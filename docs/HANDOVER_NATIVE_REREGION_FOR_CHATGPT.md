# Handover für ChatGPT: Forschung „Native PS5-Save-Reregion-Engine“ (Punkt 1C)

**Stand:** 31.12.2026
**Status-Update:** Diese Recherche wurde inzwischen lokal abgeschlossen; Ergebnisse, Live-Probe auf
FW 14.42 und PoC-Plan stehen in **`docs/native-reregion-feasibility.md`**. Dieses Dokument bleibt
als ursprüngliche Aufgabenbeschreibung erhalten.

**Zweck:** Selbstständige technische Recherche, ob SaveGuard eine **native** Pipeline zum Re-Regionieren
versiegelter PS5-Save-Container (Option 1C) sicher und rechtlich vertretbar implementieren kann.
**Nicht Teil dieses Auftrags:** sofort Code schreiben, Keys/Accounts extrahieren, GPL-Code in SaveGuard
kopieren, etwas veröffentlichen oder bestehende Save-Daten verändern.

Dieses Dokument ist so geschrieben, dass es ohne den bisherigen Chatverlauf verständlich ist. Bitte
zuerst Abschnitt 0–4 lesen; die Quellen/Leads stehen in Abschnitt 6.

---

## 0. Auftrag in einem Satz

Untersuche, **was genau fehlt und technisch nötig ist**, damit SaveGuard (MIT-lizenziertes PS5-Payload
in C, getestet auf FW 14.42) ein versiegeltes PS5-Backup (`sdimg_*`-Rohimages) **auf einer Kopie**
entschlüsseln/mounten, die Metadaten für eine andere Regional-Title-ID patchen, das Save-Image
korrekt neu aufbauen und wieder verschlüsseln und als Save für die Ziel-Title-ID installieren kann –
ohne Originale zu verändern, ohne Online-Dienste/Account-Bypass und ohne GPL-Code zu übernehmen.
Liefere am Ende ein entscheidungsreifes Research-Memo mit Go/No-Go, Risiken, Lizenzoptionen und
einem minimalen, sicheren Proof-of-Concept-Plan.

**Wichtig:** Die bisherige Entscheidung war, dass native Re-Region versiegelter Backups **nicht**
unterstützt wird. Diese Entscheidung soll mit dieser Recherche überprüft werden, nicht stillschweigend
umgedreht werden.

---

## 1. Projekt- und Ausgangslage

- **Projekt:** PS5 SaveGuard, lokales Backup-/Restore-Tool für PS4/PS5-Speicherdaten auf der PS5.
- **Repo:** `C:\Users\Daniel\Documents\Default Project\ps5-saveguard` (Git, Branch `main`).
- **Lizenz:** MIT (`LICENSE`).
- **Version:** `VERSION` = `0.7.0`; letzter Release `v0.7.0` auf GitHub. Die neue
  Spieledatenbank-/Regionsarbeit ist **uncommitted** und **nicht veröffentlicht**. Kein neuer
  Release ohne ausdrückliche Freigabe.
- **Architektur:** Agent läuft komplett auf der PS5 als Payload (`payload/dist/ps5_saveguard_agent.elf`,
  C, gebaut mit LLVM + ps5-payload-dev SDK). Die GUI (React/EXFAT-App) spricht per HTTP/JSON-RPC mit
  dem Agent. Python dient nur als Mock-Backend/Tests/Tools.
- **Build:** `python payload\build.py`; SDK unter `%TEMP%\opencode\opt\ps5-payload-sdk`; Agent
  linkt u. a. `-lz -lsqlite3`; SDK-Header deklarieren nach unserer bisherigen Prüfung **keine**
  Save-/PFS-APIs (die relevanten Funktionen werden in anderen Projekten offenbar dynamisch
  aufgelöst oder selbst deklariert – bitte verifizieren).
- **Testkonsole:** PS5 FW 14.42, erreichbar über LAN; aktuell läuft dort wieder der offizielle
  0.7.0-Agent. Die neue Spieledatenbank liegt unter `/data/PS5SaveGuard/gamedb/games.db`; der
  0.7.0-Agent ignoriert sie. Der neue Entwicklungs-Agent wurde vorher bereits live getestet
  (Suche, Details, Icons, `check_reregion`, Compat-Schreiben), ist aber nicht installiert.
- **Backups:** Siehe `BACKUP_FORMAT.md`. Ein Backup ist ein `payload.zip`, das den rohen Inhalt von
  `/user/home/<uid>/savedata_prospero/<TITLE>` (PS5) bzw. `/user/home/<uid>/savedata/<TITLE>` (PS4)
  enthält: **versiegelte/verschlüsselte `sdimg_*`-Images**, bei PS4 zusätzlich `.bin`-Schlüssel.
  **Keine Entschlüsselung, keine Account-/Signaturänderung.** Restore ist nur im selben Profil und
  dieselbe Title-ID erlaubt; vor jedem Restore wird ein `pre_restore`-Backup angelegt; Staging,
  Journal und Rollback liegen unter `/data/PS5SaveGuard/tmp/`.
- **Agent-Module:** u. a. `sg_engine.c` (Backups/Jobs/Restore), `sg_saves.c`, `sg_zip.c`,
  `sg_meta.c`, `sg_gamedb.c/.h` (SQLite-Spieledatenbank + `compat.sqlite`), `sg_rpc.c`, `sg_http.c`.
- **Tests:** Zuletzt `114 tests OK (1 skipped)` (`python -m unittest discover -s tests -t .`).

---

## 2. Was bereits erforscht/umgesetzt ist (nicht doppelt machen)

### 2.1 Offline-Spieledatenbank + Kompatibilitätsgrundlage (fertig, uncommitted)

- Quelle: `andshrew/PlayStation-Titles` (MIT), Snapshot in `gamedb/sources/All_Titles.json.xz`.
- Generator: `tools/gamedb/build_gamedb.py` → `gamedb/saveguard_gamedb.sqlite` (35.532.800 B,
  72.327 Releases, 19.373 kanonische Spiele, 55 Seed-Cover + Platzhalter), Manifest/COVERAGE/Schema.
- Agent-RPCs: `get_gamedb_info`, `search_gamedb`, `get_game_details`, `get_game_variants`,
  `check_reregion`, `set_save_compatibility`, `get_save_compatibilities`, `reload_gamedb`,
  `clear_cover_cache`; `get_games` liefert `db_*`-Felder.
- `check_reregion` liefert für versiegelte SaveGuard-Backups bewusst:
  `transfer_supported:false`, `reason_key:"encrypted_save_container"`. Statuswerte:
  `identical_version`, `confirmed`, `partial`, `unknown`, `incompatible`, `unsupported`.
- `compat.sqlite` ist eine getrennte Nutzer-DB unter `/data/PS5SaveGuard/gamedb/compat.sqlite`;
  DB-Updates dürfen sie nie überschreiben. `confirmed` wird nie automatisch erfunden.
- GUI-Integration für die neue DB fehlt noch vollständig; das ist **nicht** Thema dieser Recherche.

### 2.2 Bisherige Re-Region-Recherche

Vollständig in **`docs/re-region-research.md`** (mit Quellen, Matrix, Entscheidung; Abschnitt 7 =
Sample-Analyse). Kernaussagen:

- **Garlic-Ökosystem** (`earthonion/garlic-savemgr`, `garlic-worker`, `GarlicTransfer`): GPL-3.0.
  Kann PS4/PS5-Saves decrypten, mounten, PFS/PPR neu bauen, verschlüsseln, resignen und
  (mit Einschränkungen) re-regionieren. Nutzt teils Online-Dienste/Worker/API-Keys; lokale
  Varianten benötigen einen Payload auf der PS5. **Nicht MIT-kompatibel einfach übernehmbar.**
- **Apollo Save Tool** (`bucanero/apollo-ps4`): GPL-3.0, PS4-orientiert; decryptet via
  Save-Mount, exportiert/importiert Dateien, passt Account/Title-ID in `param.sfo` an.
- **PS5Library** (`rdiol12/PS5Library`, GPL-3.0) `docs/SAVES.md`: dokumentiert Save-Pfade,
  `savedata.db`/`savedata_prospero_meta`, Account-Bindung, Rohcontainer und den sicheren
  Donor-Save-Ansatz (Ziel-Save zuerst anlegen, nur Nutzdateien übernehmen).
- **`c0w-ar/ps5-sd-tool`** und **`n0llptr/Playstation-5-Save-Mounter`**: GPL-3.0, implementieren
  Save-Mount-/Crypto-Primitive; groß, firmwareabhängig.
- **`m2k7m/re-region-web`**: MIT, patcht in einem bereits **entschlüsselten** ZIP nur die
  Title-ID-Bytes im SFO; kein Decrypt/Mount/Encrypt, kein `chives.json`-Patch.
- **`Latif17/ps5-save-transfer`**: kein erkanntes SPDX-Lizenzfeld, behauptet lokale native
  PS5-Crypto, „PPR Key Oracle“, SFO-Reregion und Re-Encrypt; nicht unabhängig verifiziert,
  **nicht als Designgrundlage oder Codequelle verwenden**, nur als Hinweis auf mögliche Ansätze.
- **Sony:** keine öffentliche Cross-Region-API; Cloud/Data Transfer sind account-gebunden.
  Save-Mount-/Crypto-Funktionen sind keine stabile öffentliche API.

### 2.3 Entschiedene Leitplanken

- Keine Umgehung von kryptografischem/Account-Schutz; keine fremden Keys/Online-Oracles nutzen.
- Originale (Backups, Saves, Quellarchive) werden **nie** verändert; nur Kopien/Staging.
- Vor Schreibvorgängen: Free-Space-Check, atomare Schritte, Journal/Rollback, klare Fehlerpfade.
- Kompatibilität nie erfinden: ein technisch geschriebenes Save ist nicht „vom Spiel akzeptiert“.
- Keine Veröffentlichung ohne explizite Freigabe.

---

## 3. Das entscheidende Sample: PPSA01717 → PPSA01716

Der Nutzer hat am 31.12.2026 zwei **bereits entschlüsselte** PS5-Exporte im Garlic-Format
bereitgestellt und berichtet, dass das re-regionierte Save **problemlos auf die PS5 zurückgespielt
werden konnte**:

- `PPSA01717.zip` (Quelle, EU) und `PPSA01716.zip` (Ziel, US), beide **Need for Speed Unbound**,
  PS5, gleiche Spielgruppe (PSN-Konzept `10001269`), **gleicher Account** (kein Resign).
- Beide ZIPs enthalten 7 `sdimg_*`-Slots mit insgesamt 36 Dateien:
  `PROFILEOPTIONS`, `sce_bu_PROFILEOPTIONS`, `wraps`, `sce_bu_wraps`, `sce_sdmemory`,
  `sce_sdmemory1`, `sce_sdmemory2`.
- **Nur 14 Dateien / 28 Bytes unterscheiden sich**, alle übrigen 22 Dateien (inkl. `keystone`,
  `memory.dat`, `DATA`, `INDEX`, `NAME`) sind byte-identisch:
  - 7× `sce_sys/param.sfo`: je **3 Bytes** = `TITLE_ID` (Offset 2856) plus zwei eingebettete
    Title-ID-Slots im binären 1024-Byte-Feld `PARAMS` (`PARAMS+44`/`title_id_1` und
    `PARAMS+60`/`title_id_2`; geänderte Bytes bei 1680 und 1696).
  - 7× `chives.json`: je **1 Byte** in `"title_id"`.
- **Nicht geändert:** `ACCOUNT_ID`, 96-Byte-`keystone` (alle 7 Slots teilen denselben Keystone;
  Quelle und Ziel identisch), `SAVEDATA_REVISION`, `SAVEDATA_BLOCKS`, `SYSTEM_BLOCKS`,
  `SAVEDATA_DIRECTORY`, `FORMAT=ppr`, `CATEGORY=sd`, `MAINTITLE`, `SUBTITLE`, der 32-Byte-Wert in
  `PARAMS` (`c61e651b…`), sämtliche Game-Daten. Keine spezielle `SAVEDATA_DIRECTORY`-Umbenennung,
  keine `chives.dat`/innere Zusatzschicht in diesem Spiel.
- `chives.json` ist **Host-Metadatum** für Garlic-Export/Import (PFS-Geometrie, Title-ID,
  Save-Format), keine Spiel-Savedatei. Import prüft `chives.json.title_id == param.sfo TITLE_ID`.
  Beispiel-Geometrien: `wraps`/`PROFILEOPTIONS` 544×64 KiB = 35.651.584 B, `pfs.version=2`,
  `mode_raw=13`, `backup_header_count=1`, `fs_ext=0`; `sdmemory`-Slots 320×64 KiB = 20.971.520 B,
  `fs_ext=160`, `savedata_blocks=160`, `system_blocks=160`.
- ZIP-Verpackung (Kompression, Directory-Einträge, Timestamps) unterscheidet sich nur als
  Container-Metadatum, nicht inhaltlich.

**Was das beweist:** Die logische Re-Region dieses **entschlüsselten** PS5-Exports ist metadata-only
(SFO + `chives.json`), und der Restore funktionierte laut Nutzer. **Was es nicht beweist:** Wie man
aus einem **versiegelten** SaveGuard-`sdimg_*`-Image dorthin kommt und wie man das Ergebnis wieder
in ein gültiges, verschlüsseltes, installiertes PS5-Save verwandelt. Genau das ist die Lücke von 1C.

Der PC-Helfer `tools/reregion_sfo.py` setzt diese decrypted-Export-Regeln um (echtes SFO-Layout,
`TITLE_ID` + `PARAMS`, `chives.json`, Multi-Slot-Export/ZIP, Top-Level-Ordner-Rename, DB-Prüfung).
Er reproduziert aus `PPSA01717.zip` ein Archiv, dessen 36 Dateien **alle byte-identisch** zu
`PPSA01716.zip` sind. Details: `docs/re-region-research.md` Abschnitt 7.

---

## 4. Die eigentliche Forschungslücke (Punkt 1C): die fehlende Kette

SaveGuard hat heute **keine** Crypto-/Mount-/PFS-Engine. Für native Re-Region müsste der Agent
(oder ein klar getrennter optionaler Helfer auf der PS5) ungefähr diese Kette beherrschen:

1. **Backup-Kopie bereitstellen:** `payload.zip` lesen, `sdimg_*`-Rohimages in ein temporäres
   Staging-Verzeichnis extrahieren. Original-Backup bleibt unverändert.
2. **Rohimage entschlüsseln/mounten:** Das versiegelte `sdimg_*`-Image (PS5, ggf. mit Keymaterial
   im Image/PS5-Keystore) als PFS lesen und die enthaltenen Dateien + Geometrie gewinnen.
   Unbekannt: Welche Firmware-APIs/Key-Quellen sind nötig? Geht das **ohne** Key-Extraktion nur über
   Console-Save-Mount-Dienste? Welche Rechte braucht der Payload?
3. **Dateien patchen:** `sce_sys/param.sfo` (`TITLE_ID` + beide `PARAMS`-Slots, ggf. weitere
   Vorkommen/`SAVEDATA_DIRECTORY`-Sonderfälle je Spiel) und sonstige Metadaten anpassen. Kein
   `chives.json` im Roh-Backup – das ist nur Garlic-Export-Metadatum.
4. **PFS/PPR neu aufbauen:** aus den gepatchten Dateien wieder ein gültiges Image mit korrekter
   Geometrie bauen. Schwierigkeiten: 64-KiB- vs. 32-KiB-Blöcke, `mode_raw`, Backup-Header,
   modernes CoW/`fs_ext` (z. B. 160), physisches vs. virtuelles SFO/„physical SFO“-Rekonstruktion,
   PFS-Formatter-Flags, Dateigrößen/Allokation, ggf. Copy-on-Write-Konvertierung.
5. **Verschlüsseln/Versiegeln:** Das neue Image muss wieder unter dem richtigen Schlüssel/Account
   versiegelt werden. Kernfrage: Hängt die Bildverschlüsselung nur am Account, an der Title-ID
   (Ziel-Title!) oder an beidem? Braucht man für die Ziel-Title-ID einen gültigen Ziel-Kontext
   (z. B. vorhandenes Ziel-Save/Spiel-Installation)? Was passiert bei gleichem Account vs.
   anderem Account (Resign ist ausdrücklich nicht Teil dieser Forschung)?
6. **Installieren/Registrieren:** Das neue Save muss für den Nutzer unter der Ziel-Title-ID
   sichtbar und vom Spiel/System akzeptiert werden. Optionen: Ziel-Save per Spiel/System anlegen
   (Donor-Save) und überschreiben; `savedata.db`/`savedata_prospero_meta`-Einträge; Save-DB-API;
   Save-Mount; Data-Transfer-Pfad. Unbekannt: Was genau macht ein Save „vorhanden“, welche
   Metadaten (Account, Title-ID, Zeitstempel, Größe, Blockanzahl, Revision) müssen stimmen?
7. **Verifizieren/Rollback:** Nach dem Schreiben lesen, Hash/Dateibestand prüfen, bei Fehler
   Originalzustand wiederherstellen. Erst ein Spielstart/Ingame-Test beweist Akzeptanz.

### Konkrete Forschungsfragen an ChatGPT

Bitte diese Fragen explizit beantworten, jeweils mit **Fakten (Quelle/Commit/Zeile)**,
**Vermutung** oder **unbekannt** markiert:

1. **Technische Machbarkeit auf FW 14.42:** Welche öffentlichen Projekte unterstützen welche
   Firmware, und welche Funktionen sind nachweislich auf 14.42 nutzbar? Gibt es bekannte
   Einschränkungen (Retail/Devkit, PS5 vs. PS5 Pro)?
2. **Crypto-Key-Modell:** Welche Schlüssel/Keys werden für PS5-PPR-Save-Images verwendet? Werden
   sie pro Konsole, Account, Title-ID oder Save erzeugt? Ist Key-Extraktion nötig, oder kann man
   die Save-Mount-/Create-Dienste der Konsole nutzen? **Keine Keys anfordern/veröffentlichen.**
3. **PS5-Save-APIs:** Welche genauen Syscalls/Exports (z. B. `sceFsUfs*`, PPR-Create/Mount,
   SaveData-/Key-Capture-Funktionen – Namen bitte nur nennen, wenn belegt) werden von
   Garlic/ps5-sd-tool/SaveMounter/ps5-save-transfer tatsächlich verwendet? Wie werden sie
   aufgerufen (dynamisch, NID, libkernel, App-Context)? Welche Rechte braucht ein Payload?
4. **PFS/PPR-Format:** Wie liest/erzeugt man ein PPR-Image korrekt? Was bedeuten `pfs.version`,
   `block_size`, `block_count`, `mode_raw`, `backup_header_count`, `fs_ext`? Was ist der
   Unterschied zwischen physischem und virtuellem SFO, und wann ist eine Rekonstruktion nötig?
   Welche Bibliotheken/Formatter gibt es (Lizenz!)?
5. **Installationsweg:** Reicht es, das verschlüsselte `sdimg_*` in
   `/user/home/<uid>/savedata_prospero/<Ziel-Title-ID>/` zu legen, oder muss `savedata.db`
   aktualisiert werden? Braucht man ein existierendes Ziel-Save? Wie funktioniert der
   Donor-Save-Weg? Welche Schritte sind unvermeidlich, welche nicht?
6. **Re-Region-Metadaten:** Reicht für andere Spiele das hier beobachtete Muster (3 SFO-Stellen +
   ggf. `chives.json`) nicht? Welche Sonderfälle sind dokumentiert (`SAVEDATA_DIRECTORY`,
   `CONTENT_ID`, `TITLE`, spielinterne Checksummen/Encryption, `chives.dat`, DLC/Edition/Runtime)?
   Welche Checksummen/Signaturen stecken im SFO `PARAMS` (ist der 32-Byte-Wert ein Hash, und worüber)?
7. **Kompatibilität/Version:** Hängt die Akzeptanz an Save-Revision, Spielversion, Edition oder
   DLC? Gibt es Migrationen? Was kann SaveGuard vorab prüfen (Metadaten), was bleibt Ingame-Test?
8. **Lizenz und Clean Room:** Welche Bausteine sind GPL-3.0 (nicht in MIT-SaveGuard kopierbar)?
   Ist ein Clean-Room-Nachbau anhand öffentlicher Spezifikationen/Beobachtungen realistisch?
   Welche Optionen gibt es (separates GPL-Payload mit IPC? Lizenzwechsel? Genehmigung?)? Bitte
   klar sagen, dass das keine Rechtsberatung ist.
9. **Sicherheits-/Recovery-Risiken:** Was kann schiefgehen (Save-Korruption, unsichtbare Saves,
   Save-DB-Schaden, Boot-/Systemrisiko)? Welche Schutzmaßnahmen sind nötig (nur Kopien,
   `pre_restore`, Free-Space, Journal, SHA-256, Read-only-Test, Dispose-Save)?
10. **Aufwand/Go-No-Go:** Realistischer Aufwand für einen Proof of Concept und für Produktreife;
    welche Teile sind reine Copy-/Metadata-Arbeit, welche brauchen Crypto/Firmware-Reverse-
    Engineering? Gibt es einen legalen, nicht-Online-Weg, der ohne fremde Schlüssel auskommt?
11. **Minimaler Proof of Concept:** Welcher kleinste gefahrlose Test beweist Machbarkeit?
    Vorschlag: (a) versiegeltes Test-Save kopieren, (b) read-only mounten/auflisten, (c) 1:1
    unverändert neu bauen + verschlüsseln und auf einer Wegwerf-Kopie testen, (d) erst danach
    Title-ID-Patch. Welche Schritte/Reihenfolge/welche Abbruchkriterien?

---

## 5. Harte Randbedingungen und No-Gos

- **Keine Originaldaten verändern** (weder Backups noch Saves auf der Konsole des Nutzers).
- **Keine Account-/Krypto-Umgehung**, keine gecrackten Keys, keine Online-Worker/Oracles, keine
  Weitergabe von Account-IDs, Keystones oder Save-Inhalten.
- **Keine GPL-3.0-Codeübernahme** in das MIT-Repo. Quellen dürfen zitiert/analysiert werden;
  Code nicht kopieren, es sei denn, eine ausdrückliche Lizenzentscheidung liegt vor.
- **Keine erfundenen API-Namen, Kompatibilitätsaussagen oder Erfolge.** Unbekanntes als unbekannt
  markieren.
- **Keine Veröffentlichung/Commits** ohne Freigabe des Nutzers.
- Die vorhandenen Sample-ZIPs liegen nur lokal beim Nutzer (`C:\Users\Daniel\Desktop\PPSA01717.zip`,
  `PPSA01716.zip`) und sind **nicht** im Repo. Sie enthalten Account-/Key-nahe Daten; nicht
  hochladen, außer der Nutzer entscheidet das ausdrücklich. Die Analyse in Abschnitt 3 reicht als
  Faktenbasis.

---

## 6. Quellen und Leads

**Lizenzstand am 31.12.2026 (GitHub-API):**

| Projekt | Lizenz | Relevanz |
| --- | --- | --- |
| `earthonion/garlic-savemgr` | GPL-3.0 | PS5 Save decrypt/encrypt/browse, PFS/PPR, `chives.json`-Export |
| `earthonion/garlic-worker` | GPL-3.0 | Save-Engine für GarlicSaves (PS4/PS5), PPR/Crypto |
| `earthonion/GarlicTransfer` | GPL-3.0 | Decrypted ReRegion, Keystone optional/erforderlich, Validierung |
| `c0w-ar/ps5-sd-tool` | GPL-3.0 | Save-Mount/Crypto-Primitive |
| `n0llptr/Playstation-5-Save-Mounter` | GPL-3.0 | Save-Mounter/Crypto |
| `hzhreal/HTOS` | GPL-3.0 | `reregion_write`: `TITLE_ID` + `PARAMS.title_id_1/2` |
| `bucanero/apollo-ps4` | GPL-3.0 | PS4 Save-Manager, Key/Keystone, SFO |
| `rdiol12/PS5Library` | GPL-3.0 | `docs/SAVES.md`: Save-Pfade, `savedata.db`, Donor-Save |
| `m2k7m/re-region-web` | MIT | SFO-Byte-Sweep in decrypted ZIP (kein `chives.json`) |
| `Latif17/ps5-save-transfer` | kein SPDX erkannt | behauptet native PS5-Crypto/„PPR Key Oracle“; unverifiziert |

**Projekt-URLs und konkrete Anknüpfungspunkte:**

1. `https://github.com/earthonion/garlic-savemgr`
   - `src/main.c`: `chives_export_json`, PPR-Create/Geometry, Kommentar
     „chives.json is host-side round-trip metadata, never a game-save file“.
   - `src/CMP/chives.c`, `chives_io.c`, `metadata_layout.c`, `savedata.h`, `ps5param.*`:
     Geometrie, PPR-Create, physisches/virtuelles SFO, CoW/`fs_ext`.
   - Commits u. a. `c8d0032d`, `0653b9a5`, `1df02da7`, `63c79c6b` (Diff-Historie über
     `git.etawen.dev/earthonion/garlic-savemgr` / GitHub).
2. `https://github.com/earthonion/garlic-worker`
   - PS4-/PS5-Save-Pipeline, PPR-Formatter, Key-Handling, SFO-Rebuild, CoW.
3. `https://github.com/earthonion/GarlicTransfer`
   - `README-CMP.txt` und ReRegion-Commits `a0272d9`, `97d2732`: Keystone optional/erforderlich,
     `chives.json.title_id`-Validierung, PPSA-Patch.
4. `https://github.com/hzhreal/HTOS`
   - `utils/orbis.py` `reregion_write`: `ctx.patch_parameter("TITLE_ID", …)`, `PARAMS.title_id_1`,
     `PARAMS.title_id_2`; außerdem SFO-/Save-Handling.
5. `https://github.com/c0w-ar/ps5-sd-tool` und
   `https://github.com/n0llptr/Playstation-5-Save-Mounter`
   - Mount-/Crypto-Primitive, PFS, Firmware-spezifische Aufrufe; GPL-3.0.
6. `https://github.com/rdiol12/PS5Library` → `docs/SAVES.md`
   - Save-Pfade, `savedata.db`/`savedata_prospero_meta`, Account-Bindung, Donor-Save.
7. `https://github.com/Latif17/ps5-save-transfer`
   - Nur als Behauptung prüfen: native PS5-Crypto, PPR Key Oracle, Re-Region/Re-Encrypt,
     Firmware-/Lizenzangaben.
8. `https://github.com/m2k7m/re-region-web`
   - `app.js`: SFO-Parser (Tabelle bei 0x14), Byte-Sweep; kein Decrypt/Encrypt/`chives.json`.
9. `https://github.com/bucanero/apollo-ps4` und ConsoleMods-Wiki
   - PS4-Referenz für Key/Keystone/SFO/Export/Import.
10. `https://github.com/andshrew/PlayStation-Titles` (MIT)
    - nur Titel-/Regionsdatenbank, nicht Save-Crypto.
11. Sony/PS5-Dokumentation: keine öffentliche Cross-Region-API; Data Transfer/Cloud account-gebunden.

**Nützliche Suchbegriffe:** `PS5 save PPR create`, `fs_ext`, `physical_sfo`,
`savedata_blocks`, `system_blocks`, `savedata_prospero`, `sceFsUfs`, `PprCreate`, `chives.json`,
`key_capture`, `PS5 save mount`, `PS5 save resign`, `PPR Key Oracle`, `sdimg_`.

**Hinweis zum lokalen SDK:** `%TEMP%\opencode\opt\ps5-payload-sdk\target\include` enthält nach
unserer Prüfung keine öffentlichen Save-/PFS-Header. Ob Funktionen aus `libkernel`/weiteren Modulen
dynamisch verfügbar sind, muss über die obigen Projekte und ggf. deren Symboldateien recherchiert
werden.

---

## 7. Erwartete Lieferergebnisse von ChatGPT

Bitte als Markdown-Memo strukturieren:

1. **Executive Summary** mit klarer Empfehlung: Go / Conditional Go / No-Go für 1C.
2. **Faktenlage** (mit Quellen-URLs, Commit-Hashes, Dateipfaden; keine unbelegten API-Namen).
3. **End-to-End-Pipeline** (Schritt → konkrete Funktion/API → Inputs/Outputs → Lizenz →
   Risiko → offene Frage). Sichtbar machen, wo Key-Extraktion oder GPL-Code nötig wäre.
4. **Firmware-/Plattform-Matrix**: welche Projekte/Ansätze auf FW 14.42 (und allgemein)
   belegt sind, welche nicht.
5. **Lizenz-/Clean-Room-Analyse** mit Optionen (separates GPL-Payload/IPC, Clean-Room-Neubau,
   Lizenzwechsel, externe Lösung) und klarer Kennzeichnung als Nicht-Rechtsberatung.
6. **Risiko- und Recovery-Konzept** (was kann Save/Save-DB/System beschädigen, wie verhindert
   man das, was ist ein sicherer Test).
7. **Minimaler Proof-of-Concept-Plan**: kleinste Schritte, Abbruchkriterien, benötigte
   Testumgebung (Wegwerf-Save, Firmware, Spiel), messbare Erfolgskriterien.
8. **Aufwandsschätzung** und Liste der Fragen, die der Nutzer entscheiden muss (z. B.
   Lizenzflexibilität, Risikotoleranz, externer lokaler Worker erlaubt?).
9. **Quellenverzeichnis** mit Zugriffsdatum 31.12.2026.

---

## 8. Copy-&-Paste-Startprompt für ChatGPT

> Du bist ein erfahrener Reverse-Engineer/Systemarchitekt für PS5-Homebrew und Save-Formate.
> Lies die angehängte Übergabe `HANDOVER_NATIVE_REREGION_FOR_CHATGPT.md` vollständig. Recherchiere
> gründlich (Web, GitHub-Quellcode, Commits, Issues, Dokumentation) die Frage, ob und wie SaveGuard
> (MIT, PS5-Payload in C, FW 14.42) eine **native** Pipeline zum Re-Regionieren **versiegelter**
> PS5-Saves implementieren könnte: Roh-`sdimg_*`-Image entschlüsseln/mounten, SFO/PARAMS patchen,
> PFS/PPR neu bauen (inkl. CoW/`fs_ext`), wieder verschlüsseln und unter der Ziel-Title-ID
> installieren – ohne Originale zu verändern, ohne Online-Dienste/Keys zu extrahieren und ohne
> GPL-Code in das MIT-Projekt zu kopieren.
>
> Liefere ein entscheidungsreifes Research-Memo mit: Executive Summary (Go / Conditional Go /
> No-Go), belegter Pipeline Schritt für Schritt (konkrete Funktionen/APIs, nur wenn durch Quellen
> belegt), Firmware-Matrix (insbesondere FW 14.42), Crypto-/Key-Modell, PFS-/PPR-Details
> (`mode_raw`, `fs_ext`, physical/virtual SFO), Installations-/Save-DB-Weg, Lizenz-/Clean-Room-
> Optionen (keine Rechtsberatung), Risiken/Recovery, minimalem Proof-of-Concept-Plan und
> Aufwandsschätzung. Markiere jede Aussage als **Fakt (Quelle)**, **Vermutung** oder **unbekannt**.
> Erfinde keine API-Namen oder Kompatibilitätsaussagen. Füge keine Keys/Account-IDs aus dem Sample
> ein und kopiere keinen GPL-Code. Das Sample PPSA01717→PPSA01716 belegt nur den Metadata-Patch
> eines bereits entschlüsselten Exports, nicht die native Crypto-/PFS-Kette.

---

## 9. Wichtigste Dateien im Repo für Rückfragen

- `docs/re-region-research.md` – bisherige Recherche + vollständige Sample-Analyse (Abschnitt 7)
- `docs/gamedb.md` – Datenbank, Agent-APIs, Cover, Grenzen
- `docs/gamedb-test-report.md` – Test-/Arbeitsstand der DB-Entwicklung
- `BACKUP_FORMAT.md` – genauer Aufbau der SaveGuard-Backups und Restore-Regeln
- `ARCHITECTURE.md` – Agent/GUI/HTTP/RPC/Backup-Engine
- `API.md` – JSON-RPC-Methoden inkl. neuer GameDB-/Compat-Methoden
- `KNOWN_ISSUES.md` – Abschnitt 10 zu DB/Re-Region-Grenzen
- `tools/reregion_sfo.py`, `tests/test_reregion_sfo.py` – verifizierter Decrypted-Export-Patch
- `payload/src/sg_engine.c`, `sg_saves.c`, `sg_rpc.c`, `sg_gamedb.c` – Agent-Integrationspunkte
- `payload/build.py`, `installer/build_installer.py` – Build (SDK/LLVM)
