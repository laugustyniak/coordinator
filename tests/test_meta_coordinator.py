"""Tests for Step 2 meta-coordinator features: global delegate cap, --parent start/restart, and /meta-coordinator skill."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from tests.helpers import COORD_SCRIPTS, ROOT, Sandbox, make_terminal


class TestMetaCoordinator(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()
        self.sb.write_backlog("alpha", "# alpha\n\n## Boundary\nOwns.\n\n## Standing yes\n\n## Open\n\n## Done\n")
        self.sb.write_backlog("beta", "# beta\n\n## Boundary\nOwns.\n\n## Standing yes\n\n## Open\n\n## Done\n")

    def tearDown(self):
        self.sb.cleanup()

    def test_global_delegate_cap_default_4_enforcement_and_override(self):
        terms = [
            make_terminal("t1", None, "alpha", "done", role="coordinator"),
            make_terminal("t2", "a1", "alpha", "working"),
            make_terminal("t3", "a2", "alpha", "working"),
            make_terminal("t4", None, "beta", "done", role="coordinator"),
            make_terminal("t5", "b1", "beta", "working"),
            make_terminal("t6", "b2", "beta", "working"),
            make_terminal("t7", "b3", "beta", "done"),
        ]
        tf = self.sb.root / "terms.json"
        tf.write_text(json.dumps(terms))

        # 2 in alpha + 2 in beta = 4 globally (under beta's per-domain cap 3, at global cap 4) -> REFUSED
        refused = self.sb.run_script(
            COORD_SCRIPTS / "delegate_cap.py", "--domain", "beta", "--terminals", str(tf),
            env_extra={"HC_TERMINAL_ID": "t4"},
        )
        self.assertEqual(refused.returncode, 1, refused.stdout + refused.stderr)
        self.assertIn("REFUSED", refused.stdout)
        self.assertIn("4 of 4 working globally (2 of 3 in beta)", refused.stdout)

        # Follow-up send to an already-working delegate still succeeds at global cap
        send_log = self.sb.root / "sends.log"
        self.sb.write_stub("hc", f'echo "$@" >> "{send_log}"\necho "{{\\"ok\\":true}}"\n')
        follow_up = self.sb.run_script(
            COORD_SCRIPTS / "delegate_cap.py", "--domain", "beta", "--to", "b1", "--send", "ping", "--terminals", str(tf),
            env_extra={"HC_TERMINAL_ID": "t4"},
        )
        self.assertEqual(follow_up.returncode, 0, follow_up.stdout + follow_up.stderr)
        self.assertIn("t5 ping", send_log.read_text())

        # Raising max_global_working_delegates via config_ctl allows starting b3
        cfg_up = self.sb.run_script(COORD_SCRIPTS / "config_ctl.py", "--set", "max_global_working_delegates=6")
        self.assertEqual(cfg_up.returncode, 0, cfg_up.stdout + cfg_up.stderr)
        allowed = self.sb.run_script(
            COORD_SCRIPTS / "delegate_cap.py", "--domain", "beta", "--terminals", str(tf),
            env_extra={"HC_TERMINAL_ID": "t4"},
        )
        self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)
        self.assertIn("ALLOWED  coordinator-beta: 2 of 3 working (4 of 6 globally)", allowed.stdout)

        # resume.py Setup line surfaces global_cap
        setup_res = self.sb.run_python("import resume; print(resume.active_setup_block('beta'))")
        self.assertEqual(setup_res.returncode, 0, setup_res.stderr)
        self.assertIn("global_cap=6", setup_res.stdout)

    def test_coordinator_restart_start_and_restart_preserve_fleet_parent_and_omit_pin(self):
        cwd = self.sb.root / "repo"
        cwd.mkdir()
        sess_dir = self.sb.root / ".claude" / "sessions"
        sess_dir.mkdir(parents=True)
        (sess_dir / "5001.json").write_text(json.dumps({"sessionId": "sess-child-1"}))
        (sess_dir / "5002.json").write_text(json.dumps({"sessionId": "sess-child-2"}))

        started_term = make_terminal("t9", None, "alpha", "idle", role="coordinator")
        started_term["cwd"] = str(cwd)
        started_term["foreground"] = {"pid": 5001, "argv": ["claude"]}
        started_term["labels"].update({"fleet.parent": "t0", "herdr.tab": "tb9"})

        ended_term = dict(started_term, state="ended", foreground={"pid": 5001, "argv": ["zsh"]})
        restarted_term = make_terminal("t10", None, "alpha", "idle", role="coordinator")
        restarted_term["cwd"] = str(cwd)
        restarted_term["foreground"] = {"pid": 5002, "argv": ["claude"]}
        restarted_term["labels"].update({"fleet.parent": "t0", "herdr.tab": "tb9"})

        run_log = self.sb.root / "hc_run.log"
        label_log = self.sb.root / "hc_label.log"
        self.sb.write_stub("hc", f"""
