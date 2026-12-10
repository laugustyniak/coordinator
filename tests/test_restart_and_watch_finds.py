"""Tests for coordinator_restart screen reading, watch_issues viewer login, and foreign --pr watch pruning."""
from __future__ import annotations

import unittest
from unittest import mock

from tests.helpers import add_script_paths

add_script_paths()
import coordinator_restart  # noqa: E402
import restart_screen  # noqa: E402
import watch_cache  # noqa: E402
import watch_domain  # noqa: E402
import watch_issues  # noqa: E402
import watch_prs  # noqa: E402


FOOTER = """\
Asks 1                                                           [ Open inbox ] [-]
  new task? /clear to save 164.8k to… · ✔ Update installed · /restart to apply
───────────────────────────────────────────────────────────────────── Vignette ─
❯
────────────────────────────────────────────────────────────────────────────────
  ~/Code/vignette main ±7 · 164k/1M · 12/1 7:46pm · cg"""


class TestRepliedReadyAndPromptBox(unittest.TestCase):
    def check_screen(self, screen: str) -> bool:
        with mock.patch.object(coordinator_restart, "run", return_value=screen):
            return coordinator_restart.replied_ready("t17")

    def test_accepts_single_line_multi_paragraph_soft_wrapped_curly_quotes_and_natural_prose(self):
        self.assertTrue(self.check_screen(f"❯ ask\n⏺ ready for restart\n{FOOTER}"))
        self.assertTrue(self.check_screen(f"❯ ask\n⏺ ‘ready for restart’\n{FOOTER}"))
        self.assertTrue(self.check_screen(f"❯ ask\n⏺ Notes committed with no open asks, and I'm ready for restart.\n{FOOTER}"))
        vignette_reply = (
            "❯ <hc from=\"t1\">When that is done, reply with the single line \"ready for restart\".</hc>\n"
            "⏺ Closed the answered inbox item, committed 91ae093, and stopped the watcher.\n\n"
            "  Nothing else is running.\n\n"
            "  ready for restart\n"
            "✻ Cooked for 44s · done 9:14 PM\n"
            f"{FOOTER}"
        )
        self.assertTrue(self.check_screen(vignette_reply))
        wrapped_after_markdown_rule = (
            "❯ ask\n"
            "⏺ Notes committed.\n"
            "  ────────────────────────────────────────\n"
            "  Stopped the watcher; ready for\n"
            "  restart.\n"
            f"{FOOTER}"
        )
        self.assertTrue(self.check_screen(wrapped_after_markdown_rule))

    def test_ignores_post_turn_notices_stop_hooks_update_banners_and_slash_typeahead(self):
        screen = (
            "⏺ Earlier note:\n"
            "────────────────────────────────────────\n"
            "❯ ask\n"
            "⏺ Notes saved.\n\n  ready for restart\n"
            "⏺ Ran 1 stop hook\n"
            "⏺ Background agents stopped\n"
            "※ recap: Notes are saved and the coordinator is waiting for restart.\n"
            "  ⎿  Referenced file ~/.agents/docs/vignette-notes.md\n"
            "⏺ Task \"python3 fleet_watch.py\" still running in background\n"
            "  ⎿  Skills restored (coordinator)\n"
            "⏺ inbox: its classic.SessionStart hook was skipped.\n"
            "  runs first and sent the event on past it.\n"
            "⏺ Compacted using a summary written while you were away · turn off in settings.json\n"
            "⏺ Remote Control disconnected\n"
            "                                        ✘ Auto-update failed · Run claude doctor\n"
            "───────────────────────────────────────────────────────────────────── Vignette ─\n"
            "❯ /clear\n"
            "────────────────────────────────────────────────────────────────────────────────\n"
            "❯ /clear                        Clear conversation history\n"
        )
        self.assertTrue(self.check_screen(screen))

    def test_accepts_ready_on_background_wake_turn_after_previous_turn_ended(self):
        screen = (
            "❯ ask\n"
            "⏺ Stopping the watcher first.\n"
            "✻ Cooked for 5s · done 9:10 PM\n"
            "⏺ Background command \"python3 fleet_watch.py\" completed (exit code 0)\n"
            "  Read 1 file, ran 1 shell command\n"
            "⏺ ready for restart\n"
            "✻ Cogitated for 4s · done 9:10 PM\n"
            f"{FOOTER}"
        )
        self.assertTrue(self.check_screen(screen))

    def test_rejects_stale_turns_indented_markers_markdown_rules_negations_and_meta_mentions(self):
        stale_after_user = f"❯ ask\n⏺ ready for restart\n❯ one more thing\n⏺ Checked status.\n{FOOTER}"
        self.assertFalse(self.check_screen(stale_after_user))

        stale_after_agent_wake = (
            "❯ ask\n"
            "⏺ ready for restart\n"
            "✻ Cooked for 4s · done 9:10 PM\n"
            "⏺ Agent \"audit\" finished\n"
            "  Ran 1 shell command\n"
            f"{FOOTER}"
        )
        self.assertFalse(self.check_screen(stale_after_agent_wake))

        blocker_after_markdown_rule = (
            "❯ ask\n"
            "⏺ Checklist: ready for restart\n"
            "  ────────────────────────────────────────\n"
            "  Uncommitted changes remain; hold off.\n"
            f"{FOOTER}"
        )
        self.assertFalse(self.check_screen(blocker_after_markdown_rule))

        quoted_indented_reply = (
            "❯ ask\n"
            "⏺ I am not ready yet; when done my reply will be:\n\n"
            "    ⏺ ready for restart\n"
            f"{FOOTER}"
        )
        self.assertFalse(self.check_screen(quoted_indented_reply))

        tool_stdout_with_marker = (
            "❯ ask\n"
            "⏺ Bash(hc read t17)\n"
            "  ⎿  ❯ ask\n"
            "     ⏺ ready for restart\n"
            f"{FOOTER}"
        )
        self.assertFalse(self.check_screen(tool_stdout_with_marker))

        for sentence in (
            "⏺ Not ready for restart.",
            "⏺ Uncommitted notes remain, so I am not yet ready for restart.",
            "⏺ The coordinator isn’t ready for restart.",
            "⏺ Waiting on delegate d1 before I'm ready for restart.",
            "⏺ Answer the inbox question first, then I'll be ready for restart.",
            "⏺ Almost ready for restart.",
            "⏺ Once done I will reply: \"ready for restart\".",
            "⏺ Reply with \"ready for restart\".",
            "⏺ Print the line 'ready for restart'.",
        ):
            self.assertFalse(self.check_screen(f"❯ ask\n{sentence}\n{FOOTER}"), sentence)

    def test_prompt_box_reads_slash_typeahead_multiline_drafts_and_missing_box(self):
        typeahead_screen = (
            "⏺ ready for restart\n"
            "────────────────────────────────────────\n"
            "❯ /exit\n"
            "────────────────────────────────────────\n"
            "❯ /exit                        Exit the CLI\n"
        )
        self.assertEqual(restart_screen.prompt_box_content(typeahead_screen), "/exit")

        multiline_draft = (
            "⏺ ready for restart\n"
            "────────────────────────────────────────\n"
            "❯ /exit\n"
            "  second line of unsent draft\n"
            "────────────────────────────────────────\n"
        )
        self.assertEqual(restart_screen.prompt_box_content(multiline_draft), "/exit\nsecond line of unsent draft")

        dialog_screen = "❯ earlier prompt\n⏺ ready for restart\nAllow Bash? ❯ Yes  No\n"
        self.assertIsNone(restart_screen.prompt_box_content(dialog_screen))
        with mock.patch.object(coordinator_restart, "run", return_value=dialog_screen) as fake_run:
            with self.assertRaises(coordinator_restart.Refused):
                coordinator_restart.exit_session({"address": "t17"})
            self.assertEqual(fake_run.call_count, 1)


