"""Tests for the open issues fleet_status.py lists because the notes do not name them."""
from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path

from tests.helpers import COORD_SCRIPTS, Sandbox, add_script_paths, make_terminal

add_script_paths()


def issue(number: int, title: str, created: str) -> dict:
    return {"number": number, "title": title, "createdAt": created, "url": f"https://github.com/org/app/issues/{number}"}


class TestUntrackedIssues(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()
        self.checkouts = self.sb.root / "checkouts"
        self.checkouts.mkdir()
        self.app = self.checkout("app", "https://github.com/org/app.git")
        self.lib = self.checkout("lib", "https://github.com/org/lib.git")
        terminals = self.sb.root / "terminals.json"
        terminals.write_text(json.dumps([make_terminal("t1", None, "demo", "idle", role="coordinator")]))
        self.terminals = terminals

    def tearDown(self):
        self.sb.cleanup()

    def checkout(self, name: str, url: str) -> Path:
        folder = (self.checkouts / name).resolve()
        folder.mkdir()
        subprocess.run(["git", "init", "-q", str(folder)], check=True)
        subprocess.run(["git", "-C", str(folder), "remote", "add", "origin", url], check=True)
        return folder

    def notes(self, owned: list[Path], open_text: str = "", adjacent: Path | None = None) -> None:
        adjacent_line = f"- **Adjacent:** {adjacent}\n" if adjacent else ""
        owned_text = " and ".join(str(path) for path in owned)
        self.sb.write_notes("demo", f"# demo\n\n## Boundary\n\n- **Owns:** {owned_text}\n{adjacent_line}\n"
                                    f"## Standing yes\n\n## Open\n\n{open_text}\n## Done\n")

    def save(self, name: str, issues: list[dict]) -> str:
        path = self.sb.root / f"{name}-issues.json"
        path.write_text(json.dumps({"issues": issues}))
        return f"{name}={path}"

    def status(self, *issue_args: str, extra: tuple[str, ...] = (), env_extra: dict | None = None):
        no_prs = self.sb.root / "prs.json"
        no_prs.write_text(json.dumps({"prs": []}))
        args = ["demo", "--terminals", str(self.terminals), "--at", "2026-12-11T12:00:00Z",
                "--prs", f"app={no_prs}", "--prs", f"lib={no_prs}", *extra]
        for item in issue_args:
            args += ["--issues", item]
        return self.sb.run_script(COORD_SCRIPTS / "fleet_status.py", *args, env_extra=env_extra)

    def test_lists_only_untracked_open_issues_of_owned_repos_oldest_first_with_age(self):
        self.notes([self.app], "- Fix #4 and https://github.com/org/app/issues/6\n", adjacent=self.lib)
        result = self.status(self.save("app", [
            issue(19, "Vignette crash", "2026-12-09T12:00:00Z"),
            issue(4, "Tracked bare number", "2026-11-01T00:00:00Z"),
            issue(6, "Tracked by link", "2026-11-02T00:00:00Z"),
            issue(7, "Older and untracked", "2026-12-01T12:00:00Z"),
        ]), self.save("lib", [issue(1, "Adjacent repo issue", "2026-12-01T00:00:00Z")]))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        section = result.stdout.split("Open issues that no notes name (2)\n")[1].splitlines()
        self.assertRegex(section[0], r"^\s+10d  \[org/app#7\]\(.+/issues/7\)  Older and untracked$")
        self.assertRegex(section[1], r"^\s+2d  \[org/app#19\]\(.+/issues/19\)  Vignette crash$")
        self.assertNotIn("Adjacent repo issue", result.stdout)
        self.assertNotIn("Tracked", result.stdout)

    def test_with_two_owned_repos_a_bare_number_does_not_track_an_issue(self):
        self.notes([self.app, self.lib], "- Fix #4 and org/lib#5\n")
        result = self.status(self.save("app", [issue(4, "Bare number only", "2026-12-01T00:00:00Z")]),
                             self.save("lib", [issue(5, "Named with its repo", "2026-12-01T00:00:00Z")]))
        self.assertIn("Open issues that no notes name (1)", result.stdout)
        self.assertIn("Bare number only", result.stdout)
        self.assertNotIn("Named with its repo", result.stdout)

    def test_many_untracked_issues_show_the_oldest_ten_and_a_count_and_json_holds_all(self):
        self.notes([self.app])
        saved = self.save("app", [issue(n, f"Issue {n}", f"2026-11-{n:02d}T00:00:00Z") for n in range(1, 15)])
        result = self.status(saved, self.save("lib", []))
        self.assertIn("Open issues that no notes name (14)", result.stdout)
        self.assertIn("Issue 10", result.stdout)
        self.assertNotIn("Issue 11", result.stdout)
        self.assertIn("and 4 newer", result.stdout)
        as_json = json.loads(self.status(saved, self.save("lib", []), extra=("--json",)).stdout)
        self.assertEqual([item["number"] for item in as_json["untracked_issues"]], list(range(1, 15)))
        self.assertEqual(as_json["untracked_issues_failed"], [])

    def test_resume_shows_the_list_and_a_domain_with_none_prints_no_section(self):
        self.notes([self.app], "- Fix #4\n")
        result = self.status(self.save("app", [issue(9, "Untracked", "2026-12-10T00:00:00Z")]), self.save("lib", []),
                             extra=("--resume",))
        self.assertIn("Open issues that no notes name (1)", result.stdout)
        clean = self.status(self.save("app", [issue(4, "Tracked", "2026-12-10T00:00:00Z")]), self.save("lib", []))
        self.assertNotIn("Open issues", clean.stdout)

    def test_a_failed_read_prints_one_line_and_keeps_the_rest_of_the_report(self):
        self.notes([self.app])
        self.sb.write_stub("gh", "echo 'not signed in' >&2\nexit 4\n")
        result = self.status()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.count("Open issues were not read"), 1)
        self.assertIn("not signed in", result.stdout)
        self.assertIn("demo status, ", result.stdout)

    def test_a_repo_with_over_a_hundred_open_issues_says_it_was_read_in_part(self):
        self.notes([self.app])
        answer = {"data": {"repository": {"issues": {"totalCount": 130, "nodes": [
            issue(n, f"Issue {n}", "2026-11-01T00:00:00Z") for n in range(1, 101)]}}}}
        reply = self.sb.root / "reply.json"
        reply.write_text(json.dumps(answer))
        self.sb.write_stub("gh", f"cat {reply}\n")
        result = self.status()
        self.assertIn("Open issues were not read, so the list may be short: org/app: has 130 open issues", result.stdout)

    def test_after_compaction_reads_no_issues(self):
        self.notes([self.app])
        self.sb.write_stub("gh", "echo called >> " + str(self.sb.root / "gh_called") + "\nexit 1\n")
        self.sb.run_script(COORD_SCRIPTS / "fleet_status.py", "--after-compaction", "demo", "--terminals", str(self.terminals),
                           env_extra={"HC_TERMINAL_ID": "t1"})
        self.assertFalse((self.sb.root / "gh_called").exists())


if __name__ == "__main__":
    unittest.main()
