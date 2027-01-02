"""Backup engine: catalog, backup, restore, verify, delete, protect, retention.

The engine is GUI-independent.  It only talks to a ``ConsoleAdapter`` and the
local repository.  All time-consuming actions run as operations on a single
background worker so two write actions never race on the console.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from . import retention
from .adapters.base import (
    default_save_path,
    normalize_user_id,
    platform_from_title,
    ps5_id_from_user_key,
    user_key_from_ps5,
)
from .errors import AdapterError, SaveGuardError
from .jobs import ACTIVE_STATES, OperationManager
from .store import BackupStore
from .util import (
    atomic_write_json,
    clamp,
    copy_file_fsync,
    crc32_file,
    inspect_zip,
    is_safe_component,
    is_safe_title_id,
    parse_iso,
    sha256_file,
    to_iso,
    utc_now,
)
from .version import BACKEND_VERSION, BACKUP_SCHEMA_VERSION

DEST_LABELS = {
    "m2": "M.2 SSD (console)",
    "usb": "USB drive",
    "internal": "Internal storage (console)",
    "local": "Local storage only",
}
CONSOLE_ROOT = "PS5SaveGuard"
FALLBACK_CODES = {"E001", "E002", "E009"}


def fingerprint_saves(saves: list[dict[str, Any]]) -> str:
    """Stable fingerprint of the save entries of one user for one game.

    Based on the console's save listing (path, size and mtime per save entry)
    – the same data PS5Upload uses to detect changes.
    """
    items = sorted((str(s.get("path") or ""), int(s.get("size") or 0), int(s.get("mtime") or 0)) for s in saves)
    raw = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


class BackupEngine:
    def __init__(
        self,
        adapter: Any,
        store: BackupStore,
        config_manager: Any,
        jobs: OperationManager,
        state: Any,
        log: Any,
        get_running_title: Callable[[], str | None] | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.adapter = adapter
        self.store = store
        self.config_manager = config_manager
        self.jobs = jobs
        self.state = state
        self.log = log
        self.get_running_title = get_running_title or (lambda: None)
        self.sleep = sleep
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="saveguard-job")
        self._job_lock = threading.RLock()
        self._active_op_id: str | None = None
        self._futures: dict[str, Future[Any]] = {}
        self._icon_lock = threading.RLock()
        self._name_cache: dict[str, str | None] = {}
        self._shutdown = False
        self._frozen_loop_warned = False

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def shutdown(self) -> None:
        self._shutdown = True
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _running_title_now(self) -> str | None:
        """Currently running title, asked from the console directly when possible."""
        detected: str | None = None
        try:
            activity = self.adapter.get_activity()
            detected = str(activity.get("current_title") or "").strip().upper() or None
        except Exception:
            detected = None
        if detected:
            return detected
        monitored = self.get_running_title()
        return str(monitored).strip().upper() if monitored else None

    def wait_for_operation(self, operation_id: str, timeout: float = 30.0) -> dict[str, Any] | None:
        """Wait until an operation is terminal (used by tests/tools)."""
        deadline = time.monotonic() + float(timeout)
        while True:
            op = self.jobs.get(operation_id)
            if op is None:
                return None
            if op["state"] not in ACTIVE_STATES:
                return op
            if time.monotonic() > deadline:
                return None
            time.sleep(0.02)

    # ------------------------------------------------------------------
    # catalog / games
    # ------------------------------------------------------------------

    def _resolve_name(self, title_id: str, fallback: str | None = None) -> str:
        if fallback:
            return fallback
        if title_id in self._name_cache:
            return self._name_cache[title_id] or f"Game {title_id}"
        details = None
        try:
            details = self.adapter.get_app_details(title_id)
        except Exception:
            details = None
        name = (details or {}).get("name") if isinstance(details, dict) else None
        self._name_cache[title_id] = name or None
        return name or f"Game {title_id}"

    def get_catalog(self) -> dict[str, Any]:
        apps = self.adapter.list_apps()
        saves = self.adapter.list_saves()
        games: dict[str, dict[str, Any]] = {}
        by_save: dict[str, list[str]] = {}

        for app in apps:
            title_id = str(app.get("title_id") or "").upper()
            if not title_id:
                continue
            save_title = str(app.get("save_title_id") or title_id).upper()
            games[title_id] = {
                "title_id": title_id,
                "save_title_id": save_title,
                "game_name": str(app.get("name") or title_id),
                "platform": str(app.get("platform") or platform_from_title(title_id)),
                "origin": str(app.get("origin") or "unknown"),
                "installed": True,
                "image_backed": bool(app.get("image_backed", False)),
                "system": bool(app.get("system", False)),
                "users": {},
            }
            by_save.setdefault(save_title, []).append(title_id)

        for save in saves:
            save_title = str(save.get("title_id") or "")
            if not save_title:
                continue
            user_key = str(save.get("user_key") or user_key_from_ps5(int(save.get("user_id") or 0)))
            targets = by_save.get(save_title)
            if not targets:
                if save_title in games:
                    # This identifier belongs to an installed app that declares
                    # another save folder. Never mix that save into the app's
                    # folder or duplicate the app title. Leave it unassigned.
                    continue
                games[save_title] = {
                    "title_id": save_title,
                    "save_title_id": save_title,
                    "game_name": self._resolve_name(save_title),
                    "platform": str(save.get("platform") or platform_from_title(save_title, save.get("kind"))),
                    "origin": "save_only",
                    "installed": False,
                    "image_backed": False,
                    "system": False,
                    "users": {},
                }
                by_save[save_title] = [save_title]
                targets = by_save[save_title]
            for title_id in targets:
                game = games[title_id]
                entry = game["users"].setdefault(
                    user_key, {"user_key": user_key, "ps5_user_id": ps5_id_from_user_key(user_key), "saves": []}
                )
                entry["saves"].append(save)

        return {"games": games, "by_save_title": by_save, "saves": saves}

    def _find_game(self, catalog: dict[str, Any], title_id: str) -> dict[str, Any] | None:
        title_id = (title_id or "").strip().upper()
        game = catalog["games"].get(title_id)
        if game is not None:
            return game
        # Accept the save-folder title id as an alias when it maps to exactly one game.
        candidates = catalog["by_save_title"].get(title_id) or []
        if len(candidates) == 1:
            return catalog["games"].get(candidates[0])
        return None

    def get_games(self) -> dict[str, Any]:
        cfg = self.config_manager.get()
        excluded = set(x.upper() for x in cfg.get("excluded_games", []))
        try:
            catalog = self.get_catalog()
        except SaveGuardError:
            raise
        backups = self.store.all()
        try:
            activity = self.adapter.get_activity()
        except Exception:
            activity = {"current_title": "", "titles": []}
        running = str(activity.get("current_title") or "").upper() or None
        activity_by_title = {str(e["title_id"]).upper(): e for e in activity.get("titles", [])}

        last_by_group: dict[tuple[str, str], dict[str, Any]] = {}
        count_by_group: dict[tuple[str, str], int] = {}
        for b in backups:  # sorted newest first
            key = (str(b.get("title_id") or ""), str(b.get("user_id") or ""))
            if key not in last_by_group:
                last_by_group[key] = b
            count_by_group[key] = count_by_group.get(key, 0) + 1

        out_games: list[dict[str, Any]] = []
        users_agg: dict[str, dict[str, Any]] = {}
        for title_id, game in catalog["games"].items():
            users: list[dict[str, Any]] = []
            total_size = 0
            game_last_backup: str | None = None
            game_last_backup_id: str | None = None
            game_backup_count = 0
            for user_key in sorted(game["users"].keys()):
                u = game["users"][user_key]
                saves = u["saves"]
                size = sum(int(s.get("size") or 0) for s in saves)
                mtime = max((int(s.get("mtime") or 0) for s in saves), default=0)
                primary = saves[0]
                total_size += size
                last = last_by_group.get((title_id, user_key))
                count = count_by_group.get((title_id, user_key), 0)
                game_backup_count += count
                if last and (game_last_backup is None or str(last.get("created_at")) > game_last_backup):
                    game_last_backup = str(last.get("created_at"))
                    game_last_backup_id = str(last.get("backup_id"))
                integrity = None
                if last:
                    integrity = self._effective_integrity(last, self.store.payload_exists(str(last.get("backup_id"))))
                users.append(
                    {
                        "user_id": user_key,
                        "ps5_user_id": u["ps5_user_id"],
                        "save_path": primary.get("path") if primary else None,
                        "save_size_bytes": size,
                        "save_mtime": mtime,
                        "platform": primary.get("platform") if primary else None,
                        "last_backup_id": last.get("backup_id") if last else None,
                        "last_backup_at": last.get("created_at") if last else None,
                        "last_backup_integrity": integrity,
                        "backup_count": count,
                    }
                )
                agg = users_agg.setdefault(
                    user_key, {"user_id": user_key, "ps5_user_id": u["ps5_user_id"], "game_count": 0}
                )
                agg["game_count"] += 1

            is_running = bool(running) and running in (title_id, game["save_title_id"])
            act = activity_by_title.get(title_id) or activity_by_title.get(game["save_title_id"])
            out_games.append(
                {
                    "title_id": title_id,
                    "name": game["game_name"],
                    "platform": game["platform"],
                    "origin": game["origin"],
                    "installed": game["installed"],
                    "image_backed": game["image_backed"],
                    "system": game["system"],
                    "save_title_id": game["save_title_id"],
                    "excluded": title_id in excluded or game["save_title_id"] in excluded,
                    "running": is_running,
                    "icon_url": f"/v1/icons/{title_id}",
                    "icon_available": self.store.icon_for_title(title_id) is not None,
                    "has_save": bool(users),
                    "user_count": len(users),
                    "save_size_bytes": total_size,
                    "users": users,
                    "last_backup_at": game_last_backup,
                    "last_backup_id": game_last_backup_id,
                    "backup_count": game_backup_count,
                    "total_play_seconds": int(act.get("total_seconds") or 0) if act else 0,
                }
            )

        out_games.sort(key=lambda g: (str(g["name"]).casefold(), g["title_id"]))
        return {
            "games": out_games,
            "current_title_id": running,
            "users": sorted(users_agg.values(), key=lambda u: u["user_id"]),
            "updated_at": to_iso(utc_now()),
        }

    # ------------------------------------------------------------------
    # backups listing / storage
    # ------------------------------------------------------------------

    @staticmethod
    def _effective_integrity(meta: dict[str, Any], payload_exists: bool | None = None) -> str:
        status = str(meta.get("integrity_status") or "unverified")
        if payload_exists is False:
            return "missing"
        if status == "verified" and payload_exists is None:
            return status
        return status

    def _public_meta(self, meta: dict[str, Any]) -> dict[str, Any]:
        out = dict(meta)
        exists = self.store.payload_exists(str(meta.get("backup_id")))
        if not exists:
            out["integrity_status"] = "missing"
        out["payload_available"] = exists
        return out

    def get_backups(self, filters: dict[str, Any] | None = None) -> dict[str, Any]:
        filters = filters or {}
        items = self.store.all()
        result = [self._public_meta(m) for m in items]
        title = filters.get("title_id")
        if title:
            title = str(title).strip().upper()
            # Match the game's title id; also accept its save-folder title id
            # as an alias (e.g. PPSA91003 for Harbor Lights) without needing
            # a console round-trip.
            result = [
                m for m in result
                if str(m.get("title_id")).upper() == title or str(m.get("save_title_id") or "").upper() == title
            ]
        user = filters.get("user_id")
        if user:
            result = [m for m in result if m.get("user_id") == user]
        integrity = filters.get("integrity_status")
        if integrity:
            result = [m for m in result if m.get("integrity_status") == integrity]
        protected = filters.get("protected")
        if protected is not None:
            result = [m for m in result if bool(m.get("protected")) is bool(protected)]
        destination = filters.get("destination")
        if destination:
            result = [m for m in result if m.get("destination") == destination]
        backup_type = filters.get("backup_type")
        if backup_type:
            result = [m for m in result if m.get("backup_type") == backup_type]
        total = len(result)
        offset = int(filters.get("offset") or 0)
        limit = int(filters.get("limit") or 200)
        return {"backups": result[offset: offset + limit], "total": total, "offset": offset, "limit": limit}

    @staticmethod
    def _pick_volume(volumes: list[dict[str, Any]], dest_id: str) -> dict[str, Any] | None:
        if dest_id == "m2":
            candidates = [v for v in volumes if str(v.get("path", "")).startswith("/mnt/ext")]
        elif dest_id == "usb":
            candidates = [v for v in volumes if str(v.get("path", "")).startswith("/mnt/usb")]
        elif dest_id == "internal":
            candidates = [v for v in volumes if v.get("path") == "/data"]
        else:
            return None
        usable = [v for v in candidates if v.get("writable", True) and not v.get("is_placeholder", False)]
        if not usable:
            return None
        usable.sort(key=lambda v: str(v.get("path")))
        return usable[0]

    @staticmethod
    def _selected_destinations(cfg: dict[str, Any]) -> list[str]:
        raw = cfg.get("backup_destinations")
        if not isinstance(raw, list) or not raw:
            raw = [cfg.get("backup_destination") or "m2"]
        out: list[str] = []
        for item in raw:
            dest = str(item)
            if dest not in DEST_LABELS or dest in out:
                continue
            out.append(dest)
        if not out:
            out = [str(cfg.get("backup_destination") or "m2")]
        if "local" in out:
            return ["local"]
        return out

    def _resolve_destination(self, cfg: dict[str, Any]) -> dict[str, Any]:
        destinations = self._selected_destinations(cfg)
        preferred = destinations[0]
        if "local" in destinations:
            return {"destination": "local", "volume": None, "fallback_from": None}
        volumes = self.adapter.list_volumes()
        for dest in destinations:
            vol = self._pick_volume(volumes, dest)
            if vol is not None:
                return {"destination": dest, "volume": vol, "fallback_from": None}
        fallback = str(cfg.get("fallback_destination") or "none")
        if cfg.get("fallback_enabled") and fallback not in ("none", "local") and fallback not in destinations:
            fb_vol = self._pick_volume(volumes, fallback)
            if fb_vol is not None:
                return {"destination": fallback, "volume": fb_vol, "fallback_from": preferred}
        raise SaveGuardError(
            "E001",
            "Storage destination unavailable",
            message_key="destination_unavailable",
            details={"destination": preferred, "label": DEST_LABELS.get(preferred, preferred), "destinations": destinations},
        )

    def get_storage_info(self) -> dict[str, Any]:
        cfg = self.config_manager.get()
        try:
            usage = shutil.disk_usage(self.store.data_dir)
            local_disk = {"total_bytes": usage.total, "free_bytes": usage.free, "used_bytes": usage.used}
        except OSError:
            local_disk = {"total_bytes": 0, "free_bytes": 0, "used_bytes": 0}
        backups = self.store.all()
        backups_bytes = 0
        by_dest: dict[str, dict[str, int]] = {d: {"count": 0, "bytes": 0} for d in DEST_LABELS}
        for b in backups:
            try:
                size = int(b.get("size_bytes") or 0)
            except (TypeError, ValueError):
                size = 0
            backups_bytes += size
            # Count each physical copy once per destination (primary + extra mirrors),
            # without double-counting the same destination. Logical totals stay in local/status.
            dests: list[str] = []
            primary_dest = str(b.get("destination") or "local")
            if primary_dest:
                dests.append(primary_dest)
            mirrors: list[dict[str, Any]] = []
            if isinstance(b.get("mirror"), dict):
                mirrors.append(b["mirror"])
            mirrors.extend(m for m in (b.get("extra_mirrors") or []) if isinstance(m, dict))
            for m in mirrors:
                d = str(m.get("destination") or "")
                if d and d not in dests:
                    dests.append(d)
            for dest in dests:
                by_dest.setdefault(dest, {"count": 0, "bytes": 0})
                by_dest[dest]["count"] += 1
                by_dest[dest]["bytes"] += size

        volumes: list[dict[str, Any]] = []
        console_error = None
        try:
            volumes = self.adapter.list_volumes()
        except SaveGuardError as exc:
            console_error = exc.to_dict()

        destinations: dict[str, dict[str, Any]] = {}
        for dest_id in ("m2", "usb", "internal"):
            vol = self._pick_volume(volumes, dest_id)
            if vol is not None:
                destinations[dest_id] = {
                    "id": dest_id, "label": DEST_LABELS[dest_id], "kind": "console",
                    "available": True, "mount": vol.get("path"), "fs_type": vol.get("fs_type"),
                    "total_bytes": int(vol.get("total_bytes") or 0),
                    "free_bytes": int(vol.get("free_bytes") or 0),
                    "writable": bool(vol.get("writable", True)),
                    "reason": None,
                }
            else:
                destinations[dest_id] = {
                    "id": dest_id, "label": DEST_LABELS[dest_id], "kind": "console",
                    "available": False, "mount": None, "fs_type": None,
                    "total_bytes": 0, "free_bytes": 0, "writable": False,
                    "reason": "console_unreachable" if console_error else "not_connected",
                }
        destinations["local"] = {
            "id": "local", "label": DEST_LABELS["local"], "kind": "local",
            "available": True, "mount": str(self.store.data_dir), "fs_type": None,
            "total_bytes": local_disk["total_bytes"], "free_bytes": local_disk["free_bytes"],
            "writable": True, "reason": None,
        }
        selected = self._selected_destinations(cfg)
        preferred = selected[0]
        fallback = str(cfg.get("fallback_destination") or "none")

        def _avail(dest: str) -> bool:
            return dest == "local" or bool(destinations.get(dest, {}).get("available"))

        active_list = [d for d in selected if _avail(d)]
        inactive_list = [d for d in selected if not _avail(d)]
        fallback_ready = bool(
            inactive_list and cfg.get("fallback_enabled") and fallback not in ("none", "local")
            and fallback not in selected and _avail(fallback)
        )
        active: str | None = active_list[0] if active_list else (fallback if fallback_ready else None)
        fallback_active = bool(not active_list and fallback_ready)
        return {
            "local": {
                "path": str(self.store.data_dir),
                "total_bytes": local_disk["total_bytes"],
                "free_bytes": local_disk["free_bytes"],
                "backups_bytes": backups_bytes,
                "backups_count": len(backups),
            },
            "destinations": destinations,
            "active_destination": active,
            "fallback_active": fallback_active,
            "fallback_ready": fallback_ready,
            "preferred_destination": preferred,
            "selected_destinations": selected,
            "active_destinations": active_list,
            "inactive_destinations": inactive_list,
            "fallback_destination": fallback,
            "fallback_enabled": bool(cfg.get("fallback_enabled")),
            "backups_by_destination": by_dest,
            "all_volumes": volumes,
            "console_error": console_error,
        }

    # ------------------------------------------------------------------
    # icons
    # ------------------------------------------------------------------

    def ensure_icon(self, title_id: str, allow_fetch: bool = True) -> bool:
        title_id = (title_id or "").upper()
        if not is_safe_component(title_id):
            return False
        if self.store.icon_for_title(title_id) is not None:
            return True
        if not allow_fetch:
            return False
        with self._icon_lock:
            if self.store.icon_for_title(title_id) is not None:
                return True
            try:
                icon = self.adapter.fetch_icon(title_id)
            except Exception:
                icon = None
            if not icon:
                return False
            data, mime = icon
            ext = self.store.save_icon(title_id, data, mime)
            if ext:
                self.log.debug("icon_cached", f"Cached cover for {title_id}", title_id=title_id)
                return True
            return False

    def get_icon(self, title_id: str) -> tuple[bytes, str] | None:
        title_id = (title_id or "").upper()
        if not self.ensure_icon(title_id, allow_fetch=True):
            return None
        return self.store.icon_bytes(title_id)

    # ------------------------------------------------------------------
    # job plumbing
    # ------------------------------------------------------------------

    def _reserve_job(self, operation: str, **kwargs: Any) -> dict[str, Any]:
        with self._job_lock:
            active = self.jobs.active()
            if active is not None:
                raise SaveGuardError(
                    "E011",
                    "Operation already active",
                    details={"active_operation_id": active["operation_id"], "active_operation": active["operation"]},
                )
            op = self.jobs.create(operation, **kwargs)
            self._active_op_id = op["operation_id"]
            return op

    def _launch(self, op_id: str, fn: Callable[..., dict[str, Any]], *args: Any) -> None:
        def runner() -> None:
            try:
                result = fn(op_id, *args)
                self.jobs.finish(op_id, "completed", result=result)
            except SaveGuardError as exc:
                self.jobs.finish(op_id, "failed", error=exc)
                self.log.warning(
                    "operation_failed",
                    f"Operation {op_id} failed: {exc.code} {exc.message}",
                    operation_id=op_id, error_code=exc.code, details=exc.details,
                )
            except Exception as exc:  # never let the worker die silently
                err = SaveGuardError("E099", "Internal error", details={"error": repr(exc)})
                self.jobs.finish(op_id, "failed", error=err)
                self.log.error(
                    "operation_failed", f"Operation {op_id} failed: internal error",
                    operation_id=op_id, error_code="E099", error=repr(exc),
                )
            finally:
                with self._job_lock:
                    if self._active_op_id == op_id:
                        self._active_op_id = None

        self._futures[op_id] = self._executor.submit(runner)

    # ------------------------------------------------------------------
    # backup: manual + automatic
    # ------------------------------------------------------------------

    def start_manual_backup(
        self,
        title_id: str,
        user_id: str | None = None,
        user_ids: list[str] | None = None,
        note: str | None = None,
        notify: bool = True,
    ) -> dict[str, Any]:
        title_id = (title_id or "").strip().upper()
        if not is_safe_title_id(title_id):
            raise SaveGuardError("E003", "Save not found", details={"title_id": title_id, "reason": "invalid_title_id"})
        notes = note.strip() if isinstance(note, str) else None
        if notes is not None and len(notes) > 300:
            raise SaveGuardError("E099", "Note too long", message_key="note_too_long", details={"max_length": 300})
        catalog = self.get_catalog()
        game = self._find_game(catalog, title_id)
        if game is None:
            raise SaveGuardError("E003", "Save not found", details={"title_id": title_id, "reason": "game_not_found"})
        if not game["users"]:
            raise SaveGuardError("E003", "Save not found", details={"title_id": game["title_id"], "reason": "no_save"})
        requested: list[str] | None = None
        if user_id is not None and user_ids is not None:
            raise ValueError("user_id and user_ids are mutually exclusive")
        if user_id is not None:
            norm = normalize_user_id(user_id) if isinstance(user_id, str) else user_id
            if not isinstance(norm, str):
                raise ValueError("invalid user_id")
            requested = [norm]
        elif user_ids is not None:
            requested = []
            for u in user_ids:
                norm = normalize_user_id(u) if isinstance(u, str) else u
                if not isinstance(norm, str):
                    raise ValueError("invalid user_ids entry")
                if norm not in requested:
                    requested.append(norm)
        if requested is not None:
            for u in requested:
                if u not in game["users"]:
                    raise SaveGuardError(
                        "E003", "Save not found",
                        details={"title_id": game["title_id"], "user_id": u, "reason": "user_has_no_save"},
                    )
        else:
            requested = sorted(game["users"].keys())
        name = game["game_name"]
        total_est = sum(
            int(s.get("size") or 0) for u in requested for s in game["users"][u]["saves"]
        )
        op = self._reserve_job(
            "backup",
            game_name=name,
            title_id=game["title_id"],
            user_id=requested[0] if len(requested) == 1 else None,
            total_bytes=total_est,
            message_key="queued",
            message="Backup queued",
        )
        self.log.info(
            "backup_queued", f"Manual backup for {name} ({game['title_id']}) queued",
            operation_id=op["operation_id"], title_id=game["title_id"], users=requested,
            backup_type="manual", notify=bool(notify),
        )
        self._launch(op["operation_id"], self._execute_manual_backup, game, requested, notes, bool(notify))
        return {"operation_id": op["operation_id"], "state": "queued", "title_id": game["title_id"], "users": requested}

    def start_auto_backup(self, session: dict[str, Any]) -> dict[str, Any]:
        """Queue an automatic backup after a session ended.  Raises E011 if busy."""
        title = str(session.get("title_id") or "").strip().upper()
        reason = str(session.get("reason") or "exit")
        trigger = "game_" + (reason if reason in ("exit", "switch", "crash") else "exit")
        op = self._reserve_job(
            "backup",
            game_name=str(session.get("name") or title),
            title_id=title,
            message_key="queued",
            message="Automatic backup queued",
        )
        self.log.info(
            "auto_backup_queued",
            f"Automatic backup for {session.get('name') or title} ({title}) after {reason}",
            operation_id=op["operation_id"], title_id=title, trigger=trigger,
            session_seconds=int(session.get("session_seconds") or 0),
        )
        self._launch(op["operation_id"], self._execute_auto_backup, dict(session))
        return {"operation_id": op["operation_id"], "state": "queued", "title_id": title}

    def _execute_manual_backup(self, op_id: str, game: dict[str, Any], users: list[str], note: str | None, notify: bool = True) -> dict[str, Any]:
        self.jobs.update(op_id, notification_requested=bool(notify))
        return self._execute_backup_core(
            op_id, game=game, target_users=users, backup_type="manual", trigger="manual",
            only_changed=False, session_minutes=0, note=note,
        )

    def _execute_auto_backup(self, op_id: str, session: dict[str, Any]) -> dict[str, Any]:
        title = str(session.get("title_id") or "").upper()
        catalog = self.get_catalog()
        game = self._find_game(catalog, title)
        if game is None:
            raise SaveGuardError("E003", "Save not found", details={"title_id": title, "reason": "game_not_found"})
        cfg = self.config_manager.get()
        excluded = set(str(x).upper() for x in cfg.get("excluded_games", []))
        if game["title_id"] in excluded or game["save_title_id"] in excluded:
            self.log.info("auto_backup_skipped", f"Automatic backup for {game['game_name']} skipped for excluded game", title_id=game["title_id"], reason="excluded")
            return {"skipped": [{"reason": "excluded"}], "backup_ids": []}
        users = sorted(game["users"].keys())
        if not users:
            raise SaveGuardError("E003", "Save not found", details={"title_id": game["title_id"], "reason": "no_save"})
        est = sum(int(s.get("size") or 0) for u in users for s in game["users"][u]["saves"])
        self.jobs.update(op_id, total_bytes=est, game_name=game["game_name"])
        reason = str(session.get("reason") or "exit")
        trigger = "game_" + (reason if reason in ("exit", "switch", "crash") else "exit")
        minutes = int(session.get("session_minutes") or 0)
        return self._execute_backup_core(
            op_id, game=game, target_users=users, backup_type="automatic", trigger=trigger,
            only_changed=bool(cfg.get("only_changed_saves", True)), session_minutes=minutes, note=None,
        )

    def _execute_backup_core(
        self,
        op_id: str,
        *,
        game: dict[str, Any],
        target_users: list[str],
        backup_type: str,
        trigger: str,
        only_changed: bool,
        session_minutes: int,
        note: str | None,
    ) -> dict[str, Any]:
        cfg = self.config_manager.get()
        self.jobs.update(
            op_id, state="running", stage="preparing", progress_percent=2,
            message_key="preparing_backup", message="Preparing backup",
        )
        if not cfg.get("compression", True) and not self._frozen_loop_warned:
            self.log.info(
                "compression_setting_ignored",
                "Live mode does not support compression=false. PS5Upload always uses ZIP compression.",
            )
            self._frozen_loop_warned = True
        try:
            saves = self.adapter.list_saves()
        except SaveGuardError as exc:
            if exc.code == "E003" and "no save" in exc.message.lower():
                saves = []
            else:
                raise
        n = max(1, len(target_users))
        total_est = 0
        for u in target_users:
            total_est += sum(
                int(s.get("size") or 0) for s in saves
                if str(s.get("title_id")) == game["save_title_id"] and s.get("user_key") == u
            )
        if total_est:
            self.jobs.update(op_id, total_bytes=total_est)

        made: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for index, user_key in enumerate(target_users):
            user_saves = [
                s for s in saves
                if str(s.get("title_id")) == game["save_title_id"] and s.get("user_key") == user_key
            ]
            if not user_saves:
                if only_changed:
                    skipped.append({"user_id": user_key, "reason": "no_save"})
                    self.log.info(
                        "backup_skipped", f"Backup for {game['game_name']} skipped because no save exists for {user_key}",
                        title_id=game["title_id"], user_id=user_key, reason="no_save",
                    )
                    continue
                raise SaveGuardError(
                    "E003", "Save not found",
                    details={"title_id": game["title_id"], "user_id": user_key, "reason": "no_save"},
                )
            fp = fingerprint_saves(user_saves)
            if only_changed:
                dup = self._find_verified_by_fingerprint(game["title_id"], user_key, fp)
                if dup is not None:
                    skipped.append({"user_id": user_key, "reason": "unchanged", "fingerprint": fp, "same_as": dup["backup_id"]})
                    self.log.info(
                        "backup_skipped_unchanged",
                        f"Backup for {game['game_name']} ({user_key}) skipped because the save is unchanged",
                        title_id=game["title_id"], user_id=user_key, identical_to=dup["backup_id"],
                    )
                    continue

            def emit(frac: float, stage: str, message_key: str, _index: int = index) -> None:
                overall = 3.0 + ((_index + clamp(frac, 0.0, 1.0)) / n) * 95.0
                total = self.jobs.get(op_id).get("total_bytes") if self.jobs.get(op_id) else 0
                processed = int((total or 0) * overall / 100.0)
                self.jobs.progress(op_id, overall, processed_bytes=processed, stage=stage, message_key=message_key)

            meta, partial = self._backup_one(
                op_id=op_id, game=game, user_key=user_key, user_saves=user_saves, cfg=cfg,
                backup_type=backup_type, trigger=trigger, session_minutes=session_minutes,
                note=note, emit=emit,
            )
            made.append({
                "backup_id": meta["backup_id"], "user_id": user_key, "title_id": game["title_id"],
                "partial": partial, "failed_targets": list(meta.get("mirror_errors") or []),
            })
            if len(made) == 1 and len(target_users) == 1:
                self.jobs.update(op_id, backup_id=meta["backup_id"], user_id=user_key)

        if not made:
            self.log.info(
                "auto_backup_completed", f"No new backup for {game['game_name']}: save unchanged",
                title_id=game["title_id"], trigger=trigger, skipped=skipped,
            )
            return {"skipped": skipped, "backup_ids": [], "partial": False}
        return {
            "backup_ids": [m["backup_id"] for m in made], "backups": made, "skipped": skipped,
            "partial": any(m["partial"] for m in made),
        }

    def _find_verified_by_fingerprint(self, title_id: str, user_key: str, fp: str) -> dict[str, Any] | None:
        cfg = self.config_manager.get()
        targets = set(cfg.get("backup_destinations") or [cfg["backup_destination"]]) - {"local"}
        for meta in self.store.all():  # newest first
            if (
                meta.get("title_id") == title_id
                and meta.get("user_id") == user_key
                and meta.get("source_fingerprint") == fp
                and not meta.get("mirror_errors")
                and targets.issubset({m.get("destination") for m in
                    [meta.get("mirror"), *(meta.get("extra_mirrors") or [])] if m and m.get("verified")})
                and meta.get("integrity_status") == "verified"
                and self.store.payload_exists(str(meta.get("backup_id")))
            ):
                return meta
        return None

    # ------------------------------------------------------------------
    # backup: one user
    # ------------------------------------------------------------------

    def _backup_one(
        self,
        *,
        op_id: str,
        game: dict[str, Any],
        user_key: str,
        user_saves: list[dict[str, Any]],
        cfg: dict[str, Any],
        backup_type: str,
        trigger: str,
        session_minutes: int,
        note: str | None,
        emit: Callable[[float, str, str], None],
    ) -> dict[str, Any]:
        ps5_uid = ps5_id_from_user_key(user_key)
        save_title = game["save_title_id"]
        title_id = game["title_id"]
        emit(0.02, "checking_destination", "checking_destination")
        # Fail fast when no destination is available, before spending time on an archive.
        self._resolve_destination(cfg)
        backup_id = self.state.next_backup_id(self.store.max_numeric_id() + 1)
        workdir = self.store.new_workdir(f"{op_id}_{backup_id}_")
        archive_src: str | None = None
        committed = False
        mirror_paths: list[str] = []
        try:
            fp = fingerprint_saves(user_saves)
            emit(0.05, "archive_creating", "creating_archive")

            def archive_cb(frac: float) -> None:
                emit(0.05 + 0.50 * clamp(float(frac), 0.0, 1.0), "archive_creating", "creating_archive")

            archive_src = self.adapter.create_save_archive(save_title, ps5_uid, archive_cb)
            emit(0.56, "archive_copying", "copying_archive")
            tmp_payload = workdir / "payload.zip.tmp"
            copy_file_fsync(archive_src, tmp_payload)
            payload = workdir / "payload.zip"
            os.replace(tmp_payload, payload)

            emit(0.60, "verifying_local", "verifying_local")
            deep = bool(cfg.get("verify_integrity", True))
            info = inspect_zip(payload, deep=deep)
            if not info["ok"]:
                raise SaveGuardError(
                    "E005" if deep else "E006",
                    "New backup is damaged",
                    message_key="integrity_check_failed",
                    details={"archive_error": info["error"], "backup_id": backup_id},
                )
            checksum = sha256_file(payload)
            local_crc = crc32_file(payload)
            emit(0.66, "verifying_local", "verifying_local")

            # Cover: use cached icon or fetch it once; failure is not fatal.
            icon_name = self.store.copy_icon_into(title_id, workdir)
            if icon_name is None:
                if self.ensure_icon(title_id, allow_fetch=True):
                    icon_name = self.store.copy_icon_into(title_id, workdir)

            # Mirror to every selected console destination (fallback is used at most once).
            dest_id, mirror, extra_mirrors, mirror_errors = self._mirror_with_fallback(
                payload, game, user_key, backup_id, cfg, local_crc, mirror_paths,
                lambda frac, stage, key: emit(0.68 + 0.27 * clamp(frac, 0.0, 1.0), stage, key),
            )
            partial = bool(mirror_errors)
            emit(0.96, "finalizing", "finalizing")

            details = None
            try:
                details = self.adapter.get_app_details(title_id)
            except Exception:
                details = None
            game_name = game.get("game_name") or title_id
            platform = game.get("platform") or "PS5"
            game_version = "unknown"
            if isinstance(details, dict):
                if details.get("name") and (game.get("origin") == "save_only" or not game_name):
                    game_name = str(details["name"])
                if details.get("platform"):
                    platform = str(details["platform"])
                if details.get("game_version"):
                    game_version = str(details["game_version"])
            if not game_name:
                game_name = self._resolve_name(title_id)

            verified = bool(cfg.get("verify_integrity", True))
            meta: dict[str, Any] = {
                "schema_version": BACKUP_SCHEMA_VERSION,
                "backup_id": backup_id,
                "title_id": title_id,
                "save_title_id": save_title,
                "game_name": game_name,
                "platform": platform,
                "user_id": user_key,
                "game_version": game_version,
                "created_at": to_iso(utc_now()),
                "session_minutes": int(session_minutes or 0),
                "size_bytes": int(payload.stat().st_size),
                "destination": dest_id,
                "backup_type": backup_type,
                "protected": False,
                "compressed": bool(info.get("compressed", True)),
                "integrity_status": "verified" if verified else "unverified",
                "checksum": checksum,
                "icon": icon_name,
                # --- extensions beyond the required schema -----------------
                "size_uncompressed_bytes": int(info.get("uncompressed_size") or 0),
                "archive_entries": int(info.get("entries") or 0),
                "source_fingerprint": fp,
                "trigger": trigger,
                "note": note,
                "mirror": mirror,
                "extra_mirrors": extra_mirrors,
                "mirror_errors": mirror_errors,
                "last_verified_at": to_iso(utc_now()) if verified else None,
                "restored_at": None,
                "restored_count": 0,
                "created_by": f"PS5 SaveGuard {BACKEND_VERSION}",
            }
            # Write meta into the workdir, commit atomically (moves the folder),
            # then upload the metadata file next to the mirror copy.
            self.store.commit_workdir(workdir, meta)
            committed = True
            for copied in [mirror] + list(extra_mirrors):
                if not isinstance(copied, dict):
                    continue
                try:
                    self.adapter.upload_file(
                        str(self.store.backup_dir(backup_id) / "meta.json"),
                        copied["metadata_path"],
                        lambda _frac: None,
                    )
                except Exception as exc:
                    self.log.warning(
                        "mirror_metadata_upload_failed",
                        f"Could not copy metadata file to drive ({backup_id})",
                        backup_id=backup_id, path=copied.get("metadata_path"), error=str(exc),
                    )
            emit(0.99, "finalizing", "finalizing")
            self.log.info(
                "backup_completed",
                f"Backup {backup_id} for {game_name} ({user_key}) created ({meta['size_bytes']} bytes, destination {dest_id})",
                backup_id=backup_id, title_id=title_id, user_id=user_key, destination=dest_id,
                backup_type=backup_type, trigger=trigger, size_bytes=meta["size_bytes"],
                integrity_status=meta["integrity_status"], session_minutes=meta["session_minutes"],
                partial=partial, failed_targets=len(mirror_errors),
            )
            if verified and not partial:
                self._prune_group(title_id, user_key)
            return meta, partial
        finally:
            if archive_src:
                try:
                    self.adapter.release_archive(archive_src)
                except Exception:
                    pass
            if not committed:
                for path in mirror_paths:
                    try:
                        self.adapter.console_delete(path)
                    except Exception:
                        pass
                self.store.remove_workdir(workdir)

    def _mirror_with_fallback(
        self,
        payload: Path,
        game: dict[str, Any],
        user_key: str,
        backup_id: str,
        cfg: dict[str, Any],
        local_crc: str,
        mirror_paths: list[str],
        emit: Callable[[float, str, str], None],
    ) -> tuple[str, dict[str, Any] | None, list[dict[str, Any]], list[dict[str, str]]]:
        targets = [d for d in self._selected_destinations(cfg) if d != "local"]
        if not targets:
            emit(1.0, "mirror_skipped", "local_only")
            return "local", None, [], []
        nt = len(targets)
        volumes = self.adapter.list_volumes()
        fallback = str(cfg.get("fallback_destination") or "none")
        fallback_selected = fallback in targets
        fallback_used = False
        mirrors: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        last_error: SaveGuardError | None = None
        for index, target in enumerate(targets):
            target_emit = lambda frac, stage, key, _i=index: emit(
                (_i + clamp(float(frac), 0.0, 1.0)) / nt, stage, key
            )
            paths_before = len(mirror_paths)

            def cleanup_attempt() -> None:
                for leftover in mirror_paths[paths_before:]:
                    try:
                        self.adapter.console_delete(leftover)
                    except Exception:
                        pass
                del mirror_paths[paths_before:]

            vol = self._pick_volume(volumes, target)
            err: SaveGuardError
            if vol is None:
                err = SaveGuardError(
                    "E001", "Storage destination unavailable", message_key="destination_unavailable",
                    details={"destination": target, "label": DEST_LABELS.get(target, target)},
                )
            else:
                try:
                    mirrors.append(self._mirror_to_volume(
                        payload, game, user_key, backup_id, cfg, local_crc, vol, mirror_paths, target_emit
                    ))
                    continue
                except SaveGuardError as exc:
                    cleanup_attempt()
                    err = exc
            can_fallback = (
                bool(cfg.get("fallback_enabled"))
                and fallback not in ("none", "local")
                and fallback != target
                and not fallback_selected
                and not fallback_used
                and err.code in FALLBACK_CODES
            )
            if can_fallback:
                fb_vol = self._pick_volume(volumes, fallback)
                if fb_vol is not None:
                    fallback_used = True
                    self.log.warning(
                        "destination_fallback",
                        f"Destination {target} failed ({err.code}); switching to {fallback}",
                        failed_destination=target, fallback_destination=fallback, error_code=err.code,
                    )
                    target_emit(0.05, "mirror_fallback", "destination_fallback")
                    try:
                        mirrors.append(self._mirror_to_volume(
                            payload, game, user_key, backup_id, cfg, local_crc, fb_vol, mirror_paths, target_emit,
                            fallback_from=target,
                        ))
                        self.log.info(
                            "destination_fallback_ok",
                            f"Fallback copy on {fallback} created for failed destination {target}",
                            failed_destination=target, fallback_destination=fallback, error_code=err.code,
                        )
                    except SaveGuardError as second:
                        cleanup_attempt()
                        self.log.warning(
                            "destination_fallback_failed",
                            f"Fallback to {fallback} also failed ({second.code})",
                            failed_destination=target, fallback_destination=fallback,
                            error_code=err.code, fallback_error_code=second.code,
                        )
            # The intended target failed even when a fallback copy exists: keep the error,
            # report the job as partial and never let it replace a complete backup via retention.
            last_error = err
            errors.append({"destination": target, "error_code": err.code})
            self.log.warning(
                "backup_target_failed",
                f"Could not copy backup {backup_id} to {target}",
                backup_id=backup_id, destination=target, error_code=err.code,
            )
        if not mirrors:
            assert last_error is not None
            raise last_error
        primary = mirrors[0]
        return str(primary["destination"]), primary, mirrors[1:], errors

    def _mirror_to_volume(
        self,
        payload: Path,
        game: dict[str, Any],
        user_key: str,
        backup_id: str,
        cfg: dict[str, Any],
        local_crc: str,
        volume: dict[str, Any],
        mirror_paths: list[str],
        emit: Callable[[float, str, str], None],
        fallback_from: str | None = None,
    ) -> dict[str, Any]:
        mount = str(volume.get("path") or "").rstrip("/")
        dest_id = "m2" if mount.startswith("/mnt/ext") else ("usb" if mount.startswith("/mnt/usb") else "internal")
        size = payload.stat().st_size
        free = int(volume.get("free_bytes") or 0)
        if free and size > free:
            raise SaveGuardError(
                "E002", "Insufficient storage space",
                details={"destination": dest_id, "mount": mount, "required_bytes": size, "free_bytes": free},
            )
        folder = f"{mount}/{CONSOLE_ROOT}/{game['title_id']}/{user_key}"
        console_path = f"{folder}/{backup_id}.zip"
        metadata_path = f"{folder}/{backup_id}.json"
        emit(0.05, "mirror_uploading", "mirror_uploading")
        self.adapter.console_mkdir(folder)
        emit(0.10, "mirror_uploading", "mirror_uploading")
        mirror_paths.append(console_path)

        def upload_cb(frac: float) -> None:
            emit(0.10 + 0.70 * clamp(float(frac), 0.0, 1.0), "mirror_uploading", "mirror_uploading")

        self.adapter.upload_file(str(payload), console_path, upload_cb)
        emit(0.84, "mirror_verifying", "mirror_verifying")
        verified = False
        if cfg.get("verify_integrity", True):
            remote_crc = self.adapter.console_hash_crc32(console_path)
            if remote_crc.lower() != local_crc.lower():
                raise SaveGuardError(
                    "E005", "Integrity check failed",
                    details={"backup_id": backup_id, "reason": "mirror_checksum_mismatch", "local_crc32": local_crc, "remote_crc32": remote_crc},
                )
            verified = True
        emit(1.0, "mirror_done", "mirror_done")
        return {
            "destination": dest_id,
            "mount": mount,
            "path": console_path,
            "metadata_path": metadata_path,
            "crc32": local_crc,
            "verified": verified,
            "fallback_from": fallback_from,
        }

    # ------------------------------------------------------------------
    # retention / deletion
    # ------------------------------------------------------------------

    def _prune_group(self, title_id: str, user_key: str) -> list[str]:
        cfg = self.config_manager.get()
        group = [
            m for m in self.store.all()
            if m.get("title_id") == title_id and m.get("user_id") == user_key
            and not m.get("mirror_errors")
            and self.store.payload_exists(m["backup_id"])
            and all(copy.get("verified") for copy in [m.get("mirror"), *(m.get("extra_mirrors") or [])] if copy)
        ]
        if len(group) <= 1:
            return []
        removals = retention.select_removals(
            group,
            int(cfg.get("max_versions", 5)),
            bool(cfg.get("keep_weekly_backup", True)),
            bool(cfg.get("keep_monthly_backup", True)),
        )
        removed: list[str] = []
        for backup_id in removals:
            meta = self.store.get(backup_id)
            if meta is None:
                continue
            try:
                self._remove_backup_data(meta, automatic=True)
                removed.append(backup_id)
            except Exception as exc:
                self.log.warning(
                    "retention_delete_failed", f"Old backup {backup_id} could not be removed",
                    backup_id=backup_id, error=str(exc),
                )
        if removed:
            self.log.info(
                "retention_pruned", f"Old backups removed: {', '.join(removed)}",
                title_id=title_id, user_id=user_key, removed=removed, kept=len(group) - len(removed),
            )
        return removed

    def _remove_backup_data(self, meta: dict[str, Any], automatic: bool) -> list[str]:
        if automatic and meta.get("protected"):
            return []
        warnings: list[str] = []
        mirrors: list[dict[str, Any]] = []
        if isinstance(meta.get("mirror"), dict):
            mirrors.append(meta["mirror"])
        for extra in meta.get("extra_mirrors") or []:
            if isinstance(extra, dict):
                mirrors.append(extra)
        for mirror in mirrors:
            for path_key in ("path", "metadata_path"):
                path = mirror.get(path_key)
                if not path:
                    continue
                try:
                    self.adapter.console_delete(str(path))
                except SaveGuardError as exc:
                    msg = f"Console copy could not be removed ({path}): {exc.code} {exc.message}"
                    warnings.append(msg)
                    self.log.warning(
                        "mirror_delete_failed", msg, backup_id=meta.get("backup_id"), path=path, error_code=exc.code,
                    )
        self.store.delete_backup(str(meta["backup_id"]))
        return warnings

    def repair_backup_mirrors(self, backup_id: str) -> dict[str, Any]:
        meta = self.store.get(backup_id)
        if meta is None:
            raise SaveGuardError("E006", "Damaged backup", message_key="backup_not_found", details={"backup_id": backup_id, "reason": "not_found"})
        active = self.jobs.active()
        if active is not None:
            raise SaveGuardError("E011", "Operation already active", details={"active_operation_id": active["operation_id"]})
        payload = self.store.payload_path(backup_id)
        if not payload.is_file():
            raise SaveGuardError("E006", "Damaged backup", message_key="backup_payload_missing", details={"backup_id": backup_id, "reason": "payload_missing"})
        expected = str(meta.get("checksum") or "").lower()
        if not expected or sha256_file(payload).lower() != expected:
            raise SaveGuardError("E005", "Integrity check failed", message_key="checksum_mismatch", details={"backup_id": backup_id, "reason": "source_checksum_invalid"})
        local_crc = crc32_file(payload)
        try:
            volumes = self.adapter.list_volumes()
        except SaveGuardError:
            volumes = []
        mirrors: list[dict[str, Any]] = []
        if isinstance(meta.get("mirror"), dict) and meta["mirror"].get("path"):
            mirrors.append(meta["mirror"])
        for extra in meta.get("extra_mirrors") or []:
            if isinstance(extra, dict) and extra.get("path"):
                mirrors.append(extra)
        repaired: list[str] = []
        already_ok: list[str] = []
        failed: list[dict[str, str]] = []
        warnings: list[str] = []
        for error in meta.get("mirror_errors") or []:
            dest = error["destination"]
            if any(m.get("destination") == dest for m in mirrors):
                continue
            volume = self._pick_volume(volumes, dest)
            if not volume:
                failed.append({"destination": dest, "error_code": "E001"})
                continue
            mount = volume["path"].rstrip("/")
            base = f"{mount}/{CONSOLE_ROOT}/{meta['title_id']}/{meta['user_id']}/{backup_id}"
            mirror = dict(destination=dest, mount=mount, path=base + ".zip",
                          metadata_path=base + ".json", verified=False)
            mirrors.append(mirror)
            if not meta.get("mirror"):
                meta["mirror"] = mirror
            else:
                meta.setdefault("extra_mirrors", []).append(mirror)
        for mirror in mirrors:
            mdest = str(mirror.get("destination") or "")
            vol = self._pick_volume(volumes, mdest)
            if vol is None:
                failed.append({"destination": mdest, "error_code": "E001"})
                warnings.append(f"Could not repair console copy on {mdest} (E001)")
                continue
            actual = str(vol.get("path") or "").rstrip("/")
            eff = self._effective_mirror_path(str(mirror.get("path") or ""), str(mirror.get("mount") or ""), actual)
            eff_meta = self._effective_mirror_path(str(mirror.get("metadata_path") or ""), str(mirror.get("mount") or ""), actual)
            try:
                present = self.adapter.console_stat(eff)
            except SaveGuardError:
                present = False
            if present:
                try:
                    if self.adapter.console_hash_crc32(eff).lower() == local_crc.lower():
                        already_ok.append(mdest)
                        mirror["verified"] = True
                        mirror["crc32"] = local_crc
                        mirror["mount"] = actual
                        mirror["path"] = eff
                        mirror["metadata_path"] = eff_meta
                        continue
                except SaveGuardError:
                    pass
            code = ""
            try:
                self.adapter.console_mkdir(eff.rsplit("/", 1)[0])
                self.adapter.upload_file(str(payload), eff, lambda _frac: None)
                if self.adapter.console_hash_crc32(eff).lower() != local_crc.lower():
                    code = "E005"
            except SaveGuardError as exc:
                code = exc.code or "E099"
            except Exception:
                code = "E099"
            if code:
                try:
                    self.adapter.console_delete(eff)
                except Exception:
                    pass
                failed.append({"destination": mdest, "error_code": code})
                warnings.append(f"Could not repair console copy on {mdest} ({code})")
            else:
                repaired.append(mdest)
                mirror["verified"] = True
                mirror["crc32"] = local_crc
                mirror["mount"] = actual
                mirror["path"] = eff
                mirror["metadata_path"] = eff_meta
        if repaired or already_ok:
            meta["mirror_errors"] = [e for e in meta.get("mirror_errors") or []
                                     if e["destination"] not in repaired + already_ok]
            self.store.save_meta(meta)
            meta_path = str(self.store.backup_dir(backup_id) / "meta.json")
            for mirror in mirrors:
                mpath = str(mirror.get("metadata_path") or "")
                mdest = str(mirror.get("destination") or "")
                if not mpath or (mdest not in repaired and mdest not in already_ok):
                    continue
                try:
                    self.adapter.console_mkdir(mpath.rsplit("/", 1)[0])
                    self.adapter.upload_file(meta_path, mpath, lambda _frac: None)
                except Exception as exc:
                    self.log.warning(
                        "mirror_repair_metadata_failed", f"Could not copy metadata after repair ({backup_id})",
                        backup_id=backup_id, destination=mirror.get("destination"), error=str(exc),
                    )
                    warnings.append(f"Metadata copy failed on {mirror.get('destination')}")
                    mirror["verified"] = False
                    self.store.save_meta(meta)
                    failed.append({"destination": str(mirror.get("destination") or ""), "error_code": "E099"})
        result = {
            "backup_id": backup_id, "ok": not failed, "repaired_count": len(repaired),
            "repaired": repaired, "already_ok": already_ok, "failed": failed, "warnings": warnings,
        }
        self.log.log("warning" if failed else "info", "mirror_repair_failed" if failed else "mirror_repaired",
                     f"Backup copies repaired for {backup_id}" if not failed else f"Backup copy repair incomplete for {backup_id}",
                     backup_id=backup_id, repaired=repaired, already_ok=already_ok, failed=failed)
        return result

    def delete_backup(self, backup_id: str) -> dict[str, Any]:
        meta = self.store.get(backup_id)
        if meta is None:
            raise SaveGuardError("E006", "Damaged backup", message_key="backup_not_found", details={"backup_id": backup_id, "reason": "not_found"})
        if meta.get("protected"):
            raise SaveGuardError(
                "E013", "Access denied", message_key="backup_protected",
                details={"backup_id": backup_id, "reason": "protected"},
            )
        active = self.jobs.active()
        if active is not None:
            raise SaveGuardError("E011", "Operation already active", details={"active_operation_id": active["operation_id"]})
        warnings = self._remove_backup_data(meta, automatic=False)
        self.log.info(
            "backup_deleted", f"Backup {backup_id} deleted",
            backup_id=backup_id, title_id=meta.get("title_id"), user_id=meta.get("user_id"), warnings=warnings,
        )
        return {"backup_id": backup_id, "deleted": True, "warnings": warnings}

    def protect_backup(self, backup_id: str, protected: bool) -> dict[str, Any]:
        meta = self.store.get(backup_id)
        if meta is None:
            raise SaveGuardError("E006", "Damaged backup", message_key="backup_not_found", details={"backup_id": backup_id, "reason": "not_found"})
        meta["protected"] = bool(protected)
        self.store.save_meta(meta)
        self.log.info(
            "backup_protection_changed",
            f"Deletion protection for {backup_id} {'enabled' if protected else 'disabled'}",
            backup_id=backup_id, protected=bool(protected),
        )
        return self._public_meta(meta)

    # ------------------------------------------------------------------
    # verify
    # ------------------------------------------------------------------

    def start_verify_backup(self, backup_id: str) -> dict[str, Any]:
        meta = self.store.get(backup_id)
        if meta is None:
            raise SaveGuardError("E006", "Damaged backup", message_key="backup_not_found", details={"backup_id": backup_id, "reason": "not_found"})
        op = self._reserve_job(
            "verify", game_name=str(meta.get("game_name") or ""), title_id=meta.get("title_id"),
            backup_id=backup_id, user_id=meta.get("user_id"), total_bytes=int(meta.get("size_bytes") or 0),
            message_key="queued", message="Integrity check queued",
        )
        self.log.info("verify_queued", f"Integrity check for {backup_id} queued", operation_id=op["operation_id"], backup_id=backup_id)
        self._launch(op["operation_id"], self._execute_verify, backup_id)
        return {"operation_id": op["operation_id"], "state": "queued", "backup_id": backup_id}

    @staticmethod
    def _effective_mirror_path(path: str, mount: str, actual_mount: str) -> str:
        mt = (mount or "").rstrip("/")
        if mt and (path == mt or path.startswith(mt + "/")):
            return (actual_mount or "").rstrip("/") + path[len(mt):]
        return path

    def _execute_verify(self, op_id: str, backup_id: str) -> dict[str, Any]:
        meta = self.store.get(backup_id)
        if meta is None:
            raise SaveGuardError("E006", "Damaged backup", message_key="backup_not_found", details={"backup_id": backup_id})
        payload = self.store.payload_path(backup_id)
        total = int(meta.get("size_bytes") or 0)

        def setpct(pct: float, processed: int | None = None, stage: str | None = None, key: str | None = None) -> None:
            self.jobs.progress(
                op_id, pct,
                processed_bytes=processed if processed is not None else int(total * pct / 100.0),
                total_bytes=total or None, stage=stage, message_key=key,
            )

        self.jobs.update(op_id, state="running", stage="hashing", message_key="verifying_local", message="Checking backup")
        setpct(10, 0, "hashing", "verifying_local")
        if not payload.is_file():
            meta["integrity_status"] = "missing"
            self.store.save_meta(meta)
            self.log.error("verify_failed", f"Integrity check failed: {backup_id} missing locally", backup_id=backup_id, error_code="E006")
            raise SaveGuardError("E006", "Damaged backup", message_key="backup_payload_missing", details={"backup_id": backup_id, "reason": "payload_missing"})

        def hash_cb(done: int, size: int) -> None:
            if size > 0:
                setpct(10 + 35 * clamp(done / size, 0.0, 1.0), done, "hashing", "verifying_local")

        try:
            actual = sha256_file(payload, progress=hash_cb)
        except OSError as exc:
            meta["integrity_status"] = "missing"
            self.store.save_meta(meta)
            raise SaveGuardError("E006", "Damaged backup", message_key="backup_payload_missing", details={"backup_id": backup_id, "error": str(exc)})
        expected = meta.get("checksum")
        if not expected or str(expected).lower() != actual.lower():
            meta["integrity_status"] = "corrupt"
            self.store.save_meta(meta)
            self.log.error(
                "verify_failed", f"Integrity check failed: {backup_id} checksum mismatch",
                backup_id=backup_id, error_code="E005", expected=expected, actual=actual,
            )
            raise SaveGuardError(
                "E005", "Integrity check failed", message_key="checksum_mismatch",
                details={"backup_id": backup_id, "expected_checksum": expected, "actual_checksum": actual},
            )
        setpct(50, stage="checking_archive", key="verifying_archive")
        info = inspect_zip(payload, deep=True)
        if not info["ok"]:
            meta["integrity_status"] = "corrupt"
            self.store.save_meta(meta)
            self.log.error(
                "verify_failed", f"Integrity check failed: {backup_id} damaged archive",
                backup_id=backup_id, error_code="E005", archive_error=info.get("error"),
            )
            raise SaveGuardError(
                "E005", "Integrity check failed", message_key="archive_corrupt",
                details={"backup_id": backup_id, "archive_error": info.get("error")},
            )
        setpct(78, stage="archive_ok", key="archive_ok")

        mirror_ok: bool | None = False
        mirror_status = "none"
        warnings: list[str] = []
        mirrors: list[dict[str, Any]] = []
        if isinstance(meta.get("mirror"), dict) and meta["mirror"].get("path"):
            mirrored = meta["mirror"]
            mirrors.append(mirrored)
        for extra in meta.get("extra_mirrors") or []:
            if isinstance(extra, dict) and extra.get("path"):
                mirrors.append(extra)
        mirror_results: list[dict[str, Any]] = []
        checked = 0
        unavailable = 0
        missing = 0
        if mirrors:
            setpct(82, stage="verifying_mirror", key="verifying_mirror")
            local_crc = crc32_file(payload)
            try:
                volumes = self.adapter.list_volumes()
            except SaveGuardError:
                volumes = []
            for mirror in mirrors:
                mdest = str(mirror.get("destination") or "")
                mount = str(mirror.get("mount") or "")
                stored_path = str(mirror.get("path") or "")
                vol = self._pick_volume(volumes, mdest)
                if vol is None:
                    unavailable += 1
                    warnings.append(f"Console copy cannot be verified on {mdest}: drive unavailable")
                    mirror_results.append({"destination": mirror.get("destination"), "status": "unavailable"})
                    continue
                eff = self._effective_mirror_path(stored_path, mount, str(vol.get("path") or ""))
                try:
                    present = self.adapter.console_stat(eff)
                except SaveGuardError as exc:
                    unavailable += 1
                    warnings.append(f"Console copy cannot be verified on {mdest}: {exc.code} {exc.message}")
                    mirror_results.append({"destination": mirror.get("destination"), "status": "unavailable"})
                    continue
                if not present:
                    missing += 1
                    mirror["verified"] = False
                    mirror_results.append({"destination": mirror.get("destination"), "status": "missing"})
                    warnings.append(f"Console copy missing on {mdest} ({eff})")
                    self.log.warning(
                        "mirror_copy_missing", f"Backup copy is missing on the connected drive: {mdest}",
                        backup_id=backup_id, destination=mdest, path=eff, reason="copy_missing",
                    )
                    continue
                remote_crc = ""
                try:
                    remote_crc = self.adapter.console_hash_crc32(eff)
                except SaveGuardError as exc:
                    if getattr(exc, "message_key", "") == "mirror_file_missing" or exc.code == "E001" and "missing" in (exc.message or "").lower():
                        missing += 1
                        mirror["verified"] = False
                        mirror_results.append({"destination": mirror.get("destination"), "status": "missing"})
                        warnings.append(f"Console copy missing on {mdest} ({eff})")
                        self.log.warning(
                            "mirror_copy_missing", f"Backup copy is missing on the connected drive: {mdest}",
                            backup_id=backup_id, destination=mdest, path=eff, reason="copy_missing",
                        )
                    else:
                        unavailable += 1
                        warnings.append(f"Console copy cannot be verified on {mdest}: {exc.code} {exc.message}")
                        mirror_results.append({"destination": mirror.get("destination"), "status": "unavailable"})
                    continue
                if remote_crc.lower() == local_crc.lower():
                    checked += 1
                    mirror["verified"] = True
                    mirror["crc32"] = local_crc
                    mirror_results.append({"destination": mirror.get("destination"), "status": "verified"})
                else:
                    mirror["verified"] = False
                    self.store.save_meta(meta)
                    self.log.error(
                        "verify_failed", f"Integrity check failed: copy of {backup_id} on drive is damaged",
                        backup_id=backup_id, error_code="E005", reason="mirror_checksum_mismatch",
                        destination=mirror.get("destination"),
                    )
                    raise SaveGuardError(
                        "E005", "Integrity check failed", message_key="mirror_checksum_mismatch",
                        details={
                            "backup_id": backup_id, "reason": "mirror_checksum_mismatch",
                            "destination": mirror.get("destination"),
                            "local_crc32": local_crc, "remote_crc32": remote_crc,
                        },
                    )
            if missing:
                mirror_status = "missing"
                mirror_ok = False
            elif unavailable:
                mirror_status = "unavailable"
                mirror_ok = None
            elif checked:
                mirror_status = "verified"
                mirror_ok = True
        meta["integrity_status"] = "verified"
        meta["last_verified_at"] = to_iso(utc_now())
        self.store.save_meta(meta)
        setpct(96, stage="finalizing", key="finalizing")
        self.log.info(
            "verify_completed", f"Integrity check for {backup_id} successful",
            backup_id=backup_id, mirror_status=mirror_status, mirrors=mirror_results, warnings=warnings,
        )
        if not meta.get("mirror_errors"):
            self._prune_group(str(meta.get("title_id")), str(meta.get("user_id")))
        return {
            "backup_id": backup_id,
            "checksum_ok": True,
            "archive_ok": True,
            "mirror_ok": mirror_ok,
            "mirror_status": mirror_status,
            "mirrors": mirror_results,
            "integrity_status": "verified",
            "repair_available": bool(missing),
            "warnings": warnings,
        }

    # ------------------------------------------------------------------
    # restore
    # ------------------------------------------------------------------

    def start_restore_backup(self, backup_id: str, user_id: str | None = None) -> dict[str, Any]:
        meta = self.store.get(backup_id)
        if meta is None:
            raise SaveGuardError("E006", "Damaged backup", message_key="backup_not_found", details={"backup_id": backup_id, "reason": "not_found"})
        target = meta.get("user_id")
        if user_id is not None:
            if not isinstance(user_id, str):
                raise ValueError("user_id must be a string")
            norm = normalize_user_id(user_id)
            if norm is None:
                raise ValueError("invalid user_id")
            target = norm
        if target != meta.get("user_id"):
            raise SaveGuardError(
                "E007", "User profile mismatch", message_key="user_profile_mismatch",
                details={"backup_user_id": meta.get("user_id"), "target_user_id": target},
            )
        if meta.get("integrity_status") != "verified":
            raise SaveGuardError(
                "E005", "Integrity check failed", message_key="backup_not_verified",
                details={"backup_id": backup_id, "integrity_status": meta.get("integrity_status")},
            )
        if not self.store.payload_exists(backup_id):
            raise SaveGuardError("E006", "Damaged backup", message_key="backup_payload_missing", details={"backup_id": backup_id})
        running = self._running_title_now()
        if running and str(running).upper() in (str(meta.get("title_id")).upper(), str(meta.get("save_title_id") or "").upper()):
            raise SaveGuardError("E004", "Game still running", details={"title_id": running, "backup_id": backup_id})
        op = self._reserve_job(
            "restore", game_name=str(meta.get("game_name") or ""), title_id=meta.get("title_id"),
            backup_id=backup_id, user_id=target, total_bytes=int(meta.get("size_bytes") or 0),
            message_key="queued", message="Restore queued",
        )
        self.log.info(
            "restore_queued", f"Restore of {backup_id} queued",
            operation_id=op["operation_id"], backup_id=backup_id, user_id=target,
        )
        self._launch(op["operation_id"], self._execute_restore, backup_id, str(target))
        return {"operation_id": op["operation_id"], "state": "queued", "backup_id": backup_id, "user_id": target}

    def _execute_restore(self, op_id: str, backup_id: str, target_user: str) -> dict[str, Any]:
        meta = self.store.get(backup_id)
        if meta is None:
            raise SaveGuardError("E006", "Damaged backup", message_key="backup_not_found", details={"backup_id": backup_id})
        title_id = str(meta.get("title_id") or "")
        save_title = str(meta.get("save_title_id") or title_id)
        game_name = str(meta.get("game_name") or title_id)
        platform = str(meta.get("platform") or "PS5")
        total = int(meta.get("size_bytes") or 0)

        def setpct(pct: float, stage: str, key: str) -> None:
            self.jobs.progress(
                op_id, pct, processed_bytes=int(total * pct / 100.0), total_bytes=total or None,
                stage=stage, message_key=key, message=game_name,
            )

        self.jobs.update(op_id, state="running", stage="preparing", message_key="preparing_restore")
        setpct(5, "preparing", "preparing_restore")
        payload = self.store.payload_path(backup_id)
        if not payload.is_file():
            raise SaveGuardError("E006", "Damaged backup", message_key="backup_payload_missing", details={"backup_id": backup_id})

        # Refuse while the game is running (checked again right before writing).
        running = self._running_title_now()
        if running and str(running).upper() in (title_id.upper(), save_title.upper()):
            raise SaveGuardError("E004", "Game still running", details={"title_id": running, "backup_id": backup_id})

        # Re-check the archive before touching the console.
        setpct(8, "verifying_archive", "verifying_archive")
        actual = sha256_file(payload)
        if not meta.get("checksum") or str(meta["checksum"]).lower() != actual.lower():
            meta["integrity_status"] = "corrupt"
            self.store.save_meta(meta)
            raise SaveGuardError(
                "E005", "Integrity check failed", message_key="checksum_mismatch",
                details={"backup_id": backup_id, "expected_checksum": meta.get("checksum"), "actual_checksum": actual},
            )

        cfg = self.config_manager.get()
        try:
            catalog = self.get_catalog()
            game = self._find_game(catalog, title_id)
            saves = catalog["saves"]
        except SaveGuardError:
            game = None
            saves = self.adapter.list_saves()
        if game is None:
            game = {
                "title_id": title_id, "save_title_id": save_title, "game_name": game_name,
                "platform": platform, "origin": "restore_meta", "installed": False,
                "image_backed": False, "system": False, "users": {},
            }
        ps5_uid = ps5_id_from_user_key(target_user)
        matching = [
            s for s in saves
            if str(s.get("title_id")) == save_title and s.get("user_key") == target_user
        ]
        matching.sort(key=lambda s: (str(s.get("platform")) != platform, str(s.get("path"))))
        current_save = matching[0] if matching else None
        save_path = current_save["path"] if current_save else default_save_path(save_title, target_user, platform)

        safety_id: str | None = None
        if current_save is not None:
            setpct(12, "safety_backup", "safety_backup")
            self.log.info(
                "restore_safety_backup_started", f"Extra backup before restoring {backup_id}",
                backup_id=backup_id, title_id=title_id, user_id=target_user,
            )

            def emit_safety(frac: float, stage: str, key: str) -> None:
                setpct(12 + 30 * clamp(frac, 0.0, 1.0), "safety_backup", key)

            safety, _partial = self._backup_one(
                op_id=op_id, game=game, user_key=target_user, user_saves=matching, cfg={**cfg, "verify_integrity": True},
                backup_type="pre_restore", trigger="pre_restore", session_minutes=0,
                note=f"Automatic backup before restoring {backup_id}",
                emit=emit_safety,
            )
            safety_id = str(safety["backup_id"])
            if _partial:
                # Explicit restore policy: a verified local safety copy is sufficient to proceed;
                # failed intended mirrors stay recorded on the pre_restore backup and are logged.
                self.log.warning(
                    "restore_safety_backup_partial",
                    "Restore continues with the verified local safety copy; some mirror targets failed",
                    backup_id=backup_id, title_id=title_id, user_id=target_user,
                    safety_backup_id=safety_id, failed_targets=list(safety.get("mirror_errors") or []),
                )
        else:
            self.log.info(
                "restore_no_current_save",
                f"No existing save for {title_id} ({target_user}); no safety copy will be made",
                backup_id=backup_id, title_id=title_id, user_id=target_user,
            )

        running = self._running_title_now()
        if running and str(running).upper() in (title_id.upper(), save_title.upper()):
            raise SaveGuardError("E004", "Game still running", details={"title_id": running, "backup_id": backup_id})

        setpct(45, "restoring", "restoring")
        self.log.info(
            "restore_started", f"Save {backup_id} is being restored",
            backup_id=backup_id, title_id=title_id, user_id=target_user, safety_backup_id=safety_id,
        )
        try:
            self.adapter.restore_save_archive(save_title, save_path, ps5_uid, str(payload))
        except SaveGuardError as exc:
            self.log.error(
                "restore_failed", f"Restore of {backup_id} failed: {exc.code} {exc.message}",
                backup_id=backup_id, title_id=title_id, user_id=target_user, error_code=exc.code,
                safety_backup_id=safety_id,
            )
            raise

        setpct(90, "post_restore", "post_restore_verify")
        try:
            after = self.adapter.list_saves()
            present = any(str(s.get("title_id")) == save_title and s.get("user_key") == target_user for s in after)
            if not present:
                self.log.warning(
                    "restore_post_check", f"Save missing from backup list after restore ({title_id}, {target_user})",
                    backup_id=backup_id, title_id=title_id, user_id=target_user,
                )
        except Exception:
            pass
        setpct(97, "finalizing", "finalizing")
        meta["restored_at"] = to_iso(utc_now())
        meta["restored_count"] = int(meta.get("restored_count") or 0) + 1
        self.store.save_meta(meta)
        self.log.info(
            "restore_completed", f"Save {backup_id} restored successfully",
            backup_id=backup_id, title_id=title_id, user_id=target_user, safety_backup_id=safety_id,
        )
        return {
            "backup_id": backup_id,
            "title_id": title_id,
            "user_id": target_user,
            "save_path": save_path,
            "restored": True,
            "safety_backup_id": safety_id,
        }
