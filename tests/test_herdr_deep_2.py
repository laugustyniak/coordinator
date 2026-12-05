"""Additional regression tests for PR #34 final review fixes."""
from __future__ import annotations

import json
import unittest

from tests.helpers import Sandbox, add_script_paths, make_terminal

add_script_paths()
import assignments  # noqa: E402


class TestHerdrDeepFinalRegressions(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()

    def tearDown(self):
        self.sb.cleanup()

    def test_regroup_reads_fleet_once_and_fleet_watch_does_not_spin_on_failed_hc(self):
        repo = self.sb.root / "repo3"
        repo.mkdir()
        assignments.save_assignment({
            "name": "d5", "domain": "demo", "session": "sess-d5", "cwd": str(repo),
            "runtime": "herdr", "handle": {"address": "t5", "parent": "t1"},
        }, state_dir=self.sb.state_dir)
        ls_calls = self.sb.root / "ls_calls"
        self.sb.write_stub("hc", f"""
case "$1" in
  ls) echo line >> "{ls_calls}"; echo "hc ls failed" >&2; exit 2 ;;
esac
""")
        # Single failed fleet read -> empty address in failure so report_started prints no self-parent retry.
        sub_fail = self.sb.run_python(
            "import json, regroup\n"
            "regrouped, failed = regroup.regroup_delegates('demo', 't9', 'coord-s', cwd='.')\n"
            "assert regrouped == [], regrouped\n"
            "assert len(failed) == 1 and failed[0][1] == '', failed\n"
            "print('ok')\n",
            env_extra={"HOME": str(self.sb.root)},
        )
        self.assertEqual(sub_fail.returncode, 0, sub_fail.stdout + sub_fail.stderr)
        self.assertEqual(len(ls_calls.read_text().splitlines()), 1)

        # Single successful fleet read even with notes present, and concurrent address replacement is not counted as regrouped.
        ls_calls.unlink()
        self.sb.write_notes("demo", "# demo\n\n## Boundary\nOwns.\n\n## Open\n- t: `sess-d5`\n")
        d5 = make_terminal("t5", "d5", "demo", "idle")
        d5["foreground"] = {"pid": 5001, "argv": ["claude"]}
        sess_dir = self.sb.root / ".claude" / "sessions"
        sess_dir.mkdir(parents=True, exist_ok=True)
        (sess_dir / "5001.json").write_text(json.dumps({"sessionId": "sess-d5"}))
        self.sb.write_stub("hc", f"""
case "$1" in
  ls) echo line >> "{ls_calls}"; echo '{{"terminals":[{{"address":"t5","agent":"claude-code","status":{{"state":"idle"}}}}]}}' ;;
  get) echo '{json.dumps(d5)}' ;;
  label) exit 0 ;;
esac
""")
        sub_conc = self.sb.run_python(
            "import assignments, regroup\n"
            "from unittest import mock\n"
            "with mock.patch.object(assignments, 'update_assignment_parent', return_value=False):\n"
            "    regrouped, failed = regroup.regroup_delegates('demo', 't9', 'coord-s', cwd='.')\n"
            "assert regrouped == [], regrouped\n"
            "assert len(failed) == 1 and failed[0][1] == 't5', failed\n",
            env_extra={"HOME": str(self.sb.root)},
        )
        self.assertEqual(sub_conc.returncode, 0, sub_conc.stdout + sub_conc.stderr)
        self.assertEqual(len(ls_calls.read_text().splitlines()), 1)

        # fleet_watch must not spin at 0.05s when live_agents returns None after an earlier absence.
        self.sb.config_path.write_text(json.dumps({
            "notes_dir": str(self.sb.backlog_dir),
            "state_dir": str(self.sb.state_dir),
            "check_for_updates": False,
            "github": "off",
        }))
        sub_spin = self.sb.run_python(
            "import sys, fleet_watch as fw\n"
            "from unittest import mock\n"
            "sleeps = []\n"
            "call_idx = [0]\n"
            "mono = [100.0]\n"
            "def live_seq(cache=None):\n"
            "    call_idx[0] += 1\n"
            "    if call_idx[0] == 1:\n"
            "        return [{'address': 't1', 'name': None, 'role': 'coordinator', 'domain': 'demo', 'session': 'c1', 'status': 'idle'}]\n"
            "    mono[0] = 110.0  # > NAME_UNKNOWN_SECONDS elapsed while hc ls failing\n"
            "    return None\n"
            "class StopLoop(Exception): pass\n"
            "def stream_wait(self, timeout):\n"
            "    sleeps.append(timeout)\n"
            "    if len(sleeps) >= 2:\n"
            "        raise StopLoop()\n"
            "    return False\n"
            "with mock.patch.object(sys, 'argv', ['fleet_watch.py', '--domain', 'demo', '--agent', 'missing-d']), \\\n"
            "     mock.patch.object(fw.time, 'monotonic', side_effect=lambda: mono[0]), \\\n"
            "     mock.patch.object(fw, 'live_agents', side_effect=live_seq), \\\n"
            "     mock.patch.object(fw.HcEventStream, 'wait', stream_wait):\n"
            "    try:\n"
            "        fw.main()\n"
            "    except StopLoop:\n"
            "        pass\n"
            "assert len(sleeps) == 2 and sleeps[1] >= 4.0, sleeps\n",
            env_extra={"HOME": str(self.sb.root)},
        )
        self.assertEqual(sub_spin.returncode, 0, sub_spin.stdout + sub_spin.stderr)


if __name__ == "__main__":
    unittest.main()
