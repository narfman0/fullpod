"""Spectate (docs/spectate.md): the listing of public games live and recent,
and the rule that a live game's REST reads hide exactly what the socket
hides — so scrubbing back never shows a spectator a hand."""

import json
import time

import pytest
from helpers import (
    HAND_CARD,
    LOOKED_AT,
    SEED,
    TUTORED,
    CrashingTable,
    TwoHumans,
    index_games,
    make_app,
    recv_until,
    sign_in,
    table_game,
)
from helpers import boards as folded
from starlette.testclient import TestClient

from fullpod_server.auth import UserStore


def _game(data_dir, game_id, *, owner, seat_people, visibility="public", finished=True, aborted=False, turns=1):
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
    ]
    for t in range(1, turns + 1):
        events.append(
            {"seq": len(events), "ts": 100.0 + t, "type": "engine.message", "data": {"text": f"— Turn {t} (x) —"}}
        )
    events.append(
        {
            "seq": len(events),
            "ts": 150.0,
            "type": "board.state",
            "seat": "You",
            "data": {"board": [{"name": "x", "life": 40}]},
        }
    )
    if finished:
        events.append(
            {
                "seq": len(events),
                "ts": 200.0,
                "type": "game.finished",
                "data": {"result": "over", "winner": "x", "aborted": aborted},
            }
        )
    (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    return d


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'spectate.sqlite3'}")
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path / "games")
    return tmp_path / "games"


def test_recent_lists_public_finished_games_only(app_env):
    games = app_env
    with TestClient(make_app()) as c:
        sign_in(c)
        users = UserStore()
        alice = users.upsert_by_email("alice@example.com")["user_id"]
        bob = users.upsert_by_email("bob@example.com")["user_id"]
        _game(games, "pub1", owner=alice, seat_people={"You": alice})
        _game(games, "priv1", owner=alice, seat_people={"You": alice}, visibility="private")
        _game(games, "left1", owner=alice, seat_people={"You": alice}, aborted=True)
        _game(games, "empty1", owner=alice, seat_people={"You": alice}, turns=0)
        _game(games, "paused1", owner=alice, seat_people={"You": alice}, finished=False)
        _game(games, "hid1", owner=alice, seat_people={"You": alice, "P2": bob})
        index_games(c)

        # Bob hid the pod game from his listing: it stays off the front page too
        sign_in(c, "bob@example.com")
        assert c.post("/api/games/hid1/hide", json={"hidden": True}).json()["hidden"] is True

        # a stranger sees the one public, finished, played game
        sign_in(c, "carol@example.com")
        r = c.get("/api/spectate")
        assert r.status_code == 200, r.text
        assert r.json()["live"] == []
        rows = r.json()["recent"]
        assert [g["game_id"] for g in rows] == ["pub1"]
        assert rows[0]["usd"] == 0 and "hidden" not in rows[0]  # a visitor's row: no spend, no hide state

        # the same for the owner — Spectate is what a visitor sees, never `all=`
        sign_in(c)
        assert [g["game_id"] for g in c.get("/api/spectate").json()["recent"]] == ["pub1"]


