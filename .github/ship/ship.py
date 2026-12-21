#!/usr/bin/env python3
"""The ship workflow's logic (ship.yml; docs/multi-agent.md "Shipping").

Stdlib only, run from the repo root of a checkout no agent has run in
(ship.yml's `look` and `finish` jobs; the reviewer has a job of its own).
Talks to GitHub through `gh` (GH_TOKEN) and to the box through
`fullpod_server.client` (FULLPOD_TOKEN, the owner's), never curl.

    ship.py look      what is waiting, whether it can be assessed now, and
                      every thing that needs the owner (.ship/items.json)
    ship.py context   what the risk reviewer reads (.ship/*)
    ship.py promote   the approved promotion: reports done, the changelog,
                      main and deploy/dev, the deploy, reports close
    ship.py hold      record the reviewer's hold as an item
    ship.py notify    one email when there is a new item; save the state

State (which items were mailed, which main was held) is one JSON file on
the orphan branch `ops/state`, force-pushed each run.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

BOX = "https://fullpod-dev.fly.dev"
FORK = "narfman0/mage"
SHIP = Path(".ship")
STATE_BRANCH = "ops/state"
REPORT_ID = re.compile(r"^[0-9a-f]{10}$")
# Workflows whose run, live or queued, means main may still move or the box
# is mid-deploy: assess later.
BUSY_WORKFLOWS = ("agent.yml", "deploy-dev.yml", "engine-pin.yml")


def sh(*args: str, check: bool = True, input: str | None = None, env: dict | None = None) -> str:
    p = subprocess.run(args, capture_output=True, text=True, input=input, env={**os.environ, **(env or {})})
    if check and p.returncode != 0:
        shown = " ".join(re.sub(r"x-access-token:[^@]+@", "x-access-token:***@", a) for a in args[:4])
        raise SystemExit(f"{shown}…: exit {p.returncode}: {re.sub(r'x-access-token:[^@]+@', 'x-access-token:***@', p.stderr.strip()[:500])}")
    return p.stdout.strip()


def origin() -> str:
    """The repository with the run's token: the checkout keeps no credential
    (persist-credentials: false), so every fetch and push goes through this
    URL."""
    return f"https://x-access-token:{os.environ['GH_TOKEN']}@github.com/{os.environ['GITHUB_REPOSITORY']}.git"


def fetch(*branches: str, check: bool = True) -> None:
    sh("git", "fetch", "-q", origin(), *(f"+refs/heads/{b}:refs/remotes/origin/{b}" for b in branches), check=check)


def gh_json(*args: str) -> Any:
    out = sh("gh", *args)
    return json.loads(out) if out else []


def client(*args: str, check: bool = True) -> str:
    return sh("uv", "run", "--project", "server", "--no-sync", "python", "-m", "fullpod_server.client", "--base", BOX, *args, check=check)


def output(**kv: object) -> None:
    with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as f:
        for k, v in kv.items():
            f.write(f"{k}={v}\n")


def summary(line: str) -> None:
    print(line)
    with open(os.environ.get("GITHUB_STEP_SUMMARY", os.devnull), "a") as f:
        f.write(line + "\n")


def now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_url(run_id: object) -> str:
    return f"https://github.com/{os.environ.get('GITHUB_REPOSITORY', 'narfman0/fullpod')}/actions/runs/{run_id}"


# ---- state ----


def load_state() -> dict:
    fetch(STATE_BRANCH, check=False)
    raw = sh("git", "show", f"origin/{STATE_BRANCH}:state.json", check=False)
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return {}


def save_state(state: dict) -> None:
    with tempfile.TemporaryDirectory() as d:
        Path(d, "state.json").write_text(json.dumps(state, indent=1, sort_keys=True) + "\n")
        sh("git", "-C", d, "init", "-q")
        sh("git", "-C", d, "add", "state.json")
        sh("git", "-C", d, "commit", "-q", "-m", f"ship state {now()}")
        sh("git", "-C", d, "push", "-q", "-f", origin(), f"HEAD:refs/heads/{STATE_BRANCH}")


def load_items() -> list[dict]:
    p = SHIP / "items.json"
    return json.loads(p.read_text()) if p.exists() else []


def add_item(key: str, title: str, detail: str, todo: str) -> None:
    items = [i for i in load_items() if i["key"] != key]
    items.append({"key": key, "title": title, "detail": detail, "todo": todo})
    (SHIP / "items.json").write_text(json.dumps(items, indent=1))


# ---- look ----


def ci_on(sha: str) -> str:
    """ok, wait, or failed. A first failure is re-run once (the suite has
    known races); a failure on the second attempt is the owner's."""
    runs = gh_json("run", "list", "--workflow", "ci.yml", "--commit", sha, "--json", "databaseId,status,conclusion,attempt")
    if not runs:
        sh("gh", "workflow", "run", "ci.yml", "--ref", "main")
        return "wait"
    run = max(runs, key=lambda r: r["databaseId"])
    if run["status"] != "completed":
        return "wait"
    if run["conclusion"] == "success":
        return "ok"
    if run["attempt"] < 2:
        sh("gh", "run", "rerun", str(run["databaseId"]), "--failed", check=False)
        return "wait"
    return f"failed:{run['databaseId']}"


