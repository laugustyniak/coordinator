"""delegate_end.py refuses to end a delegate with something left to relay."""
from __future__ import annotations

import json
import unittest

from tests.helpers import COORD_SCRIPTS, Sandbox, make_terminal


class TestDelegateEndRelay(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()
        self.sb.write_backlog("demo", "# demo\n\n## Boundary\nOwns.\n\n## Standing yes\n\n## Open\n\n## Done\n")

    def tearDown(self):
        self.sb.cleanup()

    def test_delegate_end_refuses_a_delegate_with_an_open_finding_until_relayed(self):
        store = self.sb.root / "inbox_store.json"
        store.write_text(json.dumps({"s:sess-d1": {"ledger": {"items": [], "findings": [
            {"kind": "issue", "title": "Clock skips an hour", "detail": "", "id": 1, "at": 0}]}}}))
        self.sb.config_path.write_text(json.dumps({**json.loads(self.sb.config_path.read_text()),
                                                   "inbox_store": str(store)}))
        coord = make_terminal("t1", None, "demo", "done", role="coordinator")
        delegate = make_terminal("t2", "d1", "demo", "done")
        delegate["labels"]["fleet.session"] = "sess-d1"
        hc_script = f"""
case "$1 $2" in
  "ls "*) echo '{{"terminals":[{{"address":"t1","agent":"claude-code","status":{{"state":"done"}}}},{{"address":"t2","agent":"claude-code","status":{{"state":"done"}}}}]}}' ;;
  "get t1") echo '{json.dumps(coord)}' ;;
  "get t2") echo '{json.dumps(delegate)}' ;;
  *) echo "unexpected hc $*" >&2; exit 9 ;;
esac
"""
        self.sb.write_stub("hc", hc_script)
        res = self.sb.run_script(COORD_SCRIPTS / "delegate_end.py", "d1", "--now",
                                 env_extra={"HC_TERMINAL_ID": "t1", "HOME": str(self.sb.root)})
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("finding: Clock skips an hour", res.stdout)
        self.assertIn("--relayed", res.stdout)

    def test_delegate_end_refuses_a_delegate_whose_report_lists_findings_until_relayed(self):
        work = self.sb.root / "wt"
        (work / ".scratch").mkdir(parents=True)
        report = work / ".scratch" / "REPORT.md"
        coord = make_terminal("t1", None, "demo", "done", role="coordinator")
        delegate = make_terminal("t2", "d1", "demo", "done")
        delegate["cwd"] = str(work)
        delegate["labels"]["fleet.session"] = "sess-d1"
        self.sb.write_stub("hc", f"""
case "$1 $2" in
  "ls "*) echo '{{"terminals":[{{"address":"t1","agent":"claude-code","status":{{"state":"done"}}}},{{"address":"t2","agent":"claude-code","status":{{"state":"done"}}}}]}}' ;;
  "get t1") echo '{json.dumps(coord)}' ;;
  "get t2") echo '{json.dumps(delegate)}' ;;
  "read --lines") echo shown ;;
  "kill t2"|"rm t2") ;;
  *) echo "unexpected hc $*" >&2; exit 9 ;;
esac
""")

        def run_end(*flags: str):
            return self.sb.run_script(COORD_SCRIPTS / "delegate_end.py", "d1", "--now", *flags,
                                      env_extra={"HC_TERMINAL_ID": "t1", "HOME": str(self.sb.root)})

        report.write_text("## Findings\n\n- The retry never stops.\n  More detail.\n- Windows was not checked.\n")
        refused = run_end()
        self.assertEqual(refused.returncode, 1, refused.stdout + refused.stderr)
        self.assertIn("finding: The retry never stops.", refused.stdout)
        self.assertIn("finding: Windows was not checked.", refused.stdout)
        self.assertIn("--relayed", refused.stdout)
        relayed = run_end("--relayed")
        self.assertEqual(relayed.returncode, 0, relayed.stdout + relayed.stderr)
        report.write_bytes(b"## Findings\n\n- Pasted \xff bytes.\n")
        unreadable = run_end()
        self.assertEqual(unreadable.returncode, 1, unreadable.stdout + unreadable.stderr)
        self.assertIn("cannot be read", unreadable.stdout)
        report.write_text("## Findings\n\n## Issues filed\n\n- one\n")
        nothing_to_relay = run_end()
        self.assertEqual(nothing_to_relay.returncode, 0, nothing_to_relay.stdout + nothing_to_relay.stderr)


if __name__ == "__main__":
    unittest.main()