def test_every_viewer_shares_one_walk_of_the_index(app_env, monkeypatch):
    """#132: every Spectate load walked the whole games index twice. The
    lists are the same for every viewer, so one walk answers them all for
    `SPECTATE_TTL_S`, and a write to the index (a game starts, ends or
    changes visibility) is a fresh walk."""
    from fullpod_server import ops
    from fullpod_server.routes import spectate as spectate_routes

    walks = {"n": 0}
    real = spectate_routes.spectate_lists

    def counting(*a, **kw):
        walks["n"] += 1
        return real(*a, **kw)

    monkeypatch.setattr(spectate_routes, "spectate_lists", counting)
    # A slow runner must not outlive the TTL mid-test; expiry isn't what this tests.
    monkeypatch.setattr(spectate_routes, "SPECTATE_TTL_S", 3600.0)
    # The ops loop's backup would upload pub1 and mark its row stored, a write
    # to the index and so a walk of its own. It runs on the loop's first tick,
    # after the digest: before FULLPOD_DIGEST_HOUR (08:00 UTC) no digest is
    # due and the backup is over before pub1 exists; later in the day the
    # digest holds it back until pub1 is there. Keep it out.
    monkeypatch.setattr(ops, "BACKUP_INTERVAL_S", float("inf"))
    games = app_env
    with TestClient(make_app()) as c:
        alice = sign_in(c, "alice@example.com")
        _game(games, "pub1", owner=alice, seat_people={"You": alice})
        index_games(c)
        for email in ("bob@example.com", "carol@example.com", "dan@example.com"):
            sign_in(c, email)
            for _ in range(10):
                assert [g["game_id"] for g in c.get("/api/spectate").json()["recent"]] == ["pub1"]
        assert walks["n"] == 1
        _game(games, "pub2", owner=alice, seat_people={"You": alice})
        index_games(c)
        assert [g["game_id"] for g in c.get("/api/spectate").json()["recent"]] == ["pub2", "pub1"]
        assert walks["n"] == 2


def test_live_lists_running_public_games_and_a_spectator_never_sees_a_hand(app_env):
    with TestClient(make_app()) as c:
        sign_in(c)
        public = c.post("/api/games", json={}).json()["game_id"]
        private = c.post("/api/games", json={"visibility": "private"}).json()["game_id"]
        # play the public game to its board: keep the hand, then it waits on
        # "what do you play?" with a board.state (hand and all) on the stream
        with c.websocket_connect(f"/ws/games/{public}") as ws:
            for _ in range(20):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "event" and msg["event"]["type"] == "decision.requested":
                    break
            ws.send_text(
                json.dumps({"type": "decision", "request_id": msg["event"]["data"]["request_id"], "choice": "yes"})
            )
            for _ in range(20):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "event" and msg["event"]["type"] == "board.state":
                    break
            ((_, own),) = folded([msg["event"]])  # the seat's first board: a delta from empty (#76)
            assert own[1]["hand"], "the host's own socket carries the hand"
            board_seq = msg["event"]["seq"]

            # the host's REST read is the host's view too
            mine = c.get(f"/api/games/{public}/board?at={board_seq}").json()["board"]
            assert mine[1]["hand"] and mine[1]["is_you"] is True

            live = c.get("/api/spectate").json()["live"]
            assert [g["game_id"] for g in live] == [public], "the private game is not listed"
            assert live[0]["live"] is True and live[0]["visibility"] == "public"

            # a spectator: the same game, hands stripped, the host's question a marker
            sign_in(c, "dave@example.com")
            events = c.get(f"/api/games/{public}/events").json()["events"]
            boards = folded(events)
            assert boards and all(p["hand"] == [] and p["is_you"] is False for _, b in boards for p in b)
            assert "Sun Titan" not in json.dumps(events), "no hand card anywhere in a spectator's read"
            assert not any(e["type"] == "decision.requested" for e in events)
            waiting = [e for e in events if e["type"] == "decision.waiting"]
            assert waiting and set(waiting[-1]["data"]) == {"seat", "kind", "request_id"}
            key = c.get(f"/api/games/{public}/board?at={board_seq}").json()["board"]
            assert key[1]["hand"] == [] and key[1]["is_you"] is False
            # ...and the signed-out share read hides the same
            c.cookies.clear()
            key = c.get(f"/api/share/games/{public}/board?at={board_seq}").json()["board"]
            assert key[1]["hand"] == []
            assert c.get(f"/api/share/games/{private}/events").status_code == 404

            # finish it: the record is read whole, as every replay is
            sign_in(c)
            for _ in range(20):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "event" and msg["event"]["type"] == "decision.requested":
                    break
            ws.send_text(
                json.dumps({"type": "decision", "request_id": msg["event"]["data"]["request_id"], "choice": "no"})
            )
            for _ in range(20):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "event" and msg["event"]["type"] == "game.finished":
                    break
        deadline = time.time() + 5
        while time.time() < deadline and c.get("/api/spectate").json()["live"]:
            time.sleep(0.05)
        sign_in(c, "dave@example.com")
        assert c.get("/api/spectate").json()["live"] == []
        key = c.get(f"/api/games/{public}/board?at={board_seq}").json()["board"]
        assert key[1]["hand"], "over: the replay shows every seat, as it always has"


