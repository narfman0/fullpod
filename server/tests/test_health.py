"""App health (docs/app-health.md): metrics from fixture streams, stuck
detection, the structured log for a full fake game, alerts, problem reports."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from helpers import HAND_CARD, LOOKED_AT, SEED, TwoHumans, index_games, make_app, sign_in, table_game
from scripted_game import scripted_driver
from starlette.testclient import TestClient

from fullpod_server import health as h
from fullpod_server import reports as rp
from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.game import GameRegistry
from fullpod_server.oplog import JsonFormatter, log_event
from fullpod_server.storage import SqliteStore, default_store


def _write_stream(game_dir, events: list[tuple[str, dict, str | None]], start: float) -> None:
    game_dir.mkdir(parents=True, exist_ok=True)
    with (game_dir / "events.jsonl").open("w") as f:
        for i, (t, data, seat) in enumerate(events):
            row = {"seq": i, "ts": start + i, "type": t, "data": data}
            if seat:
                row["seat"] = seat
            f.write(json.dumps(row) + "\n")


def _pilot_log(game_dir, name: str, model: str, rows: list[dict], start: float) -> None:
    from datetime import UTC, datetime

    with (game_dir / f"{name}_llm.jsonl").open("w") as f:
        f.write(
            json.dumps({"type": "game_start", "model": model, "ts": datetime.fromtimestamp(start, UTC).isoformat()})
            + "\n"
        )
        for i, r in enumerate(rows, start=1):
            f.write(json.dumps({**r, "ts": datetime.fromtimestamp(start + i, UTC).isoformat()}) + "\n")


CREATED = (
    "game.created",
    {"players": ["You", "AI-1"], "seat_labels": {"You": "Me", "AI-1": "Rival"}, "owner": "u1"},
    None,
)


def test_metrics_from_fixture_streams(tmp_path):
    # Pinned to noon UTC: the fixtures are "an hour ago" relative to `now`, and
    # around UTC midnight they used to fall onto yesterday's bucket (a flake).
    now = datetime(2026, 9, 16, 12, tzinfo=UTC).timestamp()
    # Game A: finished cleanly, fast start, one invalid action out of four.
    a = tmp_path / "gameaaaa0001"
    _write_stream(
        a,
        [
            CREATED,
            ("engine.message", {"text": "Table ready in 12s", "setup_seconds": 12.0}, None),
            ("engine.message", {"text": "— Turn 1 (Me) —"}, None),
            ("engine.message", {"text": "— Turn 2 (Rival) —"}, None),
            ("game.finished", {"result": "Winner: Me", "winner": "Me"}, None),
        ],
        now - 3600,
    )
    # `decision_ms` (what the engine waited for) and `llm_ms` (the round trip
    # inside it) are what `pilot.PilotLog` writes; a log from before them is
    # still read, with the gap between lines as the round trip.
    ok = {
        "type": "tool_call",
        "tool": "choose_action",
        "result": json.dumps({"action_pending": True}),
        "decision_ms": 1500,
    }
    bad = {
        "type": "tool_call",
        "tool": "choose_action",
        "result": json.dumps({"error": "index out of range"}),
        "decision_ms": 2500,
    }
    _pilot_log(
        a,
        "AI1-x",
        "claude-haiku-4-5",
        [{"type": "llm_response"}, ok, {"type": "llm_response"}, ok, ok, bad],
        now - 3600,
    )
    # Game B: interrupted (no finish, not live), slow start, an LLM error, an engine error.
    b = tmp_path / "gamebbbb0002"
    _write_stream(
        b,
        [
            CREATED,
            ("engine.message", {"text": "Table ready in 45s", "setup_seconds": 45.0}, None),
            ("error", {"message": "Rival: LLM error #1: RateLimit: slow down"}, None),
            ("error", {"message": "Engine rejected that: nope"}, "You"),
        ],
        now - 1800,
    )
    _pilot_log(b, "AI1-y", "claude-haiku-4-5", [{"type": "llm_response"}, {"type": "llm_error"}], now - 1800)
    # Game D: paused and resumed twice today — once from the engine's saved
    # board, once by replaying its record, which diverged.
    d = tmp_path / "gamedddd0004"
    _write_stream(
        d,
        [
            CREATED,
            ("game.parked", {"reason": "Paused by player", "saved": {"seq": 40, "turn": 3, "bytes": 90000}}, None),
            ("game.resumed", {"replaying": 0, "from_snapshot": True}, None),
            ("game.parked", {"reason": "Paused by player"}, None),
            ("game.resumed", {"replaying": 30}, None),
            ("game.resume_failed", {"why": "game log differs at seq 40"}, None),
        ],
        now - 900,
    )
    # Game C: last week, aborted.
    c = tmp_path / "gamecccc0003"
    _write_stream(
        c, [CREATED, ("game.finished", {"result": "Aborted by player", "aborted": True}, None)], now - 5 * 86400
    )

    ledger = [
        {"ts": now - 3500, "kind": "pilot", "game_id": a.name, "usd": 0.05, "input_tokens": 100, "cache_read": 900},
        {"ts": now - 1700, "kind": "pilot", "game_id": b.name, "usd": 0.01, "input_tokens": 50, "cache_read": 50},
        {"ts": now - 1000, "kind": "gameplan", "game_id": None, "usd": 0.30, "input_tokens": 5000, "cache_read": 0},
    ]
    m = h.metrics(tmp_path, ledger, live_ids=set(), days=14, now=now)
    assert m["games"] == 4
    today = next(d for d in m["days"] if d["started"] >= 2)
    assert today["finished"] == 1 and today["interrupted"] == 2 and today["aborted"] == 0
    assert today["resumed"] == 2 and today["diverged"] == 1  # docs/save-resume.md phase 6
    # Split by mechanism (docs/save-resume.md "Snapshots", #25).
    assert today["resumed_snapshot"] == 1 and today["resumed_replay"] == 1
    assert today["ttfd_median_s"] == 28.5 and today["ttfd_p90_s"] == 45.0
    assert today["usd"] == 0.06 and today["usd_per_game"] == 0.02
    assert today["llm_calls"] == 3 and today["llm_errors"] == 1 and today["llm_error_rate"] == round(1 / 3, 4)
    assert today["actions"] == 4 and today["invalid"] == 1 and today["invalid_rate"] == 0.25
    assert "cache_hit_rate" not in today  # dropped 2026-09-20: noise at Haiku scale
    week = next(d for d in m["days"] if d["aborted"] == 1)
    assert week["started"] == 1 and week["finished"] == 0
    haiku = m["by_model"]["claude-haiku-4-5"]
    assert haiku["actions"] == 4 and haiku["invalid"] == 1 and haiku["invalid_rate"] == 0.25
    assert haiku["latency_median_ms"] == 1000.0  # one second between fixture rows (no llm_ms on them)
    assert haiku["decision_median_ms"] == 1500.0 and today["decision_median_ms"] == 1500.0
    by_id = {g["game_id"]: g for g in m["anomalies"]}
    assert set(by_id) == {b.name, d.name}  # A is clean; C is an ordinary abort
    assert by_id[b.name]["reasons"] == ["interrupted", "1 LLM error", "slow start (45s)", "1 error"]
    assert by_id[d.name]["reasons"] == ["interrupted", "resume diverged"]
    # A shorter window drops the old abort.
    assert h.metrics(tmp_path, ledger, live_ids=set(), days=1, now=now)["games"] == 3
    # The digest renders without blowing up on either shape.
    text = h.digest_text(m, {"today_usd": 0.06, "month_usd": 0.36, "daily_budget_usd": 5.0})
    assert "invalid-action rate 25.0%" in text and b.name in text and "budget $5.00/day" in text
    assert "median decision 1.5s" in text
    assert "2 resumed (1 from the saved board, 1 replayed, 1 diverged)" in text


@dataclass
class _Quiet:
    """A driver that does nothing after creating the game: what a wedged engine looks like."""

    stream: EventStream
    router: DecisionRouter
    ask: bool = False

    async def run(self) -> None:
        await self.stream.append("game.created", {"players": ["You", "AI-1"], "seat_labels": {"You": "Me"}})
        if self.ask:
            from fullpod_server.decisions import DecisionOption

            await self.router.ask("You", "Keep?", [DecisionOption("yes", "Keep")])
        await asyncio.sleep(3600)


async def test_game_row_and_stuck_detection(tmp_path, monkeypatch):
    monkeypatch.setenv("FULLPOD_STUCK_S", "0.05")
    reg = GameRegistry(data_dir=tmp_path, driver_factory=lambda s, r, **kw: _Quiet(s, r))
    game = reg.create(owner="u1")
    await asyncio.sleep(0.01)
    row = h.game_row(game, spend={game.game_id: 0.123})
    assert row["running"] and row["seats"] == {"You": "Me"} and row["turn"] == 0 and row["usd"] == 0.123
    assert row["waiting_on"] == [] and not row["stuck"]
    await asyncio.sleep(0.1)
    assert h.game_row(game)["stuck"]  # quiet, nobody human being waited on
    # A game waiting on a person is never stuck, however long they think.
    reg2 = GameRegistry(data_dir=tmp_path, driver_factory=lambda s, r, **kw: _Quiet(s, r, ask=True))
    game2 = reg2.create(owner="u1")
    await asyncio.sleep(0.1)
    row2 = h.game_row(game2)
    assert row2["waiting_on"] == ["You"] and not row2["stuck"]
    await reg.abort(game.game_id)
    await reg2.abort(game2.game_id)


@dataclass
class _DeadSocket:
    """A driver whose engine connection died under it: what every game sees
    first when the engine JVM exits."""

    stream: EventStream
    router: DecisionRouter

    async def run(self) -> None:
        await self.stream.append("game.created", {"players": ["You", "AI-1"], "seat_labels": {"You": "Me"}})
        raise ConnectionError("seat engine connection closed")


async def test_an_engine_crash_parks_every_game_instead_of_ending_it(tmp_path, monkeypatch):
    """The JVM exits (an OutOfMemoryError exits it on purpose): the watchdog
    parks every game, it doesn't end them — no game.finished, the saved board
    kept, one line saying so, whether the driver was still waiting or had
    already failed on the dead socket (docs/game-runtime.md "The JVM exits")."""
    from fullpod_server.game import ENGINE_CRASH_PARKED
    from fullpod_server.history import SNAPSHOT_FILE

    drivers = iter([_Quiet, _DeadSocket, _DeadSocket])
    reg = GameRegistry(data_dir=tmp_path, driver_factory=lambda s, r, **kw: next(drivers)(s, r))
    live = reg.create(owner="u1")
    failed = reg.create(owner="u1")
    early = reg.create(owner="u1")  # died before there was anything to resume from
    monkeypatch.setattr(
        reg,
        "_resume_state",
        lambda game_id: {"resumable": game_id != early.game_id, "why": "Nothing saved to resume from."},
    )
    for game in (live, failed):
        (tmp_path / game.game_id / SNAPSHOT_FILE).write_bytes(b"board")
    await asyncio.sleep(0.05)
    assert live.running and not failed.running and not early.running

    assert await reg.engine_crashed() == 3
    assert reg.games == {}
    ended = [json.loads(line) for line in (tmp_path / early.game_id / "events.jsonl").read_text().splitlines()]
    assert ended[-2]["type"] == "engine.message" and "this game ends here" in ended[-2]["data"]["text"]
    assert ended[-1]["type"] == "game.finished" and ended[-1]["data"]["aborted"]
    assert "couldn't be parked" in ended[-1]["data"]["result"]
    for game in (live, failed):
        events = [json.loads(line) for line in (tmp_path / game.game_id / "events.jsonl").read_text().splitlines()]
        said = [e for e in events if e["type"] == "engine.message" and e["data"]["text"] == ENGINE_CRASH_PARKED]
        assert len(said) == 1, events
        assert not any(e["type"] == "game.finished" for e in events)
        assert (tmp_path / game.game_id / SNAPSHOT_FILE).exists()
    live_events = [json.loads(line) for line in (tmp_path / live.game_id / "events.jsonl").read_text().splitlines()]
    assert live_events[-1]["type"] == "game.parked" and live_events[-1]["data"]["reason"] == "Game engine crashed"


class _StubEngine:
    """What `SeatEngine` looks like to health once the ops loop has pinged it."""

    running = True
    starting = False

    def __init__(self, games: int | None = 3, orphans: int | None = None):
        self.games_on_engine = games
        self.orphans = orphans

    def info(self) -> dict:
        return {"running": True, "pid": 1, "restarts": 0, "games": self.games_on_engine, "orphans": self.orphans}


async def test_games_alive_on_the_engine_against_the_games_the_app_knows(tmp_path):
    """A game the app has let go of and the engine still holds is an orphan:
    nobody is playing it and nothing will free it (docs/app-health.md)."""
    reg = GameRegistry(data_dir=tmp_path, driver_factory=lambda s, r, **kw: _Quiet(s, r))
    game = reg.create(owner="u1")
    await asyncio.sleep(0.01)
    try:
        hv = h.health(reg, engine_info=_StubEngine(3, 2).info(), engine_state="ready", ledger_rows=[])
        assert hv["engine"]["games"] == 3 and hv["engine"]["games_known"] == 1 and hv["engine"]["orphans"] == 2

        # (the server-error alert rides on a ring buffer the whole suite fills,
        # so this asks about the orphan alert, not the whole banner)
        def orphan_alert(view: dict) -> dict | None:
            return next((a for a in h.alerts(view, {}) if a["key"] == "orphans"), None)

        assert orphan_alert(hv) == {
            "key": "orphans",
            "level": "warn",
            "text": "2 games left on the engine that the app has let go of",
        }
        # The engine holding exactly what the app knows about is the ordinary case.
        even = h.health(reg, engine_info=_StubEngine(1, 0).info(), engine_state="ready", ledger_rows=[])
        assert even["engine"]["orphans"] == 0 and orphan_alert(even) is None
        # No answer from the engine is no comparison, not zero orphans.
        quiet = h.health(reg, engine_info=_StubEngine(None).info(), engine_state="ready", ledger_rows=[])
        assert quiet["engine"]["orphans"] is None and orphan_alert(quiet) is None
        # And the digest carries whatever is alerting right now.
        text = h.digest_text({"days": [], "by_model": {}, "anomalies": []}, {}, h.alerts(hv, {}))
        assert "Alerts right now:" in text and "2 games left on the engine" in text
    finally:
        await reg.abort(game.game_id)


async def test_an_orphan_is_both_counts_at_once_and_twice_over(tmp_path):
    """The registry drops a game before `shutdown()` reaches `end_game`, so the
    ops tick reads both counts together and a difference only counts once it has
    survived a tick — Leave must not raise a ghost orphan (docs/app-health.md)."""
    from types import SimpleNamespace

    from fullpod_server import ops
    from fullpod_server.seat_engine import SeatEngine

    engine = SeatEngine(data_dir=tmp_path)
    engine.games_on_engine = 2
    engine.note_orphans(2)  # the engine holds what the app knows
    assert engine.orphans == 0
    engine.note_orphans(1)  # a game just left the registry; `end_game` is in flight
    assert engine.orphans == 0 and engine.info()["orphans"] == 0
    engine.note_orphans(1)  # still there a tick later: nobody is coming back for it
    assert engine.orphans == 1
    engine.games_on_engine = None  # the engine stopped answering: no comparison
    engine.note_orphans(1)
    assert engine.orphans is None

    # And the pairing is the ops tick's: the app's count is read where the
    # engine's answer lands, not wherever the health view is asked for.
    reg = GameRegistry(data_dir=tmp_path, driver_factory=lambda s, r, **kw: _Quiet(s, r))
    game = reg.create(owner="u1")
    paired: list[int] = []

    async def ping() -> int:
        return 1

    await ops._ping_engine(SimpleNamespace(registry=reg), SimpleNamespace(ping=ping, note_orphans=paired.append))
    assert paired == [1]
    await reg.abort(game.game_id)


def test_status_carries_the_engines_own_game_count(tmp_path, monkeypatch):
    """`/api/status` is where the Health heading and `client.py status` read
    what is live on a box, so the engine's own count sits next to the app's."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app(driver_factory=lambda s, r, **kw: _Quiet(s, r))
    with TestClient(app) as client:
        assert client.get("/api/status").json()["games_on_engine"] is None  # no engine in tests
        app.state.registry.xmage_server = _StubEngine(2)
        assert client.get("/api/status").json()["games_on_engine"] == 2


