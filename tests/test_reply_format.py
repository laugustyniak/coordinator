"""Tests for reply_skeleton.py and reply_check.py: the fixed reply of a meta-coordinator and its children's reports."""
from __future__ import annotations

import json
import time
import unittest

from tests.helpers import COORD_SCRIPTS, Sandbox, make_terminal

NOTES = "# {0}\n\n## Boundary\nOwns.\n\n## Standing yes\n\n## Open\n{1}\n\n## Done\n"
FILLED_BLOCK = "It finished. Nothing is untested. Detail: .scratch/result.md"


def coordinator(address: str, domain: str, status: str, parent: str | None = None, session: str | None = None) -> dict:
    terminal = make_terminal(address, None, domain, status, role="coordinator")
    if parent:
        terminal["labels"]["fleet.parent"] = parent
    if session:
        terminal["labels"]["fleet.session"] = session
    return terminal


class ReplyFormatCase(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox({"inbox": "off"})
        self.terminals = self.sb.root / "terms.json"
        self.store = self.sb.root / "inbox.json"
        self.sb.write_notes("portfolio", NOTES.format("portfolio", "- beta first\n- then alpha"))
        for domain in ("alpha", "beta", "gamma"):
            self.sb.write_notes(domain, NOTES.format(domain, ""))

    def tearDown(self):
        self.sb.cleanup()

    def set_terminals(self, *terminals):
        self.terminals.write_text(json.dumps(list(terminals)))

    def set_asks(self, **asks_by_session):
        self.store.write_text(json.dumps({
            f"s:{session}": {"ledger": {"items": [dict(kind="ask", ask=ask, at=1) for ask in asks], "findings": []}}
            for session, asks in asks_by_session.items()
        }))

    def skeleton(self, *args):
        return self.sb.run_script(COORD_SCRIPTS / "reply_skeleton.py", "--terminals", str(self.terminals),
                                  "--inbox-store", str(self.store), *args, env_extra={"HC_TERMINAL_ID": "t0"})

    def check(self, kind, text):
        return self.sb.run_script(COORD_SCRIPTS / "reply_check.py", kind, str(self.write_draft(text)))

    def write_draft(self, text):
        draft = self.sb.root / "draft.md"
        draft.write_text(text)
        return draft


def named(terminal: dict, tab: str | None = None, title: str | None = None) -> dict:
    if tab:
        terminal["labels"].update({"herdr.tab": "tb1", "where": f"Work / {tab}"})
    if title:
        terminal["labels"]["inbox.title"] = title
    return terminal


class TestSkeleton(ReplyFormatCase):
    def roll_call(self, *terminals):
        self.set_terminals(coordinator("t0", "portfolio", "idle"), *terminals)
        shown = self.skeleton()
        self.assertEqual(shown.returncode, 0, shown.stdout + shown.stderr)
        return shown.stdout.split("### All domains\n")[1].splitlines()

    def test_domains_go_by_the_sidebar_tab_name_then_the_claimed_title_then_the_domain(self):
        lines = self.roll_call(
            named(coordinator("t1", "alpha", "idle", parent="t0"), tab="PDK Priority", title="Stale Title"),
            named(coordinator("t2", "beta", "idle", parent="t0"), title="Local Setup"),
            coordinator("t3", "gamma", "idle", parent="t0"),
        )
        self.assertCountEqual(lines, ["- PDK Priority: idle", "- Local Setup: idle", "- gamma: idle"])

    def test_a_generic_tab_name_and_two_children_with_one_name_show_the_domain(self):
        generic = self.roll_call(named(coordinator("t1", "alpha", "idle", parent="t0"), tab="zsh", title="Web App"))
        self.assertEqual(generic, ["- Web App: idle"])
        shell_only = self.roll_call(named(coordinator("t1", "alpha", "idle", parent="t0"), tab="2"))
        self.assertEqual(shell_only, ["- alpha: idle"])
        twins = self.roll_call(named(coordinator("t1", "alpha", "idle", parent="t0"), tab="Web"),
                               named(coordinator("t2", "beta", "idle", parent="t0"), tab="Web"))
        self.assertCountEqual(twins, ["- alpha: idle", "- beta: idle"])

    def test_the_portfolio_notes_may_name_a_domain_by_its_sidebar_name(self):
        self.sb.write_notes("portfolio", NOTES.format("portfolio", "- Local Setup first\n- then alpha"))
        lines = self.roll_call(coordinator("t1", "alpha", "idle", parent="t0"),
                               named(coordinator("t2", "beta", "idle", parent="t0"), tab="Local Setup"))
        self.assertEqual(lines, ["- Local Setup: idle", "- alpha: idle"])

    def test_a_childs_ask_names_the_sidebar_name_and_the_check_reads_it(self):
        self.set_terminals(coordinator("t0", "portfolio", "idle"),
                           named(coordinator("t1", "alpha", "idle", parent="t0", session="sess-a"), tab="PDK Priority"))
        self.set_asks(**{"sess-a": ["Rerun on 12-22?"]})
        skeleton = self.skeleton().stdout
        self.assertIn("1. PDK Priority: question waits in its inbox (Rerun on 12-22).", skeleton)
        asked = skeleton.replace("question waits in its inbox (Rerun on 12-22).", "rerun on 12-22?")
        flagged = self.check("reply", asked.replace("<write this block: result, untested or next, Detail: path>", FILLED_BLOCK))
        self.assertIn('"1. PDK Priority: rerun on 12-22?" ends in "?"', flagged.stdout)

    def test_lists_the_asks_then_each_child_in_portfolio_order_with_its_state(self):
        delegate = make_terminal("t4", "b1", "beta", "working")
        self.set_terminals(
            coordinator("t0", "portfolio", "idle"),
            coordinator("t1", "alpha", "idle", parent="t0", session="sess-alpha"),
            coordinator("t2", "beta", "idle", parent="t0"),
            coordinator("t3", "gamma", "working"),
            delegate,
        )
        self.set_asks(**{"sess-alpha": ["Add a review sample to the rerun?"]})
        shown = self.skeleton()
        self.assertEqual(shown.returncode, 0, shown.stdout + shown.stderr)
        self.assertEqual(shown.stdout.splitlines(), [
            "### Needs you",
            "1. alpha: question waits in its inbox (Add a review sample to the rerun).",
            "",
            "### beta · working",
            "<write this block: result, untested or next, Detail: path>",
            "",
            "### alpha · waiting on you (1)",
            "<write this block: result, untested or next, Detail: path>",
            "",
            "### All domains",
            "- beta: working",
            "- alpha: waiting on you (1)",
        ])

    def test_a_question_the_meta_coordinator_owns_keeps_its_question_mark_and_a_childs_does_not(self):
        self.set_terminals(coordinator("t0", "portfolio", "idle", session="sess-meta"),
                           coordinator("t1", "alpha", "idle", parent="t0", session="sess-alpha"))
        self.set_asks(**{"sess-meta": ["Which domain goes first?"], "sess-alpha": ["Merge #42?"]})
        needs_you = self.skeleton().stdout.split("\n\n")[0].splitlines()
        self.assertEqual(needs_you, ["### Needs you", "1. Which domain goes first?",
                                     "2. alpha: question waits in its inbox (Merge #42)."])

    def test_says_nothing_new_needs_you_and_lists_a_blocked_child_as_needing_the_user(self):
        self.set_terminals(coordinator("t0", "portfolio", "idle"), coordinator("t1", "alpha", "done", parent="t0"))
        quiet = self.skeleton()
        self.assertIn("### Needs you\nNothing new needs you.\n", quiet.stdout)
        self.assertIn("- alpha: done", quiet.stdout)
        self.set_terminals(coordinator("t0", "portfolio", "idle"), coordinator("t1", "alpha", "blocked", parent="t0"))
        blocked = self.skeleton()
        self.assertIn("1. alpha: blocked, read terminal t1", blocked.stdout)
        self.assertIn("- alpha: blocked", blocked.stdout)

    def test_after_a_sent_reply_only_a_changed_domain_gets_a_block(self):
        self.set_terminals(coordinator("t0", "portfolio", "idle"),
                           coordinator("t1", "alpha", "idle", parent="t0"), coordinator("t2", "beta", "idle", parent="t0"))
        self.assertEqual(self.skeleton("--sent").returncode, 0)
        unchanged = self.skeleton().stdout
        self.assertNotIn("<write this block", unchanged)
        self.assertIn("- beta: idle\n- alpha: idle", unchanged)
        self.set_terminals(coordinator("t0", "portfolio", "idle"),
                           coordinator("t1", "alpha", "done", parent="t0"), coordinator("t2", "beta", "idle", parent="t0"))
        state_changed = self.skeleton().stdout
        self.assertIn("### alpha · done\n<write this block", state_changed)
        self.assertNotIn("### beta", state_changed)

    def test_a_status_change_after_the_sent_reply_makes_a_block_though_the_state_is_the_same(self):
        self.set_terminals(coordinator("t0", "portfolio", "idle"), coordinator("t1", "alpha", "idle", parent="t0"))
        self.skeleton("--sent")
        later = coordinator("t1", "alpha", "idle", parent="t0")
        later["status_ms"] = (time.time() + 3600) * 1000
        self.set_terminals(coordinator("t0", "portfolio", "idle"), later)
        self.assertIn("### alpha · idle\n<write this block", self.skeleton().stdout)

    def test_a_terminal_that_is_not_a_coordinator_is_an_error(self):
        self.set_terminals(make_terminal("t0", "x", "alpha", "idle"))
        failed = self.skeleton()
        self.assertEqual(failed.returncode, 2)
        self.assertIn("not labelled as a coordinator", failed.stderr)

    def test_the_skeleton_passes_the_check_once_its_blocks_are_written(self):
        self.set_terminals(coordinator("t0", "portfolio", "idle"),
                           coordinator("t1", "alpha", "done", parent="t0"), coordinator("t2", "beta", "idle", parent="t0"))
        skeleton = self.skeleton().stdout
        unwritten = self.check("reply", skeleton)
        self.assertEqual(unwritten.returncode, 1)
        self.assertIn("a block is not written yet", unwritten.stdout)
        written = self.check("reply", skeleton.replace("<write this block: result, untested or next, Detail: path>", FILLED_BLOCK))
        self.assertEqual(written.returncode, 0, written.stdout)


class TestReplyCheck(ReplyFormatCase):
    SKELETON = ("### Needs you\nNothing new needs you.\n\n### Web · done\n{block}\n\n"
                "### All domains\n- Web: done\n- iOS: idle\n")

    def test_a_block_over_three_sentences_is_flagged_and_a_detail_path_counts_as_one(self):
        three = self.check("reply", self.SKELETON.format(block="Levels work. The cap is untested. Detail: .scratch/a.b/RESULTS.md"))
        self.assertEqual(three.returncode, 0, three.stdout)
        four = self.check("reply", self.SKELETON.format(block="Levels work. The cap is untested. It reruns later. Detail: .scratch/a.md"))
        self.assertEqual(four.returncode, 1)
        self.assertIn('the "Web · done" block has 4 sentences; the most is 3', four.stdout)

    def test_the_reply_must_open_with_needs_you_and_end_with_the_roll_call(self):
        reply = "### Web · done\nLevels work.\n\n### Needs you\n1. Web: add a sample?\n"
        flagged = self.check("reply", reply).stdout
        self.assertIn('must open with "### Needs you"', flagged)
        self.assertIn('does not end with "### All domains"', flagged)

    def test_a_needs_you_line_for_another_domains_question_must_not_end_in_a_question_mark(self):
        roll_call = "\n### All domains\n- Local Setup: waiting on you (1)\n- Web: idle\n"
        asked = self.check("reply", "### Needs you\n1. Local Setup: merge #42 now,\n   squash or merge commit?\n" + roll_call)
        self.assertEqual(asked.returncode, 1)
        self.assertIn('is another domain\'s ask: point to it, as in "Local Setup: question waits in its inbox."', asked.stdout)
        pointer = self.check("reply", "### Needs you\n1. Local Setup: merge question for #42 waits in its inbox.\n" + roll_call)
        self.assertEqual(pointer.returncode, 0, pointer.stdout)
        own = self.check("reply", "### Needs you\n1. Which domain goes first?\n2. Release plan: ship Friday?\n" + roll_call)
        self.assertEqual(own.returncode, 0, own.stdout)

    def test_the_one_paragraph_form_finds_the_domains_from_the_domain_option(self):
        reply = "Web is done. Levels work.\n\n1. Web: add a sample?\n"
        self.assertEqual(self.check("reply", reply).returncode, 0)
        named = self.sb.run_script(COORD_SCRIPTS / "reply_check.py", "reply", "--domain", "web", str(self.write_draft(reply)))
        self.assertEqual(named.returncode, 1)
        self.assertIn("is another domain's ask", named.stdout)

    def test_needs_you_items_are_numbered_in_order(self):
        reply = "### Needs you\n1. Web: one?\n3. iOS: two?\n\n### All domains\n- Web: idle\n"
        self.assertIn("not numbered 1, 2, 3 in order", self.check("reply", reply).stdout)

    def test_a_state_outside_the_set_or_different_from_the_roll_call_is_flagged(self):
        outside = "### Needs you\nNothing new needs you.\n\n### Web · paused\nIt stopped.\n\n### All domains\n- Web: paused\n"
        flagged = self.check("reply", outside).stdout
        self.assertIn('"### Web · paused" is not', flagged)
        self.assertIn('"- Web: paused" is not', flagged)
        mismatch = self.SKELETON.format(block="Levels work.").replace("- Web: done", "- Web: working")
        self.assertIn('"Web" is done in its block and working in All domains', self.check("reply", mismatch).stdout)

    def test_one_paragraph_and_the_needs_you_line_pass_and_two_paragraphs_do_not(self):
        paragraph = "Web is done. Levels work. The cap is untested. Detail: .scratch/a.md\n\nNothing new needs you.\n"
        self.assertEqual(self.check("reply", paragraph).returncode, 0)
        without_line = self.check("reply", "Web is done. Levels work.\n")
        self.assertIn("no needs-you line", without_line.stdout)
        two = self.check("reply", "Web is done. Levels work.\n\niOS is idle. Nothing moved.\n\nNothing new needs you.\n")
        self.assertIn("use the full skeleton for two or more domains", two.stdout)
        long = self.check("reply", "Web is done. One. Two. Three. Four.\n\nNothing new needs you.\n")
        self.assertIn("the paragraph has 5 sentences; the most is 4", long.stdout)

    def test_a_child_report_needs_all_three_lines_and_nothing_else(self):
        whole = "From web, Result: Levels work. Detail: .scratch/a.md\nNext: Recheck after a busy day.\nNeeds the user: no\n"
        self.assertEqual(self.check("report", whole).returncode, 0)
        asking = whole.replace("no\n", "yes, add a review sample to the rerun?\n")
        self.assertEqual(self.check("report", asking).returncode, 0)
        missing = self.check("report", "Result: Levels work.\nNext: Recheck.\n")
        self.assertEqual(missing.returncode, 1)
        self.assertIn('no "Needs the user:" line', missing.stdout)
        no_ask = self.check("report", whole.replace("no\n", "yes\n"))
        self.assertIn('"Needs the user:" must say "no", or "yes," and then the ask', no_ask.stdout)
        long = self.check("report", whole + "**What it checked.** There were 85 picks.\n")
        self.assertIn("1 line beyond its three", long.stdout)

    def test_a_missing_file_exits_2(self):
        missing = self.sb.run_script(COORD_SCRIPTS / "reply_check.py", "reply", str(self.sb.root / "none.md"))
        self.assertEqual(missing.returncode, 2)


if __name__ == "__main__":
    unittest.main()
