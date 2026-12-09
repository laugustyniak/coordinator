#!/usr/bin/env python3
"""
Print the skeleton of a meta-coordinator's reply: the user's open asks, one
block to write for each child domain that changed, and the roll call of
every child domain with its state.

  reply_skeleton.py            print the skeleton
  reply_skeleton.py --sent     record that a reply went out, so the next
                               skeleton shows only what changed after it

A question the meta-coordinator owns keeps its text, and may end in "?". A
child's question is a pointer ending in a period, so the user answers it once,
in the child's own inbox.

Write only the sentences in each block, then run reply_check.py reply on the
draft. The Reply section of the meta-coordinator skill says what each block
holds.

The child domains are the coordinators whose terminal carries
fleet.parent=<this terminal's address>, or whose herdr-core parent it is.
Each is shown by the name the user sees in Herdr's sidebar: its coordinator's
tab name, else the inbox.title label the claim step set, else the domain. A
generic tab name, such as "zsh", is skipped, and so are the names of two
children that match. The domain shows instead. Children go in the order the
portfolio notes' Open section first names them, by domain or by that name,
and the rest by name after them.

A child's state, first match wins:

  blocked            its coordinator or a delegate shows a permission dialog or an error
  waiting on you (n) its coordinator's or delegates' inboxes hold n questions and tasks
  working            its coordinator or a delegate is mid-turn
  done               its coordinator's turn ended and its status is done
  idle               anything else

A domain changed when its state differs from the one recorded by --sent (kept by domain, so a renamed tab changes nothing), or
its coordinator or a delegate changed status after that time. Before the
first --sent, every domain changed. The record is
<state_dir>/reply-stamp.json, with one entry for each meta-coordinator domain.

Exit status: 0 printed, 2 a source could not be read.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402
import fleet  # noqa: E402
import inbox_state  # noqa: E402
from background_tasks import is_working  # noqa: E402
from coordinator_claim import is_tab_explicitly_named  # noqa: E402
from fleet import CheckError  # noqa: E402
from notes_files import open_section_of  # noqa: E402
from reply_check import NEEDS_YOU_HEADING, NOTHING_NEEDS_YOU, PLACEHOLDER, ROLL_CALL_HEADING  # noqa: E402
from watch_cache import load_json, save_json_atomic  # noqa: E402

STAMP_FILE = fleet.STATE_DIR / "reply-stamp.json"
ASK_CHARS = 100
NEEDS_A_LOOK = {"blocked", "error"}


def asks_of(agent: dict, saved_inbox: dict) -> list[str]:
    """The questions and tasks the agent's inbox holds, one line each."""
    saved = saved_inbox.get(fleet.session_of(agent))
    if saved:
        texts = [item.get("ask") or item.get("title") or item.get("kind") or "ask" for item in saved["ledger"]["items"]]
    elif agent["inbox_asks"]:
        texts = [agent["inbox_status"] or "ask"] * agent["inbox_asks"]
    else:
        texts = []
    return [" ".join(text.split())[:ASK_CHARS] for text in texts]


def display_name(coordinator: dict, domain: str) -> str:
    """The name the user sees for the domain in Herdr's sidebar: the coordinator's tab name, else the title
    the claim step recorded, else the domain. A generic tab name, such as a shell's, does not count."""
    for name in (coordinator.get("tab_label"), coordinator.get("inbox_title")):
        name = " ".join((name or "").replace(":", " ").split())
        if name and is_tab_explicitly_named({"name": name}):
            return name
    return domain


def portfolio_order(names: dict[str, str], open_items: str) -> list[str]:
    """Domains by where the Open section first names each one, by domain or by its display name, then the rest by name."""
    def first_mention(domain: str) -> int:
        spellings = {r"[\s-]+".join(re.escape(word) for word in domain.split("-")), re.escape(names[domain])}
        found = [m.start() for spelling in spellings
                 if (m := re.search(rf"(?<![\w-]){spelling}(?![\w-])", open_items, re.IGNORECASE))]
        return min(found, default=len(open_items))
    return sorted(names, key=lambda domain: (first_mention(domain), domain))


def state_of(agents: list[dict], ask_count: int) -> str:
    if any(agent["status"] in NEEDS_A_LOOK for agent in agents):
        return "blocked"
    if ask_count:
        return f"waiting on you ({ask_count})"
    if any(is_working(agent) for agent in agents):
        return "working"
    return "done" if agents[0]["status"] == "done" else "idle"


