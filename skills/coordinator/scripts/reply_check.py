#!/usr/bin/env python3
"""
Check a meta-coordinator's draft reply, or a child coordinator's report up,
before it is sent.

  reply_check.py reply [FILE]     a meta-coordinator's reply to the user
  reply_check.py report [FILE]    a child coordinator's message to its meta-coordinator

FILE defaults to standard input. Exit status: 0 the text passes, 1 it does
not (each problem is printed on its own line), 2 the text could not be read.

A reply is either the full skeleton, as reply_skeleton.py prints it, or one
paragraph about a single domain followed by the needs-you line.

  ### Needs you                 numbered items, or "Nothing new needs you."
  ### <Domain> · <state>        at most three sentences; "Detail: <path>" is one
  ### All domains               one "- <domain>: <state>" line per domain, last

A domain is named as the user sees it in Herdr's sidebar, such as "Local Setup",
the same in every line. A line under Needs you that names a child domain ("<name>: ...") is a
pointer to that domain's own ask and ends in a period, never "?". Only a
question the meta-coordinator owns ends in "?". The check knows the domains
from the All domains lines, and from --domain for the one-paragraph form.

A state is working, waiting on you (n), blocked, done or idle. A domain
block's state must match its line in All domains. The one-paragraph form
opens "<Domain> is <state>." and then has at most three sentences.

A report up has three lines and nothing else, after an optional leading
"From <domain>,":

  Result: <what finished, or changed>
  Next: <what happens next>
  Needs the user: no
  Needs the user: yes, <the ask>

Sentences end at . ! or ? followed by a space and a capital letter, a digit
or a quote. A list item counts as its own sentence.
"""

from __future__ import annotations

import argparse
import re
import sys

STATES = ("working", "waiting on you", "blocked", "done", "idle")
MOST_SENTENCES = 3
NEEDS_YOU_HEADING = "Needs you"
ROLL_CALL_HEADING = "All domains"
NOTHING_NEEDS_YOU = "Nothing new needs you."
PLACEHOLDER = "<write this block: result, untested or next, Detail: path>"

STATE = r"(?:working|waiting on you(?: \(\d+\))?|blocked|done|idle)"
HEADING = re.compile(r"^###\s+(.*?)\s*$", re.MULTILINE)
DOMAIN_HEADING = re.compile(rf"^(?P<domain>.+?) · (?P<state>{STATE})$")
ROLL_CALL_LINE = re.compile(rf"^- (?P<domain>.+?): (?P<state>{STATE})$")
PARAGRAPH_OPENING = re.compile(rf"^[^.!?]+ is {STATE}\.")
NUMBERED_ITEM = re.compile(r"^(\d+)\. ", re.MULTILINE)
DETAIL = re.compile(r"Detail:\s*\S+")
LIST_ITEM_BREAK = re.compile(r"\n(?=\s*(?:[-*]|\d+\.)\s)")
SENTENCE_END = re.compile(r"(?<=[.!?])[\"')\]]*\s+(?=[A-Z0-9\"'(\[`])")
REPORT_OPENING = re.compile(r"^From [^,:]+,\s*")
REPORT_LABELS = ("Result", "Next", "Needs the user")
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


def question_pointers(body: str, domains: set[str]) -> list[str]:
    """Needs-you items that name one of the domains and end in a question mark."""
    items = [" ".join(item.split()) for item in re.split(r"(?m)^(?=\d+\. )", body) if item.strip()]
    flagged = []
    for item in items:
        named = NUMBERED_ITEM.sub("", item, count=1).partition(":")[0]
        if item.endswith("?") and plain(named) in domains:
            flagged.append(f'"{item[:70]}" ends in "?" but is another domain\'s ask: point to it, as in "{named}: question waits in its inbox."')
    return flagged


def numbering_problems(body: str) -> list[str]:
    numbers = [int(n) for n in NUMBERED_ITEM.findall(body)]
    if not numbers:
        return [f'"{NEEDS_YOU_HEADING}" holds neither numbered items nor "{NOTHING_NEEDS_YOU}"']
    if numbers != list(range(1, len(numbers) + 1)):
        return [f'"{NEEDS_YOU_HEADING}" items are not numbered 1, 2, 3 in order']
    return []


