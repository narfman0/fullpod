"""Tables: model + HTTP flow with two people (two accounts) and a CPU seat."""

import json

import pytest
from helpers import index_games, make_app, sign_in
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from fullpod_server.storage import SqliteStore
from fullpod_server.tables import TableStore, public_view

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


def test_table_model(tmp_path):
    ts = TableStore(SqliteStore(tmp_path / "db.sqlite3"))
    t = ts.create("alice", "Alice", seats=3)
    assert len(t["code"]) == 6 and t["seats"][0]["seat"] == "P1" and t["status"] == "open"
    assert ts.can_start(t) == "need at least two seats"
    t = ts.join(t, "bob", "Bob")
    t = ts.join(t, "bob", "Bob")  # idempotent
    assert [s["seat"] for s in t["seats"]] == ["P1", "P2"]
    assert ts.can_start(t) == "everyone must be ready"
    t = ts.set_deck(t, "bob", {"kind": "random", "label": "Random precon"})
    t = ts.set_ready(t, "bob", True)
    t = ts.set_ready(t, "alice", True)
    assert ts.can_start(t) is None
    t = ts.add_ai(t, "alice", True, None)
    assert t["seats"][2]["kind"] == "cpu" and t["seats"][2]["ready"]
    with pytest.raises(AssertionError):
        ts.add_ai(t, "alice", True, None)  # full (size 3)
    with pytest.raises(AssertionError):
        ts.add_ai(t, "bob", True, None)  # not host
    v = public_view(t, "bob")
    assert v["seats"][1]["you"] and v["seats"][0]["is_host"] and v["seats"][1]["deck_label"] == "Random precon"
    assert v["seats"][0]["deck"] is None  # others' deck choices stay private
    assert not v["you_are_host"] and public_view(t, "alice")["you_are_host"]
    t = ts.remove_seat(t, "alice", "P3")
    assert len(t["seats"]) == 2
    assert ts.by_code(t["code"].lower())["table_id"] == t["table_id"]
    assert [x["table_id"] for x in ts.open_for("bob")] == [t["table_id"]]
    t = ts.leave(t, "alice")  # host leaves → bob hosts, seats renumbered
    assert t["host"] == "bob" and t["seats"][0]["seat"] == "P1"
    t = ts.leave(t, "bob")
    assert t["status"] == "done" and ts.by_code(t["code"]) is None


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
    from fullpod_server.auth import reset_secret_cache

    reset_secret_cache()
    import importlib

    import fullpod_server.card_data as cd
    import fullpod_server.decks as dk

    importlib.reload(cd)
    importlib.reload(dk)
    import fullpod_server.app as appmod

    importlib.reload(appmod)
    with TestClient(make_app()) as c:
        sign_in(c)  # the owner; tests switch to other accounts explicitly
        yield c
    reset_secret_cache()


