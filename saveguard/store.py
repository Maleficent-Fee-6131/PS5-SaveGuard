"""Backup repository: backup folders, metadata files, local icons, temp workdirs.

Folder layout below ``<data_dir>``::

    backups/<backup_id>/meta.json      metadata (schema see BACKUP_FORMAT.md)
    backups/<backup_id>/payload.zip    PS5Upload-compatible save archive
    backups/<backup_id>/icon0.png|jpg  cover copied at backup time (optional)
    icons/<title_id>.png|jpg           icon cache served at /v1/icons/<title_id>
    tmp/                               work directories (cleaned at startup)
"""

from __future__ import annotations

import copy
import os
import re
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any

from .errors import SaveGuardError
from .util import atomic_write_bytes, atomic_write_json, is_safe_component, read_json, remove_tree
from .version import BACKUP_SCHEMA_VERSION

_MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
_EXT_BY_MIME = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
}
_BACKUP_ID_RE = re.compile(r"^backup_(\d+)$")


class BackupStore:
    def __init__(self, data_dir: str | os.PathLike[str], log: Any = None) -> None:
        self.data_dir = Path(data_dir)
        self.backups_dir = self.data_dir / "backups"
        self.icons_dir = self.data_dir / "icons"
        self.tmp_dir = self.data_dir / "tmp"
        for d in (self.backups_dir, self.icons_dir, self.tmp_dir):
            d.mkdir(parents=True, exist_ok=True)
        self._log = log
        self._lock = threading.RLock()
        self._cache: dict[str, dict[str, Any]] = {}
        self._clean_tmp()
        self.reload()

    def _clean_tmp(self) -> None:
        try:
            for child in self.tmp_dir.iterdir():
                try:
                    if child.is_dir():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
                except OSError:
                    pass
        except OSError:
            pass

    # -- index -------------------------------------------------------------

    def reload(self) -> None:
        with self._lock:
            cache: dict[str, dict[str, Any]] = {}
            try:
                entries = list(self.backups_dir.iterdir())
            except OSError:
                entries = []
            for entry in entries:
                if not entry.is_dir():
                    continue
                match = _BACKUP_ID_RE.match(entry.name)
                if not match:
                    continue
                meta_path = entry / "meta.json"
                try:
                    meta = read_json(meta_path)
                except Exception as exc:
                    if self._log:
                        self._log.warning(
                            "backup_meta_unreadable",
                            f"Metadata for {entry.name} could not be read",
                            backup_id=entry.name, error=str(exc),
                        )
                    continue
                if not isinstance(meta, dict):
                    continue
                meta["backup_id"] = entry.name
                meta.setdefault("schema_version", BACKUP_SCHEMA_VERSION)
                cache[entry.name] = meta
            self._cache = cache

    def all(self) -> list[dict[str, Any]]:
        with self._lock:
            items = [copy.deepcopy(m) for m in self._cache.values()]
        items.sort(key=lambda m: (str(m.get("created_at") or ""), str(m.get("backup_id") or "")), reverse=True)
        return items

    def get(self, backup_id: str) -> dict[str, Any] | None:
        with self._lock:
            meta = self._cache.get(backup_id)
            return copy.deepcopy(meta) if meta is not None else None

    def count(self) -> int:
        with self._lock:
            return len(self._cache)

    def max_numeric_id(self) -> int:
        highest = 0
        with self._lock:
            for backup_id in self._cache:
                m = _BACKUP_ID_RE.match(backup_id)
                if m:
                    highest = max(highest, int(m.group(1)))
        return highest

    def save_meta(self, meta: dict[str, Any]) -> None:
        backup_id = str(meta.get("backup_id") or "")
        if not _BACKUP_ID_RE.match(backup_id):
            raise SaveGuardError("E099", "Invalid backup ID", message_key="invalid_backup_id", details={"backup_id": backup_id})
        folder = self.backups_dir / backup_id
        if not folder.is_dir():
            raise SaveGuardError(
                "E006", "Damaged backup", message_key="backup_not_found",
                details={"backup_id": backup_id, "reason": "directory_missing"},
            )
        meta = copy.deepcopy(meta)
        meta["schema_version"] = BACKUP_SCHEMA_VERSION
        atomic_write_json(folder / "meta.json", meta)
        with self._lock:
            self._cache[backup_id] = copy.deepcopy(meta)

    # -- paths / folders ---------------------------------------------------

    def backup_dir(self, backup_id: str) -> Path:
        return self.backups_dir / backup_id

    def payload_path(self, backup_id: str) -> Path:
        return self.backups_dir / backup_id / "payload.zip"

    def payload_exists(self, backup_id: str) -> bool:
        return self.payload_path(backup_id).is_file()

    def new_workdir(self, prefix: str = "work_") -> Path:
        return Path(tempfile.mkdtemp(prefix=prefix, dir=str(self.tmp_dir)))

    def commit_workdir(self, workdir: Path, meta: dict[str, Any]) -> None:
        """Write meta.json into ``workdir`` and atomically move it to ``backups/<id>``."""
        backup_id = str(meta.get("backup_id") or "")
        if not _BACKUP_ID_RE.match(backup_id):
            raise SaveGuardError("E099", "Invalid backup ID", message_key="invalid_backup_id")
        target = self.backups_dir / backup_id
        if target.exists():
            raise SaveGuardError("E099", "Backup ID already in use", message_key="backup_id_conflict", details={"backup_id": backup_id})
        payload = workdir / "payload.zip"
        if not payload.is_file():
            raise SaveGuardError("E099", "Backup contains no archive", message_key="archive_missing", details={"backup_id": backup_id})
        meta = copy.deepcopy(meta)
        meta["schema_version"] = BACKUP_SCHEMA_VERSION
        atomic_write_json(workdir / "meta.json", meta)
        os.replace(workdir, target)
        with self._lock:
            self._cache[backup_id] = copy.deepcopy(meta)

    def delete_backup(self, backup_id: str) -> None:
        folder = self.backups_dir / backup_id
        with self._lock:
            self._cache.pop(backup_id, None)
        if folder.exists():
            shutil.rmtree(folder)

    # -- icons -------------------------------------------------------------

    def icon_for_title(self, title_id: str) -> tuple[Path, str] | None:
        if not is_safe_component(title_id):
            return None
        for ext, mime in _MIME_BY_EXT.items():
            candidate = self.icons_dir / (title_id + ext)
            if candidate.is_file():
                return candidate, mime
        return None

    def save_icon(self, title_id: str, data: bytes, mime: str) -> str | None:
        """Store icon bytes atomically.  Returns the file extension used or None."""
        if not is_safe_component(title_id) or not data:
            return None
        mime = (mime or "").split(";")[0].strip().lower()
        ext = _EXT_BY_MIME.get(mime)
        if ext is None:
            if data[:8] == b"\x89PNG\r\n\x1a\n":
                ext = ".png"
            elif data[:2] == b"\xff\xd8":
                ext = ".jpg"
            elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
                ext = ".webp"
            else:
                ext = ".png"
        target = self.icons_dir / (title_id + ext)
        atomic_write_bytes(target, data)
        for other_ext in _MIME_BY_EXT:
            if other_ext != ext:
                other = self.icons_dir / (title_id + other_ext)
                if other.exists():
                    try:
                        other.unlink()
                    except OSError:
                        pass
        return ext

    def copy_icon_into(self, title_id: str, workdir: Path) -> str | None:
        found = self.icon_for_title(title_id)
        if not found:
            return None
        src, _mime = found
        ext = src.suffix.lower()
        name = "icon0" + (".jpg" if ext == ".jpeg" else ext)
        try:
            shutil.copyfile(src, workdir / name)
            return name
        except OSError:
            return None

    def icon_bytes(self, title_id: str) -> tuple[bytes, str] | None:
        found = self.icon_for_title(title_id)
        if not found:
            return None
        path, mime = found
        try:
            return path.read_bytes(), mime
        except OSError:
            return None

    # -- housekeeping ------------------------------------------------------

    def total_bytes(self) -> int:
        total = 0
        for meta in self.all():
            try:
                total += int(meta.get("size_bytes") or 0)
            except (TypeError, ValueError):
                pass
        return total

    def remove_workdir(self, workdir: str | os.PathLike[str]) -> None:
        remove_tree(workdir)
