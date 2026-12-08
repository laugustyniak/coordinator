"""Additional regression tests for PR #33 final review fixes."""
from __future__ import annotations

import datetime as dt
import json
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import COORD_SCRIPTS, Sandbox, add_script_paths, make_terminal

add_script_paths()
import assignments  # noqa: E402
import config  # noqa: E402
import delegate_end  # noqa: E402
import fleet  # noqa: E402
import fleet_sessions  # noqa: E402
import watch_issues  # noqa: E402
import watch_rules  # noqa: E402
import watcher_check  # noqa: E402
import worktree_match  # noqa: E402


class TestPr33FinalRegressions(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()

    def tearDown(self):
        self.sb.cleanup()

    def test_worktree_match_repeated_name_and_existing_delegate_cwd(self):
        repo = str(self.sb.root / "repo")
        tmpl = str(self.sb.root / "wt" / "<name>" / "work" / "<name>")
        self.assertTrue(worktree_match.is_deleted_coordinator_worktree(str(self.sb.root / "wt" / "alpha" / "work" / "alpha"), [repo], tmpl))
        self.assertFalse(worktree_match.is_deleted_coordinator_worktree(str(self.sb.root / "wt" / "alpha" / "work" / "beta"), [repo], tmpl))

        existing_dir = self.sb.root / "ordinary-domain"
        existing_dir.mkdir()
        deleted_cache = str(existing_dir / ".cache" / "tmp")
        self.assertFalse(worktree_match.is_deleted_coordinator_worktree(deleted_cache, [repo], "<parent>/worktrees/<repo>/<name>", {str(existing_dir)}))

        deleted_wt = str(self.sb.root / "custom-deleted-wt")
        self.assertTrue(worktree_match.is_deleted_coordinator_worktree(deleted_wt + "/sub", [repo], "<parent>/<name>", {deleted_wt}))

    def test_dangling_delegates_symlink_and_safe_identifiers(self):
        dangling = self.sb.state_dir / "delegates"
        dangling.symlink_to(self.sb.root / "missing-target")
        with self.assertRaises(ValueError):
            assignments.load_assignments(state_dir=self.sb.state_dir, strict=True)

        # fleet.ended_record_path rejects path traversal.
        with self.assertRaises(ValueError):
            fleet.ended_record_path("../escape")

        # Domain names with spaces are supported, while trailing newlines / traversal are rejected.
        cfg_file = self.sb.root / "space_domain.json"
        cfg_file.write_text(json.dumps({"domains": {"web app": {"github": "off"}}}))
        loaded = config.load_config(cfg_file)
        self.assertEqual(loaded["domains"]["web app"]["github"], "off")
        self.assertEqual(assignments.validate_safe_id("web app", "domain"), "web app")

        for bad in ("demo\n", " ../bad", "a/b", "..", "x\\y"):
            with self.assertRaises(ValueError):
                assignments.validate_safe_id(bad, "domain")
            bad_cfg = self.sb.root / "bad_dom.json"
            bad_cfg.write_text(json.dumps({"domains": {bad: {"github": "off"}}}))
            with self.assertRaises(ValueError):
                config.load_config(bad_cfg)

    def test_effective_config_keeps_top_level_default_over_profile_without_path(self):
        cfg_file = self.sb.root / "prec_default.json"
        cfg_file.write_text(json.dumps({
            "active_profile": "big",
            "max_working_delegates": 3,
            "profiles": {"big": {"max_working_delegates": 8}},
        }))
        loaded = config.load_config(cfg_file)
        eff = config.effective_config(base=loaded)
        self.assertEqual(eff["max_working_delegates"], 3)

    def test_concurrent_remove_respects_expected_address_and_resume_repairs_stale_address(self):
        assignments.save_assignment({
            "name": "d1", "domain": "demo", "session": "s-1", "cwd": str(self.sb.root),
            "runtime": "herdr", "task": "t", "handle": {"address": "t2"},
        }, state_dir=self.sb.state_dir)
        # End of old terminal t1 must not unlink t2's assignment.
        self.assertFalse(assignments.remove_assignment("s-1", state_dir=self.sb.state_dir, expected_address="t1"))
        self.assertIsNotNone(assignments.find_assignment(session="s-1", state_dir=self.sb.state_dir))

        # Resume repairs stale address t2 when live session moved to t5.
        ended_dir = self.sb.state_dir / "ended"
        ended_dir.mkdir(parents=True)
        ended_file = ended_dir / "s-1.json"
        ended_file.write_text(json.dumps({
            "name": "d1", "domain": "demo", "session": "s-1", "cwd": str(self.sb.root),
            "task": "t", "ended_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }))
        live_agent = {
            "address": "t5", "name": "d1", "status": "idle", "cwd": str(self.sb.root),
            "session": "s-1", "space": "sp1", "tab": "tab1", "parent": "t9", "runtime": "herdr",
        }
        herd = mock.MagicMock()
        herd.agents = [live_agent]
        herd.coordinator_of.return_value = {"address": "t9", "space": "sp1"}
        with mock.patch.object(config, "CONFIG", config.load_config(self.sb.config_path)), \
             mock.patch.object(fleet_sessions, "ENDED_DIR", ended_dir), \
             mock.patch.object(assignments, "CONFIG", config.load_config(self.sb.config_path)):
            rc = delegate_end.resume(herd, "demo", "d1")
        self.assertEqual(rc, 0)
        self.assertFalse(ended_file.exists())
        repaired = assignments.find_assignment(session="s-1", state_dir=self.sb.state_dir)
        self.assertEqual(repaired["handle"]["address"], "t5")

    def test_inbox_off_watch_issues_watcher_check_github_off_and_watch_rules_domain_policy(self):
        self.sb.write_notes("demo", "## Boundary\nOwns `o/r` at .\n## Open\n- work `s-1`\n")
        self.sb.config_path.write_text(json.dumps({
            "notes_dir": str(self.sb.backlog_dir),
            "state_dir": str(self.sb.state_dir),
            "check_for_updates": False,
            "keep_running": [],
            "domains": {"demo": {"github": "off", "inbox": "off", "keep_running": ["demo"], "idle_hours": 6}},
        }))
        coord = {"address": "t1", "role": "coordinator", "domain": "demo", "session": "c1", "cwd": str(self.sb.root), "status": "idle"}
        sub_issues = self.sb.run_python(
            "import json, watch_issues\n"
            "from unittest import mock\n"
            f"coord = {coord!r}\n"
            "with mock.patch('watch_issues.inbox_state.saved_inbox', side_effect=AssertionError('should not read inbox')):\n"
            "    _, _, inbox_text = watch_issues.domain_watch_sources('demo', [coord], inbox_enabled=False)\n"
            "assert inbox_text == '', repr(inbox_text)\n"
        )
        self.assertEqual(sub_issues.returncode, 0, sub_issues.stdout + sub_issues.stderr)

        # watcher_check skips GitHub queries when domain sets github=off.
        herd = mock.MagicMock()
        herd.coordinator_of.return_value = coord
        herd.members_of.return_value = []
        with mock.patch.object(config, "CONFIG", config.load_config(self.sb.config_path)), \
             mock.patch.object(fleet, "WATCH_DIR", self.sb.state_dir / "watch"), \
             mock.patch("watcher_check.watcher_running", return_value=None), \
             mock.patch("watcher_check.open_pull_requests_named", side_effect=AssertionError("should not query gh")):
            entry = watcher_check.checked(herd, "demo", {}, {}, False, 100.0)
        self.assertEqual(entry["finding"], "nothing to watch")

        # watch_rules honors domain keep_running override even when global is empty.
        old_ts = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=40)
        herd.backlogs = {"demo": self.sb.backlog_dir / "demo-notes.md"}
        herd.files.return_value = mock.MagicMock(notes=herd.backlogs["demo"], later=self.sb.backlog_dir / "demo-later.md", stray=None)
        herd.members_of.return_value = [{"agent": {"status": "idle", "session": "s-1"}, "task": "t"}]
        notes_mock = mock.MagicMock(two_files=False)
        notes_mock.standing_rules.return_value = []
        with mock.patch.object(config, "CONFIG", config.load_config(self.sb.config_path)), \
             mock.patch("watch_rules.fleet.Fleet", return_value=herd), \
             mock.patch("watch_rules.backlog.Notes", return_value=notes_mock), \
             mock.patch("watch_rules.fleet.last_response", return_value=old_ts):
            lines = watch_rules.rule_lines("demo")
        self.assertEqual(lines, [])


if __name__ == "__main__":
    unittest.main()
