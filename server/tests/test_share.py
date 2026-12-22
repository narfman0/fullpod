"""Signed-out replay reads (docs/share-replays.md "Share links"): a public game's
`/api/share/games/{id}` (+ /events, /board) work with no session cookie at
all; a private one 404s the same way it does for a stranger's account."""

import json
import os

import pytest
from helpers import index_games, make_app, sign_in
from starlette.testclient import TestClient

from fullpod_server import read_gate, replay_cache
from fullpod_server.auth import UserStore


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
    memory costs nothing, nor does the info read (#130: a kept summary and
    the file's last line), and another address has its own count."""
    monkeypatch.setattr(read_gate, "SHARE_READS_PER_HOUR", 3)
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
        assert c.get("/api/share/games/open1/events", headers=here).status_code == 200  # 3
        for _ in range(5):  # the info read: free
            assert c.get("/api/share/games/open1", headers=here).json()["last_seq"] == 2
        assert c.get("/api/share/games/open1/events", headers=here).status_code == 429
        assert c.get("/api/share/games/done1/board?at=2", headers=here).status_code == 429
        assert c.get("/api/share/games/done1/events", headers=here).status_code == 200  # still kept
        there = {"Fly-Client-IP": "198.51.100.9"}
        assert c.get("/api/share/games/open1/events", headers=there).status_code == 200
        # A signed-in read is not a share read: never charged.
        sign_in(c, "alice@example.com")
        assert c.get("/api/games/open1/events", headers=here).status_code == 200


# ---------- #128: the kept bodies and the charge, for a game in memory ----------


class LongPublicGame:
    """A public game of `EVENTS` engine lines and boards in the registry:
    finished (`finish`) or still running."""

    EVENTS = 300
    finish = True

    def __init__(self, stream, router, **kw):
        self.stream, self.router, self.kw = stream, router, kw

    async def run(self):
        import asyncio

        await self.stream.append(
            "game.created",
            {
                "players": ["You", "AI-1"],
                "owner": self.kw.get("owner"),
                "visibility": self.kw.get("visibility"),
                "seat_people": {"You": self.kw.get("host_person")},
                "human_seats": ["You"],
                "seed": 1,
            },
        )
        for i in range(self.EVENTS // 2):
            await self.stream.append("board.state", {"board": [{"name": "x", "life": 40 - i % 40}]}, seat="You")
            await self.stream.append("engine.message", {"text": f"line {i}"})
        if self.finish:
            await self.stream.append("game.finished", {"result": "over"})
            return
        await asyncio.sleep(3600)


class LongRunningGame(LongPublicGame):
    finish = False


def _start_public(c, finished: bool) -> str:
    """A public `LongPublicGame` started by a tester, once it has every
    line; the client is signed out after."""
    import time

    sign_in(c, "tester@example.com")
    r = c.post("/api/games", json={"opponents": [{"cpu": True}], "visibility": "public"})
    assert r.status_code == 200, r.text
    gid = r.json()["game_id"]
    want = LongPublicGame.EVENTS + (2 if finished else 1)
    deadline = time.time() + 20
    while len(c.app.state.services.registry.get(gid).stream.snapshot()) < want:
        assert time.time() < deadline, "the game never wrote its lines"
        time.sleep(0.02)
    c.cookies.clear()
    return gid


def test_the_kept_bodies_are_bounded_in_count(monkeypatch):
    """#128: the byte cap alone let a million tiny bodies (and their keys)
    stay; the count is capped too."""
    monkeypatch.setattr(replay_cache, "MAX_ENTRIES", 3)
    for k in range(10):
        replay_cache.put((f"g{k}",), b"{}")
    assert replay_cache.count() == 3
    assert replay_cache.get(("g9",)) is not None and replay_cache.get(("g0",)) is None


def test_a_huge_since_keeps_nothing_and_reads_an_empty_tail(app_env, monkeypatch):
    """#128: `?since=` was part of the kept body's key, so every distinct
    value (a 4000-digit one costs ~2 KB of key) was a new entry, signed out
    and free. Only the replay's first load (`since=0`) is kept now, and
    `since` past the end is the end."""
    with TestClient(make_app(driver_factory=LongPublicGame)) as c:
        gid = _start_public(c, finished=True)
        replay_cache.clear()
        huge = 10**4000
        for k in range(30):
            r = c.get(f"/api/share/games/{gid}/events?since={huge + k}")
            assert r.status_code == 200 and r.json() == {"events": []}
        for since in (1, 5, 299):
            assert c.get(f"/api/share/games/{gid}/events?since={since}").status_code == 200
        assert replay_cache.count() == 0
        whole = c.get(f"/api/share/games/{gid}/events")
        assert whole.status_code == 200 and replay_cache.count() == 1
        assert c.get(f"/api/share/games/{gid}/events").content == whole.content


def test_since_1_on_a_running_public_game_is_charged(app_env, monkeypatch):
    """#128: any `?since=` on a game in memory skipped the charge, and
    `since=1` is the whole record: a long slice is charged like a first
    load, signed out per address."""
    monkeypatch.setattr(read_gate, "SHARE_READS_PER_HOUR", 3)
    monkeypatch.setenv("FLY_APP_NAME", "fullpod-test")
    here = {"Fly-Client-IP": "203.0.113.7"}
    with TestClient(make_app(driver_factory=LongRunningGame)) as c:
        gid = _start_public(c, finished=False)
        codes = [c.get(f"/api/share/games/{gid}/events?since=1", headers=here).status_code for _ in range(5)]
        assert codes == [200, 200, 200, 429, 429]
        assert c.get(f"/api/share/games/{gid}/events", headers=here).status_code == 429


def test_a_live_viewers_short_tail_is_not_charged(app_env, monkeypatch):
    """#128: a live viewer polls `?since=<next seq>` every 2 s; a tail of a
    few events is free, so the poll never reaches the limit."""
    monkeypatch.setattr(read_gate, "SHARE_READS_PER_HOUR", 1)
    monkeypatch.setenv("FLY_APP_NAME", "fullpod-test")
    here = {"Fly-Client-IP": "203.0.113.7"}
    with TestClient(make_app(driver_factory=LongRunningGame)) as c:
        gid = _start_public(c, finished=False)
        first = c.get(f"/api/share/games/{gid}/events", headers=here)
        assert first.status_code == 200  # the one charged read
        tail_from = first.json()["events"][-1]["seq"] - 10
        for _ in range(30):
            r = c.get(f"/api/share/games/{gid}/events?since={tail_from}", headers=here)
            assert r.status_code == 200 and len(r.json()["events"]) == 11
        assert c.get(f"/api/share/games/{gid}/events?since=1", headers=here).status_code == 429


def test_a_signed_in_strangers_long_reads_are_charged_per_account(app_env, monkeypatch):
    """#128: a signed-in account with no seat reads a public game the same
    way a share link does, so a read that costs a whole record is charged
    to the account (`STRANGER_READS_PER_HOUR`); the seated player is charged
    against a limit of its own (#130, below), and the owner never."""
    monkeypatch.setattr(read_gate, "STRANGER_READS_PER_HOUR", 2)
    with TestClient(make_app(driver_factory=LongRunningGame)) as c:
        gid = _start_public(c, finished=False)
        sign_in(c, "bob@example.com")
        codes = [c.get(f"/api/games/{gid}/events?since=1").status_code for _ in range(3)]
        assert codes == [200, 200, 429]
        sign_in(c, "carol@example.com")  # another account has its own count
        assert c.get(f"/api/games/{gid}/events").status_code == 200
        sign_in(c, "tester@example.com")  # seated
        for _ in range(4):
            assert c.get(f"/api/games/{gid}/events").status_code == 200
        sign_in(c)  # the owner
        for _ in range(4):
            assert c.get(f"/api/games/{gid}/events").status_code == 200


def test_whole_record_encodes_run_one_at_a_time(app_env, monkeypatch):
    """#128: each whole-record read encodes in a thread, but holds the GIL;
    32 at once (a 20 MB record) left the event loop seconds behind and a
    running game's appends waiting as long. Past `ENCODES_AT_ONCE` a read
    waits its turn."""
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    from fullpod_server import board_delta

    lock = threading.Lock()
    state = {"now": 0, "most": 0}
    real = board_delta.as_deltas

    def slow(events, since):
        with lock:
            state["now"] += 1
            state["most"] = max(state["most"], state["now"])
        time.sleep(0.05)
        with lock:
            state["now"] -= 1
        return real(events, since)

    monkeypatch.setattr(board_delta, "as_deltas", slow)
    monkeypatch.setenv("FLY_APP_NAME", "fullpod-test")
    with TestClient(make_app(driver_factory=LongPublicGame)) as c:
        gid = _start_public(c, finished=True)

        def read(k: int) -> int:  # eight addresses: one is one read at a time (#130)
            url = f"/api/share/games/{gid}/events?since={k}"
            return c.get(url, headers={"Fly-Client-IP": f"203.0.113.{k}"}).status_code

        with ThreadPoolExecutor(8) as pool:
            codes = list(pool.map(read, range(1, 9)))
        assert codes == [200] * 8
        assert state["most"] == 1


# ---------- #130: one gate for every read that costs a whole record ----------


def _slow_encodes(monkeypatch, seconds=0.3):
    """Every costly REST read's encode takes `seconds` (in its thread)."""
    import time

    from fullpod_server import board_delta

    real = board_delta.as_deltas

    def slow(events, since):
        time.sleep(seconds)
        return real(events, since)

    monkeypatch.setattr(board_delta, "as_deltas", slow)


def test_a_readers_second_costly_read_is_refused_while_the_first_runs(app_env, monkeypatch):
    """#130: a reader holds at most one costly read in flight or waiting for
    the encode slot; a second is 429 at once instead of queued (and isn't
    charged), so no reader can stack the box-wide queue. Another reader, the
    free reads and the owner are not held up by it."""
    from concurrent.futures import ThreadPoolExecutor

    _slow_encodes(monkeypatch)
    monkeypatch.setenv("FLY_APP_NAME", "fullpod-test")
    here = {"Fly-Client-IP": "203.0.113.7"}
    with TestClient(make_app(driver_factory=LongRunningGame)) as c:
        gid = _start_public(c, finished=False)
        with ThreadPoolExecutor(6) as pool:
            codes = sorted(
                pool.map(
                    lambda k: c.get(f"/api/share/games/{gid}/events?since={k}", headers=here).status_code, range(6)
                )
            )
        assert codes == [200, 429, 429, 429, 429, 429]
        assert read_gate.in_flight() == 0  # let go once done
        assert c.get(f"/api/share/games/{gid}/events", headers=here).status_code == 200  # and the next is in


def test_a_seated_reader_is_charged_against_a_limit_of_its_own(app_env, monkeypatch):
    """#130: a seated player's costly reads were never charged, and each one
    took the box-wide encode slot: a free account flooding `?since=1` of its
    own long game held every other replay behind it. Seated, the account has
    its own (larger) hourly count, separate from its stranger reads."""
    monkeypatch.setattr(read_gate, "SEATED_READS_PER_HOUR", 3)
    monkeypatch.setattr(read_gate, "STRANGER_READS_PER_HOUR", 1)
    with TestClient(make_app(driver_factory=LongRunningGame)) as c:
        gid = _start_public(c, finished=False)
        other = _start_public(c, finished=False)
        sign_in(c, "tester@example.com")  # seated at both
        codes = [c.get(f"/api/games/{gid}/events?since=1").status_code for _ in range(5)]
        assert codes == [200, 200, 200, 429, 429]
        assert c.get(f"/api/games/{other}/board?at=1").status_code == 429  # the same count
        tail = c.get(f"/api/games/{gid}/events?since=290")  # a live tail stays free
        assert tail.status_code == 200 and tail.json()["events"]
        assert c.get(f"/api/games/{gid}").status_code == 200  # so does the info read
        sign_in(c, "bob@example.com")  # a stranger's count is its own
        assert [c.get(f"/api/games/{gid}/events?since=1").status_code for _ in range(2)] == [200, 429]


def test_a_paused_games_reads_from_disk_are_charged_for_its_seated_player(app_env, monkeypatch):
    """#130: a seated player's reads of their own game on disk (events,
    and the board, whose fold parsed the whole file outside the encode slot)
    were free; rotating games defeated the fold cache. Both are charged now;
    a board from a fold already cached is not, and nor is the info read,
    which no longer reads the record."""
    monkeypatch.setattr(read_gate, "SEATED_READS_PER_HOUR", 2)
    from fullpod_server import board_delta

    with TestClient(make_app()) as c:
        alice = sign_in(c, "alice@example.com")
        for gid in ("mine1", "mine2", "mine3"):
            _game(app_env, gid, owner=alice, seat_people={"You": alice}, visibility="private", finished=False)
        board_delta.forget()
        assert c.get("/api/games/mine1/board?at=2").status_code == 200  # 1: folded
        assert c.get("/api/games/mine1/board?at=2").status_code == 200  # cached: free
        assert c.get("/api/games/mine2/events").status_code == 200  # 2
        assert c.get("/api/games/mine3/board?at=2").status_code == 429
        assert c.get("/api/games/mine2/events").status_code == 429
        for gid in ("mine1", "mine2", "mine3"):
            info = c.get(f"/api/games/{gid}")
            assert info.status_code == 200 and info.json()["last_seq"] == 2 and info.json()["my_seat"] == "You"


def test_the_info_read_of_a_live_game_folds_only_what_is_new(app_env, monkeypatch):
    """#130: the info read (every fifth tick of a viewer's 2 s poll) and
    `stream_finished` scanned the whole stream each time. They read a fold
    kept beside the stream now, which reads only the events since the last."""
    from fullpod_server.events import EventStream
    from fullpod_server.routes import games as routes

    reads = []
    real = EventStream.snapshot

    def counting(self, since_seq=0):
        out = real(self, since_seq)
        reads.append(len(out))
        return out

    with TestClient(make_app(driver_factory=LongRunningGame)) as c:
        gid = _start_public(c, finished=False)
        first = c.get(f"/api/share/games/{gid}").json()
        assert first["last_seq"] == LongPublicGame.EVENTS and first["status"] == "running"
        game = c.app.state.services.registry.get(gid)
        monkeypatch.setattr(EventStream, "snapshot", counting)
        for _ in range(5):
            assert c.get(f"/api/share/games/{gid}").json()["last_seq"] == LongPublicGame.EVENTS
            assert routes.stream_finished(game) is False
        assert max(reads) == 0  # nothing new: nothing read


def test_the_record_files_last_seq_is_read_from_its_end(tmp_path):
    """`last_seq_of` (the disk info read, #130): the last line that parses,
    however long the lines before it, -1 for an empty record."""
    from fullpod_server.routes.games import last_seq_of

    path = tmp_path / "events.jsonl"
    path.write_text("")
    assert last_seq_of(path) == -1
    lines = [json.dumps({"seq": k, "type": "x", "data": {"pad": "y" * (20_000 if k == 3 else 10)}}) for k in range(5)]
    path.write_text("\n".join(lines) + "\n")
    assert last_seq_of(path) == 4
    path.write_text("\n".join(lines[:4]) + '\n{"seq": 4, "ty')  # a write cut short
    assert last_seq_of(path) == 3


def _join(c, url: str) -> tuple[list[dict], int | None]:
    """Open a game socket and read its hello and backlog — up to the game's
    last line, `LongPublicGame.EVENTS` — or the close code it is refused with."""
    from starlette.websockets import WebSocketDisconnect

    msgs: list[dict] = []
    with c.websocket_connect(url) as ws:
        try:
            while True:
                msg = json.loads(ws.receive_text())
                msgs.append(msg)
                if msg.get("type") == "event" and msg["event"]["seq"] >= LongPublicGame.EVENTS:
                    return msgs, None
        except WebSocketDisconnect as exc:
            return msgs, exc.code


def _events(msgs: list[dict]) -> list[int]:
    return [m["event"]["seq"] for m in msgs if m["type"] == "event"]


def test_a_socket_join_is_a_charged_costly_read(app_env, monkeypatch):
    """#130: the game socket replayed the whole record on every join —
    redacted and encoded on the event loop, uncharged, outside the encode
    slot — so one account reconnecting a dozen sockets to a long public game
    in a loop held the loop for seconds. A join whose backlog is longer than
    a live tail is a costly read now: charged to the account like the REST
    read it is (the same count), one at a time, and refused with 4429."""
    monkeypatch.setattr(read_gate, "STRANGER_READS_PER_HOUR", 2)
    with TestClient(make_app(driver_factory=LongRunningGame)) as c:
        gid = _start_public(c, finished=False)
        sign_in(c, "bob@example.com")
        msgs, code = _join(c, f"/ws/games/{gid}?since=0")  # 1: a spectator joins, charged once
        assert code is None and _events(msgs) == list(range(LongPublicGame.EVENTS + 1))
        assert c.get(f"/api/games/{gid}/events").status_code == 200  # 2: the same count
        msgs, code = _join(c, f"/ws/games/{gid}?since=0")
        assert code == 4429 and _events(msgs) == []
        assert read_gate.in_flight() == 0


def test_a_long_backlog_is_encoded_off_the_loop_in_chunks(app_env, monkeypatch):
    """#130: a long backlog is redacted and encoded in a thread, a chunk at
    a time in the encode slot — none of it on the event loop — and arrives
    whole and in order."""
    import asyncio

    from fullpod_server.routes import game_socket

    monkeypatch.setattr(game_socket, "BACKLOG_CHUNK", 64)
    where = {"loop": 0, "thread": 0}
    real = game_socket.redact

    def watched(event, seat, humans):
        try:
            asyncio.get_running_loop()
            where["loop"] += 1
        except RuntimeError:
            where["thread"] += 1
        return real(event, seat, humans)

    with TestClient(make_app(driver_factory=LongRunningGame)) as c:
        gid = _start_public(c, finished=False)
        sign_in(c, "bob@example.com")
        monkeypatch.setattr(game_socket, "redact", watched)
        msgs, code = _join(c, f"/ws/games/{gid}?since=0")
        assert code is None and _events(msgs) == list(range(LongPublicGame.EVENTS + 1))
        assert where == {"loop": 0, "thread": LongPublicGame.EVENTS + 1}


def test_a_seated_players_reconnect_is_a_free_tail(app_env, monkeypatch):
    """#130: a seated player's page load is one costly read on the seated
    count; the board's reconnects (`since=<next seq>`, `sync=0`: it has its
    boards) read a tail and are never charged nor refused, however many.
    Asking for the boards of a long fold (`sync=1` on a fold not cached)
    is a costly read like any other."""
    from fullpod_server import board_delta

    monkeypatch.setattr(read_gate, "SEATED_READS_PER_HOUR", 1)
    with TestClient(make_app(driver_factory=LongRunningGame)) as c:
        gid = _start_public(c, finished=False)
        sign_in(c, "tester@example.com")
        msgs, code = _join(c, f"/ws/games/{gid}?since=0")
        assert code is None and msgs[0]["seat"] == "You"
        since = LongPublicGame.EVENTS - 5
        for _ in range(10):
            msgs, code = _join(c, f"/ws/games/{gid}?since={since}&sync=0")
            assert code is None and _events(msgs) == list(range(since, LongPublicGame.EVENTS + 1))
            assert not [m for m in msgs if m["type"] == "board.sync"]
        assert _join(c, f"/ws/games/{gid}?since=0")[1] == 4429  # a second page load is over this limit
        board_delta.forget()
        assert _join(c, f"/ws/games/{gid}?since={since}")[1] == 4429  # a whole fold, asked for


def test_a_reconnect_with_its_boards_gets_them_folded_off_the_loop(app_env, monkeypatch):
    """#76's `board.sync` for a socket that starts mid-stream still comes:
    folded in a thread when the cached fold is far behind (#130)."""
    from fullpod_server import board_delta

    with TestClient(make_app(driver_factory=LongRunningGame)) as c:
        gid = _start_public(c, finished=False)
        sign_in(c, "tester@example.com")
        board_delta.forget()
        game = c.app.state.services.registry.get(gid)
        assert board_delta.unfolded(gid, game.stream) > read_gate.LIVE_TAIL_EVENTS
        msgs, code = _join(c, f"/ws/games/{gid}?since={LongPublicGame.EVENTS - 1}")
        assert code is None
        sync = [m for m in msgs if m["type"] == "board.sync"]
        assert len(sync) == 1 and sync[0]["seat"] == "You" and sync[0]["board"][0]["name"] == "x"
        assert board_delta.unfolded(gid, game.stream) == 0


def test_a_replay_opened_from_history_is_one_costly_read(app_env, monkeypatch):
    """#130, normal play against the gate's limits: History lists the game;
    opening its replay sends the events and info reads together, and only
    the events read is costly, so neither is refused as a second read in
    flight; opening it again is the kept body, free past the limit."""
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(read_gate, "SEATED_READS_PER_HOUR", 1)
    with TestClient(make_app()) as c:
        alice = sign_in(c, "alice@example.com")
        _game(app_env, "hist1", owner=alice, seat_people={"You": alice}, visibility="private")
        index_games(c)
        assert "hist1" in [g["game_id"] for g in c.get("/api/games").json()["games"]]
        with ThreadPoolExecutor(2) as pool:
            events = pool.submit(c.get, "/api/games/hist1/events")
            info = pool.submit(c.get, "/api/games/hist1")
            assert events.result().status_code == 200 and info.result().status_code == 200
        assert info.result().json()["last_seq"] == 3 and info.result().json()["status"] == "finished"
        for _ in range(3):
            assert c.get("/api/games/hist1/events").content == events.result().content


def test_a_long_body_is_encoded_in_chunks_byte_for_byte(monkeypatch):
    """`encode_events` (#130) is `{"events": [...]}` as one `dump_json`
    makes it, a chunk of events per call."""
    from fullpod_server.routes import games as routes

    monkeypatch.setattr(routes, "ENCODE_CHUNK", 7)
    events = [
        {"seq": k, "ts": k + 0.5, "type": "engine.message", "data": {"text": f"line {k} — é", "n": [k, None]}}
        for k in range(30)
    ] + [{"seq": 30, "ts": 31.0, "type": "board.state", "seat": "You", "data": {"board_ref": 30}}]
    for n in (0, 1, 7, 8, 31):
        assert routes.encode_events(events[:n]) == routes._GAME_EVENTS.dump_json({"events": events[:n]})


def test_a_stopped_games_visibility_change_appends_one_line_and_is_limited(app_env, monkeypatch):
    """#132: flipping a stopped game's visibility loaded the whole record
    (`EventStream.load`), outside the read gate, as often as the host liked.
    It appends one line numbered after the file's last, takes the gate
    (one at a time, charged as a seated read) and is limited per game."""
    from fullpod_server.events import EventStream
    from fullpod_server.routes import games as games_routes

    loads = {"n": 0}
    real_load = EventStream.load

    def counting_load(path):
        loads["n"] += 1
        return real_load(path)

    monkeypatch.setattr(EventStream, "load", staticmethod(counting_load))
    monkeypatch.setattr(games_routes, "VISIBILITY_CHANGES_PER_HOUR", 4)
    games = app_env
    with TestClient(make_app()) as c:
        alice = sign_in(c, "alice@example.com")
        _game(games, "flip1", owner=alice, seat_people={"You": alice}, visibility="private", finished=False)
        index_games(c)
        admits = {"n": 0}
        real_admit = games_routes.admit

        async def counting_admit(*a, **kw):
            admits["n"] += 1
            return await real_admit(*a, **kw)

        monkeypatch.setattr(games_routes, "admit", counting_admit)
        codes = [
            c.post("/api/games/flip1/visibility", json={"visibility": v}).status_code
            for v in ("public", "private", "public", "private", "public")
        ]
        assert codes == [200, 200, 200, 200, 429]
        assert loads["n"] == 0 and admits["n"] == 5  # the 5th is admitted, then over the game's limit
        # the same value again is no change: never limited
        assert c.post("/api/games/flip1/visibility", json={"visibility": "private"}).status_code == 200
        lines = [json.loads(x) for x in (games / "flip1" / "events.jsonl").read_text().splitlines()]
        assert [e["seq"] for e in lines] == list(range(len(lines)))
        assert [e["data"]["visibility"] for e in lines if e["type"] == "game.visibility"] == [
            "public",
            "private",
            "public",
            "private",
        ]
        assert c.get("/api/games/flip1").json()["visibility"] == "private"
        # what a stranger sees follows: private is 404, public reads
        sign_in(c, "carol@example.com")
        assert c.get("/api/games/flip1").status_code == 404


def test_a_record_cut_short_still_gets_its_visibility_line_on_a_line_of_its_own(tmp_path):
    from fullpod_server.routes.games import append_record_line

    path = tmp_path / "events.jsonl"
    path.write_text('{"seq":0,"ts":1,"type":"game.created","data":{}}\n{"seq":1,"ts":1,"type":"x","da')
    ev = append_record_line(path, "game.visibility", {"visibility": "public"})
    assert ev["seq"] == 1
    lines = path.read_text().splitlines()
    assert json.loads(lines[-1])["type"] == "game.visibility" and len(lines) == 3


def test_a_private_games_stranger_is_refused_from_its_index_row_without_reading_it(app_env, monkeypatch):
    """#132: every read of a stopped game summarized its record (fetched from
    the bucket if it had to) before asking whether the reader may see it.
    A private game's index row answers a stranger first."""
    from fullpod_server.routes import games as games_routes

    games = app_env
    with TestClient(make_app()) as c:
        alice = sign_in(c, "alice@example.com")
        _game(games, "priv1", owner=alice, seat_people={"You": alice}, visibility="private")
        index_games(c)
        reads = {"n": 0}
        real = games_routes.summarize_game

        def counting(d, *a, **kw):
            reads["n"] += 1
            return real(d, *a, **kw)

        monkeypatch.setattr(games_routes, "summarize_game", counting)
        sign_in(c, "carol@example.com")
        assert c.get("/api/games/priv1").status_code == 404
        assert c.get("/api/games/priv1/events").status_code == 404
        c.cookies.clear()
        assert c.get("/api/share/games/priv1").status_code == 404
        assert reads["n"] == 0
        sign_in(c, "alice@example.com")
        assert c.get("/api/games/priv1").status_code == 200 and reads["n"] == 1


def test_an_account_joins_game_sockets_a_few_times_a_minute(app_env, monkeypatch):
    """#132: a reconnect's tail is free of the read gate, so one account
    rejoining as fast as it could made the box subscribe, redact and send a
    tail each time (1,989 rejoins in 9 s). An account joins at most
    `SOCKET_JOINS_PER_MINUTE` a minute; past it the socket closes 4429 and
    the client waits out its backoff. The owner is not limited."""
    from fullpod_server.routes import game_socket

    monkeypatch.setattr(game_socket, "SOCKET_JOINS_PER_MINUTE", 3, raising=False)
    with TestClient(make_app(driver_factory=LongRunningGame)) as c:
        gid = _start_public(c, finished=False)
        sign_in(c, "tester@example.com")
        since = LongPublicGame.EVENTS - 5
        codes = [_join(c, f"/ws/games/{gid}?since={since}&sync=0")[1] for _ in range(4)]
        assert codes == [None, None, None, 4429]
        sign_in(c)
        assert [_join(c, f"/ws/games/{gid}?since={since}&sync=0")[1] for _ in range(4)] == [None] * 4


def test_a_fold_dropped_while_a_join_waits_is_not_refolded_uncharged(app_env, monkeypatch):
    """#132: `_join` judged the board fold cheap from the cache, then `_play`
    asked again after awaiting; a fold dropped in between (another game's
    evicts it) made the join fold the whole stream without being charged.
    The join decides once and keeps the fold it judged by."""
    from fullpod_server import board_delta
    from fullpod_server.routes import game_socket

    refolds = {"n": 0}
    real_refold = board_delta.refold_stream

    def counting_refold(*a, **kw):
        refolds["n"] += 1
        return real_refold(*a, **kw)

    monkeypatch.setattr(board_delta, "refold_stream", counting_refold)
    with TestClient(make_app(driver_factory=LongRunningGame)) as c:
        gid = _start_public(c, finished=False)
        game = c.app.state.services.registry.get(gid)
        board_delta.forget()
        board_delta.index_for_stream(gid, game.stream)  # the fold is cached and current
        real_join = game_socket._join

        async def join_then_evict(*a, **kw):
            out = await real_join(*a, **kw)
            board_delta.forget()  # dropped while the join awaits
            return out

        monkeypatch.setattr(game_socket, "_join", join_then_evict)
        sign_in(c, "carol@example.com")
        msgs, code = _join(c, f"/ws/games/{gid}?since={LongPublicGame.EVENTS - 1}")
        assert code is None and refolds["n"] == 0
        sync = [m for m in msgs if m["type"] == "board.sync"]
        assert len(sync) == 1 and sync[0]["board"][0]["name"] == "x"
