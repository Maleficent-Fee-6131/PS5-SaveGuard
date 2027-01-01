"""Retention policy for backup versions.

Rules (also documented in CONFIG.md and BACKUP_FORMAT.md):

* Only backups with ``integrity_status == "verified"`` take part.  Unverified,
  corrupt or missing backups are never deleted automatically.
* The newest verified backup ("last working backup") is never deleted.
* The newest ``max_versions`` verified backups are always kept.
* Protected backups are never deleted automatically.
* With ``keep_weekly_backup`` the newest verified backup of every ISO calendar
  week (UTC) is kept, even when it is older than the newest ``max_versions``.
* With ``keep_monthly_backup`` the newest verified backup of every calendar
  month (UTC) is kept.
* Everything else that is verified, unprotected and older than the newest
  ``max_versions`` is selected for removal.

The function is pure: it only returns backup ids.  Deletion happens in the
backup engine after the new backup has been verified successfully.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .util import parse_iso


def _created(meta: dict[str, Any]) -> datetime:
    try:
        return parse_iso(str(meta.get("created_at")))
    except Exception:
        return datetime(1970, 1, 1, tzinfo=timezone.utc)


def iso_week(meta: dict[str, Any]) -> tuple[int, int]:
    d = _created(meta).date()
    iso = d.isocalendar()
    return int(iso[0]), int(iso[1])


def year_month(meta: dict[str, Any]) -> tuple[int, int]:
    d = _created(meta)
    return d.year, d.month


def select_removals(
    backups: list[dict[str, Any]],
    max_versions: int,
    keep_weekly: bool,
    keep_monthly: bool,
) -> list[str]:
    # Partial backups (failed intended destination, even with a fallback copy) never
    # consume retention slots and are never used to displace the last complete backup.
    verified = [
        b for b in backups
        if str(b.get("integrity_status")) == "verified" and b.get("backup_id") and not b.get("mirror_errors")
    ]
    if not verified:
        return []
    verified.sort(
        key=lambda b: (_created(b), str(b.get("backup_id"))),
        reverse=True,
    )
    keep: set[str] = {str(verified[0]["backup_id"])}  # never remove the newest working backup
    max_versions = max(1, int(max_versions))
    for b in verified[:max_versions]:
        keep.add(str(b["backup_id"]))

    newest_of_week: dict[tuple[int, int], str] = {}
    newest_of_month: dict[tuple[int, int], str] = {}
    for b in verified:  # newest first, so the first one seen represents the period
        bid = str(b["backup_id"])
        newest_of_week.setdefault(iso_week(b), bid)
        newest_of_month.setdefault(year_month(b), bid)

    removals: list[str] = []
    for b in verified:
        bid = str(b["backup_id"])
        if bid in keep:
            continue
        if bool(b.get("protected")):
            continue
        if keep_weekly and newest_of_week.get(iso_week(b)) == bid:
            continue
        if keep_monthly and newest_of_month.get(year_month(b)) == bid:
            continue
        removals.append(bid)
    # oldest first, so logs and deletion order read naturally
    removals.reverse()
    return removals


def label_removals(
    backups: list[dict[str, Any]],
    max_versions: int,
    keep_weekly: bool,
    keep_monthly: bool,
) -> dict[str, list[str]]:
    """Group removals by the reason that did not save them (for logging/tests)."""
    removals = select_removals(backups, max_versions, keep_weekly, keep_monthly)
    return {"removed": removals}
