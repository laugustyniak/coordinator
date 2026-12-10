#!/usr/bin/env python3
"""
Check a meta-coordinator's draft reply, or a child coordinator's report up,
before it is sent.

  reply_check.py reply [FILE]     a meta-coordinator's reply to the user
  reply_check.py report [FILE]    a child coordinator's message to its meta-coordinator

FILE defaults to standard input. Exit status: 0 the text passes, 1 it does
not (each problem is printed on its own line), 2 the text could not be read.

A reply is either the full skeleton, as reply_skeleton.py prints it, or the
needs-you line followed by one paragraph about a single domain.

  ### Needs you                 numbered items, or "Nothing new needs you."
  ### <Domain> · <state>        at most three sentences, one "Detail: <path>"
  ### All domains               one "- <domain>: <state>" line per domain, last

A domain is named as the user sees it in Herdr's sidebar, such as "Local Setup",
the same in every line. A line under Needs you that names a child domain ("<name>: ...") is the
pointer reply_skeleton.py printed, "<name>: question waits in its tab.", with
no ask text, or one of its other lines for that domain (blocked, or two
coordinators). Only a question the meta-coordinator owns ends in "?". The check knows the domains
from the All domains lines, and from --domain for the one-paragraph form.

A state is working, waiting on you (n), blocked, done or idle. A domain
block's state must match its line in All domains. The paragraph opens
"<Domain> is <state>." and, with that sentence, has at most three sentences
and one "Detail: <path>".

When reply_skeleton.py printed a skeleton from this terminal (HC_TERMINAL_ID),
All domains must list the same domains in the same order, each in the state
the skeleton gave. Without such a skeleton, this part is skipped.

A report up has three lines and nothing else. When HC_TERMINAL_ID names the
sending terminal, "Needs the user" must agree with that terminal's
inbox.needs-you label (read with `hc get`): "no" fails when the label is above
0, and "yes" fails when it is 0. A label or terminal that cannot be read is
noted and does not fail the report. It may open with
"From <domain>, <time>: " and arrive inside <hc from="..."> tags, which are
dropped.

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
NEEDS_YOU_HEADING = "Needs you"
ROLL_CALL_HEADING = "All domains"
NOTHING_NEEDS_YOU = "Nothing new needs you."
PLACEHOLDER = "<write this block: result, untested or next, Detail: path>"
STAMP_FILENAME = "reply-stamp.json"
PARAGRAPH = "paragraph"
NEEDS_YOU_LABEL = "inbox.needs-you"

STATE = r"(?:working|waiting on you(?: \(\d+\))?|blocked|done|idle)"
HEADING = re.compile(r"^###\s+(.*?)\s*$", re.MULTILINE)
DOMAIN_HEADING = re.compile(rf"^(?P<domain>.+?) · (?P<state>{STATE})$")
ROLL_CALL_LINE = re.compile(rf"^- (?P<domain>.+?): (?P<state>{STATE})$")
PARAGRAPH_OPENING = re.compile(rf"^[^.!?]+ is {STATE}\.")
NUMBERED_ITEM = re.compile(r"^(\d+)\. ", re.MULTILINE)
DETAIL = re.compile(r"Detail:\s*\S+")
LIST_ITEM_BREAK = re.compile(r"\n(?=\s*(?:[-*]|\d+\.)\s)")
NOT_AN_ABBREVIATION = r"(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bvs\.)(?<!\betc\.)"
SENTENCE_END = re.compile(NOT_AN_ABBREVIATION + r"(?<=[.!?])[\"')\]]*\s+(?=\S)")
HC_TAG = re.compile(r"</?hc\b[^>]*>")
REPORT_LABELS = ("Result", "Next", "Needs the user")
DOMAIN_LINE_REST = (
    re.compile(r"(?:question waits|\d+ questions wait) in its tab\."),
    re.compile(r"blocked, read terminal \S+\."),
    re.compile(r"\d+ coordinators run this domain, .+\."),
)
NEEDS_THE_USER_VALUE = re.compile(r"^(?:no|yes[,:]\s*\S.*)$", re.IGNORECASE)


def sentence_count(text: str) -> int:
    count = 0
    for item in LIST_ITEM_BREAK.split(DETAIL.sub("Detail.", text)):
        flat = " ".join(item.split())
        if flat:
            count += len(SENTENCE_END.split(flat))
    return count


def plain(name: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", name.lower()).split())


def needs_you_problems(body: str, domains: set[str]) -> list[str]:
    """What is wrong with the body of the needs-you part: its numbering, a question that is another domain's."""
    if body.strip() == NOTHING_NEEDS_YOU:
        return []
    if NOTHING_NEEDS_YOU in body:
        return [f'"{NOTHING_NEEDS_YOU}" cannot come with numbered items']
    numbers = [int(n) for n in NUMBERED_ITEM.findall(body)]
    if not numbers:
        return [f'"{NEEDS_YOU_HEADING}" holds neither numbered items nor "{NOTHING_NEEDS_YOU}"']
    problems = [] if numbers == list(range(1, len(numbers) + 1)) else [f'"{NEEDS_YOU_HEADING}" items are not numbered 1, 2, 3 in order']
    for item in (" ".join(part.split()) for part in re.split(r"(?m)^(?=\d+\. )", body) if part.strip()):
        named, _, rest = NUMBERED_ITEM.sub("", item, count=1).partition(":")
        is_pointer = any(form.fullmatch(rest.strip()) for form in DOMAIN_LINE_REST)
        if plain(named) in domains and not is_pointer:
            problems.append(f'"{item[:70]}" carries text about another domain\'s ask: point to it with no ask text, as in "{named}: question waits in its tab."')
    return problems


