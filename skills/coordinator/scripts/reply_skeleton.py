#!/usr/bin/env python3
"""
Print the skeleton of a meta-coordinator's reply: one line for each child
domain with its state, and a Needs you line for each ask or problem that waits
on the user.

  reply_skeleton.py                         print the skeleton
  reply_skeleton.py --sent                  a reply covering every domain went out
  reply_skeleton.py --sent --domain NAME    a reply covering only these domains went
                                            out; repeatable, by name or domain

Run it once for each reply. It saves what it printed, and --sent records that
snapshot as reported, so a change made while you draft shows in the next
skeleton. The next skeleton has a line to write only for a domain that changed
after the snapshot --sent recorded for it, and "nothing new." on the others.
Before any --sent, every domain changed.
The records are in <state_dir>/reply-stamp.json, under one lock.

Without the inbox mod's saved state, a domain's asks are the sentences of its
notes' Open section that hold one, such as "Ask: ...", and the
meta-coordinator's own are in the portfolio notes' Open section.

A question the meta-coordinator owns keeps its text, and may end in "?". A
child's question is a pointer with no ask text, "<domain>: question waits in
its tab.", so the user answers it once, in the child's own tab.

Replace each placeholder with the news in one to three short sentences, then
run reply_check.py reply on the draft. The Reply section of the
meta-coordinator skill says what each line holds.

The child domains are the coordinators whose terminal carries
fleet.parent=<this terminal's address>, or whose herdr-core parent it is,
and each domain the portfolio notes' Boundary section lists as a constituent
domain. That list follows a line starting "Constituent domains": each bullet
starts with the domain in backticks, and the list ends at the first line that
is neither a bullet nor an indented continuation. Other backticked words in
Boundary do not count, and neither does a domain the Open section mentions.
A domain with no live coordinator shows as idle. Two coordinators for one domain show as one
domain, with a Needs you line that names both terminals.

Each is shown by the name the user sees in Herdr's sidebar: its coordinator's
tab name, else the inbox.title label the claim step set, else the domain. A
generic tab name, such as "zsh", is skipped, and so are the names of two
children that match. The domain shows instead. Children go in the order the
portfolio notes' Open section first names them, by domain or by that name,
and the rest by name after them.

A child's state, first match wins:

  blocked            its coordinator or a delegate shows a permission dialog or an error
  waiting on you (n) its coordinator's or delegates' inboxes hold n questions and tasks
  working            its coordinator or a delegate has the status working, unless every
                     task it still runs is labelled fleet.waiting.<task ID>, as the
                     fleet watcher does, so the session only waits
  done               its coordinator's turn ended and its status is done
  idle               anything else

A domain changed when its state differs from the one recorded, or its
coordinator or a delegate changed status after that time. The record is kept
by domain, so a renamed tab changes nothing.

Exit status: 0 printed, 2 a source could not be read.
"""

from __future__ import annotations

import argparse
import fcntl
import os
import re
import sys
import time
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backlog  # noqa: E402
import config  # noqa: E402
import fleet  # noqa: E402
import inbox_state  # noqa: E402
from coordinator_claim import is_tab_explicitly_named  # noqa: E402
from fleet import CheckError  # noqa: E402
from notes_files import domain_files, open_section_of, section_text  # noqa: E402
from reply_check import NEEDS_YOU_PREFIX, NOTHING_NEW, PLACEHOLDER, STAMP_FILENAME, plain  # noqa: E402
from watch_cache import load_json, save_json_atomic  # noqa: E402

STAMP_FILE = fleet.STATE_DIR / STAMP_FILENAME
ASK_CHARS = 100
CONSTITUENT_LINE = "Constituent domains"
CONSTITUENT_BULLET = re.compile(r"^[-*]\s+`([^`]+)`")
NEEDS_A_LOOK = {"blocked", "error"}


