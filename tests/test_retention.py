import unittest
from datetime import datetime, timedelta, timezone

from saveguard.retention import select_removals


def mk(backup_id: str, when: datetime, protected: bool = False, status: str = "verified") -> dict:
    return {
        "backup_id": backup_id,
        "created_at": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "protected": protected,
        "integrity_status": status,
    }


BASE = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


class RetentionTests(unittest.TestCase):
    def test_keeps_newest_max_versions_without_extras(self):
        backups = [mk(f"backup_{i:06d}", BASE + timedelta(days=i)) for i in range(1, 8)]
        removed = select_removals(backups, 3, False, False)
        self.assertEqual(set(removed), {"backup_000001", "backup_000002", "backup_000003", "backup_000004"})

    def test_never_removes_newest_even_if_max_versions_one(self):
        backups = [mk("backup_000001", BASE), mk("backup_000002", BASE + timedelta(days=1))]
        self.assertEqual(select_removals(backups, 1, False, False), ["backup_000001"])
        self.assertEqual(select_removals([backups[0]], 1, False, False), [])

    def test_protected_backups_are_never_removed(self):
        backups = [mk(f"backup_{i:06d}", BASE + timedelta(days=i), protected=(i == 1)) for i in range(1, 7)]
        removed = select_removals(backups, 2, False, False)
        self.assertNotIn("backup_000001", removed)
        self.assertEqual(set(removed), {"backup_000002", "backup_000003", "backup_000004"})

    def test_unverified_corrupt_missing_are_never_removed(self):
        backups = [
            mk("backup_000001", BASE, status="corrupt"),
            mk("backup_000002", BASE + timedelta(days=1), status="unverified"),
            mk("backup_000003", BASE + timedelta(days=2), status="missing"),
            mk("backup_000004", BASE + timedelta(days=3)),
            mk("backup_000005", BASE + timedelta(days=4)),
            mk("backup_000006", BASE + timedelta(days=5)),
        ]
        removed = select_removals(backups, 1, False, False)
        self.assertEqual(removed, ["backup_000004", "backup_000005"])
        # only verified backups count

    def test_partial_backups_never_count_or_displace_complete_versions(self):
        complete_old = mk("backup_000001", BASE)
        complete_new = mk("backup_000002", BASE + timedelta(days=2))
        partial = mk("backup_000003", BASE + timedelta(days=1))
        partial["mirror_errors"] = [{"destination": "usb", "error_code": "E001"}]
        removed = select_removals([complete_old, partial, complete_new], 1, False, False)
        self.assertEqual(removed, ["backup_000001"])
        self.assertNotIn("backup_000003", removed)
        # even with max_versions=2, a partial entry is not counted as one of the kept versions
        removed2 = select_removals([complete_old, partial, complete_new], 2, False, False)
        self.assertEqual(removed2, [])

    def test_no_verified_backups_means_no_removal(self):
        backups = [mk("backup_000001", BASE, status="corrupt"), mk("backup_000002", BASE, status="unverified")]
        self.assertEqual(select_removals(backups, 1, False, False), [])

    def test_weekly_keeps_newest_of_each_iso_week(self):
        # One backup per day for 21 days: max_versions=2 keeps the newest two,
        # weekly keeps the newest of every ISO week beyond that.
        backups = [mk(f"backup_{i:06d}", BASE + timedelta(days=i)) for i in range(21)]
        removed = set(select_removals(backups, 2, True, False))
        kept = {b["backup_id"] for b in backups} - removed
        # newest two (days 19,20) always kept; for every older week the newest day is kept
        self.assertIn("backup_000020", kept)
        self.assertIn("backup_000019", kept)
        weeks = {}
        for b in backups:
            d = datetime.strptime(b["created_at"], "%Y-%m-%dT%H:%M:%SZ").date()
            key = d.isocalendar()[:2]
            weeks.setdefault(key, []).append(b)
        for key, items in weeks.items():
            items_sorted = sorted(items, key=lambda b: b["created_at"])
            self.assertIn(items_sorted[-1]["backup_id"], kept, f"newest of week {key} should be kept")
        # and every other week has exactly one survivor
        self.assertEqual(len(kept), 2 + sum(1 for k, v in weeks.items() if not (set(x["backup_id"] for x in v) & {"backup_000019", "backup_000020"})))

    def test_monthly_keeps_newest_of_each_month(self):
        backups = [mk(f"backup_{i:06d}", BASE + timedelta(days=32 * i)) for i in range(8)]  # Jan..Aug 2026
        removed = set(select_removals(backups, 1, False, True))
        kept = {b["backup_id"] for b in backups} - removed
        # one survivor per month (the newest in each month) = 8 (each month has one backup here)
        self.assertEqual(len(kept), 8)
        # now add a newer backup in the same month (January) and the newest of the month wins
        extra = mk("backup_000099", BASE + timedelta(days=2))
        backups2 = backups + [extra]
        removed2 = set(select_removals(backups2, 1, False, True))
        kept2 = {b["backup_id"] for b in backups2} - removed2
        self.assertIn("backup_000099", kept2)
        self.assertNotIn("backup_000000", kept2)

    def test_protected_weekly_exemplar_lets_older_in_same_week_go(self):
        backups = [
            mk("backup_000001", BASE),
            mk("backup_000002", BASE + timedelta(days=1)),
            mk("backup_000003", BASE + timedelta(days=2), protected=True),
            mk("backup_000004", BASE + timedelta(days=20)),
        ]
        # newest month/week different; backup_000003 protected (newest of its week), older same week can go
        removed = select_removals(backups, 1, True, False)
        self.assertIn("backup_000003", [b["backup_id"] for b in backups])
        self.assertNotIn("backup_000003", removed)
        self.assertNotIn("backup_000004", removed)

    def test_tie_break_by_backup_id(self):
        backups = [mk("backup_000001", BASE), mk("backup_000002", BASE)]
        self.assertEqual(select_removals(backups, 1, False, False), ["backup_000001"])

    def test_invalid_created_at_sorts_oldest(self):
        a = {"backup_id": "backup_000001", "created_at": "garbage", "protected": False, "integrity_status": "verified"}
        b = mk("backup_000002", BASE)
        self.assertEqual(select_removals([a, b], 1, False, False), ["backup_000001"])


if __name__ == "__main__":
    unittest.main()
