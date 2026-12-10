"""Open the inbox mod's panel beside a coordinator's terminal."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402
import fleet  # noqa: E402
import inbox_state  # noqa: E402
from fleet import CheckError, run  # noqa: E402

PANEL_LABEL = "inbox.panel"
NO_SUCH_PANE = "no such pane"


def panel_is_gone(pane: str) -> bool:
    """True when the app answers that the pane no longer exists.

    The app has no read-only pane lookup, so this focuses the pane, as the
    inbox's own opener does, which moves the user's focus to it. Any other
    failure leaves the panel as it is.
    """
    try:
        focus = subprocess.run(["herdr-app", "do", "pane.focus", json.dumps(dict(pane=pane))],
                               capture_output=True, text=True, timeout=fleet.COMMAND_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CheckError(f"herdr-app do pane.focus: {error}")
    if focus.returncode == 0:
        return False
    try:
        return json.loads(focus.stdout).get("error") == NO_SUCH_PANE
    except (ValueError, AttributeError):
        return False


def open_inbox_panel(address: str, *, split_inbox: bool | None = None, inbox_mode: str | None = None) -> None:
    """Open the inbox mod's pane to the right of the terminal, unless disabled, already open, or inbox is absent.

    The inbox finds an open panel by the terminal's inbox.panel label, which
    holds the panel's pane id. A label that names a pane the app no longer
    has is removed, and the panel is opened again.
    """
    try:
        enabled = config.CONFIG["herdr"]["split_inbox"] if split_inbox is None else split_inbox
        mode = config.CONFIG["inbox"] if inbox_mode is None else inbox_mode
        if not enabled or mode == "off":
            return
        if inbox_state.inbox_store() is None:
            return
        terminal = fleet.terminal_or_none(address) or {}
        labelled = (terminal.get("labels") or {}).get(PANEL_LABEL)
        if labelled:
            if not panel_is_gone(labelled):
                return
            run(["hc", "label", address, f"{PANEL_LABEL}="])
        shown = json.loads(run(["herdr-app", "ls"]))
        pane = next((shown_terminal["pane"] for space in shown["spaces"] for tab in space["tabs"]
                     for shown_terminal in tab["terminals"] if shown_terminal["terminal"] == address), None)
        if pane is None:
            raise CheckError(f"the app shows no pane for terminal {address}")
        panel = json.loads(run(["herdr-app", "do", "pane.split", json.dumps(dict(direction="right", pane=pane, mod="inbox"))]))
        run(["hc", "label", address, f"{PANEL_LABEL}={panel['pane']}"])
    except (CheckError, KeyError, ValueError) as error:
        print(f"The inbox panel was not opened beside terminal {address}: {error}. Typing /inbox in the session opens it.")
