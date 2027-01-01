import tempfile
import threading
import time
import unittest
from pathlib import Path

from saveguard.errors import AdapterError
from saveguard.eventlog import EventLog
from saveguard.monitor import Monitor

from .helpers import error_code, latest_backup_for, make_service, result, rpc, wait_op, wait_until


class FakeActivityAdapter:
    """Controllable adapter for testing the monitor without real timing."""

    def __init__(self) -> None:
        self.mode = "mock"
        self.current = "PPSA00001"
        self.totals = {"PPSA00001": 100, "PPSA00002": 500}
        self.names = {"PPSA00001": "Game One", "PPSA00002": "Game Two"}
        self.fail = False

    def get_activity(self):
        if self.fail:
            raise AdapterError("E010", "Console status unavailable")
        titles = [
            {
                "title_id": tid, "name": self.names.get(tid, tid), "total_seconds": total,
                "session_active": tid == self.current, "launches": 1, "last_launch_ts": 0, "last_seen_ts": 0,
            }
            for tid, total in self.totals.items()
        ]
        return {"current_title": self.current, "titles": titles}


class FakeClock:
    def __init__(self) -> None:
        self.wall = 1_800_000_000.0
        self.mono = 1000.0

    def advance(self, seconds: float) -> None:
        self.wall += seconds
        self.mono += seconds


class MonitorUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.log = EventLog(self.tmp.name)
        self.adapter = FakeActivityAdapter()
        self.clock = FakeClock()
        self.ended: list[dict] = []
        self.config = {"enabled": True}
        self.paused = False
        self.monitor = Monitor(
            self.adapter,
            lambda: dict(self.config),
            lambda: self.paused,
            self.ended.append,
            self.log,
            interval=0.01,
            crash_threshold=2,
            clock=lambda: self.clock.wall,
            mono=lambda: self.clock.mono,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_session_start_end_and_activity_delta(self):
        self.assertIsNone(self.monitor.current())
        self.monitor.tick()
        cur = self.monitor.current()
        self.assertEqual(cur["title_id"], "PPSA00001")
        self.assertEqual(cur["game_name"], "Game One")
        self.assertEqual(self.ended, [])
        # console counter advances by 600 s while only 5 s of wall time pass -> console counter wins
        self.clock.advance(5)
        self.adapter.totals["PPSA00001"] = 700
        self.monitor.tick()
        self.assertEqual(self.ended, [])
        self.adapter.current = ""
        self.clock.advance(1)
        self.monitor.tick()
        self.assertEqual(len(self.ended), 1)
        s = self.ended[0]
        self.assertEqual(s["title_id"], "PPSA00001")
        self.assertEqual(s["reason"], "exit")
        self.assertFalse(s["console_lost"])
        self.assertEqual(s["session_seconds"], 600)
        self.assertEqual(s["session_minutes"], 10)
        self.assertIsNone(self.monitor.current())

    def test_wall_clock_used_when_console_counter_does_not_move(self):
        self.monitor.tick()
        self.clock.advance(650)
        self.monitor.tick()
        self.adapter.current = ""
        self.clock.advance(1)
        self.monitor.tick()
        s = self.ended[0]
        self.assertEqual(s["session_seconds"], 651)
        self.assertEqual(s["session_minutes"], 11)

    def test_switch_between_two_games(self):
        self.monitor.tick()  # Game One starts
        self.clock.advance(100)
        self.adapter.totals["PPSA00001"] = 200
        self.adapter.current = "PPSA00002"
        self.adapter.totals["PPSA00002"] = 510
        self.monitor.tick()
        self.assertEqual(len(self.ended), 1)
        self.assertEqual(self.ended[0]["title_id"], "PPSA00001")
        self.assertEqual(self.ended[0]["reason"], "switch")
        self.assertEqual(self.ended[0]["session_seconds"], 100)
        cur = self.monitor.current()
        self.assertEqual(cur["title_id"], "PPSA00002")
        self.clock.advance(20)
        self.adapter.current = ""
        self.monitor.tick()
        self.assertEqual(len(self.ended), 2)
        self.assertEqual(self.ended[1]["title_id"], "PPSA00002")
        self.assertEqual(self.ended[1]["reason"], "exit")
        self.assertEqual(self.ended[1]["session_seconds"], 20)

    def test_console_outage_during_game_is_classified_as_crash(self):
        self.monitor.tick()
        self.clock.advance(30)
        self.adapter.totals["PPSA00001"] = 130
        self.monitor.tick()
        self.adapter.fail = True
        self.monitor.tick()
        self.assertFalse(self.monitor.current()["console_lost"])
        self.monitor.tick()  # second consecutive failure -> console_lost
        self.assertTrue(self.monitor.current()["console_lost"])
        self.assertEqual(self.ended, [])
        # console is back and reports the game ended; its final counter jumped to 700
        self.adapter.fail = False
        self.adapter.current = ""
        self.adapter.totals["PPSA00001"] = 700
        self.clock.advance(10)
        self.monitor.tick()
        self.assertEqual(len(self.ended), 1)
        s = self.ended[0]
        self.assertEqual(s["reason"], "crash")
        self.assertTrue(s["console_lost"])
        self.assertEqual(s["session_seconds"], 600)

    def test_transient_outage_while_game_keeps_running_is_not_a_crash(self):
        self.monitor.tick()
        self.adapter.fail = True
        self.monitor.tick()
        self.monitor.tick()
        self.assertTrue(self.monitor.current()["console_lost"])
        self.adapter.fail = False
        self.clock.advance(15)
        self.monitor.tick()  # still Game One -> recovers
        self.assertFalse(self.monitor.current()["console_lost"])
        self.assertEqual(self.ended, [])
        self.adapter.current = ""
        self.clock.advance(1)
        self.monitor.tick()
        self.assertEqual(self.ended[0]["reason"], "exit")

    def test_poll_error_does_not_kill_monitor(self):
        self.adapter.fail = True
        self.monitor.tick()
        self.monitor.tick()
        self.monitor.tick()
        self.assertEqual(self.ended, [])
        self.assertEqual(self.monitor.status()["poll_failures"], 3)
        self.adapter.fail = False
        self.monitor.tick()
        self.assertIsNotNone(self.monitor.current())
        self.assertEqual(self.monitor.status()["poll_failures"], 0)


class MonitorServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.svc = make_service(self.tmp.name, poll_interval=0.02)
        self.svc.start()

    def tearDown(self) -> None:
        try:
            self.svc.stop()
        finally:
            self.tmp.cleanup()

    def R(self, method, params=None):
        return rpc(self.svc, method, params or {})

    def scenario(self, **patch):
        return result(self.R("mock.set_scenario", patch))

    def logs(self, event):
        return result(self.R("get_logs", {"event": event, "limit": 50}))["logs"]

    def new_automatic(self, title_id):
        items = [b for b in result(self.R("get_backups", {"title_id": title_id, "limit": 1000}))["backups"] if b["backup_type"] == "automatic" and not str(b["source_fingerprint"]).startswith("seed_stale")]
        return items

    def wait_for_session(self):
        self.assertTrue(wait_until(lambda: result(self.R("get_status"))["automation"]["current_session"] is not None, timeout=3))

    def wait_for_automatic_backup(self, title_id, count=1, timeout=6):
        self.assertTrue(wait_until(lambda: len(self.new_automatic(title_id)) >= count and self.svc.jobs.active() is None, timeout=timeout))
        return self.new_automatic(title_id)[0]

    def test_full_auto_backup_after_game_exit(self):
        self.scenario(running_title_id="PPSA91001", playtime_seconds=700)
        self.wait_for_session()
        session = result(self.R("get_status"))["automation"]["current_session"]
        self.assertEqual(session["title_id"], "PPSA91001")
        self.assertEqual(session["game_name"], "Nebula Racer")
        # Restore is refused while the game runs
        r = self.R("restore_backup", {"backup_id": "backup_000006"})
        self.assertEqual(error_code(r), "E004")

        self.scenario(running_title_id=None)
        backup = self.wait_for_automatic_backup("PPSA91001")
        self.assertEqual(backup["backup_type"], "automatic")
        self.assertEqual(backup["trigger"], "game_exit")
        self.assertEqual(backup["session_minutes"], 12)
        self.assertEqual(backup["integrity_status"], "verified")
        self.assertEqual(backup["destination"], "m2")
        self.assertEqual(backup["game_name"], "Nebula Racer")
        ended = self.logs("game_ended")
        self.assertEqual(ended[0]["details"]["reason"], "exit")
        self.assertEqual(ended[0]["details"]["session_minutes"], 12)
        self.assertTrue(self.logs("auto_backup_queued"))
        self.assertTrue(self.logs("backup_completed"))

    def test_below_minimum_playtime_is_not_backed_up(self):
        self.scenario(running_title_id="PPSA91002", playtime_seconds=300)
        self.wait_for_session()
        self.scenario(running_title_id=None)
        self.assertTrue(wait_until(lambda: bool(self.logs("playtime_below_minimum")), timeout=3))
        entry = self.logs("playtime_below_minimum")[0]
        self.assertEqual(entry["details"]["title_id"], "PPSA91002")
        self.assertEqual(entry["details"]["minimum_seconds"], 600)
        self.assertEqual(self.new_automatic("PPSA91002"), [])
        self.assertFalse(self.logs("auto_backup_queued"))

    def test_minimum_playtime_zero_backs_up_immediately(self):
        result(self.R("set_config", {"patch": {"minimum_playtime_minutes": 0}}))
        self.scenario(running_title_id="PPSA91001", playtime_seconds=0)
        self.wait_for_session()
        self.scenario(running_title_id=None)
        backup = self.wait_for_automatic_backup("PPSA91001")
        self.assertEqual(backup["trigger"], "game_exit")

    def test_exit_backup_disabled(self):
        result(self.R("set_config", {"patch": {"backup_on_game_exit": False}}))
        self.scenario(running_title_id="PPSA91001", playtime_seconds=700)
        self.wait_for_session()
        self.scenario(running_title_id=None)
        self.assertTrue(wait_until(lambda: any(l["details"].get("reason") == "rule_disabled" for l in self.logs("auto_backup_skipped")), timeout=3))
        self.assertEqual(self.new_automatic("PPSA91001"), [])

    def test_pause_and_resume(self):
        p = result(self.R("pause_service"))
        self.assertTrue(p["paused"])
        self.assertTrue(p["changed"])
        self.assertTrue(result(self.R("pause_service"))["changed"] is False)
        self.scenario(running_title_id="PPSA91001", playtime_seconds=700)
        self.wait_for_session()
        self.scenario(running_title_id=None)
        self.assertTrue(wait_until(lambda: any(l["details"].get("reason") == "paused" for l in self.logs("auto_backup_skipped")), timeout=3))
        self.assertEqual(self.new_automatic("PPSA91001"), [])
        res = result(self.R("resume_service"))
        self.assertFalse(res["paused"])
        self.assertTrue(res["changed"])
        self.scenario(running_title_id="PPSA91001", playtime_seconds=650)
        self.wait_for_session()
        self.scenario(running_title_id=None)
        backup = self.wait_for_automatic_backup("PPSA91001")
        self.assertEqual(backup["trigger"], "game_exit")
        # pause flag is persisted
        import json
        state = json.loads((Path(self.tmp.name) / "state.json").read_text(encoding="utf-8"))
        self.assertFalse(state["paused"])

    def test_game_switch_backs_up_previous_game_only(self):
        self.scenario(running_title_id="PPSA91005", playtime_seconds=700)
        self.wait_for_session()
        time.sleep(0.05)
        self.scenario(running_title_id="PPSA91011", playtime_seconds=60)
        backup = self.wait_for_automatic_backup("PPSA91005")
        self.assertEqual(backup["trigger"], "game_switch")
        self.assertEqual(backup["backup_type"], "automatic")
        # second game still running and below minimum later -> no backup for it
        self.assertTrue(wait_until(lambda: (result(self.R("get_status"))["automation"]["current_session"] or {}).get("title_id") == "PPSA91011", timeout=3))
        time.sleep(0.05)
        self.scenario(running_title_id=None)
        self.assertTrue(wait_until(lambda: bool(self.logs("playtime_below_minimum")), timeout=3))
        self.assertEqual(self.new_automatic("PPSA91011"), [])
        ended = self.logs("game_ended")
        self.assertTrue(any(e["details"]["title_id"] == "PPSA91005" and e["details"]["reason"] == "switch" for e in ended))
        self.assertTrue(any(e["details"]["title_id"] == "PPSA91011" and e["details"]["reason"] == "exit" for e in ended))

    def test_excluded_game_is_not_backed_up(self):
        result(self.R("set_config", {"patch": {"excluded_games": ["PPSA91001"]}}))
        self.scenario(running_title_id="PPSA91001", playtime_seconds=700)
        self.wait_for_session()
        self.scenario(running_title_id=None)
        self.assertTrue(wait_until(lambda: any(l["details"].get("reason") == "excluded" for l in self.logs("auto_backup_skipped")), timeout=3))
        self.assertEqual(self.new_automatic("PPSA91001"), [])
        self.assertFalse(self.logs("auto_backup_queued"))

    def test_crash_rule_disabled_by_default(self):
        session = {"title_id": "PPSA91001", "name": "Nebula Racer", "reason": "crash", "session_seconds": 700, "session_minutes": 12, "console_lost": True}
        self.svc._on_session_end(session)
        self.assertTrue(any(l["details"].get("setting") == "backup_on_crash" for l in self.logs("auto_backup_skipped")))
        self.assertFalse(self.logs("auto_backup_queued"))

    def test_crash_backup_when_enabled(self):
        result(self.R("set_config", {"patch": {"backup_on_crash": True}}))
        session = {"title_id": "PPSA91001", "name": "Nebula Racer", "reason": "crash", "session_seconds": 700, "session_minutes": 12, "console_lost": True}
        self.svc._on_session_end(session)
        self.assertTrue(wait_until(lambda: bool(self.logs("auto_backup_queued")), timeout=2))
        queued = self.logs("auto_backup_queued")[0]
        op = wait_op(self.svc, queued["details"]["operation_id"], 6)
        self.assertEqual(op["state"], "completed")
        self.assertEqual(op["result"]["backups"][0]["backup_id"], self.new_automatic("PPSA91001")[0]["backup_id"])
        self.assertEqual(self.new_automatic("PPSA91001")[0]["trigger"], "game_crash")


if __name__ == "__main__":
    unittest.main()
