"""Accounts, cookies, magic links, allowlist, ownership and per-user budgets."""

import json
import time

import pytest
from starlette.testclient import TestClient

from fullpod_server.auth import (
    Allowlist,
    MagicLinks,
    PasteSender,
    UserStore,
    make_anon_cookie,
    make_cookie,
    read_anon_cookie,
    read_cookie,
    reset_secret_cache,
)
from fullpod_server.storage import SqliteStore

CARDS = [
    {"oracle_id": "o1", "name": "Sol Ring", "layout": "normal", "cmc": 1, "type_line": "Artifact",
     "color_identity": [], "legalities": {"commander": "legal"}, "image_uris": {"normal": "img/sol"}},
]


@pytest.fixture
def secret_env(tmp_path, monkeypatch):
    monkeypatch.setenv("FULLPOD_SECRET", "test-secret")
    reset_secret_cache()
    yield
    reset_secret_cache()


def test_session_cookie_round_trip_and_tamper(secret_env):
    c = make_cookie("u1", now=1000.0)
    assert read_cookie(c, now=2000.0) == "u1"
    assert read_cookie(c, now=1000.0 + 91 * 86400) is None  # expired
    assert read_cookie(c[:-1] + ("0" if c[-1] != "0" else "1"), now=2000.0) is None  # forged
    assert read_cookie("garbage") is None and read_cookie(None) is None
    a = make_anon_cookie()
    assert read_anon_cookie(a) == a.split(".")[0] and read_anon_cookie("x.y") is None


def test_users_allowlist_and_magic_link_flow(tmp_path, monkeypatch, secret_env):
    monkeypatch.setenv("FULLPOD_OWNER_EMAIL", "Owner@Example.com")
    monkeypatch.setenv("FULLPOD_ALLOWLIST", "friend@example.com")
    db = SqliteStore(tmp_path / "db.sqlite3")
    users, allow = UserStore(db), Allowlist(db)
    assert allow.allows("owner@example.com") and allow.allows("FRIEND@example.com") and not allow.allows("x@y.z")
    allow.add("Third@example.com")
    assert "third@example.com" in allow.emails()
    allow.remove("third@example.com")
    assert "third@example.com" not in allow.emails()

    sender = PasteSender(db)
    links = MagicLinks(db, sender)
    assert links.request("x@y.z", "1.1.1.1", "http://h", allow) == {"ok": True}  # not allowlisted: logged only
    assert db.rows("access_requests")[0]["email"] == "x@y.z" and sender.pending() == []
    r = links.request("friend@example.com", "1.1.1.1", "http://h", allow)
    assert r["sent"] == "paste" and len(sender.pending()) == 1
    link = sender.pending()[0]["link"]
    token = link.split("token=")[1]
    assert links.verify("nope") is None
    assert links.verify(token) == "friend@example.com"
    assert links.verify(token) is None  # single use
    # rate limit: 3 per email per window
    for _ in range(3):
        links.request("friend@example.com", "2.2.2.2", "http://h", allow)
    assert links.request("friend@example.com", "2.2.2.2", "http://h", allow).get("limited")

    u = users.upsert_by_email("friend@example.com")
    assert u["role"] == "friend" and users.by_email("FRIEND@example.com")["user_id"] == u["user_id"]
    o = users.upsert_by_email("owner@example.com")
    assert o["user_id"] == "owner" and o["role"] == "owner"
    assert users.rename(u["user_id"], "  Bob the Builder of very long names ")["name"] == "Bob the Builder of very"


def test_dev_login_echoes_the_link_only_when_enabled(tmp_path, monkeypatch, secret_env):
    """FULLPOD_DEV_LOGIN hands an allowlisted requester their own link back."""
    monkeypatch.setenv("FULLPOD_ALLOWLIST", "friend@example.com")
    db = SqliteStore(tmp_path / "db.sqlite3")
    allow = Allowlist(db)
    links = MagicLinks(db, PasteSender(db))

    monkeypatch.delenv("FULLPOD_DEV_LOGIN", raising=False)
    assert "link" not in links.request("friend@example.com", "1.1.1.1", "http://h", allow)

    monkeypatch.setenv("FULLPOD_DEV_LOGIN", "1")
    r = links.request("friend@example.com", "1.1.1.1", "http://h", allow)
    assert links.verify(r["link"].split("token=")[1]) == "friend@example.com"
    # still no link (and no token) for anyone off the list
    assert links.request("x@y.z", "1.1.1.1", "http://h", allow) == {"ok": True}


