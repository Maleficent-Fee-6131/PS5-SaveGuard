"""Persistent runtime state: pause flag and monotonic ID counters.

Kept separately from the GUI-editable config because it is backend state, not
a user setting.
"""

from __future__ import annotations

import copy
import os
import threading
from pathlib import Path
from typing import Any, Callable

from .errors import SaveGuardError
from .util import atomic_write_json, read_json
from .version import STATE_SCHEMA_VERSION


class StateStore:
    def __init__(self, path: str | os.PathLike[str], log: Any = None) -> None:
        self.path = Path(path)
        self._log = log
        self._lock = threading.RLock()
        self._state: dict[str, Any] = {
            "schema_version": STATE_SCHEMA_VERSION,
            "paused": False,
            "next_job_seq": 1,
            "next_backup_seq": 1,
        }

    def load(self) -> dict[str, Any]:
        with self._lock:
            if self.path.exists():
                try:
                    doc = read_json(self.path)
                except Exception as exc:
                    if self._log:
                        self._log.warning("state_load_failed", f"Could not read state file: {exc}")
                    doc = None
                if isinstance(doc, dict):
                    self._state["paused"] = bool(doc.get("paused", False))
                    for key in ("next_job_seq", "next_backup_seq"):
                        try:
                            val = int(doc.get(key, 1))
                        except (TypeError, ValueError):
                            val = 1
                        self._state[key] = max(1, val)
            return copy.deepcopy(self._state)

    def _persist(self) -> None:
        try:
            atomic_write_json(self.path, self._state)
        except OSError as exc:
            raise SaveGuardError(
                "E099", "Could not save state", message_key="state_save_failed",
                details={"error": str(exc)},
            ) from exc

    def get(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._state)

    def set(self, **changes: Any) -> dict[str, Any]:
        with self._lock:
            self._state.update(changes)
            self._persist()
            return copy.deepcopy(self._state)

    def next_job_id(self) -> str:
        with self._lock:
            seq = int(self._state["next_job_seq"])
            self._state["next_job_seq"] = seq + 1
            self._persist()
            return f"job_{seq:06d}"

    def next_backup_id(self, at_least: int = 1) -> str:
        with self._lock:
            seq = max(int(self._state["next_backup_seq"]), int(at_least))
            self._state["next_backup_seq"] = seq + 1
            self._persist()
            return f"backup_{seq:06d}"

    def sync_backup_seq(self, next_value: int) -> None:
        with self._lock:
            if int(self._state["next_backup_seq"]) < int(next_value):
                self._state["next_backup_seq"] = int(next_value)
                self._persist()

    def next_job_seq_at_least(self, next_value: int) -> None:
        with self._lock:
            if int(self._state["next_job_seq"]) < int(next_value):
                self._state["next_job_seq"] = int(next_value)
                self._persist()
