"""The Patreon link (docs/patreon.md): a pledge's worth as a plan, the OAuth
round trip with Patreon faked at the two HTTP calls, the signed webhook, the
daily re-check, and the refresh token never leaving the server."""

from __future__ import annotations

import hashlib
import hmac
import json

import httpx
import pytest
from helpers import sign_in
from test_credits import client  # noqa: F401 — the app fixture

from fullpod_server import patreon
from fullpod_server.auth import UserStore


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("FULLPOD_PATREON_CLIENT_ID", "cid")
    monkeypatch.setenv("FULLPOD_PATREON_CLIENT_SECRET", "shh")
    monkeypatch.setenv("FULLPOD_PATREON_WEBHOOK_SECRET", "hook")
    monkeypatch.setenv("FULLPOD_PATREON_URL", "https://www.patreon.com/fullpod")
    monkeypatch.setenv("FULLPOD_PUBLIC_URL", "https://pod.example")


def fake_patreon(monkeypatch, member: dict, calls: list | None = None):
    """Patreon, at the two calls `link` and `recheck` make."""

    def exchange(code, redirect_uri):
        (calls if calls is not None else []).append(("exchange", code, redirect_uri))
        return {"access_token": "at", "refresh_token": "rt-1"}

    def refresh(token):
        (calls if calls is not None else []).append(("refresh", token))
        return {"access_token": "at2", "refresh_token": "rt-2"}

    monkeypatch.setattr(patreon, "exchange", exchange)
    monkeypatch.setattr(patreon, "refresh", refresh)
    monkeypatch.setattr(patreon, "membership", lambda access_token: dict(member))


def test_a_pledge_is_worth_a_plan_by_its_amount(monkeypatch):
    assert patreon.plan_for("active_patron", 399) == "free"
    assert patreon.plan_for("active_patron", 400) == "supporter"
    assert patreon.plan_for("active_patron", 1000) == "pro"
    assert patreon.plan_for("declined_patron", 1000) == "free"
    assert patreon.plan_for("former_patron", 1000) == "free"
    assert patreon.plan_for(None, 0) == "free"
    monkeypatch.setenv("FULLPOD_PATREON_SUPPORTER_CENTS", "300")
    monkeypatch.setenv("FULLPOD_PATREON_PRO_CENTS", "1200")
    assert patreon.plan_for("active_patron", 300) == "supporter"
    assert patreon.plan_for("active_patron", 1000) == "supporter"


def test_identity_document_is_read_for_our_membership():
    doc = {
        "data": {"id": "777", "type": "user", "attributes": {"full_name": "Pat Ron"}},
        "included": [
            {
                "type": "member",
                "id": "m1",
                "attributes": {"patron_status": "active_patron", "currently_entitled_amount_cents": 1000},
            },
            {"type": "campaign", "id": "c1", "attributes": {}},
        ],
    }
    assert patreon.parse_identity(doc) == {"id": "777", "name": "Pat Ron", "status": "active_patron", "cents": 1000}
    # signed in on Patreon but not a member of ours
    assert patreon.parse_identity({"data": {"id": "8"}}) == {"id": "8", "name": "", "status": None, "cents": 0}


def test_state_is_signed_bound_and_short_lived():
    state = patreon.make_state("abc123", now=1000)
    assert patreon.read_state(state, now=1001) == "abc123"
    assert patreon.read_state(state, now=1000 + 16 * 60) is None
    user, exp, sig = state.split(".")
    assert patreon.read_state(f"other.{exp}.{sig}", now=1001) is None
    assert patreon.read_state("garbage") is None


def test_token_refusal_is_unlinked_not_a_crash(configured, monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(401, text="invalid_grant"))
    with pytest.raises(patreon.Unlinked):
        patreon.refresh("stale")


