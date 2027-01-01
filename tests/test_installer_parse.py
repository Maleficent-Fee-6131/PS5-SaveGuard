"""Host test for the installer's pure JSON/hash helpers (installer/parse.c).

Compiles installer/parse.c + installer/host_test.c with the host C compiler and runs the checks.
Skipped when no host compiler is available.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INSTALLER = ROOT / "installer"
VCVARS_CANDIDATES = [
    Path(r"C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"),
    Path(r"C:\Program Files\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"),
    Path(r"C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat"),
    Path(r"C:\Program Files\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvars64.bat"),
]


class InstallerParseTests(unittest.TestCase):
    def test_host_parser(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmpd = Path(tmp)
            exe = tmpd / "host_test.exe"
            if os.name == "nt":
                vcvars = next((p for p in VCVARS_CANDIDATES if p.is_file()), None)
                if vcvars is None:
                    self.skipTest("MSVC build tools (vcvars64.bat) not found")
                bat = tmpd / "build.bat"
                bat.write_text(
                    f'@echo off\r\ncall "{vcvars}" >nul 2>&1\r\n'
                    f'cl /nologo /W3 /Fe:host_test.exe "{INSTALLER / "parse.c"}" "{INSTALLER / "host_test.c"}"\r\n',
                    encoding="ascii",
                )
                build = subprocess.run(["cmd", "/c", str(bat)], capture_output=True, text=True, cwd=tmpd)
            else:
                cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
                if not cc:
                    self.skipTest("no host C compiler found")
                build = subprocess.run([cc, "-std=c11", "-Wall", "-Wextra", "-o", str(exe),
                                        str(INSTALLER / "parse.c"), str(INSTALLER / "host_test.c")],
                                       capture_output=True, text=True)
            if build.returncode != 0 or not exe.is_file():
                self.fail(f"host test build failed:\n{build.stdout[-2000:]}\n{build.stderr[-2000:]}")
            run = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("installer parse tests OK", run.stdout)


if __name__ == "__main__":
    unittest.main()
