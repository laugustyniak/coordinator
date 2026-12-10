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


class SlotSandbox(unittest.TestCase):
    global_limit = 2

    def setUp(self):
        self.sb = Sandbox({"max_global_working_delegates": self.global_limit})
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


class TestLineInCapCheck(SlotSandbox):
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
            "import json, time, fleet, slot_queue, slot_watch\n"
            f"agents = fleet.Fleet({str(self.terminals)!r}).agents\n"
            "watch, now = slot_watch.SlotWatch('beta'), time.time()\n"
            "lines = [watch.poll(agents, now), watch.poll(agents, now + 11), watch.poll(agents, now + 12)]\n"
            "print(json.dumps(lines))")
        self.assertEqual(polled.returncode, 0, polled.stdout + polled.stderr)
        first, second, third = json.loads(polled.stdout)
        self.assertEqual(first, [])
        self.assertEqual(len(second), 1)
        self.assertTrue(second[0].startswith("slot free · 1 of 2 delegates working globally · your turn until "))
        self.assertEqual(third, [])
        self.assertEqual(self.decisions()[-1], ("coordinator-beta", "turn"))

    def test_the_watcher_gives_no_turn_when_a_cap_check_takes_the_slot_while_it_decides(self):
        self.set_terminals(make_terminal("t2", "a1", "alpha", "working"))
        self.write_log(dict(coordinator="coordinator-beta", decision="refused: global_cap", at=at(60)))
        taken = dict(coordinator="coordinator-gamma", decision="allowed", delegate="g1", adds=True, at=at(0))
        polled = self.sb.run_python(
            "import fcntl, json, time, fleet, slot_queue, slot_watch\n"
            f"agents = fleet.Fleet({str(self.terminals)!r}).agents\n"
            "built, decide = [], slot_queue.Slots\n"
            "def lock_is_held():\n"
            "    with open(f'{slot_queue.LOG}.lock', 'a') as lock:\n"
            "        try:\n"
            "            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
            "        except BlockingIOError:\n"
            "            return True\n"
            "        fcntl.flock(lock, fcntl.LOCK_UN)\n"
            "        return False\n"
            "def deciding(*args, **kwargs):\n"
            "    built.append(lock_is_held())\n"
            "    if len(built) == 2:\n"
            f"        open({str(self.log)!r}, 'a').write({json.dumps(taken)!r} + '\\n')\n"
            "    return decide(*args, **kwargs)\n"
            "slot_queue.Slots = deciding\n"
            "watch, now = slot_watch.SlotWatch('beta'), time.time()\n"
            "lines = [watch.poll(agents, now), watch.poll(agents, now + 11)]\n"
            "print(json.dumps(dict(lines=lines, locked=built, free_since=watch.free_since)))")
        self.assertEqual(polled.returncode, 0, polled.stdout + polled.stderr)
        self.assertEqual(json.loads(polled.stdout), dict(lines=[[], []], locked=[False, False, True], free_since=None))
        self.assertNotIn(("coordinator-beta", "turn"), self.decisions())


def named(address: str, name: str, domain: str, status: str, settled_ago: float | None = None) -> dict:
    terminal = make_terminal(address, name, domain, status)
    if settled_ago is not None:
        terminal["status_ms"] = int((time.time() - settled_ago) * 1000)
    return terminal


def without_domain(address: str, name: str, session: str) -> dict:
    terminal = make_terminal(address, name, "unused", "working")
    del terminal["labels"]["fleet.domain"]
    terminal["labels"]["inbox.session"] = session
    return terminal