def test_table_http_flow_two_people(client):
    # Person A (host) is the owner.
    a = client.get("/api/me").json()
    a_cookies = dict(client.cookies)
    t = client.post("/api/tables", json={"name": "Alice", "seats": 3}).json()
    code = t["code"]
    assert t["you_are_host"] and t["seats"][0]["name"] == "Alice"
    assert t["visibility"] == "private"  # a code is an invitation, not an announcement
    assert t["rules"] == {
        "free_mulligans": 1,
        "starting_player": "host",
        "chat": True,
        "cpu_speed": "quick",
    }  # defaults
    assert client.get("/api/tables").json()["tables"][0]["code"] == code

    # Person B on another browser, another account.
    client.cookies.clear()
    sign_in(client, "bob@example.com")
    b = client.get("/api/me").json()
    assert b["user_id"] != a["user_id"]
    v = client.post(f"/api/tables/{code}/join", json={"name": "Bob"}).json()
    assert [s["name"] for s in v["seats"]] == ["Alice", "Bob"] and v["seats"][1]["you"] and not v["you_are_host"]
    assert client.post(f"/api/tables/{code}/start").status_code == 403  # not host
    assert client.post(f"/api/tables/{code}/ai", json={"cpu": True}).status_code == 409  # not host
    v = client.post(f"/api/tables/{code}/seat", json={"deck": {"kind": "random"}}).json()
    assert v["seats"][1]["deck_label"] == "Random precon"
    v = client.post(f"/api/tables/{code}/ready", json={"ready": True}).json()
    assert v["seats"][1]["ready"]
    b_cookies = dict(client.cookies)

    # Bob can't set the rules; Alice can, and they are what the game is created with.
    assert (
        client.post(f"/api/tables/{code}/rules", json={"free_mulligans": 1, "starting_player": "roll"}).status_code
        == 409
    )

    # Back to A: add a CPU seat, ready up, start (scripted driver → a game with 2 human seats).
    client.cookies.clear()
    client.cookies.update(a_cookies)
    v = client.post(f"/api/tables/{code}/rules", json={"free_mulligans": 1, "starting_player": "roll"}).json()
    assert v["rules"] == {"free_mulligans": 1, "starting_player": "roll", "chat": True, "cpu_speed": "quick"}
    assert client.post(f"/api/tables/{code}/rules", json={"free_mulligans": 3}).status_code == 422
    v = client.post(f"/api/tables/{code}/rules", json={"starting_player": "coin", "chat": False}).json()
    # unknown → host
    assert v["rules"] == {"free_mulligans": 0, "starting_player": "host", "chat": False, "cpu_speed": "quick"}
    v = client.post(
        f"/api/tables/{code}/rules", json={"free_mulligans": 1, "starting_player": "roll", "cpu_speed": "normal"}
    ).json()
    assert v["rules"]["cpu_speed"] == "normal"
    v = client.post(f"/api/tables/{code}/ai", json={"cpu": True}).json()
    assert v["seats"][2]["kind"] == "cpu" and v["can_start"] == "everyone must be ready"
    assert client.post(f"/api/tables/{code}/start").status_code == 409
    client.post(f"/api/tables/{code}/ready", json={"ready": True})
    started = client.post(f"/api/tables/{code}/start").json()
    assert started["status"] == "playing" and started["game_id"]
    assert client.get(f"/api/tables/{code}").status_code == 200
    assert client.post(f"/api/tables/{code}/rules", json={"free_mulligans": 0}).status_code == 409  # started
    registry = client.app.state.services.registry  # the scripted driver keeps the registry's kwargs
    assert registry.get(started["game_id"]).driver.kw["rules"] == {
        "free_mulligans": 1,
        "starting_player": "roll",
        "chat": True,
        "cpu_speed": "normal",
    }
    assert client.get(f"/api/games/{started['game_id']}").json()["visibility"] == "private"  # the game follows
    # unknown code
    assert client.get("/api/tables/ZZZZZZ").status_code == 404

    # Both people can open the game socket; B is not the owner but sits at the table.
    with client.websocket_connect(f"/ws/games/{started['game_id']}") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "seat"
    client.cookies.clear()
    client.cookies.update(b_cookies)
    with client.websocket_connect(f"/ws/games/{started['game_id']}") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "seat"
    # A third person with the code: a private table seats nobody new after
    # the start and admits no watchers — the game is invisible to them.
    client.cookies.clear()
    sign_in(client, "carol@example.com")
    carol_cookies = dict(client.cookies)
    assert client.post(f"/api/tables/{code}/join", json={"name": "Carol"}).status_code == 409  # started
    assert client.post(f"/api/tables/{code}/watch").status_code == 403
    assert client.get(f"/api/games/{started['game_id']}").status_code == 404
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(f"/ws/games/{started['game_id']}") as ws:
        ws.receive_json()  # closed 4403: not your game
    # Only the host makes it public; then Carol watches: not seated, hands stripped, may open the socket.
    assert client.post(f"/api/tables/{code}/visibility", json={"visibility": "public"}).status_code == 403
    client.cookies.clear()
    client.cookies.update(a_cookies)
    assert client.post(f"/api/tables/{code}/visibility", json={"visibility": "loud"}).status_code == 400
    v = client.post(f"/api/tables/{code}/visibility", json={"visibility": "public"}).json()
    assert v["visibility"] == "public"
    assert client.get(f"/api/games/{started['game_id']}").json()["visibility"] == "public"
    client.cookies.clear()
    client.cookies.update(carol_cookies)
    w = client.post(f"/api/tables/{code}/watch")
    assert w.status_code == 200 and w.json()["game_id"] == started["game_id"]
    with client.websocket_connect(f"/ws/games/{started['game_id']}") as ws:
        assert ws.receive_json()["seat"] is None  # a spectator
    assert client.post(f"/api/games/{started['game_id']}/skip", json={"seat": "P2"}).status_code == 403  # not the host
    assert client.delete(f"/api/games/{started['game_id']}").status_code == 404  # watching is not touching
    # Made private again from the game side, the table follows and Carol is out.
    client.cookies.clear()
    client.cookies.update(a_cookies)
    assert (
        client.post(f"/api/games/{started['game_id']}/visibility", json={"visibility": "private"}).json()["visibility"]
        == "private"
    )
    assert client.get(f"/api/tables/{code}").json()["visibility"] == "private"
    client.cookies.clear()
    client.cookies.update(carol_cookies)
    assert client.post(f"/api/tables/{code}/watch").status_code == 403
    assert client.get(f"/api/games/{started['game_id']}").status_code == 404
    # The host skips Bob's pending decision (the scripted driver asks P2 right away).
    client.cookies.clear()
    client.cookies.update(a_cookies)
    assert client.post(f"/api/games/{started['game_id']}/skip", json={"seat": "You"}).status_code == 400  # not yourself
    r = client.post(f"/api/games/{started['game_id']}/skip", json={"seat": "P2"})
    assert r.status_code == 200
    client.cookies.clear()
    client.cookies.update(b_cookies)
    # The game ending closes the table: it leaves the lobby and its code stops answering.
    assert [t["code"] for t in client.get("/api/tables").json()["tables"]] == [code]
    client.delete(f"/api/games/{started['game_id']}")
    assert client.get("/api/tables").json()["tables"] == []
    assert client.get(f"/api/tables/{code}").status_code == 404


