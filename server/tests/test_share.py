"""Signed-out replay reads (docs/share-replays.md "Share links"): a public game's
`/api/share/games/{id}` (+ /events, /board) work with no session cookie at
all; a private one 404s the same way it does for a stranger's account."""

import json
import os

import pytest
from helpers import make_app, sign_in
from starlette.testclient import TestClient

from fullpod_server import replay_cache
from fullpod_server.auth import UserStore
from fullpod_server.routes import share


def _game(data_dir, game_id, *, owner, seat_people, visibility="public", finished=True, extra=()):
    d = data_dir / game_id
    d.mkdir(parents=True)
    events = [
        {
            "seq": 0,
            "ts": 100.0,
            "type": "game.created",
            "data": {
                "players": [*seat_people, "AI-1"],
                "seat_labels": {**{s: f"Person {s}" for s in seat_people}, "AI-1": "Rival"},
                "owner": owner,
                "seat_people": seat_people,
                "human_seats": list(seat_people),
                "visibility": visibility,
                "seed": 1,
            },
        },
        {"seq": 1, "ts": 101.0, "type": "engine.message", "data": {"text": "— Turn 1 (x) —"}},
        {
            "seq": 2,
            "ts": 102.0,
            "type": "board.state",
            "seat": "You",
            "data": {"board": [{"name": "x", "life": 40}]},
        },
        *extra,
    ]
    if finished:
        events.append({"seq": 3 + len(extra), "ts": 200.0, "type": "game.finished", "data": {"result": "over"}})
    (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'share.sqlite3'}")
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path / "games")
    return tmp_path / "games"


def test_public_game_readable_with_no_cookie(app_env):
    games = app_env
    with TestClient(make_app()) as c:
        sign_in(c)
        alice = UserStore().upsert_by_email("alice@example.com")["user_id"]
        _game(games, "pub1", owner=alice, seat_people={"You": alice})
        c.cookies.clear()  # a friend with no account, or not signed in on this browser

        info = c.get("/api/share/games/pub1")
        assert info.status_code == 200
        assert info.json()["visibility"] == "public"
        assert info.json()["my_seat"] is None  # anonymous never has a seat

        events = c.get("/api/share/games/pub1/events?boards=0").json()["events"]
        assert [e["type"] for e in events] == ["game.created", "engine.message", "board.state", "game.finished"]
        assert "board" not in events[2]["data"] and events[2]["data"]["board_ref"] == 2

        board = c.get("/api/share/games/pub1/board?at=2").json()
        assert board["board"] == [{"name": "x", "life": 40}]

        # the authenticated route still needs a cookie — the middleware gates
        # /api/games/*; only /api/share/* is exempt
        assert c.get("/api/games/pub1").status_code == 401


def test_private_game_is_404_without_an_account(app_env):
    games = app_env
    with TestClient(make_app()) as c:
        sign_in(c)
        alice = UserStore().upsert_by_email("alice@example.com")["user_id"]
        _game(games, "priv1", owner=alice, seat_people={"You": alice}, visibility="private")
        c.cookies.clear()

        assert c.get("/api/share/games/priv1").status_code == 404
        assert c.get("/api/share/games/priv1/events").status_code == 404
        assert c.get("/api/share/games/priv1/board?at=2").status_code == 404
        # and the authenticated route, with no cookie at all, is a plain 401 —
        # the sign-in middleware still gates everything else
        assert c.get("/api/games/priv1").status_code == 401


def test_unknown_game_is_404_not_500(app_env):
    with TestClient(make_app()) as c:
        assert c.get("/api/share/games/nope1234abcd").status_code == 404


def test_card_by_name_is_public_for_the_shared_replay(app_env):
    with TestClient(make_app()) as c:
        r = c.get("/api/cards/by-name/Sol Ring")
        assert r.status_code in (200, 404)  # public either way — never 401


HAND = "Secret Hand Card"
GAMEPLAN = "Combo off with the Secret Brew Card on turn four"


def _hand_and_plan(seq: int = 3) -> list[dict]:
    """Seat You's board with its hand, and AI-1's gameplan: what a stranger
    may not read while the game runs."""
    board = [{"name": "x", "seat": "You", "life": 40, "is_you": True, "hand": [{"id": "h1", "name": HAND}]}]
    return [
        {"seq": seq, "ts": 150.0, "type": "board.state", "seat": "You", "data": {"board": board}},
        {
            "seq": seq + 1,
            "ts": 151.0,
            "type": "ai.gameplan",
            "seat": "AI-1",
            "data": {"deck": "Brew", "plan": GAMEPLAN},
        },
    ]


