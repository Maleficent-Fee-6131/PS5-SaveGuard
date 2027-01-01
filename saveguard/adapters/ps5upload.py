"""Live console adapter for the PS5Upload engine (http://127.0.0.1:19113).

PS5Upload (https://github.com/phantomptr/ps5upload) is a jailbreak homebrew
payload + local engine that already implements the delicate save handling on
the console (save.mount, account-bound save archives, restore with a safety
copy first).  SaveGuard does not reimplement any of that; it uses PS5Upload's
local HTTP API as the console interface:

* GET  /api/ps5/apps/installed        installed titles
* GET  /api/ps5/saves/list            saves of all users
* GET  /api/ps5/volumes               mounted console volumes (M.2, USB, internal)
* GET  /api/ps5/activity/get          current game + per-title play time
* GET  /api/save-backup               PS5Upload backup settings (backup folder)
* POST /api/save-backup/now           create a PS5Upload save archive (ZIP)
* POST /api/save-backup/restore-file  restore a PS5Upload save archive
* POST /api/ps5/fs/*                  mkdir / delete / hash / stat on the console
* POST /api/transfer/file + /api/jobs upload a file to the console and follow it
* GET  /api/ps5/app-icon              game cover/icon

Tested read-only against PS5Upload 14.0.15 on 2026-12-30.  Write operations
through this adapter are implemented but NOT yet verified on real hardware in
this version (see KNOWN_ISSUES.md / HANDOVER.md).
"""

from __future__ import annotations

import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from .. import version
from ..errors import AdapterError, classify_ps5upload_error
from ..util import is_safe_component, is_safe_title_id
from .base import (
    default_save_path,
    platform_from_title,
    ps5_id_from_user_key,
    user_key_from_ps5,
    volume_kind,
)

_DEFAULT_TIMEOUT = 20.0
_BACKUP_TIMEOUT = 1800.0
_MIRROR_TIMEOUT = 1800.0


