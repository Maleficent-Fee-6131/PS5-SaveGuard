"""SaveGuard service: wires adapter, engine, monitor and exposes the RPC API."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import __version__ as _pkg_version  # noqa: F401  (kept for convenience)
from .adapters.base import USER_KEY_RE
from .config import DEFAULT_CONFIG, DESTINATIONS, ConfigManager
from .engine import DEST_LABELS, BackupEngine
from .errors import ERROR_DEFINITIONS, EXTENSION_CODES, SaveGuardError
from .eventlog import LEVELS, EventLog
from .jobs import ACTIVE_STATES, ALL_STATES, OperationManager
from .mock_seed import seed_mock_data
from .monitor import Monitor
from .state import StateStore
from .store import BackupStore
from .util import is_safe_title_id, to_iso, utc_now
from .version import (
    API_PROTOCOL,
    API_VERSION,
    BACKEND_NAME,
    BACKEND_VERSION,
    BACKUP_SCHEMA_VERSION,
    BUILD_DATE,
    CONFIG_SCHEMA_VERSION,
)

PUBLIC_METHODS = [
    "get_status",
    "get_version",
    "get_capabilities",
    "get_config",
    "set_config",
    "get_games",
    "get_backups",
    "get_storage_info",
    "create_backup",
    "restore_backup",
    "delete_backup",
    "verify_backup",
    "repair_backup_mirrors",
    "protect_backup",
    "get_progress",
    "get_logs",
    "pause_service",
    "resume_service",
    "import_backups",
]
MOCK_METHODS = ["mock.set_scenario", "mock.get_scenario"]

_PROTOCOL_MESSAGES = {
    -32700: "Parse error",
    -32600: "Invalid Request",
    -32601: "Method not found",
    -32602: "Invalid params",
    -32603: "Internal error",
}


class RpcInvalidParams(Exception):
    """Raised for malformed RPC parameters (JSON-RPC -32602)."""

    def __init__(self, message: str, details: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


def _error_response(id_value: Any, error: dict[str, Any]) -> dict[str, Any]:
    """JSON-RPC response carrying a SaveGuard error object (code, message, message_key, details)."""
    return {"jsonrpc": "2.0", "id": id_value, "error": error}


def _protocol_error(id_value: Any, code: int, message: str | None = None, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message or _PROTOCOL_MESSAGES.get(code, "Protocol error")}
    if data is not None:
        err["data"] = data
    return _error_response(id_value, err)


def _check_keys(params: Any, allowed: set[str], required: set[str] = frozenset()) -> dict[str, Any]:
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise RpcInvalidParams("params must be a JSON object")
    unknown = [k for k in params if k not in allowed]
    if unknown:
        raise RpcInvalidParams(f"Unbekannte Parameter: {', '.join(sorted(unknown))}", {"unknown": sorted(unknown)})
    missing = [k for k in required if k not in params or params[k] is None]
    if missing:
        raise RpcInvalidParams(f"Fehlende Parameter: {', '.join(sorted(missing))}", {"missing": sorted(missing)})
    return params


def _opt_str(params: dict[str, Any], key: str) -> str | None:
    value = params.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise RpcInvalidParams(f"{key} must be a string")
    return value


def _req_str(params: dict[str, Any], key: str) -> str:
    value = params.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RpcInvalidParams(f"{key} must be a non-empty string")
    return value


class SaveGuardService:
    def __init__(
        self,
        adapter: Any,
        data_dir: str | os.PathLike[str],
        *,
        config_path: str | os.PathLike[str] | None = None,
        poll_interval: float = 2.0,
        crash_threshold: int = 2,
        log_echo: bool = False,
        seed_mock: bool = False,
    ) -> None:
        self.adapter = adapter
        self.data_dir = Path(data_dir).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.log = EventLog(self.data_dir, echo=log_echo)
        self.config_manager = ConfigManager(Path(config_path) if config_path else self.data_dir / "config.json", self.log)
        self.config = self.config_manager.load()
        self.log.set_file_enabled(bool(self.config.get("logging", True)))

        self.state = StateStore(self.data_dir / "state.json", self.log)
        st = self.state.load()
        self._paused = bool(st.get("paused", False))
        self.store = BackupStore(self.data_dir, self.log)
        self.state.sync_backup_seq(self.store.max_numeric_id() + 1)
        self.jobs = OperationManager(self.state, self.log)
        self._started_at = to_iso(utc_now())
        self._started_mono = time.monotonic()
        self._running = False

        # Placeholder so the monitor callback can resolve the engine.
        self.engine: BackupEngine
        self.monitor = Monitor(
            adapter,
            self.config_manager.get,
            self._is_paused,
            self._on_session_end,
            self.log,
            interval=poll_interval,
            crash_threshold=crash_threshold,
        )
        self.engine = BackupEngine(
            adapter,
            self.store,
            self.config_manager,
            self.jobs,
            self.state,
            self.log,
            get_running_title=self.monitor.current_title,
        )

        if seed_mock:
            summary = seed_mock_data(adapter, self.store, self.state)
            if summary.get("seeded"):
                self.log.info(
                    "mock_seeded", f"Created mock data: {summary['seeded']} backups, 10 games",
                    backup_ids=summary["backup_ids"],
                )

        self._stop_event = threading.Event()
        self._pending_auto = {}
        self._pending_lock = threading.Lock()
        self._watcher: threading.Thread | None = None

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._stop_event.clear()
        self.monitor.start()
        self._watcher = threading.Thread(target=self._watch_config, name="saveguard-config-watch", daemon=True)
        self._watcher.start()
        self.log.info(
            "service_started",
            f"{BACKEND_NAME} {BACKEND_VERSION} gestartet ({self.adapter.mode})",
            mode=self.adapter.mode, data_dir=str(self.data_dir), api_version=API_VERSION,
        )

    def stop(self) -> None:
        was_running = self._running
        self._running = False
        self._stop_event.set()
        if was_running:
            self.monitor.stop()
        if self._watcher is not None and self._watcher.is_alive():
            self._watcher.join(timeout=2.0)
        self.engine.shutdown()
        if was_running:
            self.log.info("service_stopped", "Service stopped")

    def _watch_config(self) -> None:
        while not self._stop_event.wait(1.0):
            try:
                self.housekeeping()
                if self.jobs.active() is None:
                    with self._pending_lock:
                        title = next(iter(self._pending_auto), None)
                        session = self._pending_auto.pop(title, None)
                    if session:
                        self._on_session_end(session)
            except Exception:
                pass

    def housekeeping(self) -> bool:
        changed = self.config_manager.reload_if_changed()
        cfg = self.config_manager.get()
        self.log.set_file_enabled(bool(cfg.get("logging", True)))
        return changed

    def _is_paused(self) -> bool:
        return self._paused

    def _on_session_end(self, session: dict[str, Any]) -> None:
        cfg = self.config_manager.get()
        title = str(session.get("title_id") or "")
        reason = str(session.get("reason") or "exit")
        if not cfg.get("enabled", True):
            self.log.info("auto_backup_skipped", "Automatic backup skipped because the service is disabled", title_id=title, reason="disabled")
            return
        if self._paused:
            self.log.info("auto_backup_skipped", "Automatic backup skipped while paused", title_id=title, reason="paused")
            return
        gate = {"exit": "backup_on_game_exit", "switch": "backup_on_game_switch", "crash": "backup_on_crash"}.get(reason, "backup_on_game_exit")
        if not cfg.get(gate, False):
            self.log.info(
                "auto_backup_skipped",
                f"Automatic backup after {reason} skipped: {gate} is disabled",
                title_id=title, reason="rule_disabled", setting=gate,
            )
            return
        excluded = {str(x).upper() for x in cfg.get("excluded_games", [])}
        if title.upper() in excluded:
            self.log.info("auto_backup_skipped", f"Automatic backup for {title} skipped for excluded game", title_id=title, reason="excluded")
            return
        min_seconds = int(cfg.get("minimum_playtime_minutes", 10)) * 60
        seconds = int(session.get("session_seconds") or 0)
        if seconds < min_seconds:
            self.log.info(
                "playtime_below_minimum",
                f"No automatic backup for {session.get('name') or title}: {seconds} s played, minimum {min_seconds} s required",
                title_id=title, session_seconds=seconds, minimum_seconds=min_seconds,
            )
            return
        try:
            self.engine.start_auto_backup(session)
        except SaveGuardError as exc:
            if exc.code == "E011":
                with self._pending_lock:
                    self._pending_auto[title] = dict(session)
                self.log.info(
                    "auto_backup_deferred",
                    f"Automatic backup for {session.get('name') or title} queued until the current operation finishes",
                    title_id=title, reason="busy", active=exc.details,
                )
            else:
                self.log.error("auto_backup_failed", f"Could not start automatic backup: {exc.code} {exc.message}", title_id=title, error_code=exc.code)

    # ------------------------------------------------------------------
    # read models
    # ------------------------------------------------------------------

    def get_version(self) -> dict[str, Any]:
        import sys

        return {
            "backend_name": BACKEND_NAME,
            "backend_version": BACKEND_VERSION,
            "api_version": API_VERSION,
            "api_protocol": API_PROTOCOL,
            "build_date": BUILD_DATE,
            "config_schema_version": CONFIG_SCHEMA_VERSION,
            "backup_schema_version": BACKUP_SCHEMA_VERSION,
            "python": sys.version.split()[0],
            "backend_mode": self.adapter.mode,
        }

    def get_capabilities(self) -> dict[str, Any]:
        is_mock = self.adapter.mode == "mock"
        methods = list(PUBLIC_METHODS) + (MOCK_METHODS if is_mock else [])
        return {
            "api_version": API_VERSION,
            "api_protocol": API_PROTOCOL,
            "backend_mode": self.adapter.mode,
            "methods": methods,
            "features": {
                "automatic_backup": True,
                "game_detection": "polling",
                "playtime_tracking": "console_activity_counter_and_wall_clock",
                "backup_on_game_exit": True,
                "backup_on_game_switch": True,
                "backup_on_crash": "experimental",
                "only_changed_saves": True,
                "change_detection": "save_listing_mtime_and_size",
                "multi_profile": True,
                "weekly_monthly_retention": True,
                "protect_backup": True,
                "verify_backup": True,
                "mirror_repair": True,
                "restore_safety_backup": True,
                "restore_requires_verified_backup": True,
                "destination_fallback": True,
                "compression_configurable": False,
                "compression_effective": "ZIP (deflate) via PS5Upload archives",
                "game_version": "best_effort" if not is_mock else "simulated",
                "covers": True,
                "progress_byte_exact": is_mock,
                "notifications_delivery": "config_only",
                "mirror_import": True,
                "batch_backup": True,
                "batch_restore": True,
            },
            "destinations": [
                {"id": d, "label": DEST_LABELS[d], "console": d != "local"} for d in DESTINATIONS
            ],
            "progress_states": list(ALL_STATES),
            "backup_types": ["automatic", "manual", "pre_restore"],
            "integrity_states": ["verified", "unverified", "corrupt", "missing"],
            "config_languages": ["de", "en"],
            "message_languages": ["en"],
            "config_fields": list(DEFAULT_CONFIG.keys()),
            "covers_info": {
                "endpoint": "/v1/icons/{title_id}",
                "returns": "image/png or image/jpeg (check Content-Type)",
                "cache": "cached in <data_dir>/icons and loaded on demand via the adapter",
            },
            "mock_controls": MOCK_METHODS if is_mock else [],
        }

    def get_status(self) -> dict[str, Any]:
        cfg = self.config_manager.get()
        health = self.adapter.health()
        backups = self.store.all()
        counts = {"total": len(backups), "verified": 0, "unverified": 0, "corrupt": 0, "missing": 0, "protected": 0}
        total_bytes = 0
        last_at: str | None = None
        for meta in backups:
            exists = self.store.payload_exists(str(meta.get("backup_id")))
            status = str(meta.get("integrity_status") or "unverified")
            if not exists:
                status = "missing"
            if status in counts:
                counts[status] += 1
            if meta.get("protected"):
                counts["protected"] += 1
            try:
                total_bytes += int(meta.get("size_bytes") or 0)
            except (TypeError, ValueError):
                pass
            created = str(meta.get("created_at") or "")
            if created and (last_at is None or created > last_at):
                last_at = created
        active = self.jobs.active()
        last = self.jobs.last()
        mon = self.monitor.status()
        selected = self.engine._selected_destinations(cfg)
        try:
            volumes = self.adapter.list_volumes()
        except SaveGuardError:
            volumes = []
        active_dests = [d for d in selected if d == "local" or self.engine._pick_volume(volumes, d) is not None]
        inactive_dests = [d for d in selected if d not in active_dests]
        fallback = str(cfg.get("fallback_destination") or "none")
        fallback_active = bool(
            inactive_dests and cfg.get("fallback_enabled") and fallback not in ("none", "local")
            and fallback not in selected and (self.engine._pick_volume(volumes, fallback) is not None)
        )
        return {
            "service": {
                "name": BACKEND_NAME,
                "backend_version": BACKEND_VERSION,
                "api_version": API_VERSION,
                "mode": self.adapter.mode,
                "state": "running" if self._running else "stopped",
                "paused": self._paused,
                "started_at": self._started_at,
                "uptime_seconds": int(max(0.0, time.monotonic() - self._started_mono)),
                "data_dir": str(self.data_dir),
            },
            "config": {
                "revision": self.config_manager.info()["revision"],
                "path": str(self.config_manager.path),
                "warnings_count": len(self.config_manager.info()["warnings"]),
            },
            "console": {
                "connected": bool(health.get("connected")),
                "adapter": health.get("adapter"),
                "adapter_version": health.get("adapter_version"),
                "engine_version": health.get("engine_version"),
                "address": health.get("address"),
                "console_name": health.get("console_name"),
                "firmware": health.get("firmware"),
                "error": health.get("error"),
            },
            "automation": {
                "enabled": bool(cfg.get("enabled", True)),
                "paused": self._paused,
                "minimum_playtime_minutes": int(cfg.get("minimum_playtime_minutes", 10)),
                "backup_destination": cfg.get("backup_destination"),
                "backup_destinations": selected,
                "active_destinations": active_dests,
                "inactive_destinations": inactive_dests,
                "fallback_destination": cfg.get("fallback_destination"),
                "fallback_active": fallback_active,
                "fallback_enabled": bool(cfg.get("fallback_enabled", False)),
                "current_session": mon.get("current"),
                "poll_failures": mon.get("poll_failures"),
                "last_poll_error": mon.get("last_poll_error"),
            },
            "active_operation": self._op_summary(active),
            "last_operation": self._op_summary(last),
            "backups": {
                "counts": counts,
                "total_bytes": total_bytes,
                "last_backup_at": last_at,
                "titles_with_backups": len({str(m.get("title_id")) for m in backups}),
            },
        }

    @staticmethod
    def _op_summary(op: dict[str, Any] | None) -> dict[str, Any] | None:
        if op is None:
            return None
        return {
            "operation_id": op["operation_id"],
            "operation": op["operation"],
            "state": op["state"],
            "progress_percent": op["progress_percent"],
            "game_name": op.get("game_name"),
            "title_id": op.get("title_id"),
            "backup_id": op.get("backup_id"),
            "error_code": op.get("error_code"),
        }

    def get_config(self) -> dict[str, Any]:
        info = self.config_manager.info()
        return {
            "config": self.config_manager.get(),
            "revision": info["revision"],
            "warnings": info["warnings"],
            "path": info["path"],
            "last_reload_at": info["last_reload_at"],
        }

    # ------------------------------------------------------------------
    # RPC dispatch
    # ------------------------------------------------------------------

    def public_methods_in_order(self) -> list[str]:
        return list(PUBLIC_METHODS) + (MOCK_METHODS if self.adapter.mode == "mock" else [])

    def handle_request(self, request: Any) -> tuple[int, dict[str, Any]]:
        """Process one JSON-RPC request object.  Returns (http_status, response)."""
        if not isinstance(request, dict):
            return 200, _protocol_error(None, -32600, data={"reason": "request_must_be_object"})
        req_id = request.get("id")
        if "jsonrpc" in request and request.get("jsonrpc") != "2.0":
            return 200, _protocol_error(req_id, -32600, data={"reason": "jsonrpc_must_be_2.0"})
        method = request.get("method")
        if not isinstance(method, str) or not method:
            return 200, _protocol_error(req_id, -32600, data={"reason": "method_missing"})
        params = request.get("params", {})
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return 200, _protocol_error(req_id, -32602, data={"reason": "params_must_be_object"})

        try:
            self.housekeeping()
        except Exception:
            pass

        # Mock scenario: simulate an unreachable background service.
        if self.adapter.mode == "mock" and getattr(self.adapter, "service_unreachable", False) and method not in MOCK_METHODS:
            err = SaveGuardError(
                "E010", "Service unavailable", message_key="service_unreachable",
                details={"simulated": True},
            )
            return 503, _error_response(req_id, err.to_dict())

        handler = self._handlers().get(method)
        if handler is None:
            return 200, _protocol_error(req_id, -32601, data={"method": method})
        try:
            result = handler(params)
        except RpcInvalidParams as exc:
            return 200, _protocol_error(req_id, -32602, f"Invalid parameters: {exc.message}", exc.details)
        except SaveGuardError as exc:
            status = exc.http_status or 200
            return status, _error_response(req_id, exc.to_dict())
        except Exception as exc:  # defensive: never crash the server
            self.log.error("rpc_internal_error", f"Internal error in {method}: {exc}", method=method, error=repr(exc))
            err = SaveGuardError("E099", "Internal error", details={"method": method, "error": repr(exc)})
            return 200, _error_response(req_id, err.to_dict())
        return 200, {"jsonrpc": "2.0", "id": req_id, "result": result}

    def _handlers(self) -> dict[str, Callable[[dict[str, Any]], Any]]:
        handlers: dict[str, Callable[[dict[str, Any]], Any]] = {
            "get_status": self.rpc_get_status,
            "get_version": self.rpc_get_version,
            "get_capabilities": self.rpc_get_capabilities,
            "get_config": self.rpc_get_config,
            "set_config": self.rpc_set_config,
            "get_games": self.rpc_get_games,
            "get_backups": self.rpc_get_backups,
            "get_storage_info": self.rpc_get_storage_info,
            "create_backup": self.rpc_create_backup,
            "restore_backup": self.rpc_restore_backup,
            "delete_backup": self.rpc_delete_backup,
            "verify_backup": self.rpc_verify_backup,
            "repair_backup_mirrors": self.rpc_repair_backup_mirrors,
            "protect_backup": self.rpc_protect_backup,
            "get_progress": self.rpc_get_progress,
            "get_logs": self.rpc_get_logs,
            "pause_service": self.rpc_pause_service,
            "resume_service": self.rpc_resume_service,
            "import_backups": self.rpc_import_backups,
        }
        if self.adapter.mode == "mock":
            handlers["mock.set_scenario"] = self.rpc_mock_set_scenario
            handlers["mock.get_scenario"] = self.rpc_mock_get_scenario
        return handlers

    # -- individual RPC methods --------------------------------------------

    def rpc_get_status(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, set())
        return self.get_status()

    def rpc_get_version(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, set())
        return self.get_version()

    def rpc_get_capabilities(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, set())
        return self.get_capabilities()

    def rpc_get_config(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, set())
        return self.get_config()

    def rpc_set_config(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, {"config", "patch"})
        has_config = "config" in params and params["config"] is not None
        has_patch = "patch" in params and params["patch"] is not None
        if has_config == has_patch:
            raise RpcInvalidParams("Specify either config (full) or patch (partial)")
        if has_config:
            if not isinstance(params["config"], dict):
                raise RpcInvalidParams("config must be a JSON object")
            new = self.config_manager.apply(full=params["config"])
        else:
            if not isinstance(params["patch"], dict):
                raise RpcInvalidParams("patch must be a JSON object")
            new = self.config_manager.apply(patch=params["patch"])
        self.log.set_file_enabled(bool(new.get("logging", True)))
        info = self.config_manager.info()
        return {"config": new, "revision": info["revision"], "warnings": info["warnings"], "path": info["path"]}

    def rpc_get_games(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, set())
        return self.engine.get_games()

    def rpc_get_backups(self, params: dict[str, Any]) -> dict[str, Any]:
        allowed = {"title_id", "user_id", "integrity_status", "protected", "destination", "backup_type", "limit", "offset"}
        _check_keys(params, allowed)
        filters: dict[str, Any] = {}
        if "title_id" in params and params["title_id"] is not None:
            if not isinstance(params["title_id"], str):
                raise RpcInvalidParams("title_id must be a string")
            filters["title_id"] = params["title_id"]
        if "user_id" in params and params["user_id"] is not None:
            if not isinstance(params["user_id"], str) or not USER_KEY_RE.match(params["user_id"]):
                raise RpcInvalidParams("user_id must follow the pattern user_xxxxxxxx")
            filters["user_id"] = params["user_id"]
        if "integrity_status" in params and params["integrity_status"] is not None:
            v = params["integrity_status"]
            if v not in ("verified", "unverified", "corrupt", "missing"):
                raise RpcInvalidParams("integrity_status must be verified, unverified, corrupt or missing")
            filters["integrity_status"] = v
        if "protected" in params and params["protected"] is not None:
            if not isinstance(params["protected"], bool):
                raise RpcInvalidParams("protected must be true or false")
            filters["protected"] = params["protected"]
        if "destination" in params and params["destination"] is not None:
            if params["destination"] not in DESTINATIONS:
                raise RpcInvalidParams(f"destination must be one of {', '.join(DESTINATIONS)}")
            filters["destination"] = params["destination"]
        if "backup_type" in params and params["backup_type"] is not None:
            if params["backup_type"] not in ("automatic", "manual", "pre_restore"):
                raise RpcInvalidParams("backup_type must be automatic, manual or pre_restore")
            filters["backup_type"] = params["backup_type"]
        if "limit" in params and params["limit"] is not None:
            if isinstance(params["limit"], bool) or not isinstance(params["limit"], int) or not 1 <= params["limit"] <= 1000:
                raise RpcInvalidParams("limit must be an integer from 1 to 1000")
            filters["limit"] = params["limit"]
        if "offset" in params and params["offset"] is not None:
            if isinstance(params["offset"], bool) or not isinstance(params["offset"], int) or params["offset"] < 0:
                raise RpcInvalidParams("offset must be an integer >= 0")
            filters["offset"] = params["offset"]
        return self.engine.get_backups(filters)

    def rpc_get_storage_info(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, set())
        return self.engine.get_storage_info()

    def rpc_create_backup(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, {"title_id", "user_id", "user_ids", "note", "notify"})
        title_id = _req_str(params, "title_id")
        user_id = _opt_str(params, "user_id")
        note = _opt_str(params, "note")
        notify = params.get("notify", True)
        if not isinstance(notify, bool):
            raise RpcInvalidParams("notify must be true or false")
        if note is not None and len(note) > 300:
            raise RpcInvalidParams("note must be at most 300 characters")
        user_ids = params.get("user_ids")
        if user_ids is not None:
            if not isinstance(user_ids, list) or not user_ids or not all(isinstance(u, str) for u in user_ids):
                raise RpcInvalidParams("user_ids must be a non-empty list of strings")
            if any(not USER_KEY_RE.match(u) for u in user_ids):
                raise RpcInvalidParams("each entry in user_ids must follow the pattern user_xxxxxxxx")
        if user_id is not None and not USER_KEY_RE.match(user_id):
            raise RpcInvalidParams("user_id must follow the pattern user_xxxxxxxx")
        if user_id is not None and user_ids is not None:
            raise RpcInvalidParams("user_id and user_ids are mutually exclusive")
        return self.engine.start_manual_backup(title_id, user_id=user_id, user_ids=user_ids, note=note, notify=notify)

    def rpc_restore_backup(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, {"backup_id", "user_id"})
        backup_id = _req_str(params, "backup_id")
        user_id = _opt_str(params, "user_id")
        if user_id is not None and not USER_KEY_RE.match(user_id):
            raise RpcInvalidParams("user_id must follow the pattern user_xxxxxxxx")
        return self.engine.start_restore_backup(backup_id, user_id=user_id)

    def rpc_delete_backup(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, {"backup_id"})
        return self.engine.delete_backup(_req_str(params, "backup_id"))

    def rpc_verify_backup(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, {"backup_id"})
        return self.engine.start_verify_backup(_req_str(params, "backup_id"))

    def rpc_repair_backup_mirrors(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, {"backup_id"})
        return self.engine.repair_backup_mirrors(_req_str(params, "backup_id"))

    def rpc_protect_backup(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, {"backup_id", "protected"})
        backup_id = _req_str(params, "backup_id")
        protected = params.get("protected")
        if not isinstance(protected, bool):
            raise RpcInvalidParams("protected must be true or false")
        return self.engine.protect_backup(backup_id, protected)

    def rpc_get_progress(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, {"operation_id", "limit"})
        active = self.jobs.active()
        limit = params.get("limit", 20)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise RpcInvalidParams("limit must be an integer from 1 to 100")
        op_id = params.get("operation_id")
        if op_id is not None:
            if not isinstance(op_id, str):
                raise RpcInvalidParams("operation_id must be a string")
            op = self.jobs.get(op_id)
            if op is None:
                raise SaveGuardError("E014", details={"operation_id": op_id})
            return {"operation": op, "operations": [op], "active_operation_id": active["operation_id"] if active else None}
        return {"operation": active, "operations": self.jobs.list(limit), "active_operation_id": active["operation_id"] if active else None}

    def rpc_get_logs(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, {"level", "since", "limit", "event"})
        level = params.get("level")
        if level is not None and (not isinstance(level, str) or level.lower() not in LEVELS):
            raise RpcInvalidParams("level must be debug, info, warning or error")
        since = params.get("since")
        if since is not None and not isinstance(since, (str, int, float)):
            raise RpcInvalidParams("since must be an ISO timestamp or Unix time")
        if isinstance(since, bool):
            raise RpcInvalidParams("since must be an ISO timestamp or Unix time")
        limit = params.get("limit", 100)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise RpcInvalidParams("limit must be an integer from 1 to 500")
        event = params.get("event")
        if event is not None and not isinstance(event, str):
            raise RpcInvalidParams("event must be a string")
        try:
            entries = self.log.query(level=level.lower() if isinstance(level, str) else None, since=since, limit=limit, event=event)
        except (ValueError, OverflowError) as exc:
            raise RpcInvalidParams(f"Invalid timestamp for since: {exc}")
        return {"logs": entries, "count": len(entries), "limit": limit}

    def _set_paused(self, paused: bool, event: str, message: str) -> dict[str, Any]:
        changed = self._paused != paused
        self._paused = paused
        self.state.set(paused=paused)
        self.log.info(event, message, paused=paused, changed=changed)
        return {"paused": paused, "changed": changed}

    def rpc_pause_service(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, set())
        return self._set_paused(True, "service_paused", "Automatic backups paused")

    def rpc_resume_service(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, set())
        return self._set_paused(False, "service_resumed", "Automatic backups resumed")

    def rpc_import_backups(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, set())
        # The Python mock/live adapter has no console volume mirrors; nothing to import.
        return {"imported": 0, "backup_ids": []}

    def rpc_mock_set_scenario(self, params: dict[str, Any]) -> dict[str, Any]:
        if self.adapter.mode != "mock":
            raise SaveGuardError("E012", "Unsupported feature")
        try:
            scenario = self.adapter.set_scenario(params)
        except ValueError as exc:
            raise RpcInvalidParams(str(exc)) from None
        return {"scenario": scenario}

    def rpc_mock_get_scenario(self, params: dict[str, Any]) -> dict[str, Any]:
        _check_keys(params, set())
        if self.adapter.mode != "mock":
            raise SaveGuardError("E012", "Unsupported feature")
        return {"scenario": self.adapter.get_scenario()}


# ---------------------------------------------------------------------------
# factories
# ---------------------------------------------------------------------------

def create_live_service(
    data_dir: str | os.PathLike[str],
    *,
    config_path: str | os.PathLike[str] | None = None,
    ps5upload_url: str = "http://127.0.0.1:19113",
    console: str | None = None,
    poll_interval: float = 2.0,
    log_echo: bool = False,
) -> SaveGuardService:
    from .adapters.ps5upload import Ps5UploadAdapter

    adapter = Ps5UploadAdapter(base_url=ps5upload_url, address=console)
    return SaveGuardService(
        adapter, data_dir, config_path=config_path, poll_interval=poll_interval, log_echo=log_echo,
    )


def create_mock_service(
    data_dir: str | os.PathLike[str],
    *,
    config_path: str | os.PathLike[str] | None = None,
    backup_delay: float = 1.6,
    restore_delay: float = 1.0,
    poll_interval: float = 1.0,
    log_echo: bool = False,
    seed: bool = True,
) -> SaveGuardService:
    from .adapters.mock import MockAdapter

    adapter = MockAdapter(data_dir, backup_delay=backup_delay, restore_delay=restore_delay)
    return SaveGuardService(
        adapter, data_dir, config_path=config_path, poll_interval=poll_interval,
        log_echo=log_echo, seed_mock=seed,
    )
