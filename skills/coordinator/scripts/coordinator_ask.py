"""Ask running coordinators to take their restart steps."""
from __future__ import annotations

import datetime as dt
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402
import fleet  # noqa: E402
from restart_screen import READY  # noqa: E402


def ask_text(reason: str, inbox_enabled: bool = True) -> str:
    stamp = dt.datetime.now().astimezone().strftime("%m-%d %H:%M %Z")
    close_inbox = "close each inbox question the notes already answer when you have the inbox tools, " if inbox_enabled else ""
    return (
        f"From coordinator_restart.py, {stamp}: the user asked for this coordinator to restart. {reason} "
        "This session will exit and a new one will start in this terminal. Take the restart steps in your coordinator "
        f"skill's restart.md now: {close_inbox}bring your notes' Open section up to "
        "date in place, with every delegate handle and every open ask as an Ask: sentence with its options, add no "
        "new section, and commit it when Git tracks it, then stop your "
        f"fleet watcher, monitors and background tasks. Start nothing new. When that is done, reply with the single "
        f"line \"{READY}\"."
    )


def ask_coordinators(domains: list[str], running: dict[str, dict], reason: str) -> None:
    """Send each named domain's coordinator the restart steps and print who was asked.

    A coordinator whose `hc send` fails or times out is reported as not asked,
    and the rest are still asked.
    """
    for domain in domains:
        agent = running.get(domain)
        if agent is None:
            print(f"{domain}: no coordinator running")
            continue
        inbox_enabled = config.effective_config(domain)["inbox"] != "off"
        try:
            sent = subprocess.run(["hc", "send", agent["address"], ask_text(reason, inbox_enabled)], capture_output=True,
                                  text=True, timeout=fleet.SEND_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            print(f"{domain}: not asked: hc send did not finish within {fleet.SEND_TIMEOUT_SECONDS} seconds")
            continue
        print(f"{domain}: asked" if sent.returncode == 0
              else f"{domain}: not asked: {(sent.stderr or sent.stdout).strip()[:200]}")