def close_when_live(state: dict) -> None:
    """Close the reports a promotion recorded `done` but whose deploy failed,
    once the box runs that deploy/dev (a re-run deploy, by hand or later).
    A newer deploy/dev carries the fix too, so the box's build only has to
    contain the promoted head."""
    pending = state.get("close_when_live")
    if not pending:
        return
    try:
        live = json.loads(client("status", "--json", check=False) or "{}").get("sha") or ""
    except ValueError:
        return
    if not live or subprocess.run(["git", "merge-base", "--is-ancestor", pending["dev"], live], capture_output=True).returncode != 0:
        return
    for rid in pending["reports"]:
        print(client("reports", "close", rid, check=False))
    summary(f"The box now runs {live[:12]}: closed {len(pending['reports'])} report(s) its failed deploy left open.")
    state.pop("close_when_live")
    save_state(state)


def shown_title(d: dict) -> str:
    """An issue's title as the owner's mail and the reviewer see it: an
    outsider can edit the title of their issue at any time, even after it is
    closed, so only a title written from inside the repository is shown."""
    return d["title"] if trusted(d) else "(title left out: the issue was opened from outside the repository)"


def needs_owner_item(issue: dict) -> tuple[str, str, str, str]:
    """The owner's item for an open `needs-owner` issue (as REST returns it)."""
    n = issue["number"]
    return (
        f"needs-owner:{n}",
        f"#{n} needs you: the agents could not land it",
        f"{shown_title(issue)}\n{issue['html_url']}",
        "Read the run's comment on the issue; fix it by hand, or remove `needs-owner` to let the agents try again.",
    )


