"""`client.py notify …` — the owner's own mail (docs/app-health.md "Being
told"): the subject template, the one line of output, the refusals. Against a
real uvicorn like test_client.py; with no mail provider the paste sender records
what Resend would have been handed."""

from __future__ import annotations

import io

import httpx
from test_client import server  # noqa: F401 — the uvicorn fixture

from fullpod_server import client as c
from fullpod_server.auth import SESSION_COOKIE, UserStore, make_cookie, owner_email
from fullpod_server.storage import default_store


def notices() -> list[dict]:
    return (default_store().get("auth", "notices") or {"notices": []})["notices"]


def run(base: str, capsys, *argv: str) -> tuple[int, str]:
    rc = c.main(["--base", base, "--cookie", c.local_owner_cookie(), "notify", *argv])
    return rc, capsys.readouterr().out


def test_notice_reaches_the_owner(server, capsys):  # noqa: F811
    before = len(notices())
    rc, out = run(server, capsys, "triage 2026-09-27", "--text", "one new report\nid abc123")
    assert rc == 0
    # Whoever the box's owner is — the suite inherits FULLPOD_OWNER_EMAIL.
    assert out.strip() == f"{c.host_of(server)}: notice to {owner_email()} via paste — triage 2026-09-27"
    sent = notices()[before:]
    assert len(sent) == 1
    # The subject is templated so the owner's inbox sorts it; the body is theirs.
    assert sent[0]["subject"] == "Full Pod: triage 2026-09-27"
    assert sent[0]["text"] == "one new report\nid abc123"
    assert sent[0]["email"] == owner_email()


def test_subject_is_one_line_and_body_can_come_from_stdin(server, capsys, monkeypatch):  # noqa: F811
    before = len(notices())
    monkeypatch.setattr("sys.stdin", io.StringIO("a body too long for a shell argument\n"))
    rc, out = run(server, capsys, "no new  feedback\n", "--text", "-")
    assert rc == 0
    assert out.strip().endswith("— no new feedback")  # collapsed to one line for the subject
    sent = notices()[before:]
    assert sent[0]["subject"] == "Full Pod: no new feedback"
    assert sent[0]["text"] == "a body too long for a shell argument"


def test_a_notice_needs_both_halves(server, capsys):  # noqa: F811
    before = len(notices())
    # The CLI refuses before the request, so a scheduled run cannot send a blank.
    assert run(server, capsys, "   ", "--text", "body")[0] == 2
    assert run(server, capsys, "subject", "--text", "  \n ")[0] == 2
    # And the route refuses on its own, for any other caller.
    owner = {SESSION_COOKIE: c.local_owner_cookie()}
    for body in ({"subject": "", "text": "x"}, {"subject": "x", "text": " "}, {}):
        r = httpx.post(f"{server}/api/admin/notice", json=body, cookies=owner)
        assert r.status_code == 400, r.text
    assert notices()[before:] == []


def test_notice_is_owner_only(server):  # noqa: F811
    def post(cookie: str | None) -> httpx.Response:
        cookies = {SESSION_COOKIE: cookie} if cookie else None
        return httpx.post(f"{server}/api/admin/notice", json={"subject": "s", "text": "t"}, cookies=cookies)

    assert post(None).status_code == 401  # no cookie at all
    assert post(make_cookie("nobody")).status_code == 401  # a signed cookie for no account
    friend = UserStore().upsert_by_email("friend@example.com")["user_id"]
    assert post(make_cookie(friend)).status_code == 403  # an account, but not the owner's