# ---- an unfinished game is redacted whether or not it runs (#111, #113) ----


def _leaks(events_or_board) -> list[str]:
    """What of the host's hidden information a read carries."""
    text = json.dumps(events_or_board)
    found = [s for s in (HAND_CARD, LOOKED_AT, TUTORED, str(SEED), "hash-you") if s in text]
    if isinstance(events_or_board, list) and any(
        e.get("type") == "decision.requested" and e.get("seat") == "You" for e in events_or_board
    ):
        found.append("decision.requested")
    return found


def _reads(c, gid: str) -> dict:
    """Every REST read of a game's record a reader has: its events, each of
    its boards whole, and its info."""
    events = c.get(f"/api/games/{gid}/events").json()["events"]
    refs = [e["seq"] for e in events if e["type"] == "board.state"]
    return {
        "events": events,
        "boards": [c.get(f"/api/games/{gid}/board?at={seq}").json() for seq in refs],
        "info": c.get(f"/api/games/{gid}").json(),
    }


def _shared(c, gid: str) -> dict:
    events = c.get(f"/api/share/games/{gid}/events").json()["events"]
    refs = [e["seq"] for e in events if e["type"] == "board.state"]
    return {
        "events": events,
        "boards": [c.get(f"/api/share/games/{gid}/board?at={seq}").json() for seq in refs],
        "info": c.get(f"/api/share/games/{gid}").json(),
    }


def _assert_redacted(reads: dict) -> None:
    assert reads["boards"], "the record has the host's board"
    assert _leaks(reads["events"]) == [] and _leaks(reads["boards"]) == [] and _leaks(reads["info"]) == []


@pytest.fixture
def resumable(monkeypatch):
    # A real XMage game is resumable once its first board is saved; stand that in.
    monkeypatch.setattr(
        "fullpod_server.game.GameRegistry._resume_state",
        lambda self, gid: {"state": "paused", "resumable": True, "reason": None, "why": "ok"},
    )


def test_a_guest_who_pauses_reads_no_more_than_while_it_ran(app_env, resumable):
    with TestClient(make_app(driver_factory=TwoHumans)) as c:
        t = table_game(c, visibility="public")
        gid = t["game_id"]
        _assert_redacted(_reads(c, gid))
        r = c.post(f"/api/games/{gid}/pause")  # a seated guest may pause
        assert r.status_code == 200 and r.json()["parked"] is True, r.text
        assert c.app.state.services.registry.get(gid) is None, "paused: read from disk now"
        _assert_redacted(_reads(c, gid))
        # the host's own read of the paused game is the host's view: their hand, their pick
        c.cookies.clear()
        c.cookies.update(t["host_cookies"])
        mine = _reads(c, gid)
        assert HAND_CARD in json.dumps(mine["boards"]) and TUTORED in json.dumps(mine["events"])
        assert str(SEED) not in json.dumps(mine["events"]), "the seed is no seat's, the host's included"
        # a spectator account and a signed-out share link of the public game
        sign_in(c, "carol@example.com")
        _assert_redacted(_reads(c, gid))
        c.cookies.clear()
        _assert_redacted(_shared(c, gid))
        # the guest's History row says it is paused, without the seed
        c.cookies.update(t["guest_cookies"])
        (row,) = [g for g in c.get("/api/games").json()["games"] if g["game_id"] == gid]
        assert row["seed"] is None and row["resume"]["state"] == "paused"


