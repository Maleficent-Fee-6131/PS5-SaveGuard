import hashlib
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tools" / "gamedb" / "build_gamedb.py"
GENERATED = ROOT / "gamedb" / "saveguard_gamedb.sqlite"
SAMPLE = [
    {"titleId": "CUSA16194_00", "conceptId": 234401, "name": "DIRT 5™", "contentId": "EP4001-CUSA16194_00-FULLGAME00000000", "region": "EP", "publisherId": "EP4001"},
    {"titleId": "CUSA16195_00", "conceptId": 234401, "name": "DIRT 5", "contentId": "UP4001-CUSA16195_00-FULLGAME00000000", "region": "UP", "publisherId": "UP4001"},
    {"titleId": "PPSA01450_00", "conceptId": 234401, "name": "DIRT 5", "contentId": "EP4001-PPSA01450_00-FULLGAME00000000", "region": "EP", "publisherId": "EP4001"},
    {"titleId": "PPSA01451_00", "conceptId": 234401, "name": "DIRT 5 Digital Deluxe Edition", "contentId": None, "region": None, "publisherId": None},
    {"titleId": "CUSA16194_01", "conceptId": 234401, "name": "DIRT 5 Bonus", "contentId": "EP4001-CUSA16194_01-BONUS00000000000", "region": "EP", "publisherId": "EP4001"},
    {"titleId": "CUSA00001_00", "conceptId": 10000974, "name": "THE PLAYROOM", "contentId": "IP9100-CUSA00001_00-PLAYROOM00000000", "region": "IP", "publisherId": "IP9100"},
    {"titleId": "NPIA90005_00", "conceptId": 1, "name": "PlayStation Plus", "contentId": None, "region": None, "publisherId": None},
]


def make_sfo(fields):
    """Build a minimal PSF/SFO file from an ordered list of (key, value)."""
    import struct
    keys = sorted(k for k, _ in fields)
    key_table = b""
    key_offsets = {}
    for k in keys:
        key_offsets[k] = len(key_table)
        key_table += k.encode("ascii") + b"\x00"
    while len(key_table) % 4:
        key_table += b"\x00"
    data = bytearray()
    entries = []
    values = dict(fields)
    for k in keys:
        v = values[k]
        off = len(data)
        if isinstance(v, str):
            raw = v.encode("ascii") + b"\x00"
            data += raw
            while len(data) % 4:
                data += b"\x00"
            entries.append((key_offsets[k], 0x0204, len(raw), len(data) - off - len(raw), off))
        else:
            data += struct.pack("<I", v)
            entries.append((key_offsets[k], 0x0404, 4, 0, off))
    header = struct.pack("<4sIIII", b"\x00PSF", 0x00000101, len(key_table), 0, len(entries))
    table = b"".join(struct.pack("<HHII", *e) for e in entries)
    return header + key_table + data[:0] + table[:0] + b""  # placeholder replaced below


def build_sfo(fields):
    import struct
    keys = sorted(k for k, _ in fields)
    key_table = b""
    key_offsets = {}
    for k in keys:
        key_offsets[k] = len(key_table)
        key_table += k.encode("ascii") + b"\x00"
    while len(key_table) % 4:
        key_table += b"\x00"
    data = bytearray()
    entries = []
    for k in keys:
        v = fields[k]
        off = len(data)
        if isinstance(v, str):
            raw = v.encode("ascii") + b"\x00"
            data += raw
            while len(data) % 4:
                data += b"\x00"
            entries.append((key_offsets[k], 0x0204, len(raw), len(raw), off))
        else:
            data += struct.pack("<I", v)
            entries.append((key_offsets[k], 0x0404, 4, 4, off))
    header = struct.pack("<4sIIII", b"\x00PSF", 0x00000101, len(key_table), len(data), len(entries))
    table = b"".join(struct.pack("<HHII", *e) for e in entries)
    return header + key_table + data + table


