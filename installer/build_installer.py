#!/usr/bin/env python3
"""Build installer/dist/saveguard_installer.elf: the self-contained PS5 SaveGuard installer.

It embeds the GUI image (gui-fixes-v0.7.0/PS5_SaveGuard_GUI_<VERSION>_Motion.exfat, zlib-compressed) and the
agent (payload/dist/ps5_saveguard_agent.elf, zlib-compressed) and is linked WITHOUT curl/OpenSSL: the
installer has no network code at all. Sending this single ELF to the console (Payload Manager/ELF loader) is
enough to install or repair SaveGuard without internet access; kstuff, the ELF loader and ShadowMount+ are the
only console-side requirements.

Build order: payload/build.py -> gui-fixes-v0.7.0/build_gui_fix6.py -> this script.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
VERSION = (ROOT / "VERSION").read_text(encoding="ascii").strip()
GUI_IMAGE = ROOT / "gui-fixes-v0.7.0" / f"PS5_SaveGuard_GUI_v{VERSION}_Motion.exfat"
AGENT_ELF = ROOT / "payload" / "dist" / "ps5_saveguard_agent.elf"
OUT = HERE / "dist" / "saveguard_installer.elf"
OBJ_DIR = HERE / "dist" / "obj"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> int:
    for required in (GUI_IMAGE, AGENT_ELF):
        if not required.is_file():
            print(f"missing build output: {required}", file=sys.stderr)
            return 2
    exfat = GUI_IMAGE.read_bytes()
    agent = AGENT_ELF.read_bytes()
    exfat_z = zlib.compress(exfat, 9)
    agent_z = zlib.compress(agent, 9)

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
    OUT.parent.mkdir(parents=True, exist_ok=True)

    (OBJ_DIR / "embedded_exfat.z").write_bytes(exfat_z)
    (OBJ_DIR / "embedded_agent.z").write_bytes(agent_z)
    (OBJ_DIR / "embedded_blobs.S").write_text(
        ".section .rodata\n"
        ".global sg_embedded_exfat_z\n.global sg_embedded_exfat_z_end\n"
        ".global sg_embedded_agent_z\n.global sg_embedded_agent_z_end\n"
        ".balign 16\n"
        "sg_embedded_exfat_z:\n.incbin \"embedded_exfat.z\"\n"
        "sg_embedded_exfat_z_end:\n"
        ".balign 16\n"
        "sg_embedded_agent_z:\n.incbin \"embedded_agent.z\"\n"
        "sg_embedded_agent_z_end:\n",
        encoding="ascii",
    )

    cflags = [
        "--no-default-config", "--target=x86_64-sie-ps5",
        "-fvisibility-nodllstorageclass=default",
        "-isystem", str(sdk / "target" / "include"),
        "-isystem", str(sdk / "target" / "user" / "homebrew" / "include"),
        "-fno-stack-protector", "-fno-plt", "-femulated-tls", "-fPIC",
        "-Wall", "-Wextra", "-O2", "-std=gnu11",
        "-I", str(ROOT / "payload" / "src"),
        f'-DSG_INSTALLER_VERSION="{VERSION}"',
        f'-DSG_EMBEDDED_EXFAT_SHA256="{sha256_bytes(exfat)}"',
        f'-DSG_EMBEDDED_AGENT_SHA256="{sha256_bytes(agent)}"',
        f"-DSG_EMBEDDED_EXFAT_SIZE={len(exfat)}ULL",
        f"-DSG_EMBEDDED_AGENT_SIZE={len(agent)}ULL",
    ]
    sources = [
        (HERE / "installer.c", OBJ_DIR / "installer.o"),
        (HERE / "parse.c", OBJ_DIR / "parse.o"),
        (ROOT / "payload" / "src" / "sg_sha256.c", OBJ_DIR / "sg_sha256.o"),
    ]
    objs: list[str] = []
    for src, obj in sources:
        print("CC", src.name, flush=True)
        r = subprocess.run([str(clang), *cflags, "-c", str(src), "-o", str(obj)])
        if r.returncode != 0:
            return r.returncode
        objs.append(str(obj))
    print("AS embedded_blobs.S", flush=True)
    r = subprocess.run([str(clang), "--no-default-config", "--target=x86_64-sie-ps5", "-c", "embedded_blobs.S",
                        "-o", str(OBJ_DIR / "embedded_blobs.o")], cwd=str(OBJ_DIR))
    if r.returncode != 0:
        return r.returncode
    objs.append(str(OBJ_DIR / "embedded_blobs.o"))
    libs = ["-lz", "-lSceNet", "-lc", "-lkernel_sys", "-lSceLibcInternal", "-lSceUserService", "-lSceSystemService", "-lm"]
    print("LD", OUT.name, flush=True)
    r = subprocess.run([
        str(lld), "-m", "elf_x86_64", "-pie", "-e", "_start",
        "-T", str(sdk / "ldscripts" / "elf_x86_64.x"),
        "--eh-frame-hdr", "-z", "max-page-size=0x4000", "-mllvm", "-emulated-tls",
        "--hash-style=gnu",
        "-L", str(sdk / "target" / "lib"),
        "-L", str(sdk / "target" / "user" / "homebrew" / "lib"),
        "-o", str(OUT), str(crt), *objs, *libs,
    ])
    if r.returncode != 0:
        return r.returncode
    data = OUT.read_bytes()
    print(json.dumps({
        "file": str(OUT), "size": len(data), "sha256": sha256_bytes(data),
        "version": VERSION,
        "embedded_exfat": {"size": len(exfat), "sha256": sha256_bytes(exfat), "compressed": len(exfat_z)},
        "embedded_agent": {"size": len(agent), "sha256": sha256_bytes(agent), "compressed": len(agent_z)},
        "network_code": "none (libcurl/OpenSSL not linked)",
    }, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