def test_a_game_the_server_parks_stays_redacted(app_env, resumable):
    with TestClient(make_app(driver_factory=TwoHumans)) as c:
        t = table_game(c, visibility="public")
        gid = t["game_id"]
        out = c.portal.call(c.app.state.services.registry.pause, gid, "Server restarted")
        assert out["parked"] is True
        _assert_redacted(_reads(c, gid))
        c.cookies.clear()
        _assert_redacted(_shared(c, gid))
        # a paused game's review would read it whole: not until it is over
        sign_in(c, "bob@example.com")
        assert c.get(f"/api/games/{gid}/review").status_code == 409


def test_a_crashed_game_stays_redacted(app_env):
    with TestClient(make_app(driver_factory=CrashingTable)) as c:
        t = table_game(c, driver_waits_for="board.state", visibility="public")
        gid = t["game_id"]
        game = c.app.state.services.registry.get(gid)
        deadline = time.time() + 5
        while time.time() < deadline and game.running:
            time.sleep(0.02)
        assert not game.running and c.app.state.services.registry.get(gid) is game, "crashed: still in memory"
        _assert_redacted(_reads(c, gid))
        c.cookies.clear()
        _assert_redacted(_shared(c, gid))


def test_a_driver_crash_puts_a_fixed_line_on_the_stream_not_the_exception(app_env):
    """#128: a crash's exception text went on the stream as the `error`
    line, and a public game's stream is read with no account; an exception
    can carry what isn't public (`NotEnoughCredit` states the owner's
    shortfall). The stream says a fixed line; the detail is logged."""
    from fullpod_server.game import DRIVER_CRASHED

    with TestClient(make_app(driver_factory=CrashingTable)) as c:
        t = table_game(c, driver_waits_for="board.state", visibility="public")
        gid = t["game_id"]
        game = c.app.state.services.registry.get(gid)
        deadline = time.time() + 5
        while time.time() < deadline and game.running:
            time.sleep(0.02)
        c.cookies.clear()
        r = c.get(f"/api/share/games/{gid}/events")
        assert r.status_code == 200
        errors = [e["data"]["message"] for e in r.json()["events"] if e["type"] == "error"]
        assert errors == [DRIVER_CRASHED]
        assert "engine went away" not in r.text and "RuntimeError" not in r.text


def test_the_owner_reads_a_paused_game_they_dont_sit_at_whole(app_env, resumable):
    with TestClient(make_app(driver_factory=TwoHumans)) as c:
        # alice hosts, bob sits: the owner is at neither seat
        sign_in(c, "alice@example.com")
        t = c.post("/api/tables", json={"name": "Alice", "seats": 2}).json()
        alice = dict(c.cookies)
        sign_in(c, "bob@example.com")
        c.post(f"/api/tables/{t['code']}/join", json={"name": "Bob"})
        c.post(f"/api/tables/{t['code']}/ready", json={"ready": True})
        c.cookies.clear()
        c.cookies.update(alice)
        c.post(f"/api/tables/{t['code']}/ready", json={"ready": True})
        gid = c.post(f"/api/tables/{t['code']}/start").json()["game_id"]
        deadline = time.time() + 5
        while time.time() < deadline and "decision.requested" not in json.dumps(
            c.get(f"/api/games/{gid}/events").json()
        ):
            time.sleep(0.02)
        assert c.post(f"/api/games/{gid}/pause").json()["parked"] is True
        sign_in(c)
        whole = _reads(c, gid)
        assert HAND_CARD in json.dumps(whole["boards"]) and str(SEED) in json.dumps(whole["events"])