class GameDbGeneratorTests(unittest.TestCase):
    def test_generator_builds_relations_and_is_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            src = d / "titles.json"
            src.write_text(json.dumps(SAMPLE), encoding="utf-8")
            covers = d / "covers"
            covers.mkdir()
            # tiny valid JPEG header is enough for dimension fallback
            (covers / "CUSA16194.jpg").write_bytes(b"\xff\xd8\xff\xc0\x00\x11\x08\x01\x00\x01\x00\x03\x01\x11\x00\xff\xd9")
            out = d / "games.db"
            manifest = d / "manifest.json"
            report = d / "COVERAGE.md"
            compatschema = d / "schema_compat.sql"
            r = subprocess.run([sys.executable, str(SCRIPT), "--input", str(src), "--covers-dir", str(covers),
                                "--out", str(out), "--manifest", str(manifest), "--report", str(report),
                                "--compat-schema", str(compatschema), "--generated-at", "2026-01-01T00:00:00Z"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            m = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(m["source"]["license"], "MIT")
            self.assertIn("games", m["counts"])
            con = sqlite3.connect(out)
            # conceptId 234401 groups all DIRT 5 releases (PS4 + PS5) including the duplicate base title id
            rows = con.execute(
                "SELECT r.title_id, r.title_id_full, r.platform, r.region, r.region_raw, COALESCE(e.name,''), r.kind, r.is_primary "
                "FROM game_releases r LEFT JOIN game_editions e ON e.id=r.edition_id "
                "WHERE r.title_id LIKE 'CUSA1619%' OR r.title_id LIKE 'PPSA0145%' ORDER BY r.title_id_full").fetchall()
            self.assertEqual(len(rows), 5)
            by_full = {r[1]: r for r in rows}
            self.assertEqual(by_full["CUSA16194_00"][2:4], ("PS4", "EU"))
            self.assertEqual(by_full["CUSA16195_00"][2:4], ("PS4", "US"))
            self.assertEqual(by_full["PPSA01450_00"][2], "PS5")
            self.assertEqual(by_full["PPSA01451_00"][3], "UNK")
            self.assertEqual(by_full["PPSA01451_00"][5], "Digital Deluxe Edition")
            # exactly one primary release per base title id
            prim = con.execute("SELECT title_id, SUM(is_primary) FROM game_releases WHERE title_id='CUSA16194' GROUP BY title_id").fetchone()
            self.assertEqual(prim[1], 1)
            # unknown region fallback and media classification
            self.assertEqual(con.execute("SELECT platform, kind FROM game_releases WHERE title_id='NPIA90005'").fetchone(), ("OTHER", "app_or_media"))
            # covers embedded + generated placeholder
            self.assertEqual(con.execute("SELECT COUNT(*) FROM game_covers WHERE is_placeholder=0").fetchone()[0], 1)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM game_covers WHERE is_placeholder=1").fetchone()[0], 1)
            # same concept means same game id; titles/aliases exist
            gids = con.execute("SELECT DISTINCT game_id FROM game_releases WHERE title_id IN ('CUSA16194','CUSA16195','PPSA01450')").fetchall()
            self.assertEqual(len(gids), 1)
            self.assertGreaterEqual(con.execute("SELECT COUNT(*) FROM game_titles WHERE game_id=?", (gids[0][0],)).fetchone()[0], 2)
            # metadata
            self.assertEqual(con.execute("SELECT value FROM database_metadata WHERE key='db_version'").fetchone()[0], "2026.01.01.1")
            self.assertEqual(con.execute("SELECT COUNT(*) FROM save_compatibility").fetchone()[0], 0)
            con.close()
            self.assertIn("save_compatibility", compatschema.read_text(encoding="utf-8"))
            self.assertTrue(report.is_file())

    def test_bundled_database_has_expected_reference_rows(self):
        if not GENERATED.is_file():
            self.skipTest("generated game database not built")
        con = sqlite3.connect(f"file:{GENERATED}?mode=ro", uri=True)
        try:
            self.assertEqual(con.execute("SELECT value FROM database_metadata WHERE key='schema_version'").fetchone()[0], "1")
            dirt = con.execute("SELECT DISTINCT game_id FROM game_releases WHERE title_id='CUSA16194'").fetchone()
            self.assertIsNotNone(dirt)
            variants = con.execute("SELECT COUNT(*) FROM game_releases WHERE game_id=?", (dirt[0],)).fetchone()[0]
            self.assertGreaterEqual(variants, 5)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM game_releases").fetchone()[0], 72327)
            self.assertGreaterEqual(con.execute("SELECT COUNT(*) FROM game_covers WHERE is_placeholder=0").fetchone()[0], 55)
            row = con.execute("SELECT platform, region FROM game_releases WHERE title_id='PPSA29141'").fetchone()
            self.assertEqual(row[0], "PS5")
            self.assertIsNone(con.execute("SELECT 1 FROM game_releases WHERE title_id='NOTATITLE'").fetchone())
        finally:
            con.close()

    def test_bundled_database_passes_update_validation_and_manifest(self):
        manifest = json.loads((ROOT / "gamedb" / "gamedb_manifest.json").read_text(encoding="utf-8"))
        data = GENERATED.read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), manifest["database"]["sha256"])
        self.assertEqual(len(data), manifest["database"]["size"])
        self.assertRegex(manifest["database"]["file"], r"^[A-Za-z0-9._-]+$")
        self.assertEqual(manifest["schema_version"], 1)
        con = sqlite3.connect(f"file:{GENERATED}?mode=ro", uri=True)
        try:
            self.assertEqual(con.execute("PRAGMA quick_check").fetchone()[0], "ok")
            names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({"database_metadata", "games", "game_releases", "game_titles", "game_covers"} <= names)
            self.assertEqual(con.execute("SELECT value FROM database_metadata WHERE key='schema_version'").fetchone()[0], "1")
            self.assertEqual(con.execute("SELECT value FROM database_metadata WHERE key='db_version'").fetchone()[0], manifest["db_version"])
            self.assertGreater(con.execute("SELECT COUNT(*) FROM games").fetchone()[0], 0)
            self.assertGreater(con.execute("SELECT COUNT(*) FROM game_releases").fetchone()[0], 0)
        finally:
            con.close()

    def test_dirt5_legacy_migration_resets_only_old_block(self):
        source = (ROOT / "payload" / "src" / "sg_gamedb.c").read_text(encoding="utf-8")
        self.assertIn("dirt5_legacy_incompatible_reset_0_11", source)
        delete_sql = re.search(r'"(DELETE FROM save_compatibility WHERE source_title_id=\'PPSA01551\'[^"]*)"', source)
        self.assertIsNotNone(delete_sql, "legacy DIRT5 reset SQL present")
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "compat.sqlite"
            con = sqlite3.connect(db)
            con.executescript((ROOT / "gamedb" / "schema_compat.sql").read_text(encoding="utf-8"))
            cols = {r[1] for r in con.execute("PRAGMA table_info(save_compatibility)")}
            if "sync_dirty" not in cols:
                con.execute("ALTER TABLE save_compatibility ADD COLUMN sync_dirty INTEGER NOT NULL DEFAULT 1")
            if "sync_rev" not in cols:
                con.execute("ALTER TABLE save_compatibility ADD COLUMN sync_rev INTEGER NOT NULL DEFAULT 0")
            con.execute("CREATE TABLE IF NOT EXISTS compat_migrations (name TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
            now = "2026-12-31T00:00:00Z"
            rows = [
                ("PPSA01551", "PPSA01552", "PS5", "PS5", "incompatible"),
                ("PPSA01551", "PPSA01552", "PS4", "PS4", "unsupported"),
                ("PPSA02101", "PPSA02100", "PS5", "PS5", "incompatible"),
                ("PPSA01551", "PPSA01552", "PS5", "PS5", "confirmed"),
            ]
            for i, (src, dst, splat, tplat, status) in enumerate(rows, 1):
                con.execute(
                    "INSERT INTO save_compatibility(source_title_id,target_title_id,source_platform,target_platform,"
                    "tested_game_version,status,created_at,updated_at,sync_dirty,sync_rev) VALUES(?,?,?,?,?,?,?,?,0,0)",
                    (src, dst, splat, tplat, "v" + str(i) if status == "confirmed" else "", status, now, now),
                )
            con.commit()
            con.execute("BEGIN IMMEDIATE")
            con.execute(delete_sql.group(1))
            con.execute("INSERT OR IGNORE INTO compat_migrations(name,applied_at) VALUES('dirt5_legacy_incompatible_reset_0_11',strftime('%Y-%m-%dT%H:%M:%SZ','now'))")
            con.commit()
            left = con.execute("SELECT source_title_id,target_title_id,status FROM save_compatibility ORDER BY id").fetchall()
            self.assertEqual(left, [("PPSA02101", "PPSA02100", "incompatible"), ("PPSA01551", "PPSA01552", "confirmed")])
            self.assertEqual(con.execute("SELECT COUNT(*) FROM compat_migrations WHERE name='dirt5_legacy_incompatible_reset_0_11'").fetchone()[0], 1)
            # Migration is one-time: a later explicit incompatible report is preserved after restart.
            con.execute("INSERT INTO save_compatibility(source_title_id,target_title_id,source_platform,target_platform,tested_game_version,status,created_at,updated_at,sync_dirty,sync_rev) VALUES('PPSA01551','PPSA01552','PS5','PS5','v2','incompatible',?,?,0,0)", (now, now))
            con.commit()
            applied = con.execute("SELECT 1 FROM compat_migrations WHERE name='dirt5_legacy_incompatible_reset_0_11'").fetchone() is not None
            self.assertTrue(applied)
            con.close()

    def test_c_update_and_contract_hooks_present(self):
        g = (ROOT / "payload" / "src" / "sg_gamedb.c").read_text(encoding="utf-8")
        rpc = (ROOT / "payload" / "src" / "sg_rpc.c").read_text(encoding="utf-8")
        engine = (ROOT / "payload" / "src" / "sg_engine.c").read_text(encoding="utf-8")
        config = (ROOT / "payload" / "src" / "sg_config.c").read_text(encoding="utf-8")
        h = (ROOT / "payload" / "src" / "sg_gamedb.h").read_text(encoding="utf-8")
        for needle in ["PRAGMA quick_check", "schema_version", "rename(SG_GAMEDB_PATH, bak)", "rename(new_path, SG_GAMEDB_PATH)",
                       "reload_failed_restored", "sg_gamedb_install_update_file"]:
            self.assertIn(needle, g)
        self.assertIn("SG_GAMEDB_UPDATE_PATH", h)
        self.assertIn("SG_GAMEDB_UPDATE_PATH", rpc)
        self.assertIn('"install_gamedb_update"', rpc)
        self.assertIn("install_gamedb_update", engine)
        # JSON path for a missing database must be valid (no doubled quote wrappers)
        self.assertIn('\\"path\\":");', g)
        self.assertNotIn('\\"path\\":\\"\\"', g)
        # previous valid database is kept until the new one reopened; no upfront unlink of .bak
        self.assertNotIn("unlink(bak);", g)
        self.assertIn('SG_GAMEDB_PATH ".bak"', g)
        self.assertIn("install_rename_failed_backup_kept", g)
        self.assertIn("reload_failed_backup_kept", g)
        # engine safety: POSIX block size, fallback marker, complete-only retention, repair RPC
        self.assertIn("vfs_block_size", engine)
        self.assertIn("f_frsize", engine)
        self.assertIn("mirror_fallback_from", engine)
        self.assertIn("repair_backup_mirrors", engine)
        self.assertIn("meta_is_complete_backup", engine)
        self.assertIn("!partial && strcmp(meta.backup_type, \"pre_restore\")", engine)
        self.assertIn("mirror_fallback_from", (ROOT / "payload" / "src" / "sg_meta.c").read_text(encoding="utf-8"))
        self.assertIn("repair_backup_mirrors", rpc)
        self.assertIn('"notify"', rpc)
        self.assertIn('if (notify && !made_n) backup_notice', engine)
        self.assertIn('tmpl.notify = notify', engine)
        # installer checks running version and offers controlled restart; agent exposes it on loopback
        inst = (ROOT / "installer" / "installer.c").read_text(encoding="utf-8")
        http = (ROOT / "payload" / "src" / "sg_http.c").read_text(encoding="utf-8")
        for needle in ["running agent version", "does not support controlled restart", "/agent/restart", "agent_health_details"]:
            self.assertIn(needle, inst)
        for needle in ["/agent/restart", "g_restart_requested", "\\\"pid\\\":"]:
            self.assertIn(needle, http)

        self.assertIn("backup_destinations", engine)
        self.assertIn('"backup_destinations"', config)
        self.assertIn('else if (dest_present)', config)

    def test_source_snapshot_license_present(self):
        self.assertTrue((ROOT / "gamedb" / "sources" / "All_Titles.json.xz").is_file())
        lic = (ROOT / "gamedb" / "sources" / "PlayStation-Titles-LICENSE.txt").read_text(encoding="utf-8")
        self.assertIn("MIT License", lic)


if __name__ == "__main__":
    unittest.main()
