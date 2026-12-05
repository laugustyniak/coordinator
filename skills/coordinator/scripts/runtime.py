"""
Semantic runtime interface for starting, observing, messaging, and stopping delegates.

Coordinator code calls semantic lifecycle operations rather than hardcoding
Herdr commands everywhere, while Herdr retains full native capabilities
(parentage, Spaces, tabs, pinning, draft-aware sends).
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
import shutil
import subprocess

from check_error import CheckError
import config
import fleet


@dataclass
class StartResult:
    address: str
    handle: dict
    running: bool
    tab_named: bool
    labels: dict


@dataclass
class FollowUpResult:
    status: str  # "accepted" | "needs_human_input" | "unconfirmed" | "failed"
    detail: str = ""
    raw: str = ""


class Runtime:
    name: str = "base"

    def observe(self) -> list[dict]:
        raise NotImplementedError

    def start(
        self,
        name: str | None,
        cwd: str,
        program: list[str],
        *,
        tab_label: str,
        labels: dict[str, str],
        coordinator: dict | None = None,
        tab: str | None = None,
        space: str | None = None,
        parent: str | None = None,
    ) -> StartResult:
        raise NotImplementedError

    def follow_up(self, agent: dict, text: str, *, timeout: int = 120) -> FollowUpResult:
        raise NotImplementedError

    def stop(self, agent: dict) -> None:
        raise NotImplementedError

    def read_output(self, agent: dict, lines: int = 40, *, raw: bool = False) -> str:
        raise NotImplementedError

    def occupants(self, agent_programs: tuple[str, ...] = ("claude", "codex")) -> list[dict] | None:
        """Running sessions in this runtime, or None if inspection failed (fail closed)."""
        raise NotImplementedError


class HerdrRuntime(Runtime):
    name = "herdr"

    def observe(self) -> list[dict]:
        return fleet.load_agents()

    def start(
        self,
        name: str | None,
        cwd: str,
        program: list[str],
        *,
        tab_label: str,
        labels: dict[str, str],
        coordinator: dict | None = None,
        tab: str | None = None,
        space: str | None = None,
        parent: str | None = None,
    ) -> StartResult:
        resolved_space = space or (coordinator.get("space") if coordinator else None)
        if not resolved_space:
            addr = (coordinator or {}).get("address") or "(coordinator)"
            raise CheckError(f"terminal {addr} has no herdr.space label, so the new tab has no space to open in")
        resolved_parent = parent if parent is not None else (coordinator.get("address") if coordinator else None)
        terminal = fleet.launch(
            name=name,
            cwd=cwd,
            tab_label=tab_label,
            space=resolved_space,
            labels=labels,
            program=program,
            parent=resolved_parent,
            tab=tab,
        )
        terminal_labels = terminal.get("labels") or {}
        handle = {
            "address": terminal["address"],
            "space": resolved_space,
            "tab": terminal_labels.get("herdr.tab"),
            "parent": resolved_parent,
        }
        return StartResult(
            address=terminal["address"],
            handle=handle,
            running=bool(terminal.get("running")),
            tab_named=bool(terminal.get("tab_named")),
            labels=terminal_labels,
        )

    def follow_up(self, agent: dict, text: str, *, timeout: int = 120) -> FollowUpResult:
        to = agent["address"]
        try:
            send = subprocess.run(
                ["hc", "send", "--json", "--", to, text],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return FollowUpResult("failed", detail=f"hc send {to}: {error}")
        raw = (send.stdout or send.stderr).strip()
        if send.returncode != 0:
            return FollowUpResult("failed", detail=f"hc send {to} exited with {send.returncode}", raw=raw)
        return FollowUpResult("accepted", raw=raw)

    def stop(self, agent: dict) -> None:
        fleet.end_terminal(agent["address"])

    def read_output(self, agent: dict, lines: int = 40, *, raw: bool = False) -> str:
        if raw:
            return fleet.run(["hc", "read", "--lines", str(lines), agent["address"]])
        return fleet.terminal_text(agent["address"], lines=lines)

    def occupants(self, agent_programs: tuple[str, ...] = ("claude", "codex")) -> list[dict] | None:
        if shutil.which("hc") is None:
            return []
        try:
            listed_proc = subprocess.run(["hc", "ls", "--json"], capture_output=True, text=True)
        except OSError:
            return None
        if listed_proc.returncode != 0:
            return None
        try:
            payload = json.loads(listed_proc.stdout)
        except json.JSONDecodeError:
            return None
        if not isinstance(payload, dict) or not isinstance(payload.get("terminals"), list):
            return None
        terminals = payload["terminals"]

        sessions = []
        for listed in terminals:
            try:
                got = subprocess.run(["hc", "get", listed["address"], "--json"], capture_output=True, text=True)
            except OSError:
                return None
            if got.returncode == fleet.HC_NOT_FOUND:
                continue
            if got.returncode != 0:
                return None
            try:
                terminal = json.loads(got.stdout)
            except json.JSONDecodeError:
                return None
            argv = (terminal.get("foreground") or {}).get("argv") or []
            started_from_shell = bool(argv) and os.path.basename(argv[0]) in agent_programs
            is_agent = listed.get("agent") == fleet.AGENT_PROGRAM or listed.get("status") is not None or started_from_shell
            if not is_agent:
                continue
            labels = terminal.get("labels") or {}
            cwd = (terminal.get("foreground") or {}).get("cwd") or terminal.get("cwd")
            sessions.append({
                "address": terminal.get("address") or listed["address"],
                "name": terminal.get("name") or terminal["address"],
                "tab": labels.get("where") or "no tab",
                "cwd": os.path.realpath(cwd) if cwd else "",
                "inbox": labels.get("inbox.status") if labels.get("inbox.needs-you") else None,
            })
        return sessions


def resolve_runtime(configured: str | None = None) -> Runtime:
    choice = configured or config.CONFIG["runtime"]
    if choice in ("auto", "herdr"):
        return HerdrRuntime()
    raise CheckError(f"runtime {choice!r} is not implemented yet; only 'herdr' and 'auto' are available in this build")
