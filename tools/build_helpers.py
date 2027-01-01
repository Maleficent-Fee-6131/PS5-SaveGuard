#!/usr/bin/env python3
"""Build the PS5-React helper payloads updater.elf and relauncher.elf (FW 14.42).

Sources: tools/updater/updater.c and relauncher.c (from ps5-react, GPL-3.0-or-later,
see tools/updater/LICENSE.ps5-react). They are shipped inside the GUI exfat so the
runtime's SelfUpdate.arm()/updater mechanism can swap the running app image safely.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SRC = HERE / "updater"
OUT_DIR = ROOT / "payload" / "dist"
OBJ_DIR = ROOT / "payload" / "dist" / "obj-helpers"
TARGETS = [("updater.c", "updater.elf"), ("relauncher.c", "relauncher.elf")]


def main() -> int:
    is_win = os.name == "nt"
    llvm = Path(os.environ.get("LLVM_BIN", r"C:\Program Files\LLVM\bin" if is_win else "/usr/bin"))
    exe = ".exe" if is_win else ""
    clang = llvm / f"clang{exe}"
    lld = llvm / f"ld.lld{exe}"
    sdk_env = os.environ.get("PS5_SDK")
    if sdk_env:
        sdk = Path(sdk_env)
    else:
        cand = Path(os.environ.get("TEMP", "/tmp")) / "opencode" / "opt" / "ps5-payload-sdk"
        if not cand.exists():
            print("PS5_SDK is not set and the local default SDK was not found", file=sys.stderr)
            return 2
        sdk = cand
    crt_env = os.environ.get("PS5_CRT1")
    if crt_env:
        crt = Path(crt_env)
    else:
        cand = Path(os.environ.get("TEMP", "/tmp")) / "opencode" / "crt1442" / "crt1.o"
        crt = cand if cand.exists() else sdk / "target" / "user" / "homebrew" / "lib" / "crt1.o"
    if not sdk.is_dir() or not crt.is_file():
        print(f"SDK or crt1.o missing (sdk={sdk}, crt={crt})", file=sys.stderr)
        return 2
    OBJ_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cflags = [
        "--no-default-config", "--target=x86_64-sie-ps5",
        "-fvisibility-nodllstorageclass=default",
        "-isystem", str(sdk / "target" / "include"),
        "-isystem", str(sdk / "target" / "user" / "homebrew" / "include"),
        "-fno-stack-protector", "-fno-plt", "-femulated-tls", "-fPIC",
        "-Wall", "-Wextra", "-O2", "-std=gnu11",
    ]
    libs = ["-lc", "-lkernel_sys", "-lSceLibcInternal", "-lSceUserService", "-lSceSystemService"]
    for src_name, out_name in TARGETS:
        src = SRC / src_name
        obj = OBJ_DIR / (src.stem + ".o")
        out = OUT_DIR / out_name
        print("CC", src_name, flush=True)
        r = subprocess.run([str(clang), *cflags, "-c", str(src), "-o", str(obj)])
        if r.returncode != 0:
            return r.returncode
        print("LD", out_name, flush=True)
        r = subprocess.run([
            str(lld), "-m", "elf_x86_64", "-pie", "-e", "_start",
            "-T", str(sdk / "ldscripts" / "elf_x86_64.x"),
            "--eh-frame-hdr", "-z", "max-page-size=0x4000", "-mllvm", "-emulated-tls",
            "--hash-style=gnu",
            "-L", str(sdk / "target" / "lib"),
            "-L", str(sdk / "target" / "user" / "homebrew" / "lib"),
            "-o", str(out), str(crt), str(obj), *libs,
        ])
        if r.returncode != 0:
            return r.returncode
        print(f"built {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