def roll_call_domains(text: str) -> set[str]:
    return {plain(match["domain"]) for match in re.finditer(rf"(?m)^- (?P<domain>.+?): {STATE}$", text)}


def check_skeleton(text: str, headings: list[re.Match], domains: set[str]) -> list[str]:
    domains = domains | roll_call_domains(text)
    problems = []
    if text[:headings[0].start()].strip():
        problems.append(f'text comes before "### {NEEDS_YOU_HEADING}"')
    blocks = [(match.group(1), text[match.end():headings[n + 1].start() if n + 1 < len(headings) else len(text)].strip())
              for n, match in enumerate(headings)]
    if blocks[0][0] != NEEDS_YOU_HEADING:
        problems.append(f'the reply must open with "### {NEEDS_YOU_HEADING}", not "### {blocks[0][0]}"')
    roll_call: dict[str, str] = {}
    roll_call_seen = False
    for position, (title, body) in enumerate(blocks):
        if title == NEEDS_YOU_HEADING:
            if body != NOTHING_NEEDS_YOU:
                problems += numbering_problems(body) + question_pointers(body, domains)
        elif title == ROLL_CALL_HEADING:
            roll_call_seen = True
            if position != len(blocks) - 1:
                problems.append(f'"### {ROLL_CALL_HEADING}" must be last')
            for line in body.splitlines():
                match = ROLL_CALL_LINE.match(line.strip())
                if match:
                    roll_call[match["domain"]] = match["state"]
                elif line.strip():
                    problems.append(f'"{line.strip()}" is not a "- <domain>: <state>" line with a state of {", ".join(STATES)}')
            if not roll_call:
                problems.append(f'"### {ROLL_CALL_HEADING}" has no lines')
        else:
            match = DOMAIN_HEADING.match(title)
            if not match:
                problems.append(f'"### {title}" is not "### <Domain> · <state>" with a state of {", ".join(STATES)}')
            if not body:
                problems.append(f'the "{title}" block is empty')
            elif sentence_count(body) > MOST_SENTENCES:
                problems.append(f'the "{title}" block has {sentence_count(body)} sentences; the most is {MOST_SENTENCES}')
    if not roll_call_seen:
        problems.append(f'the reply does not end with "### {ROLL_CALL_HEADING}"')
    for title, _ in blocks:
        match = DOMAIN_HEADING.match(title)
        if match and roll_call.get(match["domain"], match["state"]) != match["state"]:
            problems.append(f'"{match["domain"]}" is {match["state"]} in its block and {roll_call[match["domain"]]} in {ROLL_CALL_HEADING}')
    return problems


def check_paragraph(text: str, domains: set[str]) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    needs_you = [p for p in paragraphs if p == NOTHING_NEEDS_YOU or NUMBERED_ITEM.match(p)]
    about_domains = [p for p in paragraphs if p not in needs_you]
    problems = []
    if not needs_you:
        problems.append(f'the reply has no needs-you line: "{NOTHING_NEEDS_YOU}" or a numbered list')
    for paragraph in needs_you:
        if paragraph != NOTHING_NEEDS_YOU:
            problems += numbering_problems(paragraph) + question_pointers(paragraph, domains)
    if len(about_domains) > 1:
        problems.append("the reply has more than one paragraph about domains: use the full skeleton for two or more domains")
    for paragraph in about_domains:
        most = MOST_SENTENCES + (1 if PARAGRAPH_OPENING.match(paragraph) else 0)
        if sentence_count(paragraph) > most:
            problems.append(f"the paragraph has {sentence_count(paragraph)} sentences; the most is {most}")
    return problems


def check_reply(text: str, domains: set[str] = frozenset()) -> list[str]:
    if not text.strip():
        return ["the reply is empty"]
    problems = [f"a block is not written yet: {PLACEHOLDER}"] if PLACEHOLDER in text else []
    headings = list(HEADING.finditer(text))
    return problems + (check_skeleton(text, headings, domains) if headings else check_paragraph(text, domains))


def check_report(text: str) -> list[str]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return ["the report is empty"]
    lines[0] = REPORT_OPENING.sub("", lines[0])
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
    problems = check_reply(text, {plain(name) for name in args.domain}) if args.kind == "reply" else check_report(text)
    if problems:
        print("\n".join(f"reply_check: {problem}" for problem in problems))
        return 1
    print(f"{args.kind} ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
