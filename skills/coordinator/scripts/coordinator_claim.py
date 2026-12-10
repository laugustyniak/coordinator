"""Label the current Herdr terminal as a domain coordinator and name unnamed tabs."""
from __future__ import annotations

import json

import config
import fleet
from fleet import CheckError, run

TAB_NAMED_LABEL = "coordinator.tab-named"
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


def _shown_tab_name(labels: dict) -> str | None:
    """The name of the Herdr app tab that shows the terminal, from its `where` label ("space / tab"), or None."""
    where = str(labels.get("where") or "")
    return where.split(" / ", 1)[1].strip() if " / " in where else None


def _pending_tab_name(labels: dict) -> str | None:
    """The name an unanswered coordinator.tab-request on the terminal asks for, or None."""
    request_id, colon, name = str(labels.get(fleet.TAB_REQUEST_LABEL) or "").partition(":")
    answered = labels.get(TAB_NAMED_LABEL) == request_id
    return name if colon and request_id and name and not answered else None


def _terminal(address: str) -> dict:
    """The terminal as `hc get` prints it, or `{}` if unavailable."""
    try:
        return json.loads(run(["hc", "get", address, "--json"]))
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
    terminal = _terminal(address)
    existing = terminal.get("labels") or {}
    shown_tab = _shown_tab_name(existing)
    pending = _pending_tab_name(existing)
    new_request = fleet.tab_request(label)
    named = shown_tab is not None and is_tab_explicitly_named({"name": shown_tab}, (terminal.get("status") or {}).get("app"))
    inbox_title = label
    tab_request = {}
    if explicit_name or (shown_tab is not None and not named and pending is None):
        tab_request = {fleet.TAB_REQUEST_LABEL: new_request} if new_request else {}
    elif named:
        inbox_title = shown_tab
        if pending is not None:
            tab_request = {fleet.TAB_REQUEST_LABEL: ""}
    elif pending is not None:
        inbox_title = pending
    labels = coordinator_labels(
        domain,
        inbox_title,
        pin=pin,
        parent=existing.get("fleet.parent") or None,
    )
    if existing.get("fleet.parent"):
        labels.pop("fleet.parent", None)
    labels.update(tab_request)
    run(["hc", "label", address, *(f"{k}={v}" for k, v in labels.items())])
    print(f"{domain} coordinator: claimed {address} (title: {inbox_title})")
    return 0
