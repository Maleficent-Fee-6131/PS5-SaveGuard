"""Configuration schema, validation and hot-reloading.

The GUI-editable configuration lives in ``<data_dir>/config.json``.  Technical
wiring (listen address, PS5Upload URL, console address, data directory) is
deliberately *not* part of this file: it is supplied on the command line or via
environment variables (see CONFIG.md).

Robustness rules:
* unknown keys in the file are ignored (and reported as warnings),
* invalid values in the file fall back to the default (initial load) or keep
  the last valid value (hot reload) and never crash the service,
* invalid JSON on hot reload keeps the last known-good configuration,
* ``set_config`` from the GUI is strict: unknown keys and invalid values are
  rejected with E008 and nothing is written.
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
from pathlib import Path
from typing import Any

from .errors import SaveGuardError
from .util import atomic_write_json, read_json, to_iso, utc_now

TITLE_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")

DESTINATIONS = ("m2", "usb", "internal", "local")
FALLBACK_DESTINATIONS = ("usb", "m2", "internal", "local", "none")
LANGUAGES = ("de", "en")
NOTIFICATION_MODES = ("all", "errors", "none")

DEFAULT_CONFIG: dict[str, Any] = {
    "config_version": 1,
    "enabled": True,
    "language": "en",
    "minimum_playtime_minutes": 10,
    "backup_destination": "m2",
    "backup_destinations": ["m2"],
    "fallback_destination": "usb",
    "fallback_enabled": False,
    "backup_on_game_exit": True,
    "backup_on_game_switch": True,
    "backup_on_crash": False,
    "only_changed_saves": True,
    "max_versions": 5,
    "keep_weekly_backup": True,
    "keep_monthly_backup": True,
    "compression": True,
    "verify_integrity": True,
    "notifications": "all",
    "excluded_games": [],
    "logging": True,
    "update_url": "https://api.github.com/repos/Maleficent-Fee-6131/PS5-SaveGuard/releases/latest",
    "compat_sync_url": "https://saveguard-compat.maleficent-fee6131.workers.dev",
}

CONFIG_KEYS = tuple(DEFAULT_CONFIG.keys())


def _issue(field: str, reason: str, message: str) -> dict[str, str]:
    return {"field": field, "reason": reason, "message": message}


def validate_field(key: str, value: Any) -> tuple[Any, dict[str, str] | None]:
    """Validate one setting.  Returns ``(normalized_value, issue_or_None)``."""
    if key == "config_version":
        if isinstance(value, bool) or not isinstance(value, int) or value != 1:
            return value, _issue(key, "unsupported_version", "config_version must be 1")
        return 1, None

    if key in {
        "enabled", "fallback_enabled", "backup_on_game_exit", "backup_on_game_switch",
        "backup_on_crash", "only_changed_saves", "keep_weekly_backup",
        "keep_monthly_backup", "compression", "verify_integrity", "logging",
    }:
        if not isinstance(value, bool):
            return value, _issue(key, "not_a_boolean", "must be a boolean (true/false)")
        return value, None

    if key == "language":
        if not isinstance(value, str) or value not in LANGUAGES:
            return value, _issue(key, "not_allowed", f"must be one of {', '.join(LANGUAGES)}")
        return value, None

    if key == "minimum_playtime_minutes":
        if isinstance(value, bool) or not isinstance(value, int):
            return value, _issue(key, "not_an_integer", "must be an integer")
        if not 0 <= value <= 1440:
            return value, _issue(key, "out_of_range", "must be between 0 and 1440 minutes")
        return value, None

    if key == "max_versions":
        if isinstance(value, bool) or not isinstance(value, int):
            return value, _issue(key, "not_an_integer", "must be an integer")
        if not 1 <= value <= 50:
            return value, _issue(key, "out_of_range", "must be between 1 and 50")
        return value, None

    if key == "backup_destination":
        if not isinstance(value, str) or value not in DESTINATIONS:
            return value, _issue(key, "not_allowed", f"must be one of {', '.join(DESTINATIONS)}")
        return value, None

    if key == "backup_destinations":
        if not isinstance(value, list) or not 1 <= len(value) <= 4:
            return value, _issue(key, "invalid_list", "must contain 1 to 4 destinations")
        out: list[str] = []
        for item in value:
            if not isinstance(item, str) or item not in DESTINATIONS:
                return value, _issue(key, "not_allowed", f"destinations must be one of {', '.join(DESTINATIONS)}")
            if item not in out:
                out.append(item)
        if "local" in out and len(out) > 1:
            return value, _issue(key, "invalid_combination", "local storage cannot be combined with other destinations")
        return out, None

    if key == "fallback_destination":
        if not isinstance(value, str) or value not in FALLBACK_DESTINATIONS:
            return value, _issue(key, "not_allowed", f"must be one of {', '.join(FALLBACK_DESTINATIONS)}")
        return value, None

    if key == "notifications":
        if not isinstance(value, str) or value not in NOTIFICATION_MODES:
            return value, _issue(key, "not_allowed", f"must be one of {', '.join(NOTIFICATION_MODES)}")
        return value, None

    if key in ("update_url", "compat_sync_url"):
        if not isinstance(value, str):
            return value, _issue(key, "not_a_string", "must be a string")
        if len(value) > 380:
            return value, _issue(key, "too_long", "must be at most 380 characters")
        if value and not value.startswith(("http://", "https://")):
            return value, _issue(key, "invalid_url", "must be empty or an HTTP(S) URL without spaces")
        if any(ord(ch) <= 0x20 or ord(ch) >= 0x7F for ch in value):
            return value, _issue(key, "invalid_url", "must be empty or an HTTP(S) URL without spaces")
        return value, None

    if key == "excluded_games":
        if not isinstance(value, list):
            return value, _issue(key, "not_a_list", "must be a list of title IDs")
        if len(value) > 500:
            return value, _issue(key, "too_many_items", "must contain at most 500 title IDs")
        out: list[str] = []
        for item in value:
            if not isinstance(item, str) or not TITLE_RE.match(item.strip()):
                return value, _issue(
                    key, "invalid_title_id",
                    "each entry must be a title ID (letters, digits and underscores, up to 32 characters)",
                )
            norm = item.strip().upper()
            if norm not in out:
                out.append(norm)
        return out, None

    # Unknown keys never reach here through the normal paths, but be safe.
    return value, _issue(key, "unknown_key", "unknown setting")


def validate_patch(patch: Any) -> tuple[dict[str, Any], list[dict[str, str]], list[str]]:
    """Validate a partial configuration.  Returns (normalized, issues, unknown_keys)."""
    issues: list[dict[str, str]] = []
    unknown: list[str] = []
    normalized: dict[str, Any] = {}
    if not isinstance(patch, dict):
        issues.append(_issue("$", "not_an_object", "Configuration must be a JSON object"))
        return normalized, issues, unknown
    for key, value in patch.items():
        if key not in DEFAULT_CONFIG:
            unknown.append(key)
            continue
        norm, issue = validate_field(key, value)
        if issue:
            issues.append(issue)
        else:
            normalized[key] = norm
    return normalized, issues, unknown


class ConfigManager:
    """Loads, validates, persists and hot-reloads ``config.json``."""

    def __init__(self, path: str | os.PathLike[str], log: Any = None) -> None:
        self.path = Path(path)
        self._log = log
        self._lock = threading.RLock()
        self._config: dict[str, Any] = copy.deepcopy(DEFAULT_CONFIG)
        self._warnings: list[dict[str, str]] = []
        self._revision = 0
        self._stamp: tuple[int, int] | None = None
        self._last_reload_at: str | None = None

    # -- loading -----------------------------------------------------------

    @property
    def stamp(self) -> tuple[int, int] | None:
        with self._lock:
            return self._stamp

    def _stat_stamp(self) -> tuple[int, int] | None:
        try:
            st = self.path.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def load(self) -> dict[str, Any]:
        with self._lock:
            if not self.path.exists():
                try:
                    atomic_write_json(self.path, DEFAULT_CONFIG)
                except OSError as exc:
                    self._warnings = [_issue("$", "cannot_write", f"Could not create configuration file: {exc}")]
                self._config = copy.deepcopy(DEFAULT_CONFIG)
                self._stamp = self._stat_stamp()
                self._revision = 1
                self._last_reload_at = to_iso(utc_now())
                return copy.deepcopy(self._config)

            doc, parse_issue = self._read_file()
            if parse_issue is not None:
                self._config = copy.deepcopy(DEFAULT_CONFIG)
                self._warnings = [parse_issue]
                self._stamp = self._stat_stamp()
                self._revision = 1
                self._last_reload_at = to_iso(utc_now())
                self._emit_warnings("config_load_warnings")
                return copy.deepcopy(self._config)

            assert isinstance(doc, dict)
            self._config, self._warnings = self._sanitize(doc, base=None, initial=True)
            self._stamp = self._stat_stamp()
            self._revision = 1
            self._last_reload_at = to_iso(utc_now())
            self._emit_warnings("config_load_warnings")
            return copy.deepcopy(self._config)

    def _read_file(self) -> tuple[Any, dict[str, str] | None]:
        try:
            text = self.path.read_text(encoding="utf-8-sig")
            return json.loads(text), None
        except json.JSONDecodeError as exc:
            return None, _issue("$", "invalid_json", f"Configuration file contains invalid JSON: {exc.msg} (line {exc.lineno})")
        except OSError as exc:
            return None, _issue("$", "cannot_read", f"Could not read configuration file: {exc}")

    def _sanitize(
        self,
        doc: dict[str, Any],
        base: dict[str, Any] | None,
        initial: bool,
    ) -> tuple[dict[str, Any], list[dict[str, str]]]:
        warnings: list[dict[str, str]] = []
        if not isinstance(doc, dict):
            warnings.append(_issue("$", "not_an_object", "Configuration must be a JSON object; using default settings"))
            return copy.deepcopy(DEFAULT_CONFIG), warnings

        for key in doc:
            if key not in DEFAULT_CONFIG:
                warnings.append(_issue(key, "unknown_key", "Unknown setting ignored"))

        result: dict[str, Any] = {}
        for key, default in DEFAULT_CONFIG.items():
            if key not in doc:
                result[key] = copy.deepcopy(default)
                continue
            try:
                norm, issue = validate_field(key, doc[key])
            except Exception as exc:  # defensive: validation must never crash
                norm, issue = None, _issue(key, "invalid_value", f"Invalid value: {exc}")
            if issue is None:
                result[key] = norm
            else:
                warnings.append(issue)
                if base is not None and not initial:
                    result[key] = copy.deepcopy(base.get(key, default))
                elif key == "config_version":
                    result[key] = 1
                else:
                    result[key] = copy.deepcopy(default)
        if "backup_destinations" in doc:
            result["backup_destination"] = result["backup_destinations"][0]
        else:
            result["backup_destinations"] = [result["backup_destination"]]
        return result, warnings

    def _emit_warnings(self, event: str) -> None:
        if not self._log:
            return
        for w in self._warnings:
            self._log.warning(
                event,
                f"Konfiguration: {w['field']}: {w['message']}",
                field=w["field"], reason=w["reason"],
            )

    # -- reading -----------------------------------------------------------

    def get(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._config)

    def info(self) -> dict[str, Any]:
        with self._lock:
            return {
                "path": str(self.path),
                "revision": self._revision,
                "warnings": copy.deepcopy(self._warnings),
                "last_reload_at": self._last_reload_at,
            }

    # -- strict updates from the GUI ---------------------------------------

    def apply(self, *, patch: Any = None, full: Any = None) -> dict[str, Any]:
        """Apply a partial ``patch`` or a complete ``full`` configuration.

        Strict: any unknown key or invalid value raises E008 and nothing is
        written or changed.
        """
        if (patch is None) == (full is None):
            raise ValueError("exactly one of patch/full is required")
        with self._lock:
            source = full if full is not None else patch
            if not isinstance(source, dict):
                raise SaveGuardError(
                    "E008",
                    "Invalid configuration",
                    message_key="config_invalid",
                    details={"errors": [_issue("$", "not_an_object", "Configuration must be a JSON object")]},
                )
            candidate = copy.deepcopy(DEFAULT_CONFIG) if full is not None else copy.deepcopy(self._config)
            issues: list[dict[str, str]] = []
            for key, value in source.items():
                if key not in DEFAULT_CONFIG:
                    issues.append(_issue(key, "unknown_key", "Unknown setting"))
                    continue
                norm, issue = validate_field(key, value)
                if issue:
                    issues.append(issue)
                else:
                    candidate[key] = norm
            if not issues:
                if "backup_destinations" in source:
                    candidate["backup_destination"] = candidate["backup_destinations"][0]
                elif "backup_destination" in source:
                    candidate["backup_destinations"] = [candidate["backup_destination"]]
            if issues:
                raise SaveGuardError(
                    "E008",
                    "Invalid configuration",
                    message_key="config_invalid",
                    details={"errors": issues},
                )
            try:
                atomic_write_json(self.path, candidate)
            except OSError as exc:
                raise SaveGuardError(
                    "E099",
                    "Could not save configuration",
                    message_key="config_save_failed",
                    details={"error": str(exc)},
                ) from exc
            old = self._config
            self._config = candidate
            self._warnings = []
            self._revision += 1
            self._stamp = self._stat_stamp()
            self._last_reload_at = to_iso(utc_now())
            if self._log:
                changed = [k for k in candidate if old.get(k) != candidate.get(k)]
                self._log.info(
                    "config_updated",
                    "Configuration changed via API",
                    changed=changed, revision=self._revision,
                )
            return copy.deepcopy(candidate)

    # -- hot reload --------------------------------------------------------

    def reload_if_changed(self) -> bool:
        """Reload the file if it changed on disk.  Returns True if config changed."""
        with self._lock:
            stamp = self._stat_stamp()
            if stamp is None or stamp == self._stamp:
                return False
            self._stamp = stamp
            doc, parse_issue = self._read_file()
            if parse_issue is not None:
                self._warnings = [parse_issue]
                if self._log:
                    self._log.warning(
                        "config_reload_failed",
                        f"Invalid configuration file, keeping last valid settings: {parse_issue['message']}",
                        reason=parse_issue["reason"],
                    )
                return False
            assert isinstance(doc, dict)
            old = self._config
            new, warnings = self._sanitize(doc, base=old, initial=False)
            self._config = new
            self._warnings = warnings
            self._last_reload_at = to_iso(utc_now())
            changed_keys = [k for k in new if old.get(k) != new.get(k)]
            changed = bool(changed_keys)
            if changed:
                self._revision += 1
            if self._log and (changed or warnings):
                self._log.info(
                    "config_reloaded",
                    "Configuration reloaded" + (f" (changed: {', '.join(changed_keys)})" if changed else ""),
                    changed=changed_keys, revision=self._revision,
                )
                for w in warnings:
                    self._log.warning(
                        "config_value_ignored",
                        f"Konfiguration: {w['field']}: {w['message']}",
                        field=w["field"], reason=w["reason"],
                    )
            return changed
