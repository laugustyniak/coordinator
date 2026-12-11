"""
The table fleet_status.py prints for a domain: its open pull requests and the
questions and tasks for the user, grouped by who acts next, then the
delegates with no open pull request and what the notes do not name.
"""

from __future__ import annotations

import datetime as dt

import inbox_state
import status_issues
from fleet import age, parse_time
from pr_waits import waits_on

DEFAULT_BRANCHES = ("main", "master")


def delegate_note(delegate: dict, now: dt.datetime) -> str:
    if delegate["status"] == "ended":
        return f"[{delegate['task']}] ended {age(delegate['ended_at'], now)} ago"
    if delegate["status"] == "working":
        return f"[{delegate['task']}] working"
    still_running = f", {delegate['still_running']}" if delegate.get("still_running") else ""
    return f"[{delegate['task']}] {delegate['status']}, quiet {age(delegate['last_response'], now)}{still_running}"


def render(state: dict) -> str:
    now = state["now"]
    delegates = state["delegates"]
    by_number: dict[tuple[str, int], tuple[dict, list[str]]] = {}
    open_branches = state["open_branches"]
    for delegate in delegates:
        if delegate["pr"] and delegate["pr"]["state"] == "OPEN":
            key = (delegate["repo"], delegate["pr"]["number"])
            by_number.setdefault(key, (delegate["pr"], []))[1].append(delegate_note(delegate, now))
    for item in state["backlog_only"]:
        holder = (f"held by another domain's delegate: {item['held_by']}" if item["held_by"]
                  else "the fleet is not shown" if state["not_shown"] else "no live delegate")
        if item["also_named_by"] and not item["held_by"]:
            holder += f", also in the {' and '.join(item['also_named_by'])} notes"
        by_number[(item["repo"], item["pr"]["number"])] = (item["pr"], [holder])
    rows = [(repo, pr, holders) for (repo, _), (pr, holders) in by_number.items()]
    without_pr = [d for d in delegates if not (d["pr"] and d["pr"]["state"] == "OPEN")]

    groups: dict[str, list[str]] = {"the user": [], "a reviewer": [], "the fleet": [], "CI": [], "another pull request": []}
    asks = state["asks"]
    start_of_time = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    waiting_prs = [
        (ask["since"] or start_of_time, "the user",
         f"{inbox_state.waited(ask, now):>4}  {ask['kind']:<8}  {ask['holder']}  {ask['ask']}")
        for ask in asks
    ]
    for repo, pr, holders in rows:
        who, what, event, since = waits_on(pr, open_branches[repo])
        link = f"[#{pr['number']}]({pr['url']})" if pr.get("url") else f"#{pr['number']}"
        waiting_prs.append((since or now, who, f"{age(since, now):>4}  {link} {what}, {event} {age(since, now)} ago  ·  {'; '.join(holders)}  ·  {pr['title'][:70]}"))
    for _, who, line in sorted(waiting_prs, key=lambda row: row[0]):
        groups[who].append(line)

    counts = {}
    for delegate in delegates:
        counts[delegate["status"]] = counts.get(delegate["status"], 0) + 1
    count_text = ", ".join(f"{n} {status}" for status, n in sorted(counts.items(), key=lambda kv: -kv[1])) or "none"
    local = now.astimezone()
    def counted(n: int, one: str, many: str) -> str:
        return f"{n} {one if n == 1 else many}"

    out = [
        f"{state['domain']} status, {local:%m-%d %H:%M} {local.tzname()}",
        f"{counted(len(delegates), 'delegate', 'delegates')} ({count_text}). "
        f"{counted(len(rows), 'open pull request', 'open pull requests')}. "
        f"{counted(sum(a['count'] for a in asks), 'question or task waits', 'questions and tasks wait')} on the user."
        + (f" {counted(sum(f['count'] for f in state['findings']), 'finding sits', 'findings sit')} in delegates' inboxes."
           if state["findings"] else ""),
    ]
    if state["slots"]:
        out.insert(1, state["slots"])
    if state["not_shown"]:
        out.append(state["not_shown"])
    elif not state["coordinator"]:
        out.append(f"No terminal is labelled as the coordinator for {state['domain']}.")

    headings = (("the user", "Waits on the user"), ("a reviewer", "Waits on a reviewer"),
                ("the fleet", "Waits on the fleet"), ("CI", "Waits on CI"),
                ("another pull request", "Waits on another pull request"))
    for key, heading in headings:
        if groups[key]:
            out += ["", f"{heading} ({len(groups[key])})"] + [f"  {line}" for line in groups[key]]

    if state["findings"]:
        out += ["", f"Findings in delegates' inboxes ({sum(f['count'] for f in state['findings'])})"]
        for finding in sorted(state["findings"], key=lambda f: f["since"] or start_of_time):
            out.append(f"  {age(finding['since'], now):>4}  {finding['holder']}  {finding['title']}")

    if without_pr:
        out += ["", f"Delegates with no open pull request ({len(without_pr)})"]
        for delegate in sorted(without_pr, key=lambda d: d["last_response"] or now):
            pr = delegate["pr"]
            if pr:
                ended = parse_time(pr["mergedAt"] or pr["closedAt"])
                note = f"#{pr['number']} {'merged' if pr['mergedAt'] else 'closed'} {age(ended, now)} ago"
            elif delegate["problem"]:
                note = delegate["problem"]
            elif delegate["branch"] in DEFAULT_BRANCHES:
                note = f"on {delegate['branch']}, no pull request"
            else:
                note = f"no pull request for {delegate['branch']}"
            out.append(f"  {delegate_note(delegate, now)}  ·  {note}")

    missing = [d for d in delegates if not d["in_backlog"]]
    if missing:
        out += ["", f"Delegates the notes' Open section does not name ({len(missing)}): "
                + ", ".join(f"[{d['task']}] {d['session']}" for d in missing)]
    if state["unnamed"]:
        by_repo: dict[str, list[int]] = {}
        for item in state["unnamed"]:
            by_repo.setdefault(item["repo"], []).append(item["pr"]["number"])
        for repo, numbers in by_repo.items():
            out += ["", f"Open pull requests in {repo} that no notes name ({len(numbers)}): "
                    + " ".join(f"#{n}" for n in sorted(numbers))]
    out += status_issues.lines(state, now)
    return "\n".join(out)
