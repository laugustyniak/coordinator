"""
What the inbox mod saved for each session: its open questions and tasks,
and its open findings. Claude Code keeps the mod's state as
inbox_<source>-<hash>.json; config.py's inbox_store names the file when
more than one exists.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from config import CONFIG, CONFIG_FILE
from fleet import HOME, CheckError, age, session_of

INBOX_STORES = HOME / ".claude" / "plugins" / "store"
# SESSION_VERSION in the inbox mod's core/domain/session-version.ts, the shape of each saved session.
SESSION_VERSION = 1
LIVE_KINDS = ("ask", "dialog", "stopped")


def inbox_store() -> Path | None:
    """The inbox mod's saved state, which Claude Code keeps as inbox_<source>-<hash>.json. None without the inbox."""
    if CONFIG["inbox_store"]:
        return Path(CONFIG["inbox_store"]).expanduser()
    found = sorted(INBOX_STORES.glob("inbox_*.json"))
    if len(found) > 1:
        raise CheckError(f"more than one inbox store: {', '.join(map(str, found))}. "
                         f"Name the one to read as inbox_store in {CONFIG_FILE}")
    return found[0] if found else None


def store_to_read(named: str | None, enabled: bool) -> Path | None:
    """The store the command's --inbox-store names, else the inbox mod's own when the config leaves the inbox on."""
    if named:
        return Path(named)
    return inbox_store() if enabled else None


def is_installed(store: Path | None) -> bool:
    """The inbox mod's saved state exists, so the inbox holds the asks."""
    return store is not None and store.is_file()


def saved_inbox(store: Path | None) -> dict:
    """Each session's saved inbox, by session id. A session saved in another version is left out, as if unsaved."""
    if store is None or not store.is_file():
        return {}
    return {key[2:]: value for key, value in json.loads(store.read_text()).items()
            if key.startswith("s:") and value.get("version", SESSION_VERSION) == SESSION_VERSION}


def saved_at(record: dict) -> dt.datetime | None:
    """When the inbox saved a question, task or finding. None for one saved before the inbox kept the time."""
    return dt.datetime.fromtimestamp(record["at"] / 1000, dt.timezone.utc) if record.get("at") else None


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def waited(ask: dict, now: dt.datetime) -> str:
    """How long an ask has waited: "now" for what the terminal shows now, "?" for one saved without a time."""
    return age(ask["since"], now) if ask["since"] or ask["kind"] not in LIVE_KINDS else "now"


def open_findings(saved_session: dict | None) -> list[dict]:
    """The findings a session's saved inbox holds open."""
    return list(((saved_session or {}).get("ledger") or {}).get("findings") or [])


def findings_of(agent: dict, saved_session: dict | None) -> list[dict]:
    """The agent's open findings: the saved ones, and one standing for any more its terminal's inbox.findings counts."""
    findings = [dict(finding, count=1) for finding in open_findings(saved_session)]
    unsaved = agent.get("inbox_findings", 0) - len(findings)
    if unsaved > 0:
        findings.append(dict(title=f"{plural(unsaved, 'finding')} not saved by the inbox; its terminal shows "
                                   f"{agent['inbox_findings']}", count=unsaved))
    return findings


def inbox_items(agent: dict, store: Path | None = None) -> list[tuple[int, str]]:
    """What the agent's inbox holds, as (how many, line): its saved questions and tasks, else its terminal's count
    of asks, then its findings."""
    saved = saved_inbox(store or inbox_store()).get(session_of(agent))
    if saved:
        held = [(1, f"{item['kind']}: {item.get('ask') or item.get('title')}") for item in saved["ledger"]["items"]]
    elif agent["inbox_asks"]:
        held = [(agent["inbox_asks"], f"not saved by the inbox; its terminal shows {plural(agent['inbox_asks'], 'ask')}: "
                                      f"{agent['inbox_status']}")]
    else:
        held = []
    return held + [(finding["count"], f"finding: {finding.get('title')}") for finding in findings_of(agent, saved)]
