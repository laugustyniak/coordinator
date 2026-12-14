"""Which Claude Code session an agent runs, and the records of delegates a coordinator ended."""

from __future__ import annotations

import json
from pathlib import Path
from assignments import validate_safe_id
from claude_transcripts import SESSION_DIRS
from config import CONFIG

ENDED_DIR = Path(CONFIG["state_dir"]).expanduser() / "ended"


def session_of_process(pid: int | None) -> str:
    """The Claude Code session a process runs now, from the file Claude Code keeps for it."""
    for sessions in SESSION_DIRS:
        try:
            return json.loads((sessions / f"{pid}.json").read_text()).get("sessionId") or ""
        except (OSError, json.JSONDecodeError):
            continue
    return ""


def session_of(agent: dict) -> str:
    return agent.get("session") or ""


def ended_records(domain: str | None = None) -> list[dict]:
    records = []
    for path in sorted(ENDED_DIR.glob("*.json")):
        try:
            record = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        is_whole = isinstance(record, dict) and all(
            isinstance(record.get(key), str) and record[key] for key in ("name", "session", "domain", "cwd", "ended_at")
        )
        if is_whole and (domain is None or record["domain"] == domain):
            records.append(record)
    return records


def ended_record_path(session_id: str) -> Path:
    return ENDED_DIR / f"{validate_safe_id(session_id, 'session')}.json"
