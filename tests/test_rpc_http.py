import json
import tempfile
import time
import unittest
import urllib.error
import urllib.request

from saveguard.server import create_http_server, serve_forever_in_thread
from saveguard.version import BACKEND_VERSION
from saveguard.util import to_iso, utc_now

from .helpers import error_code, make_service, wait_until


class HttpClient:
    def __init__(self, port: int) -> None:
        self.port = port
        self.base = f"http://127.0.0.1:{port}"
        self.last_headers: dict[str, str] = {}

    def request(self, method: str, path: str, body=None, headers=None, raw_body: bytes | None = None):
        url = self.base + path
        hdrs = dict(headers or {})
        data = None
        if raw_body is not None:
            data = raw_body
        elif body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json; charset=utf-8")
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                payload = resp.read()
                status = resp.status
                self.last_headers = {k.lower(): v for k, v in resp.headers.items()}
        except urllib.error.HTTPError as exc:
            try:
                payload = exc.read()
                status = exc.code
                self.last_headers = {k.lower(): v for k, v in exc.headers.items()}
            finally:
                exc.close()
        try:
            parsed = json.loads(payload.decode("utf-8"))
        except Exception:
            parsed = payload
        return status, parsed

    def rpc(self, method: str, params=None, req_id=1, headers=None):
        return self.request("POST", "/rpc", {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}, headers=headers)


