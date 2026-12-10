"""Tests for reply_check.py: a meta-coordinator's reply and a child's report up."""
from __future__ import annotations

import json
import unittest

from tests.helpers import COORD_SCRIPTS
from tests.reply_case import ReplyFormatCase


class TestReplyCheck(ReplyFormatCase):
    REPLY = "- Web, done: {news}\n- iOS, idle: nothing new.\n"

    def test_a_domain_line_over_three_sentences_is_flagged(self):
        three = self.check("reply", self.REPLY.format(news="Levels work. The cap is untested. It reruns later."))
        self.assertEqual(three.returncode, 0, three.stdout)
        four = self.check("reply", self.REPLY.format(news="Levels work. The cap is untested. It reruns later. Done."))
        self.assertEqual(four.returncode, 1)
        self.assertIn('the "Web" line has 4 sentences; the most is 3', four.stdout)

    def test_a_sentence_that_starts_in_lowercase_still_counts_and_an_abbreviation_does_not(self):
        reply = self.REPLY.format(news="Levels work. the cap is untested. it reruns later. so it waits.")
        self.assertIn("has 4 sentences", self.check("reply", reply).stdout)
        abbreviation = self.REPLY.format(news="Levels work, e.g. the cap.")
        self.assertEqual(self.check("reply", abbreviation).returncode, 0)

    def test_a_path_is_flagged_only_when_it_is_given_as_a_detail_line(self):
        flagged = self.check("reply", self.REPLY.format(news="Levels work. Detail: .scratch/a.md"))
        self.assertIn('the "Web" line has a "Detail:" path', flagged.stdout)

    def test_a_markdown_heading_is_flagged_and_so_is_text_that_is_not_a_domain_line(self):
        flagged = self.check("reply", "### Web · done\nLevels work.\n\n- Web, idle: nothing new.\nAll domains are idle.\n").stdout
        self.assertIn('"### Web · done" is a Markdown heading', flagged)
        self.assertIn('"Levels work." is not a "- <Domain>, <state>: <news>" line', flagged)
        self.assertIn('"All domains are idle." is not a', flagged)

    def test_a_state_outside_the_set_is_flagged(self):
        flagged = self.check("reply", "- Web, paused: It stopped.\n").stdout
        self.assertIn('"- Web, paused: It stopped." is not a "- <Domain>, <state>: <news>" line', flagged)

    def test_a_domain_appears_once(self):
        flagged = self.check("reply", "- Web, done: Fine.\n- Web, done: Also fine.\n").stdout
        self.assertIn('"Web" has more than one line', flagged)

    def test_needs_you_lines_come_last(self):
        late = self.check("reply", "- Web, idle: nothing new.\nNeeds you: Which first?\n- iOS, idle: nothing new.\n")
        self.assertIn('comes after a "Needs you:" line, which goes last', late.stdout)
        last = self.check("reply", "- Web, idle: nothing new.\n- iOS, idle: nothing new.\nNeeds you: Which first?\nNeeds you: Which second?\n")
        self.assertEqual(last.returncode, 0, last.stdout)

    def test_a_needs_you_line_for_another_domains_question_is_the_pointer_and_nothing_more(self):
        lines = "- Local Setup, waiting on you (1): nothing new.\n- Web, idle: nothing new.\n"
        asked = self.check("reply", lines + "Needs you: Local Setup: merge #42 now, squash or merge commit?\n")
        self.assertEqual(asked.returncode, 1)
        self.assertIn('as in "Local Setup: question waits in its tab."', asked.stdout)
        quoted = self.check("reply", lines + "Needs you: Local Setup: question waits in its tab (merge #42).\n")
        self.assertIn("carries text about another domain's ask", quoted.stdout)
        paraphrased = self.check("reply", lines + "Needs you: Local Setup: merge question for #42 waits in its tab.\n")
        self.assertEqual(paraphrased.returncode, 1)
        for allowed in ("question waits in its tab.", "2 questions wait in its tab.", "blocked, read terminal t5.",
                        "2 coordinators run this domain, t5, t6."):
            pointer = self.check("reply", lines + f"Needs you: Local Setup: {allowed}\n")
            self.assertEqual(pointer.returncode, 0, pointer.stdout)
        own = self.check("reply", lines + "Needs you: Which domain goes first?\nNeeds you: Release plan: ship Friday?\n")
        self.assertEqual(own.returncode, 0, own.stdout)

    def test_the_domain_option_names_a_domain_for_the_needs_you_check(self):
        reply = "- Web, idle: nothing new.\nNeeds you: iOS: add a sample?\n"
        self.assertEqual(self.check("reply", reply).returncode, 0)
        named_ios = self.check("reply", reply, "--domain", "ios")
        self.assertEqual(named_ios.returncode, 1)
        self.assertIn("carries text about another domain's ask", named_ios.stdout)

    def test_the_example_reply_passes(self):
        example = ("- Machine Resources, done: the M2 is back. Its battery had run flat, and it now answers on AC power with the lid closed. Idle until 12-13.\n"
                   "- Herdr Setup, working: merging #51, measuring #50 again, reloading your layout.\n"
                   "- Agent Setup, done: nothing new.\n")
        self.assertEqual(self.check("reply", example).returncode, 0)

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

    def stub_terminals(self, **labels_by_terminal):
        cases = "".join(f"  {address}) echo '{json.dumps(dict(address=address, labels=labels))}' ;;\n"
                        for address, labels in labels_by_terminal.items())
        self.sb.write_stub("hc", f'case "$2" in\n{cases}  *) echo gone >&2; exit 3 ;;\nesac\n')

    def report(self, said: str, *args, tag: str | None = None, checked_from: str = "t5"):
        report = f"Result: Levels work.\nNext: Recheck.\nNeeds the user: {said}\n"
        if tag:
            report = f'<hc from="{tag}">{report}</hc>\n'
        draft = self.sb.root / "report.md"
        draft.write_text(report)
        return self.sb.run_script(COORD_SCRIPTS / "reply_check.py", "report", str(draft), *args,
                                  env_extra={"HC_TERMINAL_ID": checked_from})

    def report_from_terminal(self, said: str, label: str | None, terminal_known: bool = True):
        if terminal_known:
            self.stub_terminals(t5={} if label is None else {"inbox.needs-you": label})
        else:
            self.stub_terminals()
        return self.report(said)

    def test_a_report_must_agree_with_its_terminals_needs_you_label(self):
        denied = self.report_from_terminal("no", "1")
        self.assertEqual(denied.returncode, 1)
        self.assertIn("label shows 1", denied.stdout)
        claimed = self.report_from_terminal("yes, merge #42?", "0")
        self.assertEqual(claimed.returncode, 1)
        self.assertIn("count is 0", claimed.stdout)
        self.assertEqual(self.report_from_terminal("no", "0").returncode, 0)
        self.assertEqual(self.report_from_terminal("yes, merge #42?", "2").returncode, 0)

    def test_a_label_or_terminal_that_cannot_be_read_is_noted_and_does_not_fail_the_report(self):
        no_label = self.report_from_terminal("no", None)
        self.assertEqual(no_label.returncode, 0, no_label.stdout)
        self.assertIn("has no inbox.needs-you label, and no inbox serves it", no_label.stdout)
        self.stub_terminals(t5={"inbox.session": "s5", "inbox.stop": "Signed out"})
        stopped = self.report("yes, merge #42?")
        self.assertEqual(stopped.returncode, 0, stopped.stdout)
        self.assertIn("shows a stop", stopped.stdout)
        no_terminal = self.report_from_terminal("no", None, terminal_known=False)
        self.assertEqual(no_terminal.returncode, 0, no_terminal.stdout)
        self.assertIn("was not compared", no_terminal.stdout)

    def test_a_missing_label_on_a_terminal_the_inbox_serves_counts_as_0(self):
        self.stub_terminals(t5={"inbox.session": "s5"})
        claimed = self.report("yes, merge #42?")
        self.assertEqual(claimed.returncode, 1)
        self.assertIn("t5's inbox.needs-you count is 0", claimed.stdout)
        self.assertEqual(self.report("no").returncode, 0)

    def test_a_received_report_is_checked_against_the_terminal_in_its_hc_tag(self):
        self.stub_terminals(t0={"inbox.session": "s0", "inbox.needs-you": "2"}, t5={"inbox.session": "s5"},
                            t7={"inbox.session": "s7", "inbox.needs-you": "1"})
        true_no = self.report("no", tag="t5", checked_from="t0")
        self.assertEqual(true_no.returncode, 0, true_no.stdout)
        false_no = self.report("no", tag="t7", checked_from="t0")
        self.assertEqual(false_no.returncode, 1)
        self.assertIn("terminal t7's inbox.needs-you label shows 1", false_no.stdout)
        named = self.report("no", "--terminal", "t7", tag="t5", checked_from="t0")
        self.assertEqual(named.returncode, 1)
        self.assertIn("terminal t7's", named.stdout)

    def test_a_missing_file_exits_2(self):
        missing = self.sb.run_script(COORD_SCRIPTS / "reply_check.py", "reply", str(self.sb.root / "none.md"))
        self.assertEqual(missing.returncode, 2)


if __name__ == "__main__":
    unittest.main()
