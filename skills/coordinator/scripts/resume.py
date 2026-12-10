"""
What fleet_status.py --resume prints around the status table: the notes a
coordinator reads again after compaction or a restart, and whether the
domain's fleet watcher runs.

For a notes file in one piece it prints Boundary, Standing yes and Open, or
only the sections' sizes when the text outside Done is over its limit.
For either shape, its first line warns when the whole output passes
CUT_AT_CHARS.

after_compaction_text is what the SessionStart hook with the matcher "compact"
prints: a block small enough for a hook's output, computed on this machine.

For a notes file whose Later and Done are in a second file it prints the
whole notes file, with an OVER line first when a part is over its limit.
Then it prints the first line of each Later item, newest last, up to
backlog.LATER_LINES_CHARS characters in all, and says how many older items it
leaves out and on which lines they start. Then it prints each Later item
that holds an Ask:, and how many local paths in the two files no longer
exist.
"""

from __future__ import annotations

import datetime as dt
import os
import re
from pathlib import Path
from typing import Callable

import backlog
import config
import fleet
import inbox_state
from watch_lock import watcher_running

SECTIONS_READ_AGAIN = ("## Boundary", "## Standing yes", "## Open")
CUT_AT_CHARS = 30_000
MOST_ASKS_LISTED = 15
MOST_DELEGATES_LISTED = 20
LINE_CHARS = 240
MAX_INSTRUCTIONS_CHARS = 4_000


def warnings_about_the_files(notes: backlog.Notes) -> list[str]:
    files = notes.files
    found = []
    if files.stray:
        found.append(notes.stray_warning())
    if notes.second_file_ignored:
        found.append(f"{files.later} exists, but {files.notes} still has a ## Done section, so the scripts treat "
                     f"{files.notes.name} as a file in one piece and read {files.later.name} only for pull requests, "
                     f"due dates and sessions. Move Later and Done into {files.later.name} to finish the split, or "
                     f"move its items into {files.notes.name}.")
    return found


def one_piece(notes: backlog.Notes) -> str:
    path, text = notes.files.notes, notes.text
    found = backlog.sections(text)
    if notes.read_at_start() > notes.read_at_start_limit:
        sizes = "\n".join(f"{backlog.size(body) / backlog.BYTES_PER_KB:8.1f} KB  {heading}"
                          for heading, body in found.items() if heading)
        return (f"{path} is over its limit, so it is not printed: {'; '.join(backlog.parts_over_their_limit(notes))}.\n"
                f"{sizes}\nRead its Boundary and Standing yes sections yourself, and search Open for each delegate "
                f"and ask you handle. {notes.what_to_do_when_read_at_start_is_over()}")
    return f"{path}\n\n" + "\n\n".join(f"{heading}\n{found[heading].strip()}" for heading in SECTIONS_READ_AGAIN
                                       if heading in found)


def later_lines(notes: backlog.Notes) -> str:
    later = notes.files.later
    hidden, shown = notes.later_hidden_and_shown()
    every = len(hidden) + len(shown)
    if not every:
        return f"Later, in {later}: no items."
    out = [f"Later, in {later}: the first line of each item, newest last."]
    if hidden:
        out.append(f"The {len(hidden)} oldest of its {every} items are not shown here. They start on lines "
                   f"{hidden[0].line} to {hidden[-1].line}. Search that file for them.")
    return "\n".join(out + [f"- {item.title}" for item in shown])


def later_asks(notes: backlog.Notes) -> str:
    asking = [item.text for item in notes.later_items() if backlog.HOLDS_AN_ASK.search(item.text)]
    if not asking:
        return ""
    return "Later items that hold an Ask:, which belongs in Open:\n" + "\n".join(asking)


def two_files(notes: backlog.Notes) -> str:
    files = notes.files
    parts = [f"OVER  {part}. {what_to_do}" for part, what_to_do in notes.over_their_limit()]
    parts.append(f"{files.notes}\n\n{notes.text.strip()}")
    parts.append(later_lines(notes))
    parts.append(later_asks(notes))
    dead = notes.dead_links()
    if dead:
        parts.append(f"{len(dead)} local paths in {files.notes.name} or {files.later.name} no longer exist; "
                     f"{fleet.SCRIPTS}/backlog_check.py {files.domain} lists them.")
    return "\n\n".join(part for part in parts if part)


def notes_to_read_again(notes: backlog.Notes) -> str:
    body = two_files(notes) if notes.two_files else one_piece(notes)
    return "\n\n".join(warnings_about_the_files(notes) + [body])


def watcher_line(domain: str) -> str:
    state = fleet.WATCH_DIR / f"{domain}.json"
    try:
        pid = watcher_running(state)
    except fleet.CheckError as error:
        return f"Whether a fleet watcher runs for {domain} could not be checked: {error}."
    if pid:
        return f"A fleet watcher runs for {domain}, pid {pid}."
    return (f"No fleet watcher runs for {domain} on {state}. Arm it as the Watch section of "
            f"{Path(fleet.SCRIPTS).parent / 'fleet.md'} says.")


