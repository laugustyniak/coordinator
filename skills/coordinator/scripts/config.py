"""
The user's settings for the coordinator scripts, from
~/.config/coordinator/config.json or the file COORDINATOR_CONFIG names.
Every key is optional; DEFAULTS lists them. An unknown key, or a value of
the wrong JSON type, stops every script with exit status 2.

backlog_dir and backlog_limit_kb are the older names of notes_dir and
notes_limit_kb, and either name works. A limit left unset takes the default
for the shape of the domain's notes file, which backlog.py gives.
"""

from __future__ import annotations

import copy
import json
import os
import re
import sys
import tempfile
from pathlib import Path


class _ConfigDict(dict):
    """Dict carrying its explicit top-level overrides for effective_config(base=...)."""
    def __init__(self, data: dict, explicit_overrides: dict | None = None):
        super().__init__(data)
        self._explicit_overrides = explicit_overrides

CONFIG_FILE = Path(os.environ.get("COORDINATOR_CONFIG") or Path.home() / ".config" / "coordinator" / "config.json").expanduser()
DEFAULTS = {
    "notes_dir": "~/.config/coordinator/backlogs",
    "state_dir": "~/.local/state/coordinator",
    "runtime": "auto",
    "herdr": {"split_inbox": True, "pin_coordinator": True},
    "max_working_delegates": 3,
    "max_global_working_delegates": 4,
    "max_asks": 5,
    "idle_hours": 24,
    "worktree_template": "<parent>/worktrees/<repo>/<name>",
    "github": "auto",
    "inbox": "auto",
    "new_prs": "all",
    "instructions_file": None,
    "keep_running": [],
    "delegate_claude_args": [],
    "delegate_env": {},
    "inbox_store": None,
    "notes_limit_kb": None,
    "done_limit_kb": None,
    "trim_by_delegate_over_kb": 150,
    "user_names": [],
    "open_ask_patterns": [],
    "check_for_updates": True,
    "fast_forward_main_checkouts": False,
    "improvements_owner": None,
    "profiles": {},
    "active_profile": None,
    "domains": {},
}
TYPES_OF_UNSET_DEFAULTS = {"notes_limit_kb": int, "done_limit_kb": int, "instructions_file": str, "inbox_store": str, "active_profile": str, "improvements_owner": str}
OLDER_NAMES = {"backlog_dir": "notes_dir", "backlog_limit_kb": "notes_limit_kb"}
# Accepted and ignored so older config files keep working during upgrade.
DEPRECATED_KEYS = {"pr_limits", "delegate_codex_overrides"}

STRING_LIST_KEYS = {"keep_running", "delegate_claude_args", "user_names", "open_ask_patterns"}
BLOCKED_CLAUDE_FLAGS = ("--session-id", "--resume", "-r", "--continue", "-c", "--name", "-n", "--bg", "--background")
ENUM_VALUES = {
    "runtime": {"auto", "herdr"},
    "github": {"auto", "on", "off"},
    "inbox": {"auto", "on", "off"},
    "new_prs": {"all", "none"},
}
INT_RANGES = {
    "max_working_delegates": (1, 20),
    "max_global_working_delegates": (1, 50),
    "max_asks": (1, 20),
    "idle_hours": (1, 720),
    "notes_limit_kb": (1, None),
    "done_limit_kb": (1, None),
    "trim_by_delegate_over_kb": (1, None),
}
HERDR_KEYS = {"split_inbox", "pin_coordinator"}
DOMAIN_OVERRIDE_KEYS = {
    "runtime",
    "herdr",
    "max_working_delegates",
    "max_asks",
    "idle_hours",
    "worktree_template",
    "github",
    "inbox",
    "new_prs",
    "delegate_claude_args",
    "delegate_env",
    "instructions_file",
    "keep_running",
}
PROFILE_DISALLOWED_KEYS = {"profiles", "active_profile", "domains"}
_EXPLICIT_OVERRIDES_BY_CONFIG: dict[Path, dict] = {}


