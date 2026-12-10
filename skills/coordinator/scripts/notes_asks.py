"""
The asks a domain's notes hold, for a status that has no inbox to read them from.
"""

from __future__ import annotations

from pathlib import Path

import backlog
import inbox_state
import notes_files


def notes_asks(domain: str, inbox_file: Path | None) -> list[dict]:
    """One row for each sentence of the domain's Open section that holds an ask, in the shape fleet_status.py
    lists, or none when the inbox's saved state exists and holds the asks."""
    if inbox_state.is_installed(inbox_file):
        return []
    return [dict(holder="notes", kind="ask", ask=text, count=1, since=None)
            for text in backlog.open_asks(notes_files.open_section_of(domain))]
