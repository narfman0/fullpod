"""Following and other people's histories (docs/share-replays.md): the
visibility matrix for `GET /api/users/{id}/games`, follow idempotence,
search, and the hide switch."""

import json

import pytest
from helpers import index_games, make_app, sign_in
from starlette.testclient import TestClient
from test_api import client  # noqa: F401 — the app with its own home and card index

from fullpod_server.auth import UserStore
from fullpod_server.social import FollowStore, listed_for
from fullpod_server.storage import SqliteStore


def _game(data_dir, game_id, *, owner, seat_people, visibility="public", finished=True):
    d = data_dir / game_id
    d.mkdir(parents=True)
    players = list(seat_people) + ["AI-1"]
    events = [
        {
            "seq": 0,
            "ts": 100.0,
            "type": "game.created",
            "data": {
                "players": players,
                "seat_labels": {**{s: f"Person {s}" for s in seat_people}, "AI-1": "Rival"},
                "owner": owner,
                "seat_people": seat_people,
                "human_seats": list(seat_people),
                "visibility": visibility,
                "seed": 1,
            },
        },
        {"seq": 1, "ts": 101.0, "type": "engine.message", "data": {"text": "— Turn 3 (x) —"}},
    ]
    if finished:
        events.append({"seq": 2, "ts": 200.0, "type": "game.finished", "data": {"result": "over", "winner": "x"}})
    (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'people.sqlite3'}")
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path / "games")
    return tmp_path / "games"


def test_follow_store_is_idempotent(tmp_path):
    f = FollowStore(SqliteStore(tmp_path / "f.sqlite3"))
    assert f.follow("a", "b") and not f.follow("a", "b")
    assert f.is_following("a", "b") and not f.is_following("b", "a")
    f.follow("a", "c")
    assert f.following("a") == ["b", "c"] and f.following("b") == []
    assert f.unfollow("a", "b") and not f.unfollow("a", "b")
    assert f.following("a") == ["c"]


def test_listed_for_matrix():
    person = {"user_id": "p", "history_visibility": "public", "hidden_games": ["hid"]}
    private = {"user_id": "p", "history_visibility": "private"}
    pub = {"game_id": "g", "visibility": "public", "owner": "p", "seat_people": {"You": "p"}}
    priv = {**pub, "visibility": "private"}
    hid = {**pub, "game_id": "hid"}
    shared = {**priv, "seat_people": {"You": "p", "P2": "v"}}
    # the person and the owner: everything
    assert all(listed_for(g, person, "p", False) for g in (pub, priv, hid))
    assert all(listed_for(g, private, "own", True) for g in (pub, priv, hid))
    # a stranger or follower of a public account: public games, not private or hidden ones
    assert listed_for(pub, person, "v", False)
    assert not listed_for(priv, person, "v", False) and not listed_for(hid, person, "v", False)
    # ... but always the games they sat at themselves
    assert listed_for(shared, person, "v", False) and listed_for(shared, private, "v", False)
    # a private account lists nothing else
    assert not listed_for(pub, private, "v", False)


def test_people_api_follow_history_and_hide(app_env):
    games = app_env
    with TestClient(make_app()) as c:
        sign_in(c)
        users = UserStore()
        alice = users.upsert_by_email("alice@example.com")["user_id"]
        bob = users.upsert_by_email("bob@example.com")["user_id"]
        users.rename(alice, "Alice A")
        _game(games, "pub1", owner=alice, seat_people={"You": alice})
        _game(games, "priv1", owner=alice, seat_people={"You": alice}, visibility="private")
        _game(games, "shared", owner=alice, seat_people={"You": alice, "P2": bob}, visibility="private")
        _game(games, "hidden1", owner=alice, seat_people={"You": alice})
        index_games(c)

        # Bob: search, follow (idempotent), unfollow
        sign_in(c, "bob@example.com")
        assert c.get("/api/people/search?q=ali").json()["people"][0] == {
            "user_id": alice,
            "name": "Alice A",
            "history_visibility": "public",
            "following": False,
        }
        assert c.get("/api/people/search?q=").json()["people"] == []
        assert c.post(f"/api/users/{bob}/follow").status_code == 400
        assert c.post("/api/users/nobody/follow").status_code == 404
        assert c.post(f"/api/users/{alice}/follow").json() == {"user_id": alice, "following": True}
        assert c.post(f"/api/users/{alice}/follow").json()["following"] is True
        people = c.get("/api/people").json()
        assert [p["user_id"] for p in people["following"]] == [alice]
        assert [p["user_id"] for p in people["played_with"]] == [alice]  # from the shared game's seats
        assert people["following"][0]["following"] is True

        # Alice hides one game; her own History marks it, others don't see it
        sign_in(c, "alice@example.com")
        assert c.post("/api/games/hidden1/hide", json={"hidden": True}).json() == {"game_id": "hidden1", "hidden": True}
        assert c.post("/api/games/nope/hide", json={"hidden": True}).status_code == 404
        mine = {g["game_id"]: g for g in c.get("/api/games").json()["games"]}
        assert mine["hidden1"]["hidden"] is True and mine["pub1"]["hidden"] is False
        own_view = c.get(f"/api/users/{alice}/games").json()
        assert {g["game_id"] for g in own_view["games"]} == {"pub1", "priv1", "shared", "hidden1"}
        assert own_view["visibility"] == "public" and own_view["user"]["name"] == "Alice A"

        # Bob (a follower): Alice's public games + the private one he sat at; not priv1, not hidden1
        sign_in(c, "bob@example.com")
        seen = c.get(f"/api/users/{alice}/games").json()
        assert {g["game_id"] for g in seen["games"]} == {"pub1", "shared"}
        assert "hidden" not in seen["games"][0]
        # a stranger sees the same minus the shared game
        users.upsert_by_email("carol@example.com")
        sign_in(c, "carol@example.com")
        assert {g["game_id"] for g in c.get(f"/api/users/{alice}/games").json()["games"]} == {"pub1"}
        assert c.get("/api/users/nobody/games").status_code == 404

        # Alice goes private: nothing listed to Bob but the game he sat at; /api/me reports it
        sign_in(c, "alice@example.com")
        assert c.post("/api/me/history-visibility", json={"visibility": "secret"}).status_code == 400
        assert c.post("/api/me/history-visibility", json={"visibility": "private"}).json() == {
            "history_visibility": "private"
        }
        assert c.get("/api/me").json()["history_visibility"] == "private"
        sign_in(c, "bob@example.com")
        seen = c.get(f"/api/users/{alice}/games").json()
        assert seen["visibility"] == "private" and {g["game_id"] for g in seen["games"]} == {"shared"}
        # the owner still sees everything
        sign_in(c)
        assert len(c.get(f"/api/users/{alice}/games").json()["games"]) == 4
        # unfollow is idempotent too
        sign_in(c, "bob@example.com")
        assert c.delete(f"/api/users/{alice}/follow").json()["following"] is False
        assert c.delete(f"/api/users/{alice}/follow").json()["following"] is False
        assert c.get("/api/people").json()["following"] == []


