#!/usr/bin/env python3
"""
The line of coordinators waiting for a global delegate slot.

  slot_queue.py                               print the line, the free slots, open turns and who holds the slots
  slot_queue.py --order DOMAIN [DOMAIN ...]   waiting domains named here go first, in this order
  slot_queue.py --order                       clear the order: first refusal decides again
  slot_queue.py --leave [--domain DOMAIN]     this coordinator no longer waits

A coordinator waits from its first global refusal by delegate_cap.py, an
entry "refused: global_cap" or "refused: queue" in <state_dir>/cap-checks.jsonl.
That time is its place in the line. It waits until a step that adds a
working delegate is allowed, it runs --leave, or two turns in a row run out
unused. A turn that runs out unused moves it to the back of the line.

A turn is one waiting coordinator's claim on a free slot. Its own
`fleet_watch.py --domain` gives it, by writing a "turn" entry and printing
"slot free", when the coordinator is among the first waiters the free slots
cover and the slot has stayed free for SLOT_FREE_SECONDS. A turn lasts until
the coordinator's next allowed step or refusal, or TURN_SECONDS.

The line skips a waiter, keeping its place, while its domain is at its own
max_working_delegates, or while no watcher can wake it: none runs on
<state_dir>/watch/<domain>.json, or the one that runs predates slot turns.

Free slots are max_global_working_delegates minus the delegates working and
the slots held. A start or send that was allowed holds a slot until its
delegate shows working, for at most HOLD_SECONDS. A delegate that settled
less than HOLD_SECONDS ago holds its slot for a send from its own coordinator.

--order writes <state_dir>/slot-order.json. Waiting domains it does not name
follow, by place.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import sys
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402
import fleet  # noqa: E402
from background_tasks import is_working  # noqa: E402
from watch_cache import load_json, save_json_atomic  # noqa: E402
from watch_lock import watcher_running  # noqa: E402

LOG = fleet.STATE_DIR / "cap-checks.jsonl"
ORDER_FILE = fleet.STATE_DIR / "slot-order.json"
TURN_SECONDS = 300
HOLD_SECONDS = 180
SLOT_FREE_SECONDS = 10
UNUSED_TURNS_THAT_END_A_WAIT = 2
LOG_WINDOW_SECONDS = 7 * 24 * 3600
LOG_TAIL_BYTES = 4 * 1024 * 1024
JOINS_THE_LINE = {"refused: global_cap", "refused: queue"}
SETTLED = {"idle", "done", "blocked", "error"}
COORDINATOR_PREFIX = "coordinator-"
NAMES_SHOWN_PER_DOMAIN = 3


def record(entry: dict) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as log:
            log.write(json.dumps(dict(at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), **entry)) + "\n")
    except OSError:
        pass


@contextmanager
def log_lock():
    """Held by delegate_cap.py from reading the log to writing its decision, so two checks decide in turn."""
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(f"{LOG}.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def agent_name(agent: dict) -> str:
    return agent.get("name") or agent["address"]


def seconds(text) -> float | None:
    try:
        return dt.datetime.fromisoformat(text).timestamp()
    except (TypeError, ValueError):
        return None


def read_entries(now: float) -> list[dict]:
    """The log's entries from the last LOG_WINDOW_SECONDS, each with "at" in epoch seconds."""
    try:
        with open(LOG, "rb") as log:
            start = max(0, log.seek(0, 2) - LOG_TAIL_BYTES)
            log.seek(start)
            lines = log.read().split(b"\n")
    except OSError:
        return []
    entries = []
    for raw in lines[1:] if start else lines:
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        at = seconds(entry.get("at")) if isinstance(entry, dict) else None
        if at is not None and at >= now - LOG_WINDOW_SECONDS:
            entries.append(dict(entry, at=at))
    return entries


def domain_of(entry: dict) -> str | None:
    coordinator = entry.get("coordinator")
    if isinstance(coordinator, str) and coordinator.startswith(COORDINATOR_PREFIX):
        return coordinator[len(COORDINATOR_PREFIX):]
    return None


def turn_ran_out(wait: dict, at: float) -> bool:
    """Close a turn that ran out unused by `at`, moving the waiter to the back. True when that ends its wait."""
    if wait["turn"] is None or at < wait["turn"] + TURN_SECONDS:
        return False
    wait["place"] = wait["turn"] + TURN_SECONDS
    wait["turn"] = None
    wait["unused"] += 1
    return wait["unused"] >= UNUSED_TURNS_THAT_END_A_WAIT


