import copy
import json
import os
import tempfile
import unittest
from pathlib import Path

from saveguard.config import DEFAULT_CONFIG, ConfigManager
from saveguard.errors import SaveGuardError


class ConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config.json"
        self.logs: list[tuple] = []

        class FakeLog:
            def info(self, event, message="", **details):
                self._append("info", event, details)

            def warning(self, event, message="", **details):
                self._append("warning", event, details)

            def _append(self, level, event, details):
                pass

        self.fake_log = FakeLog()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_first_load_creates_file_with_defaults(self):
        mgr = ConfigManager(self.path, self.fake_log)
        cfg = mgr.load()
        self.assertTrue(self.path.is_file())
        self.assertEqual(cfg, DEFAULT_CONFIG)
        on_disk = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(on_disk, DEFAULT_CONFIG)
        self.assertEqual(mgr.info()["revision"], 1)
        self.assertEqual(mgr.info()["warnings"], [])
        # exact field order of the brief
        self.assertEqual(
            list(on_disk.keys()),
            [
                "config_version", "enabled", "language", "minimum_playtime_minutes",
                "backup_destination", "backup_destinations", "fallback_destination", "fallback_enabled",
                "backup_on_game_exit", "backup_on_game_switch", "backup_on_crash",
                "only_changed_saves", "max_versions", "keep_weekly_backup",
                "keep_monthly_backup", "compression", "verify_integrity",
                "notifications", "excluded_games", "logging", "update_url",
                "compat_sync_url",
            ],
        )

    def test_backup_destinations_migration_and_validation(self):
        # Legacy file with only backup_destination gets a one-element list.
        self.path.write_text(json.dumps({"backup_destination": "usb"}), encoding="utf-8")
        mgr = ConfigManager(self.path, self.fake_log)
        cfg = mgr.load()
        self.assertEqual(cfg["backup_destination"], "usb")
        self.assertEqual(cfg["backup_destinations"], ["usb"])
        # Multi-select list persists in order; primary is always the first entry.
        cfg = mgr.apply(patch={"backup_destinations": ["usb", "m2", "usb"]})
        self.assertEqual(cfg["backup_destinations"], ["usb", "m2"])
        self.assertEqual(cfg["backup_destination"], "usb")
        on_disk = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["backup_destinations"], ["usb", "m2"])
        # A legacy single-target patch still migrates the list.
        cfg = mgr.apply(patch={"fallback_enabled": True})
        self.assertEqual(cfg["backup_destinations"], ["usb", "m2"])  # unrelated patch keeps the list
        cfg = mgr.apply(patch={"backup_destination": "internal"})
        self.assertEqual(cfg["backup_destination"], "internal")
        self.assertEqual(cfg["backup_destinations"], ["internal"])
        # Explicit destination in the same patch is normalized to the list's first entry.
        cfg = mgr.apply(patch={"backup_destination": "m2", "backup_destinations": ["usb", "m2"]})
        self.assertEqual(cfg["backup_destination"], "usb")
        self.assertEqual(cfg["backup_destinations"], ["usb", "m2"])
        # Invalid combinations are rejected without writing.
        before = self.path.read_text(encoding="utf-8")
        for bad in ([], ["local", "usb"], ["floppy"], ["m2"] * 5, "usb"):
            with self.subTest(bad=bad):
                with self.assertRaises(SaveGuardError) as ctx:
                    mgr.apply(patch={"backup_destinations": bad})
                self.assertEqual(ctx.exception.code, "E008")
                self.assertEqual(self.path.read_text(encoding="utf-8"), before)
        # Local is exclusive on valid input too.
        cfg = mgr.apply(patch={"backup_destinations": ["local", "local"]})
        self.assertEqual(cfg["backup_destinations"], ["local"])
        self.assertEqual(cfg["backup_destination"], "local")

    def test_unknown_and_invalid_file_settings_do_not_crash(self):
        self.path.write_text(json.dumps({
            "enabled": "yes",
            "max_versions": 999,
            "minimum_playtime_minutes": "ten",
            "backup_destination": "floppy",
            "excluded_games": ["PPSA00001", "bad id!", 5],
            "unknown_setting": 123,
            "fallback_enabled": True,
        }), encoding="utf-8")
        mgr = ConfigManager(self.path, self.fake_log)
        cfg = mgr.load()
        self.assertTrue(cfg["fallback_enabled"])
        # invalid values fall back to defaults
        self.assertTrue(cfg["enabled"])
        self.assertEqual(cfg["max_versions"], 5)
        self.assertEqual(cfg["minimum_playtime_minutes"], 10)
        self.assertEqual(cfg["backup_destination"], "m2")
        self.assertEqual(cfg["excluded_games"], [])
        fields = {w["field"] for w in mgr.info()["warnings"]}
        self.assertTrue({"enabled", "max_versions", "minimum_playtime_minutes", "backup_destination", "excluded_games", "unknown_setting"} <= fields)

    def test_invalid_json_file_loads_defaults(self):
        self.path.write_text("{ this is not json", encoding="utf-8")
        mgr = ConfigManager(self.path, self.fake_log)
        cfg = mgr.load()
        self.assertEqual(cfg, DEFAULT_CONFIG)
        self.assertEqual(mgr.info()["warnings"][0]["reason"], "invalid_json")
        # the broken file is not overwritten by load()
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{ this is not json")

    def test_hot_reload_valid_change(self):
        mgr = ConfigManager(self.path, self.fake_log)
        mgr.load()
        cfg = json.loads(self.path.read_text(encoding="utf-8"))
        cfg["minimum_playtime_minutes"] = 25
        cfg["excluded_games"] = ["ppsa12345"]
        time_shift = 5_000_000_000
        os.utime(self.path, ns=(self.path.stat().st_atime_ns + time_shift, self.path.stat().st_mtime_ns + time_shift))
        self.path.write_text(json.dumps(cfg), encoding="utf-8")
        changed = mgr.reload_if_changed()
        self.assertTrue(changed)
        current = mgr.get()
        self.assertEqual(current["minimum_playtime_minutes"], 25)
        self.assertEqual(current["excluded_games"], ["PPSA12345"])
        self.assertEqual(mgr.info()["revision"], 2)

    def test_hot_reload_invalid_json_keeps_last_good_config(self):
        mgr = ConfigManager(self.path, self.fake_log)
        mgr.load()
        self.path.write_text("{ broken", encoding="utf-8")
        os.utime(self.path, ns=(self.path.stat().st_atime_ns, self.path.stat().st_mtime_ns + 7_000_000_000))
        self.assertFalse(mgr.reload_if_changed())
        self.assertEqual(mgr.get(), DEFAULT_CONFIG)
        self.assertEqual(mgr.info()["revision"], 1)
        self.assertEqual(mgr.info()["warnings"][0]["reason"], "invalid_json")

    def test_hot_reload_invalid_field_keeps_previous_value(self):
        mgr = ConfigManager(self.path, self.fake_log)
        mgr.load()
        mgr.apply(patch={"minimum_playtime_minutes": 20})
        doc = json.loads(self.path.read_text(encoding="utf-8"))
        doc["minimum_playtime_minutes"] = -5
        doc["max_versions"] = 12
        self.path.write_text(json.dumps(doc), encoding="utf-8")
        os.utime(self.path, ns=(self.path.stat().st_atime_ns, self.path.stat().st_mtime_ns + 9_000_000_000))
        self.assertTrue(mgr.reload_if_changed())
        self.assertEqual(mgr.get()["minimum_playtime_minutes"], 20)  # old valid value kept
        self.assertEqual(mgr.get()["max_versions"], 12)               # valid change applied
        self.assertTrue(any(w["field"] == "minimum_playtime_minutes" for w in mgr.info()["warnings"]))

    def test_apply_patch_is_strict_and_persists(self):
        mgr = ConfigManager(self.path, self.fake_log)
        mgr.load()
        cfg = mgr.apply(patch={"max_versions": 7, "excluded_games": ["ppsa00001", "PPSA00001"]})
        self.assertEqual(cfg["max_versions"], 7)
        self.assertEqual(cfg["excluded_games"], ["PPSA00001"])
        on_disk = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["max_versions"], 7)
        before = self.path.read_text(encoding="utf-8")
        with self.assertRaises(SaveGuardError) as ctx:
            mgr.apply(patch={"max_versions": 7, "bogus": 1})
        self.assertEqual(ctx.exception.code, "E008")
        self.assertEqual(ctx.exception.details["errors"][0]["field"], "bogus")
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)
        self.assertEqual(mgr.get()["max_versions"], 7)
        with self.assertRaises(SaveGuardError) as ctx2:
            mgr.apply(patch={"max_versions": 0, "enabled": "true"})
        fields = [e["field"] for e in ctx2.exception.details["errors"]]
        self.assertEqual(set(fields), {"max_versions", "enabled"})
        self.assertEqual(mgr.get()["max_versions"], 7)
        self.assertTrue(mgr.get()["enabled"])

    def test_apply_full_replaces_missing_with_defaults(self):
        mgr = ConfigManager(self.path, self.fake_log)
        mgr.load()
        mgr.apply(patch={"max_versions": 9, "enabled": False})
        cfg = mgr.apply(full={"max_versions": 3})
        self.assertEqual(cfg["max_versions"], 3)
        self.assertTrue(cfg["enabled"])  # default restored
        self.assertEqual(cfg["config_version"], 1)

    def test_apply_rejects_wrong_version_and_types(self):
        mgr = ConfigManager(self.path, self.fake_log)
        mgr.load()
        for patch in (
            {"config_version": 2},
            {"language": "fr"},
            {"minimum_playtime_minutes": True},
            {"max_versions": 2.5},
            {"excluded_games": ["ok", "no spaces please"]},
            {"notifications": "loud"},
            {"fallback_destination": "cloud"},
        ):
            with self.subTest(patch=patch):
                with self.assertRaises(SaveGuardError) as ctx:
                    mgr.apply(patch=patch)
                self.assertEqual(ctx.exception.code, "E008")
        self.assertEqual(mgr.get(), DEFAULT_CONFIG)

    def test_apply_boundary_values(self):
        mgr = ConfigManager(self.path, self.fake_log)
        mgr.load()
        cfg = mgr.apply(patch={
            "minimum_playtime_minutes": 0, "max_versions": 1,
            "backup_destination": "local", "fallback_destination": "none",
            "notifications": "errors", "language": "en",
        })
        self.assertEqual(cfg["minimum_playtime_minutes"], 0)
        self.assertEqual(cfg["max_versions"], 1)
        cfg = mgr.apply(patch={"minimum_playtime_minutes": 1440, "max_versions": 50, "notifications": "none"})
        self.assertEqual(cfg["minimum_playtime_minutes"], 1440)
        self.assertEqual(cfg["max_versions"], 50)


if __name__ == "__main__":
    unittest.main()
