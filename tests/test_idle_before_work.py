"""Tests for how watch_agents.py treats an idle status before a delegate's first work."""
from __future__ import annotations

import unittest
from unittest import mock

from tests.helpers import add_script_paths

add_script_paths()
import fleet_watch  # noqa: E402
import watch_agents  # noqa: E402


class TestIdleBeforeFirstWork(unittest.TestCase):
    def test_agent_events_ignores_idle_before_a_delegate_has_worked(self):
        def snapshot(status, turns, worked):
            return {"d1": {"present": True, "status": status, "turns": turns, "worked": worked, "asks": 0,
                           "report": None, "report_mtime": None, "stuck": False, "responded": None,
                           "compacted": None}}

        unstarted = snapshot(None, 0, False)
        idle = snapshot("idle", 0, False)
        working = snapshot("working", 0, True)
        idle_after_work = snapshot("idle", 0, True)
        self.assertEqual(list(watch_agents.agent_events(unstarted, idle)), [])
        self.assertEqual(list(watch_agents.agent_events(working, idle)), [])
        self.assertEqual(list(watch_agents.agent_events(working, idle_after_work)), ["settled d1 idle"])

    def test_snapshot_marks_a_delegate_worked_once_it_is_working_and_keeps_it(self):
        def agent(status, turn):
            return {"name": "d1", "address": "t1", "status": status, "turn": turn, "cwd": "/nowhere",
                    "inbox_asks": 0, "inbox_status": "", "session": "s1", "brief": None}

        clock = fleet_watch.MacClock(None)
        steps = [("idle", 0), (None, 0), ("working", 0), ("idle", 0)]
        seen, worked = {}, []
        with mock.patch.object(watch_agents, "transcript_marks", return_value=(None, None)):
            for status, turn in steps:
                snap = watch_agents.agent_snapshot(["d1"], [agent(status, turn)], seen, clock,
                                                   saved_inbox=lambda: {}, inbox_enabled=False)
                worked.append(snap["d1"]["worked"])
                seen = {**seen, **snap}
        self.assertEqual(worked, [False, False, True, True])

    def test_idle_without_work_prints_once_after_two_awake_minutes(self):
        def agent(status, turn):
            return {"name": "d1", "address": "t1", "status": status, "turn": turn, "cwd": "/nowhere",
                    "inbox_asks": 0, "inbox_status": "", "session": "s1", "brief": None}

        clock = mock.Mock()
        clock.read.return_value = 1000.0
        clock.awake_seconds_since.side_effect = lambda since: clock.now - since
        steps = [(1000.0, "idle"), (1001.0, "idle"), (1060.0, "idle"), (1121.0, "idle"), (1200.0, "idle")]
        seen, lines = {}, []
        with mock.patch.object(watch_agents, "transcript_marks", return_value=(None, None)):
            for now, status in steps:
                clock.now = now
                clock.read.return_value = now
                snap = watch_agents.agent_snapshot(["d1"], [agent(status, 0)], seen, clock,
                                                   saved_inbox=lambda: {}, inbox_enabled=False)
                lines.append(list(watch_agents.agent_events(seen, snap)))
                seen = {**seen, **snap}
        self.assertEqual(lines[:3], [[], [], []])
        self.assertEqual(lines[3], ["settled d1 idle"])
        self.assertEqual(lines[4], [])


if __name__ == "__main__":
    unittest.main()
