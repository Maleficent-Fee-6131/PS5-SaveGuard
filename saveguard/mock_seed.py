"""Demo data for the mock backend.

Creates 17 backups across several games, profiles, destinations and dates,
including protected, pre_restore, local-only and one corrupted backup, plus
cached icons for all ten mock games.  Only runs when the repository is empty.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
import zlib
from datetime import datetime, timedelta, timezone
from typing import Any

from .adapters.mock import MockAdapter, make_icon_png
from .store import BackupStore
from .util import to_iso, utc_now

# (title_id, user_key, age, destination, backup_type, session_minutes, protected, corrupt, note)
_SEED_ROWS: list[tuple[str, str, timedelta, str, str, int, bool, bool, str | None]] = [
    ("PPSA91001", "user_00000001", timedelta(days=75), "m2", "automatic", 47, True, False, None),
    ("CUSA91010", "user_00000001", timedelta(days=52), "usb", "automatic", 22, False, False, None),
    ("PPSA91004", "user_00000001", timedelta(days=44), "m2", "automatic", 63, False, False, None),
    ("PPSA91002", "user_00000001", timedelta(days=38), "m2", "manual", 0, False, False, "Manual backup before patch 1.12"),
    ("PPSA91005", "user_00000001", timedelta(days=30), "m2", "automatic", 80, False, False, None),
    ("PPSA91001", "user_00000001", timedelta(days=21), "m2", "automatic", 33, False, False, None),
    ("PPSA91008", "user_00000001", timedelta(days=12), "m2", "automatic", 120, False, False, None),
    ("PPSA91002", "user_00000002", timedelta(days=10), "usb", "automatic", 12, False, False, None),
    ("PPSA91005", "user_00000001", timedelta(days=9), "m2", "automatic", 25, False, False, None),
    ("CUSA91007", "user_00000001", timedelta(days=6), "usb", "automatic", 15, False, False, None),
    ("PPSA91004", "user_00000001", timedelta(days=4), "m2", "pre_restore", 0, False, False, "Backup made before a previous restore"),
    ("PPSA91011", "user_00000001", timedelta(days=3), "m2", "automatic", 58, False, False, None),
    ("PPSA91002", "user_00000001", timedelta(days=1, hours=6), "m2", "automatic", 9, False, False, None),
    ("PPSA91001", "user_00000001", timedelta(days=1, hours=2), "local", "automatic", 41, False, False, None),
    ("PPSA91005", "user_00000002", timedelta(hours=14), "m2", "automatic", 17, False, False, None),
    ("PPSA91004", "user_00000001", timedelta(hours=5), "m2", "manual", 0, False, False, None),
    # Newest backup of this group is deliberately damaged (tampered payload).
    ("PPSA91005", "user_00000001", timedelta(hours=2), "m2", "automatic", 14, False, True, None),
]

_TRIGGER_BY_TYPE = {"automatic": "game_exit", "manual": "manual", "pre_restore": "pre_restore"}


def _payload_bytes(app: dict[str, Any], user_key: str, mtime: int) -> bytes:
    seed = hashlib.sha256(f"{app['title_id']}|{user_key}|{mtime}".encode()).digest()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("savedata.bin", seed * 1024)
        zf.writestr(
            "mock_save.json",
            json.dumps(
                {"mock": True, "title_id": app["save_title_id"], "user_id": user_key, "mtime": mtime},
                ensure_ascii=False, indent=2,
            ),
        )
    return buf.getvalue()


def seed_mock_data(
    adapter: MockAdapter,
    store: BackupStore,
    state: Any,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Populate an empty mock repository.  Returns a summary."""
    if store.count() > 0:
        return {"seeded": 0, "skipped": True}
    now = (now or utc_now()).astimezone(timezone.utc)
    apps = {a["title_id"]: a for a in adapter.list_apps()}
    saves = adapter.list_saves()
    first_hex = "00000001"  # mock user 1 for PS5Upload-like backup naming (informational)

    # Cache an icon for every mock game so /v1/icons works right away.
    for title_id in apps:
        icon = adapter.fetch_icon(title_id)
        if icon:
            store.save_icon(title_id, icon[0], icon[1])

    created_ids: list[str] = []
    for index, (title_id, user_key, age, dest, btype, session_min, protected, corrupt, note) in enumerate(_SEED_ROWS, start=1):
        app = apps[title_id]
        save_title = app["save_title_id"]
        user_save = next((s for s in saves if s["title_id"] == save_title and s["user_key"] == user_key), None)
        mtime = int(user_save["mtime"]) if user_save else int(now.timestamp())
        created = now - age
        payload = _payload_bytes(app, user_key, mtime)
        checksum = hashlib.sha256(payload).hexdigest()
        crc = format(zlib.crc32(payload) & 0xFFFFFFFF, "08x")
        if corrupt:
            # Flip some bytes inside the compressed data.  The archive becomes
            # unreadable / fails its CRC while the metadata keeps the checksum
            # of the original payload.
            mutated = bytearray(payload)
            for pos in range(40, min(len(mutated), 90)):
                mutated[pos] ^= 0xA5
            payload = bytes(mutated)
            crc = format(zlib.crc32(payload) & 0xFFFFFFFF, "08x")
        with zipfile.ZipFile(io.BytesIO(payload), "r") as zf:
            infos = zf.infolist()
            uncompressed = sum(i.file_size for i in infos)
            entries = len(infos)

        backup_id = f"backup_{index:06d}"
        mirror: dict[str, Any] | None = None
        if dest in ("m2", "usb", "internal"):
            mount = {"m2": "/mnt/ext1", "usb": "/mnt/usb0", "internal": "/data"}[dest]
            folder = f"{mount}/PS5SaveGuard/{title_id}/{user_key}"
            mirror = {
                "destination": dest,
                "mount": mount,
                "path": f"{folder}/{backup_id}.zip",
                "metadata_path": f"{folder}/{backup_id}.json",
                "crc32": crc,
                "verified": not corrupt,
            }

        meta: dict[str, Any] = {
            "schema_version": 1,
            "backup_id": backup_id,
            "title_id": title_id,
            "save_title_id": save_title,
            "game_name": app["name"],
            "platform": app["platform"],
            "user_id": user_key,
            "game_version": app.get("game_version") or "unknown",
            "created_at": to_iso(created),
            "session_minutes": session_min,
            "size_bytes": len(payload),
            "destination": dest,
            "backup_type": btype,
            "protected": protected,
            "compressed": True,
            "integrity_status": "corrupt" if corrupt else "verified",
            "checksum": checksum,
            "icon": "icon0.png",
            "size_uncompressed_bytes": uncompressed,
            "archive_entries": entries,
            "source_fingerprint": f"seed_stale:{index}",
            "trigger": _TRIGGER_BY_TYPE.get(btype, "manual"),
            "note": note,
            "mirror": mirror,
            "last_verified_at": None if corrupt else to_iso(created),
            "restored_at": None,
            "restored_count": 0,
            "created_by": "PS5 SaveGuard mock seed",
        }

        workdir = store.new_workdir("seed_")
        (workdir / "payload.zip").write_bytes(payload)
        (workdir / "icon0.png").write_bytes(make_icon_png(title_id + "|" + app["name"]))
        store.commit_workdir(workdir, meta)

        if mirror is not None:
            adapter.mock_put_file(mirror["path"], payload)
            adapter.mock_put_file(mirror["metadata_path"], json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8"))
        created_ids.append(backup_id)

    state.sync_backup_seq(len(created_ids) + 1)
    return {
        "seeded": len(created_ids),
        "skipped": False,
        "backup_ids": created_ids,
        "next_backup_seq": len(created_ids) + 1,
        "first_user_hex": first_hex,
    }