def _validate_layer(raw: dict, source: str, *, allowed_keys: set[str], allow_aliases: bool = False) -> dict:
    if not isinstance(raw, dict):
        raise ValueError(f"{source} holds no JSON object")
    permitted = set(allowed_keys) | (set(OLDER_NAMES) | DEPRECATED_KEYS if allow_aliases else set())
    unknown = sorted(set(raw) - permitted)
    if unknown:
        raise ValueError(f"{source} has unknown keys: {', '.join(unknown)}. Known keys: {', '.join(sorted(allowed_keys))}")
    active = {
        key: value for key, value in raw.items()
        if not (allow_aliases and (key in DEPRECATED_KEYS or key in OLDER_NAMES))
    }
    if allow_aliases:
        for older, newer in OLDER_NAMES.items():
            if older not in raw:
                continue
            if newer in raw and raw[newer] != raw[older]:
                raise ValueError(f"{source} sets both {newer} and its older name {older}, to different values. Keep {newer}")
            active[newer] = raw[older]

    for key, value in active.items():
        default_val = DEFAULTS[key]
        expected = type(default_val) if default_val is not None else TYPES_OF_UNSET_DEFAULTS.get(key)
        if key == "delegate_env" and value is None and allow_aliases:
            continue
        if expected is not None and value is not None and type(value) is not expected:
            raise ValueError(f"{source}: {key} must be a JSON {expected.__name__}")
        if default_val is not None and value is None and not (key == "delegate_env" and allow_aliases):
            raise ValueError(f"{source}: {key} cannot be null")
        if key in STRING_LIST_KEYS:
            if not all(isinstance(item, str) for item in value):
                raise ValueError(f"{source}: {key} must be a JSON list of strings")
        if key == "delegate_claude_args":
            for arg in value:
                if arg in BLOCKED_CLAUDE_FLAGS or any(arg.startswith(f"{flag}=") for flag in BLOCKED_CLAUDE_FLAGS):
                    raise ValueError(f"{source}: delegate_claude_args cannot set {arg}; Coordinator owns session identity")
        if key in ENUM_VALUES and value not in ENUM_VALUES[key]:
            allowed = ", ".join(sorted(ENUM_VALUES[key]))
            raise ValueError(f"{source}: {key} must be one of {allowed}")
        if key in INT_RANGES and value is not None:
            low, high = INT_RANGES[key]
            if value < low or (high is not None and value > high):
                bounds = f"at least {low}" if high is None else f"between {low} and {high}"
                raise ValueError(f"{source}: {key} must be {bounds}")
        if key == "worktree_template":
            if not value.strip() or "<name>" not in value:
                raise ValueError(f"{source}: worktree_template must be non-empty and contain <name>")
        if key == "instructions_file" and value is not None and not value.strip():
            raise ValueError(f"{source}: instructions_file cannot be empty")
        if key == "improvements_owner" and value is not None and not value.strip():
            raise ValueError(f"{source}: improvements_owner cannot be empty")
        if key == "herdr":
            bad_herdr = sorted(set(value) - HERDR_KEYS)
            if bad_herdr:
                raise ValueError(f"{source}: herdr has unknown keys: {', '.join(bad_herdr)}")
            for hkey, hval in value.items():
                if type(hval) is not bool:
                    raise ValueError(f"{source}: herdr.{hkey} must be a JSON bool")
        if key == "delegate_env" and value is not None:
            for env_key, env_value in value.items():
                if not isinstance(env_key, str) or not env_key or "=" in env_key or not isinstance(env_value, str):
                    raise ValueError(f"{source}: delegate_env must map non-empty variable names to strings")
    return active


def validate_config_dict(saved: dict, source: str = "<config>") -> dict:
    """Validate raw JSON overrides and return a normalized full config dict over DEFAULTS."""
    active = _validate_layer(saved, source, allowed_keys=set(DEFAULTS), allow_aliases=True)
    if "profiles" in active:
        validated_profiles = {}
        profile_allowed = set(DEFAULTS) - PROFILE_DISALLOWED_KEYS
        for pname, pvalue in active["profiles"].items():
            if not isinstance(pname, str) or not pname.strip():
                raise ValueError(f"{source}: profile names must be non-empty strings")
            validated_profiles[pname] = _validate_layer(
                pvalue, f"{source} profiles.{pname}", allowed_keys=profile_allowed, allow_aliases=False
            )
        active["profiles"] = validated_profiles
    if active.get("active_profile") is not None:
        profiles = active.get("profiles", {})
        if active["active_profile"] not in profiles:
            raise ValueError(f"{source}: active_profile {active['active_profile']!r} is not defined in profiles")
    if "domains" in active:
        validated_domains = {}
        for dname, dvalue in active["domains"].items():
            if (
                not isinstance(dname, str)
                or dname != dname.strip()
                or "/" in dname
                or "\\" in dname
                or ".." in dname
                or "\x00" in dname
                or not re.match(r"^[A-Za-z0-9][A-Za-z0-9 ._-]*\Z", dname)
            ):
                raise ValueError(f"{source}: domain override names must be safe single-component identifiers")
            validated_domains[dname] = _validate_layer(
                dvalue, f"{source} domains.{dname}", allowed_keys=DOMAIN_OVERRIDE_KEYS, allow_aliases=False
            )
        active["domains"] = validated_domains

    merged = copy.deepcopy(DEFAULTS)
    for key, value in active.items():
        if key == "delegate_env" and value is None:
            merged[key] = {}
        elif key == "herdr":
            merged["herdr"] = {**DEFAULTS["herdr"], **value}
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _merge_layer(target: dict, layer: dict) -> dict:
    out = copy.deepcopy(target)
    for key, value in layer.items():
        if key in ("herdr", "delegate_env") and isinstance(value, dict):
            base_map = dict(out.get(key) or {})
            base_map.update(copy.deepcopy(value))
            out[key] = base_map
        else:
            out[key] = copy.deepcopy(value)
    return out


def _record_explicit_overrides(path: Path, active: dict) -> None:
    overrides = {}
    for key, value in active.items():
        if key in PROFILE_DISALLOWED_KEYS:
            continue
        overrides[key] = {} if key == "delegate_env" and value is None else copy.deepcopy(value)
    _EXPLICIT_OVERRIDES_BY_CONFIG[Path(path).expanduser()] = overrides