def test_link_round_trip_sets_the_plan_and_keeps_the_token_private(client, configured, monkeypatch):  # noqa: F811
    c = client
    calls: list = []
    fake_patreon(monkeypatch, {"id": "777", "name": "Pat Ron", "status": "active_patron", "cents": 1000}, calls)
    friend = sign_in(c, "patron@example.com")
    assert c.get("/api/me").json()["patreon"] is None
    assert c.get("/api/plans").json()["patreon"] == {"enabled": True, "url": "https://www.patreon.com/fullpod"}

    url = c.post("/api/patreon/link").json()["url"]
    assert url.startswith("https://www.patreon.com/oauth2/authorize?") and "scope=identity&" in url
    assert "redirect_uri=https%3A%2F%2Fpod.example%2Fauth%2Fpatreon%2Fcallback" in url
    state = httpx.URL(url).params["state"]

    # a state made for someone else, or none at all, links nothing
    r = c.get(
        "/auth/patreon/callback", params={"code": "x", "state": patreon.make_state("someone")}, follow_redirects=False
    )
    assert r.headers["location"] == "/#account?patreon=error" and calls == []

    r = c.get("/auth/patreon/callback", params={"code": "the-code", "state": state}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/#account?patreon=linked"
    assert calls == [("exchange", "the-code", "https://pod.example/auth/patreon/callback")]
    me = c.get("/api/me").json()
    assert me["plan"] == "pro" and me["llm_allowed"] is True
    assert me["patreon"]["name"] == "Pat Ron" and me["patreon"]["plan"] == "pro" and me["patreon"]["cents"] == 1000
    assert me["credits"]["balance_usd"] == 0.0  # the fixture's monthly grant is 0; the plan is what moved
    assert UserStore().get(friend)["patreon"]["refresh_token"] == "rt-1"
    assert "refresh_token" not in json.dumps(me)

    # the owner's People table shows the link, never the token
    sign_in(c)
    row = next(u for u in c.get("/api/admin/users").json()["users"] if u["user_id"] == friend)
    assert row["plan"] == "pro" and row["patreon"]["plan"] == "pro" and "refresh_token" not in json.dumps(row)

    # one Patreon account is one account here
    sign_in(c, "second@example.com")
    state2 = httpx.URL(c.post("/api/patreon/link").json()["url"]).params["state"]
    r = c.get("/auth/patreon/callback", params={"code": "again", "state": state2}, follow_redirects=False)
    assert r.headers["location"] == "/#account?patreon=taken"
    assert c.get("/api/me").json()["plan"] == "free"

    # unlinking forgets the pledge's plan
    sign_in(c, "patron@example.com")
    assert c.post("/api/patreon/unlink").json() == {"ok": True}
    me = c.get("/api/me").json()
    assert me["plan"] == "free" and me["patreon"] is None


def test_link_is_refused_when_patreon_is_not_set_up(client):  # noqa: F811
    sign_in(client, "nobody@example.com")
    assert client.post("/api/patreon/link").status_code == 503
    r = client.get("/auth/patreon/callback", params={"code": "x", "state": "y"}, follow_redirects=False)
    assert r.headers["location"] == "/#account?patreon=error"


def _hook(c, event: str, patreon_id: str, status: str, cents: int, secret: str = "hook"):
    body = json.dumps(
        {
            "data": {
                "type": "member",
                "id": "m1",
                "attributes": {"patron_status": status, "currently_entitled_amount_cents": cents},
                "relationships": {"user": {"data": {"id": patreon_id, "type": "user"}}},
            }
        }
    ).encode()
    sig = hmac.new(secret.encode(), body, hashlib.md5).hexdigest()
    return c.post(
        "/api/patreon/webhook",
        content=body,
        headers={"X-Patreon-Event": event, "X-Patreon-Signature": sig, "Content-Type": "application/json"},
    )


def test_webhook_moves_a_linked_accounts_plan(client, configured, monkeypatch):  # noqa: F811
    c = client
    fake_patreon(monkeypatch, {"id": "778", "name": "Pat", "status": "active_patron", "cents": 400})
    friend = sign_in(c, "hooked@example.com")
    state = httpx.URL(c.post("/api/patreon/link").json()["url"]).params["state"]
    c.get("/auth/patreon/callback", params={"code": "k", "state": state}, follow_redirects=False)
    assert c.get("/api/me").json()["plan"] == "supporter"

    c.cookies.clear()  # Patreon is not signed in: the signature is
    assert _hook(c, "members:pledge:update", "778", "active_patron", 1000, secret="wrong").status_code == 401
    assert UserStore().get(friend)["patreon"]["plan"] == "supporter"
    assert _hook(c, "members:pledge:update", "778", "active_patron", 1000).json() == {"ok": True}
    assert UserStore().get(friend)["patreon"]["plan"] == "pro"
    assert _hook(c, "members:update", "778", "declined_patron", 1000).status_code == 200
    assert UserStore().get(friend)["patreon"]["plan"] == "free"
    assert _hook(c, "members:pledge:create", "778", "active_patron", 400).status_code == 200
    assert _hook(c, "members:pledge:delete", "778", "active_patron", 400).status_code == 200
    assert UserStore().get(friend)["patreon"]["plan"] == "free"
    # a patron who has not linked: acknowledged, nothing to move
    assert _hook(c, "members:pledge:create", "999", "active_patron", 1000).json() == {"ok": True}
    # the refresh token survives every webhook
    assert UserStore().get(friend)["patreon"]["refresh_token"] == "rt-1"


def test_recheck_reads_a_stale_link_again(client, configured, monkeypatch):  # noqa: F811
    c = client
    calls: list = []
    # its own Patreon id: the tests share one store, and a Patreon account links once
    member = {"id": "888", "name": "Pat", "status": "active_patron", "cents": 1000}
    fake_patreon(monkeypatch, member, calls)
    friend = sign_in(c, "stale@example.com")
    state = httpx.URL(c.post("/api/patreon/link").json()["url"]).params["state"]
    c.get("/auth/patreon/callback", params={"code": "k", "state": state}, follow_redirects=False)
    users = UserStore()

    assert c.get("/api/me").json()["plan"] == "pro"
    assert [x[0] for x in calls] == ["exchange"]  # fresh: no second read

    def age():
        doc = users.get(friend)["patreon"]
        users.set_patreon(friend, {**doc, "checked": doc["checked"] - patreon.RECHECK_SECONDS - 1})

    # the pledge lapsed and no webhook said so: the next /api/me finds out
    age()
    member.update(status="former_patron", cents=0)
    assert c.get("/api/me").json()["plan"] == "free"
    assert calls[-1] == ("refresh", "rt-1") and users.get(friend)["patreon"]["refresh_token"] == "rt-2"

    # Patreon down: the plan as last read is kept, and it is tried again
    member.update(status="active_patron", cents=400)
    age()

    def down(token):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(patreon, "refresh", down)
    assert c.get("/api/me").json()["plan"] == "free"
    monkeypatch.setattr(patreon, "refresh", lambda token: {"access_token": "at3"})
    me = c.get("/api/me").json()
    assert me["plan"] == "supporter" and users.get(friend)["patreon"]["refresh_token"] == "rt-2"

    # Patreon refuses the grant: the pledge's plan goes, the link says so
    age()

    def revoked(token):
        raise patreon.Unlinked("invalid_grant")

    monkeypatch.setattr(patreon, "refresh", revoked)
    me = c.get("/api/me").json()
    assert me["plan"] == "free" and me["patreon"]["status"] == "unlinked"


def _link(c) -> str:
    state = httpx.URL(c.post("/api/patreon/link").json()["url"]).params["state"]
    r = c.get("/auth/patreon/callback", params={"code": "c", "state": state}, follow_redirects=False)
    return r.headers["location"]


def test_one_pledge_pays_its_monthly_credit_once_however_many_accounts_link_it(client, configured, monkeypatch):  # noqa: F811
    """Link, collect the month's credit, unlink, link from the next account:
    the pledge's credit is the Patreon account's, once a month, not each
    account's that held it."""
    monkeypatch.setenv("FULLPOD_MONTHLY_CREDIT_USD", "5")
    c = client
    fake_patreon(monkeypatch, {"id": "777", "name": "Pat", "status": "active_patron", "cents": 1000})
    balances = []
    for i in range(3):
        c.cookies.clear()
        sign_in(c, f"farm{i}@example.com")
        assert _link(c) == "/#account?patreon=linked"
        assert c.get("/api/me").json()["plan"] == "pro"  # the plan moves with the link
        balances.append(c.get("/api/me").json()["credits"]["balance_usd"])
        assert c.post("/api/patreon/unlink").json() == {"ok": True}
    assert balances == [5.0, 0.0, 0.0]
    # the first account keeps what it was paid; linking back pays nothing more
    c.cookies.clear()
    sign_in(c, "farm0@example.com")
    assert c.get("/api/me").json()["credits"]["balance_usd"] == 5.0
    assert _link(c) == "/#account?patreon=linked"
    assert c.get("/api/me").json()["credits"]["balance_usd"] == 5.0
