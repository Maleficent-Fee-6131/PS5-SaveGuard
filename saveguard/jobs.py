"""Operation/job tracking with the progress model required by the GUI.

Every time-consuming action (backup, restore, verify) is an operation with one
of the states: queued, running, verifying, completed, failed, cancelled.
The manager only keeps the most recent operations in memory.
"""

from __future__ import annotations

import copy
import threading
from typing import Any

from .errors import SaveGuardError
from .util import clamp, to_iso, utc_now

ACTIVE_STATES = ("queued", "running", "verifying")
TERMINAL_STATES = ("completed", "failed", "cancelled")
ALL_STATES = ACTIVE_STATES + TERMINAL_STATES
_MAX_HISTORY = 200


class OperationManager:
    def __init__(self, state: Any, log: Any = None) -> None:
        self._state = state
        self._log = log
        self._lock = threading.RLock()
        self._ops: dict[str, dict[str, Any]] = {}

    # -- creation ----------------------------------------------------------

    def create(
        self,
        operation: str,
        game_name: str | None = None,
        *,
        title_id: str | None = None,
        backup_id: str | None = None,
        user_id: str | None = None,
        total_bytes: int = 0,
        message_key: str | None = None,
        message: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            op_id = self._state.next_job_id()
            now = to_iso(utc_now())
            op = {
                "operation_id": op_id,
                "operation": operation,
                "state": "queued",
                "progress_percent": 0,
                "processed_bytes": 0,
                "total_bytes": max(0, int(total_bytes or 0)),
                "game_name": game_name or "",
                "error_code": None,
                "error": None,
                "title_id": title_id,
                "backup_id": backup_id,
                "user_id": user_id,
                "stage": "queued",
                "message_key": message_key,
                "message": message,
                "created_at": now,
                "started_at": None,
                "finished_at": None,
                "updated_at": now,
                "result": None,
            }
            self._ops[op_id] = op
            self._trim_locked()
            return copy.deepcopy(op)

    def _trim_locked(self) -> None:
        if len(self._ops) <= _MAX_HISTORY:
            return
        removable = [
            op_id for op_id, op in self._ops.items()
            if op["state"] in TERMINAL_STATES
        ]
        removable.sort(key=self._numeric_id)
        while len(self._ops) > _MAX_HISTORY and removable:
            victim = removable.pop(0)
            self._ops.pop(victim, None)

    @staticmethod
    def _numeric_id(op_id: str) -> int:
        try:
            return int(str(op_id).rsplit("_", 1)[-1])
        except (ValueError, IndexError):
            return 0

    # -- updates -----------------------------------------------------------

    def update(self, op_id: str, **fields: Any) -> dict[str, Any]:
        with self._lock:
            op = self._ops.get(op_id)
            if op is None:
                raise SaveGuardError("E014", details={"operation_id": op_id})
            if "state" in fields and fields["state"] is not None:
                new_state = str(fields["state"])
                if new_state not in ALL_STATES:
                    raise ValueError(f"invalid operation state: {new_state}")
                if new_state != op["state"]:
                    if new_state == "running" and op["started_at"] is None:
                        op["started_at"] = to_iso(utc_now())
                    if new_state in TERMINAL_STATES:
                        op["finished_at"] = to_iso(utc_now())
                    op["state"] = new_state
            for key, value in fields.items():
                if key == "state" or value is None and key in ("progress_percent", "processed_bytes", "total_bytes"):
                    continue
                if key == "progress_percent":
                    value = float(clamp(float(value), 0.0, 100.0))
                    if value.is_integer():
                        value = int(value)
                elif key in ("processed_bytes", "total_bytes"):
                    value = max(0, int(value))
                op[key] = value
            if op["state"] == "completed":
                op["progress_percent"] = 100
                if isinstance(op.get("total_bytes"), int) and op["total_bytes"] > 0:
                    op["processed_bytes"] = op["total_bytes"]
            op["updated_at"] = to_iso(utc_now())
            return copy.deepcopy(op)

    def progress(
        self,
        op_id: str,
        percent: float | None = None,
        *,
        processed_bytes: int | None = None,
        total_bytes: int | None = None,
        stage: str | None = None,
        message_key: str | None = None,
        message: str | None = None,
    ) -> dict[str, Any]:
        fields: dict[str, Any] = {}
        if percent is not None:
            fields["progress_percent"] = percent
        if processed_bytes is not None:
            fields["processed_bytes"] = processed_bytes
        if total_bytes is not None:
            fields["total_bytes"] = total_bytes
        if stage is not None:
            fields["stage"] = stage
        if message_key is not None:
            fields["message_key"] = message_key
        if message is not None:
            fields["message"] = message
        return self.update(op_id, **fields)

    def finish(self, op_id: str, state: str, *, result: Any = None, error: Any = None) -> dict[str, Any]:
        fields: dict[str, Any] = {"state": state}
        if result is not None:
            fields["result"] = result
        if error is not None:
            err_dict = error.to_dict() if hasattr(error, "to_dict") else dict(error)
            fields["error"] = err_dict
            fields["error_code"] = err_dict.get("code")
        elif state != "failed":
            fields["error"] = None
            fields["error_code"] = None
        return self.update(op_id, **fields)

    # -- reading -----------------------------------------------------------

    def get(self, op_id: str) -> dict[str, Any] | None:
        with self._lock:
            op = self._ops.get(op_id)
            return copy.deepcopy(op) if op is not None else None

    def active(self) -> dict[str, Any] | None:
        with self._lock:
            for op in sorted(self._ops.values(), key=lambda o: self._numeric_id(o["operation_id"]), reverse=True):
                if op["state"] in ACTIVE_STATES:
                    return copy.deepcopy(op)
            return None

    def last(self) -> dict[str, Any] | None:
        with self._lock:
            if not self._ops:
                return None
            newest = max(self._ops.values(), key=lambda o: self._numeric_id(o["operation_id"]))
            return copy.deepcopy(newest)

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            ops = sorted(self._ops.values(), key=lambda o: self._numeric_id(o["operation_id"]), reverse=True)
            return [copy.deepcopy(o) for o in ops[: max(1, int(limit))]]
