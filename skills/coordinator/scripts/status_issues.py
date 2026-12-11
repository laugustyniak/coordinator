"""
The open issues fleet_status.py lists because the domain's notes do not name
them: every open issue in the repos the domain owns (watch_issues.owned_repos)
that watch_issues.named_in does not find in the notes text.

One GraphQL query per repo reads the oldest MOST_READ open issues. A repo
with more open issues than that is read in part, and the failure says so.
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


def fetch_open_issues(slug: str) -> list[dict]:
    owner, name = slug.split("/", 1)
    data, failure = run_json("gh", "api", "graphql", "-f", f"query={QUERY}", "-f", f"owner={owner}", "-f", f"name={name}")
    body = (data or {}).get("data") if isinstance(data, dict) else None
    issues = ((body or {}).get("repository") or {}).get("issues")
    if not issues:
        raise CheckError(f"{slug}: {failure or 'GitHub answered with no issues'}")
    if issues["totalCount"] > len(issues["nodes"]):
        raise CheckError(f"{slug}: has {issues['totalCount']} open issues and only the oldest {len(issues['nodes'])} were read")
    return [node for node in issues["nodes"] if node]


def untracked_issues(slugs: list[str], notes_text: str, read) -> tuple[list[dict], list[str]]:
    """The open issues the notes do not name, oldest first, and one line for each repo that could not be read.

    read(slug) returns that repo's open issues, as fetch_open_issues does."""
    found, failed = [], []
    needs_link = len(slugs) > 1
    for slug in sorted(slugs):
        try:
            issues = read(slug)
        except (CheckError, OSError, KeyError, TypeError, ValueError) as error:
            failed.append(f"{type(error).__name__}: {error}" if not isinstance(error, CheckError) else str(error))
            continue
        found += [
            dict(repo=slug, number=issue["number"], title=issue["title"], url=issue.get("url"), created_at=issue["createdAt"])
            for issue in issues
            if not named_in(notes_text, slug, issue, needs_link)
        ]
    return sorted(found, key=lambda issue: (issue["created_at"], issue["repo"], issue["number"])), failed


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
            out.append(f"  and {len(issues) - MOST_SHOWN} newer: fleet_status.py --json lists them all")
    for reason in failed:
        out += ["", f"Open issues were not read, so the list may be short: {reason}"]
    return out
