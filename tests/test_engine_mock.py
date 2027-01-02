import hashlib
import json
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from saveguard.retention import select_removals

from .helpers import error_code, latest_backup_for, make_service, result, rpc, wait_op, wait_until


class EngineMockTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.svc = make_service(self.tmp.name)
        self.adapter = self.svc.adapter

    def tearDown(self) -> None:
        try:
            self.svc.stop()
        finally:
            self.tmp.cleanup()

    # -- helpers -----------------------------------------------------------

    def R(self, method, params=None):
        return rpc(self.svc, method, params or {})

    def start_backup(self, title_id, **params):
        res = result(self.R("create_backup", {"title_id": title_id, **params}))
        return res["operation_id"]

    def backup_and_wait(self, title_id, **params):
        op = wait_op(self.svc, self.start_backup(title_id, **params))
        return op

    def backups_for(self, title_id, user_id=None):
        p = {"title_id": title_id, "limit": 1000}
        if user_id:
            p["user_id"] = user_id
        return result(self.R("get_backups", p))["backups"]

    def set_config(self, patch):
        return result(self.R("set_config", {"patch": patch}))["config"]

    def start_session_activity(self, title_id, playtime_seconds):
        # simulate a game session that lasted playtime_seconds and end it
        result(self.R("mock.set_scenario", {"running_title_id": title_id, "playtime_seconds": playtime_seconds}))
        time.sleep(0.03)
        result(self.R("mock.set_scenario", {"running_title_id": None}))

    # -- seed / catalog ----------------------------------------------------

    def test_seed_state(self):
        status = result(self.R("get_status"))
        counts = status["backups"]["counts"]
        self.assertEqual(counts["total"], 17)
        self.assertEqual(counts["corrupt"], 1)
        self.assertEqual(counts["protected"], 1)
        self.assertEqual(counts["verified"], 16)
        self.assertEqual(status["service"]["mode"], "mock")
        self.assertTrue(status["console"]["connected"])
        self.assertFalse(status["service"]["paused"])

        games = result(self.R("get_games"))["games"]
        self.assertEqual(len(games), 10)
        self.assertEqual(len(result(self.R("get_games"))["users"]), 2)
        by_id = {g["title_id"]: g for g in games}
        self.assertIn("PPSA91004", by_id)
        self.assertNotIn("PPSA91003", by_id)  # save title is mapped onto its game
        harbor = by_id["PPSA91004"]
        self.assertEqual(harbor["save_title_id"], "PPSA91003")
        self.assertEqual(harbor["users"][0]["save_path"], "/user/home/00000001/savedata_prospero/PPSA91003")
        self.assertEqual(by_id["PPSA91002"]["user_count"], 2)
        self.assertFalse(by_id["PPSA91006"]["has_save"])
        self.assertEqual(by_id["CUSA91007"]["platform"], "PS4")
        self.assertEqual(len([g for g in games if g["has_save"]]), 8)
        # all ten icons cached
        for g in games:
            self.assertTrue(g["icon_available"], g["title_id"])

    def test_required_metadata_and_mirror(self):
        op = self.backup_and_wait("PPSA91001")
        self.assertEqual(op["state"], "completed")
        self.assertEqual(op["progress_percent"], 100)
        self.assertEqual(op["operation"], "backup")
        new_id = op["result"]["backup_ids"][0]
        item = result(self.R("get_backups", {"title_id": "PPSA91001"}))["backups"][0]
        self.assertEqual(item["backup_id"], new_id)
        required = {
            "schema_version", "backup_id", "title_id", "game_name", "platform", "user_id",
            "game_version", "created_at", "session_minutes", "size_bytes", "destination",
            "backup_type", "protected", "compressed", "integrity_status", "checksum", "icon",
        }
        self.assertTrue(required <= set(item.keys()))
        self.assertEqual(item["schema_version"], 1)
        self.assertEqual(item["title_id"], "PPSA91001")
        self.assertEqual(item["game_name"], "Nebula Racer")
        self.assertEqual(item["platform"], "PS5")
        self.assertEqual(item["user_id"], "user_00000001")
        self.assertEqual(item["game_version"], "1.04")
        self.assertEqual(item["backup_type"], "manual")
        self.assertFalse(item["protected"])
        self.assertTrue(item["compressed"])
        self.assertEqual(item["integrity_status"], "verified")
        self.assertEqual(item["destination"], "m2")
        self.assertEqual(item["icon"], "icon0.png")
        self.assertEqual(item["trigger"], "manual")
        self.assertRegex(item["checksum"], r"^[0-9a-f]{64}$")
        self.assertRegex(item["created_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertIsNotNone(item["source_fingerprint"])
        self.assertTrue(item["payload_available"])

        payload = self.svc.store.payload_path(new_id)
        data = payload.read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), item["checksum"])
        self.assertEqual(len(data), item["size_bytes"])
        with zipfile.ZipFile(payload) as zf:
            self.assertIsNone(zf.testzip())
            self.assertIn("savedata.bin", zf.namelist())
        self.assertTrue((self.svc.store.backup_dir(new_id) / "icon0.png").is_file())

        mirror = item["mirror"]
        self.assertEqual(mirror["mount"], "/mnt/ext1")
        self.assertEqual(mirror["path"], f"/mnt/ext1/PS5SaveGuard/PPSA91001/user_00000001/{new_id}.zip")
        self.assertTrue(mirror["verified"])
        self.assertEqual(self.adapter.mock_file(mirror["path"]), data)
        meta_on_console = json.loads(self.adapter.mock_file(mirror["metadata_path"]).decode("utf-8"))
        self.assertEqual(meta_on_console["backup_id"], new_id)

        logs = result(self.R("get_logs", {"event": "backup_completed"}))["logs"]
        self.assertEqual(logs[0]["details"]["backup_id"], new_id)

    def test_operation_busy_returns_E011(self):
        result(self.R("mock.set_scenario", {"backup_delay_seconds": 0.4}))
        op1 = self.start_backup("PPSA91001")
        r2 = self.R("create_backup", {"title_id": "PPSA91002"})
        self.assertEqual(error_code(r2), "E011")
        op = wait_op(self.svc, op1)
        self.assertEqual(op["state"], "completed")
        # after completion a new operation is accepted
        op2 = self.start_backup("PPSA91002")
        self.assertEqual(wait_op(self.svc, op2)["state"], "completed")

    def test_progress_visible_while_running(self):
        result(self.R("mock.set_scenario", {"backup_delay_seconds": 0.4}))
        op_id = self.start_backup("PPSA91001")
        prog = None
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            prog = result(self.R("get_progress", {"operation_id": op_id}))["operation"]
            if prog["state"] == "running" and prog["progress_percent"] > 0:
                break
            time.sleep(0.02)
        self.assertEqual(prog["operation"], "backup")
        self.assertEqual(prog["state"], "running")
        self.assertGreater(prog["progress_percent"], 0)
        self.assertLess(prog["progress_percent"], 100)
        self.assertEqual(prog["game_name"], "Nebula Racer")
        self.assertIsNone(prog["error_code"])
        op = wait_op(self.svc, op_id)
        self.assertEqual(op["state"], "completed")
        active = result(self.R("get_progress"))
        self.assertIsNone(active["active_operation_id"])
        self.assertEqual(active["operations"][0]["operation_id"], op_id)

    # -- manual backup selection -------------------------------------------

    def test_manual_backup_all_profiles_of_game(self):
        op = self.backup_and_wait("PPSA91002")
        self.assertEqual(op["state"], "completed")
        made = op["result"]["backups"]
        self.assertEqual({m["user_id"] for m in made}, {"user_00000001", "user_00000002"})
        self.assertEqual(len({m["backup_id"] for m in made}), 2)
        self.assertIsNone(op["user_id"])
        for user in ("user_00000001", "user_00000002"):
            latest = latest_backup_for(self.svc, "PPSA91002", user)
            self.assertEqual(latest["backup_id"], [m["backup_id"] for m in made if m["user_id"] == user][0])

    def test_manual_backup_single_profile(self):
        op = self.backup_and_wait("PPSA91002", user_id="user_00000002")
        self.assertEqual(op["state"], "completed")
        made = op["result"]["backups"]
        self.assertEqual(len(made), 1)
        self.assertEqual(made[0]["user_id"], "user_00000002")
        self.assertEqual(op["user_id"], "user_00000002")

    def test_manual_backup_unknown_or_unsupported(self):
        self.assertEqual(error_code(self.R("create_backup", {"title_id": "PPSA99999"})), "E003")
        self.assertEqual(error_code(self.R("create_backup", {"title_id": "PPSA91006"})), "E003")  # no save
        self.assertEqual(error_code(self.R("create_backup", {"title_id": "PPSA91001", "user_id": "user_00000002"})), "E003")
        self.assertEqual(error_code(self.R("create_backup", {"title_id": "bad title!"})), "E003")
        self.assertEqual(error_code(self.R("create_backup", {"title_id": "PPSA91001", "note": "x" * 301})), -32602)
        self.assertEqual(error_code(self.R("create_backup", {"title_id": "PPSA91001", "user_id": "bob"})), -32602)
        self.assertEqual(error_code(self.R("restore_backup", {"backup_id": "backup_000016", "user_id": "bob"})), -32602)

    def test_manual_backup_accepts_save_title_alias(self):
        op = self.backup_and_wait("PPSA91003")  # save title of Harbor Lights
        self.assertEqual(op["state"], "completed")
        item = result(self.R("get_backups", {"title_id": "PPSA91004"}))["backups"][0]
        self.assertEqual(item["backup_id"], op["result"]["backup_ids"][0])
        self.assertEqual(item["save_title_id"], "PPSA91003")

    def test_save_folder_colliding_with_foreign_app_title_is_not_mixed(self):
        app_id, save_id = "PPSA92901", "PPSA92902"
        with self.adapter._lock:
            self.adapter._apps[app_id] = {
                "title_id": app_id, "name": "Collision Fixture", "platform": "PS5",
                "origin": "pkg", "image_backed": False, "system": False,
                "save_title_id": save_id, "installed": True, "game_version": "1.00",
            }
            for title, uid, size in ((save_id, 1, 4096), (app_id, 1, 8192), (app_id, 2, 16384)):
                self.adapter._saves.append({
                    "title_id": title, "user_id": uid, "user_key": f"user_{uid:08x}",
                    "path": f"/user/home/{uid:08x}/savedata_prospero/{title}",
                    "size": size, "mtime": 1700000000 + uid, "kind": "ps5", "platform": "PS5",
                })
        games = result(self.R("get_games"))["games"]
        shown = [g for g in games if g["title_id"] in (app_id, save_id)]
        # The colliding save folder must not create a second game or leak into user 2.
        self.assertEqual(len(shown), 1)
        game = shown[0]
        self.assertEqual((game["title_id"], game["save_title_id"]), (app_id, save_id))
        self.assertEqual(game["user_count"], 1)
        self.assertEqual(game["save_size_bytes"], 4096)
        self.assertEqual(game["users"][0]["user_id"], "user_00000001")
        self.assertEqual(game["users"][0]["save_path"], f"/user/home/00000001/savedata_prospero/{save_id}")
        catalog = self.svc.engine.get_catalog()
        self.assertNotIn(save_id, catalog["games"])
        self.assertNotIn(app_id, catalog["by_save_title"])
        descendant = self.svc.engine._find_game(catalog, save_id)
        self.assertEqual(descendant["title_id"], app_id)
        op = self.backup_and_wait(app_id, user_id="user_00000001")
        self.assertEqual(op["state"], "completed")
        backup_id = op["result"]["backup_ids"][0]
        meta = self.svc.store.get(backup_id)
        self.assertEqual((meta["title_id"], meta["save_title_id"]), (app_id, save_id))
        with zipfile.ZipFile(self.svc.store.payload_path(backup_id)) as zf:
            saved = json.loads(zf.read("mock_save.json"))
        self.assertEqual((saved["title_id"], saved["user_id"]), (save_id, 1))
        # The colliding folder belongs to user 2, but there is no declared save for user 2.
        self.assertEqual(error_code(self.R("create_backup", {"title_id": app_id, "user_id": "user_00000002"})), "E003")
        # Restore uses the declared folder and path, not the colliding folder.
        restore_calls = []
        original_restore = self.adapter.restore_save_archive
        def record_restore(save_title, save_path, uid, zip_path):
            restore_calls.append((save_title, save_path, uid))
            return original_restore(save_title, save_path, uid, zip_path)
        self.adapter.restore_save_archive = record_restore
        try:
            rop = wait_op(self.svc, result(self.R("restore_backup", {"backup_id": backup_id, "user_id": "user_00000001"}))["operation_id"])
        finally:
            self.adapter.restore_save_archive = original_restore
        self.assertEqual(rop["state"], "completed", rop)
        self.assertEqual(restore_calls[0][0], save_id)
        self.assertTrue(restore_calls[0][1].endswith("/savedata_prospero/" + save_id))
        self.assertEqual(restore_calls[0][2], 1)

    # -- automatic / changed detection -------------------------------------

    def test_auto_backup_skips_unchanged_then_creates_after_new_session(self):
        cfg = self.set_config({"only_changed_saves": True})
        self.assertTrue(cfg["only_changed_saves"])
        before = self.backups_for("PPSA91001")
        op = wait_op(self.svc, self.svc.engine.start_auto_backup(
            {"title_id": "PPSA91001", "name": "Nebula Racer", "reason": "exit", "session_seconds": 700, "session_minutes": 12}
        )["operation_id"])
        self.assertEqual(op["state"], "completed")
        self.assertEqual(len(op["result"]["backup_ids"]), 1)
        newest = self.backups_for("PPSA91001")[0]
        self.assertEqual(newest["backup_id"], op["result"]["backup_ids"][0])
        self.assertEqual(newest["backup_type"], "automatic")
        self.assertEqual(newest["trigger"], "game_exit")
        self.assertEqual(newest["session_minutes"], 12)
        count_after_first = len(self.backups_for("PPSA91001"))

        # same save again -> skipped, no new backup
        op2 = wait_op(self.svc, self.svc.engine.start_auto_backup(
            {"title_id": "PPSA91001", "name": "Nebula Racer", "reason": "exit", "session_seconds": 700, "session_minutes": 12}
        )["operation_id"])
        self.assertEqual(op2["state"], "completed")
        self.assertEqual(op2["result"]["backup_ids"], [])
        self.assertEqual(op2["result"]["skipped"][0]["reason"], "unchanged")
        self.assertEqual(len(self.backups_for("PPSA91001")), count_after_first)
        logs = result(self.R("get_logs", {"event": "backup_skipped_unchanged"}))["logs"]
        self.assertTrue(logs)

        # a new play session changes save mtime -> backup happens
        self.start_session_activity("PPSA91001", 660)
        op3 = wait_op(self.svc, self.svc.engine.start_auto_backup(
            {"title_id": "PPSA91001", "name": "Nebula Racer", "reason": "exit", "session_seconds": 660, "session_minutes": 11}
        )["operation_id"])
        self.assertEqual(len(op3["result"]["backup_ids"]), 1)
        self.assertEqual(len(self.backups_for("PPSA91001")), count_after_first + 1)

    def test_only_changed_false_always_creates(self):
        self.set_config({"only_changed_saves": False})
        session = {"title_id": "PPSA91004", "name": "Harbor Lights", "reason": "exit", "session_seconds": 900, "session_minutes": 15}
        op1 = wait_op(self.svc, self.svc.engine.start_auto_backup(session)["operation_id"])
        count1 = len(self.backups_for("PPSA91004"))
        op2 = wait_op(self.svc, self.svc.engine.start_auto_backup(session)["operation_id"])
        self.assertEqual(op2["state"], "completed")
        self.assertEqual(len(self.backups_for("PPSA91004")), count1 + 1)
        self.assertEqual(op2["result"]["skipped"], [])

    def test_auto_backup_skips_excluded_and_marks_excluded_in_games(self):
        self.set_config({"excluded_games": ["PPSA91001"]})
        games = {g["title_id"]: g for g in result(self.R("get_games"))["games"]}
        self.assertTrue(games["PPSA91001"]["excluded"])
        op = wait_op(self.svc, self.svc.engine.start_auto_backup(
            {"title_id": "PPSA91001", "name": "Nebula Racer", "reason": "exit", "session_seconds": 700, "session_minutes": 12}
        )["operation_id"])
        self.assertEqual(op["state"], "completed")
        self.assertEqual(op["result"]["skipped"], [{"reason": "excluded"}])
        self.assertEqual(op["result"]["backup_ids"], [])

    # -- verify ------------------------------------------------------------

    def test_verify_good_backup_with_mirror(self):
        op = wait_op(self.svc, result(self.R("verify_backup", {"backup_id": "backup_000012"}))["operation_id"])
        self.assertEqual(op["state"], "completed")
        self.assertEqual(op["operation"], "verify")
        self.assertTrue(op["result"]["checksum_ok"])
        self.assertTrue(op["result"]["archive_ok"])
        self.assertTrue(op["result"]["mirror_ok"])
        self.assertEqual(op["result"]["mirror_status"], "verified")
        self.assertEqual(error_code(self.R("verify_backup", {"backup_id": "backup_999999"})), "E006")

    def test_verify_seeded_corrupt_backup_fails_E005(self):
        before = self.backups_for("PPSA91005", "user_00000001")[0]
        self.assertEqual(before["backup_id"], "backup_000017")
        self.assertEqual(before["integrity_status"], "corrupt")
        op = wait_op(self.svc, result(self.R("verify_backup", {"backup_id": "backup_000017"}))["operation_id"])
        self.assertEqual(op["state"], "failed")
        self.assertEqual(op["error_code"], "E005")
        self.assertEqual(op["error"]["code"], "E005")
        after = self.backups_for("PPSA91005", "user_00000001")[0]
        self.assertEqual(after["integrity_status"], "corrupt")

    def test_verify_detects_tampered_payload(self):
        payload = self.svc.store.payload_path("backup_000012")
        data = bytearray(payload.read_bytes())
        data[len(data) // 2] ^= 0xFF
        payload.write_bytes(bytes(data))
        op = wait_op(self.svc, result(self.R("verify_backup", {"backup_id": "backup_000012"}))["operation_id"])
        self.assertEqual(op["state"], "failed")
        self.assertEqual(op["error_code"], "E005")
        meta = self.svc.store.get("backup_000012")
        self.assertEqual(meta["integrity_status"], "corrupt")
        # a damaged backup is refused for restore before anything is written
        r = self.R("restore_backup", {"backup_id": "backup_000012"})
        self.assertEqual(error_code(r), "E005")
        self.assertEqual(r["error"]["message_key"], "backup_not_verified")

    def test_verify_detects_missing_payload(self):
        self.svc.store.payload_path("backup_000012").unlink()
        r = self.R("get_backups", {"title_id": "PPSA91011"})
        item = next(b for b in result(r)["backups"] if b["backup_id"] == "backup_000012")
        self.assertEqual(item["integrity_status"], "missing")
        self.assertFalse(item["payload_available"])
        op = wait_op(self.svc, result(self.R("verify_backup", {"backup_id": "backup_000012"}))["operation_id"])
        self.assertEqual(op["state"], "failed")
        self.assertEqual(op["error_code"], "E006")
        self.assertEqual(self.svc.store.get("backup_000012")["integrity_status"], "missing")

    def test_verify_detects_corrupt_mirror_copy(self):
        mirror_path = self.svc.store.get("backup_000012")["mirror"]["path"]
        data = bytearray(self.adapter.mock_file(mirror_path))
        data[-5] ^= 0x01
        self.adapter.mock_put_file(mirror_path, bytes(data))
        op = wait_op(self.svc, result(self.R("verify_backup", {"backup_id": "backup_000012"}))["operation_id"])
        self.assertEqual(op["state"], "failed")
        self.assertEqual(op["error_code"], "E005")
        self.assertEqual(op["error"]["message_key"], "mirror_checksum_mismatch")
        meta = self.svc.store.get("backup_000012")
        self.assertEqual(meta["integrity_status"], "verified")  # local archive is fine
        self.assertFalse(meta["mirror"]["verified"])

    def test_verify_with_console_unavailable_still_verifies_local(self):
        result(self.R("mock.set_scenario", {"usb_attached": False}))
        # backup_000002 and _000007 etc. are on USB; use backup_000004 (PPSA91002 manual, m2)
        # make the M.2 unavailable so its mirror cannot be hashed
        result(self.R("mock.set_scenario", {"m2_attached": False}))
        op = wait_op(self.svc, result(self.R("verify_backup", {"backup_id": "backup_000012"}))["operation_id"])
        self.assertEqual(op["state"], "completed")
        self.assertEqual(op["result"]["mirror_status"], "unavailable")
        self.assertIsNone(op["result"]["mirror_ok"])
        self.assertTrue(op["result"]["warnings"])

    # -- protect / delete --------------------------------------------------

    def test_protect_and_delete(self):
        lifted = result(self.R("protect_backup", {"backup_id": "backup_000012", "protected": True}))
        self.assertTrue(lifted["protected"])
        r = self.R("delete_backup", {"backup_id": "backup_000012"})
        self.assertEqual(error_code(r), "E013")
        self.assertEqual(r["error"]["message_key"], "backup_protected")
        self.assertIsNotNone(self.svc.store.get("backup_000012"))
        lowered = result(self.R("protect_backup", {"backup_id": "backup_000012", "protected": False}))
        self.assertFalse(lowered["protected"])
        mirror_path = lowered["mirror"]["path"]
        mirror_meta = lowered["mirror"]["metadata_path"]
        res = result(self.R("delete_backup", {"backup_id": "backup_000012"}))
        self.assertTrue(res["deleted"])
        self.assertEqual(res["warnings"], [])
        self.assertIsNone(self.svc.store.get("backup_000012"))
        self.assertIsNone(self.adapter.mock_file(mirror_path))
        self.assertIsNone(self.adapter.mock_file(mirror_meta))
        self.assertEqual(error_code(self.R("delete_backup", {"backup_id": "backup_000012"})), "E006")
        self.assertEqual(error_code(self.R("protect_backup", {"backup_id": "backup_000012", "protected": True})), "E006")

    def test_delete_with_console_offline_keeps_local_delete_and_warns(self):
        result(self.R("mock.set_scenario", {"m2_attached": False}))
        res = result(self.R("delete_backup", {"backup_id": "backup_000012"}))
        self.assertTrue(res["deleted"])
        self.assertTrue(res["warnings"])
        self.assertIsNone(self.svc.store.get("backup_000012"))

    # -- restore -----------------------------------------------------------

    def test_restore_creates_safety_backup(self):
        before_count = len(self.backups_for("PPSA91004"))
        op = wait_op(self.svc, result(self.R("restore_backup", {"backup_id": "backup_000016"}))["operation_id"])
        self.assertEqual(op["state"], "completed")
        self.assertEqual(op["operation"], "restore")
        res = op["result"]
        self.assertTrue(res["restored"])
        self.assertEqual(res["backup_id"], "backup_000016")
        self.assertIsNotNone(res["safety_backup_id"])
        safety = self.svc.store.get(res["safety_backup_id"])
        self.assertEqual(safety["backup_type"], "pre_restore")
        self.assertEqual(safety["trigger"], "pre_restore")
        self.assertEqual(safety["integrity_status"], "verified")
        self.assertEqual(safety["title_id"], "PPSA91004")
        self.assertEqual(safety["user_id"], "user_00000001")
        self.assertIn("backup_000016", safety["note"])
        after_items = self.backups_for("PPSA91004")
        self.assertEqual(len(after_items), before_count + 1)
        restored = self.svc.store.get("backup_000016")
        self.assertEqual(restored["restored_count"], 1)
        self.assertIsNotNone(restored["restored_at"])
        logs = result(self.R("get_logs", {"event": "restore_completed"}))["logs"]
        self.assertEqual(logs[0]["details"]["backup_id"], "backup_000016")
        # target save still exists under its save title
        self.assertTrue(any(s["title_id"] == "PPSA91003" for s in self.adapter.list_saves()))

    def test_restore_with_partial_safety_mirror_proceeds_with_verified_local_copy(self):
        self.set_config({"backup_destinations": ["m2", "usb"], "backup_destination": "m2", "fallback_enabled": False})
        result(self.R("mock.set_scenario", {"usb_attached": False}))
        before = set(m["backup_id"] for m in self.svc.store.all())
        op = wait_op(self.svc, result(self.R("restore_backup", {"backup_id": "backup_000012"}))["operation_id"])
        self.assertEqual(op["state"], "completed")
        new_ids = set(m["backup_id"] for m in self.svc.store.all()) - before
        self.assertEqual(len(new_ids), 1)
        safety = self.svc.store.get(next(iter(new_ids)))
        self.assertEqual(safety["backup_type"], "pre_restore")
        self.assertTrue(safety["mirror_errors"])
        self.assertEqual(safety["integrity_status"], "verified")
        logs = result(self.R("get_logs", {"event": "restore_safety_backup_partial"}))["logs"]
        self.assertTrue(logs)
        self.assertEqual(logs[0]["details"]["safety_backup_id"], safety["backup_id"])

    def test_pre_restore_always_verified_even_when_normal_verification_disabled(self):
        self.set_config({"verify_integrity": False, "backup_destinations": ["m2", "usb"],
                         "backup_destination": "m2", "fallback_enabled": False})
        result(self.R("mock.set_scenario", {"usb_attached": False}))
        op = wait_op(self.svc, result(self.R("restore_backup", {"backup_id": "backup_000012"}))["operation_id"])
        self.assertEqual(op["state"], "completed")
        safety = self.svc.store.get(op["result"]["safety_backup_id"])
        self.assertEqual(safety["integrity_status"], "verified")
        self.assertTrue(safety["mirror_errors"])

    def test_repair_retries_missing_first_copy_and_auto_rechecks_partial(self):
        self.set_config({"only_changed_saves": True, "backup_destinations": ["m2", "usb"],
                         "backup_destination": "m2", "fallback_enabled": False})
        result(self.R("mock.set_scenario", {"usb_attached": False}))
        op = self.backup_and_wait("PPSA91001")
        bid = op["result"]["backup_ids"][0]
        self.assertTrue(op["result"]["partial"])
        self.assertFalse(result(self.R("repair_backup_mirrors", {"backup_id": bid}))["ok"])
        result(self.R("mock.set_scenario", {"usb_attached": True}))
        auto = self.svc.engine.start_auto_backup(dict(title_id="PPSA91001", name="Nebula Racer",
                                                       reason="exit", session_seconds=700, session_minutes=12))
        current = wait_op(self.svc, auto["operation_id"])["result"]
        self.assertTrue(current["backup_ids"])
        self.assertFalse(current["partial"])
        repair = result(self.R("repair_backup_mirrors", {"backup_id": bid}))
        self.assertIn("usb", repair["repaired"])
        self.assertFalse(self.svc.store.get(bid)["mirror_errors"])

    def test_restore_refuses_wrong_profile(self):
        before = len(self.svc.store.all())
        r = self.R("restore_backup", {"backup_id": "backup_000016", "user_id": "user_00000002"})
        self.assertEqual(error_code(r), "E007")
        self.assertEqual(r["error"]["message_key"], "user_profile_mismatch")
        # also a user that has no save at all
        r2 = self.R("restore_backup", {"backup_id": "backup_000016", "user_id": "user_00000099"})
        self.assertEqual(error_code(r2), "E007")
        self.assertEqual(len(self.svc.store.all()), before)

    def test_restore_refuses_while_game_runs(self):
        result(self.R("mock.set_scenario", {"running_title_id": "PPSA91004"}))
        r = self.R("restore_backup", {"backup_id": "backup_000016"})
        self.assertEqual(error_code(r), "E004")
        self.assertEqual(len(self.svc.store.all()), 17)
        result(self.R("mock.set_scenario", {"running_title_id": None}))

    def test_restore_refuses_unverified_and_corrupt(self):
        r = self.R("restore_backup", {"backup_id": "backup_000017"})
        self.assertEqual(error_code(r), "E005")
        self.assertEqual(r["error"]["message_key"], "backup_not_verified")
        self.assertEqual(error_code(self.R("restore_backup", {"backup_id": "backup_999999"})), "E006")
        # a freshly created but unverified backup is refused too
        self.set_config({"verify_integrity": False})
        op = self.backup_and_wait("PPSA91001")
        new_id = op["result"]["backup_ids"][0]
        self.assertEqual(self.svc.store.get(new_id)["integrity_status"], "unverified")
        r2 = self.R("restore_backup", {"backup_id": new_id})
        self.assertEqual(error_code(r2), "E005")

    def test_failed_restore_keeps_safety_backup(self):
        result(self.R("mock.set_scenario", {"restore_fails": True, "restore_fail_code": "E005"}))
        before = set(m["backup_id"] for m in self.svc.store.all())
        op = wait_op(self.svc, result(self.R("restore_backup", {"backup_id": "backup_000016"}))["operation_id"])
        self.assertEqual(op["state"], "failed")
        self.assertEqual(op["error_code"], "E005")
        self.assertEqual(op["error"]["message_key"], "mock_restore_failed")
        after = set(m["backup_id"] for m in self.svc.store.all())
        new_ids = after - before
        self.assertEqual(len(new_ids), 1)
        safety = self.svc.store.get(next(iter(new_ids)))
        self.assertEqual(safety["backup_type"], "pre_restore")
        self.assertEqual(self.svc.store.get("backup_000016")["restored_count"], 0)
        logs = result(self.R("get_logs", {"event": "restore_failed"}))["logs"]
        self.assertEqual(logs[0]["details"]["error_code"], "E005")

    def test_multi_destination_manual_and_automatic_backups(self):
        self.set_config({"backup_destinations": ["m2", "usb"], "backup_destination": "m2", "fallback_enabled": False})
        op = self.backup_and_wait("PPSA91001")
        self.assertEqual(op["state"], "completed")
        self.assertFalse(op["result"]["partial"])
        made = op["result"]["backups"][0]
        self.assertFalse(made["partial"])
        self.assertEqual(made["failed_targets"], [])
        item = self.svc.store.get(made["backup_id"])
        self.assertEqual(item["destination"], "m2")
        self.assertEqual(item["mirror"]["destination"], "m2")
        self.assertEqual([m["destination"] for m in item["extra_mirrors"]], ["usb"])
        self.assertTrue(item["extra_mirrors"][0]["verified"])
        self.assertTrue(self.adapter.mock_file(item["mirror"]["path"]))
        self.assertTrue(self.adapter.mock_file(item["extra_mirrors"][0]["path"]))
        meta_on_usb = json.loads(self.adapter.mock_file(item["extra_mirrors"][0]["metadata_path"]).decode("utf-8"))
        self.assertEqual(meta_on_usb["backup_id"], item["backup_id"])
        self.assertEqual(len(meta_on_usb["extra_mirrors"]), 1)
        # automatic backup uses the same multi-target list
        session = {"title_id": "PPSA91004", "name": "Harbor Lights", "reason": "exit", "session_seconds": 900, "session_minutes": 15}
        auto = wait_op(self.svc, self.svc.engine.start_auto_backup(session)["operation_id"])
        self.assertEqual(auto["state"], "completed")
        self.assertFalse(auto["result"]["partial"])
        auto_item = self.svc.store.get(auto["result"]["backup_ids"][0])
        self.assertEqual(auto_item["backup_type"], "automatic")
        self.assertEqual([auto_item["mirror"]["destination"]] + [m["destination"] for m in auto_item["extra_mirrors"]], ["m2", "usb"])
        ver = wait_op(self.svc, result(self.R("verify_backup", {"backup_id": auto_item["backup_id"]}))["operation_id"])
        self.assertEqual(ver["state"], "completed")
        self.assertTrue(ver["result"]["mirror_ok"])
        self.assertEqual({m["destination"] for m in ver["result"]["mirrors"]}, {"m2", "usb"})

    def test_multi_destination_partial_failure_and_fallback_no_duplicates(self):
        self.set_config({"backup_destinations": ["m2", "usb"], "backup_destination": "m2", "fallback_enabled": False})
        result(self.R("mock.set_scenario", {"m2_attached": False}))
        op = self.backup_and_wait("PPSA91001")
        self.assertEqual(op["state"], "completed")
        self.assertTrue(op["result"]["partial"])
        made = op["result"]["backups"][0]
        self.assertTrue(made["partial"])
        self.assertEqual(made["failed_targets"], [{"destination": "m2", "error_code": "E001"}])
        item = self.svc.store.get(made["backup_id"])
        self.assertEqual(item["destination"], "usb")
        self.assertEqual(item["mirror"]["destination"], "usb")
        self.assertEqual(item["extra_mirrors"], [])
        self.assertEqual(item["mirror_errors"], [{"destination": "m2", "error_code": "E001"}])
        self.assertIsNone(self.adapter.mock_file(f"/mnt/ext1/PS5SaveGuard/PPSA91001/user_00000001/{made['backup_id']}.zip"))
        self.assertTrue(self.adapter.mock_file(item["mirror"]["path"]))
        # fallback selected as a target is not written a second time
        self.set_config({"fallback_enabled": True, "fallback_destination": "usb"})
        op2 = self.backup_and_wait("PPSA91004")
        self.assertEqual(op2["state"], "completed")
        self.assertTrue(op2["result"]["partial"])  # m2 still unavailable, no additional fallback copy
        item2 = self.svc.store.get(op2["result"]["backup_ids"][0])
        dests = [item2["mirror"]["destination"]] + [m["destination"] for m in item2["extra_mirrors"]]
        self.assertEqual(dests, ["usb"])
        self.assertEqual(item2["mirror_errors"], [{"destination": "m2", "error_code": "E001"}])
        # fallback destination not selected is written at most once even with two failed targets
        self.set_config({"backup_destinations": ["m2", "usb"], "fallback_enabled": True, "fallback_destination": "internal"})
        result(self.R("mock.set_scenario", {"usb_attached": False}))
        op3 = self.backup_and_wait("PPSA91005")
        self.assertEqual(op3["state"], "completed")
        self.assertTrue(op3["result"]["partial"])
        item3 = self.svc.store.get(op3["result"]["backup_ids"][0])
        dests3 = [item3["mirror"]["destination"]] + [m["destination"] for m in item3["extra_mirrors"]]
        self.assertEqual(dests3, ["internal"])
        self.assertEqual(item3["mirror"]["fallback_from"], "m2")
        self.assertEqual(len(item3["extra_mirrors"]), 0)
        # both intended targets failed even though the fallback copy was created
        self.assertEqual({e["destination"] for e in item3["mirror_errors"]}, {"m2", "usb"})
        made3 = op3["result"]["backups"][0]
        self.assertTrue(made3["partial"])
        self.assertEqual({e["destination"] for e in made3["failed_targets"]}, {"m2", "usb"})

    def test_partial_backup_never_replaces_or_counts_as_complete_for_retention(self):
        base = {"backup_destinations": ["m2"], "backup_destination": "m2", "fallback_enabled": False,
                "max_versions": 1, "keep_weekly_backup": False, "keep_monthly_backup": False}
        self.set_config(base)
        complete = self.backup_and_wait("PPSA91001")
        complete_id = complete["result"]["backup_ids"][0]
        self.assertFalse(complete["result"]["partial"])
        self.set_config({"backup_destinations": ["m2", "usb"], "backup_destination": "m2"})
        result(self.R("mock.set_scenario", {"usb_attached": False}))
        partial = self.backup_and_wait("PPSA91001")
        partial_id = partial["result"]["backup_ids"][0]
        self.assertTrue(partial["result"]["partial"])
        # the partial copy must not prune the complete backup and must be persisted as partial
        self.assertIsNotNone(self.svc.store.get(complete_id))
        self.assertIn(partial_id, [b["backup_id"] for b in self.svc.store.all()])
        self.assertTrue(self.svc.store.get(partial_id)["mirror_errors"])
        # verifying the partial backup must not trigger retention either
        ver = wait_op(self.svc, result(self.R("verify_backup", {"backup_id": partial_id}))["operation_id"])
        self.assertEqual(ver["state"], "completed")
        self.assertIsNotNone(self.svc.store.get(complete_id))
        # a newer complete backup prunes the old complete one, but partial backups are never
        # used as a replacement or silently deleted by retention
        result(self.R("mock.set_scenario", {"usb_attached": True}))
        self.set_config({"backup_destinations": ["m2"], "backup_destination": "m2"})
        newer = self.backup_and_wait("PPSA91001")
        newer_id = newer["result"]["backup_ids"][0]
        self.assertFalse(newer["result"]["partial"])
        self.assertIsNone(self.svc.store.get(complete_id))
        self.assertIsNotNone(self.svc.store.get(newer_id))
        self.assertIsNotNone(self.svc.store.get(partial_id))

    def test_storage_statistics_include_every_physical_mirror_once(self):
        self.set_config({"backup_destinations": ["m2", "usb"], "backup_destination": "m2", "fallback_enabled": False})
        op = self.backup_and_wait("PPSA91001")
        made = op["result"]["backups"][0]
        item = self.svc.store.get(made["backup_id"])
        info = self.svc.engine.get_storage_info()
        by = info["backups_by_destination"]
        self.assertGreaterEqual(by["m2"]["count"], 1)
        self.assertGreaterEqual(by["usb"]["count"], 1)
        self.assertGreaterEqual(by["m2"]["bytes"], int(item["size_bytes"]))
        self.assertGreaterEqual(by["usb"]["bytes"], int(item["size_bytes"]))
        self.assertEqual(info["local"]["backups_count"], len(self.svc.store.all()))
        self.assertEqual(info["selected_destinations"], ["m2", "usb"])
        self.assertIn("m2", info["active_destinations"])
        status = self.svc.get_status()["automation"]
        self.assertEqual(status["backup_destinations"], ["m2", "usb"])
        self.assertIn("m2", status["active_destinations"])

    def test_missing_mirror_on_present_drive_is_distinct_and_repairable(self):
        self.set_config({"backup_destinations": ["m2", "usb"], "backup_destination": "m2", "fallback_enabled": False})
        op = self.backup_and_wait("PPSA91001")
        bid = op["result"]["backup_ids"][0]
        item = self.svc.store.get(bid)
        extra = item["extra_mirrors"][0]
        self.adapter.mock_remove_file(extra["path"])
        ver = wait_op(self.svc, result(self.R("verify_backup", {"backup_id": bid}))["operation_id"])
        self.assertEqual(ver["state"], "completed")
        self.assertEqual(ver["result"]["mirror_status"], "missing")
        self.assertIs(ver["result"]["mirror_ok"], False)
        self.assertTrue(ver["result"]["repair_available"])
        self.assertIn({"destination": "usb", "status": "missing"}, ver["result"]["mirrors"])
        self.assertFalse(self.svc.store.get(bid)["extra_mirrors"][0]["verified"])
        rep = result(self.R("repair_backup_mirrors", {"backup_id": bid}))
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["repaired"], ["usb"])
        self.assertTrue(self.adapter.mock_file(extra["path"]))
        self.assertTrue(self.svc.store.get(bid)["extra_mirrors"][0]["verified"])
        again = wait_op(self.svc, result(self.R("verify_backup", {"backup_id": bid}))["operation_id"])
        self.assertEqual(again["result"]["mirror_status"], "verified")
        self.assertFalse(again["result"]["repair_available"])
        # unplugged drive stays "unavailable" and repair reports E001 without inventing a copy
        result(self.R("mock.set_scenario", {"usb_attached": False}))
        off = wait_op(self.svc, result(self.R("verify_backup", {"backup_id": bid}))["operation_id"])
        self.assertEqual(off["state"], "completed")
        self.assertEqual(off["result"]["mirror_status"], "unavailable")
        self.assertIsNone(off["result"]["mirror_ok"])
        badrep = result(self.R("repair_backup_mirrors", {"backup_id": bid}))
        self.assertFalse(badrep["ok"])
        self.assertEqual(badrep["failed"], [{"destination": "usb", "error_code": "E001"}])

    def test_multi_destination_all_targets_unavailable_fails_without_commit(self):
        self.set_config({"backup_destinations": ["m2", "usb"], "backup_destination": "m2", "fallback_enabled": False})
        result(self.R("mock.set_scenario", {"m2_attached": False, "usb_attached": False}))
        before = self.svc.store.count()
        op = self.backup_and_wait("PPSA91001")
        self.assertEqual(op["state"], "failed")
        self.assertEqual(op["error_code"], "E001")
        self.assertEqual(self.svc.store.count(), before)
        self.assertEqual(self.svc.engine.get_storage_info()["local"]["backups_count"], before)

    def test_multi_destination_delete_retention_and_verify_extra_mirror(self):
        self.set_config({"backup_destinations": ["m2", "usb"], "backup_destination": "m2", "fallback_enabled": False,
                         "max_versions": 1, "keep_weekly_backup": False, "keep_monthly_backup": False})
        op1 = self.backup_and_wait("PPSA91001")
        first = self.svc.store.get(op1["result"]["backup_ids"][0])
        extra = first["extra_mirrors"][0]
        # corrupt the extra mirror -> verify must inspect every mirror and fail
        self.adapter.mock_put_file(extra["path"], b"broken")
        ver = wait_op(self.svc, result(self.R("verify_backup", {"backup_id": first["backup_id"]}))["operation_id"])
        self.assertEqual(ver["state"], "failed")
        self.assertEqual(ver["error"]["message_key"], "mirror_checksum_mismatch")
        self.assertEqual(self.svc.store.get(first["backup_id"])["extra_mirrors"][0]["verified"], False)
        # restore the copy for deletion checks
        payload = self.svc.store.payload_path(first["backup_id"]).read_bytes()
        self.adapter.mock_put_file(extra["path"], payload)
        # A manually replaced file is not eligible for retention until reverified.
        recheck = wait_op(self.svc, result(self.R("verify_backup", {"backup_id": first["backup_id"]}))["operation_id"])
        self.assertEqual(recheck["state"], "completed")
        self.assertTrue(self.svc.store.get(first["backup_id"])["extra_mirrors"][0]["verified"])
        info = result(self.R("create_backup", {"title_id": "PPSA91004"}))
        second = wait_op(self.svc, info["operation_id"])
        self.assertEqual(second["state"], "completed")
        # creating a second backup for another game must not prune PPSA91001; make a newer one for the same game
        self.start_session_activity("PPSA91001", 700)
        op2 = wait_op(self.svc, self.svc.engine.start_auto_backup(
            {"title_id": "PPSA91001", "name": "Nebula Racer", "reason": "exit", "session_seconds": 700, "session_minutes": 12}
        )["operation_id"])
        self.assertEqual(op2["state"], "completed")
        self.assertIsNone(self.svc.store.get(first["backup_id"]), "older multi-target backup pruned")
        self.assertIsNone(self.adapter.mock_file(first["mirror"]["path"]), "primary mirror pruned")
        self.assertIsNone(self.adapter.mock_file(extra["path"]), "extra mirror pruned")
        self.assertIsNone(self.adapter.mock_file(extra["metadata_path"]), "extra mirror metadata pruned")
        # deleting the newest backup removes all mirrors including extras
        newest = self.svc.store.get(op2["result"]["backup_ids"][0])
        del_res = result(self.R("delete_backup", {"backup_id": newest["backup_id"]}))
        self.assertTrue(del_res["deleted"])
        self.assertIsNone(self.adapter.mock_file(newest["mirror"]["path"]))
        self.assertIsNone(self.adapter.mock_file(newest["extra_mirrors"][0]["path"]))

    def test_manual_backup_notify_flag_validation_and_batch_silence(self):
        op = self.backup_and_wait("PPSA91001", notify=False)
        self.assertEqual(op["state"], "completed")
        self.assertIs(op.get("notification_requested"), False)
        default = self.backup_and_wait("PPSA91004")
        self.assertEqual(default["state"], "completed")
        self.assertTrue(default.get("notification_requested", True))
        bad = self.R("create_backup", {"title_id": "PPSA91001", "notify": "no"})
        self.assertEqual(error_code(bad), -32602)

    # -- destinations / fallback ------------------------------------------

    def test_fallback_to_usb_when_m2_missing(self):
        self.set_config({"fallback_enabled": True, "fallback_destination": "usb"})
        result(self.R("mock.set_scenario", {"m2_attached": False}))
        op = self.backup_and_wait("PPSA91001")
        self.assertEqual(op["state"], "completed")
        item = self.svc.store.get(op["result"]["backup_ids"][0])
        self.assertEqual(item["destination"], "usb")
        self.assertEqual(item["mirror"]["mount"], "/mnt/usb0")
        self.assertEqual(item["mirror"]["fallback_from"], "m2")
        self.assertTrue(item["mirror_errors"])
        self.assertTrue(op["result"]["partial"])
        self.assertTrue(self.adapter.mock_file(item["mirror"]["path"]))
        logs = result(self.R("get_logs", {"event": "destination_fallback"}))["logs"]
        self.assertTrue(logs)
        self.assertEqual(logs[0]["details"]["fallback_destination"], "usb")

    def test_fallback_also_used_when_primary_upload_fails_with_no_space(self):
        self.set_config({"fallback_enabled": True, "fallback_destination": "usb"})
        result(self.R("mock.set_scenario", {"m2_free_bytes": 100}))
        op = self.backup_and_wait("PPSA91001")
        self.assertEqual(op["state"], "completed")
        item = self.svc.store.get(op["result"]["backup_ids"][0])
        self.assertEqual(item["destination"], "usb")
        self.assertEqual(item["mirror"]["fallback_from"], "m2")
        self.assertEqual(item["mirror_errors"], [{"destination": "m2", "error_code": "E002"}])
        self.assertTrue(op["result"]["partial"])
        self.assertTrue(self.adapter.mock_file(item["mirror"]["path"]))
        self.assertEqual(self.adapter.mock_file("/mnt/ext1/PS5SaveGuard/PPSA91001/user_00000001/" + item["backup_id"] + ".zip"), None)

    def test_destination_unavailable_without_fallback(self):
        result(self.R("mock.set_scenario", {"m2_attached": False}))
        before = self.svc.store.count()
        op = self.backup_and_wait("PPSA91001")
        self.assertEqual(op["state"], "failed")
        self.assertEqual(op["error_code"], "E001")
        self.assertEqual(self.svc.store.count(), before)
        # no half-committed directory remains
        self.assertEqual(self.svc.store.max_numeric_id(), before)
        # with fallback enabled but USB removed as well -> E001
        self.set_config({"fallback_enabled": True})
        result(self.R("mock.set_scenario", {"usb_attached": False}))
        op2 = self.backup_and_wait("PPSA91001")
        self.assertEqual(op2["state"], "failed")
        self.assertEqual(op2["error_code"], "E001")
        self.assertEqual(self.svc.store.count(), before)

    def test_no_space_without_fallback_E002(self):
        result(self.R("mock.set_scenario", {"m2_free_bytes": 10}))
        before = self.svc.store.count()
        op = self.backup_and_wait("PPSA91001")
        self.assertEqual(op["state"], "failed")
        self.assertEqual(op["error_code"], "E002")
        self.assertEqual(self.svc.store.count(), before)

    def test_backup_failure_cleans_up(self):
        result(self.R("mock.set_scenario", {"backup_fails": True, "backup_fail_code": "E002"}))
        before = self.svc.store.count()
        op = self.backup_and_wait("PPSA91001")
        self.assertEqual(op["state"], "failed")
        self.assertEqual(op["error_code"], "E002")
        self.assertEqual(op["error"]["message_key"], "mock_backup_failed")
        self.assertEqual(self.svc.store.count(), before)
        self.assertEqual([p for p in self.svc.store.tmp_dir.iterdir() if p.name.startswith("job_")], [])
        # scenario cleared -> next backup works
        result(self.R("mock.set_scenario", {"backup_fails": False}))
        op2 = self.backup_and_wait("PPSA91001")
        self.assertEqual(op2["state"], "completed")

    def test_local_destination(self):
        self.set_config({"backup_destination": "local"})
        op = self.backup_and_wait("PPSA91001")
        self.assertEqual(op["state"], "completed")
        item = self.svc.store.get(op["result"]["backup_ids"][0])
        self.assertEqual(item["destination"], "local")
        self.assertIsNone(item["mirror"])
        ver = wait_op(self.svc, result(self.R("verify_backup", {"backup_id": item["backup_id"]}))["operation_id"])
        self.assertEqual(ver["state"], "completed")
        self.assertEqual(ver["result"]["mirror_status"], "none")

    # -- retention integration ---------------------------------------------

    def test_verify_integrity_false_marks_unverified_and_defers_pruning(self):
        self.set_config({"verify_integrity": False, "max_versions": 1, "keep_weekly_backup": False, "keep_monthly_backup": False})
        before_ids = {b["backup_id"] for b in self.backups_for("PPSA91001")}
        op = self.backup_and_wait("PPSA91001")
        self.assertEqual(op["state"], "completed")
        new_id = op["result"]["backup_ids"][0]
        new_meta = self.svc.store.get(new_id)
        self.assertEqual(new_meta["integrity_status"], "unverified")
        self.assertFalse(new_meta["mirror"]["verified"])
        self.assertEqual(len(new_meta["checksum"]), 64)
        after_ids = {b["backup_id"] for b in self.backups_for("PPSA91001")}
        self.assertEqual(after_ids, before_ids | {new_id})  # nothing pruned yet

        ver = wait_op(self.svc, result(self.R("verify_backup", {"backup_id": new_id}))["operation_id"])
        self.assertEqual(ver["state"], "completed")
        self.assertTrue(ver["result"]["mirror_ok"])
        remaining = {b["backup_id"] for b in self.backups_for("PPSA91001")}
        self.assertEqual(remaining, {new_id, "backup_000001"})  # newest + protected

    def test_retention_max_versions_keeps_protected(self):
        self.set_config({"max_versions": 2, "keep_weekly_backup": False, "keep_monthly_backup": False})
        op = self.backup_and_wait("PPSA91001")
        new_id = op["result"]["backup_ids"][0]
        remaining = {b["backup_id"] for b in self.backups_for("PPSA91001")}
        self.assertEqual(remaining, {new_id, "backup_000014", "backup_000001"})
        self.assertIsNone(self.svc.store.get("backup_000006"))
        # mirror copy of the pruned backup was removed as well
        self.assertIsNone(self.adapter.mock_file("/mnt/ext1/PS5SaveGuard/PPSA91001/user_00000001/backup_000006.zip"))
        logs = result(self.R("get_logs", {"event": "retention_pruned"}))["logs"]
        self.assertTrue(logs)
        self.assertIn("backup_000006", logs[0]["details"]["removed"])

    def test_retention_matches_pure_policy(self):
        self.set_config({"max_versions": 1, "keep_weekly_backup": True, "keep_monthly_backup": True})
        group_before = self.backups_for("PPSA91001")
        cfg = self.svc.config_manager.get()
        op = self.backup_and_wait("PPSA91001")
        new_id = op["result"]["backup_ids"][0]
        new_meta = self.svc.store.get(new_id)
        expected_removed = set(select_removals(group_before + [new_meta], cfg["max_versions"], cfg["keep_weekly_backup"], cfg["keep_monthly_backup"]))
        remaining = {b["backup_id"] for b in self.backups_for("PPSA91001")}
        expected_remaining = ({b["backup_id"] for b in group_before} | {new_id}) - expected_removed
        self.assertEqual(remaining, expected_remaining)
        self.assertIn(new_id, remaining)
        self.assertIn("backup_000001", remaining)  # protected

    def test_protected_new_backup_survives_pruning_as_oldest(self):
        self.set_config({"max_versions": 1, "keep_weekly_backup": False, "keep_monthly_backup": False})
        op1 = self.backup_and_wait("PPSA91001")
        first_new = op1["result"]["backup_ids"][0]
        result(self.R("protect_backup", {"backup_id": first_new, "protected": True}))
        op2 = self.backup_and_wait("PPSA91001")
        second_new = op2["result"]["backup_ids"][0]
        remaining = {b["backup_id"] for b in self.backups_for("PPSA91001")}
        self.assertEqual(remaining, {second_new, first_new, "backup_000001"})


if __name__ == "__main__":
    unittest.main()
