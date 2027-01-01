import json
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import reregion_sfo  # noqa: E402

DB = ROOT / "gamedb" / "saveguard_gamedb.sqlite"


def build_sfo(fields):
    """Build a real-layout PSF/SFO: header, entry table at 0x14, key table, data table."""
    keys = sorted(fields)
    key_table = b""
    offsets = {}
    for k in keys:
        offsets[k] = len(key_table)
        key_table += k.encode("ascii") + b"\x00"
    while (20 + 16 * len(keys) + len(key_table)) % 4:
        key_table += b"\x00"
    data = bytearray()
    entries = []
    for k in keys:
        v = fields[k]
        off = len(data)
        if isinstance(v, str):
            raw = v.encode("utf-8") + b"\x00"
            fmt, max_len = 0x0204, len(raw)
        elif isinstance(v, int):
            raw = struct.pack("<I", v)
            fmt, max_len = 0x0404, 4
        elif isinstance(v, bytes):
            raw = v
            fmt, max_len = 0x0004, len(v)
        else:
            raise TypeError(type(v))
        data += raw
        entries.append((offsets[k], fmt, len(raw), max_len, off))
    key_off = 20 + 16 * len(entries)
    data_off = key_off + len(key_table)
    header = struct.pack("<4sIIII", b"\x00PSF", 0x00000101, key_off, data_off, len(entries))
    table = b"".join(struct.pack("<HHIII", *e) for e in entries)
    return header + table + key_table + bytes(data)


def ps5_params(title_id: str, marker: int = 0) -> bytes:
    """A 1024-byte PARAMS field shaped like the PPSA01717 sample (two title-ID slots)."""
    buf = bytearray(1024)
    buf[36:40] = struct.pack("<I", 0x60F2F405)
    buf[40:44] = struct.pack("<I", 1)
    buf[44:56] = title_id.encode("ascii") + b"\x00" * 3
    buf[60:72] = title_id.encode("ascii") + b"\x00" * 3
    buf[76:80] = struct.pack("<I", marker)
    return bytes(buf)


def chives_json(title_id: str, directory: str = "wraps") -> bytes:
    text = (
        '{\n'
        '  "schema_version": 1,\n'
        '  "platform": "PS5",\n'
        f'  "title_id": "{title_id}",\n'
        f'  "save_directory": "{directory}",\n'
        '  "save_format": "ppr",\n'
        '  "sfo": {"savedata_blocks": 544, "system_blocks": 0}\n'
        '}\n'
    )
    return text.encode("utf-8")


