"""Label the current Herdr terminal as a domain coordinator and name unnamed tabs."""
from __future__ import annotations

import json
import subprocess

import config
import fleet
from fleet import CheckError, COMMAND_TIMEOUT_SECONDS, run

GENERIC_TAB_NAMES = frozenset({
    "zsh",
    "bash",
    "sh",
    "fish",
    "nu",
    "claude",
    "claude code",
    "claude-code",
    "codex",
    "omp",
})


def coordinator_name(domain: str) -> str:
    """The tab and session name for a domain's coordinator: web-app becomes Web App."""
    return " ".join(word.capitalize() for word in domain.split("-") if word)


def coordinator_labels(
    domain: str,
    title: str,
    *,
    pin: bool = False,
    parent: str | None = None,
) -> dict[str, str]:
    """Build standard coordinator labels for Herdr (`inbox.title`, role, domain, optional pin/parent)."""
    labels = {"fleet.role": "coordinator", "fleet.domain": domain, "inbox.title": title}
    if pin and not parent:
        labels["herdr.pinned"] = "1"
    if parent:
        labels["fleet.parent"] = parent
    return labels


def is_tab_explicitly_named(tab: dict, terminal_app: str | None = None) -> bool:
    """True when a Herdr tab has a user-assigned or non-generic name."""
    raw = str(tab.get("name") or "").strip()
    if "named" in tab:
        return bool(tab["named"]) and bool(raw)
    if not raw or raw.isdigit():
        return False
    generic = set(GENERIC_TAB_NAMES)
    if terminal_app and terminal_app.strip():
        generic.add(terminal_app.strip().lower())
    return raw.lower() not in generic


def _tab_for_terminal(address: str) -> tuple[dict, str | None] | None:
    """Return `(tab_dict, terminal_app)` for `address` from `herdr-app ls`, or None."""
    try:
        listed = subprocess.run(
            ["herdr-app", "ls"],
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if listed.returncode != 0:
        return None
    try:
        shown = json.loads(listed.stdout)
    except ValueError:
        return None
    for space in shown.get("spaces") or []:
        for tab in space.get("tabs") or []:
            for term in tab.get("terminals") or []:
                if term.get("terminal") == address:
                    return tab, term.get("app")
    return None


def _terminal_labels(address: str) -> dict:
    """Read current labels on `address`, returning `{}` if unavailable."""
    try:
        info = json.loads(run(["hc", "get", address, "--json"]))
        return info.get("labels") or {}
    except (CheckError, ValueError):
        return {}


def claim_terminal(
    domain: str,
    address: str | None,
    *,
    label: str,
    explicit_name: bool = False,
    pin: bool | None = None,
) -> int:
    """Claim `address` as `domain`'s coordinator and keep or assign a clear name.

    `pin` None follows the `herdr.pin_coordinator` setting.
    """
    if not address:
        print("not inside a Herdr terminal; skipped terminal labels")
        return 0
    if pin is None:
        pin = config.effective_config(domain)["herdr"]["pin_coordinator"]
    existing = _terminal_labels(address)
    located = _tab_for_terminal(address)
    inbox_title = label
    if located is not None:
        tab, terminal_app = located
        if explicit_name or not is_tab_explicitly_named(tab, terminal_app):
            fleet.name_tab(tab["id"], label)
        else:
            inbox_title = str(tab.get("name") or "").strip() or label
    labels = coordinator_labels(
        domain,
        inbox_title,
        pin=pin,
        parent=existing.get("fleet.parent") or None,
    )
    if existing.get("fleet.parent"):
        labels.pop("fleet.parent", None)
    run(["hc", "label", address, *(f"{k}={v}" for k, v in labels.items())])
    print(f"{domain} coordinator: claimed {address} (title: {inbox_title})")
    return 0