def test_another_persons_pick_and_the_seed_are_hidden_while_the_game_runs(app_env):
    with TestClient(make_app(driver_factory=TwoHumans)) as c:
        t = table_game(c, visibility="public")
        gid = t["game_id"]

        def taken(events):
            return [e for e in events if e["type"] == "decision.taken" and e["seat"] == "You"]

        def created(events):
            return next(e for e in events if e["type"] == "game.created")["data"]

        # the guest: the host took a card, but not which; the game is seeded, but not with what
        guest = c.get(f"/api/games/{gid}/events").json()["events"]
        (pick,) = taken(guest)
        assert pick["data"] == {"request_id": pick["data"]["request_id"], "hidden": True}
        assert created(guest)["seeded"] is True and "seed" not in created(guest)
        assert "deck_hashes" not in created(guest)
        assert _leaks(guest) == []
        # the socket's catch-up is the same read
        with c.websocket_connect(f"/ws/games/{gid}") as ws:
            assert recv_until(ws, "game.created")["data"].get("seed") is None
            assert recv_until(ws, "decision.taken")["data"] == pick["data"]
        # a signed-out share read
        c.cookies.clear()
        shared = c.get(f"/api/share/games/{gid}/events").json()["events"]
        assert taken(shared)[0]["data"]["hidden"] is True and _leaks(shared) == []
        # the host reads their own pick, and still no seed
        c.cookies.update(t["host_cookies"])
        mine = c.get(f"/api/games/{gid}/events").json()["events"]
        assert taken(mine)[0]["data"]["label"] == TUTORED
        assert "seed" not in created(mine) and created(mine)["seeded"] is True


def test_a_seats_system_line_is_private():
    """`[System] Couldn't pay for <a hand card>` is said to one seat, and
    `redact` drops it for everyone else."""
    import asyncio
    from types import SimpleNamespace

    from fullpod_server.events import EventStream
    from fullpod_server.routes.games import redact
    from fullpod_server.seat_loop import relay_chat

    stream = EventStream()
    game = SimpleNamespace(stream=stream)
    asyncio.run(
        relay_chat(game, SimpleNamespace(seat="You"), {"recent_chat": [f"[System] Couldn't pay for {HAND_CARD}"]})
    )
    (line,) = [e.to_dict() for e in stream.snapshot()]
    assert line["data"]["private"] is True
    assert redact(line, "You", ["You", "P2"]) == line
    assert redact(line, "P2", ["You", "P2"]) is None and redact(line, None, ["You", "P2"]) is None


AI_PICK = "Tutored By The Pilot"
AI_THOUGHT = "I hold the Counterspell in hand for their commander"


class PilotAtTheTable:
    """Two people and an LLM pilot (AI-1): the pilot's library search
    arrives the way the engine record forwards it (`engine_record.
    forward_engine_event` names the card it took), then its reasoning
    (`ai.thought`), then the host is left waiting on a question."""

    def __init__(self, stream, router, **kw):
        self.stream, self.router, self.kw = stream, router, kw

    async def run(self):
        import asyncio
        from types import SimpleNamespace

        from fullpod_server.decisions import DecisionOption
        from fullpod_server.engine_record import forward_engine_event

        guests = self.kw.get("guests") or []
        await self.stream.append(
            "game.created",
            {
                "players": ["You", "P2", "AI-1"],
                "owner": self.kw.get("owner"),
                "visibility": self.kw.get("visibility"),
                "seat_people": {"You": self.kw.get("host_person"), "P2": guests[0]["person"] if guests else None},
                "human_seats": ["You", "P2"],
            },
        )
        record = SimpleNamespace(
            resume_from=None, ai_seats=[SimpleNamespace(user="AI1-x", seat="AI-1")], stream=self.stream
        )
        decision = {"type": "uuid", "id": "p77", "name": AI_PICK}
        await forward_engine_event(
            record, {"type": "decision", "seq": 7, "player": "AI1-x", "query_type": "PICK_TARGET", "response": decision}
        )
        await self.stream.append("ai.thought", {"text": AI_THOUGHT, "option": "idx:2"}, seat="AI-1")
        await self.router.ask("You", "Search your library for a card", [DecisionOption("t1", "Island")])
        await self.router.ask("You", "What do you play?", [DecisionOption("no", "Pass")])
        await asyncio.sleep(3600)


