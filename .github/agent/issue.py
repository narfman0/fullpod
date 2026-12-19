#!/usr/bin/env python3
"""The issue an agent is handed: `issue.py <n>` prints #n as markdown, with
only what someone inside the repository wrote.

Anyone with a GitHub account can open an issue here and comment on any open
one, and what this prints is the fixer's task and the reviewer's evidence. So
a comment is kept only when its author is the owner, a member or a
collaborator, or the workflow's own bot (the run's comments: landed, or not
and why); the rest are left out and counted. An issue opened by anyone else
is refused outright (exit 3): its author can edit the body at any time, so
the `agent` label on it vouches for nothing that lasts.

Read over REST (`gh api`), which reports each author's association with the
repository. Needs GH_TOKEN and GH_REPO, as the step that runs it has.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

INSIDE = {"OWNER", "MEMBER", "COLLABORATOR"}
WORKFLOW_BOT = "github-actions[bot]"
OUTSIDE = 3


def trusted(item: dict) -> bool:
    """Whether an issue or a comment (as REST returns it) was written from
    inside the repository. A `[bot]` login cannot be registered by a person."""
    user = item.get("user") or {}
    return item.get("author_association") in INSIDE or (user.get("type") == "Bot" and user.get("login") == WORKFLOW_BOT)


def render(issue: dict, comments: list[dict]) -> tuple[str, int]:
    """The markdown, and how many comments were left out."""
    kept = [c for c in comments if trusted(c)]
    labels = ", ".join(label["name"] for label in issue.get("labels", []))
    lines = [f"#{issue['number']} {issue['title']}", f"labels: {labels}", "", issue.get("body") or "", "", "## Comments"]
    for c in kept:
        lines += ["", f"### {c['user']['login']}, {c['created_at']}", "", c.get("body") or ""]
    return "\n".join(lines) + "\n", len(comments) - len(kept)


def _api(*args: str) -> str:
    return subprocess.run(["gh", "api", *args], capture_output=True, text=True, check=True).stdout


def main() -> int:
    n, repo = sys.argv[1], os.environ["GH_REPO"]
    issue = json.loads(_api(f"repos/{repo}/issues/{n}"))
    if not trusted(issue):
        print(f"#{n} was opened by {(issue.get('user') or {}).get('login')}, who is outside the repository", file=sys.stderr)
        return OUTSIDE
    pages = _api("--paginate", f"repos/{repo}/issues/{n}/comments?per_page=100", "--jq", ".[] | @json")
    text, dropped = render(issue, [json.loads(line) for line in pages.splitlines() if line.strip()])
    sys.stdout.write(text)
    if dropped:
        print(f"::notice::#{n}: left out {dropped} comment(s) by accounts outside the repository", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
