"""Tests for slot_queue.py: the line of coordinators waiting for a global slot, and its watcher line."""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import time
import unittest

from tests.helpers import COORD_SCRIPTS, Sandbox, add_script_paths, make_terminal

add_script_paths()
import slot_queue  # noqa: E402

NOTES = "# {0}\n\n## Boundary\nOwns.\n\n## Standing yes\n\n## Open\n\n## Done\n"


def at(seconds_ago: float) -> str:
    return dt.datetime.fromtimestamp(time.time() - seconds_ago, dt.timezone.utc).isoformat(timespec="seconds")


def entry(domain: str, decision: str, when: float, **extra) -> dict:
    return dict(coordinator=f"coordinator-{domain}", decision=decision, at=when, **extra)


class TestWaiting(unittest.TestCase):
    def test_the_line_goes_by_first_refusal_and_a_later_refusal_keeps_the_place(self):
        waits = slot_queue.waiting([
            entry("beta", "refused: global_cap", 100),
            entry("gamma", "refused: global_cap", 110),
            entry("beta", "refused: queue", 120),
            entry("delta", "refused: cap", 130),
        ], 200)
        self.assertEqual(sorted(waits), ["beta", "gamma"])
        self.assertEqual(waits["beta"]["place"], 100)

    def test_a_wait_ends_at_an_allowed_start_or_leave_and_a_failed_send_restores_it(self):
        waits = slot_queue.waiting([
            entry("beta", "refused: global_cap", 100),
            entry("gamma", "refused: global_cap", 110),
            entry("delta", "refused: global_cap", 115),
            entry("beta", "allowed", 120, adds=False),
            entry("gamma", "allowed", 130, adds=True),
            entry("delta", "allowed", 140, adds=True),
            entry("delta", "sent", 141, sent=False),
        ], 200)
        self.assertEqual(sorted(waits), ["beta", "delta"])
        self.assertEqual(waits["delta"]["place"], 115)
        left = slot_queue.waiting([entry("beta", "refused: global_cap", 100), entry("beta", "left", 150)], 200)
        self.assertEqual(left, {})

    def test_an_unused_turn_moves_to_the_back_and_two_in_a_row_end_the_wait(self):
        first_turn = [entry("beta", "refused: global_cap", 100), entry("beta", "turn", 200)]
        moved = slot_queue.waiting(first_turn, 200 + slot_queue.TURN_SECONDS)
        self.assertEqual(moved["beta"], dict(place=200 + slot_queue.TURN_SECONDS, turn=None, unused=1))
        second_turn = first_turn + [entry("beta", "turn", 600)]
        self.assertEqual(slot_queue.waiting(second_turn, 600 + slot_queue.TURN_SECONDS), {})
        used_between = first_turn + [entry("beta", "refused: global_cap", 560), entry("beta", "turn", 600)]
        kept = slot_queue.waiting(used_between, 600 + slot_queue.TURN_SECONDS)
        self.assertEqual(kept["beta"]["unused"], 1)


