#!/usr/bin/env python3
"""Build dist/ps5_saveguard_agent.elf for PS5 (FW 14.42) with LLVM + ps5-payload-dev SDK.

Environment:
  LLVM_BIN   directory with clang / ld.lld   (default: C:\\Program Files\\LLVM\\bin on Windows, /usr/bin otherwise)
  PS5_SDK    ps5-payload-dev SDK root        (default: %TEMP%/opencode/opt/ps5-payload-sdk when present)
  PS5_CRT1   crt1.o for FW 14.42             (default: %TEMP%/opencode/crt1442/crt1.o when present, else SDK default)
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "src"
VERSION = (HERE.parent / "VERSION").read_text(encoding="ascii").strip()
OUT = HERE / "dist" / "ps5_saveguard_agent.elf"
OBJ_DIR = HERE / "dist" / "obj"

SOURCES = [
    "sg_common.c",
    "sg_json.c",
    "sg_sha256.c",
    "sg_log.c",
    "sg_config.c",
    "sg_zip.c",
    "sg_meta.c",
    "sg_title_db.c",
    "sg_gamedb.c",
    "sg_native.c",
    "sg_saves.c",
    "sg_profiles.c",
    "sg_activity.c",
    "sg_engine.c",
    "sg_rpc.c",
    "sg_http.c",
]

LIBS = ["-lc", "-lkernel_sys", "-lSceLibcInternal", "-lSceUserService", "-lz", "-lsqlite3", "-lm"]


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
    if not clang.exists() or not lld.exists():
        print(f"clang/ld.lld not found under {llvm}", file=sys.stderr)
        return 2

    OBJ_DIR.mkdir(parents=True, exist_ok=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)

    cflags = [
        "--no-default-config", "--target=x86_64-sie-ps5",
        "-fvisibility-nodllstorageclass=default",
        "-isystem", str(sdk / "target" / "include"),
        "-isystem", str(sdk / "target" / "user" / "homebrew" / "include"),
        "-fno-stack-protector", "-fno-plt", "-femulated-tls", "-fPIC",
        "-Wall", "-Wextra", "-O2", "-std=gnu11",
        "-I", str(SRC),
        f'-DSG_VERSION="{VERSION}"',
    ]
    objs: list[str] = []
    for name in SOURCES:
        src = SRC / name
        obj = OBJ_DIR / (src.stem + ".o")
        cmd = [str(clang), *cflags, "-c", str(src), "-o", str(obj)]
        print("CC", name, flush=True)
        r = subprocess.run(cmd)
        if r.returncode != 0:
            return r.returncode
        objs.append(str(obj))

    ld = [
        str(lld), "-m", "elf_x86_64", "-pie", "-e", "_start",
        "-T", str(sdk / "ldscripts" / "elf_x86_64.x"),
        "--eh-frame-hdr", "-z", "max-page-size=0x4000", "-mllvm", "-emulated-tls",
        "--hash-style=gnu",
        "-L", str(sdk / "target" / "lib"),
        "-L", str(sdk / "target" / "user" / "homebrew" / "lib"),
        "-o", str(OUT), str(crt), *objs, *LIBS,
    ]
    print("LD", OUT.name, flush=True)
    r = subprocess.run(ld)
    if r.returncode != 0:
        return r.returncode
    print(f"built {OUT} ({OUT.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