async def test_engine_ping_counts_games_and_reconnects_after_a_dead_socket(tmp_path):
    """The count comes from the host's own `ping`, over one connection the ops
    loop keeps; a socket that dies with a restart is dropped, not logged at."""
    from types import SimpleNamespace

    from fullpod_server.seat_engine import SeatEngine

    engine = SeatEngine(data_dir=tmp_path)
    engine._proc = SimpleNamespace(returncode=None, pid=1)  # type: ignore[assignment]
    engine.port = 1

    class _FakeClient:
        def __init__(self, answers):
            self.answers = list(answers)
            self.closed = False

        async def call(self, cmd, args=None, timeout=0):
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        async def close(self):
            self.closed = True

    clients = [_FakeClient([{"games": 2}, ConnectionError("seat host connection closed")]), _FakeClient([{"games": 0}])]
    opened: list[_FakeClient] = []

    async def connect():
        opened.append(clients[len(opened)])
        return opened[-1]

    engine.connect = connect  # type: ignore[method-assign]
    assert await engine.ping() == 2 and engine.info()["games"] == 2 and engine.pinged_at
    assert await engine.ping() is None and opened[0].closed and engine.info()["games"] is None
    assert await engine.ping() == 0 and len(opened) == 2  # the next tick reconnects
    engine._proc = None  # type: ignore[assignment]
    assert await engine.ping() is None  # nothing running: nothing to compare