def test_invite_by_email_lands_on_the_table(client):
    t = client.post("/api/tables", json={"name": "Alice", "seats": 2}).json()
    r = client.post(f"/api/tables/{t['code']}/invite", json={"email": "Dana@Example.com"})
    assert r.status_code == 200 and r.json()["invited"] == "dana@example.com"
    links = client.get("/api/admin/pending-links").json()["links"]
    link = next(x["link"] for x in links if x["email"] == "dana@example.com")
    assert client.post(f"/api/tables/{t['code']}/invite", json={"email": "nope"}).status_code == 400
    # The link opens the confirm page; its button signs Dana in and lands on the table, not the lobby.
    path = link  # no FULLPOD_PUBLIC_URL: the server sends the path alone (#121)
    assert path.startswith("/auth/verify?token=")
    assert client.get(path, follow_redirects=False).status_code == 200
    v = client.post(path, headers={"sec-fetch-site": "same-origin"}, follow_redirects=False)
    assert v.status_code == 303 and v.headers["location"] == f"/#t/{t['code']}"
    assert client.get("/api/me").json()["email"] == "dana@example.com"


def _as(client, email):
    client.cookies.clear()
    return sign_in(client, email)


def _joinable(client):
    return client.get("/api/tables").json()["joinable"]


def test_an_invited_person_sees_the_table_and_joins_without_the_code(client):
    host = client.get("/api/me").json()["user_id"]
    bob = _as(client, "bob@example.com")
    _as(client, "eve@example.com")
    _as(client, None)
    code = client.post("/api/tables", json={"name": "Alice", "seats": 2}).json()["code"]
    assert client.post(f"/api/tables/{code}/invite/{host}").status_code == 400
    assert client.post(f"/api/tables/{code}/invite/nobody").status_code == 404
    v = client.post(f"/api/tables/{code}/invite/{bob}").json()
    assert [i["user_id"] for i in v["invited"]] == [bob]
    assert len(client.post(f"/api/tables/{code}/invite/{bob}").json()["invited"]) == 1  # idempotent
    assert _joinable(client) == []  # the host sits at it already

    # Eve has no relation to the host and no invitation: nothing listed, and
    # she can neither invite nor read who was invited.
    _as(client, "eve@example.com")
    assert _joinable(client) == []
    assert client.post(f"/api/tables/{code}/invite/{bob}").status_code == 403
    assert client.delete(f"/api/tables/{code}/invite/{bob}").status_code == 403
    assert client.get(f"/api/tables/{code}").json()["invited"] == []

    _as(client, "bob@example.com")
    assert _joinable(client) == [{"code": code, "host_name": "Alice", "seats": ["Alice"], "size": 2, "invited": True}]
    v = client.post(f"/api/tables/{code}/join", json={"name": "Bob"}).json()
    assert [s["name"] for s in v["seats"]] == ["Alice", "Bob"]
    assert _joinable(client) == []  # seated now

    # The host's list drops whoever sat down.
    _as(client, None)
    assert client.get(f"/api/tables/{code}").json()["invited"] == []


