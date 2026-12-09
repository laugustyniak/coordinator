"""Shared fixtures for the reply_skeleton.py and reply_check.py tests."""
from __future__ import annotations

import json
import unittest

from tests.helpers import COORD_SCRIPTS, Sandbox, make_terminal

NOTES = "# {0}\n\n## Boundary\nOwns.\n\n## Standing yes\n\n## Open\n{1}\n\n## Done\n"
FILLED_BLOCK = "It finished. Nothing is untested. Detail: .scratch/result.md"
PLACEHOLDER = "<write this block: result, untested or next, Detail: path>"


def coordinator(address: str, domain: str, status: str, parent: str | None = None, session: str | None = None) -> dict:
    terminal = make_terminal(address, None, domain, status, role="coordinator")
    if parent:
        terminal["labels"]["fleet.parent"] = parent
    if session:
        terminal["labels"]["fleet.session"] = session
    return terminal


def named(terminal: dict, tab: str | None = None, title: str | None = None) -> dict:
    if tab:
        terminal["labels"].update({"herdr.tab": "tb1", "where": f"Work / {tab}"})
    if title:
        terminal["labels"]["inbox.title"] = title
    return terminal


class ReplyFormatCase(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox({"inbox": "off"})
        self.terminals = self.sb.root / "terms.json"
        self.store = self.sb.root / "inbox.json"
        self.sb.write_notes("portfolio", NOTES.format("portfolio", "- Children report here."))
        for domain in ("alpha", "beta", "gamma"):
            self.sb.write_notes(domain, NOTES.format(domain, ""))

    def tearDown(self):
        self.sb.cleanup()

    def set_terminals(self, *terminals):
        self.terminals.write_text(json.dumps([coordinator("t0", "portfolio", "idle"), *terminals]))

    def set_asks(self, **asks_by_session):
        self.store.write_text(json.dumps({
            f"s:{session}": {"ledger": {"items": [dict(kind="ask", ask=ask, at=1) for ask in asks], "findings": []}}
            for session, asks in asks_by_session.items()
        }))

    def skeleton(self, *args):
        return self.sb.run_script(COORD_SCRIPTS / "reply_skeleton.py", "--terminals", str(self.terminals),
                                  "--inbox-store", str(self.store), *args, env_extra={"HC_TERMINAL_ID": "t0"})

    def sent(self, *args):
        return self.sb.run_script(COORD_SCRIPTS / "reply_skeleton.py", "--sent", *args, env_extra={"HC_TERMINAL_ID": "t0"})

    def check(self, kind, text, *args, from_the_skeleton=False):
        draft = self.sb.root / "draft.md"
        draft.write_text(text)
        return self.sb.run_script(COORD_SCRIPTS / "reply_check.py", kind, str(draft), *args,
                                  env_extra={"HC_TERMINAL_ID": "t0" if from_the_skeleton else ""})

    def written(self, skeleton: str) -> str:
        return skeleton.replace(PLACEHOLDER, FILLED_BLOCK)

    def roll_call(self, *terminals):
        self.set_terminals(*terminals)
        shown = self.skeleton()
        self.assertEqual(shown.returncode, 0, shown.stdout + shown.stderr)
        return shown.stdout.split("### All domains\n")[1].splitlines()
