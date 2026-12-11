"""
The open issues fleet_status.py lists because the domain's notes do not name
them: every open issue in the repos the domain owns (watch_issues.owned_repos)
that watch_issues.named_in does not find in the notes text.

One GraphQL query per repo reads the oldest MOST_READ open issues. A repo
with more open issues than that is read in part: its oldest MOST_READ issues are
checked and a note says the rest were not.
"""

from __future__ import annotations

import datetime as dt

from fleet import CheckError, age, parse_time
from watch_issues import named_in
from watch_prs import run_json

MOST_READ = 100
MOST_SHOWN = 10
QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    issues(first: %d, states: OPEN, orderBy: {field: CREATED_AT, direction: ASC}) {
      totalCount
      nodes { number title url createdAt }
    }
  }
}
""" % MOST_READ


def fetch_open_issues(slug: str) -> tuple[list[dict], str | None]:
    """The repo's oldest open issues, and a note when there are more than were read."""
    owner, name = slug.split("/", 1)
    data, failure = run_json("gh", "api", "graphql", "-f", f"query={QUERY}", "-f", f"owner={owner}", "-f", f"name={name}")
    if isinstance(data, dict) and data.get("errors"):
        raise CheckError(f"GitHub answered with errors: {str(data['errors'])[:200]}")
    body = (data or {}).get("data") if isinstance(data, dict) else None
    issues = ((body or {}).get("repository") or {}).get("issues")
    if not issues:
        raise CheckError(failure or "GitHub answered with no issues")
    nodes = [node for node in issues["nodes"] if node]
    if len(nodes) < min(issues["totalCount"], MOST_READ):
        raise CheckError(f"GitHub counts {issues['totalCount']} open issues but listed {len(nodes)}")
    note = f"{issues['totalCount']} open issues, so only the oldest {len(nodes)} were checked" if issues["totalCount"] > len(nodes) else None
    return nodes, note


def untracked_issues(slugs: list[str], notes_text: str, read) -> tuple[list[dict], list[str]]:
    """The open issues the notes do not name, oldest first, and one line for each repo that was not read, or read in part.

    read(slug) returns that repo's open issues and a note when it read only some, as fetch_open_issues does."""
    found, notes = [], []
    needs_link = len(slugs) > 1
    for slug in sorted(slugs):
        try:
            issues, note = read(slug)
            found += [
                dict(repo=slug, number=issue["number"], title=" ".join(str(issue["title"]).split()), url=issue.get("url"),
                     created_at=issue["createdAt"], created=parse_time(issue["createdAt"]))
                for issue in issues
                if not named_in(notes_text, slug, issue, needs_link)
            ]
        except (CheckError, OSError, KeyError, TypeError, ValueError, AttributeError) as error:
            reason = str(error) if isinstance(error, CheckError) else f"{type(error).__name__}: {error}"
            notes.append(f"{slug}: {reason}")
            continue
        if note:
            notes.append(f"{slug}: {note}")
    found.sort(key=lambda issue: (issue["created"], issue["repo"], issue["number"]))
    for issue in found:
        del issue["created"]
    return found, notes


def lines(state: dict, now: dt.datetime) -> list[str]:
    """The report's lines: the oldest MOST_SHOWN untracked issues and a count of the rest, or why a read failed."""
    issues, failed = state["untracked_issues"], state["untracked_issues_failed"]
    out = []
    if issues:
        out += ["", f"Open issues that no notes name ({len(issues)})"]
        for issue in issues[:MOST_SHOWN]:
            link = f"[{issue['repo']}#{issue['number']}]({issue['url']})" if issue["url"] else f"{issue['repo']}#{issue['number']}"
            out.append(f"  {age(parse_time(issue['created_at']), now):>4}  {link}  {issue['title'][:70]}")
        if len(issues) > MOST_SHOWN:
            out.append(f"  and {len(issues) - MOST_SHOWN} newer: fleet_status.py {state['domain']} --json lists them all")
    for reason in failed:
        out += ["", f"Open issues not fully read, so the list may be short: {reason}"]
    return out
