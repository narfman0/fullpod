"""`client.py reports …` — the queue as a CLI (docs/app-health.md "Working
it"): the templates, the close refusal, list ordering. Against a real
uvicorn like test_client.py; reports are ideas (no game) filed as the owner."""

from __future__ import annotations

import json
import subprocess

import httpx
import pytest
from test_client import server  # noqa: F401 — the uvicorn fixture

from fullpod_server import client as c
from fullpod_server.auth import SESSION_COOKIE


def file_idea(base: str, cookie: str, note: str) -> str:
    r = httpx.post(f"{base}/api/reports", json={"note": note, "category": "idea"}, cookies={SESSION_COOKIE: cookie})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def run(base: str, cookie: str, capsys, *argv: str) -> tuple[int, str]:
    rc = c.main(["--base", base, "--cookie", cookie, "reports", *argv])
    return rc, capsys.readouterr().out


def test_take_note(monkeypatch):
    """`take` reads the issue's title and URL from `gh`, so no caller writes
    any part of the note (AGENTS.md: maintenance is CLI tools). Over REST:
    `gh issue view` is GraphQL, which the triage's cloud session is refused."""
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"] = argv
        body = json.dumps({"title": "Keep on the mulligan does nothing", "html_url": "https://gh/issues/42"})
        return subprocess.CompletedProcess(argv, 0, body, "")

    monkeypatch.setattr(c.subprocess, "run", fake_run)
    assert c.take_note("42") == "Taking this as: Keep on the mulligan does nothing. (https://gh/issues/42)"
    assert seen["argv"] == ["gh", "api", "repos/{owner}/{repo}/issues/42"]
    c.take_note("https://github.com/narfman0/fullpod/issues/106")
    assert seen["argv"] == ["gh", "api", "repos/narfman0/fullpod/issues/106"]
    c.take_note("#7")
    assert seen["argv"] == ["gh", "api", "repos/{owner}/{repo}/issues/7"]
    with pytest.raises(c.FullPodError):
        c.take_note("the mulligan one")

    monkeypatch.setattr(c.subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 1, "", "no issue 9"))
    with pytest.raises(c.FullPodError):
        c.take_note("9")


def test_templates(tmp_path):
    assert (
        c.done_note("abc1234", "Keep answers the mulligan.", "https://fullpod-dev.fly.dev")
        == "Done on main in abc1234: Keep answers the mulligan. Reaches fullpod-dev.fly.dev with the next deploy."
    )
    assert c.deployed({"version": {"sha": "abc1234def"}}, "abc1234", repo=tmp_path)  # the fix commit itself
    assert not c.deployed({"version": {"sha": "abc1234def"}}, "ffff", repo=tmp_path)  # not a repo: no answer
    assert not c.deployed({"version": {"sha": "abc1234def"}}, "", repo=tmp_path)
    # The box runs the promotion's HEAD; the fix is an ancestor of it (a
    # short sha is fine), a later commit is not.
    repo = tmp_path / "repo"
    repo.mkdir()

    def g(*a: str) -> str:
        return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, check=True).stdout.strip()

    def commit(msg: str) -> str:
        g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", msg)
        return g("rev-parse", "HEAD")

    g("init", "-q")
    fix = commit("fix")
    head = commit("changelog: promotion")
    later = commit("later")
    assert c.deployed({"version": {"sha": head}}, fix[:7], repo=repo)
    assert not c.deployed({"version": {"sha": head}}, later, repo=repo)
    assert not c.deployed({"version": {"sha": "0" * 40}}, fix, repo=repo)  # a box commit this checkout never saw
    row = c.report_row({"id": "r1", "state": "new", "category": "ui", "reporter": "friend", "note": "one\ntwo"})
    assert row == 'r1  new         ui       friend       "one"'
    latest = {"ts": 1, "author": "o", "text": "Triaged 2026-10-01: filed as #44\nmore"}
    row = c.report_row(
        {"id": "r1", "state": "new", "category": "ui", "reporter": "friend", "note": "one", "latest_note": latest}
    )
    assert row == 'r1  new         ui       friend       "one"  — Triaged 2026-10-01: filed as #44'


def test_list_show_take_done_close(server, capsys, tmp_path, monkeypatch):  # noqa: F811
    cookie = c.local_owner_cookie()
    first = file_idea(server, cookie, "older idea")
    second = file_idea(server, cookie, "newer idea")

    rc, out = run(server, cookie, capsys, "list")
    assert rc == 0 and [line.split()[0] for line in out.splitlines()] == [first, second]  # oldest first
    rc, out = run(server, cookie, capsys, "list", "--json")
    assert [json.loads(line)["id"] for line in out.splitlines()] == [first, second]

    dump = tmp_path / "r.json"
    rc, out = run(server, cookie, capsys, "show", first, "--out", str(dump))
    assert rc == 0 and out.strip() == str(dump) and json.loads(dump.read_text())["note"] == "older idea"

    monkeypatch.setattr(c, "issue_ref", lambda issue: ("Do the older idea", f"https://gh/issues/{issue}"))
    rc, out = run(server, cookie, capsys, "take", first, "--issue", "7", "--label", "client")
    assert rc == 0 and out.startswith(f"{first}  in_progress  Taking this as: Do the older idea.")
    rc, out = run(server, cookie, capsys, "list")
    assert [line.split()[0] for line in out.splitlines()] == [second]
    rc, out = run(server, cookie, capsys, "list", "--state", "in_progress", "--json")
    assert sorted(json.loads(out)["labels"]) == ["client", "idea"]

    rc, out = run(server, cookie, capsys, "done", first, "--sha", "deadbeef", "--what", "It is done")
    assert rc == 0 and "Done on main in deadbeef: It is done. Reaches 127.0.0.1" in out
    rec = json.loads(run(server, cookie, capsys, "show", first)[1])
    assert rec["external_ref"] == "deadbeef" and c.DONE_LABEL in rec["labels"]

    # A recorded fix that isn't on the box: refused, until the reporter confirms.
    rc, out = run(server, cookie, capsys, "close", first)
    assert rc == 2 and json.loads(run(server, cookie, capsys, "show", first)[1])["state"] == "in_progress"
    rc, out = run(server, cookie, capsys, "close", first, "--verified")
    assert rc == 0 and out.startswith(f"{first}  closed")

    # Nothing done: closing needs a reason, and the reporter reads it.
    rc, out = run(server, cookie, capsys, "close", second)
    assert rc == 2
    rc, out = run(server, cookie, capsys, "close", second, "--what", "Not a bug: that is how mulligans work")
    assert rc == 0 and out == f"{second}  closed  Not a bug: that is how mulligans work\n"
    rc, out = run(server, cookie, capsys, "note", second, "postscript")
    assert rc == 0 and out.endswith("  closed  postscript\n")
    assert run(server, cookie, capsys, "list")[1] == ""


def test_close_needs_a_known_report(server, capsys):  # noqa: F811
    with pytest.raises(SystemExit):
        c.main(["reports", "close"])  # argparse: the id is required
    rc, _ = run(server, c.local_owner_cookie(), capsys, "close", "nope", "--what", "x")
    assert rc == 2
