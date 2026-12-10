"""
Which GitHub repo, branch and commit a Git checkout holds, and which repos
and pull requests a domain's notes name.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from notes_files import section_text

GIT_TIMEOUT_SECONDS = 60


def git(cwd: str, *args: str) -> str | None:
    try:
        proc = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.strip() if proc.returncode == 0 else None


def repo_of(cwd: str, cache: dict[str, tuple]) -> tuple[str | None, str | None, str | None, str | None]:
    """The repo's owner/name, the checked-out branch, the commit when no branch is
    checked out, and what stopped the lookup, for the Git checkout at cwd."""
    if cwd not in cache:
        slug = branch = commit = problem = None
        if not cwd or not Path(cwd).is_dir():
            problem = f"its folder is gone: {cwd or 'none recorded'}"
        elif git(cwd, "rev-parse", "--git-dir") is None:
            problem = f"not a Git checkout: {cwd}"
        else:
            remotes = (git(cwd, "remote") or "").split()
            remote = "origin" if "origin" in remotes else (remotes[0] if remotes else None)
            url = git(cwd, "remote", "get-url", remote) if remote else None
            match = re.search(r"[:/]([^/:\s]+/[^/\s]+?)(?:\.git)?$", url or "")
            slug = match.group(1) if match else None
            if not slug:
                problem = f"no remote with an owner/name URL: {cwd}"
            branch = git(cwd, "rev-parse", "--abbrev-ref", "HEAD")
            if branch in (None, "HEAD"):
                branch, commit = None, git(cwd, "rev-parse", "HEAD")
                problem = problem or f"no branch checked out at {cwd}"
        cache[cwd] = (slug, branch, commit, problem)
    return cache[cwd]


def boundary_repos(text: str, cache: dict[str, tuple]) -> set[str]:
    """Repos of the checkouts the backlog's Boundary names by their top folder."""
    slugs = set()
    for path in set(re.findall(r"(?<![\w.])(?:~|/)[\w./-]+", section_text(text, "## Boundary"))):
        folder = os.path.realpath(os.path.expanduser(path.rstrip("./")))
        is_checkout = Path(folder).is_dir() and git(folder, "rev-parse", "--show-toplevel") == folder
        slug = repo_of(folder, cache)[0] if is_checkout else None
        if slug:
            slugs.add(slug)
    return slugs


def backlog_repos(text: str, cache: dict[str, tuple]) -> set[str]:
    """Repos the backlog links a pull request in, and the checkouts its Boundary names by their top folder."""
    return set(re.findall(r"github\.com/([\w.-]+/[\w.-]+)/pull/\d+", text)) | boundary_repos(text, cache)


def names_pull_request(text: str, slug: str, number: int, needs_link: bool) -> bool:
    """A link to the pull request, or a bare #<number> when no other repo of the domain has that number open."""
    if re.search(rf"{re.escape(slug)}/pull/{number}(?!\d)", text):
        return True
    return not needs_link and bool(re.search(rf"(?<![\w/])#{number}(?!\d)", text))
