"""Event log: an in-memory ring buffer plus a rotating JSON-lines file.

The GUI reads the log through ``get_logs``.  Log entries are deliberately
small and machine readable:

    {"ts":"2026-12-30T20:45:00Z","level":"info","event":"backup_completed",
     "message":"Backup ... created","details":{...}}
"""

from __future__ import annotations

import json
import os
import sys
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

from .util import ensure_dir, to_iso, utc_now

LEVELS = {"debug": 10, "info": 20, "warning": 30, "error": 40}
_MAX_FILE_BYTES = 2 * 1024 * 1024
_BACKUP_GENERATIONS = 3


class EventLog:
    def __init__(self, data_dir: str | os.PathLike[str], memory_size: int = 600, echo: bool = False) -> None:
        self.log_dir = Path(data_dir) / "logs"
        self.log_path = self.log_dir / "saveguard.log"
        self._memory: deque[dict[str, Any]] = deque(maxlen=memory_size)
        self._lock = threading.RLock()
        self._echo = echo
        self._file_enabled = True
        ensure_dir(self.log_dir)

    def set_file_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._file_enabled = bool(enabled)

    # -- writing -----------------------------------------------------------

    def log(self, level: str, event: str, message: str = "", **details: Any) -> dict[str, Any]:
        level = level.lower()
        if level not in LEVELS:
            level = "info"
        entry: dict[str, Any] = {
            "ts": to_iso(utc_now()),
            "level": level,
            "event": event,
            "message": message,
        }
        if details:
            entry["details"] = details
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            self._memory.append(entry)
            # Errors and warnings are always written, even when the user
            # switched file logging off; debug/info are skipped in that case.
            if self._file_enabled or level in ("warning", "error"):
                try:
                    self._rotate_if_needed()
                    with open(self.log_path, "a", encoding="utf-8", newline="\n") as fh:
                        fh.write(line + "\n")
                except OSError:
                    # Logging must never crash the service.
                    pass
        if self._echo:
            try:
                print(f"{entry['ts']} {level.upper():7s} {event}: {message}", file=sys.stderr, flush=True)
            except Exception:
                pass
        return entry

    def debug(self, event: str, message: str = "", **details: Any) -> dict[str, Any]:
        return self.log("debug", event, message, **details)

    def info(self, event: str, message: str = "", **details: Any) -> dict[str, Any]:
        return self.log("info", event, message, **details)

    def warning(self, event: str, message: str = "", **details: Any) -> dict[str, Any]:
        return self.log("warning", event, message, **details)

    def error(self, event: str, message: str = "", **details: Any) -> dict[str, Any]:
        return self.log("error", event, message, **details)

    def _rotate_if_needed(self) -> None:
        try:
            if self.log_path.stat().st_size < _MAX_FILE_BYTES:
                return
        except OSError:
            return
        # saveguard.log.3 is discarded, .2 -> .3, .1 -> .2, log -> .1
        for i in range(_BACKUP_GENERATIONS, 1, -1):
            older = self.log_path.with_name(f"{self.log_path.name}.{i - 1}")
            newer = self.log_path.with_name(f"{self.log_path.name}.{i}")
            if older.exists():
                try:
                    os.replace(older, newer)
                except OSError:
                    pass
        try:
            os.replace(self.log_path, self.log_path.with_name(self.log_path.name + ".1"))
        except OSError:
            pass

    # -- reading -----------------------------------------------------------

    def query(
        self,
        *,
        level: str | None = None,
        since: str | float | int | None = None,
        limit: int = 100,
        event: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return the newest ``limit`` matching entries, newest first."""
        min_level = LEVELS.get((level or "debug").lower(), 0)
        since_iso: str | None = None
        if isinstance(since, (int, float)):
            dt = datetime.fromtimestamp(float(since), tz=utc_now().tzinfo)
            since_iso = to_iso(dt)
        elif isinstance(since, str) and since.strip():
            since_iso = since.strip()
        with self._lock:
            items = list(self._memory)
        out: list[dict[str, Any]] = []
        for entry in reversed(items):
            if LEVELS.get(entry.get("level", "info"), 0) < min_level:
                continue
            if since_iso is not None and entry.get("ts", "") < since_iso:
                continue
            if event and entry.get("event") != event:
                continue
            out.append(entry)
            if len(out) >= limit:
                break
        return out

    def count(self) -> int:
        with self._lock:
            return len(self._memory)
