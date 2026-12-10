"""Tests for reply_skeleton.py: the skeleton of a meta-coordinator's reply and the record of what was reported."""
from __future__ import annotations

import json
import subprocess
import sys
import time
import unittest

from tests.helpers import COORD_SCRIPTS, make_terminal
from tests.reply_case import FILLED_BLOCK, NOTES, PLACEHOLDER, ReplyFormatCase, coordinator, named


def with_constituents(notes: str, *domains: str) -> str:
    listed = "\n".join(f"- `{domain}`: its own coordinator." for domain in domains)
    return notes.replace("Owns.\n", f"Owns.\n\nConstituent domains:\n\n{listed}\n\nOutside this portfolio: `alpha`.\n")


class TestSkeleton(ReplyFormatCase):
    def test_lists_the_asks_then_each_child_in_portfolio_order_with_its_state(self):
        self.sb.write_notes("portfolio", NOTES.format("portfolio", "- beta first\n- then alpha"))
        self.set_terminals(
            coordinator("t1", "alpha", "idle", parent="t0", session="sess-alpha"),
            coordinator("t2", "beta", "idle", parent="t0"),
            coordinator("t3", "gamma", "working"),
            make_terminal("t4", "b1", "beta", "working"),
        )
        self.set_asks(**{"sess-alpha": ["Add a review sample to the rerun?"]})
        shown = self.skeleton()
        self.assertEqual(shown.returncode, 0, shown.stdout + shown.stderr)
        self.assertEqual(shown.stdout.splitlines(), [
            f"- beta, working: {PLACEHOLDER}",
            f"- alpha, waiting on you (1): {PLACEHOLDER}",
            "Needs you: alpha: question waits in its tab.",
        ])

    def test_a_question_the_meta_coordinator_owns_keeps_its_question_mark_and_a_childs_does_not(self):
        self.set_terminals(coordinator("t1", "alpha", "idle", parent="t0", session="sess-alpha"))
        self.terminals.write_text(json.dumps([coordinator("t0", "portfolio", "idle", session="sess-meta"),
                                              coordinator("t1", "alpha", "idle", parent="t0", session="sess-alpha")]))
        self.set_asks(**{"sess-meta": ["Which domain goes first?"], "sess-alpha": ["Merge #42?"]})
        needs_you = [line for line in self.skeleton().stdout.splitlines() if line.startswith("Needs you: ")]
        self.assertEqual(needs_you, ["Needs you: Which domain goes first?", "Needs you: alpha: question waits in its tab."])

    def test_says_nothing_new_needs_you_and_lists_a_blocked_child_as_needing_the_user(self):
        self.set_terminals(coordinator("t1", "alpha", "done", parent="t0"))
        quiet = self.skeleton()
        self.assertNotIn("Needs you", quiet.stdout)
        self.assertEqual(quiet.stdout.splitlines(), [f"- alpha, done: {PLACEHOLDER}"])
        self.set_terminals(coordinator("t1", "alpha", "blocked", parent="t0"))
        blocked = self.skeleton()
        self.assertIn("Needs you: alpha: blocked, read terminal t1.", blocked.stdout)
        self.assertIn("- alpha, blocked", blocked.stdout)

    def test_counts_the_asks_in_a_childs_notes_when_the_inbox_has_no_saved_state(self):
        self.sb.write_notes("alpha", NOTES.format("alpha", "- Pick a color. Ask: red or blue?"))
        self.set_terminals(coordinator("t1", "alpha", "idle", parent="t0"))
        self.assertEqual(self.skeleton().stdout.splitlines(), [
            f"- alpha, waiting on you (1): {PLACEHOLDER}",
            "Needs you: alpha: question waits in its tab.",
        ])

    def test_counts_the_meta_coordinators_own_ask_in_open_when_the_inbox_has_no_saved_state(self):
        self.sb.write_notes("portfolio", NOTES.format("portfolio", "- Ask: which domain goes first?"))
        self.set_terminals(coordinator("t1", "alpha", "idle", parent="t0"))
        self.assertIn("Needs you: Ask: which domain goes first?", self.skeleton().stdout.splitlines())

    def test_counts_a_childs_ask_once_when_its_label_and_its_notes_both_show_it(self):
        self.sb.write_notes("alpha", NOTES.format("alpha", "- Pick a color. Ask: red or blue?"))
        asking = coordinator("t1", "alpha", "idle", parent="t0")
        asking["labels"].update({"inbox.needs-you": "1", "inbox.status": "red or blue?"})
        self.set_terminals(asking)
        self.assertEqual(self.skeleton().stdout.splitlines(), [
            f"- alpha, waiting on you (1): {PLACEHOLDER}",
            "Needs you: alpha: question waits in its tab.",
        ])

    def test_a_domain_with_no_live_coordinator_stays_idle_though_its_notes_hold_an_ask(self):
        self.sb.write_notes("portfolio", with_constituents(NOTES.format("portfolio", "- Children report here."), "beta"))
        self.sb.write_notes("beta", NOTES.format("beta", "- Ask: red or blue?"))
        self.set_terminals()
        self.assertEqual(self.skeleton().stdout.splitlines(), [f"- beta, idle: {PLACEHOLDER}"])

    def test_does_not_count_a_childs_ask_in_notes_when_the_inbox_holds_it(self):
        self.sb.write_notes("alpha", NOTES.format("alpha", "- Pick a color. Ask: red or blue?"))
        self.set_terminals(coordinator("t1", "alpha", "idle", parent="t0", session="sess-alpha"))
        self.set_asks(**{"sess-alpha": ["red or blue?"]})
        self.assertEqual(self.skeleton().stdout.count("question waits"), 1)

    def test_a_turn_that_ended_with_a_background_task_running_still_counts_as_working(self):
        busy = coordinator("t1", "alpha", "working", parent="t0")
        busy["status"]["msg"] = "1 shell still running"
        self.assertEqual(self.roll_call(busy), ["- alpha, working"])

    def test_a_turn_that_ended_with_only_the_watcher_running_reads_idle(self):
        waiting = coordinator("t1", "alpha", "working", parent="t0")
        waiting["status"]["msg"] = "1 shell still running"
        waiting["records"] = {"b1": {"state": "working", "title": "fleet_watch.py alpha"}}
        waiting["labels"]["fleet.waiting.b1"] = "fleet_watch.py"
        self.assertEqual(self.roll_call(waiting), ["- alpha, idle"])

    def test_a_watcher_beside_a_dev_server_still_counts_as_working(self):
        busy = coordinator("t1", "alpha", "working", parent="t0")
        busy["status"]["msg"] = "2 shells still running"
        busy["records"] = {"b1": {"state": "working", "title": "fleet_watch.py alpha"},
                           "b2": {"state": "working", "title": "npm run dev"}}
        busy["labels"]["fleet.waiting.b1"] = "fleet_watch.py"
        self.assertEqual(self.roll_call(busy), ["- alpha, working"])

    def test_after_a_sent_reply_only_a_changed_domain_gets_a_block(self):
        self.sb.write_notes("portfolio", NOTES.format("portfolio", "- beta first\n- then alpha"))
        self.set_terminals(coordinator("t1", "alpha", "idle", parent="t0"), coordinator("t2", "beta", "idle", parent="t0"))
        self.assertEqual(self.skeleton().stdout.count(PLACEHOLDER), 2)
        self.assertEqual(self.sent().returncode, 0)
        unchanged = self.skeleton().stdout
        self.assertEqual(unchanged.splitlines(), ["- beta, idle: nothing new.", "- alpha, idle: nothing new."])
        self.set_terminals(coordinator("t1", "alpha", "done", parent="t0"), coordinator("t2", "beta", "idle", parent="t0"))
        state_changed = self.skeleton().stdout
        self.assertEqual(state_changed.splitlines(), [f"- beta, idle: nothing new.", f"- alpha, done: {PLACEHOLDER}"])

    def test_a_status_change_after_the_skeleton_was_printed_makes_a_block_though_the_state_is_the_same(self):
        self.set_terminals(coordinator("t1", "alpha", "idle", parent="t0"))
        self.skeleton()
        self.sent()
        later = coordinator("t1", "alpha", "idle", parent="t0")
        later["status_ms"] = (time.time() + 3600) * 1000
        self.set_terminals(later)
        self.assertIn(f"- alpha, idle: {PLACEHOLDER}", self.skeleton().stdout)

    def test_a_change_while_drafting_is_not_lost_when_the_reply_is_marked_sent(self):
        self.set_terminals(coordinator("t1", "alpha", "idle", parent="t0"))
        self.skeleton()
        self.set_terminals(coordinator("t1", "alpha", "done", parent="t0"))
        self.assertEqual(self.sent().returncode, 0)
        self.assertIn(f"- alpha, done: {PLACEHOLDER}", self.skeleton().stdout)

    def test_sent_for_named_domains_leaves_the_others_changed(self):
        self.set_terminals(coordinator("t1", "alpha", "idle", parent="t0"),
                           named(coordinator("t2", "beta", "idle", parent="t0"), tab="Web Beta"))
        self.skeleton()
        self.assertEqual(self.sent("--domain", "Web Beta").returncode, 0)
        after = self.skeleton().stdout
        self.assertIn("- Web Beta, idle: nothing new.", after)
        self.assertIn(f"- alpha, idle: {PLACEHOLDER}", after)
        unknown = self.sent("--domain", "nowhere")
        self.assertEqual(unknown.returncode, 2)
        self.assertIn("no child domain named nowhere", unknown.stderr)

    def test_sent_with_no_skeleton_printed_is_an_error(self):
        failed = self.sent()
        self.assertEqual(failed.returncode, 2)
        self.assertIn("Run reply_skeleton.py first", failed.stderr)

    def test_parallel_sent_runs_for_different_domains_all_land(self):
        domains = [f"d{n}" for n in range(6)]
        for domain in domains:
            self.sb.write_notes(domain, NOTES.format(domain, ""))
        self.sb.write_notes("portfolio", NOTES.format("portfolio", " ".join(domains)))
        self.set_terminals(*[coordinator(f"t{n + 1}", domain, "idle", parent="t0") for n, domain in enumerate(domains)])
        self.skeleton()
        runs = [subprocess.Popen([sys.executable, str(COORD_SCRIPTS / "reply_skeleton.py"), "--sent", "--domain", domain],
                                 env=self.sb.env({"HC_TERMINAL_ID": "t0"}), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                for domain in domains]
        self.assertEqual([run.wait(timeout=60) for run in runs], [0] * 6)
        self.assertNotIn(PLACEHOLDER, self.skeleton().stdout)

    def test_a_constituent_domain_with_no_live_coordinator_shows_as_idle(self):
        self.sb.write_notes("portfolio", with_constituents(NOTES.format("portfolio", "- gamma waits\n- alpha"), "gamma"))
        self.assertEqual(self.roll_call(coordinator("t1", "alpha", "working", parent="t0")), ["- gamma, idle", "- alpha, working"])

    def test_a_constituent_domain_counts_whether_or_not_its_coordinator_has_a_parent(self):
        self.sb.write_notes("portfolio", with_constituents(NOTES.format("portfolio", ""), "gamma"))
        self.assertEqual(self.roll_call(coordinator("t3", "gamma", "working")), ["- gamma, working"])

    def test_a_domain_the_open_section_mentions_is_not_a_child_without_a_parent_or_a_boundary_entry(self):
        self.sb.write_notes("portfolio", NOTES.format("portfolio", "- gamma and beta were told to rerun"))
        outside = self.roll_call(coordinator("t3", "gamma", "working"), coordinator("t2", "beta", "idle", parent="t9"))
        self.assertEqual(outside, [])

    def test_a_backticked_domain_in_another_boundary_paragraph_is_not_a_child(self):
        boundary = ("Owns.\n\nConstituent domains:\n\n- `gamma`: the gamma repo.\n  Also `beta` is mentioned here.\n"
                    "- `delta` (t9): disk.\n\nOutside this portfolio: `alpha` (t1), `beta` (t2).\n- `epsilon`: a bullet after the list.\n")
        self.sb.write_notes("portfolio", NOTES.format("portfolio", "").replace("Owns.\n", boundary))
        self.assertEqual(self.roll_call(coordinator("t1", "alpha", "idle"), coordinator("t2", "beta", "idle")),
                         ["- delta, idle", "- gamma, idle"])

    def test_two_coordinators_for_one_domain_are_reported_not_overwritten(self):
        self.set_terminals(coordinator("t1", "alpha", "idle", parent="t0"), coordinator("t2", "alpha", "working", parent="t0"))
        shown = self.skeleton().stdout
        self.assertIn("Needs you: alpha: 2 coordinators run this domain, t1, t2.", shown)
        self.assertEqual(shown.splitlines()[0], f"- alpha, working: {PLACEHOLDER}")

    def test_a_terminal_that_is_not_a_coordinator_is_an_error(self):
        self.terminals.write_text(json.dumps([make_terminal("t0", "x", "alpha", "idle")]))
        failed = self.skeleton()
        self.assertEqual(failed.returncode, 2)
        self.assertIn("not labelled as a coordinator", failed.stderr)

    def test_domains_go_by_the_sidebar_tab_name_then_the_claimed_title_then_the_domain(self):
        lines = self.roll_call(
            named(coordinator("t1", "alpha", "idle", parent="t0"), tab="Web Priority", title="Stale Title"),
            named(coordinator("t2", "beta", "idle", parent="t0"), title="Mobile"),
            coordinator("t3", "gamma", "idle", parent="t0"),
        )
        self.assertCountEqual(lines, ["- Web Priority, idle", "- Mobile, idle", "- gamma, idle"])

    def test_a_generic_tab_name_and_two_children_with_one_name_show_the_domain(self):
        generic = self.roll_call(named(coordinator("t1", "alpha", "idle", parent="t0"), tab="zsh", title="Web App"))
        self.assertEqual(generic, ["- Web App, idle"])
        shell_only = self.roll_call(named(coordinator("t1", "alpha", "idle", parent="t0"), tab="2"))
        self.assertEqual(shell_only, ["- alpha, idle"])
        twins = self.roll_call(named(coordinator("t1", "alpha", "idle", parent="t0"), tab="Web"),
                               named(coordinator("t2", "beta", "idle", parent="t0"), tab="Web"))
        self.assertCountEqual(twins, ["- alpha, idle", "- beta, idle"])

    def test_the_portfolio_notes_may_name_a_domain_by_its_sidebar_name(self):
        self.sb.write_notes("portfolio", NOTES.format("portfolio", "- Mobile first\n- then alpha"))
        lines = self.roll_call(coordinator("t1", "alpha", "idle", parent="t0"),
                               named(coordinator("t2", "beta", "idle", parent="t0"), tab="Mobile"))
        self.assertEqual(lines, ["- Mobile, idle", "- alpha, idle"])

    def test_a_child_with_several_asks_gets_one_pointer_with_the_count_and_no_ask_text(self):
        self.set_terminals(coordinator("t1", "alpha", "idle", parent="t0", session="sess-a"))
        self.set_asks(**{"sess-a": ["Switch the backup job to nightly?", "Merge #42?"]})
        needs_you = self.skeleton().stdout.splitlines()[-1]
        self.assertEqual(needs_you, "Needs you: alpha: 2 questions wait in its tab.")

    def test_a_childs_ask_names_the_sidebar_name_and_the_check_reads_it(self):
        self.set_terminals(named(coordinator("t1", "alpha", "idle", parent="t0", session="sess-a"), tab="Web Priority"))
        self.set_asks(**{"sess-a": ["Rerun on 12-22?"]})
        skeleton = self.skeleton().stdout
        self.assertIn("Needs you: Web Priority: question waits in its tab.", skeleton)
        self.assertNotIn("12-22", skeleton)
        asked = skeleton.replace("question waits in its tab.", "rerun on 12-22?")
        flagged = self.check("reply", self.written(asked))
        self.assertIn('"Web Priority: rerun on 12-22?" carries text', flagged.stdout)

    def test_the_skeleton_passes_the_check_once_its_blocks_are_written(self):
        self.set_terminals(coordinator("t1", "alpha", "done", parent="t0"), coordinator("t2", "beta", "idle", parent="t0"))
        skeleton = self.skeleton().stdout
        unwritten = self.check("reply", skeleton, from_the_skeleton=True)
        self.assertEqual(unwritten.returncode, 1)
        self.assertIn("a line is not written yet", unwritten.stdout)
        written = self.check("reply", self.written(skeleton), from_the_skeleton=True)
        self.assertEqual(written.returncode, 0, written.stdout)

    def test_the_roll_call_must_match_the_skeleton_in_children_order_and_states(self):
        self.sb.write_notes("portfolio", NOTES.format("portfolio", "- beta first\n- then alpha"))
        self.set_terminals(coordinator("t1", "alpha", "idle", parent="t0", session="sess-a"), coordinator("t2", "beta", "idle", parent="t0"))
        self.set_asks(**{"sess-a": ["One?", "Two?"]})
        reply = self.written(self.skeleton().stdout)
        self.assertEqual(self.check("reply", reply, from_the_skeleton=True).returncode, 0)
        missing = self.check("reply", reply.replace(f"- beta, idle: {FILLED_BLOCK}\n", ""), from_the_skeleton=True).stdout
        self.assertIn('"beta" is missing from the reply', missing)
        swapped = self.check("reply", "\n".join(reversed(reply.splitlines()[:2])) + "\n" + "\n".join(reply.splitlines()[2:]),
                             from_the_skeleton=True).stdout
        self.assertIn("domain lines are not in the skeleton's order: beta, alpha", swapped)
        count = self.check("reply", reply.replace("waiting on you (2)", "waiting on you (1)"), from_the_skeleton=True).stdout
        self.assertIn('"alpha" is waiting on you (2) in the skeleton and waiting on you (1) in the reply', count)
        extra = self.check("reply", reply.replace("Needs you:", "- zeta, idle: Fine.\nNeeds you:"), from_the_skeleton=True).stdout
        self.assertIn('"zeta" is in the reply but is not a child domain', extra)


if __name__ == "__main__":
    unittest.main()