case "$1" in
  ls)
    if [ -f "{self.sb.root}/restarted" ]; then
      echo '{{"terminals":[{{"address":"t10","agent":"claude-code","status":{{"state":"idle"}}}}]}}'
    elif [ -f "{self.sb.root}/exited" ]; then
      echo '{{"terminals":[]}}'
    elif [ -f "{self.sb.root}/started" ]; then
      echo '{{"terminals":[{{"address":"t9","agent":"claude-code","status":{{"state":"idle"}}}}]}}'
    else
      echo '{{"terminals":[]}}'
    fi ;;
  get)
    if [ "$2" = "t10" ]; then
      echo '{json.dumps(restarted_term)}'
    elif [ -f "{self.sb.root}/exited" ]; then
      echo '{json.dumps(ended_term)}'
    else
      echo '{json.dumps(started_term)}'
    fi ;;
  read)
    if [ -f "{self.sb.root}/typed" ]; then
      printf '────────────────────────────────\n❯ /exit\n────────────────────────────────\n'
    else
      printf '❯ ask\n⏺ ready for restart\n────────────────────────────────\n❯\n────────────────────────────────\n'
    fi ;;
  keys)
    case " $* " in
      *" enter "*) touch "{self.sb.root}/exited" ;;
      *) touch "{self.sb.root}/typed" ;;
    esac ;;
  run)
    echo "$@" >> "{run_log}"
    if [ -f "{self.sb.root}/exited" ]; then
      touch "{self.sb.root}/restarted"
      echo '{{"address":"t10"}}'
    else
      touch "{self.sb.root}/started"
      echo '{{"address":"t9"}}'
    fi ;;
  label)
    echo "$@" >> "{label_log}" ;;
  rm) ;;
