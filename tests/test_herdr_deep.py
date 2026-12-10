"""Tests for Step 4 deeper Herdr upgrades: HcEventStream, restart regrouping, and fleet.parent."""
from __future__ import annotations

import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import COORD_SCRIPTS, Sandbox, add_script_paths, make_terminal

add_script_paths()
import assignments  # noqa: E402
import watch_cache  # noqa: E402
import watch_events  # noqa: E402


class TestHcEventStream(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()

    def tearDown(self):
        self.sb.cleanup()

    def _write_py_hc(self, body: str) -> Path:
        path = self.sb.bin_dir / "hc"
        path.write_text(f"#!{sys.executable}\n{body}")
        path.chmod(0o755)
        return path

    def test_stream_wakes_immediately_on_event_and_drains_bursts(self):
        arg_log = self.sb.root / "hc_events_args.json"
        trigger = self.sb.root / "send_burst"
        self._write_py_hc(
            "import json, os, sys, time\n"
            f"with open({str(arg_log)!r}, 'w') as f:\n"
            "    json.dump(sys.argv[1:], f)\n"
            "if sys.argv[1:2] == ['events']:\n"
            "    sys.stdout.write('{\"terminals\":[]}\\n')\n"
            "    sys.stdout.flush()\n"
            f"    while not os.path.exists({str(trigger)!r}):\n"
            "        time.sleep(0.01)\n"
            "    sys.stdout.write('{\"seq\":1}\\n{\"seq\":2}\\n')\n"
            "    sys.stdout.flush()\n"
            "    time.sleep(10)\n"
        )
        stream = watch_events.HcEventStream(domain="demo", backoff_base=0.05)
        try:
            with mock.patch.dict(os.environ, self.sb.env()):
                t0 = time.monotonic()
                # First wait returns immediately with reconnect reconciliation after initial snapshot.
                first = stream.wait(5.0)
                self.assertTrue(first)
                self.assertTrue(stream.connected)
                self.assertLess(time.monotonic() - t0, 2.0)

                trigger.write_text("go")
                t1 = time.monotonic()
                # Second wait wakes immediately when the burst arrives and drains both lines.
                second = stream.wait(5.0)
                self.assertTrue(second)
                self.assertLess(time.monotonic() - t1, 2.0)
                self.assertEqual(bytes(stream._buf), b"")
                # Subsequent wait sees no leftover buffered event.
                self.assertFalse(stream.wait(0.15))
                self.assertEqual(json.loads(arg_log.read_text()), ["events", "--json", "--label", "fleet.domain=demo"])
        finally:
            stream.close()
        self.assertIsNone(stream._proc)

    def test_heartbeat_lines_do_not_wake_but_event_lines_do(self):
        trigger = self.sb.root / "send_event"
        self._write_py_hc(
            "import os, sys, time\n"
            "if sys.argv[1:2] == ['events']:\n"
            "    sys.stdout.write('{\"terminals\":[]}\\n')\n"
            "    sys.stdout.flush()\n"
            "    for seq in range(3):\n"
            "        sys.stdout.write('{\"jsonrpc\":\"2.0\",\"method\":\"heartbeat\",\"params\":{\"seq\":%d}}\\n' % seq)\n"
            "        sys.stdout.flush()\n"
            "        time.sleep(0.05)\n"
            f"    while not os.path.exists({str(trigger)!r}):\n"
            "        time.sleep(0.01)\n"
            "    sys.stdout.write('{\"jsonrpc\":\"2.0\",\"method\":\"event\",\"params\":{}}\\n')\n"
            "    sys.stdout.flush()\n"
            "    time.sleep(10)\n"
        )
        stream = watch_events.HcEventStream(domain="demo", backoff_base=0.05)
        try:
            with mock.patch.dict(os.environ, self.sb.env()):
                self.assertTrue(stream.wait(5.0))  # snapshot
                self.assertFalse(stream.wait(0.5))  # heartbeats only
                self.assertTrue(stream.connected)
                trigger.write_text("go")
                self.assertTrue(stream.wait(5.0))  # real event
        finally:
            stream.close()

    def test_stream_flapping_backoff_grows_and_eof_consumes_reconcile_once(self):
        trigger = self.sb.root / "eof_now"
        self._write_py_hc(
            "import os, sys, time\n"
            "if sys.argv[1:2] == ['events']:\n"
            "    sys.stdout.write('{\"terminals\":[]}\\n')\n"
            "    sys.stdout.flush()\n"
            f"    while not os.path.exists({str(trigger)!r}):\n"
            "        time.sleep(0.01)\n"
            "    sys.exit(0)\n"
        )
        stream = watch_events.HcEventStream(domain="demo", backoff_base=0.2, backoff_max=2.0, stable_seconds=30.0)
        try:
            with mock.patch.dict(os.environ, self.sb.env()):
                self.assertTrue(stream.wait(2.0))  # snapshot
                trigger.write_text("eof")
                self.assertTrue(stream.wait(2.0))  # EOF wakes once
                self.assertFalse(stream.connected)
                self.assertFalse(stream.needs_reconcile)
                self.assertGreater(stream._backoff, 0.2)
                # Next wait while backed off does not re-fire stale reconcile flag.
                self.assertFalse(stream.wait(0.05))
        finally:
            stream.close()

    def test_watcher_survives_fast_snapshot_while_starting_and_closes_stream_before_print_rules(self):
        self.sb.write_notes("demo", "## Boundary\nStay.\n## Open\n")
        coord = make_terminal("t1", None, "demo", "idle", role="coordinator")
        # Return coordinator only first; later scans would have missed d1 if scan counts were used.
        self.sb.write_stub("hc", f"echo {json.dumps(json.dumps({'terminals': [coord]}))}\n")
        sub = self.sb.run_python(
            "import sys, fleet_watch\n"
            "from unittest import mock\n"
            "closed_before_rules = []\n"
            "class FakeStream:\n"
            "    def __init__(self, **kw):\n"
            "        self.connected = True\n"
            "        self.closed = False\n"
            "        self.waits = 0\n"
            "    def wait(self, timeout):\n"
            "        self.waits += 1\n"
            "        return True\n"
            "    def close(self):\n"
            "        self.closed = True\n"
            "stream = FakeStream()\n"
            "def spy_rules(*a, **kw):\n"
            "    closed_before_rules.append(stream.closed)\n"
            "def wake(fe, fu, lw):\n"
            "    return 0 if stream.waits >= 2 else None\n"
            "with mock.patch.object(sys, 'argv', ['fleet_watch.py', '--domain', 'demo', '--agent', 'd1', '--owner', 't1']), \\\n"
            "     mock.patch.object(fleet_watch, 'HcEventStream', return_value=stream), \\\n"
            "     mock.patch.object(fleet_watch, 'wake_time', side_effect=wake), \\\n"
            "     mock.patch.object(fleet_watch, 'print_rules', side_effect=spy_rules):\n"
            "    rc = fleet_watch.main()\n"
            "assert rc == 0, f'unexpected rc={rc}'\n"
            "assert closed_before_rules == [True], closed_before_rules\n"
        )
        self.assertEqual(sub.returncode, 0, sub.stdout + sub.stderr)

    def test_stream_reconnects_after_eof(self):
        mode_file = self.sb.root / "mode"
        mode_file.write_text("eof_after_snapshot")
        self._write_py_hc(
            "import sys, time\n"
            "if sys.argv[1:2] == ['events']:\n"
            f"    with open({str(mode_file)!r}) as f:\n"
            "        mode = f.read().strip()\n"
            "    sys.stdout.write('{\"terminals\":[]}\\n')\n"
            "    sys.stdout.flush()\n"
            "    if mode == 'stay':\n"
            "        time.sleep(10)\n"
            "    else:\n"
            "        time.sleep(0.1)\n"
            "        sys.exit(0)\n"
        )
        stream = watch_events.HcEventStream(domain="demo", backoff_base=0.05)
        try:
            with mock.patch.dict(os.environ, self.sb.env()):
                self.assertTrue(stream.wait(2.0))  # snapshot connect reconcile
                self.assertTrue(stream.wait(2.0))  # wakes promptly on EOF and sets reconcile
                self.assertFalse(stream.connected)
                mode_file.write_text("stay")
                time.sleep(0.08)
                self.assertTrue(stream.wait(2.0))  # reconnects and asks caller to reconcile
                self.assertTrue(stream.connected)
        finally:
            stream.close()


    def test_stream_degrades_cleanly_when_events_unsupported(self):
        self.sb.write_stub("hc", "exit 2\n")
        stream = watch_events.HcEventStream(domain="demo", backoff_base=5.0)
        try:
            with mock.patch.dict(os.environ, self.sb.env()):
                self.assertFalse(stream.ensure_connected())
                self.assertFalse(stream.connected)
                self.assertFalse(stream.wait(0.02))
        finally:
            stream.close()


class TestRestartRegroupingAndParentLabel(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()
        self.sb.write_notes("demo", "# demo\n\n## Boundary\nOwns.\n\n## Open\n\n", "## Later\n\n## Done\n")

    def tearDown(self):
        self.sb.cleanup()

    def test_delegate_start_sets_fleet_parent_label(self):
        work = self.sb.root / "wt"
        work.mkdir()
        brief = self.sb.root / "BRIEF.md"
        brief.write_text("# Brief\n\n## Report\n\n- `## Questions for the user`\n- `## Issues filed`\n- `## Findings`\n")
        coord = make_terminal("t1", None, "demo", "done", role="coordinator")
        spawned = make_terminal("t2", "d1", "demo", "working")
        run_log = self.sb.root / "hc_run.log"
        self.sb.write_stub("hc", f"""
case "$1" in
  ls)
    if [ -f "{self.sb.root}/up" ]; then
      echo '{{"terminals":[{{"address":"t1","agent":"claude-code","status":{{"state":"done"}}}},{{"address":"t2","agent":"claude-code","status":{{"state":"working"}}}}]}}'
    else
      echo '{{"terminals":[{{"address":"t1","agent":"claude-code","status":{{"state":"done"}}}}]}}'
    fi ;;
  get)
    if [ "$2" = "t1" ]; then echo '{json.dumps(coord)}'; else echo '{json.dumps(spawned)}'; fi ;;
  run) echo "$@" > "{run_log}"; touch "{self.sb.root}/up"; echo '{{"address":"t2"}}' ;;
esac
""")
        self.sb.write_stub("herdr-app", "echo '{}'\n")
        res = self.sb.run_script(
            COORD_SCRIPTS / "delegate_start.py", "d1", "--task", "task one", "--cwd", str(work),
            "--brief", str(brief), "--model", "sonnet",
            env_extra={"HC_TERMINAL_ID": "t1", "HOME": str(self.sb.root)},
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("--label fleet.parent=t1", run_log.read_text())

    def test_coordinator_restart_start_and_restart_regroup_surviving_delegates(self):
        cwd = self.sb.root / "repo"
        cwd.mkdir()
        wt = self.sb.root / "wt"
        wt.mkdir()
        sess_dir = self.sb.root / ".claude" / "sessions"
        sess_dir.mkdir(parents=True)
        (sess_dir / "2001.json").write_text(json.dumps({"sessionId": "sess-d1"}))
        (sess_dir / "3001.json").write_text(json.dumps({"sessionId": "sess-coord-new"}))

        assignments.save_assignment({
            "name": "d1",
            "domain": "demo",
            "session": "sess-d1",
            "cwd": str(wt),
            "runtime": "herdr",
            "task": "surviving task",
            "handle": {"address": "t2", "parent": "t1", "space": "sp1"},
        }, state_dir=self.sb.state_dir)

        delegate_term = make_terminal("t2", "d1", "demo", "idle")
        delegate_term["foreground"] = {"pid": 2001, "argv": ["claude"]}
        delegate_term["labels"]["fleet.parent"] = "t1"
        new_coord = make_terminal("t9", None, "demo", "idle", role="coordinator")
        new_coord["foreground"] = {"pid": 3001, "argv": ["claude"]}
        new_coord["cwd"] = str(cwd)

        label_log = self.sb.root / "hc_label.log"
        self.sb.write_stub("hc", f"""
case "$1" in
  ls)
    if [ -f "{self.sb.root}/started" ]; then
      echo '{{"terminals":[{{"address":"t2","agent":"claude-code","status":{{"state":"idle"}}}},{{"address":"t9","agent":"claude-code","status":{{"state":"idle"}}}}]}}'
    else
      echo '{{"terminals":[{{"address":"t2","agent":"claude-code","status":{{"state":"idle"}}}}]}}'
    fi ;;
  get)
    if [ "$2" = "t2" ]; then echo '{json.dumps(delegate_term)}'; else echo '{json.dumps(new_coord)}'; fi ;;
  run) touch "{self.sb.root}/started"; echo '{{"address":"t9"}}' ;;
  label) echo "$@" >> "{label_log}" ;;
esac
""")
        self.sb.write_stub("herdr-app", "echo '{}'\n")

        res = self.sb.run_script(
            COORD_SCRIPTS / "coordinator_restart.py", "start", "demo", "--cwd", str(cwd), "--space", "sp1",
            env_extra={"HOME": str(self.sb.root)},
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Regrouped 1 surviving delegate under t9: d1", res.stdout)
        self.assertIn("t2 fleet.parent=t9 fleet.domain=demo", label_log.read_text())

        updated = assignments.find_assignment(session="sess-d1", state_dir=self.sb.state_dir)
        self.assertEqual(updated["handle"]["parent"], "t9")
        coords = assignments.load_coordinators(state_dir=self.sb.state_dir)
        self.assertEqual(coords["demo"]["handle"]["address"], "t9")
        self.assertEqual(coords["demo"]["session"], "sess-coord-new")

    def test_path_traversal_rejected_and_regroup_handles_notes_only_and_failures(self):
        # Traversal domains & session IDs must be rejected before touching files outside state_dir.
        with self.assertRaises(ValueError):
            assignments.coordinator_path("../../escape", state_dir=self.sb.state_dir)
        with self.assertRaises(ValueError):
            assignments.assignment_path("../escape", state_dir=self.sb.state_dir)

        repo = self.sb.root / "repo2"
        repo.mkdir()
        bad_start = self.sb.run_script(
            COORD_SCRIPTS / "coordinator_restart.py", "start", "../../escape", "--cwd", str(repo), "--space", "sp1",
            env_extra={"HOME": str(self.sb.root)},
        )
        self.assertEqual(bad_start.returncode, 2)
        self.assertIn("invalid domain", bad_start.stderr)

        # Notes-only delegate (no fleet.domain label) + failed hc label for second delegate.
        self.sb.write_notes("demo", "# demo\n\n## Boundary\nOwns.\n\n## Open\n- task a: `sess-notes-only`\n- task b: `sess-b`\n")
        d_notes = make_terminal("t3", "notes-kid", "demo", "idle")
        del d_notes["labels"]["fleet.domain"]
        del d_notes["labels"]["fleet.task"]
        d_notes["foreground"] = {"pid": 4001, "argv": ["claude"]}
        d_fail = make_terminal("t4", "fail-kid", "demo", "idle")
        d_fail["foreground"] = {"pid": 4002, "argv": ["claude"]}
        sess_dir = self.sb.root / ".claude" / "sessions"
        sess_dir.mkdir(parents=True, exist_ok=True)
        (sess_dir / "4001.json").write_text(json.dumps({"sessionId": "sess-notes-only"}))
        (sess_dir / "4002.json").write_text(json.dumps({"sessionId": "sess-b"}))

        assignments.save_assignment({
            "name": "fail-kid", "domain": "demo", "session": "sess-b", "cwd": str(repo),
            "runtime": "herdr", "handle": {"address": "t4", "parent": "t1"},
        }, state_dir=self.sb.state_dir)

        self.sb.write_stub("hc", f"""
case "$1" in
  ls) echo '{{"terminals":[{{"address":"t3","agent":"claude-code","status":{{"state":"idle"}}}},{{"address":"t4","agent":"claude-code","status":{{"state":"idle"}}}}]}}' ;;
  get)
    if [ "$2" = "t3" ]; then echo '{json.dumps(d_notes)}'; else echo '{json.dumps(d_fail)}'; fi ;;
  label)
    if [ "$2" = "t4" ]; then echo "boom" >&2; exit 1; fi
    exit 0 ;;
esac
""")
        sub = self.sb.run_python(
            "import json, regroup\n"
            "regrouped, failed = regroup.regroup_delegates('demo', 't9', 'coord-s', cwd='.')\n"
            "print(json.dumps({'regrouped': regrouped, 'failed': failed}))\n",
            env_extra={"HOME": str(self.sb.root)},
        )
        self.assertEqual(sub.returncode, 0, sub.stderr)
        res = json.loads(sub.stdout)
        self.assertEqual(res["regrouped"], ["notes-kid"])
        self.assertEqual(len(res["failed"]), 1)
        self.assertEqual(res["failed"][0][1], "t4")
        # Failed delegate must retain old parent t1!
        unchanged = assignments.find_assignment(session="sess-b", state_dir=self.sb.state_dir)
        self.assertEqual(unchanged["handle"]["parent"], "t1")
        # update_assignment_parent refuses deleted or re-addressed handle.
        self.assertFalse(assignments.update_assignment_parent("sess-b", "t99", "t9", state_dir=self.sb.state_dir))
        self.assertFalse(assignments.update_assignment_parent("missing-sess", "t4", "t9", state_dir=self.sb.state_dir))


if __name__ == "__main__":
    unittest.main()
