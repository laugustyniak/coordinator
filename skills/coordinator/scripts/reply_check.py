#!/usr/bin/env python3
"""
Check a meta-coordinator's draft reply, or a child coordinator's report up,
before it is sent.

  reply_check.py reply [FILE]     a meta-coordinator's reply to the user
  reply_check.py report [FILE]    a child coordinator's message to its meta-coordinator

FILE defaults to standard input. Exit status: 0 the text passes, 1 it does
not (each problem is printed on its own line), 2 the text could not be read.

A reply has one line for each child domain, in the order reply_skeleton.py
printed them, and then a line for each thing that waits on the user:

  - <Domain>, <state>: <news in one to three short sentences, or "nothing new.">
  Needs you: <Domain>: question waits in its tab.

A domain is named as the user sees it in Herdr's sidebar, such as "Local Setup",
and appears once. A reply has no Markdown headings and no "Detail:" line. Needs
you lines come last, and only when something waits. A line that names a child
domain ("<name>: ...") is the pointer reply_skeleton.py printed,
"<name>: question waits in its tab.", with no ask text, or one of its other
lines for that domain (blocked, or two coordinators). Only a question the
meta-coordinator owns ends in "?". The check knows the domains from the domain
lines, and from --domain.

A state is working, waiting on you (n), blocked, done or idle.

When reply_skeleton.py printed a skeleton from this terminal (HC_TERMINAL_ID),
the reply must list the same domains in the same order, each in the state the
skeleton gave. Without such a skeleton, this part is skipped.

A report up has three lines and nothing else. "Needs the user" must agree with
the sending terminal's inbox.needs-you label (read with `hc get`): "no" fails
when the label is above 0, and "yes" fails when it is 0. The sending terminal
is the one --terminal names, else the one in the report's <hc from="..."> tag,
else HC_TERMINAL_ID, for a child that checks its own draft. The inbox removes
the label when its count is 0, so a missing label counts as 0 on a terminal
the inbox serves: one with an inbox.session label and no inbox.stop label. A
label or terminal that cannot be read is noted and does not fail the report.
It may open with "From <domain>, <time>: " and arrive inside <hc from="...">
tags, which are dropped.

  Result: <what finished, or changed>
  Next: <what happens next>
  Needs the user: no
  Needs the user: yes, <the ask>

Sentences end at . ! or ? followed by a space, except after e.g., i.e., vs.
and etc. A list item counts as its own sentence.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

STATES = ("working", "waiting on you", "blocked", "done", "idle")
MOST_SENTENCES = 3
NEEDS_YOU_PREFIX = "Needs you: "
NOTHING_NEW = "nothing new."
PLACEHOLDER = "<write the news: one to three short sentences>"
STAMP_FILENAME = "reply-stamp.json"
NEEDS_YOU_LABEL = "inbox.needs-you"
INBOX_SESSION_LABEL = "inbox.session"
INBOX_STOP_LABEL = "inbox.stop"

STATE = r"(?:working|waiting on you(?: \(\d+\))?|blocked|done|idle)"
DOMAIN_LINE = re.compile(rf"^- (?P<domain>.+?), (?P<state>{STATE}): (?P<news>\S.*)$")
MARKDOWN_HEADING = re.compile(r"^#{1,6}(?:\s|$)")
DETAIL = re.compile(r"\bDetail:")
LIST_ITEM_BREAK = re.compile(r"\n(?=\s*(?:[-*]|\d+\.)\s)")
NOT_AN_ABBREVIATION = r"(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bvs\.)(?<!\betc\.)"
SENTENCE_END = re.compile(NOT_AN_ABBREVIATION + r"(?<=[.!?])[\"')\]]*\s+(?=\S)")
HC_TAG = re.compile(r"</?hc\b[^>]*>")
HC_FROM = re.compile(r'<hc\b[^>]*\bfrom="([^"]+)"')
REPORT_LABELS = ("Result", "Next", "Needs the user")
DOMAIN_LINE_REST = (
    re.compile(r"(?:question waits|\d+ questions wait) in its tab\."),
    re.compile(r"blocked, read terminal \S+\."),
    re.compile(r"\d+ coordinators run this domain, .+\."),
)
NEEDS_THE_USER_VALUE = re.compile(r"^(?:no|yes[,:]\s*\S.*)$", re.IGNORECASE)


def sentence_count(text: str) -> int:
    count = 0
    for item in LIST_ITEM_BREAK.split(text):
        flat = " ".join(item.split())
        if flat:
            count += len(SENTENCE_END.split(flat))
    return count


def plain(name: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", name.lower()).split())


def needs_you_problems(asks: list[str], domains: set[str]) -> list[str]:
    """What is wrong with the text of the Needs you lines: a question that is another domain's."""
    problems = []
    for ask in asks:
        named, _, rest = ask.partition(":")
        is_pointer = any(form.fullmatch(rest.strip()) for form in DOMAIN_LINE_REST)
        if not ask:
            problems.append(f'"{NEEDS_YOU_PREFIX.strip()}" has nothing after it')
        elif plain(named) in domains and not is_pointer:
            problems.append(f'"{ask[:70]}" carries text about another domain\'s ask: point to it with no ask text, as in "{named}: question waits in its tab."')
    return problems


