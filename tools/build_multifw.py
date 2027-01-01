"""Rebuild all four ELF targets and the GUI using the same reviewed SDK runtime."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CRT_SHA256 = "45170bbe68703a47cd27dc4c481870c71494b21bbecea70bf1385f3a0a4fb970"


def main():
    default = Path(os.environ.get("TEMP", "/tmp")) / "opencode/crt1442/crt1.o"
    crt = Path(os.environ.get("PS5_CRT1") or default).resolve()
    if not crt.is_file() or hashlib.sha256(crt.read_bytes()).hexdigest() != CRT_SHA256:
        raise SystemExit("Set PS5_CRT1 to the reviewed multi-firmware crt1.o (see BUILD.md).")
    env = dict(os.environ, PS5_CRT1=str(crt))
    for script in ("tools/build_helpers.py", "payload/build.py",
                   "gui-fixes-v0.7.0/build_gui_fix7.py", "installer/build_installer.py"):
        subprocess.run([sys.executable, script], cwd=ROOT, env=env, check=True)


if __name__ == "__main__":
    main()