class TestLineInCapCheck(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox({"max_global_working_delegates": 2})
        for domain in ("alpha", "beta", "gamma"):
            self.sb.write_backlog(domain, NOTES.format(domain))
        self.log = self.sb.state_dir / "cap-checks.jsonl"
        self.terminals = self.sb.root / "terms.json"

    def tearDown(self):
        self.sb.cleanup()

    def set_terminals(self, *terms):
        self.terminals.write_text(json.dumps(list(terms)))

    def write_log(self, *entries):
        with self.log.open("a") as log:
            for item in entries:
                log.write(json.dumps(item) + "\n")

    def decisions(self):
        return [(e["coordinator"], e["decision"]) for e in map(json.loads, self.log.read_text().splitlines())]

    def code(self, script, *args):
        return ("import sys, slot_queue\n"
                "slot_queue.watcher_can_wake = lambda domain: True\n"
                f"import {script}\n"
                f"sys.argv = [{script!r}, *{list(args)!r}, '--terminals', {str(self.terminals)!r}]\n"
                f"sys.exit({script}.main())")

    def cap(self, *args):
        return self.sb.run_python(self.code("delegate_cap", *args))

    def test_the_coordinator_ahead_in_line_takes_the_free_slot(self):
        self.set_terminals(make_terminal("t2", "a1", "alpha", "working"), make_terminal("t3", "a2", "alpha", "done"))
        self.write_log(dict(coordinator="coordinator-beta", decision="refused: global_cap", at=at(60)),
                       dict(coordinator="coordinator-gamma", decision="refused: global_cap", at=at(30)))
        behind = self.cap("--domain", "gamma", "--starting", "g1")
        self.assertEqual(behind.returncode, 1, behind.stdout + behind.stderr)
        self.assertIn("1 of 2 working globally (0 of 3 in gamma), and 1 coordinator ahead of you in line", behind.stdout)
        self.assertIn('do not run this check again before then', behind.stdout)
        ahead = self.cap("--domain", "beta", "--starting", "b1")
        self.assertEqual(ahead.returncode, 0, ahead.stdout + ahead.stderr)
        self.assertIn("If another step is queued in Open, run the check for it now.", ahead.stdout)
        self.assertEqual(self.decisions()[-2:], [("coordinator-gamma", "refused: queue"), ("coordinator-beta", "allowed")])

    def test_the_meta_coordinators_order_puts_a_later_waiter_first(self):
        self.set_terminals(make_terminal("t2", "a1", "alpha", "working"))
        self.write_log(dict(coordinator="coordinator-beta", decision="refused: global_cap", at=at(60)),
                       dict(coordinator="coordinator-gamma", decision="refused: global_cap", at=at(30)))
        ordered = self.sb.run_python(self.code("slot_queue", "--order", "gamma"))
        self.assertEqual(ordered.returncode, 0, ordered.stdout + ordered.stderr)
        self.assertEqual(self.cap("--domain", "beta", "--starting", "b1").returncode, 1)
        self.assertEqual(self.cap("--domain", "gamma", "--starting", "g1").returncode, 0)
        unknown = self.sb.run_python(self.code("slot_queue", "--order", "nowhere"))
        self.assertEqual(unknown.returncode, 2)
        self.assertIn("no notes for nowhere", unknown.stderr)

    def test_a_question_holds_no_slot_and_an_allowed_start_holds_one(self):
        self.set_terminals(make_terminal("t2", "a1", "alpha", "working"))
        question = self.cap("--domain", "beta")
        self.assertEqual(question.returncode, 0, question.stdout + question.stderr)
        self.assertNotIn("run the check for it now", question.stdout)
        self.assertEqual(self.cap("--domain", "gamma", "--starting", "g1").returncode, 0)
        held = self.cap("--domain", "beta", "--starting", "b1")
        self.assertEqual(held.returncode, 1)
        self.assertIn("2 of 2 working globally (0 of 3 in beta)", held.stdout)
        self.assertEqual([d for _, d in self.decisions()], ["asked", "allowed", "refused: global_cap"])

    def test_a_delegate_that_settled_moments_ago_keeps_its_slot_for_its_coordinator(self):
        settled = make_terminal("t3", "a2", "alpha", "idle")
        settled["status_ms"] = int(time.time() * 1000)
        self.set_terminals(make_terminal("t2", "a1", "alpha", "working"), settled)
        self.assertEqual(self.cap("--domain", "beta", "--starting", "b1").returncode, 1)
        answer = self.cap("--domain", "alpha", "--to", "a2")
        self.assertEqual(answer.returncode, 0, answer.stdout + answer.stderr)
        self.assertIn("a2 settled moments ago and keeps its slot for you", answer.stdout)

    def test_two_checks_at_once_for_one_slot_allow_one(self):
        self.set_terminals(make_terminal("t2", "a1", "alpha", "working"))
        runs = [subprocess.Popen([sys.executable, "-c", "import sys; sys.path.insert(0, %r)\n%s"
                                  % (str(COORD_SCRIPTS), self.code("delegate_cap", "--domain", d, "--starting", f"{d}1"))],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.sb.env(), cwd=str(self.sb.root))
                for d in ("beta", "gamma")]
        for run in runs:
            run.communicate(timeout=30)
        codes = sorted(run.returncode for run in runs)
        self.assertEqual(codes, [0, 1])

    def test_the_watcher_gives_one_turn_once_the_slot_stays_free(self):
        self.set_terminals(make_terminal("t2", "a1", "alpha", "working"))
        self.write_log(dict(coordinator="coordinator-beta", decision="refused: global_cap", at=at(60)))
        polled = self.sb.run_python(
            "import json, time, fleet, slot_queue\n"
            f"agents = fleet.Fleet({str(self.terminals)!r}).agents\n"
            "watch, now = slot_queue.SlotWatch('beta'), time.time()\n"
            "lines = [watch.poll(agents, now), watch.poll(agents, now + 11), watch.poll(agents, now + 12)]\n"
            "print(json.dumps(lines))")
        self.assertEqual(polled.returncode, 0, polled.stdout + polled.stderr)
        first, second, third = json.loads(polled.stdout)
        self.assertEqual(first, [])
        self.assertEqual(len(second), 1)
        self.assertTrue(second[0].startswith("slot free · 1 of 2 delegates working globally · your turn until "))
        self.assertEqual(third, [])
        self.assertEqual(self.decisions()[-1], ("coordinator-beta", "turn"))


if __name__ == "__main__":
    unittest.main()