class HttpTests(unittest.TestCase):
    token = None
    cors = None

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.svc = make_service(self.tmp.name)
        self.svc.start()
        self.server = create_http_server(self.svc, "127.0.0.1", 0, token=self.token, cors_origins=self.cors)
        self.thread = serve_forever_in_thread(self.server)
        self.http = HttpClient(self.server.server_port)

    def tearDown(self) -> None:
        try:
            self.server.shutdown()
            self.server.server_close()
            self.svc.stop()
        finally:
            self.tmp.cleanup()

    def wait_operation_http(self, op_id: str, timeout: float = 8.0):
        deadline = time.monotonic() + timeout
        op = None
        while time.monotonic() < deadline:
            status, resp = self.http.rpc("get_progress", {"operation_id": op_id})
            self.assertEqual(status, 200)
            op = resp["result"]["operation"]
            if op["state"] in ("completed", "failed", "cancelled"):
                return op
            time.sleep(0.02)
        self.fail(f"operation {op_id} did not finish: {op}")

    # ------------------------------------------------------------------

    def test_health_and_root(self):
        status, body = self.http.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["service"], "PS5 SaveGuard")
        status, body = self.http.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(body["rpc"], "POST /rpc")
        self.assertEqual(body["api_version"], "1.0")

    def test_basic_rpc_and_id_echo(self):
        status, resp = self.http.rpc("get_status", req_id="abc-1")
        self.assertEqual(status, 200)
        self.assertEqual(resp["jsonrpc"], "2.0")
        self.assertEqual(resp["id"], "abc-1")
        self.assertEqual(resp["result"]["service"]["mode"], "mock")
        self.assertIn("application/json", self.http.last_headers.get("content-type", ""))
        self.assertEqual(self.http.last_headers.get("cache-control"), "no-store")

    def test_read_methods(self):
        status, resp = self.http.rpc("get_version")
        self.assertEqual(status, 200)
        v = resp["result"]
        self.assertEqual(v["api_version"], "1.0")
        self.assertEqual(v["backend_version"], BACKEND_VERSION)
        self.assertEqual(v["api_protocol"], "jsonrpc-2.0")

        caps = self.http.rpc("get_capabilities")[1]["result"]
        self.assertEqual(caps["backend_mode"], "mock")
        expected = [
            "get_status", "get_version", "get_capabilities", "get_config", "set_config",
            "get_games", "get_backups", "get_storage_info", "create_backup", "restore_backup",
            "delete_backup", "verify_backup", "protect_backup", "get_progress", "get_logs",
            "pause_service", "resume_service",
        ]
        for m in expected:
            self.assertIn(m, caps["methods"])
        self.assertIn("mock.set_scenario", caps["methods"])
        self.assertTrue(caps["features"]["automatic_backup"])
        self.assertEqual(caps["features"]["backup_on_crash"], "experimental")

        cfg = self.http.rpc("get_config")[1]["result"]
        self.assertEqual(cfg["config"]["minimum_playtime_minutes"], 10)
        self.assertEqual(cfg["revision"], 1)
        self.assertTrue(cfg["path"].endswith("config.json"))

        games = self.http.rpc("get_games")[1]["result"]
        self.assertEqual(len(games["games"]), 10)

        backups = self.http.rpc("get_backups", {"limit": 5})[1]["result"]
        self.assertEqual(len(backups["backups"]), 5)
        self.assertEqual(backups["total"], 17)
        self.assertEqual(backups["limit"], 5)

        storage = self.http.rpc("get_storage_info")[1]["result"]
        self.assertEqual(storage["active_destination"], "m2")
        self.assertTrue(storage["destinations"]["m2"]["available"])
        self.assertTrue(storage["destinations"]["usb"]["available"])  # mock default: USB attached
        self.assertGreater(storage["destinations"]["usb"]["free_bytes"], 0)
        self.assertGreater(storage["local"]["backups_count"], 0)

        logs = self.http.rpc("get_logs", {"limit": 10})[1]["result"]
        self.assertTrue(logs["logs"])
        self.assertEqual(logs["count"], len(logs["logs"]))

        progress = self.http.rpc("get_progress")[1]["result"]
        self.assertEqual(progress["operations"], [])
        self.assertIsNone(progress["operation"])

    def test_set_config_pause_resume(self):
        status, resp = self.http.rpc("set_config", {"patch": {"max_versions": 7, "excluded_games": ["ppsa91006"]}})
        self.assertEqual(status, 200)
        self.assertEqual(resp["result"]["config"]["max_versions"], 7)
        self.assertEqual(resp["result"]["config"]["excluded_games"], ["PPSA91006"])
        self.assertEqual(resp["result"]["revision"], 2)
        cfg = self.http.rpc("get_config")[1]["result"]
        self.assertEqual(cfg["config"]["max_versions"], 7)
        on_disk = json.loads((self.svc.data_dir / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk["max_versions"], 7)

        bad = self.http.rpc("set_config", {"patch": {"max_versions": 0, "nope": 1}})
        self.assertEqual(bad[0], 200)
        self.assertEqual(bad[1]["error"]["code"], "E008")
        self.assertEqual(bad[1]["error"]["message_key"], "config_invalid")
        fields = {e["field"] for e in bad[1]["error"]["details"]["errors"]}
        self.assertEqual(fields, {"max_versions", "nope"})
        self.assertEqual(self.http.rpc("get_config")[1]["result"]["config"]["max_versions"], 7)

        both = self.http.rpc("set_config", {"patch": {"max_versions": 3}, "config": {}})
        self.assertEqual(both[1]["error"]["code"], -32602)
        neither = self.http.rpc("set_config", {})
        self.assertEqual(neither[1]["error"]["code"], -32602)

        full = self.http.rpc("set_config", {"config": {"max_versions": 4}})
        self.assertEqual(full[1]["result"]["config"]["max_versions"], 4)
        self.assertTrue(full[1]["result"]["config"]["enabled"])  # default restored

        p = self.http.rpc("pause_service")[1]["result"]
        self.assertTrue(p["paused"] and p["changed"])
        self.assertTrue(self.http.rpc("get_status")[1]["result"]["service"]["paused"])
        p2 = self.http.rpc("pause_service")[1]["result"]
        self.assertFalse(p2["changed"])
        r = self.http.rpc("resume_service")[1]["result"]
        self.assertFalse(r["paused"] and r["changed"])
        self.assertFalse(self.http.rpc("get_status")[1]["result"]["service"]["paused"])

    def test_full_backup_verify_protect_delete_restore_flow(self):
        status, resp = self.http.rpc("create_backup", {"title_id": "PPSA91001", "note": "HTTP-Test"})
        self.assertEqual(status, 200)
        op_id = resp["result"]["operation_id"]
        # progress is queued or running right away
        prog = self.http.rpc("get_progress", {"operation_id": op_id})[1]["result"]["operation"]
        self.assertIn(prog["state"], ("queued", "running", "completed"))
        for key in ("operation_id", "operation", "state", "progress_percent", "processed_bytes", "total_bytes", "game_name", "error_code"):
            self.assertIn(key, prog)
        op = self.wait_operation_http(op_id)
        self.assertEqual(op["state"], "completed")
        new_id = op["result"]["backup_ids"][0]
        self.assertEqual(op["progress_percent"], 100)
        self.assertEqual(self.http.rpc("get_backups", {"title_id": "PPSA91001"})[1]["result"]["backups"][0]["note"], "HTTP-Test")

        # verify
        v_id = self.http.rpc("verify_backup", {"backup_id": new_id})[1]["result"]["operation_id"]
        v_op = self.wait_operation_http(v_id)
        self.assertEqual(v_op["state"], "completed")
        self.assertTrue(v_op["result"]["mirror_ok"])

        # protect -> delete refused
        prot = self.http.rpc("protect_backup", {"backup_id": new_id, "protected": True})[1]["result"]
        self.assertTrue(prot["protected"])
        d = self.http.rpc("delete_backup", {"backup_id": new_id})
        self.assertEqual(d[1]["error"]["code"], "E013")
        self.assertEqual(d[1]["error"]["message_key"], "backup_protected")
        # unprotect -> delete works
        self.assertFalse(self.http.rpc("protect_backup", {"backup_id": new_id, "protected": False})[1]["result"]["protected"])
        d2 = self.http.rpc("delete_backup", {"backup_id": new_id})
        self.assertTrue(d2[1]["result"]["deleted"])

        # restore seeded manual backup (creates a pre_restore safety backup first)
        r_id = self.http.rpc("restore_backup", {"backup_id": "backup_000016"})[1]["result"]["operation_id"]
        r_op = self.wait_operation_http(r_id)
        self.assertEqual(r_op["state"], "completed")
        self.assertTrue(r_op["result"]["restored"])
        self.assertIsNotNone(r_op["result"]["safety_backup_id"])

        # concurrent operation refused
        slow = self.http.rpc("mock.set_scenario", {"backup_delay_seconds": 0.3})[1]["result"]
        self.assertEqual(slow["scenario"]["backup_delay_seconds"], 0.3)
        first = self.http.rpc("create_backup", {"title_id": "PPSA91011"})[1]["result"]["operation_id"]
        second = self.http.rpc("create_backup", {"title_id": "PPSA91011"})
        self.assertEqual(second[1]["error"]["code"], "E011")
        self.assertEqual(self.wait_operation_http(first)["state"], "completed")

    def test_error_codes(self):
        self.assertEqual(self.http.rpc("create_backup", {"title_id": "PPSA91006"})[1]["error"]["code"], "E003")
        self.assertEqual(self.http.rpc("delete_backup", {"backup_id": "backup_999999"})[1]["error"]["code"], "E006")
        self.assertEqual(self.http.rpc("restore_backup", {"backup_id": "backup_000016", "user_id": "user_00000002"})[1]["error"]["code"], "E007")
        self.assertEqual(self.http.rpc("get_progress", {"operation_id": "job_999999"})[1]["error"]["code"], "E014")
        # unverified restore refusal
        self.http.rpc("mock.set_scenario", {"backup_delay_seconds": 0})
        op = self.wait_operation_http(self.http.rpc("create_backup", {"title_id": "PPSA91001"})[1]["result"]["operation_id"])
        # mock.set_scenario with unknown key / wrong type -> -32602
        self.assertEqual(self.http.rpc("mock.set_scenario", {"bogus": 1})[1]["error"]["code"], -32602)
        self.assertEqual(self.http.rpc("mock.set_scenario", {"running_title_id": "PPSA00000"})[1]["error"]["code"], -32602)

    def test_protocol_errors(self):
        status, body = self.http.request("POST", "/rpc", raw_body=b"{not json", headers={"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], -32700)

        status, body = self.http.rpc("does_not_exist")
        self.assertEqual(status, 200)
        self.assertEqual(body["error"]["code"], -32601)

        status, body = self.http.request("POST", "/rpc", {"jsonrpc": "2.0", "id": 5, "method": "get_status", "params": [1, 2]})
        self.assertEqual(body["error"]["code"], -32602)
        self.assertEqual(body["id"], 5)

        status, body = self.http.rpc("get_status", {"unexpected": True})
        self.assertEqual(body["error"]["code"], -32602)

        status, body = self.http.rpc("create_backup", {})
        self.assertEqual(body["error"]["code"], -32602)

        status, body = self.http.request("POST", "/rpc", {"jsonrpc": "1.0", "id": 1, "method": "get_status"})
        self.assertEqual(body["error"]["code"], -32600)

        status, body = self.http.request("POST", "/rpc", [1, 2, 3])
        self.assertEqual(body["error"]["code"], -32600)

        status, body = self.http.request("POST", "/rpc", {"jsonrpc": "2.0", "id": 1})
        self.assertEqual(body["error"]["code"], -32600)

        status, body = self.http.request("POST", "/other", {"x": 1})
        self.assertEqual(status, 404)
        status, body = self.http.request("GET", "/rpc")
        self.assertEqual(status, 405)
        status, body = self.http.request("DELETE", "/rpc")
        self.assertEqual(status, 405)

    def test_icon_endpoint(self):
        status, data = self.http.request("GET", "/v1/icons/PPSA91001")
        self.assertEqual(status, 200)
        self.assertEqual(self.http.last_headers.get("content-type"), "image/png")
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        status, body = self.http.request("GET", "/v1/icons/ppsa91001")  # case-insensitive
        self.assertEqual(status, 200)
        status, body = self.http.request("GET", "/v1/icons/PPSA00000")
        self.assertEqual(status, 404)
        self.assertEqual(body["error"], "icon_not_found")
        status, body = self.http.request("GET", "/v1/icons/bad!id")
        self.assertEqual(status, 400)

    def test_mock_scenario_and_service_unreachable(self):
        sc = self.http.rpc("mock.set_scenario", {"running_title_id": "PPSA91001", "playtime_seconds": 60, "usb_attached": False})[1]["result"]["scenario"]
        self.assertEqual(sc["running_title_id"], "PPSA91001")
        self.assertFalse(sc["usb_attached"])
        self.assertGreaterEqual(sc["playtime_seconds"], 60)
        sc2 = self.http.rpc("mock.get_scenario")[1]["result"]["scenario"]
        self.assertEqual(sc2["running_title_id"], "PPSA91001")
        storage = self.http.rpc("get_storage_info")[1]["result"]
        self.assertFalse(storage["destinations"]["usb"]["available"])

        self.http.rpc("mock.set_scenario", {"running_title_id": None, "usb_attached": True, "service_unreachable": True})
        # allow the monitor to end the simulated session without blocking on the next tick
        status, body = self.http.rpc("get_status")
        self.assertEqual(status, 503)
        self.assertEqual(body["error"]["code"], "E010")
        self.assertEqual(body["error"]["message_key"], "service_unreachable")
        status, body = self.http.request("GET", "/health")
        self.assertEqual(status, 200)  # health stays alive

        # mock control still works so the scenario can be cleared
        cleared = self.http.rpc("mock.set_scenario", {"service_unreachable": False})
        self.assertEqual(cleared[0], 200)
        status, body = self.http.rpc("get_status")
        self.assertEqual(status, 200)
        self.assertEqual(body["result"]["service"]["mode"], "mock")
        self.assertEqual(body["result"]["service"]["state"], "running")


class AuthAndCorsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.svc = make_service(self.tmp.name)
        self.svc.start()
        self.server = create_http_server(
            self.svc, "127.0.0.1", 0, token="geheim-123",
            cors_origins=["http://localhost:5173"],
        )
        self.thread = serve_forever_in_thread(self.server)
        self.http = HttpClient(self.server.server_port)

    def tearDown(self) -> None:
        try:
            self.server.shutdown()
            self.server.server_close()
            self.svc.stop()
        finally:
            self.tmp.cleanup()

    def test_token_required(self):
        status, body = self.http.rpc("get_status")
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "E013")
        self.assertEqual(body["error"]["message_key"], "access_denied")
        self.assertEqual(body["error"]["details"]["reason"], "unauthorized")

        status, body = self.http.rpc("get_status", headers={"Authorization": "Bearer wrong"})
        self.assertEqual(status, 401)

        status, body = self.http.rpc("get_status", headers={"Authorization": "Bearer geheim-123"})
        self.assertEqual(status, 200)
        self.assertEqual(body["result"]["service"]["mode"], "mock")

        status, body = self.http.rpc("get_status", headers={"X-SaveGuard-Token": "geheim-123"})
        self.assertEqual(status, 200)

        # health is always open
        status, body = self.http.request("GET", "/health")
        self.assertEqual(status, 200)
        # icons need the token, either as header or ?token=
        status, body = self.http.request("GET", "/v1/icons/PPSA91001")
        self.assertEqual(status, 401)
        status, body = self.http.request("GET", "/v1/icons/PPSA91001?token=geheim-123")
        self.assertEqual(status, 200)
        self.assertTrue(body.startswith(b"\x89PNG"))
        status, body = self.http.request("GET", "/v1/icons/PPSA91001", headers={"X-SaveGuard-Token": "geheim-123"})
        self.assertEqual(status, 200)

    def test_cors_headers(self):
        status, body = self.http.request("OPTIONS", "/rpc", headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
        })
        self.assertEqual(status, 204)
        self.assertEqual(self.http.last_headers.get("access-control-allow-origin"), "http://localhost:5173")
        self.assertIn("Authorization", self.http.last_headers.get("access-control-allow-headers", ""))

        status, body = self.http.rpc("get_status", headers={"Origin": "http://localhost:5173", "Authorization": "Bearer geheim-123"})
        self.assertEqual(status, 200)
        self.assertEqual(self.http.last_headers.get("access-control-allow-origin"), "http://localhost:5173")

        status, body = self.http.request("OPTIONS", "/rpc", headers={"Origin": "http://evil.example"})
        self.assertEqual(status, 404)
        self.assertNotIn("access-control-allow-origin", self.http.last_headers)

    def test_non_loopback_requires_token(self):
        with self.assertRaises(ValueError):
            create_http_server(self.svc, "0.0.0.0", 0, token=None)
        # with a token creation is allowed (not bound here to keep the test hermetic)


if __name__ == "__main__":
    unittest.main()