def test_an_ai_seats_picks_and_thoughts_are_hidden_until_the_game_ends(app_env):
    """#123: an LLM pilot's `decision.taken` names the card it tutored and
    its `ai.thought` can name its hand; neither reaches a person at the
    table, a spectator or a share reader while the game runs. The replay of
    the finished game reads them whole."""
    with TestClient(make_app(driver_factory=PilotAtTheTable)) as c:
        t = table_game(c, visibility="public")
        gid = t["game_id"]

        def ai_events(events):
            return [e for e in events if e.get("seat") == "AI-1"]

        guest = c.get(f"/api/games/{gid}/events").json()["events"]
        assert [e["type"] for e in ai_events(guest)] == ["decision.taken"]  # the thought is dropped
        assert ai_events(guest)[0]["data"]["hidden"] is True
        assert AI_PICK not in json.dumps(guest) and AI_THOUGHT not in json.dumps(guest)
        with c.websocket_connect(f"/ws/games/{gid}") as ws:
            assert recv_until(ws, "decision.taken")["data"]["hidden"] is True
        c.cookies.clear()
        c.cookies.update(t["host_cookies"])
        host = json.dumps(c.get(f"/api/games/{gid}/events").json()["events"])
        assert AI_PICK not in host and AI_THOUGHT not in host
        c.cookies.clear()
        shared = json.dumps(c.get(f"/api/share/games/{gid}/events").json()["events"])
        assert AI_PICK not in shared and AI_THOUGHT not in shared

        game = c.app.state.services.registry.get(gid)
        c.portal.call(game.stream.append, "game.finished", {"result": "over"})
        replay = json.dumps(c.get(f"/api/share/games/{gid}/events").json()["events"])
        assert AI_PICK in replay and AI_THOUGHT in replay


def test_another_seats_repeat_lines_keep_the_count_and_lose_the_loops_labels():
    """#126: the "Repeat ×N" lines (`Repeat.armed` / `.ended`) carry the
    round's step labels and the banner's label — the card the seat keeps
    picking, which `loop.repeatable` and the banner are dropped for. Another
    seat, a spectator and a share reader get the count only; the seat
    itself gets its own lines whole (the client's "Repeating… · Stop")."""
    from fullpod_server.bridge_protocol import LoopStep, Repeat
    from fullpod_server.routes.games import redact

    secret, banner = "Search: Demonic Tutor Target", "Isochron Scepter"
    steps = (
        LoopStep(question=("q1",), answer=("idx:0",), key=("k",), label="Cast Dramatic Reversal", acts=True),
        LoopStep(question=("q2",), answer=("idx:3",), key=None, label=secret),
    )
    rep = Repeat(steps, 5, banner, 7, 0)
    humans = ["You", "P2"]
    armed = {"seq": 2, "type": "engine.message", "seat": "You", "data": {**rep.armed(), "game_seq": 40}}
    rep.done = 4  # two rounds of five
    ended = {"seq": 3, "type": "engine.message", "seat": "You", "data": rep.ended("another seat acted")}
    assert redact(armed, "You", humans) == armed and redact(ended, "You", humans) == ended
    for reader in ("P2", None):
        a, e = redact(armed, reader, humans), redact(ended, reader, humans)
        assert secret not in json.dumps([a, e]) and banner not in json.dumps([a, e])
        assert a["data"] == {"text": "Repeating a loop ×5", "repeat": {"times": 5}, "game_seq": 40}
        assert e["data"] == {"text": "Repeated a loop 2 of 5 times", "repeat_ended": True, "done": 2, "times": 5}
    rep.done = 10
    whole = redact({"seq": 4, "type": "engine.message", "seat": "You", "data": rep.ended()}, None, humans)
    assert whole["data"]["text"] == "Repeated a loop 5 times"
    # An AI seat's gameplan is dropped for every reader while the game runs (#126).
    plan = {"seq": 5, "type": "ai.gameplan", "seat": "AI-1", "data": {"deck": "Brew", "plan": "the secret plan"}}
    assert redact(plan, "You", humans) is None and redact(plan, None, humans) is None
