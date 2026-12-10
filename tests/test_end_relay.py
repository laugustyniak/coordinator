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

    def end_d1(self, saved: dict, labels: dict | None = None):
        store = self.sb.root / "inbox_store.json"
        store.write_text(json.dumps(saved))
        self.sb.config_path.write_text(json.dumps({**json.loads(self.sb.config_path.read_text()),
                                                   "inbox_store": str(store)}))
        coord = make_terminal("t1", None, "demo", "done", role="coordinator")
        delegate = make_terminal("t2", "d1", "demo", "done")
        delegate["labels"].update({"inbox.session": "sess-d1", **(labels or {})})
        hc_script = f"""
case "$1 $2" in
  "ls "*) echo '{{"terminals":[{{"address":"t1","agent":"claude-code","status":{{"state":"done"}}}},{{"address":"t2","agent":"claude-code","status":{{"state":"done"}}}}]}}' ;;
  "get t1") echo '{json.dumps(coord)}' ;;
  "get t2") echo '{json.dumps(delegate)}' ;;
  *) echo "unexpected hc $*" >&2; exit 9 ;;
esac
"""
        self.sb.write_stub("hc", hc_script)
        return self.sb.run_script(COORD_SCRIPTS / "delegate_end.py", "d1", "--now",
                                  env_extra={"HC_TERMINAL_ID": "t1", "HOME": str(self.sb.root)})

    def test_delegate_end_refuses_a_delegate_with_an_open_finding_until_relayed(self):
        res = self.end_d1({"s:sess-d1": {"ledger": {"items": [], "findings": [
            {"kind": "issue", "title": "Clock skips an hour", "detail": "", "id": 1, "at": 0}]}}})
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("finding: Clock skips an hour", res.stdout)
        self.assertIn("--relayed", res.stdout)

    def test_delegate_end_refuses_a_delegate_whose_terminal_shows_findings_the_inbox_did_not_save(self):
        res = self.end_d1({}, {"inbox.needs-you": "1", "inbox.status": "Merge it?", "inbox.findings": "2"})
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("d1's inbox holds 3 items:", res.stdout)
        self.assertIn("not saved by the inbox; its terminal shows 1 ask: Merge it?", res.stdout)
        self.assertIn("finding: 2 findings not saved by the inbox; its terminal shows 2", res.stdout)
        one_saved = {"version": 1, "ledger": {"items": [], "findings": [{"title": "Clock skips an hour", "id": 1, "at": 0}]}}
        res = self.end_d1({"s:sess-d1": one_saved}, {"inbox.findings": "3"})
        self.assertIn("d1's inbox holds 3 items:", res.stdout)
        self.assertIn("finding: 2 findings not saved by the inbox; its terminal shows 3", res.stdout)
        res = self.end_d1({"s:sess-d1": dict(one_saved, version=2)}, {"inbox.findings": "1"})
        self.assertIn("finding: 1 finding not saved by the inbox; its terminal shows 1", res.stdout)

    def test_delegate_end_refuses_a_delegate_whose_report_lists_findings_until_relayed(self):
        work = self.sb.root / "wt"
        (work / ".scratch").mkdir(parents=True)
        report = work / ".scratch" / "REPORT.md"
        coord = make_terminal("t1", None, "demo", "done", role="coordinator")
        delegate = make_terminal("t2", "d1", "demo", "done")
        delegate["cwd"] = str(work)
        delegate["labels"]["inbox.session"] = "sess-d1"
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

    def test_delegates_sharing_a_folder_are_read_by_their_brief_label(self):
        work = self.sb.root / "wt"
        briefs = work / ".scratch" / "d1"
        briefs.mkdir(parents=True)
        (work / ".scratch" / "REPORT.md").write_text("## Findings\n\n- Another delegate's.\n")
        coord = make_terminal("t1", None, "demo", "done", role="coordinator")
        delegate = make_terminal("t2", "d1", "demo", "done")
        other = make_terminal("t3", "d2", "demo", "done")
        delegate["cwd"] = other["cwd"] = str(work)
        delegate["labels"]["inbox.session"] = "sess-d1"

        def run_end(*flags: str):
            self.sb.write_stub("hc", f"""
case "$1 $2" in
  "ls "*) echo '{{"terminals":[{{"address":"t1","agent":"claude-code","status":{{"state":"done"}}}},{{"address":"t2","agent":"claude-code","status":{{"state":"done"}}}},{{"address":"t3","agent":"claude-code","status":{{"state":"done"}}}}]}}' ;;
  "get t1") echo '{json.dumps(coord)}' ;;
  "get t2") echo '{json.dumps(delegate)}' ;;
  "get t3") echo '{json.dumps(other)}' ;;
  "read --lines") echo shown ;;
  "kill t2"|"rm t2") ;;
  *) echo "unexpected hc $*" >&2; exit 9 ;;
esac
""")
            return self.sb.run_script(COORD_SCRIPTS / "delegate_end.py", "d1", "--now", *flags,
                                      env_extra={"HC_TERMINAL_ID": "t1", "HOME": str(self.sb.root)})

        unlabelled = run_end()
        self.assertEqual(unlabelled.returncode, 1, unlabelled.stdout + unlabelled.stderr)
        self.assertIn("cannot tell which REPORT.md is d1's", unlabelled.stdout)
        self.assertNotIn("Another delegate's", unlabelled.stdout)
        delegate["labels"]["fleet.brief"] = str(briefs / "BRIEF.md")
        (briefs / "REPORT.md").write_text("## Findings\n\n- Its own.\n")
        labelled = run_end()
        self.assertEqual(labelled.returncode, 1, labelled.stdout + labelled.stderr)
        self.assertIn("finding: Its own.", labelled.stdout)
        self.assertNotIn("Another delegate's", labelled.stdout)
        (briefs / "REPORT.md").unlink()
        nothing_written = run_end()
        self.assertEqual(nothing_written.returncode, 0, nothing_written.stdout + nothing_written.stderr)
        record = json.loads((self.sb.state_dir / "ended" / "sess-d1.json").read_text())
        self.assertEqual(record["brief"], str(briefs / "BRIEF.md"))


if __name__ == "__main__":
    unittest.main()
