"""
A --domain watcher's part in the line for global delegate slots: give its
coordinator a turn when a slot is free for it. slot_queue.py describes the line.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fleet  # noqa: E402
import slot_queue  # noqa: E402


class SlotWatch:
    """A --domain watcher's part: give its coordinator a turn, and return the line that says so."""

    def __init__(self, domain: str):
        self.domain = domain
        self.log_seen = None
        self.entries: list[dict] = []
        self.free_since = None

    def poll(self, agents: list[dict], now: float | None = None) -> list[str]:
        now = time.time() if now is None else now
        try:
            stat = slot_queue.LOG.stat()
            seen = (stat.st_size, stat.st_mtime)
            if seen != self.log_seen:
                self.log_seen = seen
                self.entries = slot_queue.read_entries(now)
            if self.domain not in slot_queue.waiting(self.entries, now):
                self.free_since = None
                return []
            slots = slot_queue.Slots(fleet.Fleet(agents=agents), self.entries, now, awake={self.domain})
        except Exception:
            return []
        if not slots.turn_due(self.domain):
            self.free_since = None
            return []
        if self.free_since is None:
            self.free_since = now
        if now - self.free_since < slot_queue.SLOT_FREE_SECONDS:
            return []
        try:
            with slot_queue.log_lock():
                slots = slot_queue.Slots(fleet.Fleet(agents=agents), slot_queue.read_entries(now), now, awake={self.domain})
                due = slots.turn_due(self.domain)
                if due:
                    slot_queue.record(dict(coordinator=slot_queue.COORDINATOR_PREFIX + self.domain, decision="turn",
                                           global_working=slots.occupied))
        except Exception:
            return []
        self.free_since = None
        if not due:
            return []
        until = time.strftime("%H:%M", time.localtime(now + slot_queue.TURN_SECONDS))
        return [f"slot free · {slots.occupied} of {slots.limit} delegates working globally · your turn until {until}: "
                "run the step you queued in Open through delegate_cap.py"]
