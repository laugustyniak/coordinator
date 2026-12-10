"""Label the current Herdr terminal as a domain coordinator and name unnamed tabs."""
from __future__ import annotations

import json

import config
import fleet
from fleet import CheckError, run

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


def is_tab_explicitly_named(tab: dict) -> bool:
    """True when a Herdr tab has a user-assigned or non-generic name."""
    raw = str(tab.get("name") or "").strip()
    if "named" in tab:
        return bool(tab["named"]) and bool(raw)
    if not raw or raw.isdigit():
        return False
    return raw.lower() not in GENERIC_TAB_NAMES


def _shown_tab_name(labels: dict) -> str | None:
    """The name of the Herdr app tab that shows the terminal, from its `where` label ("space / tab"), or None."""
    where = str(labels.get("where") or "")
    return where.split(" / ", 1)[1].strip() if " / " in where else None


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
    shown_tab = _shown_tab_name(existing)
    inbox_title = label
    tab_request = {}
    if shown_tab is not None:
        if explicit_name or not is_tab_explicitly_named({"name": shown_tab}):
            tab_request = {fleet.TAB_REQUEST_LABEL: fleet.tab_request(label)}
        else:
            inbox_title = shown_tab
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
