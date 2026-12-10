"""Tests for tightened config validation, config_ctl.py, instructions.md, and universal setup."""
from __future__ import annotations

import json
import os
import subprocess
import unittest
from pathlib import Path

from tests.helpers import COORD_SCRIPTS, ROOT, Sandbox, add_script_paths, make_terminal

add_script_paths()
import config  # noqa: E402


class TestConfigValidationAndPrecedence(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()

    def tearDown(self):
        self.sb.cleanup()

    def test_tightened_validation_rejects_bad_elements_flags_enums_ranges_and_profiles(self):
        bad_cases = [
            {"user_names": ["Sam", 123]},
            {"delegate_claude_args": ["--autocompact", "300000", "--session-id"]},
            {"delegate_claude_args": ["--resume=abc"]},
            {"delegate_claude_args": ["--bg"]},
            {"max_working_delegates": 0},
            {"max_working_delegates": 25},
            {"max_global_working_delegates": 0},
            {"max_global_working_delegates": 51},
            {"domains": {"writing": {"max_global_working_delegates": 4}}},
            {"idle_hours": 0},
            {"runtime": "bogus"},
            {"github": "maybe"},
            {"inbox": "never"},
            {"new_prs": "some"},
            {"domains": {"writing": {"new_prs": "some"}}},
            {"worktree_template": "/tmp/no-placeholder"},
            {"herdr": {"unknown_toggle": True}},
            {"herdr": {"split_inbox": "yes"}},
            {"active_profile": "missing"},
            {"domains": {"writing": {"runtime": "invalid"}}},
            {"domains": {"writing": {"unknown_key": 1}}},
        ]
        for payload in bad_cases:
            p = self.sb.root / "bad.json"
            p.write_text(json.dumps(payload))
            with self.assertRaises(ValueError, msg=f"expected ValueError for {payload}"):
                config.load_config(p)

    def test_a_domain_can_turn_off_new_pr_lines(self):
        p = self.sb.root / "new_prs.json"
        p.write_text(json.dumps({"domains": {"writing": {"new_prs": "none"}}}))
        loaded = config.load_config(p)
        self.assertEqual(config.effective_config("writing", base=loaded, config_path=p)["new_prs"], "none")
        self.assertEqual(config.effective_config("other", base=loaded, config_path=p)["new_prs"], "all")

    def test_effective_config_precedence_and_partial_herdr_merge(self):
        p = self.sb.root / "prec.json"
        p.write_text(json.dumps({
            "active_profile": "minimal",
            "max_working_delegates": 4,
            "herdr": {"split_inbox": False},
            "profiles": {
                "minimal": {
                    "max_working_delegates": 2,
                    "idle_hours": 12,
                    "herdr": {"pin_coordinator": False},
                    "delegate_env": {"A": "from-profile", "B": "from-profile"},
                }
            },
            "delegate_env": {"B": "from-top"},
            "domains": {
                "writing": {
                    "github": "off",
                    "max_working_delegates": 6,
                    "herdr": {"pin_coordinator": True},
                    "delegate_env": {"C": "from-domain"},
                }
            },
        }))
        loaded = config.load_config(p)
        glob = config.effective_config(base=loaded, config_path=p)
        self.assertEqual(glob["max_working_delegates"], 4)  # top beats profile
        self.assertEqual(glob["idle_hours"], 12)  # inherited from active_profile
        self.assertEqual(glob["herdr"], {"split_inbox": False, "pin_coordinator": False})
        self.assertEqual(glob["delegate_env"], {"A": "from-profile", "B": "from-top"})

        writing = config.effective_config("writing", base=loaded, config_path=p)
        self.assertEqual(writing["github"], "off")
        self.assertEqual(writing["max_working_delegates"], 6)
        self.assertEqual(writing["herdr"], {"split_inbox": False, "pin_coordinator": True})
        self.assertEqual(writing["delegate_env"], {"A": "from-profile", "B": "from-top", "C": "from-domain"})

        # Also test subprocess load (which uses DEFER_LOAD/load_config) AND config_ctl --show agree
        sub = self.sb.run_python(
            "import json, config; print(json.dumps(config.effective_config('writing')))",
            env_extra={"COORDINATOR_CONFIG": str(p)},
        )
        self.assertEqual(sub.returncode, 0, sub.stderr)
        sub_eff = json.loads(sub.stdout)
        self.assertEqual(sub_eff["herdr"], {"split_inbox": False, "pin_coordinator": True})

    def test_partial_herdr_override_matches_between_runtime_and_config_ctl_show(self):
        p = self.sb.root / "partial_herdr.json"
        p.write_text(json.dumps({
            "active_profile": "unpinned",
            "profiles": {
                "unpinned": {
                    "herdr": {"pin_coordinator": False},
                }
            },
            "herdr": {"split_inbox": False},
        }))
        runtime_proc = self.sb.run_python(
            "import json, config; print(json.dumps(config.effective_config()))",
            env_extra={"COORDINATOR_CONFIG": str(p)},
        )
        self.assertEqual(runtime_proc.returncode, 0, runtime_proc.stderr)
        runtime_herdr = json.loads(runtime_proc.stdout)["herdr"]

        show_proc = self.sb.run_script(
            COORD_SCRIPTS / "config_ctl.py", "--show", "--json", "--file", str(p),
        )
        self.assertEqual(show_proc.returncode, 0, show_proc.stdout + show_proc.stderr)
        shown_herdr = json.loads(show_proc.stdout)["effective"]["herdr"]

        self.assertEqual(runtime_herdr, {"split_inbox": False, "pin_coordinator": False})
        self.assertEqual(shown_herdr, runtime_herdr)


class TestConfigCtlAndCustomization(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()

    def tearDown(self):
        self.sb.cleanup()

    def test_config_ctl_detect_check_dry_run_set_unset_and_show(self):
        detect = self.sb.run_script(COORD_SCRIPTS / "config_ctl.py", "--detect")
        self.assertEqual(detect.returncode, 0, detect.stdout + detect.stderr)
        info = json.loads(detect.stdout)
        self.assertEqual(info["supported_runtimes"], ["auto", "herdr"])
        self.assertIn(info["recommended_runtime"], ("herdr", None))
        self.assertTrue(info["config_file"]["valid"])

        unsupported_rt = self.sb.run_script(COORD_SCRIPTS / "config_ctl.py", "--set", "runtime=tmux")
        self.assertEqual(unsupported_rt.returncode, 2)
        self.assertIn("must be one of auto, herdr", unsupported_rt.stderr)

        dry = self.sb.run_script(
            COORD_SCRIPTS / "config_ctl.py", "--set", "max_working_delegates=5", "herdr.split_inbox=false", "--dry-run"
        )
        self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
        self.assertIn('"max_working_delegates": 5', dry.stdout)
        self.assertNotIn("max_working_delegates", json.loads(self.sb.config_path.read_text()))

        apply_set = self.sb.run_script(
            COORD_SCRIPTS / "config_ctl.py", "--set", "max_working_delegates=5", "domains.writing.github=off"
        )
        self.assertEqual(apply_set.returncode, 0, apply_set.stdout + apply_set.stderr)
        raw = json.loads(self.sb.config_path.read_text())
        self.assertEqual(raw["max_working_delegates"], 5)
        self.assertEqual(raw["domains"], {"writing": {"github": "off"}})
        self.assertNotIn("notes_dir", raw)  # preserves overrides only

        bad_set = self.sb.run_script(COORD_SCRIPTS / "config_ctl.py", "--set", "max_working_delegates=99")
        self.assertEqual(bad_set.returncode, 2)
        self.assertEqual(json.loads(self.sb.config_path.read_text())["max_working_delegates"], 5)

        show = self.sb.run_script(COORD_SCRIPTS / "config_ctl.py", "--show", "--domain", "writing", "--json")
        self.assertEqual(show.returncode, 0, show.stdout + show.stderr)
        shown = json.loads(show.stdout)
        self.assertEqual(shown["effective"]["github"], "off")
        self.assertEqual(shown["effective"]["max_working_delegates"], 5)

        unset = self.sb.run_script(COORD_SCRIPTS / "config_ctl.py", "--unset", "domains.writing.github")
        self.assertEqual(unset.returncode, 0, unset.stdout + unset.stderr)
        self.assertNotIn("domains", json.loads(self.sb.config_path.read_text()))

        # Invalid existing config_file must NOT crash config_ctl --check on import!
        bad_file = self.sb.root / "broken.json"
        bad_file.write_text('{"runtime": "bogus"}')
        chk = self.sb.run_script(
            COORD_SCRIPTS / "config_ctl.py", "--check", env_extra={"COORDINATOR_CONFIG": str(bad_file)}
        )
        self.assertEqual(chk.returncode, 2)
        self.assertIn("INVALID", chk.stderr)

    def test_instructions_and_github_off_integration(self):
        instr = self.sb.root / "instructions.md"
        instr.write_text("- Always use `gt create` for PR branches.\n")
        self.sb.write_notes("demo", "# demo\n\n## Boundary\nOwns.\n\n## Standing yes\n\n## Open\n\n", "## Later\n\n## Done\n")

        res = self.sb.run_python("import resume; print(resume.resume_text('demo', '<status>'))")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Setup: runtime=auto", res.stdout)
        self.assertIn(f"User instructions ({instr}):", res.stdout)
        self.assertIn("gt create", res.stdout)

        # delegate_start includes instructions.md path in first_message
        work = self.sb.root / "wt"
        work.mkdir()
        brief = self.sb.root / "BRIEF.md"
        brief.write_text("# Brief\n\n## Report\n\n- `## Questions for the user`\n- `## Issues filed`\n- `## Findings`\n")
        run_log = self.sb.root / "hc_run.log"
        coord = make_terminal("t1", None, "demo", "done", role="coordinator")
        spawned = make_terminal("t2", "d1", "demo", "working")
        self.sb.write_stub("hc", f"""
case "$1" in
  ls)
    if [ -f "{self.sb.root}/up" ]; then
      echo '{{"terminals":[{{"address":"t1","agent":"claude-code","status":{{"state":"done"}}}},{{"address":"t2","agent":"claude-code","status":{{"state":"working"}}}}]}}'
    else
      echo '{{"terminals":[{{"address":"t1","agent":"claude-code","status":{{"state":"done"}}}}]}}'
    fi
    ;;
  get)
    if [ "$2" = "t1" ]; then echo '{json.dumps(coord)}'; else echo '{json.dumps(spawned)}'; fi ;;
  run)
    echo "$@" > "{run_log}"; touch "{self.sb.root}/up"; echo '{{"address":"t2"}}' ;;
esac
""")
        self.sb.write_stub("herdr-app", "echo '{}'\n")
        started = self.sb.run_script(
            COORD_SCRIPTS / "delegate_start.py", "d1", "--task", "task one", "--cwd", str(work),
            "--brief", str(brief), "--model", "sonnet",
            env_extra={"HC_TERMINAL_ID": "t1", "HOME": str(self.sb.root)},
        )
        self.assertEqual(started.returncode, 0, started.stdout + started.stderr)
        self.assertIn(f"Also follow the user's instructions in {instr}", run_log.read_text())

        # fleet_status skips GitHub completely when domains.demo.github = "off"
        cfg = json.loads(self.sb.config_path.read_text())
        cfg["domains"] = {"demo": {"github": "off", "inbox": "off"}}
        self.sb.config_path.write_text(json.dumps(cfg))
        gh_calls = self.sb.root / "gh_calls"
        self.sb.write_stub("gh", f'echo called >> "{gh_calls}"\nexit 1\n')
        terms = self.sb.root / "terms.json"
        terms.write_text(json.dumps([coord]))
        status = self.sb.run_script(
            COORD_SCRIPTS / "fleet_status.py", "demo", "--terminals", str(terms),
        )
        self.assertEqual(status.returncode, 0, status.stdout + status.stderr)
        self.assertFalse(gh_calls.exists())

    def test_install_sh_links_all_skills_and_succeeds_without_herdr(self):
        claude_dir = self.sb.root / "claude_skills"
        agents_dir = self.sb.root / "agents_skills"
        min_bin = self.sb.root / "min_bin"
        min_bin.mkdir()
        for tool in ("git", "python3"):
            p = subprocess.run(["which", tool], check=True, capture_output=True, text=True).stdout.strip()
            os.symlink(p, min_bin / tool)
        (min_bin / "claude").write_text("#!/bin/sh\necho 2.1.335\n")
        (min_bin / "claude").chmod(0o755)
        env = {
            "PATH": f"{min_bin}:/usr/bin:/bin",
            "CLAUDE_SKILLS_DIR": str(claude_dir),
            "AGENTS_SKILLS_DIR": str(agents_dir),
            "COORDINATOR_CONFIG": str(self.sb.config_path),
        }
        res = subprocess.run([str(ROOT / "install.sh")], capture_output=True, text=True, env=env)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        for skill in ("coordinator", "coordinator-setup", "fleet-sweep", "meta-coordinator"):
            self.assertTrue((claude_dir / skill).is_symlink())
            self.assertTrue((agents_dir / skill).is_symlink())
        self.assertIn("required to start delegates", res.stdout)

    def test_coordinator_restart_start_honors_herdr_pin_and_split_inbox(self):
        cfg = json.loads(self.sb.config_path.read_text())
        cfg["herdr"] = {"pin_coordinator": False, "split_inbox": False}
        self.sb.config_path.write_text(json.dumps(cfg))
        self.sb.write_notes("demo", "# demo\n\n## Boundary\nOwns.\n\n## Open\n\n", "## Later\n\n## Done\n")
        cwd = self.sb.root / "repo"
        cwd.mkdir()
        run_log = self.sb.root / "hc_start.log"
        app_log = self.sb.root / "herdr_app.log"
        app_log.write_text("")
        started_term = {
            "address": "t9", "name": None, "cwd": str(cwd),
            "labels": {"fleet.role": "coordinator", "fleet.domain": "demo", "inbox.session": "sess-c9", "herdr.space": "sp1", "herdr.tab": "tb1"},
            "status": {"state": "idle", "app": "claude-code"}, "foreground": {"pid": 3001, "argv": ["claude"]}, "turn": 1,
        }
        self.sb.write_stub("hc", f"""
case "$1" in
  ls)
    if [ -f "{self.sb.root}/started" ]; then
      echo '{{"terminals":[{{"address":"t9","agent":"claude-code","status":{{"state":"idle"}}}}]}}'
    else
      echo '{{"terminals":[]}}'
    fi ;;
  get) echo '{json.dumps(started_term)}' ;;
  run) echo "$@" > "{run_log}"; touch "{self.sb.root}/started"; echo '{{"address":"t9"}}' ;;
esac
""")
        self.sb.write_stub("herdr-app", f'echo "$@" >> "{app_log}"\necho "{{}}"\n')
        res = self.sb.run_script(
            COORD_SCRIPTS / "coordinator_restart.py", "start", "demo", "--cwd", str(cwd), "--space", "sp1",
            env_extra={"HOME": str(self.sb.root)},
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("herdr.pinned", run_log.read_text())
        self.assertNotIn("pane.split", app_log.read_text())


if __name__ == "__main__":
    unittest.main()
