#!/usr/bin/env python3
"""Validate the checked-in example files against the documented schema.

Usage (from the project root):
    python tools/verify_examples.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from saveguard.config import DEFAULT_CONFIG  # noqa: E402

REQUIRED_BACKUP_FIELDS = {
    "schema_version", "backup_id", "title_id", "game_name", "platform", "user_id",
    "game_version", "created_at", "session_minutes", "size_bytes", "destination",
    "backup_type", "protected", "compressed", "integrity_status", "checksum", "icon",
}
REQUIRED_GAME_FIELDS = {
    "title_id", "name", "platform", "origin", "installed", "image_backed", "system",
    "save_title_id", "excluded", "running", "icon_url", "icon_available", "has_save",
    "user_count", "save_size_bytes", "users", "last_backup_at", "backup_count",
    "total_play_seconds",
}
REQUIRED_DOCS = [
    "README.md", "BUILD.md", "API.md", "ARCHITECTURE.md", "CONFIG.md", "ERROR_CODES.md",
    "BACKUP_FORMAT.md", "GUI_INTEGRATION.md", "CHANGELOG.md", "KNOWN_ISSUES.md",
    "HANDOVER.md", "LIVE_TEST_REPORT.md", "config.example.json", "games.example.json",
    "backups.example.json", "status.example.json",
]


def load(name: str):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def main() -> int:
    errors: list[str] = []

    for name in REQUIRED_DOCS:
        if not (ROOT / name).is_file():
            errors.append(f"missing required file: {name}")

    if load("config.example.json") != DEFAULT_CONFIG:
        errors.append("config.example.json differs from DEFAULT_CONFIG")

    backups_doc = load("backups.example.json")
    if not isinstance(backups_doc.get("backups"), list) or len(backups_doc["backups"]) != 3:
        errors.append("backups.example.json should contain 3 backups")
    else:
        for item in backups_doc["backups"]:
            missing = REQUIRED_BACKUP_FIELDS - set(item)
            if missing:
                errors.append(f"backup {item.get('backup_id')} misses {sorted(missing)}")
            if not re.fullmatch(r"[0-9a-f]{64}", str(item.get("checksum") or "")):
                errors.append(f"backup {item.get('backup_id')} has no valid sha256 checksum")
            if item.get("backup_type") not in ("automatic", "manual", "pre_restore"):
                errors.append(f"backup {item.get('backup_id')} has invalid backup_type")
            if item.get("integrity_status") not in ("verified", "unverified", "corrupt", "missing"):
                errors.append(f"backup {item.get('backup_id')} has invalid integrity_status")
            if item.get("destination") not in ("m2", "usb", "internal", "local"):
                errors.append(f"backup {item.get('backup_id')} has invalid destination")
        types = {b["backup_type"] for b in backups_doc["backups"]}
        if types != {"automatic", "manual", "pre_restore"}:
            errors.append(f"backups.example.json should show all three backup types, got {types}")

    games_doc = load("games.example.json")
    if not isinstance(games_doc.get("games"), list) or len(games_doc["games"]) != 3:
        errors.append("games.example.json should contain 3 games (excerpt)")
    else:
        for game in games_doc["games"]:
            missing = REQUIRED_GAME_FIELDS - set(game)
            if missing:
                errors.append(f"game {game.get('title_id')} misses {sorted(missing)}")
            if not isinstance(game.get("users"), list):
                errors.append(f"game {game.get('title_id')} users is not a list")

    status_doc = load("status.example.json")
    for key in ("service", "config", "console", "automation", "active_operation", "last_operation", "backups"):
        if key not in status_doc:
            errors.append(f"status.example.json misses {key}")
    if status_doc.get("backups", {}).get("counts", {}).get("total") != 17:
        errors.append("status.example.json should show 17 demo backups")

    if errors:
        print("Example validation FAILED:")
        for err in errors:
            print(" -", err)
        return 1
    print(f"Example files OK: config, games (3 of 10), backups (3 of 17), status, {len(REQUIRED_DOCS)} required files present.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
