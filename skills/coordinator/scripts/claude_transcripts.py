"""Read Claude Code session metadata and transcript timestamps."""

from __future__ import annotations

import datetime as dt
import glob
import json
import os
from pathlib import Path

HOME = Path.home()
# A second account (CLAUDE_CONFIG_DIR) keeps its sessions and transcripts there; ids are unique, so read both.
CLAUDE_DIRS = list(dict.fromkeys(
    Path(d).expanduser() for d in (os.environ.get("CLAUDE_CONFIG_DIR"), HOME / ".claude") if d
))
SESSION_DIRS = [d / "sessions" for d in CLAUDE_DIRS]
TRANSCRIPT_TAIL_BYTES = (2_000_000, 12_000_000)


def parse_time(stamp: str | None) -> dt.datetime | None:
    return dt.datetime.fromisoformat(stamp.replace("Z", "+00:00")) if stamp else None


def claude_code_version(session_id: str) -> str:
    for path in (p for d in SESSION_DIRS for p in d.glob("*.json")):
        try:
            saved = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if saved.get("sessionId") == session_id:
            return saved.get("version") or "?"
    return "?"


def claude_transcript(session_id: str) -> str | None:
    paths = [p for d in CLAUDE_DIRS for p in glob.glob(str(d / f"projects/*/{session_id}.jsonl"))] if session_id else []
    return max(paths, key=os.path.getmtime) if paths else None


def transcript_of(session_id: str) -> str | None:
    return claude_transcript(session_id)


def lines_from_the_end(path: str):
    """The file's last lines, then a longer tail for a caller that found no match: (lines, holds the whole file)."""
    size = os.path.getsize(path)
    for tail in TRANSCRIPT_TAIL_BYTES:
        with open(path, "rb") as handle:
            handle.seek(max(0, size - tail))
            lines = handle.read().decode("utf-8", "replace").splitlines()
        yield lines, size <= tail
        if size <= tail:
            return


def last_response(session_id: str, now: dt.datetime | None = None) -> dt.datetime | None:
    """When the model last responded in this session, read from the end of its transcript.

    A compaction writes no model response, so it does not move this time.
    """
    path = claude_transcript(session_id)
    if not path:
        return None
    for lines, _ in lines_from_the_end(path):
        for line in reversed(lines):
            if '"type":"assistant"' not in line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            message = entry.get("message") or {}
            if not entry.get("timestamp") or not message.get("usage") or message.get("model") in (None, "<synthetic>"):
                continue
            when = parse_time(entry["timestamp"])
            if now is None or when <= now:
                return when
    return None


def transcript_marks(session_id: str) -> tuple[str | None, str | None]:
    """The times of the session's last assistant entry and of a compaction after it, if there is one.

    An idle compaction writes a compact_boundary entry and no assistant entry.
    """
    path = claude_transcript(session_id)
    if not path:
        return None, None
    for lines, holds_whole_file in lines_from_the_end(path):
        compacted = None
        for line in reversed(lines):
            is_boundary = '"compact_boundary"' in line
            if not is_boundary and '"type":"assistant"' not in line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if entry.get("type") == "assistant" and entry.get("timestamp"):
                return entry["timestamp"], compacted
            if entry.get("subtype") == "compact_boundary" and compacted is None:
                compacted = entry.get("timestamp")
        if holds_whole_file:
            return None, compacted
    return None, None
