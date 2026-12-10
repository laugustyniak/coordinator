"""Tests for reply_check.py: a meta-coordinator's reply and a child's report up."""
from __future__ import annotations

import json
import unittest

from tests.helpers import COORD_SCRIPTS
from tests.reply_case import ReplyFormatCase


class TestReplyCheck(ReplyFormatCase):
    SKELETON = ("### Needs you\nNothing new needs you.\n\n### Web · done\n{block}\n\n"
                "### All domains\n- Web: done\n- iOS: idle\n")

    def test_a_block_over_three_sentences_is_flagged_and_a_detail_path_counts_as_one(self):
        three = self.check("reply", self.SKELETON.format(block="Levels work. The cap is untested. Detail: .scratch/a.b/RESULTS.md"))
        self.assertEqual(three.returncode, 0, three.stdout)
        four = self.check("reply", self.SKELETON.format(block="Levels work. The cap is untested. It reruns later. Detail: .scratch/a.md"))
        self.assertEqual(four.returncode, 1)
        self.assertIn('the "Web · done" block has 4 sentences; the most is 3', four.stdout)

    def test_a_sentence_that_starts_in_lowercase_still_counts(self):
        reply = self.SKELETON.format(block="Levels work. the cap is untested. it reruns later. Detail: .scratch/a.md")
        self.assertIn("has 4 sentences", self.check("reply", reply).stdout)
        abbreviation = self.SKELETON.format(block="Levels work, e.g. the cap. Detail: .scratch/a.md")
        self.assertEqual(self.check("reply", abbreviation).returncode, 0)

    def test_a_block_needs_a_detail_path(self):
        flagged = self.check("reply", self.SKELETON.format(block="Levels work."))
        self.assertIn('the "Web · done" block has no "Detail: <path>"', flagged.stdout)

    def test_the_reply_must_open_with_needs_you_and_end_with_the_roll_call(self):
        reply = "### Web · done\nLevels work. Detail: a.md\n\n### Needs you\n1. Web: add a sample.\n"
        flagged = self.check("reply", reply).stdout
        self.assertIn('must open with "### Needs you"', flagged)
        self.assertIn('does not end with "### All domains"', flagged)

    def test_needs_you_items_are_numbered_in_order_may_have_blank_lines_and_never_follow_nothing_new(self):
        roll_call = "\n### All domains\n- Web: idle\n"
        skipped = "### Needs you\n1. Web: one.\n3. iOS: two.\n" + roll_call
        self.assertIn("not numbered 1, 2, 3 in order", self.check("reply", skipped).stdout)
        spaced = "### Needs you\n1. Which first?\n\n2. Which second?\n" + roll_call
        self.assertEqual(self.check("reply", spaced).returncode, 0)
        both = "### Needs you\nNothing new needs you.\n1. Which first?\n" + roll_call
        self.assertIn('"Nothing new needs you." cannot come with numbered items', self.check("reply", both).stdout)

    def test_a_needs_you_line_for_another_domains_question_is_the_pointer_and_nothing_more(self):
        roll_call = "\n### All domains\n- Local Setup: waiting on you (1)\n- Web: idle\n"
        asked = self.check("reply", "### Needs you\n1. Local Setup: merge #42 now,\n   squash or merge commit?\n" + roll_call)
        self.assertEqual(asked.returncode, 1)
        self.assertIn('as in "Local Setup: question waits in its tab."', asked.stdout)
        quoted = self.check("reply", "### Needs you\n1. Local Setup: question waits in its tab (merge #42).\n" + roll_call)
        self.assertIn("carries text about another domain's ask", quoted.stdout)
        paraphrased = self.check("reply", "### Needs you\n1. Local Setup: merge question for #42 waits in its tab.\n" + roll_call)
        self.assertEqual(paraphrased.returncode, 1)
        for allowed in ("question waits in its tab.", "2 questions wait in its tab.", "blocked, read terminal t5.",
                        "2 coordinators run this domain, t5, t6."):
            pointer = self.check("reply", f"### Needs you\n1. Local Setup: {allowed}\n" + roll_call)
            self.assertEqual(pointer.returncode, 0, pointer.stdout)
        own = self.check("reply", "### Needs you\n1. Which domain goes first?\n2. Release plan: ship Friday?\n" + roll_call)
        self.assertEqual(own.returncode, 0, own.stdout)

    def test_the_one_paragraph_form_finds_the_domains_from_the_domain_option(self):
        reply = "1. Web: add a sample?\n\nWeb is done. Levels work. Detail: a.md\n"
        self.assertEqual(self.check("reply", reply).returncode, 0)
        named_web = self.check("reply", reply, "--domain", "web")
        self.assertEqual(named_web.returncode, 1)
        self.assertIn("carries text about another domain's ask", named_web.stdout)

    def test_a_state_outside_the_set_or_different_from_the_roll_call_is_flagged(self):
        outside = "### Needs you\nNothing new needs you.\n\n### Web · paused\nIt stopped. Detail: a.md\n\n### All domains\n- Web: paused\n"
        flagged = self.check("reply", outside).stdout
        self.assertIn('"### Web · paused" is not', flagged)
        self.assertIn('"- Web: paused" is not', flagged)
        mismatch = self.SKELETON.format(block="Levels work. Detail: a.md").replace("- Web: done", "- Web: working")
        self.assertIn('"Web" is done in its block and working in All domains', self.check("reply", mismatch).stdout)

    def test_the_one_paragraph_form_puts_needs_you_first_and_holds_three_sentences_with_its_opener(self):
        passing = "Nothing new needs you.\n\nWeb is done. Levels work. Detail: .scratch/a.md\n"
        self.assertEqual(self.check("reply", passing).returncode, 0)
        after = self.check("reply", "Web is done. Levels work. Detail: a.md\n\nNothing new needs you.\n")
        self.assertIn("the needs-you line must come first", after.stdout)
        long = self.check("reply", "Nothing new needs you.\n\nWeb is done. One. Two. Detail: a.md\n")
        self.assertIn("the paragraph has 4 sentences; the most is 3", long.stdout)
        paused = self.check("reply", "Nothing new needs you.\n\nWeb is paused. Levels work. Detail: a.md\n")
        self.assertIn('the paragraph must open "<Domain> is <state>."', paused.stdout)
        no_line = self.check("reply", "Web is done. Levels work. Detail: a.md\n")
        self.assertIn("no needs-you line", no_line.stdout)
        two = self.check("reply", "Nothing new needs you.\n\nWeb is done. Fine. Detail: a.md\n\niOS is idle. Fine. Detail: b.md\n")
        self.assertIn("use the full skeleton for two or more domains", two.stdout)
        numbered = self.check("reply", "1. Which first?\n\n2. Which second?\n\nWeb is done. Fine. Detail: a.md\n")
        self.assertEqual(numbered.returncode, 0, numbered.stdout)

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

    def test_a_report_as_it_arrives_with_a_time_and_the_hc_tag_passes(self):
        arrived = ('<hc from="t5">From web, 14:05 PT: Result: Levels work. Detail: a.md\n'
                   "Next: Recheck.\nNeeds the user: no\n</hc>\n")
        self.assertEqual(self.check("report", arrived).returncode, 0)
        wrapped_long = arrived.replace("Next: Recheck.\n", "Next: Recheck.\nAnd more.\n")
        self.assertIn("1 line beyond its three", self.check("report", wrapped_long).stdout)

    def report_from_terminal(self, said: str, label: str | None, terminal_known: bool = True):
        labels = {} if label is None else {"inbox.needs-you": label}
        hc_get = f"echo '{json.dumps(dict(address='t5', labels=labels))}'" if terminal_known else "echo gone >&2; exit 3"
        self.sb.write_stub("hc", hc_get)
        report = f"Result: Levels work.\nNext: Recheck.\nNeeds the user: {said}\n"
        draft = self.sb.root / "report.md"
        draft.write_text(report)
        return self.sb.run_script(COORD_SCRIPTS / "reply_check.py", "report", str(draft), env_extra={"HC_TERMINAL_ID": "t5"})

    def test_a_report_must_agree_with_its_terminals_needs_you_label(self):
        denied = self.report_from_terminal("no", "1")
        self.assertEqual(denied.returncode, 1)
        self.assertIn("label shows 1", denied.stdout)
        claimed = self.report_from_terminal("yes, merge #42?", "0")
        self.assertEqual(claimed.returncode, 1)
        self.assertIn("label shows 0", claimed.stdout)
        self.assertEqual(self.report_from_terminal("no", "0").returncode, 0)
        self.assertEqual(self.report_from_terminal("yes, merge #42?", "2").returncode, 0)

    def test_a_label_or_terminal_that_cannot_be_read_is_noted_and_does_not_fail_the_report(self):
        no_label = self.report_from_terminal("no", None)
        self.assertEqual(no_label.returncode, 0, no_label.stdout)
        self.assertIn("has no inbox.needs-you label", no_label.stdout)
        no_terminal = self.report_from_terminal("no", None, terminal_known=False)
        self.assertEqual(no_terminal.returncode, 0, no_terminal.stdout)
        self.assertIn("was not compared", no_terminal.stdout)

    def test_a_missing_file_exits_2(self):
        missing = self.sb.run_script(COORD_SCRIPTS / "reply_check.py", "reply", str(self.sb.root / "none.md"))
        self.assertEqual(missing.returncode, 2)


if __name__ == "__main__":
    unittest.main()