class Ps5UploadAdapter:
    mode = "live"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:19113",
        address: str | None = None,
        timeout: float = _DEFAULT_TIMEOUT,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.address = address.strip() if address else None
        self.timeout = float(timeout)
        self._lock = threading.RLock()
        self._health_cache: dict[str, Any] | None = None
        self._health_cache_ts = 0.0
        self._details_cache: dict[str, dict[str, Any] | None] = {}

    # ------------------------------------------------------------------
    # low level HTTP
    # ------------------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        timeout: float | None = None,
        raw: bool = False,
    ) -> Any:
        url = self.base_url + path
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        data = None
        headers = {
            "Accept": "*/*" if raw else "application/json",
            "User-Agent": f"PS5-SaveGuard/{version.BACKEND_VERSION}",
        }
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        effective_timeout = self.timeout if timeout is None else timeout
        try:
            with urllib.request.urlopen(req, timeout=effective_timeout) as resp:
                payload = resp.read()
                content_type = resp.headers.get("Content-Type", "application/octet-stream")
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw_body = b""
            try:
                raw_body = exc.read()
            except Exception:
                pass
            try:
                exc.close()
            except Exception:
                pass
            text = raw_body.decode("utf-8", errors="replace")
            message = text.strip() or str(exc)
            parsed = None
            try:
                parsed = json.loads(text)
            except Exception:
                parsed = None
            if isinstance(parsed, dict):
                message = str(parsed.get("error") or parsed.get("message") or parsed.get("detail") or message)
                if parsed.get("hint"):
                    message = f"{message} ({parsed['hint']})"
            code, key = classify_ps5upload_error(message, exc.code)
            raise AdapterError(
                code,
                message,
                message_key=key,
                details={"http_status": exc.code, "path": path, "ps5upload_error": message},
            ) from None
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise AdapterError(
                "E010",
                f"PS5Upload engine unavailable ({self.base_url})",
                message_key="ps5upload_unreachable",
                details={"url": self.base_url, "error": str(reason)},
                retryable=True,
            ) from None

        if raw:
            return {"bytes": payload, "content_type": content_type.split(";")[0].strip(), "status": status}

        if not payload:
            return {}
        try:
            return json.loads(payload.decode("utf-8"))
        except Exception as exc:
            raise AdapterError(
                "E099",
                "Invalid response from PS5Upload",
                message_key="ps5upload_bad_response",
                details={"path": path, "error": str(exc)},
            ) from None

    def _get(self, path: str, params: dict[str, Any] | None = None, timeout: float | None = None) -> Any:
        return self._request("GET", path, params=params, timeout=timeout)

    def _post(self, path: str, body: dict[str, Any], timeout: float | None = None) -> Any:
        return self._request("POST", path, body=body, timeout=timeout)

    def _body(self, response: Any) -> dict[str, Any]:
        # Raw engine responses are the JSON object itself.  Be tolerant and
        # unwrap a {status, body} envelope if one is ever returned.
        if isinstance(response, dict) and "body" in response and "status" in response and isinstance(response.get("body"), dict):
            return response["body"]
        return response if isinstance(response, dict) else {}

    def _addr(self) -> str:
        with self._lock:
            if self.address:
                return self.address
        # Engine unreachable -> E010 from _get; do not mask it as "no console".
        data = self._body(self._get("/api/consoles", timeout=5.0))
        consoles = data.get("consoles") if isinstance(data, dict) else None
        if isinstance(consoles, list) and consoles:
            first = consoles[0] if isinstance(consoles[0], dict) else {}
            host = first.get("host") or first.get("address") or first.get("addr")
            if isinstance(host, str) and host:
                with self._lock:
                    self.address = host
                return host
        raise AdapterError(
            "E001",
            "No PS5 configured in PS5Upload",
            message_key="console_not_configured",
        )

    # ------------------------------------------------------------------
    # read-only console information
    # ------------------------------------------------------------------

    def health(self) -> dict[str, Any]:
        with self._lock:
            if self._health_cache is not None and time.monotonic() - self._health_cache_ts < 3.0:
                return dict(self._health_cache)
        result: dict[str, Any] = {
            "connected": False,
            "adapter": "ps5upload",
            "adapter_version": None,
            "engine_version": None,
            "console_name": None,
            "firmware": None,
            "address": self.address,
            "error": None,
        }
        try:
            ver = self._body(self._get("/api/version", timeout=3.0))
            result["engine_version"] = ver.get("version")
            result["adapter_version"] = ver.get("version")
            addr = self._addr()
            result["address"] = addr
            try:
                consoles = self._body(self._get("/api/consoles", timeout=3.0)).get("consoles") or []
                for item in consoles:
                    if isinstance(item, dict) and item.get("host") == addr:
                        result["console_name"] = item.get("name")
                        break
            except AdapterError:
                pass
            status = self._body(self._get("/api/ps5/status", params={"addr": addr}, timeout=5.0))
            kernel = str(status.get("ps5_kernel") or "")
            match = re.search(r"(\d+\.\d+)", kernel)
            result["firmware"] = match.group(1) if match else (kernel or None)
            result["connected"] = True
        except AdapterError as exc:
            result["error"] = exc.message
            if exc.code == "E010":
                result["error"] = "PS5Upload engine unavailable"
        except Exception as exc:  # health must never raise
            result["error"] = str(exc)
        with self._lock:
            self._health_cache = dict(result)
            self._health_cache_ts = time.monotonic()
        return result

    def list_apps(self) -> list[dict[str, Any]]:
        addr = self._addr()
        data = self._body(self._get("/api/ps5/apps/installed", params={"addr": addr}, timeout=30.0))
        out: list[dict[str, Any]] = []
        for item in data.get("titles") or []:
            if not isinstance(item, dict):
                continue
            title_id = str(item.get("title_id") or "").strip().upper()
            if not title_id:
                continue
            save_title = str(item.get("save_title_id") or "").strip().upper() or title_id
            out.append(
                {
                    "title_id": title_id,
                    "name": str(item.get("title_name") or title_id),
                    "platform": platform_from_title(title_id),
                    "origin": str(item.get("origin") or "unknown"),
                    "image_backed": bool(item.get("image_backed", False)),
                    "system": bool(item.get("system", False)),
                    "save_title_id": save_title,
                    "installed": True,
                }
            )
        return out

    def list_saves(self) -> list[dict[str, Any]]:
        addr = self._addr()
        data = self._body(self._get("/api/ps5/saves/list", params={"addr": addr}, timeout=30.0))
        out: list[dict[str, Any]] = []
        for item in data.get("saves") or []:
            if not isinstance(item, dict):
                continue
            title_id = str(item.get("title_id") or "").strip()
            kind = str(item.get("kind") or "ps5").lower()
            if not title_id or title_id.lower().startswith("sce_backup"):
                continue  # console-internal backup folders, not a game save
            try:
                uid = int(item.get("user_id"))
            except (TypeError, ValueError):
                continue
            out.append(
                {
                    "title_id": title_id,
                    "user_id": uid,
                    "user_key": user_key_from_ps5(uid),
                    "path": str(item.get("path") or ""),
                    "size": int(item.get("size") or 0),
                    "mtime": int(item.get("mtime") or 0),
                    "kind": kind,
                    "platform": "PS4" if kind == "ps4" else "PS5",
                }
            )
        return out

    def list_volumes(self) -> list[dict[str, Any]]:
        addr = self._addr()
        data = self._body(self._get("/api/ps5/volumes", params={"addr": addr}, timeout=10.0))
        out: list[dict[str, Any]] = []
        for item in data.get("volumes") or []:
            if not isinstance(item, dict):
                continue
            path = str(item.get("path") or "")
            if not path:
                continue
            out.append(
                {
                    "path": path,
                    "kind": volume_kind(path),
                    "fs_type": str(item.get("fs_type") or ""),
                    "total_bytes": int(item.get("total_bytes") or 0),
                    "free_bytes": int(item.get("free_bytes") or 0),
                    "writable": bool(item.get("writable", False)),
                    "is_placeholder": bool(item.get("is_placeholder", False)),
                }
            )
        return out

    def get_activity(self) -> dict[str, Any]:
        addr = self._addr()
        data = self._body(self._get("/api/ps5/activity/get", params={"addr": addr}, timeout=8.0))
        titles: list[dict[str, Any]] = []
        for item in data.get("titles") or []:
            if not isinstance(item, dict):
                continue
            title_id = str(item.get("title_id") or "").strip().upper()
            if not title_id:
                continue
            titles.append(
                {
                    "title_id": title_id,
                    "name": item.get("name"),
                    "total_seconds": int(item.get("total_seconds") or 0),
                    "session_active": bool(item.get("session_active", False)),
                    "launches": int(item.get("launches") or 0),
                    "last_launch_ts": int(item.get("last_launch_ts") or 0),
                    "last_seen_ts": int(item.get("last_seen_ts") or 0),
                }
            )
        current = str(data.get("current_title") or "").strip().upper()
        return {"current_title": current, "titles": titles}

    def get_app_details(self, title_id: str) -> dict[str, Any] | None:
        title_id = (title_id or "").strip().upper()
        if not is_safe_component(title_id):
            return None
        with self._lock:
            if title_id in self._details_cache:
                cached = self._details_cache[title_id]
                return dict(cached) if cached else None
        try:
            data = self._body(self._get("/api/games/" + urllib.parse.quote(title_id), timeout=8.0))
            consoles = data.get("consoles") if isinstance(data, dict) else None
            version_str = None
            if isinstance(consoles, list) and consoles and isinstance(consoles[0], dict):
                version_str = consoles[0].get("version")
            details = {
                "title_id": title_id,
                "name": data.get("title") if isinstance(data, dict) else None,
                "platform": data.get("platform") if isinstance(data, dict) else None,
                "game_version": version_str,
            }
        except AdapterError:
            details = None
        with self._lock:
            self._details_cache[title_id] = details
        return dict(details) if details else None

    def fetch_icon(self, title_id: str) -> tuple[bytes, str] | None:
        try:
            addr = self._addr()
            res = self._request(
                "GET", "/api/ps5/app-icon",
                params={"addr": addr, "title_id": title_id, "size": 256},
                timeout=15.0, raw=True,
            )
            data = res.get("bytes") or b""
            if not data:
                return None
            mime = res.get("content_type") or "image/png"
            return data, mime
        except AdapterError:
            return None
        except Exception:
            return None

    # ------------------------------------------------------------------
    # save archives
    # ------------------------------------------------------------------

    def _backup_dir(self) -> str:
        data = self._body(self._get("/api/save-backup", timeout=10.0))
        settings = data.get("settings") if isinstance(data, dict) else None
        directory = str((settings or {}).get("dir") or "").strip()
        if not directory:
            raise AdapterError(
                "E001",
                "Set a backup folder in PS5Upload under Save Data → Automatic Backups",
                message_key="ps5upload_backup_dir_missing",
            )
        if not os.path.isdir(directory):
            raise AdapterError(
                "E001",
                "Cannot access PS5Upload backup folder",
                message_key="ps5upload_backup_dir_missing",
                details={"dir": directory},
            )
        return directory

    @staticmethod
    def _find_named_file(root: str, file_name: str, max_depth: int = 8) -> str | None:
        base_depth = os.path.abspath(root).rstrip(os.sep).count(os.sep)
        found: list[str] = []
        for current, dirs, files in os.walk(root):
            depth = os.path.abspath(current).rstrip(os.sep).count(os.sep) - base_depth
            if depth >= max_depth:
                dirs[:] = []
            if file_name in files:
                candidate = os.path.join(current, file_name)
                if os.path.isfile(candidate):
                    found.append(candidate)
        if not found:
            return None
        found.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        return found[0]

    def create_save_archive(self, save_title_id: str, ps5_user_id: int, progress_cb: Callable[[float], None]) -> str:
        backup_dir = self._backup_dir()
        addr = self._addr()
        try:
            progress_cb(0.05)
        except Exception:
            pass
        result = self._body(
            self._post(
                "/api/save-backup/now",
                {"addr": addr, "title_id": save_title_id, "user_id": int(ps5_user_id)},
                timeout=_BACKUP_TIMEOUT,
            )
        )
        if not result.get("ok"):
            raise AdapterError(
                "E099",
                "PS5Upload did not confirm the backup",
                message_key="ps5upload_backup_not_confirmed",
            )
        file_name = str(result.get("file") or "")
        if not file_name or os.path.basename(file_name) != file_name:
            raise AdapterError(
                "E099",
                "PS5Upload returned an invalid filename",
                message_key="ps5upload_bad_response",
                details={"file": file_name},
            )
        try:
            progress_cb(0.9)
        except Exception:
            pass
        found = self._find_named_file(backup_dir, file_name)
        if not found:
            raise AdapterError(
                "E099",
                "PS5Upload backup missing from backup folder",
                message_key="ps5upload_archive_not_found",
                details={"dir": backup_dir, "file": file_name},
            )
        try:
            progress_cb(1.0)
        except Exception:
            pass
        return found

    def release_archive(self, path: str) -> None:
        # The archive lives in PS5Upload's own backup folder and belongs to
        # PS5Upload; SaveGuard only copied it.  Never delete it here.
        return None

    def restore_save_archive(self, save_title_id: str, save_path: str, ps5_user_id: int, zip_path: str) -> None:
        addr = self._addr()
        result = self._body(
            self._post(
                "/api/save-backup/restore-file",
                {
                    "addr": addr,
                    "title_id": save_title_id,
                    "zip": str(zip_path),
                    "save_path": save_path,
                    "user_id": int(ps5_user_id),
                },
                timeout=_BACKUP_TIMEOUT,
            )
        )
        if result.get("ok") is False:
            raise AdapterError("E099", "PS5Upload rejected the restore", message_key="restore_rejected")

    # ------------------------------------------------------------------
    # console file system (used for destination copies)
    # ------------------------------------------------------------------

    def _mkdir_one(self, path: str) -> None:
        addr = self._addr()
        try:
            self._post("/api/ps5/fs/mkdir", {"addr": addr, "path": path}, timeout=30.0)
        except AdapterError as exc:
            text = str(exc.details or "") + " " + exc.message
            if "exist" not in text.lower():
                raise

    def console_mkdir(self, path: str) -> None:
        parts = [p for p in path.split("/") if p]
        prefixes = ["/" + "/".join(parts[:i]) for i in range(1, len(parts) + 1)]
        # Start from the mount point when we recognise one; creating /mnt and
        # /mnt/ext1 is unnecessary and some firmware refuses it.
        start = 2 if len(parts) >= 2 and parts[0] == "mnt" else 0
        errors: list[AdapterError] = []
        for prefix in prefixes[start:]:
            try:
                self._mkdir_one(prefix)
            except AdapterError as exc:
                errors.append(exc)
                if exc.code in ("E010", "E013"):
                    raise
        if errors and len(errors) == len(prefixes[start:]):
            raise errors[-1]

    def console_delete(self, path: str) -> None:
        addr = self._addr()
        try:
            self._post("/api/ps5/fs/delete", {"addr": addr, "path": path}, timeout=120.0)
        except AdapterError as exc:
            blob = (exc.message + " " + json.dumps(exc.details or {}, ensure_ascii=False)).lower()
            if "no such file" in blob or "not found" in blob or "enoent" in blob:
                return
            raise

    def console_hash_crc32(self, path: str) -> str:
        addr = self._addr()
        data = self._body(self._post("/api/ps5/fs/hash", {"addr": addr, "path": path, "algo": "crc32"}, timeout=600.0))
        if "crc32" in data:
            err = data.get("err")
            value = data.get("crc32")
            if err or value is None:
                raise AdapterError(
                    "E001",
                    "Could not verify console copy",
                    message_key="mirror_hash_failed",
                    details={"path": path, "error": err},
                )
            return format(int(value) & 0xFFFFFFFF, "08x")
        if isinstance(data.get("hash"), str):
            return data["hash"].lower()
        raise AdapterError("E099", "Unexpected hash verification response", message_key="ps5upload_bad_response", details={"path": path})

    def console_stat(self, path: str) -> bool:
        addr = self._addr()
        try:
            data = self._body(self._post("/api/ps5/fs/stat", {"addr": addr, "path": path, "missing_ok": True}, timeout=30.0))
        except AdapterError as exc:
            blob = (exc.message + " " + json.dumps(exc.details or {}, ensure_ascii=False)).lower()
            if "no such file" in blob or "not found" in blob or "enoent" in blob:
                return False
            raise
        if data.get("exists") is False:
            return False
        kind = data.get("kind")
        if kind in ("file", "dir", "link", "other"):
            return True
        return bool(data) and "exists" not in data

    def upload_file(self, local_path: str, dest: str, progress_cb: Callable[[float], None]) -> None:
        addr = self._addr()
        try:
            total = os.path.getsize(local_path)
        except OSError:
            total = 0
        start = self._body(self._post("/api/transfer/file", {"addr": addr, "src": str(local_path), "dest": dest}, timeout=30.0))
        job_id = start.get("job_id")
        if not job_id:
            raise AdapterError("E099", "PS5Upload did not start an upload", message_key="ps5upload_bad_response")
        deadline = time.monotonic() + _MIRROR_TIMEOUT
        last_frac = 0.0
        while True:
            if time.monotonic() > deadline:
                raise AdapterError(
                    "E010", "Console upload timed out",
                    message_key="upload_timeout", retryable=True,
                )
            job = self._body(self._get("/api/jobs/" + urllib.parse.quote(str(job_id)), timeout=15.0))
            # Live job shape (PS5Upload 14.x): {status: running|done|failed,
            # bytes_sent, total_bytes, error}.  Persisted summaries use
            # {result: done|failed, bytes} - support both.
            sent = job.get("bytes_sent", job.get("bytes"))
            job_total = job.get("total_bytes") or total
            if isinstance(sent, (int, float)) and isinstance(job_total, (int, float)) and job_total > 0:
                frac = max(0.0, min(0.99, float(sent) / float(job_total)))
                if frac > last_frac:
                    last_frac = frac
                    try:
                        progress_cb(frac)
                    except Exception:
                        pass
            status = str(job.get("status") or "").lower()
            if status:
                if status == "done":
                    try:
                        progress_cb(1.0)
                    except Exception:
                        pass
                    return
                if status in ("failed", "error", "cancelled", "canceled"):
                    message = str(job.get("error") or job.get("message") or "Upload failed")
                    code, key = classify_ps5upload_error(message)
                    if code == "E099":
                        code = "E001"
                    raise AdapterError(code, message, message_key=key, details={"job_id": job_id, "status": status})
            else:
                result = job.get("result")
                if result is not None:
                    outcome = str(result).lower()
                    if outcome in ("done", "ok", "completed", "success"):
                        try:
                            progress_cb(1.0)
                        except Exception:
                            pass
                        return
                    message = str(job.get("message") or job.get("error") or f"Upload failed ({result})")
                    code, key = classify_ps5upload_error(message)
                    if code == "E099":
                        code = "E001"
                    raise AdapterError(code, message, message_key=key, details={"job_id": job_id, "result": result})
                state = str(job.get("state") or "").lower()
                if state in ("failed", "error", "cancelled", "canceled"):
                    message = str(job.get("message") or job.get("error") or "Upload failed")
                    code, key = classify_ps5upload_error(message)
                    if code == "E099":
                        code = "E001"
                    raise AdapterError(code, message, message_key=key, details={"job_id": job_id})
            time.sleep(0.25)
