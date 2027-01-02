import json
import os
import tempfile
import threading
import unittest
import urllib.parse
import zipfile
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from saveguard.adapters.base import (
    default_save_path,
    normalize_user_id,
    platform_from_title,
    ps5_id_from_user_key,
    user_key_from_ps5,
)
from saveguard.adapters.ps5upload import Ps5UploadAdapter
from saveguard.errors import AdapterError, classify_ps5upload_error


class BaseHelpersTests(unittest.TestCase):
    def test_user_key_roundtrip(self):
        self.assertEqual(user_key_from_ps5(459611846), "user_1b651ec6")
        self.assertEqual(ps5_id_from_user_key("user_1b651ec6"), 459611846)
        self.assertEqual(user_key_from_ps5(1), "user_00000001")
        with self.assertRaises(ValueError):
            ps5_id_from_user_key("user_xyz")

    def test_normalize_user_id(self):
        self.assertEqual(normalize_user_id("user_1b651ec6"), "user_1b651ec6")
        self.assertEqual(normalize_user_id(459611846), "user_1b651ec6")
        self.assertEqual(normalize_user_id("459611846"), "user_1b651ec6")
        self.assertEqual(normalize_user_id("user_1B651EC6"), "user_1b651ec6")
        for bad in ("", "user_123", "abc", -1, 2 ** 33, True, None, 3.5):
            self.assertIsNone(normalize_user_id(bad), bad)

    def test_default_save_path(self):
        self.assertEqual(default_save_path("PPSA01325", "user_1b651ec6", "PS5"), "/user/home/1b651ec6/savedata_prospero/PPSA01325")
        self.assertEqual(default_save_path("CUSA00109", "user_1b651ec6", "PS4"), "/user/home/1b651ec6/savedata/CUSA00109")

    def test_platform_from_title(self):
        self.assertEqual(platform_from_title("PPSA01325"), "PS5")
        self.assertEqual(platform_from_title("CUSA00109"), "PS4")
        self.assertEqual(platform_from_title("PPSA01325", "ps4"), "PS4")

    def test_error_classification(self):
        cases = {
            "There is not enough space on the drive": "E002",
            "This save belongs to a different user": "E007",
            "Close the game first, it is running": "E004",
            "No such file or directory": "E003",
            "The USB drive was removed": "E009",
            "checksum mismatch while reading the archive": "E005",
            "Permission denied": "E013",
            "something odd happened": "E099",
        }
        for text, expected in cases.items():
            self.assertEqual(classify_ps5upload_error(text)[0], expected, text)
        self.assertEqual(classify_ps5upload_error("?", 403)[0], "E013")
        self.assertEqual(classify_ps5upload_error("?", 502)[0], "E001")


