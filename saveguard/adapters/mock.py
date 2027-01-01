"""Simulated console for GUI development and tests.

Everything the real PS5Upload adapter does is simulated here locally:
10 installed games (8 with saves, two profiles), volumes (internal, M.2,
USB), play activity, backup archive creation, restore, console file system.

The mock is controlled through ``mock.set_scenario`` (see GUI_INTEGRATION.md):
attach/detach USB or M.2, change free space, start/stop a simulated game with
a given play time, make backups or restores fail, make the service answer as
unreachable, tune simulated delays.
"""

from __future__ import annotations

import hashlib
import os
import struct
from functools import lru_cache
import tempfile
import threading
import time
import zipfile
import zlib
from pathlib import Path
from typing import Any, Callable

from ..errors import AdapterError, ERROR_DEFINITIONS
from ..util import atomic_write_bytes, is_safe_component, safe_unlink
from .base import platform_from_title, user_key_from_ps5, volume_kind

MiB = 1024 * 1024
GiB = 1024 * MiB

MOCK_USERS = [
    {"user_key": "user_00000001", "ps5_user_id": 1, "name": "Profile 1"},
    {"user_key": "user_00000002", "ps5_user_id": 2, "name": "Profile 2"},
]

# Exactly ten installed titles.  PPSA91006 and PPSA91009 intentionally have no
# save so "save not found" can be exercised.  PPSA91004 keeps its saves under
# the different save title PPSA91003 (like ELDEN RING / GTA V do on a real PS5).
_MOCK_GAME_DEFS: list[dict[str, Any]] = [
    {"title_id": "PPSA91001", "name": "Nebula Racer", "platform": "PS5", "version": "1.04",
     "origin": "pkg", "image_backed": False, "users": {1: 48 * MiB}, "play": 7200, "days_ago": 3},
    {"title_id": "PPSA91002", "name": "Pixel Quest", "platform": "PS5", "version": "1.12",
     "origin": "pkg", "image_backed": False, "users": {1: 12 * MiB, 2: 9 * MiB}, "play": 1500, "days_ago": 5},
    {"title_id": "PPSA91004", "name": "Harbor Lights", "platform": "PS5", "version": "2.01",
     "origin": "pkg", "image_backed": False, "save_title_id": "PPSA91003",
     "users": {1: 96 * MiB}, "play": 9300, "days_ago": 1},
    {"title_id": "PPSA91005", "name": "Skyward Temples", "platform": "PS5", "version": "1.30",
     "origin": "pkg", "image_backed": False, "users": {1: 64 * MiB, 2: 31 * MiB}, "play": 4200, "days_ago": 8},
    {"title_id": "PPSA91006", "name": "Frostline", "platform": "PS5", "version": "1.00",
     "origin": "pkg", "image_backed": False, "users": {}, "play": 0, "days_ago": 0},
    {"title_id": "CUSA91007", "name": "Neon Rally", "platform": "PS4", "version": "1.07",
     "origin": "pkg", "image_backed": False, "users": {1: 7 * MiB}, "play": 880, "days_ago": 14},
    {"title_id": "PPSA91008", "name": "Echoes of Orbit", "platform": "PS5", "version": "3.10",
     "origin": "registered", "image_backed": True, "users": {1: 205 * MiB}, "play": 36000, "days_ago": 2},
    {"title_id": "PPSA91009", "name": "Dungeon Draft", "platform": "PS5", "version": "1.00",
     "origin": "pkg", "image_backed": False, "users": {}, "play": 0, "days_ago": 0},
    {"title_id": "CUSA91010", "name": "Lakeside Farming", "platform": "PS4", "version": "1.20",
     "origin": "pkg", "image_backed": False, "users": {1: 22 * MiB, 2: 18 * MiB}, "play": 5400, "days_ago": 6},
    {"title_id": "PPSA91011", "name": "Ironwood Saga", "platform": "PS5", "version": "1.50",
     "origin": "pkg", "image_backed": False, "users": {1: 131 * MiB}, "play": 12000, "days_ago": 4},
]