class TestTrustScreenAfterStart(unittest.TestCase):
    TRUST_SCREEN = (" Accessing workspace:\n\n /Users/someone\n\n Quick safety check: Is this a project you created or "
                    "one you trust?\n\n ❯ 1. Yes, I trust this folder\n   2. No, exit\n")

    def start_waiting_on(self, screen: str):
        with mock.patch.object(coordinator_restart, "agent_in", return_value=None), \
                mock.patch.object(coordinator_restart.subprocess, "run", return_value=mock.Mock(stdout=screen)) as fake_run, \
                mock.patch.object(coordinator_restart, "SECONDS_TO_WAIT_FOR_START", 0.05), \
                mock.patch.object(coordinator_restart, "POLL_SECONDS", 0.01):
            with self.assertRaises(coordinator_restart.CheckError) as raised:
                coordinator_restart.report_started("t26", "web", cwd="/home/me", tab="Web App")
        return raised.exception, fake_run

    def test_the_trust_screen_is_reported_with_its_tab_and_never_answered(self):
        error, fake_run = self.start_waiting_on(self.TRUST_SCREEN)
        self.assertIn("terminal t26 (tab Web App) waits on Claude Code's trust-folder screen", str(error))
        self.assertIn("Nothing was typed", str(error))
        self.assertEqual([call.args[0][:2] for call in fake_run.call_args_list], [["hc", "read"]])

    def test_the_trust_heading_alone_is_recognized_with_either_capital(self):
        for heading in ("Quick safety check: Is this a project you created or one you trust?",
                        "Quick safety check: is this a project you created or one you trust?"):
            self.assertTrue(restart_screen.shows_trust_screen(f"\n {heading}\n"))
        self.assertFalse(restart_screen.shows_trust_screen("❯ ask\n⏺ Trust me, I created this project.\n"))

    def test_a_screen_without_the_trust_prompt_still_times_out_with_the_read_hint(self):
        error, _ = self.start_waiting_on("starting up\n")
        self.assertIn("no Claude Code session showed in terminal t26", str(error))


