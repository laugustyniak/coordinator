"""
Durable assignment records for live delegates and coordinator bindings under <state_dir>.

The coordinator scripts treat <state_dir>/delegates/<session>.json as the
single source of truth for delegate identity, ownership, task, brief, model,
effort, and runtime handle. Terminal runtimes (such as Herdr labels) receive
one-way projections of this metadata.
"""

from __future__ import annotations

from contextlib import contextmanager
import datetime as dt
import fcntl
import json
import os
import re
import tempfile
from pathlib import Path

from config import CONFIG

REQUIRED_DELEGATE_FIELDS = ("name", "domain", "session", "cwd", "runtime")
SAFE_SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\Z")
SAFE_DOMAIN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]*\Z")


def validate_safe_id(value: str, kind: str = "identifier") -> str:
    """Require a safe single filename component with no traversal, slashes, or trailing newline."""
    if not isinstance(value, str) or value != value.strip() or "/" in value or "\\" in value or ".." in value or "\x00" in value:
        raise ValueError(f"invalid {kind} {value!r}")
    pattern = SAFE_DOMAIN_RE if kind == "domain" else SAFE_SESSION_RE
    if not pattern.match(value):
        raise ValueError(f"invalid {kind} {value!r}")
    return value


def _contained_json_path(base_dir: Path, raw_id: str, kind: str) -> Path:
    safe_id = validate_safe_id(raw_id, kind)
    base = Path(os.path.abspath(str(base_dir)))
    candidate = Path(os.path.abspath(str(base / f"{safe_id}.json")))
    if candidate.parent != base:
        raise ValueError(f"{kind} {raw_id!r} escapes {base}")
    return candidate


def _resolved_state_dir(state_dir: Path | str | None = None) -> Path:
    if state_dir is not None:
        return Path(state_dir).expanduser()
    return Path(CONFIG["state_dir"]).expanduser()


def delegates_dir(state_dir: Path | str | None = None) -> Path:
    return _resolved_state_dir(state_dir) / "delegates"


def coordinators_dir(state_dir: Path | str | None = None) -> Path:
    return _resolved_state_dir(state_dir) / "coordinators"


def assignment_path(session_id: str, state_dir: Path | str | None = None) -> Path:
    return _contained_json_path(delegates_dir(state_dir), session_id, "session")


def coordinator_path(domain: str, state_dir: Path | str | None = None) -> Path:
    return _contained_json_path(coordinators_dir(state_dir), domain, "domain")


