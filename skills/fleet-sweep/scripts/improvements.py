"""Count the items in <notes_dir>/coordinator-improvements.md that wait for a
finding, for sweep.py report. The coordinator skill's notes.md documents the
file's format."""
import os
import re

from config import CONFIG, effective_config

IMPROVEMENTS_FILE = "coordinator-improvements.md"
EVIDENCE_LINE = re.compile(r"^- \d{4}-\d{2}-\d{2}\b")
STATE_AWAITING_FINDING = re.compile(r"(open|reopened)\b")


def items_awaiting_finding(path):
    """Titles of the items under ## Open with two or more evidence lines and a
    State that starts open or reopened. A missing State counts as open."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return []
    items, in_open = [], False
    for line in lines:
        if line.startswith("## "):
            in_open = line[3:].strip().lower() == "open"
        elif line.startswith("### ") and in_open:
            items.append({"title": line[4:].strip(), "state": "open", "sightings": 0})
        elif items and in_open:
            if line.startswith("State:"):
                items[-1]["state"] = line[len("State:"):].strip().lower()
            elif EVIDENCE_LINE.match(line):
                items[-1]["sightings"] += 1
    return [
        item["title"] for item in items
        if item["sightings"] >= 2 and STATE_AWAITING_FINDING.match(item["state"])
    ]


def improvements_line():
    path = os.path.join(os.path.expanduser(CONFIG["notes_dir"]), IMPROVEMENTS_FILE)
    titles = items_awaiting_finding(path)
    if not titles:
        return None
    owner = CONFIG["improvements_owner"]
    inbox = effective_config(owner)["inbox"] if owner else CONFIG["inbox"]
    recorder = f"The {owner} coordinator" if owner else "The coordinator that reads this line"
    destination = "an inbox finding" if inbox != "off" else "a finding in its reply and in Later"
    return (
        f"improvements: {len(titles)} items in {path} have two or more sightings and no finding recorded: "
        f"{'; '.join(titles)}. {recorder} records each as {destination}."
    )
