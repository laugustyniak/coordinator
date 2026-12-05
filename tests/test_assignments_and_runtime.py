"""Tests for durable assignment records, Runtime seam, and fail-closed sweep."""
from __future__ import annotations

import json
import os
import subprocess
import unittest
from pathlib import Path

from tests.helpers import COORD_SCRIPTS, ROOT, SWEEP_SCRIPTS, Sandbox, add_script_paths, make_terminal

add_script_paths()
import assignments  # noqa: E402
import fleet  # noqa: E402
import watch_cache  # noqa: E402


class TestAssignmentsAndRuntime(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()
        self.sb.write_backlog("demo", "# demo\n\n## Boundary\nOwns.\n\n## Standing yes\n\n## Open\n\n## Done\n")

    def tearDown(self):
        self.sb.cleanup()

    def test_assignment_crud_and_lookup(self):
        path = assignments.save_assignment({
            "name": "d1",
            "domain": "demo",
            "session": "sess-1111",
            "cwd": "/tmp/wt1",
            "runtime": "herdr",
            "task": "fix bug",
            "brief": "/tmp/BRIEF.md",
            "model": "sonnet",
            "effort": "medium",
            "tab_label": "demo [fix bug]",
            "handle": {"address": "t9", "space": "sp1"},
        }, state_dir=self.sb.state_dir)
        self.assertTrue(path.is_file())
        records = assignments.load_assignments("demo", state_dir=self.sb.state_dir)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["version"], 1)
        self.assertEqual(assignments.find_assignment(session="sess-1111", state_dir=self.sb.state_dir)["task"], "fix bug")
        self.assertEqual(assignments.find_assignment(name="d1", state_dir=self.sb.state_dir)["session"], "sess-1111")
        self.assertEqual(assignments.find_assignment(address="t9", state_dir=self.sb.state_dir)["name"], "d1")
        self.assertTrue(assignments.remove_assignment("sess-1111", state_dir=self.sb.state_dir))
        self.assertEqual(assignments.load_assignments(state_dir=self.sb.state_dir), [])

    def test_overlay_assignments_authoritative_without_breaking_legacy_terminals(self):
        assignments.save_assignment({
            "name": "d1",
            "domain": "demo",
            "session": "sess-aaa",
            "cwd": "/tmp/wt",
            "runtime": "herdr",
            "task": "from record",
            "brief": "/tmp/record/BRIEF.md",
            "model": "opus",
            "effort": "high",
            "handle": {"address": "t2"},
        }, state_dir=self.sb.state_dir)
        agents = [
            {
                "address": "t1", "name": None, "domain": "demo", "role": "coordinator",
                "session": "sess-coord", "runtime": "herdr", "task": None, "brief": None, "tab_label": "",
            },
            {
                "address": "t2", "name": "d1", "domain": None, "role": None,
                "session": "sess-aaa", "runtime": "herdr", "task": "stale", "brief": None, "tab_label": "",
            },
            {
                "address": "t3", "name": "legacy", "domain": "demo", "role": None,
                "session": "sess-legacy", "runtime": "herdr", "task": "legacy task", "brief": None, "tab_label": "",
            },
        ]
        overlaid = fleet.overlay_assignments(agents, state_dir=self.sb.state_dir)
        self.assertEqual(overlaid[0]["role"], "coordinator")
        self.assertEqual(overlaid[1]["domain"], "demo")
        self.assertEqual(overlaid[1]["task"], "from record")
        self.assertEqual(overlaid[1]["brief"], "/tmp/record/BRIEF.md")
        self.assertTrue(overlaid[1]["by_record"])
        self.assertEqual(overlaid[2]["task"], "legacy task")
        self.assertFalse(overlaid[2].get("by_record", False))

        # Reused terminal address with empty or different session ID must NOT steal assignment ownership
        reused = [
            {"address": "t2", "name": "new-empty", "domain": None, "role": None, "session": "", "runtime": "herdr", "tab_label": ""},
            {"address": "t2", "name": "new-other", "domain": None, "role": None, "session": "sess-bbb", "runtime": "herdr", "tab_label": ""},
        ]
        checked = fleet.overlay_assignments(reused, state_dir=self.sb.state_dir)
        self.assertIsNone(checked[0]["domain"])
        self.assertEqual(checked[0]["session"], "")
        self.assertIsNone(checked[1]["domain"])
        self.assertEqual(checked[1]["session"], "sess-bbb")

    def test_watch_cache_uses_shared_reconciliation(self):
        assignments.save_assignment({
            "name": "d1",
            "domain": "demo",
            "session": "sess-watch-1",
            "cwd": "/tmp/wt",
            "runtime": "herdr",
            "task": "watch task",
            "brief": "/tmp/watch/BRIEF.md",
            "handle": {"address": "t2"},
        }, state_dir=self.sb.state_dir)
        unlabelled = make_terminal("t2", "d1", "stale-domain", "done")
        unlabelled["labels"].pop("fleet.domain", None)
        unlabelled["labels"]["fleet.session"] = "sess-watch-1"
        self.sb.write_stub("hc", f"""
case "$1" in
  ls) echo '{{"terminals":[{{"address":"t2","agent":"claude-code","status":{{"state":"done"}}}}]}}' ;;
  get) echo '{json.dumps(unlabelled)}' ;;
esac
""")
        res = self.sb.run_python(
            "import watch_cache; print(watch_cache.AgentCache().load()[0])"
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        res_json = self.sb.run_python(
            "import json, fleet, watch_cache\n"
            "print(json.dumps({'cache': watch_cache.AgentCache().load(), 'fleet': fleet.load_agents()}))"
        )
        self.assertEqual(res_json.returncode, 0, res_json.stderr)
        data = json.loads(res_json.stdout)
        self.assertEqual(data["cache"][0]["domain"], "demo")
        self.assertEqual(data["cache"][0]["brief"], "/tmp/watch/BRIEF.md")
        self.assertEqual(data["cache"][0]["domain"], data["fleet"][0]["domain"])
        self.assertEqual(data["cache"][0]["brief"], data["fleet"][0]["brief"])

    def test_delegate_start_end_rollback_and_resume_lifecycle_uses_assignments(self):
        work = self.sb.root / "wt"
        work.mkdir()
        brief = self.sb.root / "BRIEF.md"
        brief.write_text("# Brief\n\n## Report\n\n- `## Questions for the user`\n- `## Issues filed`\n- `## Findings`\n")
        coord = make_terminal("t1", None, "demo", "done", role="coordinator")
        spawned = make_terminal("t2", "d1", "demo", "working")
        spawned["foreground"] = {"pid": 2000, "argv": ["claude"]}
        # Clear labels on t2 after spawn so delegate_end must rely on the durable assignment record!
        unlabelled_done = {
            "address": "t2", "name": "d1", "cwd": str(work), "labels": {"herdr.space": "sp1"},
            "status": {"state": "done", "app": "claude-code"}, "foreground": {"pid": 2000, "argv": ["claude"]}, "turn": 1,
        }
        resumed = make_terminal("t3", "d1", "demo", "working")

        hc_script = f"""
case "$1" in
  ls)
    if [ -f "{self.sb.root}/ended" ] && [ ! -f "{self.sb.root}/resumed" ]; then
      echo '{{"terminals":[{{"address":"t1","agent":"claude-code","status":{{"state":"done"}}}}]}}'
    elif [ -f "{self.sb.root}/resumed" ]; then
      echo '{{"terminals":[{{"address":"t1","agent":"claude-code","status":{{"state":"done"}}}},{{"address":"t3","agent":"claude-code","status":{{"state":"working"}}}}]}}'
    elif [ -f "{self.sb.root}/up" ]; then
      echo '{{"terminals":[{{"address":"t1","agent":"claude-code","status":{{"state":"done"}}}},{{"address":"t2","agent":"claude-code","status":{{"state":"done"}}}}]}}'
    else
      echo '{{"terminals":[{{"address":"t1","agent":"claude-code","status":{{"state":"done"}}}}]}}'
    fi
    ;;
  get)
    if [ "$2" = "t1" ]; then echo '{json.dumps(coord)}'
    elif [ "$2" = "t2" ] && [ -f "{self.sb.root}/done_mode" ]; then echo '{json.dumps(unlabelled_done)}'
    elif [ "$2" = "t2" ]; then echo '{json.dumps(spawned)}'
    else echo '{json.dumps(resumed)}'
    fi
    ;;
  run)
    if [ -f "{self.sb.root}/ended" ]; then
      touch "{self.sb.root}/resumed"
      echo '{{"address":"t3"}}'
    else
      touch "{self.sb.root}/up"
      echo '{{"address":"t2"}}'
    fi
    ;;
  read) echo "ready" ;;
  kill) ;;
  rm)
    if [ -f "{self.sb.root}/fail_rm" ]; then echo "rm failed" >&2; exit 1; fi
    touch "{self.sb.root}/ended"; echo '{{}}' ;;
esac
"""
        self.sb.write_stub("hc", hc_script)
        self.sb.write_stub("herdr-app", "echo '{}'\n")

        start = self.sb.run_script(
            COORD_SCRIPTS / "delegate_start.py", "d1", "--task", "task one", "--cwd", str(work),
            "--brief", str(brief), "--model", "sonnet", "--effort", "high",
            env_extra={"HC_TERMINAL_ID": "t1", "HOME": str(self.sb.root)},
        )
        self.assertEqual(start.returncode, 0, start.stdout + start.stderr)
        records = assignments.load_assignments("demo", state_dir=self.sb.state_dir)
        self.assertEqual(len(records), 1)
        sess_id = records[0]["session"]
        self.assertEqual(records[0]["model"], "sonnet")
        self.assertEqual(records[0]["effort"], "high")
        self.assertEqual(records[0]["brief"], str(brief.resolve()))

        # Simulate rm failure while session still runs: assignment stays, ended record rolled back
        (self.sb.root / "done_mode").write_text("1")
        (self.sb.root / "fail_rm").write_text("1")
        # Map pid 2000 (t2 only) so session_of finds sess_id
        sess_dir = self.sb.root / ".claude" / "sessions"
        sess_dir.mkdir(parents=True)
        (sess_dir / "2000.json").write_text(json.dumps({"sessionId": sess_id}))

        failed_end = self.sb.run_script(
            COORD_SCRIPTS / "delegate_end.py", "d1", "--now",
            env_extra={"HC_TERMINAL_ID": "t1", "HOME": str(self.sb.root)},
        )
        self.assertEqual(failed_end.returncode, 2)
        self.assertEqual(len(assignments.load_assignments("demo", state_dir=self.sb.state_dir)), 1)
        self.assertFalse((self.sb.state_dir / "ended" / f"{sess_id}.json").exists())

        # Now let stop succeed: assignment removed, ended record carries model/effort/brief from assignment
        (self.sb.root / "fail_rm").unlink()
        ended = self.sb.run_script(
            COORD_SCRIPTS / "delegate_end.py", "d1", "--now",
            env_extra={"HC_TERMINAL_ID": "t1", "HOME": str(self.sb.root)},
        )
        self.assertEqual(ended.returncode, 0, ended.stdout + ended.stderr)
        self.assertEqual(assignments.load_assignments("demo", state_dir=self.sb.state_dir), [])
        ended_json = json.loads((self.sb.state_dir / "ended" / f"{sess_id}.json").read_text())
        self.assertEqual(ended_json["model"], "sonnet")
        self.assertEqual(ended_json["effort"], "high")
        self.assertEqual(ended_json["brief"], str(brief.resolve()))

        # Resume restores durable assignment and removes ended record
        resumed_cmd = self.sb.run_script(
            COORD_SCRIPTS / "delegate_end.py", "--resume", "d1",
            env_extra={"HC_TERMINAL_ID": "t1", "HOME": str(self.sb.root)},
        )
        self.assertEqual(resumed_cmd.returncode, 0, resumed_cmd.stdout + resumed_cmd.stderr)
        self.assertFalse((self.sb.state_dir / "ended" / f"{sess_id}.json").exists())
        restored = assignments.load_assignments("demo", state_dir=self.sb.state_dir)
        self.assertEqual(len(restored), 1)
        self.assertEqual(restored[0]["handle"]["address"], "t3")

    def test_delegate_cap_honors_domain_override_and_routes_send(self):
        cfg = json.loads(self.sb.config_path.read_text())
        cfg["max_working_delegates"] = 4
        cfg["domains"] = {"demo": {"max_working_delegates": 2}}
        self.sb.config_path.write_text(json.dumps(cfg))
        send_log = self.sb.root / "send.log"
        self.sb.write_stub("hc", f'echo "$@" >> "{send_log}"\necho "{{\\"ok\\":true}}"\n')

        terms = [
            make_terminal("t1", None, "demo", "done", role="coordinator"),
            make_terminal("t2", "d1", "demo", "working"),
            make_terminal("t3", "d2", "demo", "done"),
        ]
        tf = self.sb.root / "terms.json"
        tf.write_text(json.dumps(terms))

        ok = self.sb.run_script(
            COORD_SCRIPTS / "delegate_cap.py", "--domain", "demo", "--to", "d2", "--send", "next task", "--terminals", str(tf),
        )
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertIn("1 of 2 working", ok.stdout)
        self.assertIn("t3 next task", send_log.read_text())

        terms[2]["status"]["state"] = "working"
        tf.write_text(json.dumps(terms))
        refused = self.sb.run_script(
            COORD_SCRIPTS / "delegate_cap.py", "--domain", "demo", "--terminals", str(tf),
        )
        self.assertEqual(refused.returncode, 1)
        self.assertIn("2 of 2 working", refused.stdout)

    def test_sweep_without_hc_succeeds_protects_non_herdr_records_and_fails_closed_when_hc_errors(self):
        repo = self.sb.root / "repo"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@e.com"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
        (repo / "README.md").write_text("base\n")
        subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

        wt_root = self.sb.root / "worktrees" / "repo"
        wt_root.mkdir(parents=True)
        wt_ext = wt_root / "ext-task"
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "feat-ext", str(wt_ext), "main"], check=True)
        assignments.save_assignment({
            "name": "ext-1",
            "domain": "demo",
            "session": "sess-ext-1",
            "cwd": str(wt_ext),
            "runtime": "claude-bg",
            "task": "external work",
        }, state_dir=self.sb.state_dir)

        # Build isolated PATH without hc
        no_hc_bin = self.sb.root / "nohc_bin"
        no_hc_bin.mkdir()
        git_bin = subprocess.run(["which", "git"], check=True, capture_output=True, text=True).stdout.strip()
        os.symlink(git_bin, no_hc_bin / "git")
        (no_hc_bin / "gh").write_text('#!/bin/sh\necho \'[{"headRefName":"feat-ext","headRefOid":"abc","state":"MERGED","number":5,"mergedAt":"2026-12-01T00:00:00Z"}]\'\n')
        (no_hc_bin / "gh").chmod(0o755)
        (no_hc_bin / "lsof").write_text("#!/bin/sh\nexit 0\n")
        (no_hc_bin / "lsof").chmod(0o755)

        env_no_hc = {"PATH": f"{no_hc_bin}:/usr/bin:/bin", "COORDINATOR_CONFIG": str(self.sb.config_path)}
        rep = subprocess.run(
            [os.sys.executable, str(SWEEP_SCRIPTS / "sweep.py"), "report", str(repo), "--no-sizes"],
            capture_output=True, text=True, env=env_no_hc, cwd=str(self.sb.root),
        )
        self.assertEqual(rep.returncode, 0, rep.stdout + rep.stderr)
        self.assertIn("KEEP", rep.stdout)
        self.assertIn("session ext-1", rep.stdout)
        rem = subprocess.run(
            [os.sys.executable, str(SWEEP_SCRIPTS / "sweep.py"), "remove", str(wt_ext)],
            capture_output=True, text=True, env=env_no_hc, cwd=str(self.sb.root),
        )
        self.assertEqual(rem.returncode, 1)
        self.assertIn("still runs here", rem.stderr)

        # When hc IS on PATH and fails OR returns malformed {}, fail closed!
        (no_hc_bin / "hc").write_text('#!/bin/sh\necho "{}"\n')
        (no_hc_bin / "hc").chmod(0o755)
        rep_bad_json = subprocess.run(
            [os.sys.executable, str(SWEEP_SCRIPTS / "sweep.py"), "report", str(repo), "--no-sizes"],
            capture_output=True, text=True, env=env_no_hc, cwd=str(self.sb.root),
        )
        self.assertEqual(rep_bad_json.returncode, 1)
        self.assertIn("refused:", rep_bad_json.stderr)

        (no_hc_bin / "hc").write_text("#!/bin/sh\nexit 1\n")
        rep_fail = subprocess.run(
            [os.sys.executable, str(SWEEP_SCRIPTS / "sweep.py"), "report", str(repo), "--no-sizes"],
            capture_output=True, text=True, env=env_no_hc, cwd=str(self.sb.root),
        )
        self.assertEqual(rep_fail.returncode, 1)
        self.assertIn("refused:", rep_fail.stderr)

        # Corrupt delegate assignment JSON also causes sweep report and remove to fail closed!
        (no_hc_bin / "hc").unlink()
        (self.sb.state_dir / "delegates" / "corrupt.json").write_text("{not valid json")
        rep_corrupt = subprocess.run(
            [os.sys.executable, str(SWEEP_SCRIPTS / "sweep.py"), "report", str(repo), "--no-sizes"],
            capture_output=True, text=True, env=env_no_hc, cwd=str(self.sb.root),
        )
        self.assertEqual(rep_corrupt.returncode, 1)
        self.assertIn("refused:", rep_corrupt.stderr)
        rem_corrupt = subprocess.run(
            [os.sys.executable, str(SWEEP_SCRIPTS / "sweep.py"), "remove", str(wt_ext)],
            capture_output=True, text=True, env=env_no_hc, cwd=str(self.sb.root),
        )
        self.assertEqual(rem_corrupt.returncode, 1)
        self.assertIn("refused:", rem_corrupt.stderr)

    def test_sweep_ignores_txt_fd_and_parent_dir_worktree_template(self):
        cfg = json.loads(self.sb.config_path.read_text())
        cfg["worktree_template"] = "<parent>/<name>"
        self.sb.config_path.write_text(json.dumps(cfg))

        repo = self.sb.root / "repo"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@e.com"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
        (repo / "README.md").write_text("base\n")
        subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

        real_root = Path(os.path.realpath(self.sb.root))
        sibling_missing = real_root / "sibling-app" / "cwd-gone"
        missing_txt = real_root / "worktrees" / "repo" / "gone-wt" / "bin" / "tool"
        gone_wt_cwd = real_root / "worktrees" / "repo" / "gone-wt"
        self.sb.write_stub("hc", 'echo \'{"terminals":[]}\'\n')
        self.sb.write_stub("lsof", f"""cat <<'EOF'
p101
csibling
fcwd
n{sibling_missing}
p102
ctxtproc
ftxt
n{missing_txt}
p103
cworktreeproc
fcwd
n{gone_wt_cwd}
EOF
""")
        rep = self.sb.run_script(SWEEP_SCRIPTS / "sweep.py", "report", str(repo), "--no-sizes")
        self.assertEqual(rep.returncode, 0, rep.stdout + rep.stderr)
        self.assertNotIn("101 sibling", rep.stdout)
        self.assertNotIn("102 txtproc", rep.stdout)
        self.assertIn("SAFE  process 103 worktreeproc", rep.stdout)


if __name__ == "__main__":
    unittest.main()