class TestSlotHolders(SlotSandbox):
    global_limit = 10

    def view(self, *args):
        result = self.sb.run_python(self.code("slot_queue", *args))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.splitlines()

    def test_the_view_names_who_works_and_why_each_slot_is_held(self):
        self.sb.write_backlog("alpha", NOTES.format("alpha").replace("## Open\n", "## Open\n- shared work, session shared01\n"))
        self.sb.write_backlog("beta", NOTES.format("beta").replace("## Open\n", "## Open\n- shared work, session shared01\n"))
        self.set_terminals(
            *[named(f"t{n}", f"a{n}", "alpha", "working") for n in range(1, 5)],
            named("t5", "b1", "beta", "working"),
            named("t6", "g1", "gamma", "idle", settled_ago=90),
            without_domain("t7", "shared", "shared01"),
            without_domain("t8", "stray", "stray001"),
        )
        self.write_log(dict(coordinator="coordinator-beta", decision="allowed", delegate="b2", adds=True, at=at(40)))
        lines = self.view()
        self.assertEqual(lines[0], "6 of 10 delegates working globally, 2 slots held · 2 free")
        self.assertEqual(lines[1], "working   alpha 4 (a1, a2, a3 +1), beta 1 (b1), unattributed 1 (shared)")
        self.assertRegex(lines[2], r"^held      beta 1 \(b2, start allowed \d+ s ago\), gamma 1 \(g1, settled \d+ s ago\)$")
        self.assertEqual(lines[-2], "no coordinator waits")
        self.assertEqual(lines[-1], "not counted  1 working without a fleet.domain label or a notes entry (stray)")

    def test_a_single_held_slot_reads_in_the_singular(self):
        self.set_terminals(named("t2", "a1", "alpha", "working"))
        self.write_log(dict(coordinator="coordinator-alpha", decision="allowed", delegate="a2", to="a2", adds=True, at=at(5)))
        lines = self.view()
        self.assertEqual(lines[0], "1 of 10 delegates working globally, 1 slot held · 8 free")
        self.assertRegex(lines[2], r"^held      alpha 1 \(a2, send allowed \d+ s ago\)$")

    def summaries(self, patch_watchers: bool = True) -> dict:
        code = ("import json, time, fleet, slot_queue\n"
                + ("slot_queue.watcher_can_wake = lambda domain: True\n" if patch_watchers else "")
                + f"herd, now = fleet.Fleet({str(self.terminals)!r}), time.time()\n"
                "slots = slot_queue.Slots(herd, slot_queue.read_entries(now), now)\n"
                "print(json.dumps({d: slot_queue.summary(slots, d) for d in ('alpha', 'beta', 'gamma')}))")
        result = self.sb.run_python(code)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_the_summary_tells_each_domain_where_it_stands(self):
        self.set_terminals(*[named(f"t{n}", f"a{n}", "alpha", "working") for n in range(1, 10)], named("t10", "b1", "beta", "working"))
        self.write_log(
            dict(coordinator="coordinator-alpha", decision="refused: global_cap", at=at(120)),
            dict(coordinator="coordinator-alpha", decision="turn", at=at(30)),
            dict(coordinator="coordinator-beta", decision="refused: global_cap", at=at(90)),
        )
        said = self.summaries()
        self.assertTrue(said["alpha"].startswith("Global slots: 10 of 10 working, 0 held, 0 free. Working: alpha 9, beta 1. "), said["alpha"])
        self.assertRegex(said["alpha"], r"You hold a turn until \d\d:\d\d: run the queued step now\.$")
        self.assertTrue(said["beta"].endswith("You wait 1st. Your watcher prints slot free. Do not run the check again."), said["beta"])
        self.assertTrue(said["gamma"].endswith("No free slot. A start now is refused and puts you in line."), said["gamma"])

    def test_the_summary_names_a_second_place_a_skipped_wait_and_says_nothing_when_a_slot_is_free(self):
        self.set_terminals(named("t2", "a1", "alpha", "working"))
        self.write_log(
            dict(coordinator="coordinator-beta", decision="refused: global_cap", at=at(90)),
            dict(coordinator="coordinator-gamma", decision="refused: global_cap", at=at(60)),
        )
        said = self.summaries()
        self.assertTrue(said["gamma"].endswith("You wait 2nd. Your watcher prints slot free. Do not run the check again."), said["gamma"])
        self.assertEqual(said["alpha"], "Global slots: 1 of 10 working, 0 held, 9 free. Working: alpha 1.")
        skipped = self.summaries(patch_watchers=False)
        self.assertTrue(skipped["beta"].endswith("You wait, skipped: no watcher can wake it."), skipped["beta"])

    def test_fleet_status_prints_the_slots_line_under_its_heading_and_survives_a_failure_reading_them(self):
        cfg = json.loads(self.sb.config_path.read_text())
        cfg["domains"] = {"alpha": {"github": "off", "inbox": "off"}}
        self.sb.config_path.write_text(json.dumps(cfg))
        self.set_terminals(named("t1", "alpha-coord", "alpha", "working"), named("t2", "a1", "alpha", "working"))
        status = self.sb.run_script(COORD_SCRIPTS / "fleet_status.py", "alpha", "--terminals", str(self.terminals))
        self.assertEqual(status.returncode, 0, status.stdout + status.stderr)
        lines = status.stdout.splitlines()
        self.assertTrue(lines[0].startswith("alpha status, "), lines[0])
        self.assertEqual(lines[1], "Global slots: 2 of 10 working, 0 held, 8 free. Working: alpha 2.")
        quick = self.sb.run_script(COORD_SCRIPTS / "fleet_status.py", "--after-compaction", "alpha", "--terminals", str(self.terminals),
                                   env_extra={"HC_TERMINAL_ID": "t1"})
        self.assertNotIn("Global slots", quick.stdout)
        broken = self.sb.run_python(
            "import sys, fleet_status, slot_queue\n"
            "slot_queue.Slots = lambda *args: 1 / 0\n"
            f"sys.argv = ['fleet_status.py', 'alpha', '--terminals', {str(self.terminals)!r}]\n"
            "sys.exit(fleet_status.main())")
        self.assertEqual(broken.returncode, 0, broken.stdout + broken.stderr)
        self.assertIn("Global slots: unknown (ZeroDivisionError: division by zero)", broken.stdout)
        self.assertIn("alpha status, ", broken.stdout)


class TestHoldersInCapCheck(SlotSandbox):
    global_limit = 3

    def test_a_refusal_at_the_global_limit_lists_who_holds_the_slots(self):
        self.set_terminals(named("t2", "a1", "alpha", "working"), named("t3", "a2", "alpha", "working"))
        question = self.cap("--domain", "gamma")
        self.assertEqual(question.returncode, 0, question.stdout + question.stderr)
        self.assertNotIn("last free slot", question.stdout)
        last = self.cap("--domain", "beta", "--starting", "b1")
        self.assertEqual(last.returncode, 0, last.stdout + last.stderr)
        self.assertIn("0 of 3 working (2 of 3 globally). That was the last free slot. If another step", last.stdout)
        refused = self.cap("--domain", "gamma", "--starting", "g1")
        self.assertEqual(refused.returncode, 1, refused.stdout + refused.stderr)
        lines = refused.stdout.splitlines()
        self.assertEqual(lines[1], "working   alpha 2 (a1, a2)")
        self.assertRegex(lines[2], r"^held      beta 1 \(b1, start allowed \d+ s ago\)$")

    def test_a_step_that_leaves_slots_free_does_not_say_it_was_the_last(self):
        self.set_terminals(named("t2", "a1", "alpha", "working"))
        started = self.cap("--domain", "beta", "--starting", "b1")
        self.assertEqual(started.returncode, 0, started.stdout + started.stderr)
        self.assertNotIn("last free slot", started.stdout)


if __name__ == "__main__":
    unittest.main()
