"""Regression tests for GPT 6.2 Astra xhigh review findings on PR #33."""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import COORD_SCRIPTS, SWEEP_SCRIPTS, Sandbox, add_script_paths, make_terminal

add_script_paths()
import assignments  # noqa: E402
import config  # noqa: E402
import fleet_sessions  # noqa: E402
import mac_clock  # noqa: E402
import watch_agents  # noqa: E402
import worktree_match  # noqa: E402


class TestSweepRegressions(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()

    def tearDown(self):
        self.sb.cleanup()

    def test_worktree_match_rejects_sibling_cache_under_early_name_template(self):
        repo = str(self.sb.root / "projects" / "myrepo")
        template = str(self.sb.root / "projects" / "<name>" / "worktrees" / "<repo>")
        sibling_cache = str(self.sb.root / "projects" / "cache" / "tmp")
        matched_wt = str(self.sb.root / "projects" / "feat-a" / "worktrees" / "myrepo")
        matched_sub = str(self.sb.root / "projects" / "feat-a" / "worktrees" / "myrepo" / "src")

        self.assertFalse(worktree_match.is_deleted_coordinator_worktree(sibling_cache, [repo], template))
        self.assertTrue(worktree_match.is_deleted_coordinator_worktree(matched_wt, [repo], template))
        self.assertTrue(worktree_match.is_deleted_coordinator_worktree(matched_sub, [repo], template))

        # Broad template <parent>/<name> only matches explicitly known coordinator worktree paths.
        broad_sibling = str(self.sb.root / "projects" / "unrelated")
        known_wt = str(self.sb.root / "projects" / "feat-b")
        self.assertFalse(worktree_match.is_deleted_coordinator_worktree(broad_sibling, [repo], "<parent>/<name>", {known_wt}))
        self.assertTrue(worktree_match.is_deleted_coordinator_worktree(known_wt + "/sub", [repo], "<parent>/<name>", {known_wt}))

    def test_unreadable_delegates_dir_fails_closed_in_strict_and_sweep(self):
        delegates = self.sb.state_dir / "delegates"
        delegates.mkdir()
        (delegates / "sess-1.json").write_text(json.dumps({
            "name": "d1", "domain": "demo", "session": "sess-1", "cwd": str(self.sb.root), "runtime": "tmux",
        }))
        delegates.chmod(0o000)
        try:
            with self.assertRaises(ValueError):
                assignments.load_assignments(state_dir=self.sb.state_dir, strict=True)
        finally:
            delegates.chmod(0o755)

        # Missing dir returns [] cleanly even in strict mode.
        missing_state = self.sb.root / "missing-state"
        self.assertEqual(assignments.load_assignments(state_dir=missing_state, strict=True), [])

    def test_unknown_occupant_cwd_refuses_worktree_removal(self):
        repo = self.sb.root / "repo"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@e.com"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
        (repo / "README").write_text("hi\n")
        subprocess.run(["git", "-C", str(repo), "add", "README"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

        wt = self.sb.root / "worktrees" / "repo-wt1"
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "wt1", str(wt)], check=True)

        self.sb.write_stub("hc", """
if [ "$1" = "ls" ]; then
  echo '{"terminals":[{"address":"t7","name":"mystery","agent":"claude-code","status":{"state":"idle"}}]}'
  exit 0
fi
if [ "$1" = "get" ]; then
  echo '{"address":"t7","name":"mystery","foreground":{"argv":["claude"]},"labels":{}}'
  exit 0
fi
exit 1
""")
        self.sb.write_stub("lsof", "exit 0\n")

        rem = self.sb.run_script(SWEEP_SCRIPTS / "sweep.py", "remove", str(wt))
        self.assertEqual(rem.returncode, 1, rem.stdout + rem.stderr)
        self.assertIn("working directory unknown", rem.stderr)
        self.assertTrue(wt.is_dir())


class TestEndAndResumeRegressions(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()

    def tearDown(self):
        self.sb.cleanup()

    def test_exact_session_required_when_archiving(self):
        # Other session saved with the same name & address must NOT leak into new session archive.
        assignments.save_assignment({
            "name": "d1",
            "domain": "demo",
            "session": "old-sess-999",
            "cwd": str(self.sb.root),
            "runtime": "herdr",
            "task": "old-task",
            "brief": "/tmp/old-brief.md",
            "model": "opus",
            "effort": "high",
            "handle": {"address": "t7"},
        }, state_dir=self.sb.state_dir)
        self.assertIsNone(assignments.find_assignment(session="new-sess-111", name="d1", address="t7", state_dir=self.sb.state_dir))

    def test_end_archives_full_output_without_stale_brief_and_repairs_resume(self):
        import delegate_end
        import fleet

        old_record = {
            "name": "d1", "domain": "demo", "session": "old-sess-999", "cwd": str(self.sb.root),
            "runtime": "herdr", "task": "old", "brief": "/tmp/old-brief.md", "model": "opus", "effort": "high",
            "handle": {"address": "t7"},
        }
        assignments.save_assignment(old_record, state_dir=self.sb.state_dir)

        self.sb.write_notes("demo", "## Boundary\nStay.\n## Open\n- new task: d1 `new-sess`\n")
        delegate_dir = self.sb.root / "wt"
        delegate_dir.mkdir()
        coord = {
            "address": "t1", "name": None, "status": "idle", "status_since": None, "still_running": "",
            "turn": 1, "cwd": str(self.sb.root), "parent": None, "session": "coord-1", "program": "claude",
            "role": "coordinator", "domain": "demo", "task": None, "brief": None, "model": None, "effort": None,
            "runtime": "herdr", "tab_label": "Demo", "space": "sp1", "tab": "tab1", "inbox_asks": 0, "inbox_status": "",
        }
        agent = {
            "address": "t7", "name": "d1", "status": "idle", "status_since": None, "still_running": "",
            "turn": 1, "cwd": str(delegate_dir), "parent": "t1", "session": "new-sess-1111", "program": "claude",
            "role": None, "domain": "demo", "task": "new task", "brief": None, "model": None, "effort": None,
            "runtime": "herdr", "tab_label": "demo [new task]", "space": "sp1", "tab": "tab2", "inbox_asks": 0, "inbox_status": "",
        }
        herd = mock.MagicMock()
        herd.members_of.return_value = [{"agent": agent, "task": "new task", "by_label": True, "by_backlog": True}]
        herd.coordinator_of.return_value = coord
        herd.agents = [coord, agent]
        herd.checkouts = {}

        long_raw = "line1\n\n" + ("A" * 1700) + "\nlastline\n"
        old_ts = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=48)
        ended_dir = self.sb.state_dir / "ended"
        stop_calls = []

        # If hc read fails, end() must fail BEFORE stopping the terminal.
        with mock.patch.object(config, "CONFIG", config.load_config(self.sb.config_path)), \
             mock.patch.object(fleet_sessions, "ENDED_DIR", ended_dir), \
             mock.patch.object(assignments, "CONFIG", config.load_config(self.sb.config_path)), \
             mock.patch.object(delegate_end, "quiet_since", return_value=old_ts), \
             mock.patch.object(fleet, "run", side_effect=fleet.CheckError("hc read timed out")), \
             mock.patch.object(fleet, "end_terminal", side_effect=lambda addr: stop_calls.append(addr)), \
             mock.patch.object(delegate_end.inbox_state, "inbox_items", return_value=[]):
            with self.assertRaises(fleet.CheckError):
                delegate_end.end(herd, "demo", "d1", dt.datetime.now(dt.timezone.utc), relayed=True, end_now=False)
        self.assertEqual(stop_calls, [])

        with mock.patch.object(config, "CONFIG", config.load_config(self.sb.config_path)), \
             mock.patch.object(fleet_sessions, "ENDED_DIR", ended_dir), \
             mock.patch.object(assignments, "CONFIG", config.load_config(self.sb.config_path)), \
             mock.patch.object(delegate_end, "quiet_since", return_value=old_ts), \
             mock.patch.object(fleet, "run", return_value=long_raw), \
             mock.patch.object(fleet, "terminal_or_none", return_value={"address": "t7", "labels": {"fleet.model": "sonnet"}}), \
             mock.patch.object(fleet, "end_terminal"), \
             mock.patch.object(delegate_end.inbox_state, "inbox_items", return_value=[]):
            rc = delegate_end.end(herd, "demo", "d1", dt.datetime.now(dt.timezone.utc), relayed=True, end_now=False)

        self.assertEqual(rc, 0)
        archived = json.loads((ended_dir / "new-sess-1111.json").read_text())
        self.assertIsNone(archived["brief"])
        self.assertEqual(archived["model"], "sonnet")
        self.assertEqual(archived["terminal_text"], long_raw)

        # Resume when session is already live without an assignment repairs assignment;
        # failure to save keeps ended record, retry succeeds and unlinks ended record.
        with mock.patch.object(config, "CONFIG", config.load_config(self.sb.config_path)), \
             mock.patch.object(fleet_sessions, "ENDED_DIR", ended_dir), \
             mock.patch.object(assignments, "CONFIG", config.load_config(self.sb.config_path)), \
             mock.patch.object(assignments, "save_assignment", side_effect=OSError("disk full")):
            with self.assertRaises(fleet.CheckError) as err:
                delegate_end.resume(herd, "demo", "d1")
            self.assertIn("t7", str(err.exception))
            self.assertTrue((ended_dir / "new-sess-1111.json").is_file())

        with mock.patch.object(config, "CONFIG", config.load_config(self.sb.config_path)), \
             mock.patch.object(fleet_sessions, "ENDED_DIR", ended_dir), \
             mock.patch.object(assignments, "CONFIG", config.load_config(self.sb.config_path)):
            rc2 = delegate_end.resume(herd, "demo", "d1")
        self.assertEqual(rc2, 0)
        self.assertFalse((ended_dir / "new-sess-1111.json").is_file())
        repaired = assignments.find_assignment(session="new-sess-1111", state_dir=self.sb.state_dir)
        self.assertIsNotNone(repaired)
        self.assertEqual(repaired["handle"]["address"], "t7")


class TestConfigAndIntegrationsRegressions(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()

    def tearDown(self):
        self.sb.cleanup()

    def test_profile_paths_relative_instructions_null_env_and_max_asks(self):
        alt_notes = self.sb.root / "profile-notes"
        alt_state = self.sb.root / "profile-state"
        alt_notes.mkdir()
        (alt_notes / "demo-notes.md").write_text("## Boundary\nStay.\n## Open\n- item\n")
        custom_instr = self.sb.root / "custom-instructions.md"
        custom_instr.write_text("Follow the custom rules.\n")
        self.sb.config_path.write_text(json.dumps({
            "active_profile": "alt",
            "max_asks": 8,
            "instructions_file": "custom-instructions.md",
            "profiles": {
                "alt": {
                    "notes_dir": str(alt_notes),
                    "state_dir": str(alt_state),
                }
            },
            "domains": {
                "demo": {
                    "herdr": {"split_inbox": True},
                }
            },
        }))

        # Subprocess uses profile-resolved NOTES_DIR/STATE_DIR and resolves relative instructions_file against config dir.
        other_cwd = self.sb.root / "elsewhere"
        other_cwd.mkdir()
        sub = self.sb.run_python(
            "import json, assignments, config, notes_files, resume; "
            "eff = config.effective_config('demo'); "
            "print(json.dumps({"
            "'notes': str(notes_files.NOTES_DIR), "
            "'state': str(assignments._resolved_state_dir()), "
            "'instr': str(config.instructions_path('demo', cfg=eff)), "
            "'setup': resume.active_setup_block('demo')"
            "}))"
        )
        self.assertEqual(sub.returncode, 0, sub.stderr)
        data = json.loads(sub.stdout)
        self.assertEqual(Path(data["notes"]).resolve(), alt_notes.resolve())
        self.assertEqual(Path(data["state"]).resolve(), alt_state.resolve())
        self.assertEqual(Path(data["instr"]).resolve(), custom_instr.resolve())
        self.assertIn("asks=8", data["setup"])

        # Domain split_inbox=true is not vetoed when global split_inbox=false.
        import inbox_panel
        self.sb.config_path.write_text(json.dumps({
            "notes_dir": str(alt_notes),
            "state_dir": str(alt_state),
            "herdr": {"split_inbox": False},
            "domains": {"demo": {"herdr": {"split_inbox": True}}},
        }))
        eff_demo = config.effective_config("demo", base=config.load_config(self.sb.config_path), config_path=self.sb.config_path)
        calls = []
        with mock.patch.object(config, "CONFIG", config.load_config(self.sb.config_path)), \
             mock.patch.object(inbox_panel.inbox_state, "inbox_store", return_value=Path("/tmp/inbox.json")), \
             mock.patch.object(inbox_panel.fleet, "terminal_or_none", return_value={"labels": {}}), \
             mock.patch.object(inbox_panel, "run", side_effect=lambda cmd: calls.append(cmd) or json.dumps(
                 {"spaces": [{"tabs": [{"terminals": [{"terminal": "t1", "pane": "p1"}]}]}]} if cmd[:2] == ["herdr-app", "ls"] else {"pane": "p2"}
             )):
            inbox_panel.open_inbox_panel("t1", split_inbox=eff_demo["herdr"]["split_inbox"], inbox_mode=eff_demo["inbox"])
        self.assertTrue(any(c[:3] == ["herdr-app", "do", "pane.split"] for c in calls))

        # delegate_env: null in profile or domain raises ValueError instead of AttributeError.
        for bad in (
            {"profiles": {"p": {"delegate_env": None}}},
            {"domains": {"d": {"delegate_env": None}}},
        ):
            bad_path = self.sb.root / "bad_env.json"
            bad_path.write_text(json.dumps(bad))
            with self.assertRaises(ValueError):
                config.load_config(bad_path)

    def test_inbox_panel_label_naming_a_closed_pane_is_replaced_and_one_naming_an_open_pane_is_kept(self):
        inbox_file = self.sb.root / "inbox_store.json"
        inbox_file.write_text("{}")
        self.sb.config_path.write_text(json.dumps({
            "notes_dir": str(self.sb.backlog_dir),
            "state_dir": str(self.sb.state_dir),
            "check_for_updates": False,
            "inbox_store": str(inbox_file),
        }))
        run_log = self.sb.root / "panel.log"
        labelled = self.sb.root / "panel_label"
        self.sb.write_stub("hc", (
            'cmd="$1"; shift\n'
            f'if [ "$cmd" = "get" ]; then printf \'{{"labels":{{"inbox.panel":"%s"}}}}\' "$(cat "{labelled}")"; exit 0; fi\n'
            f'echo "hc $cmd $*" >> "{run_log}"\n'
        ))
        self.sb.write_stub("herdr-app", (
            'cmd="$1"; shift; sub="$1"; shift\n'
            f'echo "herdr-app $cmd $sub $*" >> "{run_log}"\n'
            'if [ "$cmd" = "ls" ]; then printf \'{"spaces":[{"tabs":[{"terminals":[{"terminal":"t1","pane":"p1"}]}]}]}\'; exit 0; fi\n'
            'if [ "$sub" = "pane.focus" ]; then\n'
            '  case "$*" in *pclosed*) printf \'{"error":"no such pane"}\'; exit 1;; esac\n'
            '  exit 0\n'
            'fi\n'
            'printf \'{"pane":"pnew"}\'\n'
        ))
        code = "import inbox_panel; inbox_panel.open_inbox_panel('t1', split_inbox=True, inbox_mode='on')"

        labelled.write_text("popen")
        kept = self.sb.run_python(code)
        self.assertEqual(kept.returncode, 0, kept.stderr)
        self.assertNotIn("pane.split", run_log.read_text())
        self.assertNotIn("hc label", run_log.read_text())

        run_log.write_text("")
        labelled.write_text("pclosed")
        replaced = self.sb.run_python(code)
        self.assertEqual(replaced.returncode, 0, replaced.stderr)
        log = run_log.read_text()
        self.assertLess(log.index("hc label t1 inbox.panel=\n"), log.index("pane.split"))
        self.assertIn("hc label t1 inbox.panel=pnew", log)

    def test_inbox_off_and_github_off_suppress_leaks(self):
        self.sb.write_notes("demo", "## Boundary\nStay.\n## Open\n- task: d1 `sess-1`\n")
        self.sb.config_path.write_text(json.dumps({
            "notes_dir": str(self.sb.backlog_dir),
            "state_dir": str(self.sb.state_dir),
            "check_for_updates": False,
            "github": "off",
            "inbox": "off",
        }))
        inbox_file = self.sb.root / "inbox_store.json"
        inbox_file.write_text(json.dumps({
            "sess-1": {"ledger": {"items": [{"kind": "ask", "ask": "secret", "at": 1700000000000}]}, "findings": [{"title": "f1", "at": 1700000000000}]}
        }))

        # watch_agents with inbox_enabled=False does not call saved_inbox and zeros asks/findings.
        called = {"inbox": False}
        def fail_inbox():
            called["inbox"] = True
            return {}
        agent = {
            "address": "t7", "name": "d1", "status": "blocked", "turn": 1, "cwd": str(self.sb.root),
            "session": "sess-1", "inbox_asks": 2, "inbox_status": "2 asks", "still_running": "",
        }
        snap = watch_agents.agent_snapshot(
            ["d1"], [agent], {}, mac_clock.MacClock(), saved_inbox=fail_inbox, inbox_enabled=False
        )
        self.assertFalse(called["inbox"])
        self.assertEqual(snap["d1"]["asks"], 0)
        self.assertIsNone(snap["d1"]["findings"])
        self.assertEqual(snap["d1"]["status"], "blocked")

        # fleet_status.py --json keeps blocked dialog signal while ignoring inbox.* asks when inbox=off.
        coord = make_terminal("t1", None, "demo", "idle", role="coordinator")
        term = make_terminal("t7", "d1", "demo", "blocked")
        term["labels"]["inbox.needs-you"] = "2"
        term["labels"]["inbox.status"] = "2 asks"
        term["labels"]["inbox.session"] = "sess-1"
        term_file = self.sb.root / "terms.json"
        term_file.write_text(json.dumps([coord, term]))
        status_proc = self.sb.run_script(
            COORD_SCRIPTS / "fleet_status.py", "demo", "--terminals", str(term_file), "--json",
        )
        self.assertEqual(status_proc.returncode, 0, status_proc.stderr)
        payload = json.loads(status_proc.stdout)
        self.assertEqual([(a["kind"], a["ask"]) for a in payload["asks"]], [("dialog", "read its terminal")])

        # fleet_watch with github=off does not invoke gh at all.
        self.sb.write_stub("hc", f"echo {json.dumps(json.dumps({'terminals': [coord, make_terminal('t7', 'd1', 'demo', 'working')]}))}\n")
        gh_log = self.sb.root / "gh_called"
        self.sb.write_stub("gh", f"touch {gh_log}\nexit 1\n")
        sub = self.sb.run_python(
            "import sys, fleet_watch\n"
            "from unittest import mock\n"
            "with mock.patch.object(sys, 'argv', ['fleet_watch.py', '--domain', 'demo', '--agent', 'd1']), "
            "mock.patch.object(fleet_watch, 'wake_time', return_value=0):\n"
            "    rc = fleet_watch.main()\n"
            "assert rc == 0\n"
        )
        self.assertEqual(sub.returncode, 0, sub.stderr)
        self.assertFalse(gh_log.exists())


if __name__ == "__main__":
    unittest.main()