def test_ops_loop_flags_stuck_game_once(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.ops.OPS_INTERVAL_S", 0.05)
    monkeypatch.setattr("fullpod_server.ops.DIGEST_HOUR", "")
    monkeypatch.setenv("FULLPOD_STUCK_S", "0.1")
    with TestClient(make_app(driver_factory=lambda s, r, **kw: _Quiet(s, r))) as client:
        sign_in(client)
        gid = client.post("/api/games", json={}).json()["game_id"]
        deadline = time.time() + 3
        while time.time() < deadline:
            ev = client.get(f"/api/games/{gid}/events").json()["events"]
            if any(e["type"] == "error" and e["data"].get("stuck") for e in ev):
                break
            time.sleep(0.05)
        else:
            raise AssertionError("stuck game never flagged")
        time.sleep(0.3)
        ev = client.get(f"/api/games/{gid}/events").json()["events"]
        assert sum(1 for e in ev if e["type"] == "error" and e["data"].get("stuck")) == 1  # flagged once
        hh = client.get("/api/admin/health").json()
        row = next(g for g in hh["games"] if g["game_id"] == gid)
        assert row["stuck"] and row["stuck_flagged"] and row["errors"] == 1
        assert any(a["key"] == "stuck" for a in hh["alerts"])
        assert client.get("/api/admin/alerts").json()["alerts"]
        client.delete(f"/api/games/{gid}")


def test_structured_log_for_a_full_fake_game(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    caplog.set_level(logging.INFO)
    with TestClient(make_app(driver_factory=scripted_driver)) as client:
        sign_in(client)
        gid = client.post("/api/games", json={}).json()["game_id"]
        with client.websocket_connect(f"/ws/games/{gid}") as ws:
            for _ in range(200):
                msg = json.loads(ws.receive_text())
                if msg["type"] != "event":
                    continue
                e = msg["event"]
                if e["type"] == "decision.requested":
                    ws.send_text(
                        json.dumps(
                            {
                                "type": "decision",
                                "request_id": e["data"]["request_id"],
                                "choice": e["data"]["options"][0]["id"],
                            }
                        )
                    )
                elif e["type"] == "game.finished":
                    break
    lines = [json.loads(JsonFormatter().format(r)) for r in caplog.records if getattr(r, "fullpod_event", None)]
    events = [(ln["event"], ln.get("game_id")) for ln in lines]
    assert ("game.create", gid) in events
    assert ("game.created", gid) in events
    assert ("game.finished", gid) in events
    fin = next(ln for ln in lines if ln["event"] == "game.finished")
    assert fin["level"] == "INFO" and "seconds" in fin and fin["ts"].endswith("Z")


def test_json_formatter_shapes():
    logger = logging.getLogger("fullpod_server.test")
    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append  # type: ignore[method-assign]
    logger.addHandler(handler)
    try:
        log_event(logger, "thing.happened", logging.WARNING, game_id="g1", seat="You")
        logger.info("plain %s", "message")
        try:
            raise ValueError("boom")
        except ValueError:
            logger.exception("crashed")
    finally:
        logger.removeHandler(handler)
    a, b, c = (json.loads(JsonFormatter().format(r)) for r in records)
    assert a == {**a, "level": "WARNING", "event": "thing.happened", "game_id": "g1", "seat": "You"} and "msg" not in a
    assert b["msg"] == "plain message" and "event" not in b
    assert c["msg"] == "crashed" and "ValueError: boom" in c["exc"]


def test_alerts():
    base = {
        "engine": {"state": "ready", "restarts": 0},
        "games": [],
        "stuck_seconds": 300,
        "disk": {"free_bytes": 50 << 30, "low": False},
    }
    assert h.alerts(base, {}) == []
    bad = {
        **base,
        "engine": {"state": "down", "restarts": 2},
        "games": [{"stuck": True}],
        "disk": {"free_bytes": 1 << 29, "low": True},
    }
    keys = [
        a["key"]
        for a in h.alerts(
            bad,
            {
                "budget_warning": True,
                "today_usd": 4,
                "daily_budget_usd": 5,
            },
        )
    ]
    assert keys == ["engine_down", "engine_restarted", "stuck", "disk_low", "budget"]
    assert [a["key"] for a in h.alerts(base, {"over_budget": True})] == ["budget"]


def test_report_problem_live_and_from_history(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    with TestClient(make_app(driver_factory=scripted_driver)) as client:
        sign_in(client)
        gid = client.post("/api/games", json={"visibility": "private"}).json()[
            "game_id"
        ]  # private: the stranger below sees nothing
        with client.websocket_connect(f"/ws/games/{gid}") as ws:
            req = None
            for _ in range(50):
                msg = json.loads(ws.receive_text())
                if msg["type"] == "event" and msg["event"]["type"] == "decision.requested":
                    req = msg["event"]
                    break
            assert req is not None
            r = client.post(
                "/api/reports",
                json={
                    "game_id": gid,
                    "seat": "You",
                    "note": "the keep button did nothing",
                    "expected": "keep the hand",
                    "category": "ui",
                    "cards": ["Sol Ring"],
                    "event_seq": req["seq"],
                    "request_id": req["data"]["request_id"],
                    "kind": "confirm",
                    "context": "T1 Precombat Main/Precombat Main (You-1a2b) YOUR_MAIN",
                    "console": ["TypeError: x is undefined"],
                },
            )
            assert r.status_code == 200, r.text
            rid = r.json()["id"]
        rows = client.get("/api/admin/reports").json()["reports"]
        assert [x["id"] for x in rows] == [rid]
        row = rows[0]
        assert row["note"] == "the keep button did nothing" and row["events"] > 0 and row["category"] == "ui"
        # The step is what the replay-at-step link needs; the list carries it.
        assert row["step"] == {
            "event_seq": req["seq"],
            "request_id": req["data"]["request_id"],
            "kind": "confirm",
            "context": "T1 Precombat Main/Precombat Main (You-1a2b) YOUR_MAIN",
            "turn": 1,
            "phase": "Precombat Main",
        }
        assert row["cards"] == ["Sol Ring"] and "events" in row and "provenance" not in row
        full = client.get(f"/api/admin/reports/{rid}").json()
        assert full["pending"] and full["pending"][0]["seat"] == "You"  # the decision it was stuck on
        assert full["events"][-1]["seq"] == req["seq"]  # the window ends at the reporter's step
        assert full["expected"] == "keep the hand" and full["console"] == ["TypeError: x is undefined"]
        assert full["provenance"]["created"]["players"] and "decks" in full["provenance"]
        # Pointers a consumer follows without composing anything.
        assert full["links"]["replay"] == f"/#replay/{gid}?at={req['seq']}&pov=You"
        assert full["links"]["events"] == f"/api/games/{gid}/events" and full["links"]["engine_record"].endswith(
            "server_game_events.jsonl"
        )
        # A document in the store, not a file under the games: it outlives the
        # game's logs. The list row comes from the record alone; the window is
        # in the capture.
        store = default_store()
        assert store.get(rp.COLLECTION, rid)["event_count"] == len(full["events"])
        assert "events" not in store.get(rp.COLLECTION, rid) and store.get(rp.CAPTURES, rid)["events"] == full["events"]
        assert not (tmp_path / "reports").exists()
        client.delete(f"/api/games/{gid}")
        # The reported game's logs are the reproduction: no deleting them while the report is open.
        assert client.delete(f"/api/games/{gid}/history").status_code == 409
        # From History (game no longer live): events come from disk, no pending decision.
        r = client.post("/api/reports", json={"game_id": gid, "note": "afterwards"})
        assert r.status_code == 200
        later = client.get(f"/api/admin/reports/{r.json()['id']}").json()
        assert later["pending"] == [] and later["step"] == {} and later["events"]
        # An idea from the lobby: no game at all.
        r = client.post("/api/reports", json={"note": "let me name my deck", "category": "idea"})
        assert r.status_code == 200 and r.json()["game_id"] is None
        assert len(client.get("/api/admin/reports").json()["reports"]) == 3
        assert client.get("/api/admin/reports/nope").status_code == 404
        assert client.get(f"/api/admin/reports/{gid}/nope").status_code == 404
        # Someone else can't report a game they weren't in.
        client.cookies.clear()
        sign_in(client, "stranger@example.com")
        assert client.post("/api/reports", json={"game_id": gid, "note": "?"}).status_code == 404
        assert client.get("/api/admin/health").status_code == 403


def test_a_reporter_reads_back_their_report_without_the_capture(tmp_path, monkeypatch):
    """The capture is the whole game — every hand, the pending decisions,
    the seed and every seat's decklist: the owner's, to reproduce the
    problem. The reporter reads back what they wrote (#112)."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    with TestClient(make_app(driver_factory=TwoHumans)) as c:
        t = table_game(c, visibility="public")
        gid = t["game_id"]
        (tmp_path / gid / "secret-brew.dck").write_text("1 Secret Brew Card\n")
        # the guest reports on the live game and reads it back
        r = c.post("/api/reports", json={"game_id": gid, "note": "the host's turn hangs", "category": "stuck"})
        assert r.status_code == 200, r.text
        rid = r.json()["id"]
        mine = c.get(f"/api/reports/{rid}")
        assert mine.status_code == 200
        rec = mine.json()
        assert rec["note"] == "the host's turn hangs" and rec["category"] == "stuck" and rec["game_id"] == gid
        assert rec["events"] == [] and rec["pending"] == [] and rec["provenance"] == {} and "perf" not in rec
        for secret in (HAND_CARD, LOOKED_AT, str(SEED), "Secret Brew Card"):
            assert secret not in mine.text, secret
        # the owner (here the host) reads the whole capture
        c.cookies.clear()
        c.cookies.update(t["host_cookies"])
        whole = c.get(f"/api/reports/{rid}").json()
        assert HAND_CARD in json.dumps(whole["events"]) and LOOKED_AT in json.dumps(whole["events"])
        assert whole["pending"] and whole["provenance"]["decklists"]
        assert c.get(f"/api/admin/reports/{rid}").json()["events"] == whole["events"]


def test_only_a_participant_reports_on_a_recorded_game(tmp_path, monkeypatch):
    """A public game is anyone's to read, but its capture — every decklist
    and the seed — is not: a stranger can't file on it (#112)."""
    from test_api import _paused_game

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    with TestClient(make_app()) as c:
        alice = sign_in(c, "alice@example.com")
        bob = sign_in(c, "bob@example.com")
        d = _paused_game(tmp_path, "pub2", owner=alice, decisions=2, guests={"P2": bob})
        (d / "My-Deck.dck").write_text("1 Secret Brew Card\n1 Island\n")
        ev = [json.loads(x) for x in (d / "events.jsonl").read_text().splitlines()]
        ev[0]["data"]["visibility"] = "public"
        (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in ev))
        index_games(c)
        sign_in(c, "eve@example.com")
        assert c.get("/api/games/pub2/events").status_code == 200, "public: anyone reads the replay"
        assert c.post("/api/reports", json={"game_id": "pub2", "note": "x"}).status_code == 404
        # bob sat at it: he files, and reads back no decklist
        sign_in(c, "bob@example.com")
        r = c.post("/api/reports", json={"game_id": "pub2", "note": "x"})
        assert r.status_code == 200, r.text
        back = c.get(f"/api/reports/{r.json()['id']}")
        assert back.json()["provenance"] == {} and "Secret Brew Card" not in back.text
        # the owner reads the decklists it captured
        sign_in(c)
        assert (
            "1 Secret Brew Card"
            in c.get(f"/api/reports/{r.json()['id']}").json()["provenance"]["decklists"]["My-Deck.dck"]
        )


def test_an_account_files_a_bounded_number_of_reports(tmp_path, monkeypatch):
    """#126: each report copies up to a few hundred KB of capture into the
    store and lands in the owner's queue, so an account files at most
    `REPORTS_PER_HOUR` an hour and holds at most `OPEN_REPORTS_MAX` open;
    past either it is 429 and nothing is stored. The owner is not limited."""
    from test_api import _paused_game

    from fullpod_server.routes import reports as routes

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    with TestClient(make_app()) as c:
        alice = sign_in(c, "alice@example.com")
        _paused_game(tmp_path, "mine", owner=alice, decisions=0)
        index_games(c)
        store = c.app.state.services.reports
        for _ in range(routes.REPORTS_PER_HOUR):
            assert c.post("/api/reports", json={"game_id": "mine", "note": "x"}).status_code == 200
        r = c.post("/api/reports", json={"game_id": "mine", "note": "x"})
        assert r.status_code == 429, r.text
        r = c.post("/api/reports", json={"note": "an idea", "category": "idea"})
        assert r.status_code == 429, "the limit is the account's, with a game or without"
        assert len(store.list(100, user_id=alice)) == routes.REPORTS_PER_HOUR
        # Another account is not counted against this one, and the owner is never limited.
        sign_in(c, "bob@example.com")
        assert c.post("/api/reports", json={"note": "an idea", "category": "idea"}).status_code == 200
        sign_in(c)
        for _ in range(routes.REPORTS_PER_HOUR + 1):
            assert c.post("/api/reports", json={"game_id": "mine", "note": "x"}).status_code == 200

        # The open cap holds past the hour: an account with OPEN_REPORTS_MAX
        # open reports files no more until some close.
        monkeypatch.setattr(routes, "REPORTS_PER_HOUR", 1000)
        carol = sign_in(c, "carol@example.com")
        for _ in range(routes.OPEN_REPORTS_MAX):
            assert c.post("/api/reports", json={"note": "an idea", "category": "idea"}).status_code == 200
        assert c.post("/api/reports", json={"note": "an idea", "category": "idea"}).status_code == 429
        sign_in(c)
        rid = store.list(1, user_id=carol)[0]["id"]
        assert c.patch(f"/api/reports/{rid}", json={"state": "closed"}).status_code == 200
        sign_in(c, "carol@example.com")
        assert c.post("/api/reports", json={"note": "an idea", "category": "idea"}).status_code == 200


def test_a_report_names_a_game_only_by_a_game_id(tmp_path, monkeypatch):
    """#126: `game_id` on a report is a path component (`svc.game_dir`), so
    one that is not a game id — `..`, a path — is 404 before anything reads
    the disk, and `GameRegistry.game_dir` never leaves the games directory."""
    from fullpod_server.game import GameRegistry

    data = tmp_path / "games"
    data.mkdir()
    # A record one level up: `../outside` would have reached it.
    _write_stream(tmp_path / "outside", [("game.created", {"players": ["You"], "visibility": "public"}, None)], 1.0)
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", data)
    with TestClient(make_app()) as c:
        sign_in(c)  # the owner: past every participant check
        for bad in ("../outside", "..", "a/b", "x" * 65):
            r = c.post("/api/reports", json={"game_id": bad, "note": "x"})
            assert r.status_code == 404, (bad, r.text)
    registry = GameRegistry(data)
    for bad in ("../outside", "..", "a/b", ""):
        assert registry.game_dir(bad).parent == data
        assert not registry.game_dir(bad).exists()
    assert registry.game_dir("abc123abc123") == data / "abc123abc123"


def _legacy(path, rid: str, **fields) -> None:
    path.mkdir(parents=True, exist_ok=True)
    rec = {"id": rid, "ts": 1_000_000, "game_id": "abc123abc123", "user": "a@b.c", "events": [], **fields}
    (path / f"{rid}.json").write_text(json.dumps(rec))


def test_reports_import_both_file_layouts_once(tmp_path):
    """The files reports used to be — `games/reports/<id>.json` and the older
    `games/<game>/reports/<id>.json` — come into the store once, normalized,
    and are never read again."""
    reports = rp.ReportStore(SqliteStore(tmp_path / "db.sqlite3"))
    games = tmp_path / "games"
    _legacy(games / "reports", "0a0a0a0a0a", note="at the root", state="on_dev", events=[{"seq": 1}] * 3)
    _legacy(games / "abc123abc123" / "reports", "0123456789", note="under its game")
    # The same report in both places (a migration that stopped half way): the root's copy wins.
    _legacy(games / "abc123abc123" / "reports", "0a0a0a0a0a", note="stale copy")
    (games / "reports" / "broken.json").write_text("{not json")
    assert reports.import_legacy_files(games) == 2
    assert {r["id"] for r in reports.list()} == {"0a0a0a0a0a", "0123456789"}
    root = reports.load("0a0a0a0a0a")
    assert root["note"] == "at the root" and root["state"] == "in_progress" and len(root["events"]) == 3
    # Stored normalized — today's states, no email anywhere — so queries filter on the stored fields.
    stored = reports.store.get(rp.COLLECTION, "0123456789")
    assert stored["state"] == "new" and stored["reporter"] == "a" and "user" not in stored
    assert stored["updated"] == 1_000_000 and stored["event_count"] == 0
    assert "user" not in reports.store.get(rp.CAPTURES, "0123456789")
    assert reports.store.get(rp.COLLECTION, "0a0a0a0a0a")["event_count"] == 3
    # Once: nothing more on a second boot, nor after the sweep has emptied the collection.
    assert reports.import_legacy_files(games) == 0
    assert reports.sweep(keep_days=30, now=1_000_000 + 31 * 86400) == 2  # lifecycle-less: closed by age
    assert reports.list(include_closed=True) == [] and reports.import_legacy_files(games) == 0
    # The files are kept; the store is what is read.
    assert (games / "reports" / "0a0a0a0a0a.json").exists()


def test_report_store_reads_and_sweep(tmp_path):
    reports = rp.ReportStore(SqliteStore(tmp_path / "db.sqlite3"))
    _legacy(tmp_path / "abc123abc123" / "reports", "0123456789", note="old")
    reports.import_legacy_files(tmp_path)
    fresh = reports.save(
        game_id=None,
        user_id="u1",
        reporter="Ann",
        seat=None,
        note="new",
        events=[{"seq": 0, "type": "x", "data": {}}],
        pending=[],
        client="",
        category="idea",
        console=["boom"],
    )
    rows = reports.list()
    assert [r["id"] for r in rows] == [fresh["id"], "0123456789"]
    assert rows[0]["events"] == 1 and "console" not in rows[0] and "event_count" not in rows[0]
    # The capture is its own document; the record carries no payload.
    assert reports.store.get(rp.CAPTURES, fresh["id"])["console"] == ["boom"]
    assert "console" not in reports.store.get(rp.COLLECTION, fresh["id"])
    full = reports.load(fresh["id"])
    assert full["console"] == ["boom"] and full["category"] == "idea" and "event_count" not in full
    assert reports.load("0123456789")["note"] == "old" and reports.load("../etc") is None
    # By reporter, and by game: an open report keeps its game's logs.
    assert [r["id"] for r in reports.list(user_id="u1")] == [fresh["id"]]
    assert reports.has_open("abc123abc123") and not reports.has_open("ffffffffffff")
    # Sweep: closed (or lifecycle-less imported) reports go by age; open ones stay.
    assert reports.sweep(keep_days=30, now=1_000_000 + 31 * 86400) == 1
    assert [r["id"] for r in reports.list()] == [fresh["id"]] and not reports.has_open("abc123abc123")
    assert reports.store.get(rp.CAPTURES, "0123456789") is None  # the capture goes with it
    assert reports.sweep(keep_days=1, now=fresh["ts"] + 10 * 86400) == 0  # still open
    reports.set_state(fresh["id"], "not_a_bug", by="owner")
    assert reports.sweep(keep_days=1, now=time.time() + 10 * 86400) == 1
    assert reports.sweep(keep_days=0) == 0


def test_report_lifecycle(tmp_path):
    reports = rp.ReportStore(SqliteStore(tmp_path / "db.sqlite3"))
    rec = reports.save(
        game_id=None, user_id="u1", reporter="Ann", seat=None, note="x", events=[], pending=[], client=""
    )
    rid = rec["id"]
    assert rec["state"] == "new" and rec["history"][0]["to"] == "new"
    with pytest.raises(rp.Transition):
        reports.set_state(rid, "bogus", by="c")
    # A dropdown: any of the three, in any order.
    assert reports.set_state(rid, "in_progress", by="owner")["state"] == "in_progress"
    assert reports.add_note(rid, author="owner", text="fixed the refMap collapse")["notes"][0]["author"] == "owner"
    assert reports.add_note(rid, author="owner", text="   ") is None
    assert reports.patch(rid, labels=["client", " ui ", "client"], external_ref="https://x/pr/1")["labels"] == [
        "client",
        "ui",
    ]
    r = reports.set_state(rid, "closed", by="owner")
    assert [h["to"] for h in r["history"]] == ["new", "in_progress", "closed"]
    # Closed is done for ever: out of every list unless asked for; the reporter is told what was done.
    assert reports.list() == [] and [x["id"] for x in reports.list(include_closed=True)] == [rid]
    assert reports.queue("closed")[0]["id"] == rid and reports.queue("new") == []
    subject, body = rp.reporter_message(reports.load(rid), "https://h")
    assert subject.startswith("Full Pod: your report is closed") and "fixed the refMap collapse" in body
    assert "turns them off" in body and "https://h" in body  # the email says how to stop these
    assert rp.reporter_message(reports.set_state(rid, "new", by="owner"), "https://h") is None
    assert rp.report_emails(None) and rp.report_emails({}) and not rp.report_emails({"report_emails": False})
    # The first lifecycle's states read as today's three.
    assert reports.set_state(rid, "triaged", by="c")["state"] == "new"
    assert reports.set_state(rid, "on_dev", by="c")["state"] == "in_progress"
    assert reports.set_state(rid, "not_a_bug", by="c")["state"] == "closed"
    # Verify: the reporter closes it, or sends it back to no status with why.
    r = reports.verify(rid, worked=False, by="u1", note="still happens")
    assert r["state"] == "new" and r["notes"][-1]["text"] == "still happens" and r["history"][-1]["verify"] is False
    with pytest.raises(rp.Transition):
        reports.verify(rid, worked=False, by="u1")  # nothing to send back while new
    reports.set_state(rid, "in_progress", by="c")
    assert reports.verify(rid, worked=True, by="u1")["state"] == "closed"
    assert reports.set_state("0000000000", "new", by="c") is None
    assert rp.summary(reports.load(rid))["latest_note"]["text"] == "still happens"


def test_report_queue_lists_legacy_records(tmp_path, monkeypatch):
    """A record from before the report form grew its fields (no category,
    expected, cards, step, client, pending, provenance, console) must list
    through both owner routes: one such record used to 500 the whole queue."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    legacy = tmp_path / "reports"
    legacy.mkdir()
    (legacy / "89e175786e.json").write_text(
        json.dumps(
            {
                "id": "89e175786e",
                "ts": 1_000_000,
                "game_id": "abc123abc123",
                "user": "tester.b@example.com",
                "seat": "You",
                "note": "ability picker",
                "events": [{"seq": 0, "type": "game.started", "data": {}}],
                "state": "in_progress",
                "labels": ["client"],
                "history": [{"ts": 1_000_000, "by": "owner", "from": "new", "to": "in_progress"}],
            }
        )
    )
    with TestClient(make_app(driver_factory=scripted_driver)) as client:
        sign_in(client)
        q = client.get("/api/reports?state=in_progress")
        assert q.status_code == 200, q.text
        (rec,) = q.json()["reports"]
        assert rec["id"] == "89e175786e" and rec["reporter"] == "tester.b" and "user" not in rec
        assert rec["category"] == "" and rec["cards"] == [] and rec["step"] == {} and rec["provenance"] == {}
        assert rec["pending"] == [] and rec["console"] == [] and len(rec["events"]) == 1
        rows = client.get("/api/admin/reports")
        assert rows.status_code == 200, rows.text
        (row,) = rows.json()["reports"]
        assert row["id"] == "89e175786e" and row["events"] == 1 and row["latest_note"] is None
        assert client.get("/api/admin/reports/89e175786e").status_code == 200
        assert rec["latest_note"] is None
        # A note is on the queue row as `latest_note`, the field the next triage run reads.
        assert (
            client.post("/api/reports/89e175786e/notes", json={"text": "Triaged 2026-10-01: filed as #44"}).status_code
            == 200
        )
        (rec,) = client.get("/api/reports?state=in_progress").json()["reports"]
        assert rec["latest_note"]["text"] == "Triaged 2026-10-01: filed as #44" and len(rec["notes"]) == 1
        assert client.get("/api/reports/89e175786e").json()["latest_note"]["text"].startswith("Triaged")


def test_report_queue_api(tmp_path, monkeypatch):
    """The seam: a headless consumer (bearer token) works the queue, the owner
    approves, the reporter verifies and is told."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    with TestClient(make_app(driver_factory=scripted_driver)) as client:
        owner = sign_in(client)
        raw = client.post("/api/auth/tokens", json={"label": "consumer"}).json()["token"]
        consumer = TestClient(client.app, headers={"Authorization": f"Bearer {raw}"})
        # A friend files a report from a game they played.
        client.cookies.clear()
        friend = sign_in(client, "friend@example.com")
        gid = client.post("/api/games", json={}).json()["game_id"]
        for _ in range(50):
            if any(e["type"] == "decision.requested" for e in client.get(f"/api/games/{gid}/events").json()["events"]):
                break
        rid = client.post(
            "/api/reports", json={"game_id": gid, "seat": "You", "note": "keep did nothing", "category": "ui"}
        ).json()["id"]
        # The friend sees their own, in plain words, and nothing else's.
        mine = client.get("/api/reports/mine").json()["reports"]
        assert [r["id"] for r in mine] == [rid] and mine[0]["state"] == "new" and "user" not in mine[0]
        assert client.get("/api/reports").status_code == 403  # the queue is the owner's
        assert client.patch(f"/api/reports/{rid}", json={"state": "triaged"}).status_code == 403
        # The consumer pulls the queue: full capture, reporter name, no email.
        q = consumer.get("/api/reports?state=new").json()["reports"]
        assert [r["id"] for r in q] == [rid]
        assert q[0]["reporter"] == "friend" and "user" not in q[0] and q[0]["events"] and q[0]["provenance"]["created"]
        assert q[0]["user_id"] == friend
        assert consumer.get("/api/reports?state=bogus").status_code == 400
        # Triage: a note and labels, then the state.
        r = consumer.post(f"/api/reports/{rid}/notes", json={"text": "TL;DR: client, refMap; fix: picker"})
        assert r.status_code == 200 and r.json()["latest_note"]["text"].startswith("TL;DR")
        assert consumer.post(f"/api/reports/{rid}/notes", json={"text": " "}).status_code == 400
        r = consumer.patch(
            f"/api/reports/{rid}", json={"state": "in_progress", "labels": ["client"], "external_ref": "gh#12"}
        )
        assert r.status_code == 200 and r.json()["state"] == "in_progress" and r.json()["labels"] == ["client"]
        assert consumer.patch(f"/api/reports/{rid}", json={"state": "nope"}).status_code == 409
        assert consumer.get("/api/reports?state=new").json()["reports"] == []
        # What was done, then closed: the reporter is told, and it leaves the admin list.
        client.cookies.clear()
        sign_in(client)
        consumer.post(f"/api/reports/{rid}/notes", json={"text": "test this: keep on the mulligan"})
        r = consumer.patch(f"/api/reports/{rid}", json={"state": "closed"})
        assert r.status_code == 200 and r.json()["state"] == "closed"
        notices = client.get("/api/admin/health").json()["notices"]
        assert notices and notices[-1]["email"] == "friend@example.com" and "test this" in notices[-1]["text"]
        assert client.get("/api/admin/reports").json()["reports"] == []  # closed is gone for ever
        # The reporter sees it closed; the owner can read any report, a stranger none.
        client.cookies.clear()
        sign_in(client, "friend@example.com")
        assert client.get(f"/api/reports/{rid}").json()["state"] == "closed"
        assert client.get("/api/reports/mine").json()["reports"] == []
        r = client.post(f"/api/reports/{rid}/verify", json={"worked": False, "note": "no it isn't"})
        assert r.status_code == 200 and r.json()["state"] == "new"
        # The reporter turns the closing email off: the next close is silent,
        # the notes still reach the Account sheet, and /api/me says so.
        assert client.get("/api/me").json()["report_emails"] is True
        assert client.post("/api/me/report-emails", json={"enabled": False}).json() == {"report_emails": False}
        assert client.get("/api/me").json()["report_emails"] is False
        consumer.post(f"/api/reports/{rid}/notes", json={"text": "second try"})
        assert consumer.patch(f"/api/reports/{rid}", json={"state": "closed"}).json()["state"] == "closed"
        assert [n["text"] for n in client.get(f"/api/reports/{rid}").json()["notes"]][-1] == "second try"
        client.cookies.clear()
        sign_in(client)
        notices = client.get("/api/admin/health").json()["notices"]
        assert not any("second try" in n["text"] for n in notices)
        client.cookies.clear()
        sign_in(client, "stranger@example.com")
        assert client.get(f"/api/reports/{rid}").status_code == 404
        assert client.post(f"/api/reports/{rid}/verify", json={"worked": False}).status_code == 404
        assert client.get("/api/reports/mine").json()["reports"] == []
        assert owner  # the token belonged to the owner; its actions are logged as the owner


def test_a_reporter_cannot_make_the_box_send_mail(tmp_path, monkeypatch):
    """The reporter's own verify flipped a report closed and back without
    limit, and every close emailed them through Resend, past the day's cap
    (#121). Now their verify sends nothing, is taken only when it moves a
    report the owner moved, and the owner's close emails them once."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.setenv("FULLPOD_PUBLIC_URL", "https://pod.example")
    sent: list[dict] = []
    app = make_app(driver_factory=scripted_driver)
    with TestClient(app) as client:
        app.state.services.links.sender.post = sent.append
        sign_in(client)
        raw = client.post("/api/auth/tokens", json={"label": "owner"}).json()["token"]
        owner = TestClient(client.app, headers={"Authorization": f"Bearer {raw}"})
        client.cookies.clear()
        sign_in(client, "tester@example.com")
        rid = client.post("/api/reports", json={"note": "an idea", "category": "idea"}).json()["id"]
        verify = lambda worked: client.post(f"/api/reports/{rid}/verify", json={"worked": worked}).status_code  # noqa: E731
        # Untouched by the owner: nothing to verify, either way.
        assert verify(True) == 409 and verify(False) == 409
        assert owner.patch(f"/api/reports/{rid}", json={"state": "in_progress"}).status_code == 200
        assert verify(True) == 200 and verify(True) == 409  # closed by the reporter, once
        assert verify(False) == 200 and verify(False) == 409  # back to new: the owner's move again
        assert [verify(w) for w in (True, False) * 60] == [409] * 120
        assert sent == []  # the reporter's own answers mail nobody
        # The owner closes it: the reporter hears, once per report.
        assert owner.patch(f"/api/reports/{rid}", json={"state": "closed"}).status_code == 200
        assert [m["to"] for m in sent] == [["tester@example.com"]] and "closed" in sent[0]["subject"]
        owner.patch(f"/api/reports/{rid}", json={"state": "new"})
        owner.patch(f"/api/reports/{rid}", json={"state": "closed"})
        assert len(sent) == 1


def test_digest_news_only_when_something_broke():
    """The digest goes out only when something broke (owner decision,
    2026-10-10): an error every day it stays up, a warning or an anomalous
    game only the first time."""
    err = {"key": "engine_down", "level": "error", "text": "down"}
    warn = {"key": "orphans", "level": "warn", "text": "2 games left on the engine"}
    bad = {"game_id": "g1", "reasons": ["interrupted"]}
    # A quiet day: nothing to say.
    send, last = h.digest_news([], [], {})
    assert not send
    # An anomalous game is news once; the next day it is not.
    send, last = h.digest_news([], [bad], last)
    assert send and last["games"] == ["g1"]
    assert not h.digest_news([], [bad], last)[0]
    # A warning is news once, and again only if its text moves.
    send, last = h.digest_news([warn], [bad], last)
    assert send
    assert not h.digest_news([warn], [bad], last)[0]
    assert h.digest_news([{**warn, "text": "3 games left on the engine"}], [], last)[0]
    # A warning that cleared and came back is news again.
    _, cleared = h.digest_news([], [], last)
    assert h.digest_news([warn], [], cleared)[0]
    # An error is news every day it stays up.
    send, last = h.digest_news([err], [], last)
    assert send and h.digest_news([err], [], last)[0]


async def test_quiet_day_sends_no_digest(tmp_path, monkeypatch):
    """Through the ops loop's step: a quiet day marks the date and sends
    nothing; a day with an alert up sends, once."""
    from types import SimpleNamespace

    from fullpod_server import ops

    monkeypatch.setattr(ops, "DIGEST_HOUR", "0")
    monkeypatch.setattr(ops, "owner_email", lambda: "owner@example.com")
    sent: list[str] = []
    store = SqliteStore(tmp_path / "db.sqlite3")
    up: list[dict] = []
    monkeypatch.setattr(ops, "metrics", lambda *a, **kw: {"days": [], "by_model": {}, "anomalies": [], "games": 0})
    monkeypatch.setattr(ops, "alerts", lambda health, usage: list(up))
    monkeypatch.setattr(ops, "ledger", lambda: SimpleNamespace(rows=lambda: [], summary=lambda: {}))
    svc = SimpleNamespace(
        flags=SimpleNamespace(store=store),
        registry=SimpleNamespace(index=None, games={}),
        health=lambda: {},
        links=SimpleNamespace(
            sender=SimpleNamespace(kind="paste", notify=lambda to, subject, text: sent.append(subject))
        ),
    )
    await ops._maybe_send_digest(svc)
    assert sent == [] and store.get("ops", "digest")["last"] == datetime.now(UTC).date().isoformat()
    # Same day, something breaks: the day is already done.
    up.append({"key": "engine_down", "level": "error", "text": "down"})
    await ops._maybe_send_digest(svc)
    assert sent == []
    # The next day it goes out.
    store.put("ops", "digest", {**store.get("ops", "digest"), "last": "2000-01-01"})
    await ops._maybe_send_digest(svc)
    assert len(sent) == 1 and sent[0].startswith("Full Pod digest")