class TestWatchIssuesViewerInQuery(unittest.TestCase):
    def test_open_since_uses_graphql_viewer_handles_ghost_and_fails_closed_without_viewer(self):
        commands: list[tuple[str, ...]] = []
        last_page = {"hasNextPage": False, "endCursor": None}
        nodes = [
            {"number": 9, "title": "Mine", "url": "u9", "createdAt": "2026-12-01T12:00:00Z", "author": {"login": "me"}},
            {"number": 8, "title": "Peer", "url": "u8", "createdAt": "2026-12-01T12:00:00Z", "author": {"login": "peer"}},
            {"number": 7, "title": "Deleted", "url": "u7", "createdAt": "2026-12-01T12:00:00Z", "author": None},
        ]

        def fake_run_json(*cmd, cwd=None):
            commands.append(cmd)
            return {
                "data": {
                    "viewer": {"login": "me"},
                    "repository": {
                        "issues": {"pageInfo": last_page, "nodes": []},
                        "pullRequests": {"pageInfo": last_page, "nodes": nodes},
                    },
                }
            }, None

        with mock.patch.object(watch_issues, "run_json", fake_run_json):
            items, failure = watch_issues.open_since("org/app", 1_700_000_000.0)
        self.assertIsNone(failure)
        self.assertEqual([(item["number"], item["opened_by"]) for item in items], [(8, "peer"), (7, "ghost")])
        self.assertTrue(all("user" not in cmd for cmd in commands))

        partial_no_viewer = {
            "data": {
                "viewer": None,
                "repository": {
                    "issues": {"pageInfo": last_page, "nodes": []},
                    "pullRequests": {"pageInfo": last_page, "nodes": nodes},
                },
            }
        }
        with mock.patch.object(watch_issues, "run_json", return_value=(partial_no_viewer, "gh exit 1: partial")):
            items, failure = watch_issues.open_since("org/app", 1_700_000_000.0)
        self.assertIsNone(items)
        self.assertIn("partial", failure)


    def test_open_since_without_pulls_asks_only_for_issues(self):
        commands: list[tuple[str, ...]] = []
        last_page = {"hasNextPage": False, "endCursor": None}
        issue = {"number": 7, "title": "Save fails", "url": "u7", "createdAt": "2026-12-01T12:00:00Z"}

        def fake_run_json(*cmd, cwd=None):
            commands.append(cmd)
            issues = {"pageInfo": last_page, "nodes": [issue]}
            return {"data": {"viewer": {"login": "me"}, "repository": {"issues": issues}}}, None

        with mock.patch.object(watch_issues, "run_json", fake_run_json):
            items, failure = watch_issues.open_since("org/app", 1_700_000_000.0, pulls=False)
        self.assertIsNone(failure)
        self.assertEqual([item["number"] for item in items], [7])
        self.assertIn("withPulls=false", commands[0])
        self.assertIn("withIssues=true", commands[0])