def roll_call_lines(text: str) -> list[tuple[str, str]]:
    return [(match["domain"], match["state"]) for match in re.finditer(rf"(?m)^- (?P<domain>.+?): (?P<state>{STATE})$", text)]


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
    problems += [f'"{name}" is missing from {ROLL_CALL_HEADING}' for name, _ in expected if plain(name) not in found_names]
    problems += [f'"{name}" is in {ROLL_CALL_HEADING} but is not a child domain' for name, _ in found if plain(name) not in expected_names]
    shared = [name for name in found_names if name in expected_names]
    if shared != [name for name in expected_names if name in shared]:
        problems.append(f"{ROLL_CALL_HEADING} is not in the skeleton's order: {', '.join(name for name, _ in expected)}")
    states = {plain(name): state for name, state in expected}
    for name, state in found:
        if plain(name) in states and states[plain(name)] != state:
            problems.append(f'"{name}" is {states[plain(name)]} in the skeleton and {state} in {ROLL_CALL_HEADING}; '
                            "run reply_skeleton.py again if the fleet changed")
    return problems


def block_problems(title: str, body: str) -> list[str]:
    what = "the paragraph" if title == PARAGRAPH else f'the "{title}" block'
    if not body:
        return [f"{what} is empty"]
    problems = []
    if sentence_count(body) > MOST_SENTENCES:
        problems.append(f"{what} has {sentence_count(body)} sentences; the most is {MOST_SENTENCES}")
    if not DETAIL.search(body):
        problems.append(f'{what} has no "Detail: <path>"')
    return problems


def check_skeleton(text: str, headings: list[re.Match], domains: set[str], expected: list[tuple[str, str]] | None) -> list[str]:
    found_roll_call = roll_call_lines(text)
    domains = domains | {plain(name) for name, _ in found_roll_call} | {plain(name) for name, _ in expected or []}
    problems = []
    if text[:headings[0].start()].strip():
        problems.append(f'text comes before "### {NEEDS_YOU_HEADING}"')
    blocks = [(match.group(1), text[match.end():headings[n + 1].start() if n + 1 < len(headings) else len(text)].strip())
              for n, match in enumerate(headings)]
    if blocks[0][0] != NEEDS_YOU_HEADING:
        problems.append(f'the reply must open with "### {NEEDS_YOU_HEADING}", not "### {blocks[0][0]}"')
    roll_call_seen = False
    for position, (title, body) in enumerate(blocks):
        if title == NEEDS_YOU_HEADING:
            problems += needs_you_problems(body, domains)
        elif title == ROLL_CALL_HEADING:
            roll_call_seen = True
            if position != len(blocks) - 1:
                problems.append(f'"### {ROLL_CALL_HEADING}" must be last')
            for line in body.splitlines():
                if line.strip() and not ROLL_CALL_LINE.match(line.strip()):
                    problems.append(f'"{line.strip()}" is not a "- <domain>: <state>" line with a state of {", ".join(STATES)}')
            if not found_roll_call:
                problems.append(f'"### {ROLL_CALL_HEADING}" has no lines')
        else:
            if not DOMAIN_HEADING.match(title):
                problems.append(f'"### {title}" is not "### <Domain> · <state>" with a state of {", ".join(STATES)}')
            problems += block_problems(title, body)
    if not roll_call_seen:
        problems.append(f'the reply does not end with "### {ROLL_CALL_HEADING}"')
    states = dict(found_roll_call)
    for title, _ in blocks:
        match = DOMAIN_HEADING.match(title)
        if match and states.get(match["domain"], match["state"]) != match["state"]:
            problems.append(f'"{match["domain"]}" is {match["state"]} in its block and {states[match["domain"]]} in {ROLL_CALL_HEADING}')
    if expected is not None and roll_call_seen:
        problems += roll_call_problems(found_roll_call, expected)
    return problems