def waiting(entries: list[dict], now: float) -> dict[str, dict]:
    """Each waiting domain: its place, the start of its open turn or None, and its unused turns in a row."""
    waits: dict[str, dict] = {}
    just_allowed: dict[str, dict] = {}
    for entry in sorted(entries, key=lambda e: e["at"]):
        domain = domain_of(entry)
        if domain is None:
            continue
        wait = waits.get(domain)
        if wait and turn_ran_out(wait, entry["at"]):
            del waits[domain]
            wait = None
        decision = entry.get("decision")
        if decision in JOINS_THE_LINE and wait is None:
            waits[domain] = dict(place=entry["at"], turn=None, unused=0)
        elif decision in JOINS_THE_LINE or decision == "refused: cap":
            if wait:
                wait.update(turn=None, unused=0)
        elif decision == "allowed" and entry.get("adds", True) and entry.get("sent") is not False:
            if wait:
                just_allowed[domain] = dict(waits.pop(domain), turn=None, unused=0)
        elif decision == "sent" and entry.get("sent") is False and domain in just_allowed and not wait:
            waits[domain] = just_allowed.pop(domain)
        elif decision == "left":
            waits.pop(domain, None)
        elif decision == "turn" and wait and wait["turn"] is None:
            wait["turn"] = entry["at"]
    for domain, wait in list(waits.items()):
        if turn_ran_out(wait, now):
            del waits[domain]
    return waits


def read_order() -> list[str]:
    data = load_json(ORDER_FILE)
    domains = data.get("domains") if isinstance(data, dict) else None
    return [d for d in domains if isinstance(d, str)] if isinstance(domains, list) else []


def watcher_can_wake(domain: str) -> bool:
    """A watcher runs on the domain's default state file and is new enough to give turns."""
    state = fleet.WATCH_DIR / f"{domain}.json"
    try:
        running = watcher_running(state)
    except fleet.CheckError:
        running = True
    return bool(running) and bool((load_json(state) or {}).get("slot_wake"))


class Slots:
    """The global count, the held slots and the line at one moment, as delegate_cap.py and the watcher see them."""

    def __init__(self, herd: fleet.Fleet, entries: list[dict], now: float, awake: set[str] = frozenset()):
        self.limit = config.effective_config()["max_global_working_delegates"]
        self.members = {}
        for domain in herd.backlogs:
            try:
                self.members[domain] = herd.members_of(domain)
            except (OSError, fleet.CheckError):
                self.members[domain] = []
        owner = {m["agent"]["address"]: d for d, ms in self.members.items() for m in ms}
        named_in = Counter(m["agent"]["address"] for ms in self.members.values() for m in ms)

        def in_no_single_domain(agent: dict) -> bool:
            return not agent.get("domain") and named_in[agent["address"]] > 1

        candidates = [a for a in herd.agents if a.get("role") != "coordinator"]
        counted = [a for a in candidates if a.get("domain") or a["address"] in owner]
        working = {a["address"] for a in counted if is_working(a)}
        self.now = now
        self.working_by_domain: dict[str, list[str]] = {}
        self.unattributed: list[str] = []
        for agent in counted:
            if agent["address"] not in working:
                continue
            if in_no_single_domain(agent):
                self.unattributed.append(agent_name(agent))
            else:
                self.working_by_domain.setdefault(agent.get("domain") or owner[agent["address"]], []).append(agent_name(agent))
        self.uncounted = [agent_name(a) for a in candidates if a not in counted and is_working(a)]
        self.held: dict[str, dict] = {}
        for entry in entries:
            name = entry.get("delegate")
            if not name or now - entry["at"] >= HOLD_SECONDS:
                continue
            agent = fleet.find_agent(herd.agents, name)
            key = agent["address"] if agent else name
            if entry.get("decision") == "allowed" and key not in working:
                self.held[key] = dict(domain=domain_of(entry), name=agent_name(agent) if agent else name, since=entry["at"],
                                      reason="send allowed" if entry.get("to") else "start allowed", unattributed=False)
            elif entry.get("decision") == "sent" and entry.get("sent") is False:
                self.held.pop(key, None)
        for agent in counted:
            since = agent.get("status_since")
            settled_lately = (agent["address"] not in working and agent.get("status") in SETTLED and since is not None
                              and now - since.timestamp() < HOLD_SECONDS)
            if settled_lately:
                self.held.setdefault(agent["address"], dict(
                    domain=agent.get("domain") or owner.get(agent["address"]), name=agent_name(agent),
                    since=since.timestamp(), reason="settled", unattributed=in_no_single_domain(agent)))
        self.working = len(working)
        self.occupied = len(working) + len(self.held)
        self.free = self.limit - self.occupied
        self.waits = waiting(entries, now)
        self.order = read_order()
        self.turns = {d: w["turn"] for d, w in self.waits.items() if w["turn"] is not None}
        self.skipped = {}
        for domain in self.waits:
            members = self.members.get(domain, [])
            if domain not in self.members:
                self.skipped[domain] = "its notes are gone"
            elif sum(is_working(m["agent"]) for m in members) >= config.effective_config(domain)["max_working_delegates"]:
                self.skipped[domain] = "at its own limit"
            elif domain not in awake and not watcher_can_wake(domain):
                self.skipped[domain] = "no watcher can wake it"
        self.line = sorted((d for d in self.waits if d not in self.turns and d not in self.skipped), key=self.rank)

    def rank(self, domain: str) -> tuple:
        named = self.order.index(domain) if domain in self.order else len(self.order)
        return named, self.waits[domain]["place"]

    def ahead(self, domain: str) -> int:
        """Waiters without a turn that come before this domain; all of them when it does not wait."""
        if domain not in self.waits:
            return len(self.line)
        return sum(1 for d in self.line if self.rank(d) < self.rank(domain))

    def turns_of_others(self, domain: str) -> int:
        return sum(1 for d in self.turns if d != domain)

    def may_add(self, domain: str) -> bool:
        """The domain may add a working delegate now."""
        if self.free <= 0:
            return False
        return domain in self.turns or self.ahead(domain) < self.free - self.turns_of_others(domain)

    def turn_due(self, domain: str) -> bool:
        """The domain waits, has no turn, and the free slots reach it."""
        return domain in self.line and self.may_add(domain)

    def holds_slot_for(self, domain: str, agent: dict) -> bool:
        return (self.held.get(agent["address"]) or {}).get("domain") == domain


