"""The table's CPU speed (docs/ai-opponents.md "CPU speed"): what reaches the
engine at `create_game`, the host's mid-game change (`POST …/cpu-speed` →
`set {seat, max_think_secs}` on every CPU seat and `rules.changed`), and a
resume re-applying the last one. A fake client stands in for the SeatHost
JVM; the API half runs on the scripted driver."""

import json
import random

import pytest
from helpers import make_app, sign_in
from scripted_game import scripted_driver
from starlette.testclient import TestClient
from test_api import _paused_game
from test_seat_assembly import _game as _assembly_game

from fullpod_server.game import record_rules
from fullpod_server.models import TableRules
from fullpod_server.seats import cpu_think_secs


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Games in `tmp_path`, and no card index to build: these routes read no
    card, and the app's lifespan would otherwise need one another test built
    first."""
    monkeypatch.setattr("fullpod_server.card_data.CardIndex.build", lambda self, **kw: None)
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    return tmp_path


class FakeClient:
    """Answers every call `{"ok": True}` and remembers it."""

    def __init__(self):
        self.calls = []

    async def call(self, cmd, args=None, timeout=None):
        self.calls.append((cmd, args or {}))
        return {"ok": True}

    async def close(self):
        pass


class FakeEngine:
    def __init__(self):
        self.client = FakeClient()

    async def connect(self):
        return self.client


async def _started(tmp_path, monkeypatch, rules):
    """An XMageGame run through `create_game` against the fake engine (a CPU
    seat and an LLM seat), stopped before play."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    engine = FakeEngine()
    game = _assembly_game(tmp_path, ai_decks=[{"cpu": True}, None], engine=engine, rules=rules)

    async def no_play(started):
        pass

    async def no_plans(seats):
        pass

    monkeypatch.setattr(game, "_play", no_play)
    monkeypatch.setattr(game, "_prepare_gameplans", no_plans)
    monkeypatch.setattr("fullpod_server.xmage_game.LLMPilot", lambda *a, **k: _NoPilot())
    monkeypatch.setattr("fullpod_server.xmage_game.llm.require", lambda: None)
    await game._run(random.Random(3))
    return game, engine.client


class _NoPilot:
    async def run(self):
        pass


def test_speeds_are_quick_by_default_and_unknown_values_fall_back():
    assert [cpu_think_secs(s) for s in ("quick", "normal", "patient")] == [2, 4, 8]
    assert cpu_think_secs(None) == 2 and cpu_think_secs("glacial") == 2
    assert TableRules().cpu_speed == "quick"
    assert TableRules.model_validate({"cpu_speed": "Patient"}).cpu_speed == "patient"
    assert TableRules.model_validate({"cpu_speed": "ludicrous"}).cpu_speed == "quick"


async def test_create_game_gives_every_cpu_seat_the_tables_speed(tmp_path, monkeypatch):
    game, client = await _started(tmp_path, monkeypatch, {"cpu_speed": "patient"})
    create = next(a for c, a in client.calls if c == "create_game")
    cpus = [s for s in create["seats"] if s["kind"] == "cpu"]
    assert len(cpus) == 1 and cpus[0]["max_think_secs"] == 8
    assert all("max_think_secs" not in s for s in create["seats"] if s["kind"] != "cpu")
    # The window ceiling is not a setting: the same whatever the speed.
    assert create["cpu_window_secs"] == 8
    created = next(e for e in game.stream.snapshot() if e.type == "game.created").data
    assert created["rules"]["cpu_speed"] == "patient" and created["cpu"]["max_think_secs"] == 8


async def test_a_table_without_a_speed_plays_quick(tmp_path, monkeypatch):
    _, client = await _started(tmp_path, monkeypatch, {})
    create = next(a for c, a in client.calls if c == "create_game")
    assert {s["max_think_secs"] for s in create["seats"] if s["kind"] == "cpu"} == {2}


async def test_every_seat_is_created_with_its_stream_id(tmp_path, monkeypatch):
    """#24: the engine addresses a seat by the stream's seat id, and a saved
    board records it; the username is only XMage's name for the player."""
    game, client = await _started(tmp_path, monkeypatch, {})
    create = next(a for c, a in client.calls if c == "create_game")
    by_id = {s["id"]: s["name"] for s in create["seats"]}
    assert by_id == {h.seat: h.user for h in game.human_seats} | {a.seat: a.user for a in game.ai_seats}
    assert "You" in by_id and all(i != n for i, n in by_id.items())


async def test_a_change_mid_game_tells_every_cpu_seat_and_no_pilot(tmp_path, monkeypatch):
    game, client = await _started(tmp_path, monkeypatch, {"cpu_speed": "quick"})
    client.calls.clear()
    assert await game.set_cpu_speed("normal") == 1
    # Addressed by seat id, never the engine username (#24).
    cpu_seats = [a.seat for a in game.ai_seats if a.cpu]
    assert client.calls == [("set", {"game_id": game.game_dir.name, "seat": s, "max_think_secs": 4}) for s in cpu_seats]
    assert game.rules["cpu_speed"] == "normal"