def check_paragraph(text: str, domains: set[str]) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    is_needs_you = [p == NOTHING_NEEDS_YOU or bool(NUMBERED_ITEM.match(p)) for p in paragraphs]
    needs_you = [p for p, is_item in zip(paragraphs, is_needs_you) if is_item]
    about_domains = [p for p, is_item in zip(paragraphs, is_needs_you) if not is_item]
    problems = []
    if not needs_you:
        problems.append(f'the reply has no needs-you line: "{NOTHING_NEEDS_YOU}" or a numbered list')
    else:
        problems += needs_you_problems("\n".join(needs_you), domains)
    if is_needs_you and is_needs_you[0] is False and needs_you:
        problems.append("the needs-you line must come first, before the paragraph about a domain")
    if len(about_domains) > 1:
        problems.append("the reply has more than one paragraph about domains: use the full skeleton for two or more domains")
    for paragraph in about_domains:
        if not PARAGRAPH_OPENING.match(paragraph):
            problems.append(f'the paragraph must open "<Domain> is <state>." with a state of {", ".join(STATES)}')
        problems += block_problems(PARAGRAPH, paragraph)
    return problems


def check_reply(text: str, domains: set[str] = frozenset(), expected: list[tuple[str, str]] | None = None) -> list[str]:
    if not text.strip():
        return ["the reply is empty"]
    problems = [f"a block is not written yet: {PLACEHOLDER}"] if PLACEHOLDER in text else []
    headings = list(HEADING.finditer(text))
    return problems + (check_skeleton(text, headings, domains, expected) if headings else check_paragraph(text, domains))


def needs_you_label() -> tuple[int | None, str | None]:
    """The count in the sending terminal's inbox.needs-you label, or None with the reason it could not be read."""
    terminal = os.environ.get("HC_TERMINAL_ID")
    if not terminal:
        return None, "HC_TERMINAL_ID is unset, so the sending terminal is unknown"
    try:
        got = subprocess.run(["hc", "get", terminal, "--json"], capture_output=True, text=True, timeout=30)
        if got.returncode != 0:
            return None, f"hc get {terminal} failed: {(got.stderr or got.stdout).strip()[:120]}"
        labels = json.loads(got.stdout).get("labels") or {}
        return int(labels[NEEDS_YOU_LABEL]), None
    except KeyError:
        return None, f"terminal {terminal} has no {NEEDS_YOU_LABEL} label"
    except (OSError, subprocess.TimeoutExpired, ValueError, AttributeError) as error:
        return None, f"terminal {terminal}'s {NEEDS_YOU_LABEL} label could not be read: {error}"


def label_problems(needs: str, count: int) -> list[str]:
    says_yes = needs.lower().startswith("yes")
    if not says_yes and count > 0:
        return [f'"Needs the user: no" but this terminal\'s {NEEDS_YOU_LABEL} label shows {count}: its inbox holds something for the user']
    if says_yes and count == 0:
        return [f'"Needs the user: yes" but this terminal\'s {NEEDS_YOU_LABEL} label shows 0: its inbox holds nothing for the user']
    return []


def check_report(text: str) -> list[str]:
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
        count, unreadable = needs_you_label()
        if count is None:
            print(f"reply_check: note: \"Needs the user\" was not compared with the {NEEDS_YOU_LABEL} label: {unreadable}")
        else:
            problems += label_problems(needs, count)
    if extra:
        problems.append(f"the report has {len(extra)} line{'s' if len(extra) != 1 else ''} beyond its three: {extra[0][:60]}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("kind", choices=["reply", "report"])
    parser.add_argument("file", nargs="?", default="-", help="default: standard input")
    parser.add_argument("--domain", action="append", default=[], metavar="NAME",
                        help="a child domain, for a reply with no All domains lines; repeatable")
    args = parser.parse_intermixed_args()
    try:
        text = sys.stdin.read() if args.file == "-" else open(args.file, encoding="utf-8").read()
    except (OSError, UnicodeDecodeError) as error:
        print(f"reply_check: {error}", file=sys.stderr)
        return 2
    if args.kind == "reply":
        problems = check_reply(text, {plain(name) for name in args.domain}, pending_roll_call())
    else:
        problems = check_report(text)
    if problems:
        print("\n".join(f"reply_check: {problem}" for problem in problems))
        return 1
    print(f"{args.kind} ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