class SlotWatch:
    """A --domain watcher's part: give its coordinator a turn, and return the line that says so."""

    def __init__(self, domain: str):
        self.domain = domain
        self.log_seen = None
        self.entries: list[dict] = []
        self.free_since = None

    def poll(self, agents: list[dict], now: float | None = None) -> list[str]:
        now = time.time() if now is None else now
        try:
            stat = LOG.stat()
            seen = (stat.st_size, stat.st_mtime)
            if seen != self.log_seen:
                self.log_seen = seen
                self.entries = read_entries(now)
            if self.domain not in waiting(self.entries, now):
                self.free_since = None
                return []
            slots = Slots(fleet.Fleet(agents=agents), self.entries, now, awake={self.domain})
        except Exception:
            return []
        if not slots.turn_due(self.domain):
            self.free_since = None
            return []
        if self.free_since is None:
            self.free_since = now
        if now - self.free_since < SLOT_FREE_SECONDS:
            return []
        record(dict(coordinator=COORDINATOR_PREFIX + self.domain, decision="turn", global_working=slots.occupied))
        self.free_since = None
        until = time.strftime("%H:%M", time.localtime(now + TURN_SECONDS))
        return [f"slot free · {slots.occupied} of {slots.limit} delegates working globally · your turn until {until}: "
                "run the step you queued in Open through delegate_cap.py"]


def clock(at: float) -> str:
    return time.strftime("%m-%d %H:%M", time.localtime(at))


def ordinal(n: int) -> str:
    return f"{n}{'th' if n % 100 in (11, 12, 13) else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def with_overflow(items: list[str], separator: str = ", ") -> str:
    more = len(items) - NAMES_SHOWN_PER_DOMAIN
    return separator.join(items[:NAMES_SHOWN_PER_DOMAIN]) + (f" +{more}" if more > 0 else "")


def by_domain(groups: dict[str, list]) -> list[tuple[str, list]]:
    return sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))


def holders_of(slots: Slots) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Working delegates' names by domain, and a line for each held slot, by domain."""
    working = dict(slots.working_by_domain, **({"unattributed": slots.unattributed} if slots.unattributed else {}))
    held: dict[str, list[str]] = {}
    for hold in slots.held.values():
        domain = "unattributed" if hold["unattributed"] or hold["domain"] is None else hold["domain"]
        held.setdefault(domain, []).append(f"{hold['name']}, {hold['reason']} {max(0, int(slots.now - hold['since']))} s ago")
    return working, held