def look() -> None:
    SHIP.mkdir(exist_ok=True)
    (SHIP / "items.json").write_text("[]")
    state = load_state()
    since = state.get("since") or now()
    # A failed run is news for a day and a half, then it drops off the list.
    recent = max(since, (dt.datetime.now(dt.UTC) - dt.timedelta(hours=36)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    fetch("main", "deploy/dev")
    main = sh("git", "rev-parse", "origin/main")
    dev = sh("git", "rev-parse", "origin/deploy/dev")
    waiting = int(sh("git", "rev-list", "--count", f"{dev}..{main}"))
    close_when_live(state)

    # Things that need the owner, whatever else happens this run. Over REST,
    # which says who opened each issue: agent.yml labels an outsider's issue
    # `needs-owner`, and its author can retitle it at any time.
    repo = os.environ["GITHUB_REPOSITORY"]
    for line in sh("gh", "api", "--paginate", f"repos/{repo}/issues?state=open&labels=needs-owner&per_page=100", "--jq", ".[] | @json").splitlines():
        issue = json.loads(line) if line.strip() else {}
        if issue and "pull_request" not in issue:
            add_item(*needs_owner_item(issue))
    # A pull request from someone else's fork can carry any branch name and
    # title; only the workflows' own branches, in the repository itself, are
    # the owner's news.
    for pr in gh_json("pr", "list", "--state", "open", "--json", "number,title,headRefName,url,isCrossRepository"):
        if pr["headRefName"].startswith("engine-pin/") and not pr["isCrossRepository"]:
            add_item(
                f"pin-pr:{pr['number']}",
                f"An engine pin is waiting on you (PR #{pr['number']})",
                f"{pr['title']}\n{pr['url']}",
                "Its harness or goldens failed; the PR's verdict comment says why.",
            )
    for pr in gh_json("pr", "list", "-R", FORK, "--state", "open", "--json", "number,title,headRefName,url,isCrossRepository"):
        if pr["headRefName"].startswith("refresh/xmage_") and not pr["isCrossRepository"]:
            add_item(
                f"refresh-pr:{pr['number']}",
                "An XMage release needs you: its rebase had conflicts",
                f"{pr['title']}\n{pr['url']}",
                "The PR says how to land the resolved branch (docs/engine-refresh.md).",
            )
    deploys = gh_json("run", "list", "--workflow", "deploy-dev.yml", "--limit", "1", "--json", "databaseId,conclusion,headSha,status")
    if deploys and deploys[0]["status"] == "completed" and deploys[0]["conclusion"] == "failure" and deploys[0]["headSha"] == dev:
        add_item(
            f"deploy:{deploys[0]['databaseId']}",
            "The last deploy to fullpod-dev failed",
            run_url(deploys[0]["databaseId"]),
            "Read the failing step; the box still runs what it ran before.",
        )
    for run in gh_json("run", "list", "--workflow", "agent.yml", "--status", "failure", "--limit", "20", "--json", "databaseId,createdAt"):
        # The agent workflow fails only when it could not do its job (a
        # token, a model, the action); a fix it could not land is an issue
        # with `needs-owner`, above, not a failed run.
        if run["createdAt"] >= recent:
            add_item(
                f"agent-run:{run['databaseId']}",
                "The agent workflow could not run",
                run_url(run["databaseId"]),
                "Usually the subscription token (CLAUDE_CODE_OAUTH_TOKEN) has expired or the model was renamed.",
            )
    ci = ci_on(main) if waiting else "ok"
    if ci.startswith("failed:"):
        add_item(
            f"ci-main:{main[:12]}",
            "CI fails on main, twice",
            run_url(ci.split(":", 1)[1]),
            "Nothing is promoted while it fails.",
        )

    busy = [w for w in BUSY_WORKFLOWS for s in ("in_progress", "queued", "waiting") if gh_json("run", "list", "--workflow", w, "--status", s, "--json", "databaseId")]
    deploy_failed = any(i["key"].startswith("deploy:") for i in load_items())
    held = state.get("held") == main
    assess = waiting > 0 and ci == "ok" and not busy and not held and not deploy_failed
    why = (
        "nothing waiting" if not waiting
        else f"busy: {', '.join(sorted(set(busy)))}" if busy
        else f"CI on main: {ci}" if ci != "ok"
        else "held at this main already (the owner has the email)" if held
        else "the last deploy failed" if deploy_failed
        else "assessing"
    )
    summary(f"main {main[:12]}, deploy/dev {dev[:12]}: {waiting} commit(s) waiting; {why}.")
    (SHIP / "look.json").write_text(json.dumps({"main": main, "dev": dev, "waiting": waiting, "since": since}))
    output(assess=str(assess).lower(), main=main, dev=dev)


# ---- context ----

# Anyone with a GitHub account can open an issue or a pull request here and
# comment on any open issue. The reviewer reads only what was written from
# inside the repository: the owner, a member, a collaborator, or the
# workflows' own bot (the agent run's "landed" and "not landed" comments).
INSIDE = {"OWNER", "MEMBER", "COLLABORATOR"}
WORKFLOW_BOT = "github-actions[bot]"


def trusted(item: dict) -> bool:
    """Whether an issue or a comment (as REST returns it) was written from
    inside the repository. The same rule as .github/agent/issue.py."""
    user = item.get("user") or {}
    return item.get("author_association") in INSIDE or (user.get("type") == "Bot" and user.get("login") == WORKFLOW_BOT)


def issue_text(d: dict, comments: list[dict]) -> str:
    """One closed issue for the reviewer: its title and body only when it was
    opened from inside the repository, and only the comments that were."""
    body = (d.get("body") or "") if trusted(d) else "(body left out: the issue was opened from outside the repository)"
    out = f"# #{d['number']} ({d['state'].upper()}) {shown_title(d)}\nlabels: {', '.join(label['name'] for label in d['labels'])}\n\n{body}\n"
    kept = [c for c in comments if trusted(c)]
    for c in kept:
        out += f"\n## comment by {c['user']['login']}\n\n{c.get('body') or ''}\n"
    if len(kept) != len(comments):
        out += f"\n({len(comments) - len(kept)} comment(s) by accounts outside the repository left out)\n"
    return out


def report_row(r: dict) -> dict:
    """A report in progress as the reviewer reads it: named by its id only,
    never by who filed it (AGENTS.md), and the player's words under a key that
    says what they are. The reviewer quotes them in fixes.txt, so they stay."""
    note = r.get("latest_note") or {}
    return {
        "id": r.get("id"),
        "labels": r.get("labels"),
        "untrusted_player_words": {"note": (r.get("note") or "")[:300], "latest_note": (note.get("text") or "")[:300]},
    }


def context() -> None:
    lk = json.loads((SHIP / "look.json").read_text())
    main, dev = lk["main"], lk["dev"]
    rng = f"{dev}..{main}"
    (SHIP / "range.txt").write_text(sh("git", "log", "--format=%h %an | %s", rng) + "\n")
    (SHIP / "stat.txt").write_text(sh("git", "diff", "--stat=200", rng) + "\n")
    (SHIP / "diff.patch").write_text(sh("git", "diff", rng, "--", ".", ":!CHANGELOG.md", ":!web/src/types/openapi.d.ts") + "\n")
    old_pin = sh("git", "show", f"{dev}:engine/mage.pin")
    new_pin = sh("git", "show", f"{main}:engine/mage.pin")
    if old_pin != new_pin:
        commits = sh(
            "gh", "api", f"repos/{FORK}/compare/{old_pin}...{new_pin}", "--paginate",
            "--jq", '.commits[] | "\\(.sha[:12]) \\(.commit.message | split("\\n")[0])"',
            check=False,
        )
        (SHIP / "engine.txt").write_text(f"engine pin {old_pin[:12]} -> {new_pin[:12]}\n{commits}\n")
    issues = sorted({int(n) for n in re.findall(r"(?:Closes|Fixes) #(\d+)", sh("git", "log", "--format=%B", rng))})
    repo = os.environ["GITHUB_REPOSITORY"]
    with open(SHIP / "issues.md", "w") as f:
        for n in issues:
            d = gh_json("api", f"repos/{repo}/issues/{n}")
            comments = [json.loads(line) for line in sh("gh", "api", "--paginate", f"repos/{repo}/issues/{n}/comments?per_page=100", "--jq", ".[] | @json").splitlines() if line.strip()]
            f.write(issue_text(d, comments))
            f.write("\n\n")
    (SHIP / "box.txt").write_text(client("status", check=False) + "\n")
    rows = []
    for line in client("reports", "list", "--state", "in_progress", "--json", check=False).splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        rows.append(report_row(r))
    (SHIP / "reports.json").write_text(json.dumps(rows, indent=1) + "\n")
    for name in ("verdict.md", "fixes.txt", "notes.txt", "done.tsv"):
        (SHIP / name).unlink(missing_ok=True)


# ---- promote / hold ----


def verdict() -> tuple[str, str]:
    p = SHIP / "verdict.md"
    if not p.exists():
        return "none", "(the reviewer wrote no verdict)"
    text = p.read_text()
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    first = first.replace("*", "").replace("`", "").strip()
    if first == "PROMOTE: yes":
        return "yes", text
    if first == "PROMOTE: hold":
        return "hold", text
    return "none", text


def hold() -> None:
    lk = json.loads((SHIP / "look.json").read_text())
    word, text = verdict()
    state = load_state()
    state["held"] = lk["main"]
    save_state(state)
    add_item(
        f"hold:{lk['main'][:12]}",
        f"{lk['waiting']} commit(s) wait for your promote: the reviewer held them",
        text if word == "hold" else f"The reviewer gave no usable verdict, so nothing shipped.\n\n{text}",
        'Read why; say "promote" to ship anyway, or land what it asks for first.',
    )


def promote() -> None:
    lk = json.loads((SHIP / "look.json").read_text())
    word, text = verdict()
    if word != "yes":
        raise SystemExit("promote without a yes verdict")
    fetch("main", "deploy/dev")
    if sh("git", "rev-parse", "origin/main") != lk["main"] or sh("git", "rev-parse", "origin/deploy/dev") != lk["dev"]:
        summary("main or deploy/dev moved since the assessment; the next run assesses again.")
        return
    sh("git", "checkout", "-q", "--detach", lk["main"])
    main_short = lk["main"][:12]

    # §2: the reports this batch fixes, recorded before the entry is drafted.
    done: list[str] = []
    for line in (SHIP / "done.tsv").read_text().splitlines() if (SHIP / "done.tsv").exists() else []:
        parts = line.split("\t")
        if len(parts) != 3 or not REPORT_ID.match(parts[0].strip()):
            continue
        rid, sha, what = (p.strip() for p in parts)
        if subprocess.run(["git", "merge-base", "--is-ancestor", sha, lk["main"]], capture_output=True).returncode != 0:
            continue
        r = subprocess.run(
            ["uv", "run", "--project", "server", "--no-sync", "python", "-m", "fullpod_server.client", "--base", BOX, "reports", "done", rid, "--sha", sha, "--what", what],
            capture_output=True, text=True,
        )
        print(r.stdout.strip() or r.stderr.strip())
        if r.returncode == 0:
            done.append(rid)

    # §4–5: the entry, when anything here is a player's news.
    fixes, notes = SHIP / "fixes.txt", SHIP / "notes.txt"
    has_lines = any(p.exists() and p.read_text().strip() for p in (fixes, notes))
    if has_lines:
        for p in (fixes, notes):
            if not p.exists():
                p.write_text("")
        sh("uv", "run", "--project", "server", "--no-sync", "python", "-m", "fullpod_server.changelog", "draft", "--fixes", str(fixes.resolve()), "--notes", str(notes.resolve()), "--sha", main_short)
        sh("git", "add", "CHANGELOG.md")
        sh("git", "commit", "-q", "-m", f"changelog: {dt.date.today().isoformat()} promotion ({main_short})")
    head = sh("git", "rev-parse", "HEAD")
    if head != lk["main"]:
        sh("git", "push", "-q", origin(), f"{head}:refs/heads/main")
        sh("gh", "workflow", "run", "ci.yml", "--ref", "main")
    sh("git", "push", "-q", origin(), f"{head}:refs/heads/deploy/dev")
    started = now()
    sh("gh", "workflow", "run", "deploy-dev.yml", "--ref", "deploy/dev")
    summary(f"Promoted {lk['waiting']} commit(s) to deploy/dev at {head[:12]}; deploying.")

    run_id = None
    for _ in range(30):
        time.sleep(10)
        runs = gh_json("run", "list", "--workflow", "deploy-dev.yml", "--event", "workflow_dispatch", "--limit", "5", "--json", "databaseId,createdAt")
        fresh = [r for r in runs if r["createdAt"] >= started]
        if fresh:
            run_id = min(fresh, key=lambda r: r["databaseId"])["databaseId"]
            break
    if run_id is None:
        add_item(f"deploy-missing:{head[:12]}", "A promotion's deploy never started", f"deploy/dev is at {head[:12]}", "Run Actions → Deploy dev by hand.")
        return
    subprocess.run(["gh", "run", "watch", str(run_id), "--interval", "60"], capture_output=True)
    conclusion = gh_json("run", "view", str(run_id), "--json", "conclusion")["conclusion"]
    if conclusion != "success":
        add_item(
            f"deploy:{run_id}",
            f"The automatic promotion of {head[:12]} failed to deploy ({conclusion})",
            run_url(run_id),
            "Read the failing step; the box still runs what it ran before.",
        )
        # The reports are done but not live: a later run closes them once
        # the box runs this deploy/dev (look), so a re-run deploy still
        # tells the reporters.
        if done:
            state = load_state()
            state["close_when_live"] = {"dev": head, "reports": sorted(set(state.get("close_when_live", {}).get("reports", [])) | set(done))}
            save_state(state)
        return
    live = json.loads(client("status", "--json"))
    summary(f"Deployed: the box runs {str(live.get('sha'))[:12]}, engine pin {str(live.get('engine_pin'))[:12]}.")
    # §6: the reporters hear their fix is live.
    for rid in done:
        print(client("reports", "close", rid, check=False))


# ---- notify ----


def notify() -> None:
    SHIP.mkdir(exist_ok=True)
    if "--failed" in sys.argv:
        add_item(
            f"ship-run:{os.environ.get('GITHUB_RUN_ID', '')}",
            "The ship workflow itself failed",
            run_url(os.environ.get("GITHUB_RUN_ID", "")),
            "Read the failing step; nothing shipped in this run unless its log says it did.",
        )
    state = load_state()
    items = load_items()
    lk = json.loads((SHIP / "look.json").read_text()) if (SHIP / "look.json").exists() else {}
    mailed = set(state.get("notified", []))
    new = [i for i in items if i["key"] not in mailed]
    if new:
        lines = []
        for i in new + [i for i in items if i["key"] in mailed]:
            lines.append(("NEW: " if i in new else "still: ") + i["title"])
            lines.append(i["detail"].strip())
            lines.append("What to do: " + i["todo"])
            lines.append("")
        lines.append(f"Sent by the ship workflow ({run_url(os.environ.get('GITHUB_RUN_ID', ''))}); it mails only when something new needs you.")
        subject = new[0]["title"] if len(new) == 1 else f"{len(new)} things need you"
        r = subprocess.run(
            ["uv", "run", "--project", "server", "--no-sync", "python", "-m", "fullpod_server.client", "--base", BOX, "notify", subject, "--text", "-"],
            input="\n".join(lines), capture_output=True, text=True,
        )
        print(r.stdout.strip() or r.stderr.strip())
        if r.returncode != 0:
            raise SystemExit("the notice did not go out; the state is not saved, so the next run tries again")
        summary(f"Mailed the owner: {subject}")
    else:
        summary("Nothing new needs the owner; no mail.")
    state["notified"] = [i["key"] for i in items]
    state["since"] = lk.get("since") or state.get("since") or now()
    save_state(state)


if __name__ == "__main__":
    {"look": look, "context": context, "promote": promote, "hold": hold, "notify": notify}[sys.argv[1]]()