def pending_roll_call() -> list[tuple[str, str]] | None:
    """The children and states reply_skeleton.py last printed from this terminal, or None."""
    terminal = os.environ.get("HC_TERMINAL_ID")
    if not terminal:
        return None
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import config
        records = json.loads((Path(config.CONFIG["state_dir"]).expanduser() / STAMP_FILENAME).read_text())
        return [(child["name"], child["state"]) for child in records["pending"][terminal]["children"]]
    except (SystemExit, OSError, ValueError, KeyError, TypeError):
        return None


def roll_call_problems(found: list[tuple[str, str]], expected: list[tuple[str, str]]) -> list[str]:
    problems = []
    found_names = [plain(name) for name, _ in found]
    expected_names = [plain(name) for name, _ in expected]
    problems += [f'"{name}" is missing from the reply' for name, _ in expected if plain(name) not in found_names]
    problems += [f'"{name}" is in the reply but is not a child domain' for name, _ in found if plain(name) not in expected_names]
    shared = [name for name in found_names if name in expected_names]
    if shared != [name for name in expected_names if name in shared]:
        problems.append(f"the domain lines are not in the skeleton's order: {', '.join(name for name, _ in expected)}")
    states = {plain(name): state for name, state in expected}
    for name, state in found:
        if plain(name) in states and states[plain(name)] != state:
            problems.append(f'"{name}" is {states[plain(name)]} in the skeleton and {state} in the reply; '
                            "run reply_skeleton.py again if the fleet changed")
    return problems


def check_reply(text: str, domains: set[str] = frozenset(), expected: list[tuple[str, str]] | None = None) -> list[str]:
    if not text.strip():
        return ["the reply is empty"]
    problems = [f"a line is not written yet: {PLACEHOLDER}"] if PLACEHOLDER in text else []
    found: list[tuple[str, str]] = []
    asks: list[str] = []
    for line in (line.strip() for line in text.splitlines() if line.strip()):
        domain_line = DOMAIN_LINE.match(line)
        if MARKDOWN_HEADING.match(line):
            problems.append(f'"{line[:50]}" is a Markdown heading; the reply has none')
        elif line.startswith(NEEDS_YOU_PREFIX):
            asks.append(line[len(NEEDS_YOU_PREFIX):].strip())
        elif not domain_line:
            problems.append(f'"{line[:70]}" is not a "- <Domain>, <state>: <news>" line with a state of {", ".join(STATES)}')
        elif asks:
            problems.append(f'"{line[:50]}" comes after a "{NEEDS_YOU_PREFIX.strip()}" line, which goes last')
        else:
            news = domain_line["news"]
            if plain(domain_line["domain"]) in [plain(name) for name, _ in found]:
                problems.append(f'"{domain_line["domain"]}" has more than one line; each domain appears once')
            if sentence_count(news) > MOST_SENTENCES:
                problems.append(f'the "{domain_line["domain"]}" line has {sentence_count(news)} sentences; the most is {MOST_SENTENCES}')
            if DETAIL.search(news):
                problems.append(f'the "{domain_line["domain"]}" line has a "Detail:" path; leave it out unless the user asked for one')
            found.append((domain_line["domain"], domain_line["state"]))
    if not found:
        problems.append("the reply has no domain lines")
    known = domains | {plain(name) for name, _ in found} | {plain(name) for name, _ in expected or []}
    problems += needs_you_problems(asks, known)
    if expected is not None:
        problems += roll_call_problems(found, expected)
    return problems


