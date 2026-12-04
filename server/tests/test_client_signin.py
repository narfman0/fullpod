"""`client.py --email` (docs/api.md "CLI"): open sign-in only. With the
`open_signin` flag off the same POST mails the address a magic link, so the
client reads `/api/status` first and asks for nothing — the daily triage ran
on `--email` for two days after fullpod-dev turned the flag off, and every
call it made would have sent the owner a link. Against a real uvicorn like
test_client.py."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from test_client import server  # noqa: F401 — the uvicorn fixture

from fullpod_server import client as c
from fullpod_server.auth import SESSION_COOKIE, owner_email


def pending_links(base: str) -> list[dict]:
    r = httpx.get(f"{base}/api/admin/pending-links", cookies={SESSION_COOKIE: c.local_owner_cookie()})
    assert r.status_code == 200, r.text
    return r.json()["links"]


def set_open_signin(base: str, on: bool) -> None:
    r = httpx.post(
        f"{base}/api/admin/flags/open_signin", json={"enabled": on}, cookies={SESSION_COOKIE: c.local_owner_cookie()}
    )
    assert r.status_code == 200, r.text


def test_email_with_open_signin_off_asks_for_no_link_and_names_the_token(server):  # noqa: F811
    assert httpx.get(f"{server}/api/status").json()["features"]["open_signin"] is False
    before = len(pending_links(server))

    async def run():
        async with c.FullPod(server, email=owner_email()):
            pass

    with pytest.raises(c.FullPodError, match="FULLPOD_TOKEN"):
        asyncio.run(run())
    assert len(pending_links(server)) == before  # no magic link for the owner


def test_email_with_open_signin_on_still_signs_in(server):  # noqa: F811
    set_open_signin(server, True)

    async def run():
        async with c.FullPod(server, email="friend@example.com") as fp:
            return await fp.me()

    assert asyncio.run(run())["email"] == "friend@example.com"