def collect(args: argparse.Namespace) -> dict:
    herd = fleet.Fleet(args.terminals)
    portfolio = herd.own_domain()
    meta = herd.coordinator_of(portfolio)
    child_coordinators = {
        agent["domain"]: agent for agent in herd.agents
        if agent.get("role") == "coordinator" and agent.get("domain") and agent["domain"] != portfolio
        and meta["address"] in (agent.get("fleet_parent"), agent.get("parent"))
    }
    if args.inbox_store:
        saved_inbox = inbox_state.saved_inbox(Path(args.inbox_store))
    elif config.effective_config(portfolio)["inbox"] == "off":
        saved_inbox = {}
    else:
        saved_inbox = inbox_state.saved_inbox(inbox_state.inbox_store())

    needs_you = asks_of(meta, saved_inbox)
    children = []
    names = {domain: display_name(agent, domain) for domain, agent in child_coordinators.items()}
    shared = {name for name in names.values() if list(names.values()).count(name) > 1}
    names = {domain: domain if name in shared else name for domain, name in names.items()}
    for domain in portfolio_order(names, open_section_of(portfolio)):
        coordinator = child_coordinators[domain]
        try:
            delegates = [member["agent"] for member in herd.members_of(domain)]
        except CheckError:
            delegates = []
        agents = [coordinator, *delegates]
        asks = [ask for agent in agents for ask in asks_of(agent, saved_inbox)]
        needs_you += [f"{names[domain]}: blocked, read terminal {agent['address']}"
                      for agent in agents if agent["status"] in NEEDS_A_LOOK]
        needs_you += [f"{names[domain]}: question waits in its inbox ({ask.replace('?', '').rstrip('. ')})." for ask in asks]
        since = [agent["status_since"].timestamp() for agent in agents if agent.get("status_since")]
        children.append(dict(domain=domain, name=names[domain], state=state_of(agents, len(asks)), changed_at=max(since, default=0)))
    return dict(portfolio=portfolio, needs_you=needs_you, children=children)


def changed(children: list[dict], stamp: dict | None) -> list[dict]:
    if not stamp:
        return children
    return [child for child in children
            if stamp["states"].get(child["domain"]) != child["state"] or child["changed_at"] > stamp["at"]]


def read_stamp(portfolio: str) -> dict | None:
    stamps = load_json(STAMP_FILE)
    stamp = stamps.get(portfolio) if isinstance(stamps, dict) else None
    is_whole = isinstance(stamp, dict) and isinstance(stamp.get("at"), (int, float)) and isinstance(stamp.get("states"), dict)
    return stamp if is_whole else None


def render(state: dict, stamp: dict | None) -> str:
    out = [f"### {NEEDS_YOU_HEADING}"]
    out += [f"{number}. {ask}" for number, ask in enumerate(state["needs_you"], 1)] or [NOTHING_NEEDS_YOU]
    for child in changed(state["children"], stamp):
        out += ["", f"### {child['name']} · {child['state']}", PLACEHOLDER]
    out += ["", f"### {ROLL_CALL_HEADING}"] + [f"- {child['name']}: {child['state']}" for child in state["children"]]
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sent", action="store_true", help="record that a reply went out")
    parser.add_argument("--terminals", metavar="FILE", help="read a saved JSON list of `hc get` output")
    parser.add_argument("--inbox-store", metavar="FILE", help="read a saved copy of the inbox mod's state")
    args = parser.parse_args()
    try:
        state = collect(args)
        stamps = load_json(STAMP_FILE)
        stamps = stamps if isinstance(stamps, dict) else {}
        if args.sent:
            stamps[state["portfolio"]] = dict(at=time.time(), states={c["domain"]: c["state"] for c in state["children"]})
            STAMP_FILE.parent.mkdir(parents=True, exist_ok=True)
            save_json_atomic(STAMP_FILE, stamps)
            print(f"recorded: the next skeleton for {state['portfolio']} shows what changes after now")
            return 0
        print(render(state, read_stamp(state["portfolio"])))
        return 0
    except (CheckError, OSError, KeyError, TypeError, ValueError) as error:
        print(f"reply_skeleton: {type(error).__name__}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
