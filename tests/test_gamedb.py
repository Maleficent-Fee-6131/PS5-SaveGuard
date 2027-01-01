import json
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

    def test_source_snapshot_license_present(self):
        self.assertTrue((ROOT / "gamedb" / "sources" / "All_Titles.json.xz").is_file())
        lic = (ROOT / "gamedb" / "sources" / "PlayStation-Titles-LICENSE.txt").read_text(encoding="utf-8")
        self.assertIn("MIT License", lic)


if __name__ == "__main__":
    unittest.main()
