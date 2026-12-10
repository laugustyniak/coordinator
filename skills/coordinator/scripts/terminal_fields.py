"""
Fields of a terminal, as `hc get` prints it, that fleet.as_agent reads.
"""
from __future__ import annotations

import datetime as dt


def session_in_arguments(argv: list[str]) -> str:
    for flag in ("--session-id", "--resume"):
        if flag in argv[:-1]:
            return argv[argv.index(flag) + 1]
    return ""


def status_since(terminal: dict) -> dt.datetime | None:
    """When the terminal's status last changed, or None when herdr-core gave no time."""
    changed_ms = terminal.get("status_ms")
    return dt.datetime.fromtimestamp(changed_ms / 1000, dt.timezone.utc) if changed_ms else None


def label_count(labels: dict, key: str) -> int:
    """A count label the inbox mod writes, such as "2". 0 when it is missing or not a whole number."""
    value = str(labels.get(key) or "").strip()
    return int(value) if value.isdigit() else 0