class TestForeignPrDroppedFromWatch(unittest.TestCase):
    def test_pr_snapshot_records_own_and_fails_closed_when_viewer_is_null(self):
        response = {
            "data": {
                "viewer": {"login": "petekp"},
                "repository": {
                    "p10": {
                        "state": "OPEN",
                        "reviewDecision": "",
                        "headRefName": "feat-mine",
                        "author": {"login": "petekp"},
                        "reviews": {"totalCount": 0, "nodes": []},
                        "comments": {"totalCount": 0, "nodes": []},
                        "commits": {"nodes": []},
                    },
                    "p20": {
                        "state": "OPEN",
                        "reviewDecision": "APPROVED",
                        "headRefName": "feat-theirs",
                        "author": {"login": "other-dev"},
                        "reviews": {"totalCount": 1, "nodes": [{"author": {"login": "reviewer"}}]},
                        "comments": {"totalCount": 0, "nodes": []},
                        "commits": {"nodes": []},
                    },
                },
            }
        }
        with mock.patch.object(watch_prs, "run_json", return_value=(response, None)):
            snap, failed = watch_prs.pr_snapshot(["org/repo#10", "ext/other#20"])
        self.assertEqual(failed, {})
        self.assertIs(snap["org/repo#10"]["own"], True)
        self.assertIs(snap["ext/other#20"]["own"], False)

        no_viewer = {"data": {"viewer": None, "repository": response["data"]["repository"]}}
        with mock.patch.object(watch_prs, "run_json", return_value=(no_viewer, None)):
            snap, failed = watch_prs.pr_snapshot(["org/repo#10"])
        self.assertEqual(snap, {})
        self.assertIn("viewer login", failed["org/repo"])

    def test_watched_pr_specs_and_prune_state_drop_foreign_pr_when_flag_is_removed(self):
        prs_seen = {
            "org/repo#10": {"slug": "org/repo", "own": True, "state": "OPEN"},
            "org/repo#11": {"slug": "org/repo", "own": False, "state": "OPEN"},
            "ext/other#20": {"slug": "ext/other", "own": False, "state": "OPEN"},
            "org/repo#12": {"slug": "org/repo", "state": "OPEN"},
        }
        kept = watch_domain.watched_pr_specs(
            found=set(),
            watched_before=set(prs_seen),
            open_numbers={"org/repo": []},
            failed={},
            prs_seen=prs_seen,
            text="- tracks ext/other#20 and #11 in prose\n",
        )
        self.assertEqual(kept, {"org/repo#10", "org/repo#12"})

        now = 1_000_000.0
        watch_cache.prune_state({}, prs_seen, set(), kept, [], {"org/repo": []}, now=now)
        self.assertEqual(prs_seen["org/repo#11"]["unwatched_at"], now)
        self.assertEqual(prs_seen["ext/other#20"]["unwatched_at"], now)
        self.assertNotIn("unwatched_at", prs_seen["org/repo#10"])

        watch_cache.prune_state(
            {}, prs_seen, set(), kept, [], {"org/repo": []},
            now=now + watch_cache.UNWATCHED_PR_KEPT_SECONDS,
        )
        self.assertNotIn("org/repo#11", prs_seen)
        self.assertNotIn("ext/other#20", prs_seen)
        self.assertIn("org/repo#10", prs_seen)


if __name__ == "__main__":
    unittest.main()