def holders(slots: Slots) -> list[str]:
    working, held = holders_of(slots)
    return [label + ", ".join(f"{d} {len(items)} ({with_overflow(items, separator)})" for d, items in by_domain(groups))
            for label, groups, separator in (("working   ", working, ", "), ("held      ", held, "; ")) if groups]


def own_state(slots: Slots, domain: str) -> str:
    if domain in slots.turns:
        return f"You hold a turn until {time.strftime('%H:%M', time.localtime(slots.turns[domain] + TURN_SECONDS))}: run the queued step now."
    if domain in slots.skipped:
        return f"You wait, skipped: {slots.skipped[domain]}."
    if domain in slots.waits:
        return f"You wait {ordinal(slots.ahead(domain) + 1)}. Your watcher prints slot free. Do not run the check again."
    return "No free slot. A start now is refused and puts you in line." if slots.free <= 0 else ""


def summary(slots: Slots, domain: str) -> str:
    """One line: the count, the domains that hold the slots, and what that means for this domain's next start."""
    working, held = holders_of(slots)
    parts = [f"Global slots: {slots.working} of {slots.limit} working, {len(slots.held)} held, {max(0, slots.free)} free."]
    parts += [f"{label}: " + ", ".join(f"{d} {len(items)}" for d, items in by_domain(groups)) + "."
              for label, groups in (("Working", working), ("Held", held)) if groups]
    return " ".join(parts + [own_state(slots, domain)]).strip()


def status_line(herd: fleet.Fleet, domain: str) -> str:
    try:
        now = time.time()
        return summary(Slots(herd, read_entries(now), now), domain)
    except Exception as error:
        return f"Global slots: unknown ({type(error).__name__}: {error})"


def described(slots: Slots) -> list[str]:
    held = len(slots.held)
    lines = [f"{slots.working} of {slots.limit} delegates working globally, {held} {'slot' if held == 1 else 'slots'} held · "
             f"{max(0, slots.free)} free"]
    lines += holders(slots)
    for domain, turn in sorted(slots.turns.items(), key=lambda item: item[1]):
        lines.append(f"turn      {domain}  until {clock(turn + TURN_SECONDS)}")
    for position, domain in enumerate(slots.line, 1):
        lines.append(f"{position:<9} {domain}  waiting since {clock(slots.waits[domain]['place'])}")
    for domain, why in sorted(slots.skipped.items()):
        lines.append(f"skipped   {domain}  waiting since {clock(slots.waits[domain]['place'])}, {why}")
    if not slots.waits:
        lines.append("no coordinator waits")
    if slots.order:
        lines.append(f"order: {', '.join(slots.order)}")
    if slots.uncounted:
        lines.append(f"not counted  {len(slots.uncounted)} working without a fleet.domain label or a notes entry "
                     f"({with_overflow(slots.uncounted)})")
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--order", nargs="*", metavar="DOMAIN", help="waiting domains to put first, in this order")
    parser.add_argument("--leave", action="store_true", help="the coordinator no longer waits for a slot")
    parser.add_argument("--domain", help="with --leave: the domain; default: the coordinator in this terminal")
    parser.add_argument("--terminals", metavar="FILE", help="read a saved JSON list of `hc get` output instead of running hc")
    args = parser.parse_args()
    if args.order is not None and args.leave:
        parser.error("--order and --leave do different things: run them separately")
    try:
        herd = fleet.Fleet(args.terminals)
        if args.order is not None:
            unknown = [d for d in args.order if d not in herd.backlogs]
            if unknown:
                print(f"slot_queue: no notes for {', '.join(unknown)}. Known domains: {', '.join(sorted(herd.backlogs))}",
                      file=sys.stderr)
                return 2
            order = list(dict.fromkeys(args.order))
            ORDER_FILE.parent.mkdir(parents=True, exist_ok=True)
            if order:
                save_json_atomic(ORDER_FILE, {"domains": order})
                print(f"order: {', '.join(order)} go first when they wait")
            else:
                ORDER_FILE.unlink(missing_ok=True)
                print("order cleared: waiting coordinators go by their first refusal")
            return 0
        if args.leave:
            domain = args.domain or herd.own_domain()
            with log_lock():
                record(dict(coordinator=COORDINATOR_PREFIX + domain, decision="left"))
            print(f"left  {domain} no longer waits for a global slot")
            return 0
        now = time.time()
        print("\n".join(described(Slots(herd, read_entries(now), now))))
        return 0
    except (fleet.CheckError, OSError, KeyError, json.JSONDecodeError) as error:
        print(f"slot_queue: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