class _FakeEngine:
    """In-process HTTP server imitating the PS5Upload engine routes the adapter uses."""

    def __init__(self, backup_dir: str) -> None:
        self.backup_dir = backup_dir
        self.fs: dict[str, bytes] = {}
        self.dirs: set[str] = set()
        self.requests: list[tuple[str, str, dict]] = []
        self.restore_calls: list[dict] = []
        self.jobs: dict[str, dict] = {}
        self.counter = 0
        engine = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def _send(self, status, obj, content_type="application/json", raw=None):
                payload = raw if raw is not None else json.dumps(obj).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def _body(self):
                n = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}

            def do_GET(self):
                parsed = urllib.parse.urlsplit(self.path)
                path = parsed.path
                query = urllib.parse.parse_qs(parsed.query)
                engine.requests.append(("GET", path, {k: v[0] for k, v in query.items()}))
                if path == "/api/version":
                    self._send(200, {"version": "14.0.15", "caps": {"rar": True}})
                elif path == "/api/consoles":
                    self._send(200, {"consoles": [{"host": "10.0.0.50", "name": "Fake-PS5", "id": "x"}]})
                elif path == "/api/ps5/status":
                    self._send(200, {"ps5_kernel": "r231233/releases/14.42 Dec 10 2026", "version": "14.0.15"})
                elif path == "/api/ps5/apps/installed":
                    titles = [
                        {"title_id": "PPSA10001", "title_name": "Alpha", "origin": "pkg", "image_backed": False, "system": False},
                        {"title_id": "PPSA10002", "title_name": "Beta", "origin": "registered", "image_backed": True, "system": False,
                         "save_title_id": "PPSA10003"},
                    ]
                    self._send(200, {"source": "console", "titles": titles, "registered_unavailable": False, "incomplete": False})
                elif path == "/api/ps5/saves/list":
                    saves = [
                        {"kind": "ps5", "mtime": 1700000000, "path": "/user/home/00000001/savedata_prospero/PPSA10001", "size": 4096, "title_id": "PPSA10001", "user_id": 1},
                        {"kind": "ps5", "mtime": 1700000001, "path": "/user/home/00000001/savedata_prospero/sce_backup", "size": 0, "title_id": "sce_backup", "user_id": 1},
                        {"kind": "ps4", "mtime": 1700000002, "path": "/user/home/00000002/savedata/CUSA10004", "size": 2048, "title_id": "CUSA10004", "user_id": 2},
                    ]
                    self._send(200, {"saves": saves})
                elif path == "/api/ps5/volumes":
                    vols = [
                        {"path": "/data", "fs_type": "nullfs", "total_bytes": 1000, "free_bytes": 500, "writable": True, "is_placeholder": False},
                        {"path": "/mnt/ext1", "fs_type": "bfs", "total_bytes": 2000, "free_bytes": 900, "writable": True, "is_placeholder": False},
                        {"path": "/mnt/usb0", "fs_type": "exfat", "total_bytes": 0, "free_bytes": 0, "writable": False, "is_placeholder": True},
                    ]
                    self._send(200, {"volumes": vols})
                elif path == "/api/ps5/activity/get":
                    self._send(200, {"current_title": "ppsa10001", "titles": [
                        {"title_id": "PPSA10001", "name": "Alpha", "total_seconds": 900, "session_active": True, "launches": 2, "last_launch_ts": 1, "last_seen_ts": 2},
                    ]})
                elif path == "/api/save-backup":
                    self._send(200, {"settings": {"dir": engine.backup_dir, "keep": 5, "enabled": False}, "status": {}, "suggested_dir": engine.backup_dir})
                elif path.startswith("/api/jobs/"):
                    self._send(200, engine.jobs.get(path.rsplit("/", 1)[-1], {"result": None}))
                elif path == "/api/games/PPSA10001":
                    self._send(200, {"title": "Alpha Deluxe", "platform": "PS5", "consoles": [{"version": "1.23"}]})
                elif path == "/api/ps5/app-icon":
                    # deliberately a JPEG mime type: covers are not always PNG
                    self._send(200, None, content_type="image/jpeg", raw=b"\xff\xd8\xff\xe0fakejpeg")
                elif path == "/api/ps5/hw/storage":
                    self._send(500, {"error": "boom"})
                else:
                    self._send(404, {"error": "not found"})

            def do_POST(self):
                path = urllib.parse.urlsplit(self.path).path
                body = self._body()
                engine.requests.append(("POST", path, body))
                addr = body.get("addr")
                if path == "/api/save-backup/now":
                    title, uid = body["title_id"], int(body["user_id"])
                    name = f"{title}_user{uid:08x}_2026-12-30_120000.zip"
                    target = Path(engine.backup_dir) / "PPSA10001" / "PS5-ABC" / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
                        zf.writestr("savedata.bin", b"x" * 5000)
                    self._send(200, {"ok": True, "file": name})
                elif path == "/api/save-backup/restore-file":
                    engine.restore_calls.append(body)
                    if "fail" in str(body.get("zip")):
                        self._send(502, {"error": "The game must not be running while restoring"})
                    else:
                        self._send(200, {"ok": True})
                elif path == "/api/ps5/fs/mkdir":
                    engine.dirs.add(body["path"])
                    self._send(200, {"ok": True})
                elif path == "/api/ps5/fs/delete":
                    engine.fs.pop(body["path"], None)
                    self._send(200, {"ok": True})
                elif path == "/api/ps5/fs/hash":
                    data = engine.fs.get(body["path"])
                    if data is None:
                        self._send(200, {"crc32": None, "size": None, "err": "no such file"})
                    else:
                        self._send(200, {"crc32": zlib.crc32(data) & 0xFFFFFFFF, "size": len(data), "err": None})
                elif path == "/api/ps5/fs/stat":
                    p = body["path"]
                    if p in engine.fs:
                        self._send(200, {"kind": "file", "size": len(engine.fs[p]), "mtime": 0, "mode": 0, "dev": 0})
                    elif p in engine.dirs:
                        self._send(200, {"kind": "dir", "size": 0, "mtime": 0, "mode": 0, "dev": 0})
                    else:
                        self._send(200, {"exists": False})
                elif path == "/api/transfer/file":
                    engine.counter += 1
                    jid = f"J{engine.counter}"
                    data = Path(body["src"]).read_bytes()
                    engine.fs[body["dest"]] = data
                    engine.jobs[jid] = {"job_id": jid, "result": "done", "bytes": len(data), "type": "job_summary"}
                    self._send(202, {"job_id": jid})
                else:
                    self._send(404, {"error": "not found"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Ps5UploadAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.backup_dir = Path(self.tmp.name) / "ps5upload-backups"
        self.backup_dir.mkdir()
        self.engine = _FakeEngine(str(self.backup_dir))
        self.adapter = Ps5UploadAdapter(self.engine.url, timeout=5.0)

    def tearDown(self):
        self.engine.close()
        self.tmp.cleanup()

    def test_read_only_mapping(self):
        health = self.adapter.health()
        self.assertTrue(health["connected"])
        self.assertEqual(health["adapter_version"], "14.0.15")
        self.assertEqual(health["console_name"], "Fake-PS5")
        self.assertEqual(health["firmware"], "14.42")
        self.assertEqual(health["address"], "10.0.0.50")  # resolved from /api/consoles because none was configured

        apps = self.adapter.list_apps()
        self.assertEqual([a["title_id"] for a in apps], ["PPSA10001", "PPSA10002"])
        self.assertEqual(apps[1]["save_title_id"], "PPSA10003")
        self.assertEqual(apps[1]["platform"], "PS5")
        self.assertTrue(apps[1]["image_backed"])

        saves = self.adapter.list_saves()
        self.assertEqual(len(saves), 2)  # sce_backup filtered out
        self.assertEqual(saves[0]["user_key"], "user_00000001")
        self.assertEqual(saves[0]["platform"], "PS5")
        self.assertEqual(saves[1]["user_key"], "user_00000002")
        self.assertEqual(saves[1]["platform"], "PS4")

        vols = self.adapter.list_volumes()
        self.assertEqual([(v["path"], v["kind"]) for v in vols], [("/data", "internal"), ("/mnt/ext1", "ext"), ("/mnt/usb0", "usb")])
        self.assertTrue(vols[2]["is_placeholder"])

        act = self.adapter.get_activity()
        self.assertEqual(act["current_title"], "PPSA10001")
        self.assertEqual(act["titles"][0]["total_seconds"], 900)

        details = self.adapter.get_app_details("PPSA10001")
        self.assertEqual(details["name"], "Alpha Deluxe")
        self.assertEqual(details["game_version"], "1.23")
        self.assertIsNone(self.adapter.get_app_details("bad!"))

        icon = self.adapter.fetch_icon("PPSA10001")
        self.assertEqual(icon[1], "image/jpeg")
        self.assertTrue(icon[0].startswith(b"\xff\xd8"))

    def test_backup_archive_upload_hash_delete_restore(self):
        progress = []
        src = self.adapter.create_save_archive("PPSA10001", 1, progress.append)
        self.assertTrue(os.path.isabs(src))
        self.assertTrue(src.endswith(".zip"))
        self.assertTrue(progress and progress[-1] == 1.0)
        self.assertTrue(Path(src).is_file())
        self.adapter.release_archive(src)
        self.assertTrue(Path(src).is_file())  # PS5Upload's own backup is never deleted by SaveGuard

        dest = "/mnt/ext1/PS5SaveGuard/PPSA10001/user_00000001/backup_000001.zip"
        self.adapter.console_mkdir(os.path.dirname(dest))
        self.assertTrue("/mnt/ext1/PS5SaveGuard/PPSA10001/user_00000001" in self.engine.dirs)
        uprog = []
        self.adapter.upload_file(src, dest, uprog.append)
        self.assertTrue(uprog and uprog[-1] == 1.0)
        self.assertEqual(self.engine.fs[dest], Path(src).read_bytes())
        self.assertEqual(self.adapter.console_hash_crc32(dest), format(zlib.crc32(Path(src).read_bytes()) & 0xFFFFFFFF, "08x"))
        self.assertTrue(self.adapter.console_stat(dest))
        self.assertFalse(self.adapter.console_stat("/mnt/ext1/nope"))

        self.adapter.console_delete(dest)
        self.assertFalse(self.adapter.console_stat(dest))
        self.adapter.console_delete(dest)  # deleting a missing file is not an error (file already gone)

        self.adapter.restore_save_archive("PPSA10001", "/user/home/00000001/savedata_prospero/PPSA10001", 1, src)
        call = self.engine.restore_calls[-1]
        self.assertEqual(call["title_id"], "PPSA10001")
        self.assertEqual(call["user_id"], 1)
        self.assertEqual(call["save_path"], "/user/home/00000001/savedata_prospero/PPSA10001")
        self.assertEqual(call["addr"], "10.0.0.50")

    def test_restore_error_is_classified(self):
        with self.assertRaises(AdapterError) as ctx:
            self.adapter.restore_save_archive("PPSA10001", "/x", 1, "/tmp/fail-case.zip")
        self.assertEqual(ctx.exception.code, "E004")

    def test_missing_backup_dir_is_reported(self):
        self.adapter2 = Ps5UploadAdapter(self.engine.url, address="10.0.0.50", timeout=5.0)
        # handler always reports the existing dir; point it at a removed folder instead
        self.engine.backup_dir = str(Path(self.tmp.name) / "does-not-exist")
        with self.assertRaises(AdapterError) as ctx:
            self.adapter2.create_save_archive("PPSA10001", 1, lambda f: None)
        self.assertEqual(ctx.exception.code, "E001")
        self.assertEqual(ctx.exception.message_key, "ps5upload_backup_dir_missing")

    def test_health_failure_on_unreachable_engine(self):
        adapter = Ps5UploadAdapter("http://127.0.0.1:9", address="10.0.0.50", timeout=0.4)
        health = adapter.health()
        self.assertFalse(health["connected"])
        self.assertEqual(health["error"], "PS5Upload engine unavailable")
        with self.assertRaises(AdapterError) as ctx:
            adapter.list_apps()
        self.assertEqual(ctx.exception.code, "E010")
        self.assertEqual(ctx.exception.message_key, "ps5upload_unreachable")


@unittest.skipUnless(os.environ.get("SG_LIVE_READONLY") == "1", "set SG_LIVE_READONLY=1 to query the real PS5Upload engine (read-only)")
class LiveReadOnlyTests(unittest.TestCase):
    """Read-only smoke test against a running PS5Upload engine + PS5.  No writes."""

    def test_live_read_only(self):
        from saveguard.service import create_live_service

        with tempfile.TemporaryDirectory() as tmp:
            svc = create_live_service(tmp, ps5upload_url=os.environ.get("SG_PS5UPLOAD_URL", "http://127.0.0.1:19113"))
            try:
                res = svc.handle_request({"jsonrpc": "2.0", "id": 1, "method": "get_status", "params": {}})[1]
                self.assertNotIn("error", res, f"live get_status failed: {res.get('error')}")
                self.assertEqual(res["result"]["service"]["mode"], "live")
                self.assertTrue(res["result"]["console"]["connected"], res["result"]["console"])
                res = svc.handle_request({"jsonrpc": "2.0", "id": 2, "method": "get_games", "params": {}})[1]
                self.assertNotIn("error", res, f"live get_games failed: {res.get('error')}")
                self.assertGreater(len(res["result"]["games"]), 0)
                res = svc.handle_request({"jsonrpc": "2.0", "id": 3, "method": "get_storage_info", "params": {}})[1]
                self.assertNotIn("error", res, f"live get_storage_info failed: {res.get('error')}")
                self.assertIn("destinations", res["result"])
            finally:
                svc.stop()


if __name__ == "__main__":
    unittest.main()
