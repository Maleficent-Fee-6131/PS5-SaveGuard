#!/usr/bin/env python3
"""Assemble and verify the GitHub release assets for the version in ``VERSION``.

The in-app updater reads the newest stable release through the GitHub API and expects
these stable asset names:

  PS5-SaveGuard.exfat                       the GUI image (installed by the updater)
  saveguard_installer.elf                   self-contained installer (embedded GUI image + agent, no network code)
  SHA256SUMS.txt                            checksums of all release assets (local verification only)
  PS5-SaveGuard-<version>-source.zip        sources, build scripts, docs, screenshots

Usage:
  python tools/prepare_release.py --out DIR
  python tools/prepare_release.py --verify DIR
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION = (ROOT / "VERSION").read_text(encoding="ascii").strip()
GUI_IMAGE = ROOT / "gui-fixes-v0.7.0" / f"PS5_SaveGuard_GUI_v{VERSION}_Motion.exfat"
INSTALLER_ELF = ROOT / "installer" / "dist" / "saveguard_installer.elf"
ASSETS = {"PS5-SaveGuard.exfat", "saveguard_installer.elf", f"PS5-SaveGuard-{VERSION}-source.zip"}
ZIP_DATE = (2027, 1, 1, 0, 0, 0)
ALWAYS_EXCLUDED_DIRS = {".git", "__pycache__", ".pytest_cache", "live-test-data", ".wrangler"}
SOURCE_EXCLUDED_DIRS = ALWAYS_EXCLUDED_DIRS | {"backup_v0.1.1_fixed", "backup_v0.3.0_original", "gui-fixes-v0.3.0", "gui-fixes-v0.1.1", "obj", "obj-helpers"}
SOURCE_EXCLUDED_SUFFIXES = (".pyc", ".zip", ".exfat")
# The GUI build reads this base image; keep it in the source archive despite .exfat exclusion.
SOURCE_REQUIRED_FILES = {"gui-fixes-v0.4.0/PS5_SaveGuard_GUI_v0.4.0_Motion.exfat"}
TEXT_SUFFIXES = {
    ".py", ".md", ".txt", ".js", ".mjs", ".cjs", ".json", ".c", ".h", ".sql",
    ".toml", ".yaml", ".yml", ".xml", ".csv", ".gitignore", ".example", ".in",
}
TEXT_NAMES = {"VERSION", "LICENSE", ".gitignore"}


def _is_text(path: Path) -> bool:
    return path.suffix.lower() in TEXT_SUFFIXES or path.name in TEXT_NAMES


def _zip_bytes(path: Path) -> bytes:
    data = path.read_bytes()
    if _is_text(path):
        data = data.replace(b"\r\n", b"\n")
    return data


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _iter_files(root: Path, excluded_dirs: set[str], excluded_suffixes: tuple[str, ...],
                required_files: set[str] | None = None):
    required_files = required_files or set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in excluded_dirs)
        for name in sorted(filenames):
            path = Path(dirpath) / name
            rel = path.relative_to(root).as_posix()
            if name.lower().endswith(excluded_suffixes) and rel not in required_files:
                continue
            yield path


def _write_zip(zip_path: Path, root: Path, prefix: str, excluded_dirs: set[str], excluded_suffixes: tuple[str, ...],
               required_files: set[str] | None = None) -> int:
    count = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as zf:
        for path in _iter_files(root, excluded_dirs, excluded_suffixes, required_files):
            arc = prefix + "/" + path.relative_to(root).as_posix()
            info = zipfile.ZipInfo(arc, date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            data = _zip_bytes(path)
            with zf.open(info, "w", force_zip64=True) as dst:
                for start in range(0, len(data), 1024 * 1024):
                    dst.write(data[start:start + 1024 * 1024])
            count += 1
    return count


def parse_sums(text: str) -> dict[str, str]:
    sums: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        digest, _, name = line.partition("  ")
        if len(digest) != 64 or not name:
            raise ValueError(f"invalid checksum line: {line!r}")
        sums[name] = digest.lower()
    return sums


def write_sums(out_dir: Path, names: list[str]) -> dict[str, str]:
    sums = {name: sha256_file(out_dir / name) for name in names}
    text = "".join(f"{sums[name]}  {name}\n" for name in sorted(sums))
    (out_dir / "SHA256SUMS.txt").write_text(text, encoding="ascii", newline="\n")
    return sums


def unexpected_files(out_dir: Path) -> bool:
    extra = {p.name for p in out_dir.iterdir()} - ASSETS - {"SHA256SUMS.txt"}
    if extra:
        print(f"Use a clean release directory. Unexpected: {sorted(extra)}", file=sys.stderr)
    return bool(extra)


def verify(out_dir: Path) -> int:
    sums_path = out_dir / "SHA256SUMS.txt"
    if not sums_path.is_file():
        print(f"missing {sums_path}", file=sys.stderr)
        return 1
    sums = parse_sums(sums_path.read_text(encoding="ascii"))
    if unexpected_files(out_dir) or set(sums) != ASSETS:
        print("Release must contain exactly the installer, image, source ZIP and checksums.", file=sys.stderr)
        return 1
    failed = False
    for name, want in sums.items():
        path = out_dir / name
        if not path.is_file():
            print(f"MISSING {name}", file=sys.stderr)
            failed = True
            continue
        got = sha256_file(path)
        ok = got == want
        failed = failed or not ok
        print(("OK   " if ok else "FAIL ") + name)
    return 1 if failed else 0


def prepare(out_dir: Path) -> int:
    for required in (GUI_IMAGE, INSTALLER_ELF):
        if not required.is_file():
            print(f"missing build output: {required}", file=sys.stderr)
            return 1
    for rel in sorted(SOURCE_REQUIRED_FILES):
        if not (ROOT / rel).is_file():
            print(f"missing required source input: {ROOT / rel}", file=sys.stderr)
            return 1
    out_dir.mkdir(parents=True, exist_ok=True)
    if unexpected_files(out_dir):
        return 1
    (out_dir / "PS5-SaveGuard.exfat").write_bytes(GUI_IMAGE.read_bytes())
    (out_dir / "saveguard_installer.elf").write_bytes(INSTALLER_ELF.read_bytes())
    names = ["PS5-SaveGuard.exfat", "saveguard_installer.elf"]
    source_zip = out_dir / f"PS5-SaveGuard-{VERSION}-source.zip"
    source_count = _write_zip(source_zip, ROOT, f"PS5_SaveGuard_v{VERSION}", SOURCE_EXCLUDED_DIRS,
                              SOURCE_EXCLUDED_SUFFIXES, SOURCE_REQUIRED_FILES)
    names.append(source_zip.name)
    sums = write_sums(out_dir, names)
    report = {
        "version": VERSION,
        "out": str(out_dir),
        "source_files": source_count,
        "assets": {name: {"size": (out_dir / name).stat().st_size, "sha256": digest} for name, digest in sorted(sums.items())},
    }
    print(json.dumps(report, indent=1))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, help="directory to write the release assets into")
    parser.add_argument("--verify", type=Path, help="verify SHA256SUMS.txt and the assets in this directory")
    parser.add_argument("--skip-snapshot", action="store_true", help=argparse.SUPPRESS)  # legacy invocation
    args = parser.parse_args()
    if args.verify:
        return verify(args.verify)
    if not args.out:
        parser.error("--out or --verify is required")
    return prepare(args.out)


if __name__ == "__main__":
    raise SystemExit(main())
