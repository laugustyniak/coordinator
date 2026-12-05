"""Bind a started/restarted coordinator to its domain and regroup surviving delegates."""

from __future__ import annotations

import subprocess

import assignments
from check_error import CheckError
import fleet


def _member_agents(herd: fleet.Fleet, domain: str, by_session: dict[str, dict]) -> list[dict]:
    selected: dict[str, dict] = {}
    if domain in herd.backlogs:
        for member in herd.members_of(domain):
            agent = member.get("agent")
            address = (agent or {}).get("address")
            if address and address not in selected:
                selected[address] = agent
    for agent in herd.agents:
        address = agent.get("address")
        if not address or address in selected:
            continue
        session = fleet.session_of(agent)
        if agent.get("domain") == domain or (session and session in by_session):
            selected[address] = agent
    return list(selected.values())


def regroup_delegates(
    domain: str,
    coordinator_address: str,
    coordinator_session: str | None = None,
    cwd: str | None = None,
) -> tuple[list[str], list[tuple[str, str, str]]]:
    """Persist coordinator binding and re-parent surviving domain delegates.

    Returns (regrouped_names, failed_items) where each failure is (name, address, error_detail).
    """
    assignments.validate_safe_id(domain, "domain")
    assignments.save_coordinator(domain, {
        "session": coordinator_session or "",
        "runtime": "herdr",
        "handle": {"address": coordinator_address},
        "cwd": cwd or "",
    })
    by_session = {r["session"]: r for r in assignments.load_assignments(domain) if r.get("session")}
    try:
        herd = fleet.Fleet()
    except CheckError as error:
        return [], [(f"fleet inventory for {domain}", "", str(error))]
    candidates = _member_agents(herd, domain, by_session)

    regrouped: list[str] = []
    failed: list[tuple[str, str, str]] = []
    for agent in candidates:
        address = agent.get("address")
        if not address or address == coordinator_address or agent.get("role") == "coordinator":
            continue
        name = agent.get("name") or address
        try:
            proc = subprocess.run(
                ["hc", "label", address, f"fleet.parent={coordinator_address}", f"fleet.domain={domain}"],
                capture_output=True, text=True, timeout=fleet.COMMAND_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            failed.append((name, address, str(error)))
            continue
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:200]
            failed.append((name, address, detail))
            continue
        session = fleet.session_of(agent)
        if session and session in by_session:
            if not assignments.update_assignment_parent(session, address, coordinator_address):
                failed.append((name, address, "assignment was concurrently ended or moved"))
                continue
        regrouped.append(name)
    return regrouped, failed
