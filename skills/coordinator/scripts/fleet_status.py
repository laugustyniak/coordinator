#!/usr/bin/env python3
"""
Print where one coordinator's work stands, grouped by who acts next.

  fleet_status.py [<domain>]        default: the coordinator in this terminal
  fleet_status.py --after-compaction [<domain>]
                                    what a compaction summary may have dropped

The rows come from two sources, so work stays listed after its delegate's
session ends: the delegates `hc ls` lists, and the open pull
requests the domain's backlog or its second file names anywhere, as
#<number> or pull/<number>.

It also lists the open issues in the repos the notes' Boundary section owns (the
lines before the one that starts "Adjacent") that the notes do not name, oldest
first: the oldest 10, then a count. --json lists them all. A repo it cannot
read, or reads only the oldest 100 open issues of, gets one line saying so.

With the inbox mod installed, it also lists the questions and tasks each
inbox holds, and the open findings each delegate's inbox holds. A
delegate's findings reach the user only when you record them in your own
inbox.

fleet.py says which sessions are a domain's delegates. A delegate ended with
delegate_end.py stays listed, as ended. A delegate whose turn ended while a
background task it started still runs shows as idle, with what still runs,
though hc shows it as working.

A delegate is joined to a pull request by its worktree's branch, or by its
commit when the worktree has no branch checked out. Pull requests are those
opened from the signed-in GitHub account. The repos are those the
coordinator and its delegates work in, those the backlog links a pull
request in, and the Git checkouts that its Boundary section names by path.

Who an open pull request waits on, first match wins:

  the fleet    draft, failing checks, a merge conflict, an unresolved review
               thread, or changes requested with no commit since
  CI           checks still running
  another pull request
               its base branch is another open pull request's branch
  a reviewer   a review is required and none approves yet, or a person asked
               for changes and a commit followed
  the user     a person approved, a bot approved while people are still
               requested, or the repo requires no review

Each wait shows the time of the event that started it. Where GitHub's
answer holds no such event, the row says when the pull request opened.

--after-compaction prints, from this machine only and in under a second: whether the
domain's fleet watcher runs, each question and task waiting on the user, and
each live delegate with how long it has had its status. It reads no GitHub
data. A SessionStart hook with the matcher "compact" runs it for a
coordinator, and a terminal that is not a coordinator prints nothing. It
stays under 10,000 characters, the most Claude Code passes a hook's output
to the session whole. It exits 0 even when a check fails, so it never breaks
a session start. Run --resume afterwards for the notes and pull requests.

Without hc on PATH it reads no fleet, lists no live delegate, and says so
in one line. Ended delegates, the asks the notes hold, and pull requests still show.

Exit status: 0 printed, 2 a source could not be read. It never prints a
partial table.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402
import fleet  # noqa: E402
import inbox_state  # noqa: E402
import slot_queue  # noqa: E402
from fleet import CheckError, parse_time, repo_of  # noqa: E402
from notes_asks import notes_asks  # noqa: E402
from pr_waits import waits_on  # noqa: E402
from resume import after_compaction_text, resume_text  # noqa: E402
from status_issues import fetch_open_issues, untracked_issues  # noqa: E402
from status_prs import fetch_pull_requests  # noqa: E402
from status_table import DEFAULT_BRANCHES, render  # noqa: E402
from watch_issues import owned_repos  # noqa: E402

def collect(args: argparse.Namespace, quick: bool = False) -> dict:
    """The fleet's state. quick leaves out what needs GitHub, Git checkouts or transcripts:
    pull requests, open issues, repo lookups and last-response times."""
    now = parse_time(args.at) if args.at else dt.datetime.now(dt.timezone.utc)
    herd, not_shown = fleet.fleet_to_print(args.terminals)
    agents, backlogs = herd.agents, herd.backlogs
    if not_shown and not args.domain:
        raise CheckError(f"{not_shown} Name the domain, as in fleet_status.py <domain>.")
    domain = args.domain or herd.own_domain()
    effective = config.effective_config(domain)
    coordinator = herd.coordinator_of(domain)
    members = herd.members_of(domain)
    live_sessions = {fleet.session_of(agent) for agent in agents}
    ended = [r for r in fleet.ended_records(domain) if r["session"] not in live_sessions]

    checkout = herd.checkouts
    skip_github = (
        quick
        or effective["github"] == "off"
        or (effective["github"] == "auto" and shutil.which("gh") is None and not args.prs)
    )
    worked_in = set() if skip_github else herd.repos_worked_in(domain) | {
        slug for slug in (repo_of(record["cwd"], checkout)[0] for record in ended) if slug
    }
    slugs = set() if skip_github else worked_in | herd.repos_of(domain)

    saved_prs = dict(item.split("=", 1) for item in args.prs)
    pull_requests: dict[str, list[dict]] = {}
    for slug in sorted(slugs):
        name = slug.split("/")[-1]
        if name in saved_prs:
            pull_requests[slug] = json.loads(Path(saved_prs[name]).read_text())["prs"]
        else:
            pull_requests[slug] = fetch_pull_requests(slug, now)

    saved_issues = dict(item.split("=", 1) for item in args.issues)
    owned = [] if skip_github else sorted(owned_repos(herd.text(domain), checkout))
    unnamed_issues, issues_not_read = untracked_issues(
        owned, herd.text(domain),
        lambda slug: (json.loads(Path(saved_issues[slug.split("/")[-1]]).read_text())["issues"], None)
        if slug.split("/")[-1] in saved_issues else fetch_open_issues(slug),
    )

    inbox_enabled = bool(args.inbox_store) or effective["inbox"] != "off"
    inbox_file = inbox_state.store_to_read(args.inbox_store, inbox_enabled)
    saved_inbox = inbox_state.saved_inbox(inbox_file)

    def asks_of(agent: dict, holder: str) -> list[dict]:
        session = saved_inbox.get(fleet.session_of(agent))
        status_line = agent["inbox_status"]
        asks = [
            dict(holder=holder, kind=item["kind"], ask=item["ask"], count=1,
                 since=inbox_state.saved_at(item))
            for item in (session["ledger"]["items"] if session else [])
        ] if inbox_enabled else []
        if inbox_enabled and not session and agent["inbox_asks"]:
            asks.append(dict(holder=holder, kind="ask", ask=status_line, count=agent["inbox_asks"], since=None))
        if agent["status"] == "blocked":
            asks.insert(0, dict(holder=holder, kind="dialog", ask=(status_line if inbox_enabled else "") or "read its terminal", count=1, since=None))
        elif inbox_enabled and status_line.startswith("! "):
            asks.insert(0, dict(holder=holder, kind="stopped", ask=status_line, count=1, since=None))
        return asks

    def findings_of(agent: dict, holder: str) -> list[dict]:
        return [
            dict(holder=holder, title=finding.get("title") or "", count=finding["count"], since=inbox_state.saved_at(finding))
            for finding in inbox_state.findings_of(agent, saved_inbox.get(fleet.session_of(agent)))
        ] if inbox_enabled else []

    asks = asks_of(coordinator, "coordinator") if coordinator else []
    asks += notes_asks(domain, None if not_shown else inbox_file)
    findings: list[dict] = []
    def pull_request_at(cwd: str) -> tuple[str | None, str | None, str | None, dict | None]:
        if quick:
            return None, None, None, None
        slug, branch, commit, _ = repo_of(cwd, checkout)
        candidates = [
            pr for pr in pull_requests.get(slug, [])
            if (branch and branch not in DEFAULT_BRANCHES and pr["headRefName"] == branch)
            or (commit and pr.get("headRefOid") == commit)
        ]
        candidates.sort(key=lambda pr: (pr["state"] == "OPEN", pr["createdAt"]))
        return slug, branch, commit, candidates[-1] if candidates else None

    delegates = []
    claimed: set[tuple[str, int]] = set()

    def add_delegate(agent: dict, task: str, status: str, session_id: str, **extra) -> None:
        cwd = agent["cwd"]
        slug, branch, commit, pr = pull_request_at(cwd)
        if pr:
            claimed.add((slug, pr["number"]))
        delegates.append(dict(
            task=task, name=agent.get("name"), address=agent["address"], session=session_id[:8], status=status,
            last_response=None if status == "working" or quick else fleet.last_response(session_id, now),
            status_since=agent.get("status_since"),
            cwd=cwd, repo=slug, branch=branch, commit=commit, pr=pr,
            problem=None if quick else repo_of(cwd, checkout)[3], **extra,
        ))

    for member in members:
        agent, task = member["agent"], member["task"]
        still_running = agent.get("still_running") or ""
        add_delegate(
            agent, task, "idle" if still_running else agent["status"] or "unknown", fleet.session_of(agent),
            placed_by="its fleet.domain label" if member["by_label"] else "notes name its session",
            in_backlog=member["by_backlog"], still_running=still_running,
        )
        asks += asks_of(agent, f"[{task}]")
        findings += findings_of(agent, f"[{task}]")
    for record in ended:
        stand_in = dict(name=record["name"], address=None, cwd=record["cwd"], session=record["session"], status=None,
                        inbox_asks=0, inbox_status="")
        add_delegate(stand_in, record["task"], "ended", record["session"], placed_by="ended record",
                     in_backlog=True, ended_at=parse_time(record["ended_at"]))
        asks += asks_of(stand_in, f"[{record['task']}], ended")
        findings += findings_of(stand_in, f"[{record['task']}], ended")

    member_addresses = {member["agent"]["address"] for member in members}
    held_elsewhere: dict[tuple[str, int], str] = {}
    for agent in agents:
        label = agent["tab_label"]
        if agent["address"] in member_addresses or not fleet.label_parts(label) or herd.coordinated_domain(agent):
            continue
        slug, _, _, pr = pull_request_at(agent["cwd"])
        if pr:
            held_elsewhere[(slug, pr["number"])] = label

    backlog_only, unnamed = [], []
    every_backlog = {name: herd.text(name) for name in backlogs}
    open_numbers = [pr["number"] for prs in pull_requests.values() for pr in prs if pr["state"] == "OPEN"]
    for slug, prs in pull_requests.items():
        for pr in prs:
            if pr["state"] != "OPEN":
                continue
            needs_link = open_numbers.count(pr["number"]) > 1
            named_by = [
                name for name, text in every_backlog.items()
                if fleet.names_pull_request(text, slug, pr["number"], needs_link)
            ]
            if (slug, pr["number"]) in claimed:
                continue
            if domain in named_by:
                backlog_only.append(dict(repo=slug, pr=pr, held_by=held_elsewhere.get((slug, pr["number"])),
                                         also_named_by=[name for name in named_by if name != domain]))
            elif not named_by and slug in worked_in:
                unnamed.append(dict(repo=slug, pr=pr))

    open_branches = {
        slug: {pr["headRefName"]: pr["number"] for pr in prs if pr["state"] == "OPEN"}
        for slug, prs in pull_requests.items()
    }
    slots = None if quick or not_shown else slot_queue.status_line(herd, domain)
    return dict(now=now, domain=domain, coordinator=coordinator, delegates=delegates, asks=asks, findings=findings, slots=slots,
                backlog_only=backlog_only, unnamed=unnamed, untracked_issues=unnamed_issues,
                untracked_issues_failed=issues_not_read, repos=sorted(pull_requests), open_branches=open_branches,
                not_shown=not_shown)


def as_json(state: dict) -> str:
    def slim(pr: dict | None, repo: str | None) -> dict | None:
        if not pr:
            return None
        waits = waits_on(pr, state["open_branches"][repo]) if pr["state"] == "OPEN" else None
        return dict(number=pr["number"], state=pr["state"], branch=pr["headRefName"],
                    waits_on=waits[0] if waits else None, wait_state=waits[1] if waits else None,
                    wait_event=waits[2] if waits else None, wait_since=waits[3] if waits else None)

    return json.dumps(dict(
        at=state["now"], domain=state["domain"], repos=state["repos"], fleet_not_shown=state["not_shown"] or None,
        delegates=[dict({k: v for k, v in d.items() if k != "status_since"}, pr=slim(d["pr"], d["repo"]))
                   for d in state["delegates"]],
        asks=state["asks"],
        findings=state["findings"],
        backlog_only=[dict(item, pr=slim(item["pr"], item["repo"])) for item in state["backlog_only"]],
        unnamed=[dict(repo=item["repo"], number=item["pr"]["number"]) for item in state["unnamed"]],
        untracked_issues=state["untracked_issues"],
        untracked_issues_failed=state["untracked_issues_failed"],
    ), indent=1, default=str)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("domain", nargs="?", help="such as web-app; default: the coordinator in this terminal")
    parser.add_argument("--json", action="store_true", help="print the rows as JSON")
    parser.add_argument("--terminals", metavar="FILE", help="read a saved JSON list of `hc get` output")
    parser.add_argument("--prs", metavar="REPO=FILE", action="append", default=[],
                        help='read saved pull requests for the repo of that name: {"prs": [...]}')
    parser.add_argument("--issues", metavar="REPO=FILE", action="append", default=[],
                        help='read saved open issues for the repo of that name: {"issues": [{number, title, url, createdAt}]}')
    parser.add_argument("--inbox-store", metavar="FILE", help="read a saved copy of the inbox mod's state")
    parser.add_argument("--resume", action="store_true",
                        help="first print the notes a coordinator reads after compaction or a restart")
    parser.add_argument("--after-compaction", action="store_true",
                        help="print the watcher, the asks waiting on the user and the live delegates, "
                        "from this machine only; prints nothing outside a coordinator; exits 0 when a check fails")
    parser.add_argument("--at", metavar="TIME", help="ISO time to measure ages from; default: now")
    args = parser.parse_args()

    if args.after_compaction and not (args.resume or args.json):
        block = after_compaction_text(args, lambda: collect(args, quick=True))
        if block:
            print(block)
        return 0

    try:
        if args.resume and args.json:
            raise CheckError("--resume prints text; run it without --json")
        if args.after_compaction:
            raise CheckError("--after-compaction prints text and takes neither --resume nor --json")
        state = collect(args)
        output = resume_text(state["domain"], render(state)) if args.resume else as_json(state) if args.json else render(state)
    except (CheckError, OSError, KeyError, TypeError, ValueError, IndexError) as error:
        print(f"fleet_status: could not check: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