esac
""")
        self.sb.write_stub("herdr-app", "echo '{}'\n")

        # Invalid --parent rejected cleanly
        bad_parent = self.sb.run_script(
            COORD_SCRIPTS / "coordinator_restart.py", "start", "alpha", "--cwd", str(cwd), "--space", "sp1",
            "--parent", "t0=bad", env_extra={"HOME": str(self.sb.root)},
        )
        self.assertEqual(bad_parent.returncode, 2)
        self.assertIn("invalid parent terminal address", bad_parent.stderr)

        # start --parent t0 sets fleet.parent=t0 and omits herdr.pinned
        res_start = self.sb.run_script(
            COORD_SCRIPTS / "coordinator_restart.py", "start", "alpha", "--cwd", str(cwd), "--space", "sp1",
            "--parent", "t0", env_extra={"HOME": str(self.sb.root)},
        )
        self.assertEqual(res_start.returncode, 0, res_start.stdout + res_start.stderr)
        first_run = run_log.read_text()
        self.assertIn("--label fleet.parent=t0", first_run)
        self.assertRegex(first_run, r"--label coordinator\.tab-request=[0-9a-f]{12}:Alpha ")
        self.assertNotIn("herdr.pinned", first_run)

        # restart across ended terminal carries fleet.parent=t0 without pinning
        run_log.write_text("")
        res_restart = self.sb.run_script(
            COORD_SCRIPTS / "coordinator_restart.py", "restart", "alpha",
            env_extra={"HOME": str(self.sb.root)},
        )
        self.assertEqual(res_restart.returncode, 0, res_restart.stdout + res_restart.stderr)
        second_run = run_log.read_text()
        self.assertIn("--label fleet.parent=t0", second_run)
        self.assertNotIn("herdr.pinned", second_run)

    def test_meta_coordinator_skill_and_token_ceilings(self):
        meta_skill = ROOT / "skills" / "meta-coordinator" / "SKILL.md"
        self.assertTrue(meta_skill.is_file())
        self.assertLessEqual(meta_skill.stat().st_size, 20_000)
        for p in (
            COORD_SCRIPTS / "coordinator_restart.py",
            COORD_SCRIPTS / "coordinator_claim.py",
            COORD_SCRIPTS / "config.py",
            COORD_SCRIPTS / "delegate_cap.py",
            ROOT / "skills" / "coordinator" / "SKILL.md",
            ROOT / "herdr" / "mods" / "coordinator-agents" / "grouping.js",
        ):
            self.assertLessEqual(p.stat().st_size, 20_000, f"{p} exceeds 5000 tokens (20000 bytes)")

    def test_claim_names_unnamed_tab_preserves_explicit_tab_and_respects_parent(self):
        run_log = self.sb.root / "claim.log"
        term_get = self.sb.root / "hc_get.json"
        self.sb.write_stub("hc", (
            f'cmd="$1"; shift\n'
            f'if [ "$cmd" = "get" ]; then cat "{term_get}"; exit 0; fi\n'
            f'echo "hc $cmd $*" >> "{run_log}"\n'
        ))
        self.sb.write_stub("herdr-app", f'echo "herdr-app $*" >> "{run_log}"\n')

        term_get.write_text(json.dumps({"address": "t1", "labels": {"where": "Work / Claude Code"}}))
        res1 = self.sb.run_script(
            COORD_SCRIPTS / "coordinator_restart.py", "claim", "web-app",
            env_extra={"HOME": str(self.sb.root), "HC_TERMINAL_ID": "t1"},
        )
        self.assertEqual(res1.returncode, 0, res1.stdout + res1.stderr)
        log1 = run_log.read_text()
        self.assertRegex(log1, r"hc label t1 fleet\.role=coordinator fleet\.domain=web-app inbox\.title=Web App "
                               r"herdr\.pinned=1 coordinator\.tab-request=[0-9a-f]{12}:Web App\n")
        self.assertNotIn("herdr-app", log1)

        run_log.write_text("")
        term_get.write_text(json.dumps({"address": "t1", "labels": {"where": "Work / Custom Workspace"}}))
        res2 = self.sb.run_script(
            COORD_SCRIPTS / "coordinator_restart.py", "claim", "web-app", "--pin",
            env_extra={"HOME": str(self.sb.root), "HC_TERMINAL_ID": "t1"},
        )
        self.assertEqual(res2.returncode, 0, res2.stdout + res2.stderr)
        log2 = run_log.read_text()
        self.assertNotIn("tab-request", log2)
        self.assertIn("inbox.title=Custom Workspace", log2)
        self.assertIn("herdr.pinned=1", log2)

        run_log.write_text("")
        res_named = self.sb.run_script(
            COORD_SCRIPTS / "coordinator_restart.py", "claim", "web-app", "--name", "Front End",
            env_extra={"HOME": str(self.sb.root), "HC_TERMINAL_ID": "t1"},
        )
        self.assertEqual(res_named.returncode, 0, res_named.stdout + res_named.stderr)
        self.assertRegex(run_log.read_text(), r"inbox\.title=Front End .*coordinator\.tab-request=[0-9a-f]{12}:Front End\n")

        run_log.write_text("")
        term_get.write_text(json.dumps({"address": "t1", "labels": {"fleet.parent": "t0", "where": "Work / 2"}}))
        res3 = self.sb.run_script(
            COORD_SCRIPTS / "coordinator_restart.py", "claim", "api", "--pin",
            env_extra={"HOME": str(self.sb.root), "HC_TERMINAL_ID": "t1"},
        )
        self.assertEqual(res3.returncode, 0, res3.stdout + res3.stderr)
        log3 = run_log.read_text()
        self.assertRegex(log3, r"coordinator\.tab-request=[0-9a-f]{12}:Api\n")
        self.assertIn("inbox.title=Api", log3)
        self.assertNotIn("herdr.pinned", log3)

        run_log.write_text("")
        term_get.write_text(json.dumps({"address": "t1", "labels": {}}))
        res_unshown = self.sb.run_script(
            COORD_SCRIPTS / "coordinator_restart.py", "claim", "web-app",
            env_extra={"HOME": str(self.sb.root), "HC_TERMINAL_ID": "t1"},
        )
        self.assertEqual(res_unshown.returncode, 0, res_unshown.stdout + res_unshown.stderr)
        self.assertNotIn("tab-request", run_log.read_text())

        run_log.write_text("")
        res_named_unshown = self.sb.run_script(
            COORD_SCRIPTS / "coordinator_restart.py", "claim", "web-app", "--name", "Front End",
            env_extra={"HOME": str(self.sb.root), "HC_TERMINAL_ID": "t1"},
        )
        self.assertEqual(res_named_unshown.returncode, 0, res_named_unshown.stdout + res_named_unshown.stderr)
        self.assertRegex(run_log.read_text(), r"coordinator\.tab-request=[0-9a-f]{12}:Front End\n")

        run_log.write_text("")
        term_get.write_text(json.dumps({"address": "t1", "labels": {
            "where": "Work / 1", "coordinator.tab-request": "abc123:Front End"}}))
        res_pending = self.sb.run_script(
            COORD_SCRIPTS / "coordinator_restart.py", "claim", "web-app",
            env_extra={"HOME": str(self.sb.root), "HC_TERMINAL_ID": "t1"},
        )
        self.assertEqual(res_pending.returncode, 0, res_pending.stdout + res_pending.stderr)
        log_pending = run_log.read_text()
        self.assertNotIn("tab-request", log_pending)
        self.assertIn("inbox.title=Front End", log_pending)

        run_log.write_text("")
        term_get.write_text(json.dumps({"address": "t1", "labels": {
            "where": "Work / Billing", "coordinator.tab-request": "abc123:Front End"}}))
        res_renamed = self.sb.run_script(
            COORD_SCRIPTS / "coordinator_restart.py", "claim", "web-app",
            env_extra={"HOME": str(self.sb.root), "HC_TERMINAL_ID": "t1"},
        )
        self.assertEqual(res_renamed.returncode, 0, res_renamed.stdout + res_renamed.stderr)
        log_renamed = run_log.read_text()
        self.assertIn("inbox.title=Billing", log_renamed)
        self.assertRegex(log_renamed, r"coordinator\.tab-request=\n")

        run_log.write_text("")
        term_get.write_text(json.dumps({"address": "t1", "labels": {"where": "Work / gemini"}, "status": {"app": "gemini"}}))
        res_app_named = self.sb.run_script(
            COORD_SCRIPTS / "coordinator_restart.py", "claim", "web-app",
            env_extra={"HOME": str(self.sb.root), "HC_TERMINAL_ID": "t1"},
        )
        self.assertEqual(res_app_named.returncode, 0, res_app_named.stdout + res_app_named.stderr)
        self.assertRegex(run_log.read_text(), r"coordinator\.tab-request=[0-9a-f]{12}:Web App\n")

        run_log.write_text("")
        term_get.write_text(json.dumps({"address": "t1", "labels": {}}))
        res_no_pin = self.sb.run_script(
            COORD_SCRIPTS / "coordinator_restart.py", "claim", "web-app", "--no-pin",
            env_extra={"HOME": str(self.sb.root), "HC_TERMINAL_ID": "t1"},
        )
        self.assertEqual(res_no_pin.returncode, 0, res_no_pin.stdout + res_no_pin.stderr)
        self.assertNotIn("herdr.pinned", run_log.read_text())

        config = json.loads(self.sb.config_path.read_text())
        self.sb.config_path.write_text(json.dumps({**config, "herdr": {"pin_coordinator": False}}))
        for flags, pinned in (([], False), (["--pin"], True)):
            run_log.write_text("")
            res_configured = self.sb.run_script(
                COORD_SCRIPTS / "coordinator_restart.py", "claim", "web-app", *flags,
                env_extra={"HOME": str(self.sb.root), "HC_TERMINAL_ID": "t1"},
            )
            self.assertEqual(res_configured.returncode, 0, res_configured.stdout + res_configured.stderr)
            self.assertEqual("herdr.pinned=1" in run_log.read_text(), pinned)
        self.sb.config_path.write_text(json.dumps(config))

        # 4) Missing HC_TERMINAL_ID exits cleanly with 0
        res4 = self.sb.run_script(
            COORD_SCRIPTS / "coordinator_restart.py", "claim", "api",
            env_extra={"HOME": str(self.sb.root), "HC_TERMINAL_ID": ""},
        )
        self.assertEqual(res4.returncode, 0)
        self.assertIn("skipped terminal labels", res4.stdout)


if __name__ == "__main__":
    unittest.main()
