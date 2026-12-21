"""Accounts, cookies, magic links, ownership and per-user budgets."""

import json
import time

import pytest
from helpers import make_app, sign_in
from starlette.testclient import TestClient

from fullpod_server.auth import (
    MagicLinks,
    PasteSender,
    ResendSender,
    UserStore,
    make_cookie,
    read_cookie,
    reset_secret_cache,
)
from fullpod_server.storage import SqliteStore

CARDS = [
    {
        "oracle_id": "o1",
        "name": "Sol Ring",
        "layout": "normal",
        "cmc": 1,
        "type_line": "Artifact",
        "color_identity": [],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": "img/sol"},
    },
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


def test_users_and_magic_link_flow(tmp_path, monkeypatch, secret_env):
    monkeypatch.setenv("FULLPOD_OWNER_EMAIL", "Owner@Example.com")
    db = SqliteStore(tmp_path / "db.sqlite3")
    users = UserStore(db)

    sender = PasteSender(db)
    links = MagicLinks(db, sender)
    assert links.request("not-an-email", "1.1.1.1") == {"ok": True} and sender.pending() == []
    # Any address gets a link; asking creates no account (clicking it does).
    r = links.request("Friend@Example.com", "1.1.1.1")
    assert r["sent"] == "paste" and len(sender.pending()) == 1
    assert sender.pending()[0]["email"] == "friend@example.com" and users.by_email("friend@example.com") is None
    link = sender.pending()[0]["link"]
    token = link.split("token=")[1]
    assert links.verify("nope") is None
    assert links.verify(token) == "friend@example.com"
    assert links.verify(token) is None  # single use
    # rate limit: 3 per email per window
    for _ in range(3):
        links.request("friend@example.com", "2.2.2.2")
    assert links.request("friend@example.com", "2.2.2.2").get("limited")

    u = users.upsert_by_email("friend@example.com")
    assert u["role"] == "friend" and users.by_email("FRIEND@example.com")["user_id"] == u["user_id"]
    o = users.upsert_by_email("owner@example.com")
    assert o["user_id"] == "owner" and o["role"] == "owner"
    assert users.rename(u["user_id"], "  Bob the Builder of very long names ")["name"] == "Bob the Builder of very"


@pytest.fixture
def client(tmp_path, monkeypatch):
    oracle = tmp_path / "oracle.jsonl"
    oracle.write_text("\n".join(json.dumps(c) for c in CARDS) + "\n")
    monkeypatch.setenv("FULLPOD_CARDS_BULK", str(oracle))
    monkeypatch.setenv("FULLPOD_CARD_DB", str(tmp_path / "cards.sqlite3"))
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'home' / 'fullpod.sqlite3'}")
    monkeypatch.setenv("FULLPOD_IMPORT_DECKS", str(tmp_path / "none"))
    monkeypatch.setenv("FULLPOD_SECRET", "test-secret")
    monkeypatch.setenv("FULLPOD_OWNER_EMAIL", "owner@example.com")
    reset_secret_cache()
    import importlib

    import fullpod_server.card_data as cd
    import fullpod_server.decks as dk

    importlib.reload(cd)
    importlib.reload(dk)
    import fullpod_server.app as appmod

    importlib.reload(appmod)
    with TestClient(make_app()) as c:
        yield c
    reset_secret_cache()


