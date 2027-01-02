"""Host test for game activity filtering (own GUI, system titles and legacy state).

Compiles tests/activity_host.c against the real sg_activity.c. Uses WSL on Windows
when direct POSIX tools are unavailable; never touches console paths.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STUB_USER = r'''#ifndef TEST_USER_H
#define TEST_USER_H
#include <stdint.h>
#include <sys/types.h>
#define SSTOP 4
struct kinfo_proc {
    int ki_structsize;
    pid_t ki_pid;
    uint64_t ki_runtime;
    int ki_stat;
};
#endif
'''
STUB_SYSCTL = r'''#ifndef TEST_SYSCTL_H
#define TEST_SYSCTL_H
#include <stddef.h>
#include <sys/types.h>
#include <sys/user.h>
#define CTL_KERN 1
#define KERN_PROC 14
#define KERN_PROC_PROC 14
int sysctl(int *name, unsigned int namelen, void *oldp, size_t *oldlenp, const void *newp, size_t newlen);
#endif
'''


def _wsl_path(p: Path) -> str:
    text = p.resolve().as_posix()
    if len(text) > 2 and text[1] == ":":
        return "/mnt/" + text[0].lower() + text[2:]
    return text


class ActivityHostTests(unittest.TestCase):
    def test_activity_filter_and_callbacks(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "sys").mkdir()
            (tmp / "sys" / "user.h").write_text(STUB_USER, encoding="ascii")
            (tmp / "sys" / "sysctl.h").write_text(STUB_SYSCTL, encoding="ascii")
            (tmp / "fixture").mkdir()
            src = str(ROOT / "tests" / "activity_host.c")
            common = str(ROOT / "payload" / "src" / "sg_common.c")
            if os.name != "nt":
                cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
                if not cc:
                    self.skipTest("no host C compiler found")
                exe = str(tmp / "activity_host")
                build = subprocess.run([cc, "-std=gnu11", "-pthread", "-I", str(tmp), "-I", str(ROOT / "payload" / "src"),
                                        '-DSG_DATA_DIR="./fixture"', src, common, "-lm", "-o", exe],
                                       capture_output=True, text=True)
                run_cmd, run_cwd = [exe], str(tmp)
            else:
                if not shutil.which("wsl"):
                    self.skipTest("WSL with a C compiler is required for the activity host test")
                exe = _wsl_path(tmp / "activity_host")
                build = subprocess.run(["wsl", "--exec", "cc", "-std=gnu11", "-pthread", "-I", _wsl_path(tmp),
                                        "-I", _wsl_path(ROOT / "payload" / "src"), '-DSG_DATA_DIR="./fixture"',
                                        _wsl_path(Path(src)), _wsl_path(Path(common)), "-lm", "-o", exe],
                                       capture_output=True, text=True)
                run_cmd, run_cwd = ["wsl", "--cd", _wsl_path(tmp), "--exec", "./activity_host"], None
            self.assertEqual(build.returncode, 0, f"activity host build failed:\n{build.stdout[-2500:]}\n{build.stderr[-2500:]}")
            run = subprocess.run(run_cmd, cwd=run_cwd, capture_output=True, text=True)
            output = run.stdout + run.stderr
            self.assertEqual(run.returncode, 0, output[-2500:])
            self.assertIn("activity host tests OK", output)


if __name__ == "__main__":
    unittest.main()
