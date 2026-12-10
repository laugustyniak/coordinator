"""Read the last assistant reply and prompt box from a Claude Code terminal screen."""
from __future__ import annotations

import re

READY = "ready for restart"
REPLY_MARK = "⏺"
PROMPT_MARK = "❯"
USER_MARKS = (PROMPT_MARK, "›")
TURN_END_MARKS = tuple("✻✽✢✳✶※")
WAKE_REPLY_PREFIXES = ("background command ", 'agent "', 'remote task "', "monitor event:")
SYSTEM_REPLY_PREFIXES = (
    "inbox:",
    "remote control ",
    "compacted ",
    "conversation compacted",
    'task "',
    "background agents stopped",
)
STOP_HOOK_REPLY = re.compile(r"ran \d+ stop hooks?\b")
QUOTE_MAP = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})
DISQUALIFYING_IN_CLAUSE = re.compile(
    r"(?:\b(?:not|never|yet|almost|nearly|hardly|barely|will|would|should|cannot|"
    r"before|until|unless|if|whether|when|once|"
    r"reply|replies|replied|replying|say|says|saying|said|print|prints|printed)"
    r"|\w+n't|\w+'ll)\b",
    re.IGNORECASE,
)
DISQUALIFYING_ADJACENT = re.compile(r"\b(?:no|with|line|phrase|string)\s*$", re.IGNORECASE)


TRUST_SCREEN_MARKERS = ("is this a project you created or one you trust", "yes, i trust this folder")


def shows_trust_screen(screen: str) -> bool:
    """Claude Code's "trust this folder" screen, which waits for the user before a session starts."""
    lowered = " ".join(screen.lower().split())
    return any(marker in lowered for marker in TRUST_SCREEN_MARKERS)


def trust_screen_message(address: str, tab: str | None) -> str:
    return (f"terminal {address} (tab {tab}) waits on Claude Code's trust-folder screen. "
            "Nothing was typed: the user answers it in that tab, and the session starts after that")


def is_rule_line(line: str) -> bool:
    return line.startswith("─" * 10)


def is_chrome_line(stripped: str) -> bool:
    return (
        stripped.endswith(("[-]", "[+]"))
        or stripped.startswith("new task? /clear")
        or any(banner in stripped for banner in (
            "✔ Update installed",
            "Auto-update failed",
            "Couldn't update or restore",
            "Update available",
        ))
    )


def is_system_reply(lowered: str) -> bool:
    return lowered.startswith(SYSTEM_REPLY_PREFIXES) or bool(STOP_HOOK_REPLY.match(lowered))


def find_prompt_box(lines: list[str]) -> tuple[int, int] | None:
    """Line indices (top_rule, bottom_rule) of the live prompt box at the bottom of the screen."""
    for idx in range(len(lines) - 2, -1, -1):
        if not is_rule_line(lines[idx]) or not lines[idx + 1].startswith(PROMPT_MARK):
            continue
        closing = next((end for end in range(idx + 2, len(lines)) if is_rule_line(lines[end])), None)
        if closing is None:
            continue
        if not any(line.startswith((REPLY_MARK, *TURN_END_MARKS)) for line in lines[closing + 1:]):
            return idx, closing
    return None


def strip_prompt_box(lines: list[str]) -> list[str]:
    box = find_prompt_box(lines)
    return lines[:box[0]] if box else lines


def prompt_box_content(screen: str) -> str | None:
    """The text inside the rule-framed prompt box, or None when no prompt box is on screen."""
    lines = screen.splitlines()
    box = find_prompt_box(lines)
    if box is None:
        return None
    idx, closing = box
    first = lines[idx + 1][len(PROMPT_MARK):].replace("\xa0", " ").strip()
    rest = [line.replace("\xa0", " ").strip() for line in lines[idx + 2:closing] if line.replace("\xa0", " ").strip()]
    return "\n".join(([first] if first else []) + rest)


def last_reply_text(screen: str) -> str:
    """The last assistant reply block in the latest turn on screen, paragraphs separated by newlines."""
    blocks: list[list[list[str]]] = []
    current: list[list[str]] | None = None
    for raw in strip_prompt_box(screen.splitlines()):
        stripped = raw.strip()
        at_margin = bool(raw) and not raw[0].isspace()
        if at_margin and raw.startswith(USER_MARKS):
            after = raw[1:].replace("\xa0", " ").strip()
            if after:
                blocks, current = [], None
            continue
        if (at_margin and (raw[0] in TURN_END_MARKS or is_rule_line(raw))) or is_chrome_line(stripped):
            current = None
            continue
        if stripped.startswith("⎿"):
            current = None
            continue
        if at_margin and raw.startswith(REPLY_MARK):
            first = raw[len(REPLY_MARK):].strip()
            lowered = first.lower()
            if lowered.startswith(WAKE_REPLY_PREFIXES):
                blocks, current = [], None
            elif is_system_reply(lowered):
                current = None
            else:
                current = [[first]] if first else [[]]
                blocks.append(current)
        elif current is not None:
            if not stripped or is_rule_line(stripped):
                if current[-1]:
                    current.append([])
            else:
                current[-1].append(stripped)
    if not blocks:
        return ""
    return "\n".join(" ".join(paragraph) for paragraph in blocks[-1] if paragraph)


def ends_with_ready(reply: str) -> bool:
    normalized = reply.translate(QUOTE_MAP)
    paragraphs = [" ".join(part.split()) for part in normalized.splitlines() if part.strip()]
    if not paragraphs:
        return False
    last = paragraphs[-1].rstrip(" .!\"'`*_")
    if not last.lower().endswith(READY):
        return False
    raw_before = last[:-len(READY)]
    if raw_before and raw_before[-1].isalnum():
        return False
    clause = re.split(r"[.!?;]", raw_before)[-1]
    if any(mark in clause for mark in (REPLY_MARK, *USER_MARKS)):
        return False
    if DISQUALIFYING_IN_CLAUSE.search(clause):
        return False
    return not DISQUALIFYING_ADJACENT.search(clause.rstrip(" \"':,*_"))