def test_a_finished_games_body_is_encoded_once_until_its_record_changes(app_env, monkeypatch):
    """#126: a finished game is read whole by everyone, so its `/events` body
    is kept (`replay_cache`) and the next read — share link or account —
    neither reads nor encodes the record again. Anything that writes to the
    record is a new key: an appended line, or a rewrite renamed over it that
    keeps the old size and mtime (`dbtool recompact` keeps the mtime)."""
    from fullpod_server.routes import games as routes

    reads = []
    real = routes.load_events
    monkeypatch.setattr(routes, "load_events", lambda *a, **k: reads.append(a[1]) or real(*a, **k))
    with TestClient(make_app()) as c:
        alice = sign_in(c, "alice@example.com")
        _game(app_env, "pub1", owner=alice, seat_people={"You": alice}, extra=_hand_and_plan())
        c.cookies.clear()
        first = c.get("/api/share/games/pub1/events")
        assert first.status_code == 200
        assert HAND in first.text and GAMEPLAN in first.text  # over: the replay is whole
        again = c.get("/api/share/games/pub1/events")
        assert again.content == first.content and len(reads) == 1
        sign_in(c, "bob@example.com")  # a signed-in stranger reads the same body
        assert c.get("/api/games/pub1/events").content == first.content and len(reads) == 1
        assert c.get("/api/games/pub1/events?boards=0").status_code == 200 and len(reads) == 2
        c.cookies.clear()

        path = app_env / "pub1" / "events.jsonl"
        st = path.stat()
        # A rewrite of the same size, renamed over the stream with its mtime put back.
        new = path.with_name("events.jsonl.new")
        new.write_text(path.read_text().replace("Rival", "Rivul"))
        os.utime(new, ns=(st.st_atime_ns, st.st_mtime_ns))
        new.rename(path)
        assert path.stat().st_size == st.st_size and path.stat().st_mtime_ns == st.st_mtime_ns
        after = c.get("/api/share/games/pub1/events")
        assert "Rivul" in after.text and len(reads) == 3
        with path.open("a") as f:
            f.write(json.dumps({"seq": 9, "ts": 300.0, "type": "chat", "data": {"text": "gg"}}) + "\n")
        assert '"gg"' in c.get("/api/share/games/pub1/events").text and len(reads) == 4


def test_an_unfinished_games_body_is_never_kept(app_env):
    """#126: an unfinished game's body is redacted for its reader, so none is
    kept — the player's own read (their hand, whole) never reaches a share
    reader, and every read reads the record."""
    with TestClient(make_app()) as c:
        alice = sign_in(c, "alice@example.com")
        _game(app_env, "pub2", owner=alice, seat_people={"You": alice}, finished=False, extra=_hand_and_plan())
        mine = c.get("/api/games/pub2/events")
        assert mine.status_code == 200 and HAND in mine.text
        assert GAMEPLAN not in mine.text  # an AI seat's plan waits for the end, for its table too
        c.cookies.clear()
        shared = c.get("/api/share/games/pub2/events")
        assert shared.status_code == 200 and HAND not in shared.text and GAMEPLAN not in shared.text
        assert replay_cache.size() == 0


def test_the_kept_bodies_are_bounded(monkeypatch):
    monkeypatch.setattr(replay_cache, "MAX_BYTES", 100)
    monkeypatch.setattr(replay_cache, "MAX_ENTRY_BYTES", 60)
    replay_cache.put(("a",), b"x" * 50)
    replay_cache.put(("b",), b"x" * 40)
    assert replay_cache.get(("a",)) is not None  # a is now the most recent
    replay_cache.put(("c",), b"x" * 30)  # 120 > 100: the least recent (b) goes
    assert replay_cache.get(("b",)) is None and replay_cache.get(("a",)) and replay_cache.get(("c",))
    replay_cache.put(("d",), b"x" * 61)  # over one entry's cap: not kept
    assert replay_cache.get(("d",)) is None and replay_cache.size() == 80


def test_signed_out_reads_that_cost_a_record_are_rate_limited_per_address(app_env, monkeypatch):
    """#126: a share read that reads a whole record is charged to the
    reader's address (`client_ip`: Fly-Client-IP on Fly); past
    `SHARE_READS_PER_HOUR` it is 429. A finished game's body served from
    memory costs nothing, and another address has its own count."""
    monkeypatch.setattr(share, "SHARE_READS_PER_HOUR", 3)
    monkeypatch.setenv("FLY_APP_NAME", "fullpod-test")
    here = {"Fly-Client-IP": "203.0.113.7"}
    with TestClient(make_app()) as c:
        alice = sign_in(c, "alice@example.com")
        _game(app_env, "done1", owner=alice, seat_people={"You": alice})
        _game(app_env, "open1", owner=alice, seat_people={"You": alice}, finished=False)
        c.cookies.clear()
        assert c.get("/api/share/games/done1/events", headers=here).status_code == 200  # 1
        for _ in range(5):  # kept: free
            assert c.get("/api/share/games/done1/events", headers=here).status_code == 200
        assert c.get("/api/share/games/open1/events", headers=here).status_code == 200  # 2
        assert c.get("/api/share/games/open1", headers=here).status_code == 200  # 3
        assert c.get("/api/share/games/open1/events", headers=here).status_code == 429
        assert c.get("/api/share/games/done1/board?at=2", headers=here).status_code == 429
        assert c.get("/api/share/games/done1/events", headers=here).status_code == 200  # still kept
        there = {"Fly-Client-IP": "198.51.100.9"}
        assert c.get("/api/share/games/open1/events", headers=there).status_code == 200
        # A signed-in read is not a share read: never charged.
        sign_in(c, "alice@example.com")
        assert c.get("/api/games/open1/events", headers=here).status_code == 200