@unittest.skipUnless(DB.is_file(), "generated game database not built")
class ReregionSfoTests(unittest.TestCase):
    def test_patches_title_id_everywhere_length_preserving(self):
        src = "CUSA16194"
        tgt = "CUSA16195"
        sfo = build_sfo({
            "TITLE_ID": src,
            "SAVEDATA_DIRECTORY": src,
            "CONTENT_ID": f"EP4001-{src}_00-FULLGAME00000000",
            "PARAMS": 0x12345678,
            "TITLE": "DIRT 5",
        })
        patched, info = reregion_sfo.patch_param_sfo(sfo, tgt, DB)
        self.assertEqual(len(patched), len(sfo))
        self.assertEqual(info["occurrences_patched"], 3)
        self.assertEqual(info["source"]["platform"], "PS4")
        self.assertEqual(info["target"]["region"], "US")
        fields = {e["key"]: e["value"] for e in reregion_sfo.parse_sfo(patched)["entries"]}
        self.assertEqual(fields["TITLE_ID"], tgt)
        self.assertEqual(fields["SAVEDATA_DIRECTORY"], tgt)
        self.assertEqual(fields["CONTENT_ID"], f"EP4001-{tgt}_00-FULLGAME00000000")
        self.assertEqual(fields["PARAMS"], 0x12345678)
        self.assertEqual(fields["TITLE"], "DIRT 5")
        self.assertNotIn(src.encode(), patched)

    def test_real_ps5_layout_patches_title_id_and_both_params_slots(self):
        # Real PS5 SFO shape: table at 0x14, TITLE_ID plus two copies inside binary PARAMS.
        sfo = build_sfo({
            "ACCOUNT_ID": bytes.fromhex("0011223344556677"),
            "CATEGORY": "sd",
            "FORMAT": "ppr",
            "PARAMS": ps5_params("PPSA01717"),
            "SAVEDATA_DIRECTORY": "wraps",
            "TITLE_ID": "PPSA01717",
        })
        # Sanity: the real table location is 0x14, not the end of the file.
        self.assertEqual(reregion_sfo.parse_sfo(sfo)["key_table"], 20 + 16 * 6)
        patched, info = reregion_sfo.patch_param_sfo(sfo, "PPSA01716", DB)
        self.assertEqual(len(patched), len(sfo))
        self.assertEqual(info["occurrences_patched"], 3)
        self.assertEqual(info["source"]["game_id"], info["target"]["game_id"])
        self.assertEqual(info["source"]["name"], "Need for Speed Unbound")
        self.assertEqual(info["source"]["region"], "EU")
        self.assertEqual(info["target"]["region"], "US")
        fields = {e["key"]: e["value"] for e in reregion_sfo.parse_sfo(patched)["entries"]}
        self.assertEqual(fields["TITLE_ID"], "PPSA01716")
        self.assertEqual(fields["PARAMS"], ps5_params("PPSA01716"))
        self.assertEqual(fields["SAVEDATA_DIRECTORY"], "wraps")
        self.assertEqual(fields["ACCOUNT_ID"], bytes.fromhex("0011223344556677"))
        self.assertNotIn(b"PPSA01717", patched)
        # Only the 3 Title-ID bytes differ for this 7 -> 6 rename.
        self.assertEqual(sum(1 for a, b in zip(sfo, patched) if a != b), 3)

    def test_rejects_other_game_platform_mismatch_and_identical(self):
        sfo = build_sfo({"TITLE_ID": "CUSA16194", "SAVEDATA_DIRECTORY": "CUSA16194"})
        with self.assertRaisesRegex(ValueError, "same canonical game"):
            reregion_sfo.patch_param_sfo(sfo, "CUSA00001", DB)
        with self.assertRaisesRegex(ValueError, "cross-platform"):
            reregion_sfo.patch_param_sfo(sfo, "PPSA01450", DB)
        with self.assertRaisesRegex(ValueError, "identical"):
            reregion_sfo.patch_param_sfo(sfo, "CUSA16194", DB)
        with self.assertRaisesRegex(ValueError, "not found"):
            reregion_sfo.patch_param_sfo(sfo, "CUSA99999", DB)

    def test_rejects_invalid_sfo_and_missing_fields(self):
        with self.assertRaisesRegex(ValueError, "not a PSF"):
            reregion_sfo.patch_param_sfo(b"not an sfo", "CUSA16195", DB)
        sfo = build_sfo({"TITLE": "no id"})
        with self.assertRaisesRegex(ValueError, "TITLE_ID"):
            reregion_sfo.patch_param_sfo(sfo, "CUSA16195", DB)

    def test_requires_same_platform_and_game_without_db(self):
        # Without a database the structural checks still apply.
        sfo = build_sfo({"TITLE_ID": "CUSA16194", "SAVEDATA_DIRECTORY": "CUSA16194"})
        patched, info = reregion_sfo.patch_param_sfo(sfo, "CUSA99998", None)
        self.assertEqual(info["occurrences_patched"], 2)
        self.assertEqual(info["source"], None)
        self.assertNotEqual(patched, sfo)

    def test_chives_json_patches_only_title_id(self):
        original = chives_json("PPSA01717")
        patched, info = reregion_sfo.patch_chives_json(original, "PPSA01716", "PPSA01717")
        self.assertEqual(len(patched), len(original))
        self.assertEqual(sum(1 for a, b in zip(original, patched) if a != b), 1)
        self.assertEqual(json.loads(patched)["title_id"], "PPSA01716")
        self.assertEqual(json.loads(patched)["save_directory"], "wraps")
        self.assertEqual(info["source_title_id"], "PPSA01717")
        with self.assertRaisesRegex(ValueError, "does not match param.sfo"):
            reregion_sfo.patch_chives_json(original, "PPSA01716", "PPSA01234")
        with self.assertRaisesRegex(ValueError, "cross-platform"):
            reregion_sfo.patch_chives_json(original, "CUSA16195", "PPSA01717")

    def _make_export_tree(self, root: Path) -> None:
        for slot, directory, marker in (("sdimg_wraps", "wraps", 34), ("sdimg_sce_sdmemory", "sce_sdmemory", 1)):
            slot_dir = root / slot
            (slot_dir / "sce_sys").mkdir(parents=True)
            sfo = build_sfo({
                "ACCOUNT_ID": bytes.fromhex("0011223344556677"),
                "FORMAT": "ppr",
                "PARAMS": ps5_params("PPSA01717", marker),
                "SAVEDATA_DIRECTORY": directory,
                "TITLE_ID": "PPSA01717",
            })
            (slot_dir / "sce_sys" / "param.sfo").write_bytes(sfo)
            (slot_dir / "sce_sys" / "keystone").write_bytes(b"keystone-test-material")
            (slot_dir / "chives.json").write_bytes(chives_json("PPSA01717", directory))
            (slot_dir / "DATA").write_bytes(b"game-data-" + slot.encode())
        (root / "notes.txt").write_text("keep me", encoding="utf-8")

    def test_patches_decrypted_export_zip_and_renames_folder(self):
        with tempfile.TemporaryDirectory() as td:
            temp = Path(td)
            src_root = temp / "PPSA01717"
            self._make_export_tree(src_root)
            src_zip = temp / "PPSA01717_saves_dec.zip"
            with zipfile.ZipFile(src_zip, "w", zipfile.ZIP_STORED) as zf:
                zf.writestr("PPSA01717/", b"")
                for p in sorted(src_root.rglob("*")):
                    if p.is_file():
                        zf.write(p, "PPSA01717/" + p.relative_to(src_root).as_posix())
            src_sha = __import__("hashlib").sha256(src_zip.read_bytes()).hexdigest()
            out_zip = temp / "PPSA01716_saves_dec.zip"
            summary = reregion_sfo.patch_decrypted_export_zip(src_zip, out_zip, "PPSA01716", DB)
            self.assertTrue(summary["ok"])
            self.assertEqual(summary["saves_patched"], 2)
            self.assertEqual(summary["source_title_id"], "PPSA01717")
            self.assertEqual(summary["target_title_id"], "PPSA01716")
            self.assertEqual(summary["zip_prefix"], "PPSA01716")
            self.assertEqual(__import__("hashlib").sha256(src_zip.read_bytes()).hexdigest(), src_sha)
            with zipfile.ZipFile(out_zip) as zf:
                names = {i.filename for i in zf.infolist() if not i.is_dir()}
                self.assertIn("PPSA01716/notes.txt", names)
                self.assertIn("PPSA01716/sdimg_wraps/DATA", names)
                self.assertFalse(any(n.startswith("PPSA01717/") for n in names))
                for slot in ("sdimg_wraps", "sdimg_sce_sdmemory"):
                    self.assertEqual(zf.read(f"PPSA01716/{slot}/sce_sys/keystone"), b"keystone-test-material")
                    self.assertEqual(zf.read(f"PPSA01716/{slot}/DATA"), b"game-data-" + slot.encode())
                    sfo = zf.read(f"PPSA01716/{slot}/sce_sys/param.sfo")
                    self.assertNotIn(b"PPSA01717", sfo)
                    fields = {e["key"]: e["value"] for e in reregion_sfo.parse_sfo(sfo)["entries"]}
                    self.assertEqual(fields["TITLE_ID"], "PPSA01716")
                    self.assertIn(b"PPSA01716", fields["PARAMS"])
                    chives = json.loads(zf.read(f"PPSA01716/{slot}/chives.json"))
                    self.assertEqual(chives["title_id"], "PPSA01716")
                self.assertEqual(zf.read("PPSA01716/notes.txt"), b"keep me")
            # Rejects existing output and does not touch source.
            with self.assertRaisesRegex(ValueError, "already exists"):
                reregion_sfo.patch_decrypted_export_zip(src_zip, out_zip, "PPSA01716", DB)

    def test_single_slot_folder_patch_and_output_guard(self):
        with tempfile.TemporaryDirectory() as td:
            temp = Path(td)
            export = temp / "PPSA01717"
            self._make_export_tree(export)
            slot = export / "sdimg_wraps"
            out = temp / "patched_slot"
            info = reregion_sfo.patch_save_folder(slot, out, "PPSA01716", DB)
            self.assertEqual(info["save_name"], "sdimg_wraps")
            self.assertEqual(info["files_changed"], ["sce_sys/param.sfo", "chives.json"])
            self.assertEqual(json.loads((out / "chives.json").read_text(encoding="utf-8"))["title_id"], "PPSA01716")
            self.assertNotIn(b"PPSA01717", (out / "sce_sys" / "param.sfo").read_bytes())
            self.assertEqual((out / "DATA").read_bytes(), (slot / "DATA").read_bytes())
            # Refuse outputs inside the source tree.
            with self.assertRaisesRegex(ValueError, "inside the source"):
                reregion_sfo.patch_save_folder(slot, slot / "nested", "PPSA01716", DB)
            with self.assertRaisesRegex(ValueError, "inside the source"):
                reregion_sfo.patch_decrypted_export(export, export / "PPSA01716", "PPSA01716", DB)

    def test_rejects_mixed_source_titles_in_export(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "PPSA01717"
            self._make_export_tree(root)
            other = root / "sdimg_extra"
            (other / "sce_sys").mkdir(parents=True)
            (other / "sce_sys" / "param.sfo").write_bytes(build_sfo({"TITLE_ID": "PPSA01284"}))
            with self.assertRaisesRegex(ValueError, "same canonical game"):
                reregion_sfo.patch_decrypted_export(root, Path(td) / "PPSA01716", "PPSA01716", DB)


if __name__ == "__main__":
    unittest.main()