def test_a_withdrawn_invitation_and_a_full_table_are_not_listed(client):
    bob = _as(client, "bob@example.com")
    cara = _as(client, "cara@example.com")
    client.post("/api/me", json={"name": "cara"})  # accounts start nameless (#116)
    _as(client, None)
    code = client.post("/api/tables", json={"name": "Alice", "seats": 2}).json()["code"]
    client.post(f"/api/tables/{code}/invite/{bob}")
    client.post(f"/api/tables/{code}/invite/{cara}")
    assert client.delete(f"/api/tables/{code}/invite/{bob}").json()["invited"] == [{"user_id": cara, "name": "cara"}]
    _as(client, "bob@example.com")
    assert _joinable(client) == []
    client.post(f"/api/tables/{code}/join", json={"name": "Bob"})  # the code still seats him
    _as(client, "cara@example.com")
    assert _joinable(client) == []  # no seat left


def test_the_hosts_follow_lists_a_table_and_a_followers_does_not(client):
    """The relation is the host's: following a host shows a stranger nothing
    of theirs, so a private table is not found by following its host."""
    host = client.get("/api/me").json()["user_id"]
    bob = _as(client, "bob@example.com")
    eve = _as(client, "eve@example.com")
    assert client.post(f"/api/users/{host}/follow").status_code == 200  # Eve follows the host
    _as(client, None)
    client.post(f"/api/users/{bob}/follow")  # the host follows Bob
    code = client.post("/api/tables", json={"name": "Alice", "seats": 3}).json()["code"]
    _as(client, "eve@example.com")
    assert _joinable(client) == []
    _as(client, "bob@example.com")
    assert [(t["code"], t["invited"]) for t in _joinable(client)] == [(code, False)]
    assert eve != bob