def _login(client, email):
    assert client.post("/api/auth/request", json={"email": email}).json()["ok"]
    # paste sender: the link is in the store; the owner would hand it over
    from fullpod_server.storage import default_store

    pending = default_store().get("auth", "pending")["links"]
    link = next(x["link"] for x in pending if x["email"] == email)
    page = client.get(link, follow_redirects=False)  # the confirm page; its button POSTs
    assert page.status_code == 200 and "fp_session" not in client.cookies
    r = client.post(link, headers={"origin": "http://testserver"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert "fp_session" in client.cookies


def test_api_requires_session_and_scopes_data(client):
    assert client.get("/api/decks").status_code == 401
    assert client.get("/api/status").status_code == 200  # public
    assert client.get("/api/me").status_code == 401
    assert client.post("/api/auth/request", json={"email": "stranger@x.y"}).json() == {"ok": True, "sent": "paste"}
    assert client.get("/api/me").status_code == 401  # a link on its way is not a session

    _login(client, "friend@example.com")
    me = client.get("/api/me").json()
    assert me["role"] == "friend" and me["budget"]["daily_usd"] == 2.0
    client.post("/api/me", json={"name": "Pat"})
    assert client.get("/api/me").json()["name"] == "Pat"
    # Playmats: absent = auto, shared; a set replaces the record, unknown ids fall back to auto.
    assert me["mats"] == {"default": None, "by_commander": {}, "share": True}
    r = client.post(
        "/api/me/mats",
        json={
            "default": {"style": "ocean", "art": True},
            "by_commander": {"Krenko, Mob Boss": {"style": "nope"}},
            "share": False,
        },
    )
    assert r.json()["mats"] == {
        "default": {"style": "ocean", "art": True},
        "by_commander": {"Krenko, Mob Boss": {"style": "auto", "art": False}},
        "share": False,
    }
    assert client.get("/api/me").json()["mats"] == r.json()["mats"]
    deck = client.post("/api/decks", json={"paste": "1 Sol Ring", "name": "Pat's"}).json()
    assert [d["name"] for d in client.get("/api/decks").json()["decks"]] == ["Pat's"]
    assert client.get("/api/admin/users").status_code == 403  # friend, not owner
    friend_cookies = dict(client.cookies)

    # A game the friend starts is theirs; the owner can also see it (with ?all=1).
    gid = client.post("/api/games", json={}).json()["game_id"]
    assert client.get("/api/games").json()["games"][0]["game_id"] == gid
    assert client.get("/api/games?all=1").json()["games"][0]["game_id"] == gid  # a friend's all= is their own list
    page = client.get("/api/games?limit=1").json()
    assert page["games"][0]["game_id"] == gid and page["next"] is None  # one game: the first page is the last
    assert client.get(f"/api/games?q={gid[:6]}").json()["games"][0]["game_id"] == gid  # a substring of the id
    assert client.get("/api/games?format=nope").json()["games"] == []
    assert client.get("/api/games?result=drew").status_code == 400
    assert client.get("/api/games?cursor=junk").status_code == 400
    assert client.get("/api/games?since=someday").status_code == 400
    client.delete(f"/api/games/{gid}")

    client.cookies.clear()
    _login(client, "owner@example.com")
    assert client.get("/api/me").json()["role"] == "owner"
    assert client.get("/api/decks").json()["decks"] == []  # the friend's deck is not the owner's
    assert client.get(f"/api/decks/{deck['deck_id']}").status_code == 404
    assert client.delete(f"/api/decks/{deck['deck_id']}").status_code == 404
    users = client.get("/api/admin/users").json()["users"]
    assert {u["role"] for u in users} == {"owner", "friend"}
    assert "stranger@x.y" not in {u["email"] for u in users}  # asked for a link, never clicked it
    assert client.get("/api/admin/pending-links").json()["sender"] == "paste"
    # The owner's History is the owner's games; every game on the box is a choice (?all=1).
    assert not any(g["game_id"] == gid for g in client.get("/api/games").json()["games"])
    assert any(g["game_id"] == gid for g in client.get("/api/games?all=1").json()["games"])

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
    r = client.post("/api/games", json={"opponents": [{"cpu": False}]})
    assert r.status_code == 402 and "daily budget" in r.json()["detail"]
    # maintenance is a feature flag the owner flips from the Admin page
    assert client.post("/api/admin/flags/maintenance", json={"enabled": True}).status_code == 403
    client.cookies.clear()
    _login(client, "owner@example.com")
    assert client.post("/api/admin/flags/maintenance", json={"enabled": True}).json()["enabled"] is True
    assert client.post("/api/games", json={"opponents": [{"cpu": True}]}).status_code == 503
    assert client.get("/api/status").json()["features"]["maintenance"] is True
    flags = client.get("/api/admin/flags").json()["flags"]
    assert [f["key"] for f in flags] == ["maintenance", "llm_provider", "llm_owner_only", "ads"]
    assert client.post("/api/admin/flags/nope", json={"enabled": True}).status_code == 404
    # a choice flag: `value` from its choices, 400 otherwise
    llm_flag = next(f for f in flags if f["key"] == "llm_provider")
    assert llm_flag["choices"] == ["none", "anthropic", "openrouter"] and llm_flag["value"] == "anthropic"
    assert client.post("/api/admin/flags/llm_provider", json={"value": "gemini"}).status_code == 400
    assert client.post("/api/admin/flags/llm_provider", json={"value": "none"}).json()["value"] == "none"
    assert client.get("/api/status").json()["features"]["llm"] is False  # off at runtime, key still set
    assert client.post("/api/admin/flags/llm_provider", json={"value": "anthropic"}).json()["value"] == "anthropic"
    assert client.get("/api/status").json()["features"]["llm"] is True


def test_anyone_signs_up_by_clicking_a_link_and_existing_accounts_keep_working(client):
    """Every address gets a sign-in link; the account is made when it is
    clicked. What the allowlist and the open sign-in flag left in a box's
    store changes nothing: a stored `open_signin: true` signs no one in
    without a link, and an account made before keeps its id."""
    from fullpod_server.storage import default_store

    store = default_store()
    store.put("auth", "allowlist", {"emails": ["friend@example.com"]})
    store.put("flags", "open_signin", {"value": True, "updated": 0, "updated_by": "owner@example.com"})
    store.append("access_requests", {"email": "old@example.com", "ip": "1.1.1.1", "ts": 0})
    before = UserStore(store).upsert_by_email("friend@example.com")

    assert "open_signin" not in client.get("/api/status").json()["features"]
    r = client.post("/api/auth/request", json={"email": "Jason@Example.com"})
    assert r.json() == {"ok": True, "sent": "paste"} and "fp_session" not in r.cookies
    assert client.get("/api/me").status_code == 401  # nothing until the link is clicked
    assert UserStore(store).by_email("jason@example.com") is None
    _login(client, "jason@example.com")
    me = client.get("/api/me").json()
    assert me["email"] == "jason@example.com" and me["role"] == "friend" and me["plan"] == "free"

    client.cookies.clear()
    _login(client, "friend@example.com")
    assert client.get("/api/me").json()["user_id"] == before["user_id"]

    client.cookies.clear()
    _login(client, "owner@example.com")
    assert client.get("/api/me").json()["role"] == "owner"
    for path in ("/api/admin/allowlist", "/api/admin/requests"):
        assert client.get(path).status_code == 404
    assert client.post("/api/admin/flags/open_signin", json={"enabled": True}).status_code == 404


def test_owner_email_is_required_to_start(monkeypatch):
    monkeypatch.setenv("FULLPOD_OWNER_EMAIL", "")
    with pytest.raises(RuntimeError, match="FULLPOD_OWNER_EMAIL"):
        make_app()


def test_network_store_without_secret_refuses_to_start(monkeypatch, tmp_path):
    """A shared database with a key generated onto one machine's disk signs
    everyone out on a restore or a second machine: refuse instead."""
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path))
    monkeypatch.delenv("FULLPOD_SECRET")
    monkeypatch.setenv("FULLPOD_DB_URL", "postgresql://fullpod@db.invalid/fullpod")
    reset_secret_cache()
    try:
        with pytest.raises(RuntimeError, match="FULLPOD_SECRET is required when FULLPOD_DB_URL is a network store"):
            make_app()
        assert not (tmp_path / "secret").exists()
    finally:
        reset_secret_cache()