def active_setup_block(domain: str) -> str:
    effective = config.effective_config(domain)
    summary = (
        f"Setup: runtime={effective['runtime']} · cap={effective['max_working_delegates']} "
        f"· global_cap={effective['max_global_working_delegates']} "
        f"· asks={effective['max_asks']} · worktrees={effective['worktree_template']} "
        f"· github={effective['github']} · inbox={effective['inbox']}"
    )
    instr_path, instr_text = config.load_instructions(domain, cfg=effective)
    if not instr_text:
        return summary
    if len(instr_text) > MAX_INSTRUCTIONS_CHARS:
        excerpt = instr_text[:MAX_INSTRUCTIONS_CHARS].rstrip() + f"\n... (truncated; read full file at {instr_path})"
    else:
        excerpt = instr_text
    return f"{summary}\n\nUser instructions ({instr_path}):\n{excerpt}"


def resume_text(domain: str, status: str) -> str:
    notes = backlog.Notes(fleet.domain_files(domain))
    text = f"{notes_to_read_again(notes)}\n\n{active_setup_block(domain)}\n\n{status}\n\n{watcher_line(domain)}"
    if len(text) > CUT_AT_CHARS:
        text = (f"WARNING  this output is {len(text):,} characters. A tool result over {CUT_AT_CHARS:,} characters "
                f"can lose its middle, which here holds part of {notes.files.notes.name}. Read "
                f"{notes.files.notes} in parts.\n\n{text}")
    return text


def shortened(text: str) -> str:
    one_line = re.sub(r"\s*\n\s*", " ", text.strip())
    return one_line if len(one_line) <= LINE_CHARS else one_line[: LINE_CHARS - 1] + "…"


def and_more(hidden: int) -> list[str]:
    return [f"  and {hidden} more"] if hidden > 0 else []


def in_a_coordinator_terminal(terminals_file: str | None) -> bool:
    address = os.environ.get("HC_TERMINAL_ID")
    if not address:
        return False
    if terminals_file:
        here = next((a for a in fleet.load_agents(terminals_file) if a["address"] == address), None)
    else:
        terminal = fleet.terminal_or_none(address)
        here = fleet.as_agent(terminal) if terminal else None
    return bool(here and here.get("role") == "coordinator")


def delegate_line(delegate: dict, now: dt.datetime) -> str:
    status, since = delegate["status"], delegate.get("status_since")
    if delegate.get("still_running"):
        return f"[{delegate['task']}]  idle, {delegate['still_running']}"
    return f"[{delegate['task']}]  {status}" + (f" for {fleet.age(since, now)}" if since else "")


def after_compaction_block(state: dict) -> str:
    now, domain = state["now"], state["domain"]
    asks = sorted(state["asks"], key=lambda ask: ask["since"] or dt.datetime.min.replace(tzinfo=dt.timezone.utc))
    live = [d for d in state["delegates"] if d["status"] != "ended"]
    ended = len(state["delegates"]) - len(live)

    out = [watcher_line(domain)]
    if state["not_shown"]:
        out.append(state["not_shown"])
    out.append("")
    if asks:
        waiting = sum(ask["count"] for ask in asks)
        out.append(f"Waiting on the user ({waiting}):")
        out += ["  " + shortened(f"{inbox_state.waited(ask, now):>4}  {ask['kind']:<8}  "
                                f"{ask['holder']}  {ask['ask']}") for ask in asks[:MOST_ASKS_LISTED]]
        out += and_more(len(asks) - MOST_ASKS_LISTED)
    else:
        out.append("Nothing waits on the user.")
    if live or not state["not_shown"]:
        out += ["", f"Live delegates ({len(live)}):" if live else "No live delegates."]
    out += ["  " + shortened(delegate_line(d, now)) for d in live[:MOST_DELEGATES_LISTED]]
    out += and_more(len(live) - MOST_DELEGATES_LISTED)
    if ended:
        out.append(f"{ended} ended {'delegate' if ended == 1 else 'delegates'} not listed.")
    out += ["", f"This block read no GitHub data. Run {fleet.SCRIPTS}/fleet_status.py --resume {domain} "
                f"for the notes and pull requests."]
    return "\n".join(out)


def after_compaction_text(args, collect: Callable[[], dict]) -> str:
    """The block the SessionStart hook prints. Empty outside a coordinator's terminal.

    A failed check becomes one line, so a hook that runs this never breaks a session start.
    """
    try:
        if not args.domain and not args.terminals and os.environ.get("HC_TERMINAL_ID") and not fleet.hc_on_path():
            return f"{fleet.FLEET_NOT_SHOWN} Run {fleet.SCRIPTS}/fleet_status.py --resume <domain> in a coordinator."
        if not args.domain and not in_a_coordinator_terminal(args.terminals):
            return ""
        return after_compaction_block(collect())
    except Exception as error:
        return f"fleet_status: could not check the fleet after compaction: {type(error).__name__}: {error}"
