"""Follow `hc events --json` changes live with automatic reconnect and full reconcile fallback."""

from __future__ import annotations

import atexit
import json
import os
import select
import subprocess
import time

HEARTBEAT_METHOD = "heartbeat"


class HcEventStream:
    """Subscribe to `hc events --json` for immediate wakeups while letting callers fall back on disconnect."""

    def __init__(
        self,
        domain: str | None = None,
        *,
        enabled: bool = True,
        backoff_base: float = 1.0,
        backoff_max: float = 30.0,
        stable_seconds: float = 30.0,
    ) -> None:
        self.domain = domain
        self.enabled = enabled
        self._backoff_base = backoff_base
        self._backoff_max = backoff_max
        self._stable_seconds = stable_seconds
        self._backoff = backoff_base
        self._next_connect_at = 0.0
        self._connected_at: float | None = None
        self._proc: subprocess.Popen | None = None
        self._fd: int | None = None
        self._buf = bytearray()
        self._snapshot_seen = False
        self.needs_reconcile = False
        self._closed = False
        atexit.register(self.close)

    def _maybe_reset_backoff(self, now: float) -> None:
        if self._connected_at is not None and (now - self._connected_at) >= self._stable_seconds:
            self._backoff = self._backoff_base

    @property
    def connected(self) -> bool:
        return self._proc is not None and self._proc.poll() is None and self._snapshot_seen

    def _command(self) -> list[str]:
        cmd = ["hc", "events", "--json"]
        if self.domain:
            cmd += ["--label", f"fleet.domain={self.domain}"]
        return cmd

    def _drop_proc(self, now: float | None = None, *, backoff: bool = True) -> None:
        now = time.monotonic() if now is None else now
        self._maybe_reset_backoff(now)
        proc, self._proc = self._proc, None
        self._fd = None
        self._buf.clear()
        self._snapshot_seen = False
        self._connected_at = None
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            try:
                if proc.stdout is not None:
                    proc.stdout.close()
            except OSError:
                pass
        if backoff:
            self._next_connect_at = now + self._backoff
            self._backoff = min(self._backoff_max, self._backoff * 2.0)

    def _drain_ready(self) -> tuple[list[str], bool]:
        """Read all non-blocking bytes currently in the pipe and split complete lines."""
        if self._fd is None:
            return [], True
        eof = False
        while True:
            try:
                readable, _, _ = select.select([self._fd], [], [], 0.0)
            except (OSError, ValueError):
                eof = True
                break
            if not readable:
                break
            try:
                chunk = os.read(self._fd, 65536)
            except OSError:
                eof = True
                break
            if not chunk:
                eof = True
                break
            self._buf.extend(chunk)
        lines: list[str] = []
        while True:
            idx = self._buf.find(b"\n")
            if idx < 0:
                break
            raw = bytes(self._buf[:idx])
            del self._buf[: idx + 1]
            lines.append(raw.decode("utf-8", "replace"))
        return lines, eof

    def _handle_line(self, line: str) -> tuple[bool, bool]:
        """Return (valid, counts_as_change)."""
        text = line.strip()
        if not text:
            return True, False
        if not self._snapshot_seen:
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                return False, False
            if not isinstance(parsed, dict):
                return False, False
            self._snapshot_seen = True
            self._connected_at = time.monotonic()
            self.needs_reconcile = True
            return True, True
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return False, False
        self._maybe_reset_backoff(time.monotonic())
        is_heartbeat = isinstance(parsed, dict) and parsed.get("method") == HEARTBEAT_METHOD
        return True, not is_heartbeat

    def ensure_connected(self, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        if not self.enabled or self._closed:
            return False
        if self._proc is not None:
            if self._proc.poll() is None:
                return True
            self._drop_proc(now)
            self.needs_reconcile = True
        if now < self._next_connect_at:
            return False
        try:
            proc = subprocess.Popen(
                self._command(),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
        except OSError:
            self._drop_proc(now)
            return False
        self._proc = proc
        self._fd = proc.stdout.fileno() if proc.stdout is not None else None
        self._buf.clear()
        self._snapshot_seen = False

        # Give `hc events` up to 0.2s to emit its initial snapshot (or exit cleanly if stubbed/unsupported).
        if self._fd is None:
            self._drop_proc(now)
            return False
        try:
            readable, _, _ = select.select([self._fd], [], [], 0.2)
        except (OSError, ValueError):
            self._drop_proc(now)
            return False
        if readable:
            lines, eof = self._drain_ready()
            for line in lines:
                valid, _ = self._handle_line(line)
                if not valid:
                    self._drop_proc(now)
                    return False
            if eof:
                self._drop_proc(now)
                return False
        elif proc.poll() is not None:
            self._drop_proc(now)
            return False
        return True

    def consume_reconcile(self) -> bool:
        needed = self.needs_reconcile
        self.needs_reconcile = False
        return needed

    def wait(self, timeout: float) -> bool:
        """Wait up to `timeout` seconds for a change event or reconnect reconciliation."""
        deadline = time.monotonic() + max(0.0, timeout)
        if not self.ensure_connected():
            if self.needs_reconcile:
                return self.consume_reconcile()
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(remaining)
            return self.consume_reconcile()
        if self.needs_reconcile:
            return self.consume_reconcile()

        got_event = False
        if self._fd is None:
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(remaining)
            return self.consume_reconcile()

        while True:
            remaining = max(0.0, deadline - time.monotonic())
            try:
                readable, _, _ = select.select([self._fd], [], [], remaining)
            except (OSError, ValueError):
                self._drop_proc()
                self.needs_reconcile = True
                return self.consume_reconcile()
            if not readable:
                break
            lines, eof = self._drain_ready()
            for line in lines:
                valid, changed = self._handle_line(line)
                if not valid:
                    self._drop_proc()
                    self.needs_reconcile = True
                    return self.consume_reconcile()
                if changed:
                    got_event = True
            if eof:
                self._drop_proc()
                self.needs_reconcile = True
                return self.consume_reconcile()
            if got_event or time.monotonic() >= deadline:
                break
        reconcile = self.consume_reconcile()
        return got_event or reconcile

    def close(self) -> None:
        self._closed = True
        self._drop_proc(backoff=False)