def sending_terminal(text: str, named: str | None) -> str | None:
    """The terminal that sent the report: --terminal, else its <hc from> tag, else HC_TERMINAL_ID."""
    tagged = HC_FROM.search(text)
    return named or (tagged and tagged.group(1)) or os.environ.get("HC_TERMINAL_ID") or None


def needs_you_label(terminal: str | None) -> tuple[int | None, str | None]:
    """The count in the terminal's inbox.needs-you label, or None with the reason it could not be read."""
    if not terminal:
        return None, "the report has no <hc from> tag and HC_TERMINAL_ID is unset, so the sending terminal is unknown"
    try:
        got = subprocess.run(["hc", "get", terminal, "--json"], capture_output=True, text=True, timeout=30)
        if got.returncode != 0:
            return None, f"hc get {terminal} failed: {(got.stderr or got.stdout).strip()[:120]}"
        labels = json.loads(got.stdout).get("labels") or {}
        if NEEDS_YOU_LABEL in labels:
            return int(labels[NEEDS_YOU_LABEL]), None
        if labels.get(INBOX_STOP_LABEL):
            return None, f"terminal {terminal}'s inbox shows a stop, which hides its counts"
        if labels.get(INBOX_SESSION_LABEL):
            return 0, None
        return None, f"terminal {terminal} has no {NEEDS_YOU_LABEL} label, and no inbox serves it"
    except (OSError, subprocess.TimeoutExpired, ValueError, AttributeError) as error:
        return None, f"terminal {terminal}'s {NEEDS_YOU_LABEL} label could not be read: {error}"


def label_problems(needs: str, count: int, terminal: str) -> list[str]:
    says_yes = needs.lower().startswith("yes")
    if not says_yes and count > 0:
        return [f'"Needs the user: no" but terminal {terminal}\'s {NEEDS_YOU_LABEL} label shows {count}: its inbox holds something for the user']
    if says_yes and count == 0:
        return [f'"Needs the user: yes" but terminal {terminal}\'s {NEEDS_YOU_LABEL} count is 0: its inbox holds nothing for the user']
    return []


def check_report(text: str, terminal: str | None = None) -> list[str]:
    sender = sending_terminal(text, terminal)
    lines = [line.strip() for line in HC_TAG.sub("", text).splitlines() if line.strip()]
    if not lines:
        return ["the report is empty"]
    if lines[0].startswith("From ") and "Result:" in lines[0]:
        lines[0] = lines[0][lines[0].index("Result:"):]
    problems = []
    found: dict[str, str] = {}
    extra = []
    for line in lines:
        label = next((name for name in REPORT_LABELS if line.startswith(f"{name}:")), None)
        if label and label not in found:
            found[label] = line[len(label) + 1:].strip()
        else:
            extra.append(line)
    for label in REPORT_LABELS:
        if label not in found:
            problems.append(f'the report has no "{label}:" line')
        elif not found[label]:
            problems.append(f'the "{label}:" line is empty')
    needs = found.get("Needs the user")
    if needs and not NEEDS_THE_USER_VALUE.match(needs):
        problems.append('"Needs the user:" must say "no", or "yes," and then the ask')
    elif needs:
        count, unreadable = needs_you_label(sender)
        if count is None:
            print(f"reply_check: note: \"Needs the user\" was not compared with the {NEEDS_YOU_LABEL} label: {unreadable}")
        else:
            problems += label_problems(needs, count, sender)
    if extra:
        problems.append(f"the report has {len(extra)} line{'s' if len(extra) != 1 else ''} beyond its three: {extra[0][:60]}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("kind", choices=["reply", "report"])
    parser.add_argument("file", nargs="?", default="-", help="default: standard input")
    parser.add_argument("--domain", action="append", default=[], metavar="NAME",
                        help="a child domain the needs-you check should know; repeatable")
    parser.add_argument("--terminal", metavar="ADDRESS",
                        help="report: the sending terminal, when the text has no <hc from> tag or names another")
    args = parser.parse_intermixed_args()
    try:
        text = sys.stdin.read() if args.file == "-" else open(args.file, encoding="utf-8").read()
    except (OSError, UnicodeDecodeError) as error:
        print(f"reply_check: {error}", file=sys.stderr)
        return 2
    if args.kind == "reply":
        problems = check_reply(text, {plain(name) for name in args.domain}, pending_roll_call())
    else:
        problems = check_report(text, args.terminal)
    if problems:
        print("\n".join(f"reply_check: {problem}" for problem in problems))
        return 1
    print(f"{args.kind} ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
