import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class SyncWorkerTests(unittest.TestCase):
    def test_worker_validation_and_d1_flow(self):
        test_file = ROOT / "sync" / "worker" / "worker.test.mjs"
        self.assertTrue(test_file.is_file())
        result = subprocess.run(
            ["node", str(test_file)], cwd=str(ROOT), capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("worker tests passed", result.stdout)


if __name__ == "__main__":
    unittest.main()
