"""
One read of the herdr-core terminals, saved in a file that every fleet script
reading the same server shares, so the fleet runs `hc ls` and `hc get` once
for all of them.

A saved read is used when it began after the caller's fresh_after and under
FRESH_SECONDS ago. Otherwise one process reads and saves while the others
wait on the file's lock. A process that waits longer than LOCK_WAIT_SECONDS
reads for itself, so a stuck lock never stops a read.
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
LOCK_WAIT_SECONDS = 3.0
LOCK_RETRY_SECONDS = 0.05

ListedTerminal = dict
TerminalDetails = Optional[dict]
Terminals = List[Tuple[ListedTerminal, TerminalDetails]]


def snapshot_path(state_dir: Path) -> Path:
    """The snapshot of the herdr-core server that `hc` reads here, so no other server's terminals are shared."""
    server = f"{socket.gethostname()}\0{os.environ.get('HC_TERMINAL_SOCKET') or 'default'}"
    return state_dir / f"terminals-{hashlib.sha256(server.encode()).hexdigest()[:12]}.json"


def saved_read(path: Path, fresh_after: float) -> Terminals | None:
    try:
        saved = json.loads(path.read_text())
        read_at = float(saved["read_at"])
        terminals = [(entry["listed"], entry["terminal"]) for entry in saved["terminals"]]
    except (OSError, ValueError, TypeError, KeyError):
        return None
    is_fresh = 0 <= time.time() - read_at < FRESH_SECONDS and read_at > fresh_after
    return terminals if is_fresh else None


def held_lock(path: Path):
    """The snapshot's lock file, open and held, or None when another process held it too long or it cannot open."""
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


def save(path: Path, read_at: float, terminals: Terminals) -> None:
    temporary = f"{path}.tmp.{os.getpid()}"
    try:
        Path(temporary).write_text(json.dumps(dict(
            read_at=read_at, terminals=[dict(listed=listed, terminal=terminal) for listed, terminal in terminals])))
        os.replace(temporary, path)
    except OSError:
        pass


def shared_read(path: Path, read: Callable[[], Terminals], fresh_after: float) -> Terminals:
    """The saved read at path when it is fresh for fresh_after, or a new read that is then saved there."""
    saved = saved_read(path, fresh_after)
    if saved is not None:
        return saved
    lock_file = held_lock(path)
    if lock_file is None:
        return read()
    with lock_file:
        saved = saved_read(path, fresh_after)
        if saved is not None:
            return saved
        read_at = time.time()
        terminals = read()
        save(path, read_at, terminals)
        return terminals