def test_sqlite_store_without_secret_generates_one(monkeypatch, tmp_path):
    """The default, and an explicit sqlite:/// URL (tests, local dev): the key
    lives on the same disk as the accounts, so it is generated and kept."""
    from fullpod_server.auth import secret

    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path))
    monkeypatch.delenv("FULLPOD_SECRET")
    try:
        for url in (None, f"sqlite:///{tmp_path / 'fullpod.sqlite3'}"):
            if url:
                monkeypatch.setenv("FULLPOD_DB_URL", url)
            else:
                monkeypatch.delenv("FULLPOD_DB_URL")
            reset_secret_cache()
            key = secret()
            assert key and (tmp_path / "secret").read_text().strip().encode() == key
    finally:
        reset_secret_cache()


def test_expired_link_redirects_to_login(client):
    r = client.get("/auth/verify?token=bogus", follow_redirects=False)
    assert r.status_code == 302 and "error=expired" in r.headers["location"]


def test_owner_row_and_touch(tmp_path, monkeypatch):
    monkeypatch.setenv("FULLPOD_SECRET", "s")
    reset_secret_cache()
    db = SqliteStore(tmp_path / "db.sqlite3")
    users = UserStore(db)
    o = users.ensure_owner()
    assert o["user_id"] == "owner" and o["role"] == "owner"
    t0 = time.time()
    users.touch(users.get("owner"))
    assert (users.get("owner").get("last_seen") or 0) >= t0 - 1
    reset_secret_cache()


def test_free_plan_gets_xmage_ai_only(client, monkeypatch):
    _login(client, "friend@example.com")
    me = client.get("/api/me").json()
    assert me["plan"] == "free" and me["llm_allowed"] is False
    # LLM seats are refused for the free plan; CPU games work.
    r = client.post("/api/games", json={"opponents": [{"cpu": False}]})
    assert r.status_code == 403 and "paid plan" in r.json()["detail"]
    t = client.post("/api/tables", json={"name": "F"}).json()
    assert client.post(f"/api/tables/{t['code']}/ai", json={"cpu": False}).status_code == 403
    assert (
        client.post(f"/api/tables/{t['code']}/ai", json={}).json()["seats"][1]["kind"] == "cpu"
    )  # default = free plan's option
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
    # pro is still bounded by the per-user budget (no spend yet → allowed past the plan gate; scripted game)
    assert client.post("/api/games", json={"opponents": [{"cpu": False}]}).status_code == 200