@pytest.fixture
def client(tmp_path, monkeypatch):
    oracle = tmp_path / "oracle.jsonl"
    oracle.write_text("\n".join(json.dumps(c) for c in CARDS) + "\n")
    monkeypatch.setenv("FULLPOD_ORACLE_JSONL", str(oracle))
    monkeypatch.setenv("FULLPOD_CARD_DB", str(tmp_path / "cards.sqlite3"))
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'home' / 'fullpod.sqlite3'}")
    monkeypatch.setenv("FULLPOD_MTG_DECKS", str(tmp_path / "none"))
    monkeypatch.setenv("FULLPOD_SECRET", "test-secret")
    monkeypatch.setenv("FULLPOD_AUTH", "on")
    monkeypatch.setenv("FULLPOD_OWNER_EMAIL", "owner@example.com")
    monkeypatch.setenv("FULLPOD_ALLOWLIST", "friend@example.com")
    monkeypatch.setenv("FULLPOD_GAME_MODE", "demo")
    reset_secret_cache()
    import importlib

    import fullpod_server.card_data as cd
    import fullpod_server.decks as dk

    importlib.reload(cd)
    importlib.reload(dk)
    import fullpod_server.app as appmod

    importlib.reload(appmod)
    with TestClient(appmod.create_app()) as c:
        yield c
    reset_secret_cache()