@contextmanager
def stamp_lock():
    """Held from reading the record to writing it, so two runs update it in turn."""
    STAMP_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(f"{STAMP_FILE}.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def read_records() -> dict:
    records = load_json(STAMP_FILE)
    records = records if isinstance(records, dict) else {}
    for key in ("reported", "pending"):
        records[key] = records[key] if isinstance(records.get(key), dict) else {}
    return records


def shortened(text: str) -> str:
    """The text cut at a word boundary within ASK_CHARS, with an ellipsis when it was cut."""
    if len(text) <= ASK_CHARS:
        return text
    return text[:ASK_CHARS + 1].rsplit(" ", 1)[0].rstrip(",;:. ") + "…"


def asks_of(agent: dict, saved_inbox: dict) -> list[str]:
    """The questions and tasks the agent's inbox holds, one line each."""
    saved = saved_inbox.get(fleet.session_of(agent))
    if saved:
        texts = [item.get("ask") or item.get("title") or item.get("kind") or "ask" for item in saved["ledger"]["items"]]
    elif agent["inbox_asks"]:
        texts = [agent["inbox_status"] or "ask"] * agent["inbox_asks"]
    else:
        texts = []
    return [shortened(" ".join(text.split())) for text in texts]


def pointer_to_asks(count: int) -> str:
    return "question waits in its tab." if count == 1 else f"{count} questions wait in its tab."


def display_name(coordinators: list[dict], domain: str) -> str:
    """The name the user sees for the domain in Herdr's sidebar: its coordinator's tab name, else the title
    the claim step recorded, else the domain. A generic tab name, such as a shell's, does not count."""
    for coordinator in coordinators:
        for name in (coordinator.get("tab_label"), coordinator.get("inbox_title")):
            name = " ".join((name or "").replace(":", " ").split())
            if name and is_tab_explicitly_named({"name": name}):
                return name
    return domain


def inbox_holds_asks(args: argparse.Namespace, domain: str) -> bool:
    """The inbox is on for the domain and its saved state exists, so it, not the notes, holds the asks."""
    return inbox_state.is_installed(inbox_state.store_to_read(args.inbox_store, config.effective_config(domain)["inbox"] != "off"))


def notes_open_section(domain: str) -> str:
    """The domain's Open section, empty for a domain with no notes file."""
    try:
        return open_section_of(domain)
    except CheckError:
        return ""


def constituent_domains(portfolio: str) -> list[str]:
    """The domains the portfolio notes' Boundary section lists after its "Constituent domains" line,
    by the first backticked word of each bullet."""
    boundary = section_text(domain_files(portfolio).text(), "## Boundary").splitlines()
    starts = [number for number, line in enumerate(boundary) if line.startswith(CONSTITUENT_LINE)]
    domains = []
    for line in boundary[starts[0] + 1:] if starts else []:
        bullet = CONSTITUENT_BULLET.match(line)
        if bullet:
            domains.append(bullet.group(1))
        elif line.strip() and not line[0].isspace():
            break
    return domains


def mention_at(open_items: str, *names: str) -> int | None:
    """Where the Open section first names the domain or one of its other names, a hyphen or space apart."""
    found = []
    for name in names:
        words = r"[\s-]+".join(re.escape(word) for word in re.split(r"[\s-]+", name) if word)
        match = re.search(rf"(?<![\w-]){words}(?![\w-])", open_items, re.IGNORECASE)
        if match:
            found.append(match.start())
    return min(found, default=None)


def portfolio_order(names: dict[str, str], open_items: str) -> list[str]:
    """Domains by where the Open section first names each one, then the rest by name."""
    def first_mention(domain: str) -> int:
        at = mention_at(open_items, domain, names[domain])
        return len(open_items) if at is None else at
    return sorted(names, key=lambda domain: (first_mention(domain), domain))


def state_of(agents: list[dict], ask_count: int, coordinators: list[dict]) -> str:
    if any(agent["status"] in NEEDS_A_LOOK for agent in agents):
        return "blocked"
    if ask_count:
        return f"waiting on you ({ask_count})"
    if any(agent["status"] == "working" and not agent.get("only_waiting") for agent in agents):
        return "working"
    return "done" if coordinators and coordinators[0]["status"] == "done" else "idle"


def collect(args: argparse.Namespace) -> dict:
    herd = fleet.Fleet(args.terminals)
    portfolio = herd.own_domain()
    meta = herd.coordinator_of(portfolio)
    open_items = open_section_of(portfolio)
    coordinators: dict[str, list[dict]] = {}
    for agent in herd.agents:
        if agent.get("role") == "coordinator" and agent.get("domain") and agent["domain"] != portfolio:
            coordinators.setdefault(agent["domain"], []).append(agent)
    under_meta = {domain: any(meta["address"] in (a.get("fleet_parent"), a.get("parent")) for a in agents)
                  for domain, agents in coordinators.items()}
    domains = [domain for domain, is_child in under_meta.items() if is_child]
    domains += [domain for domain in constituent_domains(portfolio) if domain != portfolio and domain not in domains]
    saved_inbox = inbox_state.saved_inbox(inbox_state.store_to_read(
        args.inbox_store, config.effective_config(portfolio)["inbox"] != "off"))

    needs_you = asks_of(meta, saved_inbox)
    if not needs_you and not inbox_holds_asks(args, portfolio):
        needs_you = [shortened(ask) for ask in backlog.open_asks(open_items)]
    names = {domain: display_name(coordinators.get(domain, []), domain) for domain in domains}
    shared = {name for name in names.values() if list(names.values()).count(name) > 1}
    names = {domain: domain if name in shared else name for domain, name in names.items()}
    children = []
    for domain in portfolio_order(names, open_items):
        own = coordinators.get(domain, [])
        try:
            delegates = [member["agent"] for member in herd.members_of(domain)]
        except CheckError:
            delegates = []
        agents = [*own, *delegates]
        asks = [ask for agent in agents for ask in asks_of(agent, saved_inbox)]
        if agents and not asks and not inbox_holds_asks(args, domain):
            asks = [shortened(ask) for ask in backlog.open_asks(notes_open_section(domain))]
        if len(own) > 1:
            needs_you.append(f"{names[domain]}: {len(own)} coordinators run this domain, {', '.join(a['address'] for a in own)}.")
        needs_you += [f"{names[domain]}: blocked, read terminal {agent['address']}."
                      for agent in agents if agent["status"] in NEEDS_A_LOOK]
        if asks:
            needs_you.append(f"{names[domain]}: {pointer_to_asks(len(asks))}")
        since = [agent["status_since"].timestamp() for agent in agents if agent.get("status_since")]
        children.append(dict(domain=domain, name=names[domain], state=state_of(agents, len(asks), own),
                             changed_at=max(since, default=0)))
    return dict(portfolio=portfolio, terminal=meta["address"], needs_you=needs_you, children=children)


def changed(children: list[dict], reported: dict) -> list[dict]:
    return [child for child in children
            if child["domain"] not in reported
            or reported[child["domain"]]["state"] != child["state"]
            or child["changed_at"] > reported[child["domain"]]["at"]]


def render(state: dict, reported: dict) -> str:
    changed_domains = {child["domain"] for child in changed(state["children"], reported)}
    out = [f"- {child['name']}, {child['state']}: {PLACEHOLDER if child['domain'] in changed_domains else NOTHING_NEW}"
           for child in state["children"]]
    return "\n".join(out + [f"{NEEDS_YOU_PREFIX}{ask}" for ask in state["needs_you"]])


def mark_sent(terminal: str, covered: list[str]) -> str:
    with stamp_lock():
        records = read_records()
        pending = records["pending"].get(terminal)
        if not pending:
            raise CheckError("no skeleton was printed from this terminal. Run reply_skeleton.py first")
        children = pending["children"]
        if covered:
            wanted = {plain(name) for name in covered}
            known = {plain(c["name"]) for c in children} | {plain(c["domain"]) for c in children}
            unknown = sorted(wanted - known)
            if unknown:
                raise CheckError(f"no child domain named {', '.join(unknown)}. The skeleton shows: "
                                 + ", ".join(c["name"] for c in children))
            children = [c for c in children if {plain(c["name"]), plain(c["domain"])} & wanted]
        reported = records["reported"].setdefault(pending["portfolio"], {})
        for child in children:
            reported[child["domain"]] = dict(state=child["state"], at=pending["at"])
        save_json_atomic(STAMP_FILE, records)
    return f"recorded {len(children)} of {len(pending['children'])} domains as reported to the user"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sent", action="store_true", help="record that a reply went out")
    parser.add_argument("--domain", action="append", default=[], metavar="NAME",
                        help="with --sent: a domain the reply covered, by name or domain; repeatable")
    parser.add_argument("--terminals", metavar="FILE", help="read a saved JSON list of hc get output")
    parser.add_argument("--inbox-store", metavar="FILE", help="read a saved copy of the inbox mod's state")
    args = parser.parse_args()
    try:
        if args.domain and not args.sent:
            parser.error("--domain goes with --sent")
        if args.sent:
            terminal = os.environ.get("HC_TERMINAL_ID")
            if not terminal:
                raise CheckError("HC_TERMINAL_ID is unset: run this in the meta-coordinator's terminal")
            print(mark_sent(terminal, args.domain))
            return 0
        state = collect(args)
        with stamp_lock():
            records = read_records()
            records["pending"][state["terminal"]] = dict(
                portfolio=state["portfolio"], at=time.time(),
                children=[dict(domain=c["domain"], name=c["name"], state=c["state"]) for c in state["children"]])
            save_json_atomic(STAMP_FILE, records)
        print(render(state, records["reported"].get(state["portfolio"], {})))
        return 0
    except (CheckError, OSError, KeyError, TypeError, ValueError) as error:
        print(f"reply_skeleton: {type(error).__name__}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