def test_resend_sender_sends_user_agent_and_surfaces_error_body(monkeypatch):
    """Cloudflare fronts api.resend.com and 403s urllib's default UA from
    datacenter IPs with an opaque body; we must send our own UA and keep the
    body in the error."""
    import io
    import urllib.error
    import urllib.request

    seen = {}

    def fake_urlopen(req, timeout=0):
        seen["ua"] = req.get_header("User-agent")
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, io.BytesIO(b"error code: 1010\n"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    sender = ResendSender("re_x", "Full Pod <login@example.com>")
    with pytest.raises(RuntimeError, match="HTTP 403.*1010"):
        sender.send("a@example.com", "https://x/auth/verify?token=t")
    assert seen["ua"].startswith("fullpod-server/")


def test_password_hash_round_trip(secret_env):
    from fullpod_server.auth import check_password, hash_password

    stored = hash_password("hunter2hunter2")
    assert stored.startswith("scrypt$")
    assert check_password("hunter2hunter2", stored)
    assert not check_password("wrong-password", stored)
    assert not check_password("", stored)
    assert not check_password("hunter2hunter2", None)
    assert not check_password("hunter2hunter2", "garbage")
    # Same password, different salt -> different hash.
    assert hash_password("hunter2hunter2") != stored


def test_password_signin_set_change_and_clear(client):
    # No password yet: password sign-in fails uniformly.
    r = client.post("/api/auth/password", json={"email": "friend@example.com", "password": "irrelevant"})
    assert r.status_code == 401

    # Sign in with a magic link (the account-creation path), set a password.
    _login(client, "friend@example.com")
    assert client.get("/api/me").json()["has_password"] is False
    assert client.post("/api/me/password", json={"password": "short"}).status_code == 400
    assert client.post("/api/me/password", json={"password": "long-enough-pw"}).json()["has_password"]
    assert client.get("/api/me").json()["has_password"] is True

    # Password sign-in works from a clean jar; wrong password doesn't.
    client.cookies.clear()
    assert (
        client.post("/api/auth/password", json={"email": "friend@example.com", "password": "nope-nope"}).status_code
        == 401
    )
    r = client.post("/api/auth/password", json={"email": "friend@example.com", "password": "long-enough-pw"})
    assert r.status_code == 200 and "fp_session" in client.cookies
    assert client.get("/api/me").json()["email"] == "friend@example.com"

    # Changing or clearing requires the current password.
    assert client.post("/api/me/password", json={"password": "another-long-pw"}).status_code == 403
    assert (
        client.post("/api/me/password", json={"password": "another-long-pw", "current": "long-enough-pw"}).status_code
        == 200
    )
    assert not client.post("/api/me/password", json={"password": "", "current": "another-long-pw"}).json()[
        "has_password"
    ]
    client.cookies.clear()
    assert (
        client.post(
            "/api/auth/password", json={"email": "friend@example.com", "password": "another-long-pw"}
        ).status_code
        == 401
    )

    # The hash never leaves the server: not in /api/me, not in the admin table.
    _login(client, "owner@example.com")
    assert "password" not in client.get("/api/me").json()
    assert all("password" not in u for u in client.get("/api/admin/users").json()["users"])


def test_personal_access_tokens(tmp_path, monkeypatch):
    """A token is the account wherever the cookie is; shown once, hashed,
    revocable; a revoked or unknown one is simply signed out."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    with TestClient(make_app()) as client:
        uid = sign_in(client)
        r = client.post("/api/auth/tokens", json={"label": "ci"})
        assert r.status_code == 200, r.text
        raw, tid = r.json()["token"], r.json()["id"]
        assert raw.startswith("fp_") and "key" not in r.json()
        listed = client.get("/api/auth/tokens").json()["tokens"]
        assert [t["id"] for t in listed] == [tid] and listed[0]["label"] == "ci" and "key" not in listed[0]
        # Headless: a fresh client with no cookie, bearer only.
        h = {"Authorization": f"Bearer {raw}"}
        assert client.get("/api/me").status_code == 200
        me = TestClient(client.app).get("/api/me", headers=h).json()
        assert me["user_id"] == uid and me["role"] == "owner"
        assert TestClient(client.app).get("/api/decks", headers=h).status_code == 200
        assert TestClient(client.app).get("/api/decks").status_code == 401
        assert TestClient(client.app).get("/api/decks", headers={"Authorization": "Bearer fp_nope"}).status_code == 401
        # The game websocket too (client.py plays over it with a token).
        gid = TestClient(client.app).post("/api/games", json={}, headers=h).json()["game_id"]
        with TestClient(client.app).websocket_connect(f"/ws/games/{gid}", headers=h) as ws:
            assert json.loads(ws.receive_text())["type"] in ("event", "hello", "seat")
        TestClient(client.app).delete(f"/api/games/{gid}", headers=h)
        # A bearer header beats the cookie and a bad one doesn't fall back to it.
        assert client.get("/api/me", headers={"Authorization": "Bearer fp_nope"}).status_code == 401
        assert client.delete(f"/api/auth/tokens/{tid}").status_code == 200
        assert client.get("/api/auth/tokens").json()["tokens"] == []
        assert TestClient(client.app).get("/api/me", headers=h).status_code == 401
        assert client.delete(f"/api/auth/tokens/{tid}").status_code == 404


def test_an_account_holds_a_bounded_number_of_tokens(tmp_path, monkeypatch):
    """#130: a token is a stored row and a credential, so an account holds
    at most `MAX_TOKENS_PER_ACCOUNT` (409 past it). Revoking one deletes
    it, so revoke-and-mint can't grow the store either."""
    from fullpod_server.routes import auth as auth_routes

    monkeypatch.setattr(auth_routes, "MAX_TOKENS_PER_ACCOUNT", 3)
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    with TestClient(make_app()) as client:
        uid = sign_in(client, "tester@example.com")
        made = [client.post("/api/auth/tokens", json={"label": f"t{k}"}).json()["id"] for k in range(3)]
        over = client.post("/api/auth/tokens", json={"label": "one more"})
        assert over.status_code == 409 and "at most 3" in over.json()["detail"]
        store = client.app.state.services.tokens.store
        rows = lambda: [d for d in store.list("auth", where={"user_id": uid}) if d.get("key")]  # noqa: E731
        assert len(rows()) == 3
        for _ in range(5):
            assert client.delete(f"/api/auth/tokens/{made.pop()}").status_code == 200
            made.append(client.post("/api/auth/tokens", json={"label": "again"}).json()["id"])
        assert len(rows()) == 3 and len(client.get("/api/auth/tokens").json()["tokens"]) == 3


def test_one_read_of_the_person_per_request(tmp_path, monkeypatch):
    """The session middleware's read of the user row is the one the route's
    `Ident` (and `/api/me`) uses: on a store a network away every read is a
    round trip (#77). A bearer token is one read of the token, too."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    with TestClient(make_app()) as client:
        sign_in(client)
        raw = client.post("/api/auth/tokens", json={"label": "count"}).json()["token"]
        svc = client.app.state.services
        reads: list[str] = []
        for store in {id(svc.users.store): svc.users.store, id(svc.tokens.store): svc.tokens.store}.values():
            real = store.get
            monkeypatch.setattr(store, "get", lambda c, k, real=real: reads.append(c) or real(c, k))

        for path in ("/api/decks", "/api/me"):
            reads.clear()
            assert client.get(path).status_code == 200
            assert reads.count("users") == 1, (path, reads)
        reads.clear()
        bearer = TestClient(client.app).get("/api/decks", headers={"Authorization": f"Bearer {raw}"})
        assert bearer.status_code == 200
        assert reads.count("users") == 1 and reads.count("auth") == 1, reads


# ---- issue #115: sign-in that can't be turned against everyone ----


def _pending_link(email):
    from fullpod_server.storage import default_store

    return next(x["link"] for x in default_store().get("auth", "pending")["links"] if x["email"] == email)


def test_the_link_page_signs_in_only_on_a_same_site_post(client):
    """Login CSRF: opening the link (or any page loading it) only offers a
    button; a POST from another site is refused and leaves the token unburned."""
    client.post("/api/auth/request", json={"email": "friend@example.com"})
    link = _pending_link("friend@example.com")
    page = client.get(link, follow_redirects=False)
    assert page.status_code == 200 and 'method="post"' in page.text
    assert "fp_session" not in client.cookies and "frame-ancestors 'none'" in page.headers["content-security-policy"]
    for headers in ({}, {"origin": "https://evil.example"}, {"origin": "null"}, {"sec-fetch-site": "cross-site"}):
        r = client.post(link, headers=headers, follow_redirects=False)
        assert r.status_code == 403 and "fp_session" not in client.cookies, headers
    assert client.get(link, follow_redirects=False).status_code == 200  # still good
    r = client.post(link, headers={"sec-fetch-site": "same-origin"}, follow_redirects=False)
    assert r.status_code == 303 and "fp_session" in client.cookies
    assert client.get(link, follow_redirects=False).headers["location"].endswith("error=expired")  # burned


def test_rate_limits_live_in_the_store_and_refusals_leave_no_counter(tmp_path, monkeypatch, secret_env):
    """A restart (a new MagicLinks on the same store) keeps the counts; the
    IP limit is checked first, so a refused request writes nothing, and a
    counter is a fixed-size hash, never the address itself."""
    monkeypatch.setenv("FULLPOD_OWNER_EMAIL", "owner@example.com")
    db = SqliteStore(tmp_path / "db.sqlite3")
    links = MagicLinks(db, PasteSender(db))
    for i in range(20):
        assert not links.request(f"a{i}@example.com", "9.9.9.9").get("limited")
    restarted = MagicLinks(db, PasteSender(db))
    assert restarted.request("fresh@example.com", "9.9.9.9").get("limited")
    before = db.count("ratelimit")
    for i in range(50):
        restarted.request(f"{i}-{'x' * 200}@example.com", "9.9.9.9")
    assert db.count("ratelimit") == before
    assert all(len(d["id"]) == 64 and "example" not in json.dumps(d) for d in db.list("ratelimit"))


def test_rate_counters_are_swept_by_one_statement_and_never_by_a_request(tmp_path, monkeypatch, secret_env):
    """A hit is one read and one write, whatever the store holds: the sweep
    used to run inside a sign-in request, under the limiter's lock, one
    DELETE per expired counter (#121). Now the ops loop sweeps, in one
    statement, everything past the longest window."""
    db = SqliteStore(tmp_path / "db.sqlite3")
    links = MagicLinks(db, PasteSender(db))
    links.limited("pw:old@example.com", 10, 60)
    later = time.time() + 2 * 86400
    monkeypatch.setattr(time, "time", lambda: later)
    calls = []
    for name in ("list", "delete", "delete_older"):
        real = getattr(db, name)
        monkeypatch.setattr(db, name, lambda *a, _n=name, _r=real, **k: (calls.append(_n), _r(*a, **k))[1])
    links.limited("pw:new@example.com", 10, 60)
    assert calls == [] and db.count("ratelimit") == 2  # the request swept nothing
    assert links.rate.sweep() == 1 and calls == ["delete_older"]
    assert db.count("ratelimit") == 1  # the old one is gone, the new one kept
    with pytest.raises(ValueError):
        links.limited("x", 1, 2 * 86400)  # a window the sweep would cut short


def test_the_ops_loop_sweeps_rate_counters_once_an_hour(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from fullpod_server import ops

    swept = []
    svc = SimpleNamespace(links=SimpleNamespace(rate=SimpleNamespace(sweep=lambda: swept.append(1) or 0)))
    asyncio.run(ops._sweep_rate_counters(svc))
    assert swept == [1] and ops.RATE_SWEEP_INTERVAL_S >= 3600


def test_one_ipv6_slash_64_is_one_rate_bucket(client, monkeypatch):
    """Keyed on the whole address, one /64 (any VPS or home line) was 2**64
    buckets: link requests and password guesses were never limited (#121)."""
    monkeypatch.setenv("FLY_APP_NAME", "fullpod-test")
    for i in range(20):
        assert not _ask(client, i, **{"fly-client-ip": f"2001:db8:1:2::{i:x}"}).get("limited")
    assert _ask(client, 20, **{"fly-client-ip": "2001:db8:1:2:dead::1"}).get("limited")
    assert not _ask(client, 21, **{"fly-client-ip": "2001:db8:1:3::1"}).get("limited")  # another line
    statuses = [
        client.post(
            "/api/auth/password",
            json={"email": f"acct{i % 20}@example.net", "password": "guess"},
            headers={"fly-client-ip": f"2001:db8:9:9::1:{i:x}"},
        ).status_code
        for i in range(31)
    ]
    assert statuses[:30] == [401] * 30 and statuses[30] == 429

    from fullpod_server.deps import rate_key_ip

    assert rate_key_ip("2001:db8:1:2::1") == rate_key_ip("2001:db8:1:2:ffff::9") == "2001:db8:1:2::/64"
    assert rate_key_ip("2001:db8:1:3::1") != rate_key_ip("2001:db8:1:2::1")
    assert rate_key_ip("::ffff:203.0.113.5") == "203.0.113.5" and rate_key_ip("203.0.113.5") == "203.0.113.5"
    assert rate_key_ip("not-an-ip" * 20) == ("not-an-ip" * 20)[:64]


def test_a_couriered_link_never_follows_the_host_header(client, monkeypatch):
    """No mail provider and no FULLPOD_PUBLIC_URL (local dev, a self-hosted
    box): the pending link is a path the Admin page makes whole on its own
    address, so a forged Host can't put another site's link on it (#121)."""
    monkeypatch.delenv("FULLPOD_PUBLIC_URL", raising=False)
    client.post("/api/auth/request", json={"email": "friend@example.com"}, headers={"host": "evil.example"})
    link = _pending_link("friend@example.com")
    assert link.startswith("/auth/verify?token=") and "evil" not in link
    monkeypatch.setenv("FULLPOD_PUBLIC_URL", "https://pod.example/")
    client.post("/api/auth/request", json={"email": "other@example.com"}, headers={"host": "evil.example"})
    assert _pending_link("other@example.com").startswith("https://pod.example/auth/verify?token=")


def test_every_mail_counts_against_the_daily_cap_and_mail_to_the_owner_never_does(tmp_path, monkeypatch, secret_env):
    """A notice (a report's closing email) is a Resend mail like a link: it
    spends the same day's cap, and past the cap it is held; the owner's own
    link and notices go out whatever the count (#121)."""
    monkeypatch.setenv("FULLPOD_OWNER_EMAIL", "owner@example.com")
    monkeypatch.setenv("FULLPOD_PUBLIC_URL", "https://pod.example")
    monkeypatch.setenv("FULLPOD_MAIL_DAILY_CAP", "2")
    db = SqliteStore(tmp_path / "db.sqlite3")
    sent = []
    links = MagicLinks(db, ResendSender("re_x", "f", post=sent.append))
    assert links.sender.notify("a@example.com", "s", "t") is True
    assert links.request("b@example.com", "1.0.0.2")["sent"] == "resend"
    assert links.sender.notify("c@example.com", "s", "t") is False
    assert links.request("d@example.com", "1.0.0.4").get("limited")
    assert links.sender.notify("Owner@Example.com", "digest", "t") is True
    assert links.request("owner@example.com", "1.0.0.5")["sent"] == "resend"
    assert [m["to"][0].lower() for m in sent] == [
        "a@example.com",
        "b@example.com",
        "owner@example.com",
        "owner@example.com",
    ]


def test_sign_in_bodies_are_bounded(client):
    big = "x" * 100_000 + "@example.com"
    assert client.post("/api/auth/password", json={"email": big, "password": "p"}).status_code == 422
    assert client.post("/api/auth/password", json={"email": "a@example.com", "password": "p" * 2000}).status_code == 422
    assert client.post("/api/auth/request", json={"email": big}).status_code == 422


def _ask(client, i, **headers):
    return client.post("/api/auth/request", json={"email": f"p{i}@example.com"}, headers=headers).json()


def test_client_ip_is_fly_client_ip_on_fly_and_the_socket_peer_elsewhere(client, monkeypatch):
    """On Fly every request's socket peer is the proxy: keyed on it, 20 link
    requests would stop sign-in mail for everyone. Off Fly the header is the
    client's own word, so changing it doesn't buy a fresh bucket."""
    monkeypatch.setenv("FLY_APP_NAME", "fullpod-test")
    for i in range(20):
        assert not _ask(client, i, **{"fly-client-ip": "203.0.113.1"}).get("limited")
    assert _ask(client, 20, **{"fly-client-ip": "203.0.113.1"}).get("limited")
    assert not _ask(client, 21, **{"fly-client-ip": "203.0.113.2"}).get("limited")  # someone else
    monkeypatch.delenv("FLY_APP_NAME")
    for i in range(20):
        assert not _ask(client, 100 + i, **{"fly-client-ip": f"198.51.100.{i}"}).get("limited")
    assert _ask(client, 200, **{"fly-client-ip": "198.51.100.250"}).get("limited")


def test_emailed_links_never_come_from_the_host_header(tmp_path, monkeypatch, secret_env):
    monkeypatch.setenv("FULLPOD_OWNER_EMAIL", "owner@example.com")
    db = SqliteStore(tmp_path / "db.sqlite3")
    sent = []
    links = MagicLinks(db, ResendSender("re_x", "Full Pod <login@example.com>", post=sent.append))
    monkeypatch.setenv("FULLPOD_PUBLIC_URL", "https://pod.example")
    links.request("owner@example.com", "1.1.1.1")
    assert "https://pod.example/auth/verify?token=" in sent[-1]["text"] and "evil" not in sent[-1]["text"]
    monkeypatch.delenv("FULLPOD_PUBLIC_URL")
    with pytest.raises(RuntimeError):
        links.request("friend@example.com", "1.1.1.1")
    assert len(sent) == 1


def test_a_box_that_emails_links_needs_a_public_url_to_start(client, monkeypatch):
    import fullpod_server.app as appmod

    monkeypatch.setenv("RESEND_API_KEY", "re_x")
    monkeypatch.delenv("FULLPOD_PUBLIC_URL", raising=False)
    with pytest.raises(RuntimeError, match="FULLPOD_PUBLIC_URL"):
        appmod.create_app(engine=False)


def test_sign_in_mail_has_a_daily_cap_the_owner_is_outside_of(tmp_path, monkeypatch, secret_env):
    monkeypatch.setenv("FULLPOD_OWNER_EMAIL", "owner@example.com")
    monkeypatch.setenv("FULLPOD_PUBLIC_URL", "https://pod.example")
    monkeypatch.setenv("FULLPOD_MAIL_DAILY_CAP", "2")
    db = SqliteStore(tmp_path / "db.sqlite3")
    sent = []
    links = MagicLinks(db, ResendSender("re_x", "f", post=sent.append))
    assert links.request("a@example.com", "1.0.0.1")["sent"] == "resend"
    assert links.request("b@example.com", "1.0.0.2")["sent"] == "resend"
    assert links.request("c@example.com", "1.0.0.3").get("limited")
    assert links.request("owner@example.com", "1.0.0.4")["sent"] == "resend"
    assert [m["to"] for m in sent] == [["a@example.com"], ["b@example.com"], ["owner@example.com"]]


def test_password_sign_in_hashes_once_whether_or_not_the_account_exists(client, monkeypatch):
    """Only accounts with a password used to pay for scrypt, so the answer's
    timing told which addresses have one. Now every attempt pays once."""
    import hashlib

    import fullpod_server.auth as auth_mod

    UserStore().upsert_by_email("nopw@example.com")
    uid = UserStore().upsert_by_email("haspw@example.com")["user_id"]
    UserStore().set_password(uid, "correct horse battery")
    auth_mod._dummy_hash()  # built once, outside the count
    calls = []
    real = hashlib.scrypt

    def counting(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(auth_mod.hashlib, "scrypt", counting)
    for email in ("nobody@example.com", "nopw@example.com", "haspw@example.com"):
        calls.clear()
        r = client.post("/api/auth/password", json={"email": email, "password": "wrongwrong"})
        assert r.status_code == 401 and len(calls) == 1, email


def test_a_password_change_runs_its_scrypt_off_the_loop_and_is_limited(client, monkeypatch):
    """#125: every scrypt `POST /api/me/password` runs (checking `current`,
    hashing the new one) is off the event loop, as sign-in's is, so a flood
    of them never stalls the games; and an account gets 10 calls in 15
    minutes, refused before any scrypt, so a session is no unlimited guess at
    the current password."""
    import asyncio

    import fullpod_server.auth as auth_mod

    _login(client, "friend@example.com")
    real = auth_mod.hashlib.scrypt
    on_loop, calls = [], []

    def watching(*a, **k):
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            pass
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(auth_mod.hashlib, "scrypt", watching)
    assert client.post("/api/me/password", json={"password": "long-enough-pw"}).status_code == 200
    for _ in range(9):
        r = client.post("/api/me/password", json={"password": "guessed-pw", "current": "a-guess"})
        assert r.status_code == 403
    assert len(calls) == 10 and on_loop == []
    calls.clear()
    r = client.post("/api/me/password", json={"password": "guessed-pw", "current": "long-enough-pw"})
    assert r.status_code == 429 and calls == []
    # Another account has its own count.
    client.cookies.clear()
    _login(client, "other@example.com")
    assert client.post("/api/me/password", json={"password": "long-enough-pw"}).status_code == 200


def test_the_session_cookie_is_secure_whenever_the_public_url_is_https(client, monkeypatch):
    """#125: behind a proxy that ends TLS (Fly's) the request's own scheme is
    `http`, so the public URL's scheme decides `Secure` too."""
    uid = UserStore().upsert_by_email("cookie@example.com")["user_id"]
    UserStore().set_password(uid, "long-enough-pw")

    def cookie():
        r = client.post("/api/auth/password", json={"email": "cookie@example.com", "password": "long-enough-pw"})
        assert r.status_code == 200
        return r.headers["set-cookie"].lower()

    monkeypatch.delenv("FULLPOD_PUBLIC_URL", raising=False)
    assert "secure" not in cookie()  # plain http on a LAN mirror: a Secure cookie would never come back
    monkeypatch.setenv("FULLPOD_PUBLIC_URL", "https://pod.example")
    assert "; secure" in cookie()