def test_search_never_hands_out_an_email_local_part(client):  # noqa: F811
    """A new account has no display name until it picks one, and an older
    account still named after its email's local-part is not findable: search
    must not be a directory of email addresses."""
    c = client
    users = UserStore()
    fresh = users.upsert_by_email("jane.doe.private@example.com")
    assert fresh["name"] == ""  # nothing from the email
    old = users.upsert_by_email("older.account@example.com")
    users.rename(old["user_id"], "older.account")  # what sign-up used to give it
    named = users.upsert_by_email("named@example.com")
    users.rename(named["user_id"], "Dorothea")
    sign_in(c, "stranger@example.com")
    assert c.get("/api/me").json()["name"] == ""
    for q in ("e", "jane", "older", "private", "example"):
        found = c.get("/api/people/search", params={"q": q}).json()["people"]
        assert all(p["user_id"] != fresh["user_id"] and p["user_id"] != old["user_id"] for p in found), q
    assert [p["user_id"] for p in c.get("/api/people/search", params={"q": "e"}).json()["people"]] == [named["user_id"]]
    # a name the account picks is findable again
    users.rename(old["user_id"], "Old Hand")
    assert [p["name"] for p in c.get("/api/people/search", params={"q": "old"}).json()["people"]] == ["Old Hand"]


def test_searches_share_one_read_of_every_account(client, monkeypatch):  # noqa: F811
    """#132: every search read every account (`UserStore.list`) on the event
    loop. The names are read once per `SEARCH_TTL_S` and shared; a rename
    is seen at once."""
    users = UserStore()
    named = users.upsert_by_email("named@example.com")
    users.rename(named["user_id"], "Dorothea")
    sign_in(client, "stranger@example.com")
    reads = {"n": 0}
    real = UserStore.list

    def counting(self):
        reads["n"] += 1
        return real(self)

    monkeypatch.setattr(UserStore, "list", counting)
    for q in ("dor", "thea", "x", "Dorothea") * 10:
        client.get("/api/people/search", params={"q": q})
    assert reads["n"] == 1
    assert [p["name"] for p in client.get("/api/people/search", params={"q": "dor"}).json()["people"]] == ["Dorothea"]
    users.rename(named["user_id"], "Theodora")
    assert [p["name"] for p in client.get("/api/people/search", params={"q": "theo"}).json()["people"]] == ["Theodora"]
    assert reads["n"] == 2


def test_an_account_follows_at_most_so_many_people(client, monkeypatch):  # noqa: F811
    """#132: follows were uncapped, and the People tab reads every one."""
    monkeypatch.setattr("fullpod_server.routes.people.MAX_FOLLOWING", 2, raising=False)
    ids = [sign_in(client, f"p{i}@example.com") for i in range(3)]
    sign_in(client, "follower@example.com")
    assert [client.post(f"/api/users/{u}/follow").status_code for u in ids] == [200, 200, 409]
    assert client.post(f"/api/users/{ids[0]}/follow").status_code == 200  # already following: no change
    assert len(client.get("/api/people").json()["following"]) == 2
    client.delete(f"/api/users/{ids[0]}/follow")
    assert client.post(f"/api/users/{ids[2]}/follow").status_code == 200