def _apply_active_profile(validated: dict, path: Path, explicit: dict) -> _ConfigDict:
    wrapped = _ConfigDict(validated, copy.deepcopy(explicit))
    resolved = effective_config(domain=None, base=wrapped, config_path=Path(path).expanduser())
    for key, value in resolved.items():
        wrapped[key] = copy.deepcopy(value)
    return wrapped


def load_config(path: Path = CONFIG_FILE) -> _ConfigDict:
    """The user's settings over DEFAULTS (with active_profile applied). A missing file means every default."""
    path = Path(path).expanduser()
    try:
        saved = json.loads(path.read_text()) if path.is_file() else {}
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"cannot read {path}: {error}")
    if not isinstance(saved, dict):
        raise ValueError(f"{path} holds no JSON object")
    active = _validate_layer(saved, str(path), allowed_keys=set(DEFAULTS), allow_aliases=True)
    validated = validate_config_dict(saved, str(path))
    _record_explicit_overrides(path, active)
    return _apply_active_profile(validated, path, _EXPLICIT_OVERRIDES_BY_CONFIG[path])


def save_config(raw_overrides: dict, path: Path = CONFIG_FILE) -> _ConfigDict:
    """Validate raw overrides before atomically writing them to config.json."""
    active = _validate_layer(raw_overrides, str(path), allowed_keys=set(DEFAULTS), allow_aliases=True)
    validated = validate_config_dict(raw_overrides, str(path))
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(raw_overrides, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise
    _record_explicit_overrides(path, active)
    return _apply_active_profile(validated, path, _EXPLICIT_OVERRIDES_BY_CONFIG[path])


def effective_config(domain: str | None = None, base: dict | None = None, config_path: Path | None = None) -> dict:
    """Resolve DEFAULTS -> active profile -> top-level overrides -> domain overrides."""
    root = CONFIG if base is None else base
    resolved_path = Path(config_path or CONFIG_FILE).expanduser()
    explicit_overrides = getattr(root, "_explicit_overrides", None)
    if explicit_overrides is None and (base is None or config_path is not None):
        explicit_overrides = _EXPLICIT_OVERRIDES_BY_CONFIG.get(resolved_path)
    merged = copy.deepcopy({k: v for k, v in DEFAULTS.items() if k not in PROFILE_DISALLOWED_KEYS})

    active_profile = root.get("active_profile")
    if active_profile:
        profile_layer = (root.get("profiles") or {}).get(active_profile) or {}
        merged = _merge_layer(merged, profile_layer)

    if explicit_overrides is not None:
        top_overrides = explicit_overrides
    else:
        top_overrides = {}
        for key, value in root.items():
            if key in PROFILE_DISALLOWED_KEYS:
                continue
            if value != DEFAULTS.get(key):
                if key == "herdr" and isinstance(value, dict):
                    changed = {hk: hv for hk, hv in value.items() if hv != DEFAULTS["herdr"].get(hk)}
                    if changed:
                        top_overrides[key] = changed
                else:
                    top_overrides[key] = value
    merged = _merge_layer(merged, top_overrides)

    if domain:
        domain_layer = (root.get("domains") or {}).get(domain) or {}
        merged = _merge_layer(merged, domain_layer)
    return merged


def instructions_path(domain: str | None = None, config_path: Path = CONFIG_FILE, cfg: dict | None = None) -> Path:
    """Where plain-English user instructions live for this setup/domain (relative paths resolve against config_path.parent)."""
    resolved = cfg if cfg is not None else effective_config(domain, config_path=config_path)
    base_dir = Path(os.path.abspath(os.path.expanduser(str(config_path)))).parent
    custom = resolved.get("instructions_file")
    if custom:
        candidate = Path(custom).expanduser()
        return Path(os.path.abspath(str(candidate if candidate.is_absolute() else (base_dir / candidate))))
    return base_dir / "instructions.md"


def load_instructions(domain: str | None = None, config_path: Path = CONFIG_FILE, cfg: dict | None = None) -> tuple[Path | None, str]:
    """Return (path, trimmed_text) when an instructions file exists and is non-empty, else (None, '')."""
    path = instructions_path(domain=domain, config_path=config_path, cfg=cfg)
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None, ""
    return (path, text) if text else (None, "")


def with_delegate_env(program: list[str], env: dict[str, str] | None = None) -> list[str]:
    """Prefix a delegate command with configured environment variables."""
    mapping = CONFIG["delegate_env"] if env is None else env
    pairs = [f"{key}={value}" for key, value in mapping.items()]
    return ["env", *pairs, *program] if pairs else list(program)


if os.environ.get("COORDINATOR_CONFIG_DEFER_LOAD") == "1":
    try:
        CONFIG = load_config()
    except ValueError:
        CONFIG = copy.deepcopy(DEFAULTS)
else:
    try:
        CONFIG = load_config()
    except ValueError as config_error:
        print(f"coordinator config: {config_error}", file=sys.stderr)
        sys.exit(2)
