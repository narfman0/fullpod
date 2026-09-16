"""App health (docs/app-health.md): metrics from fixture streams, stuck
detection, the structured log for a full fake game, alerts, problem reports."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass

import pytest
from helpers import make_app, sign_in
from scripted_game import scripted_driver
from starlette.testclient import TestClient

from fullpod_server import health as h
from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.game import GameRegistry
from fullpod_server.oplog import JsonFormatter, log_event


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
    now = time.time()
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
    ok = {"type": "tool_call", "tool": "choose_action", "result": json.dumps({"action_pending": True})}
    bad = {"type": "tool_call", "tool": "choose_action", "result": json.dumps({"error": "index out of range"})}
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
    # Game D: paused and resumed twice today, the second resume diverged.
    d = tmp_path / "gamedddd0004"
    _write_stream(
        d,
        [
            CREATED,
            ("game.parked", {"reason": "Paused by player"}, None),
            ("game.resumed", {"replaying": 12}, None),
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
    assert today["ttfd_median_s"] == 28.5 and today["ttfd_p90_s"] == 45.0
    assert today["usd"] == 0.06 and today["usd_per_game"] == 0.02
    assert today["llm_calls"] == 3 and today["llm_errors"] == 1 and today["llm_error_rate"] == round(1 / 3, 4)
    assert today["actions"] == 4 and today["invalid"] == 1 and today["invalid_rate"] == 0.25
    assert today["cache_hit_rate"] == round(950 / 1100, 3)  # gameplan rows don't count
    week = next(d for d in m["days"] if d["aborted"] == 1)
    assert week["started"] == 1 and week["finished"] == 0
    haiku = m["by_model"]["claude-haiku-4-5"]
    assert haiku["actions"] == 4 and haiku["invalid"] == 1 and haiku["invalid_rate"] == 0.25
    assert haiku["latency_median_ms"] == 1000.0  # one second between fixture rows
    by_id = {g["game_id"]: g for g in m["anomalies"]}
    assert set(by_id) == {b.name, d.name}  # A is clean; C is an ordinary abort
    assert by_id[b.name]["reasons"] == ["interrupted", "1 LLM error", "slow start (45s)", "1 error"]
    assert by_id[d.name]["reasons"] == ["interrupted", "resume diverged"]
    # A shorter window drops the old abort.
    assert h.metrics(tmp_path, ledger, live_ids=set(), days=1, now=now)["games"] == 3
    # The digest renders without blowing up on either shape.
    text = h.digest_text(m, {"today_usd": 0.06, "month_usd": 0.36, "daily_budget_usd": 5.0})
    assert "invalid-action rate 25.0%" in text and b.name in text and "budget $5.00/day" in text
    assert "2 resumed (1 diverged)" in text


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


def test_ops_loop_flags_stuck_game_once(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.OPS_INTERVAL_S", 0.05)
    monkeypatch.setattr("fullpod_server.app.DIGEST_HOUR", "")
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
        "pool_starved": False,
        "disk": {"free_bytes": 50 << 30, "low": False},
    }
    assert h.alerts(base, {}) == []
    bad = {
        **base,
        "engine": {"state": "down", "restarts": 2},
        "games": [{"stuck": True}],
        "pool_starved": True,
        "disk": {"free_bytes": 1 << 29, "low": True},
    }
    keys = [
        a["key"]
        for a in h.alerts(
            bad,
            {
                "cache_warning": True,
                "cache_hit_rate": 0.4,
                "budget_warning": True,
                "today_usd": 4,
                "daily_budget_usd": 5,
            },
        )
    ]
    assert keys == ["engine_down", "engine_restarted", "stuck", "pool_starved", "disk_low", "cache", "budget"]
    assert [a["key"] for a in h.alerts(base, {"over_budget": True})] == ["budget"]


def test_report_problem_live_and_from_history(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    with TestClient(make_app(driver_factory=scripted_driver)) as client:
        sign_in(client)
        gid = client.post("/api/games", json={}).json()["game_id"]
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
        # Stored at the data root, not under the game: it outlives the game's logs.
        assert (tmp_path / "reports" / f"{rid}.json").exists()
        client.delete(f"/api/games/{gid}")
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


def test_reports_legacy_location_and_sweep(tmp_path):
    # A report filed before 2026-09-16 sits under its game; it is still listed,
    # readable at the old two-segment route, and swept by age like the rest.
    old = tmp_path / "abc123abc123" / "reports"
    old.mkdir(parents=True)
    (old / "0123456789").with_suffix(".json").write_text(
        json.dumps({"id": "0123456789", "ts": 1_000_000, "game_id": "abc123abc123", "note": "old", "events": []})
    )
    fresh = h.save_report(
        tmp_path, game_id=None, user="u", seat=None, note="new", events=[], pending=[], client="", category="idea"
    )
    ids = [r["id"] for r in h.list_reports(tmp_path)]
    assert ids == [fresh["id"], "0123456789"]
    assert h.load_report(tmp_path, "0123456789") is None  # not at the root
    assert h.load_report(tmp_path, "0123456789", "abc123abc123")["note"] == "old"
    assert h.load_report(tmp_path, fresh["id"])["category"] == "idea"
    assert h.load_report(tmp_path, "../etc") is None
    assert h.sweep_reports(tmp_path, keep_days=30, now=1_000_000 + 31 * 86400) == 1
    assert [r["id"] for r in h.list_reports(tmp_path)] == [fresh["id"]]
    assert h.sweep_reports(tmp_path, keep_days=0) == 0


def test_admin_health_and_metrics_endpoints(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    with TestClient(make_app(driver_factory=scripted_driver)) as client:
        sign_in(client)
        gid = client.post("/api/games", json={}).json()["game_id"]
        for _ in range(50):  # until the scripted driver asks its first question
            if any(e["type"] == "decision.requested" for e in client.get(f"/api/games/{gid}/events").json()["events"]):
                break
            time.sleep(0.02)
        hh = client.get("/api/admin/health").json()
        assert hh["engine"]["state"] == "off" and hh["disk"]["free_bytes"] > 0
        assert [g["game_id"] for g in hh["games"]] == [gid] and hh["games"][0]["waiting_on"] == ["You"]
        assert isinstance(hh["recent_errors"], list) and "alerts" in hh
        # What is deployed: stamped by the image build, "dev" from a checkout.
        assert hh["version"]["sha"] == "dev" and hh["version"]["engine_pin"]
        assert client.get("/api/status").json()["version"] == hh["version"]
        m = client.get("/api/admin/metrics?days=7").json()
        assert m["games"] == 1 and m["days"][0]["started"] == 1 and m["by_model"] == {}
        client.delete(f"/api/games/{gid}")


@pytest.mark.parametrize("path", ["/api/admin/health", "/api/admin/metrics", "/api/admin/alerts", "/api/admin/reports"])
def test_health_routes_are_owner_only(tmp_path, monkeypatch, path):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    with TestClient(make_app()) as client:
        sign_in(client, "friend@example.com")
        assert client.get(path).status_code == 403
