import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import prepare_release  # noqa: E402

from saveguard import version  # noqa: E402
from saveguard.config import DEFAULT_CONFIG  # noqa: E402

GITHUB_LATEST = "https://api.github.com/repos/Maleficent-Fee-6131/PS5-SaveGuard/releases/latest"


class ReleaseAssetTests(unittest.TestCase):
    def test_verify_only_accepts_matching_release_assets(self):
        # verify() only checks that the listed sums match the files; the full asset set
        # is checked by requiring the expected names.
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            names = [
                "PS5-SaveGuard.exfat",
                "saveguard_installer.elf",
                f"PS5-SaveGuard-{prepare_release.VERSION}-source.zip",
            ]
            lines = []
            for name in names:
                data = ("content of " + name).encode()
                (d / name).write_bytes(data)
                lines.append(f"{hashlib.sha256(data).hexdigest()}  {name}")
            (d / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="ascii")
            self.assertEqual(prepare_release.verify(d), 0)
            extra = d / f"PS5-SaveGuard-{prepare_release.VERSION}-full-dev-snapshot.zip"
            extra.touch()
            self.assertEqual(prepare_release.verify(d), 1)
            self.assertEqual(prepare_release.prepare(d), 1)
            self.assertTrue(extra.exists())
            extra.unlink()
            # a wrong checksum for one asset fails verification
            (d / "saveguard_installer.elf").write_bytes(b"tampered")
            self.assertEqual(prepare_release.verify(d), 1)

    def test_verify_rejects_missing_asset_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "SHA256SUMS.txt").write_text("0" * 64 + "  PS5-SaveGuard.exfat\n", encoding="ascii")
            self.assertEqual(prepare_release.verify(d), 1)

    def test_parse_sums(self):
        text = "AB" * 32 + "  PS5-SaveGuard.exfat\n\n" + "cd" * 32 + "  saveguard_agent.elf\n"
        sums = prepare_release.parse_sums(text)
        self.assertEqual(sums["PS5-SaveGuard.exfat"], "ab" * 32)
        self.assertEqual(sums["saveguard_agent.elf"], "cd" * 32)
        with self.assertRaises(ValueError):
            prepare_release.parse_sums("not a checksum line")

    def test_source_and_snapshot_filters(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text("x", encoding="utf-8")
            (root / "VERSION").write_text("1.2.3", encoding="ascii")
            (root / "gui-fixes-v0.5.0").mkdir()
            (root / "gui-fixes-v0.5.0" / "build_gui_fix5.py").write_text("x", encoding="utf-8")
            (root / "gui-fixes-v0.5.0" / "PS5_SaveGuard_GUI_v1.2.3_Motion.exfat").write_bytes(b"img")
            (root / "gui-fixes-v0.3.0").mkdir()
            (root / "gui-fixes-v0.3.0" / "base.exfat").write_bytes(b"old")
            (root / "gui-fixes-v0.3.0" / "notes.txt").write_text("old", encoding="utf-8")
            (root / "__pycache__").mkdir()
            (root / "__pycache__" / "x.pyc").write_bytes(b"x")
            (root / "old.zip").write_bytes(b"z")
            source = root / "source.zip"
            snapshot = root / "snapshot.zip"
            prepare_release._write_zip(source, root, "prefix", prepare_release.SOURCE_EXCLUDED_DIRS, prepare_release.SOURCE_EXCLUDED_SUFFIXES)
            # snapshot keeps the exfat images (recovery) but skips zip files and caches
            prepare_release._write_zip(snapshot, root, "prefix", prepare_release.ALWAYS_EXCLUDED_DIRS, (".pyc", ".zip"))
            with zipfile.ZipFile(source) as zf:
                src = set(zf.namelist())
            with zipfile.ZipFile(snapshot) as zf:
                snap = set(zf.namelist())
            self.assertIn("prefix/README.md", src)
            self.assertIn("prefix/VERSION", src)
            self.assertIn("prefix/gui-fixes-v0.5.0/build_gui_fix5.py", src)
            self.assertNotIn("prefix/gui-fixes-v0.5.0/PS5_SaveGuard_GUI_v1.2.3_Motion.exfat", src)
            self.assertNotIn("prefix/gui-fixes-v0.3.0/notes.txt", src)
            self.assertNotIn("prefix/old.zip", src)
            self.assertNotIn("prefix/__pycache__/x.pyc", src)
            self.assertIn("prefix/gui-fixes-v0.5.0/PS5_SaveGuard_GUI_v1.2.3_Motion.exfat", snap)
            self.assertIn("prefix/gui-fixes-v0.3.0/notes.txt", snap)
            self.assertNotIn("prefix/source.zip", snap)
            self.assertNotIn("prefix/snapshot.zip", snap)
            self.assertNotIn("prefix/__pycache__/x.pyc", snap)

    def test_source_zip_includes_required_base_and_normalizes_eol(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "gui-fixes-v0.4.0" / "PS5_SaveGuard_GUI_v0.4.0_Motion.exfat"
            base.parent.mkdir(parents=True)
            base.write_bytes(b"base-image")
            (root / "README.md").write_bytes(b"line1\r\nline2\r\n")
            (root / "bin.dat").write_bytes(b"\x00\r\n")
            a = root / "a.zip"
            prepare_release._write_zip(a, root, "prefix", prepare_release.SOURCE_EXCLUDED_DIRS,
                                       prepare_release.SOURCE_EXCLUDED_SUFFIXES, prepare_release.SOURCE_REQUIRED_FILES)
            with zipfile.ZipFile(a) as zf:
                self.assertIn("prefix/gui-fixes-v0.4.0/PS5_SaveGuard_GUI_v0.4.0_Motion.exfat", zf.namelist())
                self.assertEqual(zf.read("prefix/README.md"), b"line1\nline2\n")
                self.assertEqual(zf.read("prefix/bin.dat"), b"\x00\r\n")
                old = zf.read("prefix/README.md")
            (root / "README.md").write_bytes(b"line1\nline2\n")
            b = root / "b.zip"
            prepare_release._write_zip(b, root, "prefix", prepare_release.SOURCE_EXCLUDED_DIRS,
                                       prepare_release.SOURCE_EXCLUDED_SUFFIXES, prepare_release.SOURCE_REQUIRED_FILES)
            self.assertEqual(a.read_bytes(), b.read_bytes())
            self.assertEqual(old, b"line1\nline2\n")

    def test_source_zip_contains_gui_base(self):
        base = ROOT / "gui-fixes-v0.4.0" / "PS5_SaveGuard_GUI_v0.4.0_Motion.exfat"
        self.assertTrue(base.is_file(), "required GUI base image present")
        self.assertIn("gui-fixes-v0.4.0/PS5_SaveGuard_GUI_v0.4.0_Motion.exfat",
                      prepare_release.SOURCE_REQUIRED_FILES)


class CentralVersionTests(unittest.TestCase):
    def test_version_is_central_and_semver(self):
        text = (ROOT / "VERSION").read_text(encoding="ascii").strip()
        self.assertRegex(text, r"^\d+\.\d+\.\d+$")
        self.assertEqual(text, version.BACKEND_VERSION)
        self.assertEqual(text, prepare_release.VERSION)

    def test_build_scripts_use_the_central_version(self):
        agent_build = (ROOT / "payload" / "build.py").read_text(encoding="utf-8")
        self.assertIn('(HERE.parent / "VERSION")', agent_build)
        self.assertIn("-DSG_VERSION=", agent_build)
        gui_build = (ROOT / "gui-fixes-v0.7.0" / "build_gui_fix6.py").read_text(encoding="utf-8")
        self.assertIn("(proj / 'VERSION').read_text", gui_build)
        self.assertIn('f\'var APP_VERSION = "{VERSION}";\'', gui_build)
        self.assertIn("--app-version", gui_build)
        installer_build = (ROOT / "installer" / "build_installer.py").read_text(encoding="utf-8")
        self.assertIn('(ROOT / "VERSION").read_text', installer_build)
        self.assertIn("SG_EMBEDDED_EXFAT_SHA256", installer_build)
        self.assertIn("SG_EMBEDDED_AGENT_SHA256", installer_build)

    def test_update_source_defaults_to_github_latest_release(self):
        self.assertEqual(DEFAULT_CONFIG["update_url"], GITHUB_LATEST)
        example = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        self.assertEqual(example["update_url"], GITHUB_LATEST)

    def test_built_agent_embeds_the_central_version(self):
        elf = ROOT / "payload" / "dist" / "ps5_saveguard_agent.elf"
        if not elf.is_file():
            self.skipTest("agent ELF not built")
        data = elf.read_bytes()
        self.assertIn(version.BACKEND_VERSION.encode("ascii"), data)
        self.assertIn(GITHUB_LATEST.encode("ascii"), data)

    def test_built_installer_is_self_contained(self):
        inst = ROOT / "installer" / "dist" / "saveguard_installer.elf"
        exfat = ROOT / "gui-fixes-v0.7.0" / f"PS5_SaveGuard_GUI_v{prepare_release.VERSION}_Motion.exfat"
        agent = ROOT / "payload" / "dist" / "ps5_saveguard_agent.elf"
        if not (inst.is_file() and exfat.is_file() and agent.is_file()):
            self.skipTest("installer/GUI/agent build outputs not present")
        data = inst.read_bytes()
        self.assertTrue(data.startswith(b"\x7fELF"))
        self.assertIn(version.BACKEND_VERSION.encode("ascii"), data)
        self.assertIn(hashlib.sha256(exfat.read_bytes()).hexdigest().encode("ascii"), data)
        self.assertIn(hashlib.sha256(agent.read_bytes()).hexdigest().encode("ascii"), data)
        # self-contained installer: no libcurl / GitHub API / online source in the binary
        self.assertNotIn(b"curl_easy", data)
        self.assertNotIn(b"api.github.com", data)
        self.assertNotIn(b"saveguard_bootstrap", data)
        for needle in (b"embedded", b"/data/homebrew/PS5-SaveGuard.exfat", b"/data/PS5SaveGuard/install.json", b"/data/PS5SaveGuard/installer.log"):
            self.assertIn(needle, data)
        installer_build = (ROOT / "installer" / "build_installer.py").read_text(encoding="utf-8")
        self.assertIn('(ROOT / "VERSION").read_text', installer_build)


if __name__ == "__main__":
    unittest.main()
