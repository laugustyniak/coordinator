"""fleet_status.py --after-compaction, the block a SessionStart hook prints after compaction."""
from __future__ import annotations

import json
import subprocess
import time
import unittest

from tests.helpers import COORD_SCRIPTS, Sandbox, make_terminal


class TestAfterCompaction(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()
        self.sb.write_notes("demo", "# demo\n\n## Boundary\nOwns demo.\n\n## Open\n- Item one.\n", "## Later\n\n## Done\n")
        self.terms = self.sb.root / "terminals.json"
        self.store = self.sb.root / "inbox_store.json"
        self.gh_calls = self.sb.root / "gh-calls"
        self.sb.write_stub("gh", f'echo called >> "{self.gh_calls}"\nexit 1\n')

    def tearDown(self):
        self.sb.cleanup()

    def save(self, terminals: list[dict], asks: dict[str, list[dict]] | None = None) -> None:
        self.terms.write_text(json.dumps(terminals))
        self.store.write_text(json.dumps({
            f"s:{session}": {"ledger": {"items": items, "findings": []}} for session, items in (asks or {}).items()
        }))

    def delegate(self, address: str, task: str, state: str = "working", status_ms: int | None = None) -> dict:
        terminal = make_terminal(address, task, "demo", state)
        terminal["labels"]["inbox.session"] = f"sess-{address}"
        if status_ms is not None:
            terminal["status_ms"] = status_ms
        return terminal

    def coordinator(self) -> dict:
        terminal = make_terminal("t1", None, "demo", "working", role="coordinator")
        terminal["labels"]["inbox.session"] = "sess-t1"
        return terminal

    def run_mode(self, *args: str, terminal: str | None = "t1") -> subprocess.CompletedProcess:
        env = {"HC_TERMINAL_ID": terminal} if terminal else {}
        return self.sb.run_script(
            COORD_SCRIPTS / "fleet_status.py", "--after-compaction", "--terminals", str(self.terms),
            "--inbox-store", str(self.store), *args, env_extra=env)

    def test_prints_the_asks_and_delegates_without_calling_github(self):
        ago = int((time.time() - 3 * 60 * 60) * 1000)
        self.save(
            [self.coordinator(), self.delegate("t2", "build it", status_ms=ago), self.delegate("t3", "review it", "done")],
            {"sess-t1": [{"kind": "question", "ask": "Merge it now?", "at": ago},
                         {"kind": "question", "ask": "Keep the old name?", "at": None}],
             "sess-t2": [{"kind": "task", "ask": "Sign in to the staging site", "at": ago}]},
        )
        res = self.run_mode()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertFalse(self.gh_calls.exists())
        lines = res.stdout.splitlines()
        self.assertTrue(lines[0].startswith("No fleet watcher runs for demo"), lines[0])
        self.assertIn("Waiting on the user (3):", lines)
        self.assertIn("coordinator  Merge it now?", res.stdout)
        self.assertIn("  ?  question  coordinator  Keep the old name?", lines)
        self.assertIn("[build it]  Sign in to the staging site", res.stdout)
        self.assertIn("  [build it]  working for 3h", lines)
        self.assertIn("  [review it]  done", lines)
        self.assertIn("fleet_status.py --resume demo for the notes and pull requests.", lines[-1])

    def test_says_when_nothing_waits_and_a_check_fails_in_one_line(self):
        self.save([self.coordinator()])
        self.assertIn("Nothing waits on the user.", self.run_mode().stdout)
        self.terms.write_text("not json")
        res = self.run_mode()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(res.stdout.splitlines()), 1)
        self.assertIn("could not check the fleet after compaction", res.stdout)

    def test_counts_the_asks_in_open_when_the_inbox_has_no_saved_state(self):
        self.sb.write_notes("demo", "# demo\n\n## Boundary\nOwns demo.\n\n## Open\n- Item one. Ask: red or blue?\n", "## Later\n\n## Done\n")
        self.terms.write_text(json.dumps([self.coordinator()]))
        res = self.run_mode()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Waiting on the user (1):", res.stdout.splitlines())
        self.assertIn("notes  Ask: red or blue?", res.stdout)
        self.assertNotIn("Nothing waits", res.stdout)

    def test_lists_an_ask_on_its_own_line_after_a_title_and_does_not_cut_it_at_vs(self):
        self.sb.write_notes("demo", "# demo\n\n## Boundary\nOwns demo.\n\n## Open\n- **Query API** (PR #212)\n  Ask: keep vs. remove the old endpoint?\n", "## Later\n\n## Done\n")
        self.terms.write_text(json.dumps([self.coordinator()]))
        self.assertIn("notes  Ask: keep vs. remove the old endpoint?", self.run_mode().stdout)

    def test_does_not_count_an_ask_in_open_a_second_time_when_the_inbox_holds_it(self):
        self.sb.write_notes("demo", "# demo\n\n## Boundary\nOwns demo.\n\n## Open\n- Item one. Ask: red or blue?\n", "## Later\n\n## Done\n")
        self.save([self.coordinator()], {"sess-t1": [{"kind": "question", "ask": "red or blue?", "at": 0}]})
        res = self.run_mode()
        self.assertIn("Waiting on the user (1):", res.stdout.splitlines())
        self.assertNotIn("notes  Ask:", res.stdout)

    def test_prints_nothing_outside_a_coordinator_terminal(self):
        self.save([self.coordinator(), self.delegate("t2", "build it")])
        for terminal in ("t2", "t9", None):
            res = self.run_mode(terminal=terminal)
            self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "", ""), terminal)

    def test_stays_under_the_hook_limit_with_long_lists(self):
        delegates = [self.delegate(f"t{n + 2}", f"task {n} " + "w" * 300) for n in range(40)]
        asks = {f"sess-t{n + 2}": [{"kind": "question", "ask": "q" * 400, "at": 0}] for n in range(40)}
        self.save([self.coordinator(), *delegates], asks)
        out = self.run_mode().stdout
        self.assertLess(len(out), 10_000)
        self.assertIn("  and 25 more", out)
        self.assertIn("  and 20 more", out)

    def test_refuses_resume_and_json(self):
        self.save([self.coordinator()])
        for flag in ("--resume", "--json"):
            res = self.run_mode(flag)
            self.assertEqual(res.returncode, 2, res.stdout)
            self.assertIn("takes neither --resume nor --json", res.stderr)


if __name__ == "__main__":
    unittest.main()
