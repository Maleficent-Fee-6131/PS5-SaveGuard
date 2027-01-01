"""UPD2 host integration: real helper, simulated installer, HTTP agent and ShadowMount+."""
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


@unittest.skipUnless(os.name == "posix" and shutil.which("cc"), "run with Linux/WSL and cc")
class Handoff(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.exe = Path(cls.temp.name) / "helper"
        src = Path(__file__).resolve().parents[1] / "tools/updater/updater.c"
        subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-DUPDATER_HOST_TEST",
                        str(src), "-o", str(cls.exe)], check=True)

    def run_case(self, mode, scale=100):
        target = "0.10.6"
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        control = Path(tmp.name)
        installer = control / "saveguard_installer.elf"
        data = b"installer" * 8192
        installer.write_bytes(data)
        receipt = control / "install-receipt.txt"
        receipt.write_text("running:" + target)
        (control / "apply.txt").write_text(
            f"UPD2\nversion={target}\ninstaller={installer}\ninstaller_size={len(data)}\nrelaunch=1\n")
        versions = []
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                requests.append(self.path)
                version = "0.9.1" if mode == "legacy" or (mode == "lost" and versions) else target
                versions.append((version, time.monotonic()))
                self.reply(dict(ok=True, service="PS5 SaveGuard", version=version, time="now"))

            def do_POST(self):
                requests.append(self.path)
                self.reply(dict(images=[dict(path="/data/homebrew/PS5-SaveGuard.exfat",
                                             complete=True, source_available=mode != "missing", mounted=False)]))

            def reply(self, body):
                payload = json.dumps(body, separators=(",", ":")).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, args=(.01,), daemon=True).start()
        self.addCleanup(server.shutdown)
        loader = socket.socket()
        self.addCleanup(loader.close)
        loader.bind(("127.0.0.1", 0))
        loader.listen()
        loader.settimeout(5)
        with socket.socket() as lock:
            lock.bind(("127.0.0.1", 0))
            port = lock.getsockname()[1]
        env = dict(os.environ, UPDATER_LOCK_PORT=str(port), UPDATER_TIME_SCALE=str(scale),
                   UPDATER_LOADER_PORT=str(loader.getsockname()[1]), UPDATER_SM_PORT=str(server.server_port),
                   UPDATER_AGENT_PORT=str(server.server_port), UPDATER_REFUSE_LAUNCH=str(int(mode == "refused")))
        with subprocess.Popen([self.exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env) as proc:
            try:
                proc.stdin.write(f"UPD2\nPPSA99187\n{control}\n".encode())
                proc.stdin.flush()
                conn, _ = loader.accept()
                with conn:
                    with conn.makefile("rb") as stream:
                        self.assertEqual(stream.read(), data)
                    self.assertFalse(receipt.exists())
                    self.assertEqual((control / "install-request.txt").read_text(), target)
                    state = {"legacy": "reboot", "failed": "failed"}.get(mode, "running")
                    receipt.write_text(state + ":" + ("0.9.1" if mode == "wrong" else target))
                    conn.sendall(b"ok")
                proc.communicate(timeout=30)
            finally:
                if proc.poll() is None:
                    proc.kill()
        result = (control / "result.txt").read_text()
        log = (control / "updater.log").read_text()
        launches = control / "test-launches"
        self.assertNotIn("/agent/restart", requests)
        self.assertFalse((control / "install-request.txt").exists())
        self.assertEqual(launches.read_text() if launches.exists() else "",
                         "launch\n" if mode in ("success", "refused") else "", log)
        outcome = {"legacy": "reboot_required", "success": "applied"}.get(mode, "failed")
        self.assertIn("outcome=" + outcome, result, log)
        self.assertEqual(proc.returncode, int(outcome == "failed"))
        if mode == "success":
            self.assertGreaterEqual(versions[-1][1] - versions[0][1], 20 / scale)
            self.assertLess(log.index("Please wait 20 seconds"), log.index("waiting 20 seconds"))
            self.assertLess(log.index("waiting 20 seconds"), log.index("launch accepted"))
        if mode in ("legacy", "wrong", "failed"):
            self.assertNotIn("Please wait 20 seconds", log)
            self.assertEqual("Restart your PS5" in log, mode == "legacy")

    def test_success(self):
        self.run_case("success", int(os.getenv("SG_TEST_SCALE", "100")))

    def test_legacy_and_failure_paths(self):
        for mode in ("legacy", "failed", "wrong", "lost", "missing", "refused"):
            with self.subTest(mode=mode):
                self.run_case(mode)