async def test_a_change_the_engine_refuses_is_not_remembered(tmp_path, monkeypatch):
    """A `set` that fails leaves the rule at the speed the stream says, so
    the host's retry sends again instead of being a silent no-op."""
    game, client = await _started(tmp_path, monkeypatch, {"cpu_speed": "quick"})

    async def refuse(cmd, args=None, timeout=None):
        raise RuntimeError("engine gone")

    client.call = refuse
    with pytest.raises(RuntimeError):
        await game.set_cpu_speed("normal")
    assert game.rules["cpu_speed"] == "quick"
    client.call = FakeClient.call.__get__(client)
    client.calls.clear()
    assert await game.set_cpu_speed("normal") == 1
    assert game.rules["cpu_speed"] == "normal" and len(client.calls) == 1


async def test_a_change_before_the_engine_game_is_only_remembered(tmp_path):
    game = _assembly_game(tmp_path, ai_decks=[{"cpu": True}])
    game.client = FakeClient()
    assert await game.set_cpu_speed("patient") == 0
    assert game.client.calls == [] and game.rules["cpu_speed"] == "patient"


def test_record_rules_lays_each_change_over_game_created():
    events = [
        {"type": "game.created", "data": {"rules": {"free_mulligans": 1, "cpu_speed": "quick"}}},
        {"type": "rules.changed", "data": {"cpu_speed": "patient", "by": "u1"}},
        {"type": "rules.changed", "data": {"cpu_speed": "normal", "by": "u1"}},
    ]
    assert record_rules(events) == {"free_mulligans": 1, "cpu_speed": "normal"}
    assert record_rules([]) == {}


class _CpuDriver:
    """The scripted game plus the engine driver's `set_cpu_speed`."""

    def __init__(self, stream, router, **kw):
        self.inner = scripted_driver(stream, router, **kw)
        self.kw = kw
        self.speeds = []

    async def run(self):
        await self.inner.run()

    async def set_cpu_speed(self, speed):
        self.speeds.append(speed)
        return 3


def _events(client, gid):
    return client.get(f"/api/games/{gid}/events").json()["events"]


def test_the_host_changes_the_speed_mid_game_and_the_stream_says_so(home):
    app = make_app(driver_factory=_CpuDriver)
    with TestClient(app) as client:
        sign_in(client)
        gid = client.post("/api/games", json={"rules": {"cpu_speed": "patient"}}).json()["game_id"]
        driver = app.state.registry.get(gid).driver
        assert driver.kw["rules"]["cpu_speed"] == "patient"

        r = client.post(f"/api/games/{gid}/cpu-speed", json={"cpu_speed": "quick"})
        assert r.status_code == 200, r.text
        assert r.json() == {"game_id": gid, "cpu_speed": "quick", "seats": 3}
        assert driver.speeds == ["quick"]
        changed = [e for e in _events(client, gid) if e["type"] == "rules.changed"]
        assert [e["data"]["cpu_speed"] for e in changed] == ["quick"] and changed[0]["data"]["by"]
        assert any("set the CPUs to Quick (2 s a think)" in e["data"].get("text", "") for e in _events(client, gid))

        # The same speed again changes nothing and records nothing.
        assert client.post(f"/api/games/{gid}/cpu-speed", json={"cpu_speed": "quick"}).json()["seats"] == 0
        assert driver.speeds == ["quick"]
        assert len([e for e in _events(client, gid) if e["type"] == "rules.changed"]) == 1
        # Only the three speeds.
        assert client.post(f"/api/games/{gid}/cpu-speed", json={"cpu_speed": "ludicrous"}).status_code == 422

        # Anyone else who can see the (public) game may not.
        client.cookies.clear()
        sign_in(client, "friend@example.com")
        assert client.post(f"/api/games/{gid}/cpu-speed", json={"cpu_speed": "normal"}).status_code == 403
        assert client.post("/api/games/nope/cpu-speed", json={"cpu_speed": "normal"}).status_code == 404
        assert driver.speeds == ["quick"]


def test_a_resume_re_applies_the_last_speed(home):
    d = _paused_game(home, "sp1")
    lines = [json.loads(line) for line in (d / "events.jsonl").read_text().splitlines()]
    lines[0]["data"]["rules"] = {"free_mulligans": 1, "starting_player": "roll", "chat": True, "cpu_speed": "quick"}
    lines.append({"seq": 20, "ts": 3.0, "type": "rules.changed", "data": {"cpu_speed": "patient", "by": "u1"}})
    (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in lines))
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        assert client.post("/api/games/sp1/resume").status_code == 200
        game = app.state.registry.get("sp1")
        # The driver builds the engine game from these (create_game's seat
        # max_think_secs, which the engine re-applies over a saved board's).
        assert game.driver.kw["rules"] == {
            "free_mulligans": 1,
            "starting_player": "roll",
            "chat": True,
            "cpu_speed": "patient",
        }
        assert game.rules["cpu_speed"] == "patient"