@contextmanager
def _session_lock(session_id: str, state_dir: Path | str | None = None):
    safe_id = validate_safe_id(session_id, "session")
    folder = delegates_dir(state_dir)
    folder.mkdir(parents=True, exist_ok=True)
    lock_path = folder / f".{safe_id}.lock"
    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _write_json_atomic(path: Path, payload: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise
    return path


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _is_valid_delegate_record(record: object) -> bool:
    if not isinstance(record, dict):
        return False
    return all(isinstance(record.get(key), str) and record[key].strip() for key in REQUIRED_DELEGATE_FIELDS)


def save_assignment(record: dict, state_dir: Path | str | None = None) -> Path:
    """Validate and atomically persist a live delegate assignment record under a per-session lock."""
    if not _is_valid_delegate_record(record):
        missing = [key for key in REQUIRED_DELEGATE_FIELDS if not isinstance(record.get(key), str) or not record[key].strip()]
        raise ValueError(f"delegate assignment missing required fields: {', '.join(missing)}")
    validate_safe_id(record["domain"], "domain")
    path = assignment_path(record["session"], state_dir)
    with _session_lock(record["session"], state_dir):
        created_at = record.get("created_at")
        if not created_at and path.is_file():
            try:
                existing = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(existing, dict) and isinstance(existing.get("created_at"), str):
                    created_at = existing["created_at"]
            except (OSError, json.JSONDecodeError):
                pass
        now = _now_iso()
        payload = {
            "version": 1,
            "name": record["name"],
            "domain": record["domain"],
            "session": record["session"],
            "cwd": record["cwd"],
            "runtime": record["runtime"],
            "program": record.get("program") or "claude",
            "task": record.get("task"),
            "brief": record.get("brief"),
            "model": record.get("model"),
            "effort": record.get("effort"),
            "tab_label": record.get("tab_label"),
            "handle": dict(record["handle"]) if isinstance(record.get("handle"), dict) else {},
            "created_at": created_at or now,
            "updated_at": now,
        }
        return _write_json_atomic(path, payload)


def update_assignment_parent(
    session_id: str,
    expected_address: str,
    new_parent: str,
    state_dir: Path | str | None = None,
) -> bool:
    """Update only handle.parent if the assignment still exists and holds `expected_address`."""
    if not session_id:
        return False
    path = assignment_path(session_id, state_dir)
    with _session_lock(session_id, state_dir):
        if not path.is_file():
            return False
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        if not _is_valid_delegate_record(existing):
            return False
        handle = dict(existing.get("handle") or {})
        if handle.get("address") != expected_address:
            return False
        handle["parent"] = new_parent
        existing["handle"] = handle
        existing["updated_at"] = _now_iso()
        _write_json_atomic(path, existing)
        return True


def load_assignments(domain: str | None = None, state_dir: Path | str | None = None, strict: bool = False) -> list[dict]:
    """Load valid delegate assignment records. When strict is True, raise on unreadable directories or invalid files."""
    folder = delegates_dir(state_dir)
    if os.path.islink(folder) and not os.path.exists(folder):
        if strict:
            raise ValueError(f"delegate assignments directory {folder} is a dangling symlink")
        return []
    try:
        entries = sorted(Path(entry.path) for entry in os.scandir(folder) if entry.name.endswith(".json"))
    except FileNotFoundError:
        return []
    except OSError as error:
        if strict:
            raise ValueError(f"cannot read delegate assignments directory {folder}: {error}") from error
        return []
    records = []
    for path in entries:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            if strict:
                raise ValueError(f"invalid delegate assignment {path}: {error}") from error
            continue
        if not _is_valid_delegate_record(record):
            if strict:
                raise ValueError(f"incomplete delegate assignment {path}")
            continue
        if domain is None or record["domain"] == domain:
            records.append(record)
    return records


def find_assignment(
    *,
    session: str | None = None,
    name: str | None = None,
    address: str | None = None,
    state_dir: Path | str | None = None,
) -> dict | None:
    """Find a live assignment. When `session` is given, require an exact session match."""
    records = load_assignments(state_dir=state_dir)
    if session:
        return next((r for r in records if r["session"] == session), None)
    if name:
        match = next((r for r in records if r["name"] == name), None)
        if match is not None:
            return match
    if address:
        match = next((r for r in records if (r.get("handle") or {}).get("address") == address), None)
        if match is not None:
            return match
    return None


def remove_assignment(
    session_id: str,
    state_dir: Path | str | None = None,
    *,
    expected_address: str | None = None,
) -> bool:
    """Remove a delegate assignment record under a per-session lock. When `expected_address` is given, keep replacement handles."""
    if not session_id:
        return False
    path = assignment_path(session_id, state_dir)
    with _session_lock(session_id, state_dir):
        if expected_address is not None:
            if not path.is_file():
                return False
            try:
                existing = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return False
            if (existing.get("handle") or {}).get("address") != expected_address:
                return False
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False


def save_coordinator(domain: str, record: dict, state_dir: Path | str | None = None) -> Path:
    """Persist a coordinator binding record keyed by domain."""
    if not domain or not isinstance(record, dict):
        raise ValueError("coordinator record requires a domain name and dictionary payload")
    payload = {"version": 1, "domain": domain, **record, "updated_at": _now_iso()}
    return _write_json_atomic(coordinator_path(domain, state_dir), payload)


def load_coordinators(state_dir: Path | str | None = None) -> dict[str, dict]:
    """Load persisted coordinator bindings keyed by domain."""
    folder = coordinators_dir(state_dir)
    if not folder.is_dir():
        return {}
    loaded = {}
    for path in sorted(folder.glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(record, dict) and isinstance(record.get("domain"), str) and record["domain"]:
            loaded[record["domain"]] = record
    return loaded


def overlay_assignments(agents: list[dict], state_dir: Path | str | None = None) -> list[dict]:
    """Overlay durable assignment records (<state_dir>/delegates) onto live agents by positive session identity."""
    records = load_assignments(state_dir=state_dir)
    if not records:
        return agents
    by_session = {r["session"]: r for r in records if r.get("session")}
    out = []
    for agent in agents:
        if agent.get("role") == "coordinator":
            out.append(agent)
            continue
        session = agent.get("session") or ""
        record = by_session.get(session) if session else None
        if record is None:
            out.append(agent)
            continue
        merged = dict(agent)
        merged["domain"] = record["domain"]
        merged["name"] = merged.get("name") or record["name"]
        merged["session"] = record["session"]
        merged["runtime"] = record["runtime"]
        merged["by_record"] = True
        for field in ("task", "brief", "model", "effort"):
            if record.get(field):
                merged[field] = record[field]
        if record.get("tab_label") and not merged.get("tab_label"):
            merged["tab_label"] = record["tab_label"]
        out.append(merged)
    return out