def test_people_who_played_together_see_each_others_open_tables(client):
    host = client.get("/api/me").json()["user_id"]
    bob = _as(client, "bob@example.com")
    _as(client, "eve@example.com")
    games = client.app.state.services.data_dir
    d = games / "g-together"
    d.mkdir(parents=True)
    created = {
        "players": ["You", "P2"],
        "seat_labels": {"You": "Alice", "P2": "Bob"},
        "owner": host,
        "seat_people": {"You": host, "P2": bob},
        "human_seats": ["You", "P2"],
        "visibility": "private",
        "seed": 1,
    }
    events = [
        {"seq": 0, "ts": 100.0, "type": "game.created", "data": created},
        {"seq": 1, "ts": 200.0, "type": "game.finished", "data": {"result": "over", "winner": "You"}},
    ]
    (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    index_games(client)
    _as(client, None)
    code = client.post("/api/tables", json={"name": "Alice", "seats": 2}).json()["code"]
    _as(client, "bob@example.com")
    assert [t["code"] for t in _joinable(client)] == [code]
    _as(client, "eve@example.com")
    assert _joinable(client) == []


def test_idle_open_tables_are_swept(tmp_path):
    from fullpod_server.storage import SqliteStore
    from fullpod_server.tables import TableStore

    store = TableStore(SqliteStore(tmp_path / "t.sqlite3"))
    old = store.create("u1", "Ann", 2)
    fresh = store.create("u2", "Bob", 2)
    old["updated"] = 1_000_000
    store.store.put("tables", old["table_id"], old)  # backdate without touching `updated`
    assert store.sweep_idle(idle_s=3600, now=1_000_000 + 7200) == 1
    assert store.by_code(old["code"]) is None and store.by_code(fresh["code"]) is not None
    assert store.sweep_idle(idle_s=3600, now=1_000_000 + 7200) == 0


def test_table_qr_svg(client):
    client.get("/api/me")
    t = client.post("/api/tables", json={"name": "Q"}).json()
    r = client.get(f"/api/tables/{t['code']}/qr.svg")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml") and b"<svg" in r.content
    assert client.get("/api/tables/ZZZZZZ/qr.svg").status_code == 404


@pytest.mark.parametrize(
    ("spec", "status"),
    [
        ({"kind": "precon", "precon_id": "no-such-precon"}, 404),
        ({"kind": "ai_deck", "ai_deck_id": "no-such-deck"}, 404),
        ({"kind": "bracket", "bracket": 5}, 409),  # no golden or generated deck at 5, and nothing generates
    ],
)
def test_table_start_resolves_ai_decks_like_game_creation(client, monkeypatch, spec, status):
    """One resolver for both paths: a table start must fail the same way `POST
    /api/games` does for a missing precon / AI deck / empty bracket — never
    quietly seat a random precon instead."""
    direct = client.post("/api/games", json={"opponents": [{**spec, "cpu": True}]})
    assert direct.status_code == status, direct.text
    t = client.post("/api/tables", json={"name": "Host"}).json()
    code = t["code"]
    client.post(f"/api/tables/{code}/ai", json={"cpu": True, "deck": spec})
    client.post(f"/api/tables/{code}/ready", json={"ready": True})
    via_table = client.post(f"/api/tables/{code}/start")
    assert via_table.status_code == status, via_table.text
    assert via_table.json()["detail"] == direct.json()["detail"]
    assert client.get(f"/api/tables/{code}").json()["status"] == "open"  # still startable after a fix


def test_a_table_seat_refuses_a_deck_with_no_commander(client):
    """Seating a commanderless deck fails at the pick, not at start: a pod is
    Commander too (reports f99f3bc05f / d85d02cf79)."""
    deck_id = client.post(
        "/api/decks", json={"name": "No commander", "commanders": [], "mainboard": [{"name": "Sol Ring", "count": 1}]}
    ).json()["deck_id"]
    code = client.post("/api/tables", json={"name": "Host"}).json()["code"]
    r = client.post(f"/api/tables/{code}/seat", json={"deck": {"kind": "deck", "deck_id": deck_id}})
    assert r.status_code == 422
    assert "no commander" in r.json()["detail"].lower()


def test_the_host_seats_an_ai_on_one_of_their_own_decks(client):
    """`POST /api/tables/{code}/ai {deck: {kind: deck, deck_id}}`: the host's
    own deck for an AI seat (docs/ai-opponents.md "Your own deck as the
    opponent's") — ownership and the commander checked at the pick, the seat
    labelled with the deck's name, and the start handing the driver that list
    with the deck's id, as `POST /api/games` does."""
    # The fixture's card pool is one card; a commander is what the check wants.
    mine = client.post(
        "/api/decks",
        json={
            "name": "Mine",
            "commanders": [{"name": "Sol Ring", "count": 1}],
            "mainboard": [{"name": "Sol Ring", "count": 1}],
        },
    ).json()
    code = client.post("/api/tables", json={"name": "Host"}).json()["code"]
    v = client.post(f"/api/tables/{code}/ai", json={"cpu": True, "deck": {"kind": "deck", "deck_id": mine["deck_id"]}})
    assert v.status_code == 200, v.text
    ai = next(s for s in v.json()["seats"] if s["kind"] == "cpu")
    assert ai["deck_label"] == "Mine" and ai["deck"] == {"kind": "deck", "deck_id": mine["deck_id"], "label": "Mine"}
    # Not a deck of the host's, or one with no commander: refused at the pick.
    assert (
        client.post(
            f"/api/tables/{code}/ai", json={"cpu": True, "deck": {"kind": "deck", "deck_id": "nope"}}
        ).status_code
        == 404
    )
    none = client.post(
        "/api/decks", json={"name": "No commander", "commanders": [], "mainboard": [{"name": "Sol Ring", "count": 1}]}
    ).json()["deck_id"]
    assert (
        client.post(f"/api/tables/{code}/ai", json={"cpu": True, "deck": {"kind": "deck", "deck_id": none}}).status_code
        == 422
    )
    client.post(f"/api/tables/{code}/ready", json={"ready": True})
    started = client.post(f"/api/tables/{code}/start")
    assert started.status_code == 200, started.text
    spec = client.app.state.registry.get(started.json()["game_id"]).driver.kw["ai_decks"][0]
    assert spec["deck_id"] == mine["deck_id"] and spec["name"] == "Mine"


def test_a_table_start_gates_its_llm_seats_as_a_new_game(client, monkeypatch):
    """#125: the start asks what `POST /api/games` asks, not only what was
    asked when each seat was added: `require_llm` again (a host whose access
    has gone since — here the owner-only switch — starts no pilot), and an LLM
    seat on the host's own deck with no plan written or cached is priced and
    counted as one of the host's hourly generations, as the plan it makes the
    driver write is the host's."""
    from fullpod_server.auth import UserStore
    from fullpod_server.credits import credits
    from fullpod_server.flags import FlagStore

    monkeypatch.setattr("fullpod_server.credits._CREDITS", None)
    monkeypatch.setattr("fullpod_server.usage._LEDGER", None)
    monkeypatch.setenv("FULLPOD_SIGNUP_CREDIT_USD", "0")
    monkeypatch.setenv("FULLPOD_MONTHLY_CREDIT_USD", "0")
    client.app.state.services.user_generations_per_hour = 1
    host = sign_in(client, "table-host@example.com")
    UserStore().set_plan(host, "pro")
    credits().grant(host, 1.0, by="owner")

    def deck(n):
        body = {"name": f"Mine {n}", "commanders": [{"name": "Sol Ring", "count": 1}]}
        body["mainboard"] = [{"name": "Sol Ring", "count": n}]
        return client.post("/api/decks", json=body).json()["deck_id"]

    def table(ai_deck=None):
        code = client.post("/api/tables", json={"name": "Host"}).json()["code"]
        v = client.post(f"/api/tables/{code}/ai", json={"cpu": False, **({"deck": ai_deck} if ai_deck else {})})
        assert v.status_code == 200, v.text
        client.post(f"/api/tables/{code}/ready", json={"ready": True})
        return code

    first, second = table({"kind": "deck", "deck_id": deck(1)}), table({"kind": "deck", "deck_id": deck(2)})
    assert client.post(f"/api/tables/{first}/start").status_code == 200
    r = client.post(f"/api/tables/{second}/start")
    assert r.status_code == 429 and "gameplans in an hour" in r.json()["detail"]
    assert client.get(f"/api/tables/{second}").json()["status"] == "open"

    code = table()  # a random precon: its reviewed plan comes with it
    FlagStore().set("llm_owner_only", True, by="test")
    try:
        r = client.post(f"/api/tables/{code}/start")
        assert r.status_code == 403 and "switched off" in r.json()["detail"]
    finally:
        FlagStore().set("llm_owner_only", False, by="test")
    assert client.post(f"/api/tables/{code}/start").status_code == 200


def test_the_ops_loop_looks_for_idle_tables_once_a_minute_not_every_tick(tmp_path, monkeypatch):
    import asyncio

    from helpers import make_app
    from starlette.testclient import TestClient

    from fullpod_server import ops

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr(ops, "OPS_INTERVAL_S", 0.01)
    monkeypatch.setattr(ops, "DIGEST_HOUR", "")
    sweeps = []
    app = make_app()
    real = app.state.services.tables.sweep_idle
    monkeypatch.setattr(app.state.services.tables, "sweep_idle", lambda *a, **k: sweeps.append(1) or real(*a, **k))
    with TestClient(app):
        asyncio.run(asyncio.sleep(0))  # no-op: the loop runs on the app's own thread
        import time

        time.sleep(0.4)  # ~40 ticks
    assert len(sweeps) == 1


class _GuestAsked:
    """A two-person table whose driver asks the guest (P2) to block, then
    whether the host may undo — the consent question exactly as
    `seat_loop.table_allows_undo` asks it — and records what came back."""

    def __init__(self, stream, router, **kw):
        self.stream, self.router, self.kw = stream, router, kw
        self.answers: list[str] = []

    async def run(self):
        import asyncio

        from fullpod_server.decisions import DecisionOption
        from fullpod_server.seat_loop import UNDO_ALLOW, UNDO_DENY

        guests = self.kw.get("guests") or []
        await self.stream.append(
            "game.created",
            {
                "players": ["You", "P2"],
                "owner": self.kw.get("owner"),
                "seat_people": {"You": self.kw.get("host_person"), "P2": guests[0]["person"]},
                "human_seats": ["You", "P2"],
            },
        )
        blockers = [DecisionOption("b1", "Block with the Wall"), DecisionOption("no", "No blocks")]
        self.answers.append(await self.router.ask("P2", "Declare blockers", blockers, meta={"kind": "blockers"}))
        self.answers.append(
            await self.router.ask(
                "P2",
                "Alice wants to undo to the start of this turn — allow it?",
                [DecisionOption(UNDO_ALLOW, "Allow"), DecisionOption(UNDO_DENY, "Deny")],
                meta={"kind": "confirm", "undo_request": True},
                default=UNDO_DENY,
            )
        )
        await asyncio.sleep(3600)


def _answered(game, n):
    import time

    for _ in range(250):
        if len(game.driver.answers) >= n:
            return game.driver.answers
        time.sleep(0.02)
    raise AssertionError(f"only {game.driver.answers} answered")


def test_the_host_skips_only_an_idle_seat_and_never_allows_an_undo_for_it(client):
    """#123: Skip is the server's idle check, not the client's — a guest's
    question the moment it is asked is theirs (409), one sat on past
    FULLPOD_IDLE_SEAT_S is the host's to skip — and a skipped undo consent
    is Deny, never the first option, Allow."""
    import time

    from fullpod_server.seat_loop import UNDO_DENY

    svc = client.app.state.services
    svc.registry.driver_factory = _GuestAsked
    _as(client, "alice@example.com")  # a host who is not the box owner
    host_cookies = dict(client.cookies)
    code = client.post("/api/tables", json={"name": "Alice", "seats": 2}).json()["code"]
    _as(client, "bob@example.com")
    client.post(f"/api/tables/{code}/join", json={"name": "Bob"})
    client.post(f"/api/tables/{code}/ready", json={"ready": True})
    client.cookies.clear()
    client.cookies.update(host_cookies)
    client.post(f"/api/tables/{code}/ready", json={"ready": True})
    gid = client.post(f"/api/tables/{code}/start").json()["game_id"]
    game = svc.registry.get(gid)
    for _ in range(250):
        if any(e.type == "decision.requested" and e.seat == "P2" for e in game.stream.snapshot()):
            break
        time.sleep(0.02)

    r = client.post(f"/api/games/{gid}/skip", json={"seat": "P2"})
    assert r.status_code == 409, r.text  # asked a moment ago, under the 300 s default
    time.sleep(0.1)
    assert game.driver.answers == []

    svc.idle_seat_s = 0.2
    time.sleep(0.3)
    r = client.post(f"/api/games/{gid}/skip", json={"seat": "P2"})
    assert r.status_code == 200 and len(r.json()["skipped"]) == 1, r.text
    assert _answered(game, 1) == ["no"]

    svc.idle_seat_s = 0
    for _ in range(250):
        r = client.post(f"/api/games/{gid}/skip", json={"seat": "P2"})
        if r.status_code == 200 and r.json()["skipped"]:
            break
        time.sleep(0.02)
    assert _answered(game, 2)[1] == UNDO_DENY


def test_one_account_holds_three_open_tables_and_opens_a_few_an_hour(client, monkeypatch):
    """#132: one account opened tables without a cap or a rate limit, and
    every lobby read them. A host holds at most `MAX_OPEN_TABLES` open (a
    4th is 409) and opens at most `TABLES_PER_HOUR`; the owner neither."""
    _as(client, "mallory@example.com")
    codes = [client.post("/api/tables", json={"name": "M"}).json()["code"] for _ in range(3)]
    r = client.post("/api/tables", json={"name": "M"})
    assert r.status_code == 409 and "3 open tables" in r.json()["detail"]
    assert client.post(f"/api/tables/{codes[0]}/leave").status_code == 200  # closes it: the host was alone
    assert client.post("/api/tables", json={"name": "M"}).status_code == 200
    monkeypatch.setattr("fullpod_server.routes.tables.TABLES_PER_HOUR", 5)
    for code in codes[1:]:
        client.post(f"/api/tables/{code}/leave")
    assert client.post("/api/tables", json={"name": "M"}).status_code == 200  # the hour's 5th
    assert client.post("/api/tables", json={"name": "M"}).status_code == 429
    _as(client, None)
    assert all(client.post("/api/tables", json={"name": "O"}).status_code == 200 for _ in range(6))


def test_an_invite_is_for_someone_the_host_knows_and_is_capped(client, monkeypatch):
    """#132: any account could invite any account id, putting its tables on a
    stranger's Play tab. The host must follow the invitee or have played
    with them, a table asks at most `MAX_INVITES_PER_TABLE` people, and a
    host sends at most `INVITES_PER_HOUR` invites."""
    bob = _as(client, "bob@example.com")
    cara = _as(client, "cara@example.com")
    dan = _as(client, "dan@example.com")
    _as(client, "mallory@example.com")
    code = client.post("/api/tables", json={"name": "M", "seats": 4}).json()["code"]
    r = client.post(f"/api/tables/{code}/invite/{bob}")
    assert r.status_code == 403 and "follow or have played" in r.json()["detail"]
    _as(client, "bob@example.com")
    assert _joinable(client) == []
    _as(client, "mallory@example.com")
    for who in (bob, cara, dan):
        client.post(f"/api/users/{who}/follow")
    assert client.post(f"/api/tables/{code}/invite/{bob}").status_code == 200
    assert client.post(f"/api/tables/{code}/invite/{bob}").status_code == 200  # again: idempotent, free
    monkeypatch.setattr("fullpod_server.tables.MAX_INVITES_PER_TABLE", 2)
    assert client.post(f"/api/tables/{code}/invite/{cara}").status_code == 200
    r = client.post(f"/api/tables/{code}/invite/{dan}")
    assert r.status_code == 409 and "at most 2" in r.json()["detail"]
    monkeypatch.setattr("fullpod_server.routes.tables.INVITES_PER_HOUR", 4)
    client.delete(f"/api/tables/{code}/invite/{cara}")
    assert client.post(f"/api/tables/{code}/invite/{dan}").status_code == 200  # the 4th asked this hour
    client.delete(f"/api/tables/{code}/invite/{dan}")
    assert client.post(f"/api/tables/{code}/invite/{cara}").status_code == 429
    # what a friend still gets: the invited table on their Play tab
    _as(client, "bob@example.com")
    assert [(t["code"], t["invited"]) for t in _joinable(client)] == [(code, True)]


def test_a_lobby_reads_only_the_tables_it_may_join(client, monkeypatch):
    """#132: every lobby load listed every open table on the box and asked
    the store `is_following` once per table, on the event loop. It asks for
    the tables of its invites and of the hosts it knows, filtered in the
    store, and nothing per table."""
    from fullpod_server.social import FollowStore
    from fullpod_server.storage import default_store

    bob = _as(client, "bob@example.com")
    for i in range(12):  # strangers' tables
        _as(client, f"host{i}@example.com")
        client.post("/api/tables", json={"name": f"H{i}", "seats": 3})
    _as(client, "friend@example.com")
    client.post(f"/api/users/{bob}/follow")
    code = client.post("/api/tables", json={"name": "F", "seats": 3}).json()["code"]
    store = default_store()
    wheres = []
    real = store.list

    def listing(collection, where=None):
        if collection == "tables":
            wheres.append(dict(where or {}))
        return real(collection, where)

    monkeypatch.setattr(store, "list", listing)
    gets = {"n": 0}
    real_is = FollowStore.is_following

    def is_following(self, a, b):
        gets["n"] += 1
        return real_is(self, a, b)

    monkeypatch.setattr(FollowStore, "is_following", is_following)
    _as(client, "bob@example.com")
    assert [t["code"] for t in _joinable(client)] == [code]
    assert gets["n"] == 0 and wheres
    assert all({"people", "invited_ids", "host"} & set(w) for w in wheres), wheres


def test_open_tables_from_before_the_lobby_ids_are_backfilled_and_closed_ones_pruned(tmp_path):
    from fullpod_server.storage import SqliteStore
    from fullpod_server.tables import TableStore

    store = TableStore(SqliteStore(tmp_path / "t.sqlite3"))
    t = store.create("u1", "Ann", 3)
    t = store.invite(t, "u1", "u2", "Bo")
    legacy = {k: v for k, v in t.items() if k not in ("people", "invited_ids")}
    store.store.put("tables", t["table_id"], legacy)
    assert store.open_to("u2") == [] and store.open_for("u1") == []
    assert store.backfill_ids() == 1 and store.backfill_ids() == 0
    assert [x["table_id"] for x in store.open_to("u2")] == [t["table_id"]]
    assert [x["table_id"] for x in store.open_for("u1")] == [t["table_id"]]
    done = store.mark_done(store.create("u3", "Cy", 2))
    assert store.prune_done(keep_s=3600, now=done["updated"] + 60) == 0
    assert store.prune_done(keep_s=3600, now=done["updated"] + 7200) == 1
    assert store.get(done["table_id"]) is None and store.get(t["table_id"]) is not None


def test_tables_opened_at_once_still_stop_at_the_cap(client):
    """The count and the create are one step per host: sent together, a
    host's creates can't all pass the count before any is written."""
    from concurrent.futures import ThreadPoolExecutor

    _as(client, "mallory@example.com")
    with ThreadPoolExecutor(12) as pool:
        codes = list(pool.map(lambda _: client.post("/api/tables", json={"name": "M"}).status_code, range(12)))
    assert sorted(codes) == [200] * 3 + [409] * 9
