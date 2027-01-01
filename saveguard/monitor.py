"""Game session monitor: detects started/ended games and measures play time.

The monitor polls the console adapter for the currently running title and the
per-title play time the console recorded (``get_activity``).  A session starts
when the console reports a running title and ends when the console reports no
title (``exit``), a different title (``switch``) or when the connection to the
console was lost during the session (``crash``, heuristic, see KNOWN_ISSUES.md).

Play time of a session is ``max(wall clock while active, delta of the console's
own play-time counter)`` seconds.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from .util import to_iso, utc_now


class Monitor:
    def __init__(
        self,
        adapter: Any,
        get_config: Callable[[], dict[str, Any]],
        is_paused: Callable[[], bool],
        on_session_end: Callable[[dict[str, Any]], None],
        log: Any,
        *,
        interval: float = 2.0,
        crash_threshold: int = 2,
        clock: Callable[[], float] = time.time,
        mono: Callable[[], float] = time.monotonic,
    ) -> None:
        self.adapter = adapter
        self.get_config = get_config
        self.is_paused = is_paused
        self.on_session_end = on_session_end
        self.log = log
        self.interval = max(0.02, float(interval))
        self.crash_threshold = max(1, int(crash_threshold))
        self.clock = clock
        self.mono = mono
        self._lock = threading.RLock()
        self._current: dict[str, Any] | None = None
        self._poll_failures = 0
        self._last_poll_error: str | None = None
        self._last_activity: dict[str, Any] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="saveguard-monitor", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as exc:  # monitor must never die
                try:
                    self.log.error("monitor_tick_failed", f"Monitorfehler: {exc}")
                except Exception:
                    pass
            self._stop.wait(self.interval)

    # ------------------------------------------------------------------

    def current(self) -> dict[str, Any] | None:
        with self._lock:
            if self._current is None:
                return None
            elapsed = max(0.0, float(self.mono() - self._current["started_mono"]))
            return {
                "title_id": self._current["title_id"],
                "game_name": self._current["game_name"],
                "started_at": self._current["started_at"],
                "elapsed_seconds": int(elapsed),
                "console_lost": bool(self._current["console_lost"]),
            }

    def current_title(self) -> str | None:
        with self._lock:
            return self._current["title_id"] if self._current is not None else None

    def last_activity(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._last_activity) if self._last_activity is not None else None

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "poll_failures": self._poll_failures,
                "last_poll_error": self._last_poll_error,
                "current": self.current(),
            }

    # ------------------------------------------------------------------

    def _finish_locked(self, now: float, reason: str) -> dict[str, Any] | None:
        cur = self._current
        self._current = None
        if cur is None:
            return None
        wall = max(0.0, float(now - cur["started_wall"]))
        delta = max(0.0, float(cur["last_total_seconds"] - cur["base_total_seconds"]))
        seconds = int(round(max(wall, delta)))
        return {
            "title_id": cur["title_id"],
            "name": cur["game_name"],
            "started_at": cur["started_at"],
            "ended_at": to_iso(utc_now()),
            "session_seconds": seconds,
            "session_minutes": int((seconds + 30) // 60),
            "reason": reason,
            "console_lost": bool(cur["console_lost"]),
            "activity_total_seconds": int(cur["last_total_seconds"]),
        }

    @staticmethod
    def _absorb_final_total_locked(cur: dict[str, Any], entries: dict[str, dict[str, Any]]) -> None:
        """When a game ends, its entry in the same activity answer carries the final play-time counter."""
        entry = entries.get(cur["title_id"])
        if not entry:
            return
        try:
            final_total = int(entry.get("total_seconds") or 0)
        except (TypeError, ValueError):
            return
        if final_total > cur["last_total_seconds"]:
            cur["last_total_seconds"] = final_total

    def _start_locked(self, title_id: str, entry: dict[str, Any], now_wall: float, now_mono: float) -> None:
        try:
            base_total = int(entry.get("total_seconds") or 0)
        except (TypeError, ValueError):
            base_total = 0
        name = str(entry.get("name") or title_id)
        self._current = {
            "title_id": title_id,
            "game_name": name,
            "started_at": to_iso(utc_now()),
            "started_wall": now_wall,
            "started_mono": now_mono,
            "base_total_seconds": base_total,
            "last_total_seconds": base_total,
            "console_lost": False,
        }
        self.log.info("game_started", f"Game started: {name} ({title_id})", title_id=title_id, name=name)

    def tick(self) -> None:
        now_wall = float(self.clock())
        now_mono = float(self.mono())
        try:
            activity = self.adapter.get_activity()
        except Exception as exc:
            with self._lock:
                self._poll_failures += 1
                self._last_poll_error = str(exc)
                failures = self._poll_failures
                if self._current is not None and failures >= self.crash_threshold:
                    self._current["console_lost"] = True
            if failures == 1 or failures % 30 == 0:
                self.log.warning(
                    "activity_poll_failed",
                    f"Console status unavailable ({failures} failed attempts): {exc}",
                    failures=failures,
                )
            return

        with self._lock:
            had_failures = self._poll_failures > 0
            self._poll_failures = 0
            self._last_poll_error = None
            self._last_activity = activity
            if had_failures:
                self.log.info("activity_poll_recovered", "Console status available again")

        active = str(activity.get("current_title") or "").strip().upper() or None
        entries: dict[str, dict[str, Any]] = {}
        for item in activity.get("titles") or []:
            if isinstance(item, dict) and item.get("title_id"):
                entries[str(item["title_id"]).upper()] = item

        ended: dict[str, Any] | None = None
        with self._lock:
            cur = self._current
            if active:
                entry = entries.get(active, {})
                if cur is None:
                    self._start_locked(active, entry, now_wall, now_mono)
                elif cur["title_id"] != active:
                    reason = "crash" if cur["console_lost"] else "switch"
                    self._absorb_final_total_locked(cur, entries)
                    ended = self._finish_locked(now_wall, reason)
                    self._start_locked(active, entry, now_wall, now_mono)
                else:
                    try:
                        total = int(entry.get("total_seconds") or cur["last_total_seconds"])
                    except (TypeError, ValueError):
                        total = cur["last_total_seconds"]
                    cur["last_total_seconds"] = max(cur["last_total_seconds"], total) if not had_failures else total
                    if entry.get("name"):
                        cur["game_name"] = str(entry["name"])
                    if had_failures:
                        self.log.info("console_reconnected", "Console reconnected during play", title_id=active)
                        cur["console_lost"] = False
            else:
                if cur is not None:
                    reason = "crash" if cur["console_lost"] else "exit"
                    self._absorb_final_total_locked(cur, entries)
                    ended = self._finish_locked(now_wall, reason)

        if ended is not None:
            self.log.info(
                "game_ended",
                f"Game ended: {ended['name']} ({ended['title_id']}) after {ended['session_seconds']} s ({ended['reason']})",
                title_id=ended["title_id"], reason=ended["reason"],
                session_seconds=ended["session_seconds"], session_minutes=ended["session_minutes"],
            )
            try:
                self.on_session_end(ended)
            except Exception as exc:
                self.log.error("session_end_handler_failed", f"Could not handle end of game session: {exc}", title_id=ended["title_id"])