def _login(client, email):
    assert client.post("/api/auth/request", json={"email": email}).json()["ok"]
    # paste sender: the link is in the store; the owner would hand it over
    from fullpod_server.storage import default_store

    pending = default_store().get("auth", "pending")["links"]
    link = next(x["link"] for x in pending if x["email"] == email)
    r = client.get(link, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/"
    assert "fp_session" in client.cookies


def test_api_requires_session_and_scopes_data(client):
    assert client.get("/api/decks").status_code == 401
    assert client.get("/api/status").status_code == 200  # public
    assert client.get("/api/me").status_code == 401
    assert client.post("/api/auth/request", json={"email": "stranger@x.y"}).json() == {"ok": True}

    _login(client, "friend@example.com")
    me = client.get("/api/me").json()
    assert me["role"] == "friend" and me["auth"] is True and me["budget"]["daily_usd"] == 2.0 and me["client_id"]
    assert "fp_anon" in client.cookies
    client.post("/api/me", json={"name": "Pat"})
    assert client.get("/api/me").json()["name"] == "Pat"
    deck = client.post("/api/decks", json={"paste": "1 Sol Ring", "name": "Pat's"}).json()
    assert [d["name"] for d in client.get("/api/decks").json()["decks"]] == ["Pat's"]
    assert client.get("/api/admin/allowlist").status_code == 403  # friend, not owner
    friend_cookies = dict(client.cookies)

    # A game the friend starts is theirs; the owner can also see it.
    gid = client.post("/api/games", json={}).json()["game_id"]
    assert client.get("/api/games").json()["games"][0]["game_id"] == gid
    client.delete(f"/api/games/{gid}")

    client.cookies.clear()
    _login(client, "owner@example.com")
    assert client.get("/api/me").json()["role"] == "owner"
    assert client.get("/api/decks").json()["decks"] == []  # the friend's deck is not the owner's
    assert client.get(f"/api/decks/{deck['deck_id']}").status_code == 404
    assert client.delete(f"/api/decks/{deck['deck_id']}").status_code == 404
    allow = client.post("/api/admin/allowlist", json={"email": "new@example.com"}).json()["emails"]
    assert "new@example.com" in allow and "owner@example.com" in allow
    assert client.delete("/api/admin/allowlist/new@example.com").json()["emails"].count("new@example.com") == 0
    users = client.get("/api/admin/users").json()["users"]
    assert {u["role"] for u in users} == {"owner", "friend"}
    assert client.get("/api/admin/requests").json()["requests"][0]["email"] == "stranger@x.y"
    assert client.get("/api/admin/pending-links").json()["sender"] == "paste"
    # owner sees everyone's recent games
    assert any(g["game_id"] == gid for g in client.get("/api/games").json()["games"])

    # logout drops the session
    client.post("/api/auth/logout")
    assert client.get("/api/decks").status_code == 401
    client.cookies.update(friend_cookies)
    assert client.get("/api/decks").status_code == 200


def test_per_user_budget_blocks_llm_games_only(client, monkeypatch):
    _login(client, "friend@example.com")
    me = client.get("/api/me").json()
    friend_cookies = dict(client.cookies)
    # budgets apply to accounts that can spend: the owner upgrades the friend to pro
    client.cookies.clear()
    _login(client, "owner@example.com")
    assert client.post(f"/api/admin/users/{me['user_id']}/plan", json={"plan": "pro"}).json()["plan"] == "pro"
    client.cookies.clear()
    client.cookies.update(friend_cookies)
    assert client.get("/api/me").json()["plan"] == "pro"
    from fullpod_server.usage import ledger

    for _ in range(3):
        ledger().record("pilot", "claude-haiku-4-5", input_tokens=1_000_000, user=me["user_id"])  # $1 each
    assert client.get("/api/me").json()["budget"]["today_usd"] >= 2.0
    r = client.post("/api/games", json={"mode": "xmage", "opponents": [{"cpu": False}]})
    assert r.status_code == 402 and "daily budget" in r.json()["detail"]
    monkeypatch.setenv("FULLPOD_MAINTENANCE", "1")
    assert client.post("/api/games", json={"opponents": [{"cpu": True}]}).status_code == 503
    assert client.get("/api/status").json()["features"]["maintenance"] is True


def test_expired_link_redirects_to_login(client):
    r = client.get("/auth/verify?token=bogus", follow_redirects=False)
    assert r.status_code == 302 and "error=expired" in r.headers["location"]


def test_auth_off_is_the_owner(tmp_path, monkeypatch):
    monkeypatch.setenv("FULLPOD_AUTH", "off")
    monkeypatch.setenv("FULLPOD_SECRET", "s")
    reset_secret_cache()
    db = SqliteStore(tmp_path / "db.sqlite3")
    users = UserStore(db)
    o = users.ensure_owner()
    assert o["user_id"] == "owner" and o["role"] == "owner"
    t0 = time.time()
    users.touch("owner")
    assert (users.get("owner").get("last_seen") or 0) >= t0 - 1
    reset_secret_cache()


def test_free_plan_gets_xmage_ai_only(client, monkeypatch):
    _login(client, "friend@example.com")
    me = client.get("/api/me").json()
    assert me["plan"] == "free" and me["llm_allowed"] is False
    # LLM seats and generation are refused for the free plan; CPU games work.
    r = client.post("/api/games", json={"mode": "xmage", "opponents": [{"cpu": False}]})
    assert r.status_code == 403 and "paid plan" in r.json()["detail"]
    assert client.post("/api/ai-decks", json={"bracket": 2}).status_code == 403
    t = client.post("/api/tables", json={"name": "F"}).json()
    assert client.post(f"/api/tables/{t['code']}/ai", json={"cpu": False}).status_code == 403
    assert client.post(f"/api/tables/{t['code']}/ai", json={}).json()["seats"][1]["kind"] == "cpu"  # default = free plan's option
    gid = client.post("/api/games", json={"opponents": [{"cpu": True}]}).json()["game_id"]
    client.delete(f"/api/games/{gid}")
    friend_id = me["user_id"]
    friend_cookies = dict(client.cookies)

    client.cookies.clear()
    _login(client, "owner@example.com")
    owner = client.get("/api/me").json()
    assert owner["plan"] == "owner" and owner["llm_allowed"] is True
    assert client.post(f"/api/admin/users/{friend_id}/plan", json={"plan": "gold"}).status_code == 400
    assert client.post(f"/api/admin/users/{friend_id}/plan", json={"plan": "pro"}).json()["plan"] == "pro"
    assert next(u for u in client.get("/api/admin/users").json()["users"] if u["user_id"] == friend_id)["plan"] == "pro"

    client.cookies.clear()
    client.cookies.update(friend_cookies)
    me = client.get("/api/me").json()
    assert me["plan"] == "pro" and me["llm_allowed"] is True
    # pro is still bounded by the per-user budget (no spend yet → allowed past the plan gate; demo mode game)
    assert client.post("/api/games", json={"opponents": [{"cpu": False}]}).status_code == 200