SCENARIO_KEYS = {
    "running_title_id", "playtime_seconds", "usb_attached", "m2_attached",
    "m2_free_bytes", "usb_free_bytes", "internal_free_bytes",
    "restore_fails", "restore_fail_code", "backup_fails", "backup_fail_code",
    "backup_delay_seconds", "restore_delay_seconds", "service_unreachable",
}


@lru_cache(maxsize=64)
def make_icon_png(seed: str, size: int = 128) -> bytes:
    """Generate a small valid PNG cover (gradient, diagonal band, white frame)."""
    h = hashlib.sha256(seed.encode("utf-8")).digest()
    base = (60 + h[0] % 160, 60 + h[1] % 160, 60 + h[2] % 160)
    accent = (h[3], h[4], h[5])
    rows: list[bytes] = []
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            if x < 5 or y < 5 or x >= size - 5 or y >= size - 5:
                px = (245, 245, 245)
            elif abs(x - y) < 10:
                px = accent
            else:
                t = (x + y) / (2.0 * size)
                px = tuple(int(base[i] * (1 - 0.55 * t) + accent[i] * 0.55 * t) for i in range(3))
            row += bytes(px)
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


class MockAdapter:
    mode = "mock"

    def __init__(
        self,
        data_dir: str | os.PathLike[str],
        *,
        backup_delay: float = 1.6,
        restore_delay: float = 1.0,
        epoch: float | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self._tmp_dir = self.data_dir / "tmp" / "mock"
        self._tmp_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._epoch = float(epoch if epoch is not None else time.time())
        self._apps: dict[str, dict[str, Any]] = {}
        self._saves: list[dict[str, Any]] = []
        self._base_play: dict[str, int] = {}
        self._fs: dict[str, bytes] = {}
        self._dirs: set[str] = set()
        self._running_title: str | None = None
        self._session_started_mono: float = 0.0
        self._session_base_seconds: float = 0.0

        self._usb_attached = True
        self._m2_attached = True
        self._free_override: dict[str, int | None] = {"m2": None, "usb": None, "internal": None}
        self._restore_fails = False
        self._restore_fail_code = "E005"
        self._backup_fails = False
        self._backup_fail_code = "E001"
        self._backup_delay = float(backup_delay)
        self._restore_delay = float(restore_delay)
        self._service_unreachable = False

        for g in _MOCK_GAME_DEFS:
            tid = g["title_id"]
            save_title = g.get("save_title_id") or tid
            platform = g["platform"]
            self._apps[tid] = {
                "title_id": tid, "name": g["name"], "platform": platform, "origin": g["origin"],
                "image_backed": bool(g["image_backed"]), "system": False,
                "save_title_id": save_title, "installed": True, "game_version": g["version"],
            }
            self._base_play[tid] = int(g.get("play") or 0)
            for uid, size in g.get("users", {}).items():
                home = f"{uid:08x}"
                if platform == "PS4":
                    path = f"/user/home/{home}/savedata/{save_title}"
                else:
                    path = f"/user/home/{home}/savedata_prospero/{save_title}"
                self._saves.append(
                    {
                        "title_id": save_title,
                        "user_id": uid,
                        "user_key": user_key_from_ps5(uid),
                        "path": path,
                        "size": int(size),
                        "mtime": int(self._epoch - float(g.get("days_ago") or 1) * 86400 - uid * 137),
                        "kind": "ps4" if platform == "PS4" else "ps5",
                        "platform": platform,
                    }
                )
        self._saves.sort(key=lambda s: (s["title_id"], s["user_id"]))

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _game_for_title(self, title_id: str | None) -> dict[str, Any] | None:
        if not title_id:
            return None
        t = str(title_id).upper()
        if t in self._apps:
            return self._apps[t]
        for app in self._apps.values():
            if app["save_title_id"] == t:
                return app
        return None

    def _mount_of(self, path: str) -> str | None:
        if path.startswith("/mnt/ext"):
            return "/mnt/ext1"
        if path.startswith("/mnt/usb"):
            return "/mnt/usb0"
        if path.startswith("/data"):
            return "/data"
        return None

    def _check_attached(self, path: str) -> None:
        mount = self._mount_of(path)
        if mount == "/mnt/ext1" and not self._m2_attached:
            raise AdapterError("E009", "Drive removed", message_key="medium_removed", details={"mount": mount})
        if mount == "/mnt/usb0" and not self._usb_attached:
            raise AdapterError("E009", "Drive removed", message_key="medium_removed", details={"mount": mount})

    def _volume(self, mount: str) -> dict[str, Any]:
        if mount == "/data":
            total = 667_220_957_184
            free = self._free_override["internal"] if self._free_override["internal"] is not None else 512_000_000_000
            return {"path": "/data", "kind": "internal", "fs_type": "nullfs", "total_bytes": total, "free_bytes": int(free), "writable": True, "is_placeholder": False}
        if mount == "/mnt/ext1":
            total = 2_000_376_692_736
            free = self._free_override["m2"] if self._free_override["m2"] is not None else 1_150_000_000_000
            return {"path": "/mnt/ext1", "kind": "ext", "fs_type": "bfs", "total_bytes": total, "free_bytes": int(free), "writable": True, "is_placeholder": False}
        total = 256_060_514_304
        free = self._free_override["usb"] if self._free_override["usb"] is not None else 171_000_000_000
        return {"path": "/mnt/usb0", "kind": "usb", "fs_type": "exfat", "total_bytes": total, "free_bytes": int(free), "writable": True, "is_placeholder": False}

    def _mounted_volumes(self) -> list[dict[str, Any]]:
        vols = [self._volume("/data")]
        if self._m2_attached:
            vols.append(self._volume("/mnt/ext1"))
        if self._usb_attached:
            vols.append(self._volume("/mnt/usb0"))
        return vols

    def _finish_running_locked(self) -> None:
        if self._running_title is None:
            return
        title = self._running_title
        elapsed = max(0.0, time.monotonic() - self._session_started_mono)
        # "playtime_seconds" is credited when the simulated session ends; while
        # the game runs, the console counter only advances with real time (the
        # monitor measures the delta of the counter across the session).
        extra = self._session_base_seconds + elapsed
        self._base_play[title] = int(self._base_play.get(title, 0) + int(round(extra)))
        self._running_title = None
        self._session_base_seconds = 0.0
        self._session_started_mono = 0.0
        # A game wrote its saves while it was running: bump mtime so change
        # detection sees a new fingerprint.
        game = self._game_for_title(title)
        if game is not None:
            save_title = game["save_title_id"]
            stamp = int(max(time.time(), self._epoch))
            for save in self._saves:
                if save["title_id"] == save_title:
                    save["mtime"] = max(int(save["mtime"]) + 60, stamp)

    # ------------------------------------------------------------------
    # scenario control (mock only)
    # ------------------------------------------------------------------

    def set_scenario(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict):
            raise ValueError("scenario must be an object")
        unknown = [k for k in patch if k not in SCENARIO_KEYS]
        if unknown:
            raise ValueError(f"unknown scenario key(s): {', '.join(unknown)}")
        with self._lock:
            # validate first, then apply
            if "running_title_id" in patch:
                val = patch["running_title_id"]
                if val is not None and (not isinstance(val, str) or self._game_for_title(val) is None):
                    raise ValueError("running_title_id must be null or an installed mock title id")
            if "playtime_seconds" in patch:
                val = patch["playtime_seconds"]
                if isinstance(val, bool) or not isinstance(val, (int, float)) or val < 0:
                    raise ValueError("playtime_seconds must be a non-negative number")
            for key in ("usb_attached", "m2_attached", "restore_fails", "backup_fails", "service_unreachable"):
                if key in patch and not isinstance(patch[key], bool):
                    raise ValueError(f"{key} must be a boolean")
            for key in ("m2_free_bytes", "usb_free_bytes", "internal_free_bytes"):
                if key in patch:
                    val = patch[key]
                    if val is not None and (isinstance(val, bool) or not isinstance(val, int) or val < 0):
                        raise ValueError(f"{key} must be null or a non-negative integer")
            for key in ("backup_delay_seconds", "restore_delay_seconds"):
                if key in patch:
                    val = patch[key]
                    if isinstance(val, bool) or not isinstance(val, (int, float)) or val < 0 or val > 120:
                        raise ValueError(f"{key} must be between 0 and 120")
            for key in ("restore_fail_code", "backup_fail_code"):
                if key in patch:
                    val = patch[key]
                    if not isinstance(val, str) or val not in ERROR_DEFINITIONS:
                        raise ValueError(f"{key} must be a known error code like E005")

            # apply
            if "usb_attached" in patch:
                self._usb_attached = patch["usb_attached"]
            if "m2_attached" in patch:
                self._m2_attached = patch["m2_attached"]
            for key, dest in (("m2_free_bytes", "m2"), ("usb_free_bytes", "usb"), ("internal_free_bytes", "internal")):
                if key in patch:
                    self._free_override[dest] = patch[key]
            if "restore_fails" in patch:
                self._restore_fails = patch["restore_fails"]
            if "restore_fail_code" in patch:
                self._restore_fail_code = patch["restore_fail_code"]
            if "backup_fails" in patch:
                self._backup_fails = patch["backup_fails"]
            if "backup_fail_code" in patch:
                self._backup_fail_code = patch["backup_fail_code"]
            if "backup_delay_seconds" in patch:
                self._backup_delay = float(patch["backup_delay_seconds"])
            if "restore_delay_seconds" in patch:
                self._restore_delay = float(patch["restore_delay_seconds"])
            if "service_unreachable" in patch:
                self._service_unreachable = bool(patch["service_unreachable"])

            if "running_title_id" in patch:
                new_title = self._game_for_title(patch["running_title_id"])["title_id"] if patch["running_title_id"] else None
                if new_title == self._running_title:
                    if new_title is not None and "playtime_seconds" in patch:
                        self._session_base_seconds = float(patch["playtime_seconds"])
                        self._session_started_mono = time.monotonic()
                else:
                    self._finish_running_locked()
                    if new_title is not None:
                        self._running_title = new_title
                        self._session_base_seconds = float(patch.get("playtime_seconds", 0) or 0)
                        self._session_started_mono = time.monotonic()
            elif "playtime_seconds" in patch and self._running_title is not None:
                self._session_base_seconds = float(patch["playtime_seconds"])
                self._session_started_mono = time.monotonic()
        return self.get_scenario()

    def get_scenario(self) -> dict[str, Any]:
        with self._lock:
            play = None
            if self._running_title is not None:
                play = round(self._session_base_seconds + max(0.0, time.monotonic() - self._session_started_mono), 2)
            return {
                "running_title_id": self._running_title,
                "playtime_seconds": play,
                "usb_attached": self._usb_attached,
                "m2_attached": self._m2_attached,
                "m2_free_bytes": self._free_override["m2"],
                "usb_free_bytes": self._free_override["usb"],
                "internal_free_bytes": self._free_override["internal"],
                "restore_fails": self._restore_fails,
                "restore_fail_code": self._restore_fail_code,
                "backup_fails": self._backup_fails,
                "backup_fail_code": self._backup_fail_code,
                "backup_delay_seconds": self._backup_delay,
                "restore_delay_seconds": self._restore_delay,
                "service_unreachable": self._service_unreachable,
            }

    @property
    def service_unreachable(self) -> bool:
        with self._lock:
            return self._service_unreachable

    # ------------------------------------------------------------------
    # ConsoleAdapter: read-only
    # ------------------------------------------------------------------

    def health(self) -> dict[str, Any]:
        return {
            "connected": True,
            "adapter": "mock",
            "adapter_version": "mock-1.0",
            "engine_version": "mock",
            "console_name": "Mock-PS5",
            "firmware": "14.42 (simulated)",
            "address": "mock://localhost",
            "error": None,
        }

    def list_apps(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {k: v for k, v in app.items() if k != "game_version"}
                for app in self._apps.values()
            ]

    def list_saves(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(s) for s in self._saves]

    def list_volumes(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(v) for v in self._mounted_volumes()]

    def get_activity(self) -> dict[str, Any]:
        with self._lock:
            now = time.monotonic()
            elapsed = 0.0
            if self._running_title is not None:
                elapsed = max(0.0, now - self._session_started_mono)
            titles = []
            for tid, app in self._apps.items():
                base = int(self._base_play.get(tid, 0))
                total = base + (int(elapsed) if tid == self._running_title else 0)
                titles.append(
                    {
                        "title_id": tid,
                        "name": app["name"],
                        "total_seconds": total,
                        "session_active": tid == self._running_title,
                        "launches": 1 if (base > 0 or tid == self._running_title) else 0,
                        "last_launch_ts": int(self._epoch),
                        "last_seen_ts": int(self._epoch),
                    }
                )
            return {"current_title": self._running_title or "", "titles": titles}

    def get_app_details(self, title_id: str) -> dict[str, Any] | None:
        with self._lock:
            app = self._game_for_title(title_id)
            if app is None:
                return None
            return {
                "title_id": title_id.upper(),
                "name": app["name"],
                "platform": app["platform"],
                "game_version": app["game_version"],
            }

    def fetch_icon(self, title_id: str) -> tuple[bytes, str] | None:
        with self._lock:
            app = self._game_for_title(title_id)
            if app is None or not is_safe_component(title_id.upper()):
                return None
            return make_icon_png(app["title_id"] + "|" + app["name"]), "image/png"

    # ------------------------------------------------------------------
    # ConsoleAdapter: save archive
    # ------------------------------------------------------------------

    def _find_save_locked(self, save_title: str, user_id: int) -> dict[str, Any] | None:
        for s in self._saves:
            if s["title_id"] == save_title and int(s["user_id"]) == int(user_id):
                return s
        return None

    def _sleep_steps(self, duration: float, steps: int, cb: Callable[[float], None] | None = None) -> None:
        steps = max(1, steps)
        for i in range(1, steps + 1):
            if duration > 0:
                time.sleep(duration / steps)
            if cb is not None:
                try:
                    cb(i / steps)
                except Exception:
                    pass

    def create_save_archive(self, save_title_id: str, ps5_user_id: int, progress_cb: Callable[[float], None]) -> str:
        with self._lock:
            save = self._find_save_locked(save_title_id, ps5_user_id)
            if save is None:
                raise AdapterError(
                    "E003", "Save not found",
                    details={"title_id": save_title_id, "user_id": ps5_user_id},
                )
            save_snapshot = dict(save)
            fails = self._backup_fails
            fail_code = self._backup_fail_code
            delay = self._backup_delay
        self._tmp_dir.mkdir(parents=True, exist_ok=True)
        filename = f"mock_archive_{save_title_id}_{ps5_user_id:08x}_{int(time.time() * 1000)}.zip"
        path = self._tmp_dir / filename
        steps = 8
        for i in range(1, steps + 1):
            if delay > 0:
                time.sleep(delay / steps)
            if i == 4 and fails:
                raise AdapterError(fail_code, "Simulated backup failure", message_key="mock_backup_failed")
            try:
                progress_cb(i / steps)
            except Exception:
                pass
        # deterministic pseudo-random payload, different for each save/mtime
        seed = hashlib.sha256(f"{save_snapshot['title_id']}|{save_snapshot['user_id']}|{save_snapshot['mtime']}".encode()).digest()
        blob = (seed * 1024)  # 32 KiB
        info = {
            "mock": True,
            "title_id": save_snapshot["title_id"],
            "user_id": save_snapshot["user_id"],
            "path": save_snapshot["path"],
            "mtime": save_snapshot["mtime"],
            "size": save_snapshot["size"],
        }
        tmp_path = self._tmp_dir / (filename + ".part")
        import json as _json
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("savedata.bin", blob)
            zf.writestr("mock_save.json", _json.dumps(info, ensure_ascii=False, indent=2))
        os.replace(tmp_path, path)
        return str(path)

    def release_archive(self, path: str) -> None:
        try:
            p = Path(path)
            if p.parent == self._tmp_dir:
                safe_unlink(p)
        except Exception:
            pass

    def restore_save_archive(self, save_title_id: str, save_path: str, ps5_user_id: int, zip_path: str) -> None:
        with self._lock:
            fails = self._restore_fails
            fail_code = self._restore_fail_code
            delay = self._restore_delay
        steps = 4
        for _ in range(steps):
            if delay > 0:
                time.sleep(delay / steps)
        if fails:
            raise AdapterError(fail_code, f"Simulated restore failure ({fail_code})", message_key="mock_restore_failed")
        with self._lock:
            save = self._find_save_locked(save_title_id, ps5_user_id)
            if save is None:
                platform = "PS4" if "/savedata/" in save_path and "savedata_prospero" not in save_path else "PS5"
                save = {
                    "title_id": save_title_id, "user_id": int(ps5_user_id),
                    "user_key": user_key_from_ps5(int(ps5_user_id)), "path": save_path,
                    "size": 0, "mtime": 0, "kind": "ps4" if platform == "PS4" else "ps5", "platform": platform,
                }
                self._saves.append(save)
            save["mtime"] = max(int(save["mtime"]) + 60, int(time.time()))
            save["size"] = max(4096, int(save["size"]))

    # ------------------------------------------------------------------
    # ConsoleAdapter: console file system (virtual)
    # ------------------------------------------------------------------

    def mock_put_file(self, path: str, data: bytes) -> None:
        with self._lock:
            self._fs[path] = bytes(data)

    def mock_remove_file(self, path: str) -> None:
        with self._lock:
            self._fs.pop(path, None)

    def mock_file(self, path: str) -> bytes | None:
        with self._lock:
            return self._fs.get(path)

    def console_mkdir(self, path: str) -> None:
        with self._lock:
            self._check_attached(path)
            self._dirs.add(path)

    def upload_file(self, local_path: str, dest: str, progress_cb: Callable[[float], None]) -> None:
        with self._lock:
            self._check_attached(dest)
            data = Path(local_path).read_bytes()
            delay = self._backup_delay * 0.2
            mount = self._mount_of(dest)
        if mount:
            with self._lock:
                free = int(self._volume(mount)["free_bytes"])
            if len(data) > free:
                raise AdapterError("E002", "Insufficient storage space", details={"required_bytes": len(data), "free_bytes": free})
        steps = 4
        for i in range(1, steps + 1):
            if delay > 0:
                time.sleep(delay / steps)
            try:
                progress_cb(i / steps)
            except Exception:
                pass
        with self._lock:
            self._check_attached(dest)
            self._fs[dest] = data
            parent = dest.rsplit("/", 1)[0]
            while parent and parent not in ("", "/"):
                self._dirs.add(parent)
                parent = parent.rsplit("/", 1)[0]

    def console_delete(self, path: str) -> None:
        with self._lock:
            self._check_attached(path)
            self._fs.pop(path, None)
            self._dirs.discard(path)

    def console_hash_crc32(self, path: str) -> str:
        with self._lock:
            self._check_attached(path)
            data = self._fs.get(path)
        if data is None:
            raise AdapterError("E001", "File missing from drive", message_key="mirror_file_missing", details={"path": path})
        return format(zlib.crc32(data) & 0xFFFFFFFF, "08x")

    def console_stat(self, path: str) -> bool:
        with self._lock:
            self._check_attached(path)
            return path in self._fs or path in self._dirs
