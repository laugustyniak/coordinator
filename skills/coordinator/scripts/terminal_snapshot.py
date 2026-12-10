"""
One read of the herdr-core terminals, saved in a file that every fleet script
reading the same server shares, so the fleet runs `hc ls` and `hc get` once
for all of them.

The file holds each terminal's `hc ls` entry, its `hc get` output and when
each was read. A saved read is used when every part of it was read after the
caller's fresh_after, and its `hc ls` under FRESH_SECONDS ago. Otherwise
one process reads and saves while the others wait on the file's lock. A new
read reuses a terminal's `hc get` output when that terminal is not working,
its `hc ls` entry is unchanged, and the output was read after fresh_after
and under DETAILS_REUSED_SECONDS ago. A process that waits longer than
LOCK_WAIT_SECONDS reads for itself, so a stuck lock never stops a read.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import socket
import time
from pathlib import Path
from typing import Callable, List, Optional, Tuple

FRESH_SECONDS = 5.0
DETAILS_REUSED_SECONDS = 30.0
LOCK_WAIT_SECONDS = 3.0
LOCK_RETRY_SECONDS = 0.05
SERVER_VARIABLES = ("HC_SOCKET", "HC_SESSION", "XDG_RUNTIME_DIR", "HC_TERMINAL_SOCKET")
LISTED_FIELDS_THAT_REUSE_DETAILS = ("agent", "status", "turn", "state", "cwd", "where", "name")

ListedTerminal = dict
TerminalDetails = Optional[dict]
Terminals = List[Tuple[ListedTerminal, TerminalDetails]]


def snapshot_path(state_dir: Path) -> Path:
    """The snapshot of the herdr-core server that `hc` reads here.

    `hc` finds its server from SERVER_VARIABLES, so a process that reaches another server never shares the file.
    """
    server = "\0".join([socket.gethostname()] + [os.environ.get(name, "") for name in SERVER_VARIABLES])
    return state_dir / f"terminals-{hashlib.sha256(server.encode()).hexdigest()[:12]}.json"


def saved_read(path: Path) -> dict | None:
    try:
        saved = json.loads(path.read_text())
        read_at = float(saved["read_at"])
        entries = [dict(listed=dict(entry["listed"]), terminal=entry["terminal"], read_at=float(entry["read_at"]))
                   for entry in saved["terminals"]]
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return dict(read_at=read_at, terminals=entries)


def is_fresh(saved: dict, fresh_after: float) -> bool:
    oldest_part = min([saved["read_at"]] + [entry["read_at"] for entry in saved["terminals"]])
    return 0 <= time.time() - saved["read_at"] < FRESH_SECONDS and oldest_part > fresh_after


def new_read(previous: dict | None, fresh_after: float, list_terminals: Callable[[], list],
             get_terminal: Callable[[str], TerminalDetails]) -> dict:
    """Any failed lookup but a terminal that ended stops the read, so a live terminal is never taken for gone."""
    read_at = time.time()
    reusable = {
        entry["listed"]["address"]: entry for entry in (previous or {}).get("terminals", [])
        if entry["terminal"] is not None and fresh_after < entry["read_at"] and read_at - entry["read_at"] < DETAILS_REUSED_SECONDS
    }
    entries = []
    for listed in list_terminals():
        earlier = reusable.get(listed["address"])
        unchanged = earlier is not None and all(
            earlier["listed"].get(field) == listed.get(field) for field in LISTED_FIELDS_THAT_REUSE_DETAILS)
        if unchanged and listed.get("status") != "working":
            entries.append(dict(earlier, listed=listed))
        else:
            looked_up_at = time.time()
            entries.append(dict(listed=listed, terminal=get_terminal(listed["address"]), read_at=looked_up_at))
    return dict(read_at=read_at, terminals=entries)


def held_lock(path: Path):
    """The snapshot's lock file, open and held, or None when another process held it too long or it cannot be locked."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock_file = open(f"{path}.lock", "a")
    except OSError:
        return None
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return lock_file
        except BlockingIOError:
            if time.monotonic() >= deadline:
                lock_file.close()
                return None
            time.sleep(LOCK_RETRY_SECONDS)
        except OSError:
            lock_file.close()
            return None


def save(path: Path, snapshot: dict) -> None:
    temporary = f"{path}.tmp.{os.getpid()}"
    try:
        with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(snapshot, f)
        os.replace(temporary, path)
    except OSError:
        pass


def shared_read(path: Path, list_terminals: Callable[[], list], get_terminal: Callable[[str], TerminalDetails],
                fresh_after: float) -> Terminals:
    """Each live terminal's `hc ls` entry with its `hc get` output, or None when it ended between the two."""
    saved = saved_read(path)
    if saved is None or not is_fresh(saved, fresh_after):
        lock_file = held_lock(path)
        try:
            saved = saved_read(path) if lock_file is not None else saved
            if saved is None or not is_fresh(saved, fresh_after):
                saved = new_read(saved, fresh_after, list_terminals, get_terminal)
                save(path, saved)
        finally:
            if lock_file is not None:
                lock_file.close()
    return [(entry["listed"], entry["terminal"]) for entry in saved["terminals"]]
