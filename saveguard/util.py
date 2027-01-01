"""Small standard-library helpers shared by all modules.

No third-party packages are used anywhere in PS5 SaveGuard.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator


# ---------------------------------------------------------------------------
# Time
# ---------------------------------------------------------------------------

def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_iso(dt: datetime | None = None) -> str:
    """UTC timestamp in the exact format used by the backup metadata: 2026-12-30T20:45:00Z."""
    dt = dt or utc_now()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: str) -> datetime:
    """Parse an ISO-8601 timestamp (with Z or offset) into an aware UTC datetime."""
    text = value.strip()
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def now_ms() -> int:
    return int(time.time() * 1000)


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

def ensure_dir(path: str | os.PathLike[str]) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def atomic_write_bytes(path: str | os.PathLike[str], data: bytes) -> None:
    """Write ``data`` to ``path`` atomically (temp file in the same folder + os.replace)."""
    target = Path(path)
    ensure_dir(target.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_text(path: str | os.PathLike[str], text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_json(path: str | os.PathLike[str], obj: Any) -> None:
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    atomic_write_text(path, text)


def read_json(path: str | os.PathLike[str]) -> Any:
    with open(path, "rb") as fh:
        raw = fh.read()
    return json.loads(raw.decode("utf-8-sig"))


def safe_unlink(path: str | os.PathLike[str]) -> bool:
    try:
        os.unlink(path)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


def remove_tree(path: str | os.PathLike[str]) -> bool:
    try:
        shutil.rmtree(path)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


def dir_size(path: str | os.PathLike[str]) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def copy_file_fsync(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> int:
    """Copy a file in chunks, fsync the destination and return the number of bytes copied."""
    ensure_dir(Path(dst).parent)
    copied = 0
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        while True:
            chunk = fin.read(1024 * 1024)
            if not chunk:
                break
            fout.write(chunk)
            copied += len(chunk)
        fout.flush()
        os.fsync(fout.fileno())
    return copied


# ---------------------------------------------------------------------------
# Hashes / ZIP
# ---------------------------------------------------------------------------

def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(
    path: str | os.PathLike[str],
    chunk_size: int = 1024 * 1024,
    progress: Callable[[int, int], None] | None = None,
) -> str:
    """SHA-256 of a file, lowercase hex.  ``progress(done, total)`` is optional."""
    total = 0
    try:
        total = os.path.getsize(path)
    except OSError:
        total = 0
    h = hashlib.sha256()
    done = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    return h.hexdigest()


def crc32_file(
    path: str | os.PathLike[str],
    chunk_size: int = 1024 * 1024,
    progress: Callable[[int, int], None] | None = None,
) -> str:
    """CRC-32 of a file as 8 lowercase hex digits (same value PS5Upload reports)."""
    try:
        total = os.path.getsize(path)
    except OSError:
        total = 0
    crc = 0
    done = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            crc = zlib.crc32(chunk, crc)
            done += len(chunk)
            if progress:
                progress(done, total)
    return format(crc & 0xFFFFFFFF, "08x")


def crc32_hex(data: bytes) -> str:
    return format(zlib.crc32(data) & 0xFFFFFFFF, "08x")


def inspect_zip(path: str | os.PathLike[str], deep: bool = True) -> dict[str, Any]:
    """Inspect a ZIP archive.

    Returns ``{ok, entries, uncompressed_size, compressed, error}``.
    ``deep=True`` reads every entry and verifies its CRC (the expensive part);
    ``deep=False`` only reads the central directory.
    """
    result: dict[str, Any] = {
        "ok": False,
        "entries": 0,
        "uncompressed_size": 0,
        "compressed": True,
        "error": None,
    }
    try:
        with zipfile.ZipFile(path, "r") as zf:
            infos = zf.infolist()
            result["entries"] = len(infos)
            result["uncompressed_size"] = sum(i.file_size for i in infos)
            result["compressed"] = any(i.compress_type != zipfile.ZIP_STORED for i in infos)
            if len(infos) == 0:
                result["error"] = "archive_is_empty"
                return result
            if deep:
                bad = zf.testzip()
                if bad is not None:
                    result["error"] = f"crc_mismatch:{bad}"
                    return result
            result["ok"] = True
    except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
        result["error"] = str(exc)
    return result


def iter_archive_members(zf: zipfile.ZipFile) -> Iterator[zipfile.ZipInfo]:
    for info in zf.infolist():
        if not info.is_dir():
            yield info


# ---------------------------------------------------------------------------
# Misc
# ---------------------------------------------------------------------------

_SAFE_TITLE = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-")


def is_safe_component(value: str) -> bool:
    """True for a single path component made of letters, digits, '_' and '-' only."""
    return bool(value) and all(c in _SAFE_TITLE for c in value)


def is_safe_title_id(value: str) -> bool:
    return bool(value) and len(value) <= 32 and all(c in _SAFE_TITLE for c in value)


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def tail_lines(path: str | os.PathLike[str], max_lines: int) -> list[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
        return lines[-max_lines:]
    except OSError:
        return []
