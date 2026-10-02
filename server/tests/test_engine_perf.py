"""The engine's perf records (docs/engine.md "Perf records"): what the game
driver puts on the stream, the per-game rollup Health and the report
capture read."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from fullpod_server import health as h
from fullpod_server import reports as rp
from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.seats import AISeat
from fullpod_server.xmage_game import BUSY_MS, HumanSeat, XMageGame


def _game(tmp_path):
    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    game = XMageGame(stream, DecisionRouter(stream=stream), tmp_path)
    game.display = {"You-1": "You", "CPU1-1": "Riku"}
    stream.rewrite = lambda _t, d: d
    game.human_seats = [HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")]
    game.ai_seats = [
        AISeat(
            seat="AI-1", user="CPU1-1", deck={"name": "d", "cards": []}, dck=tmp_path / "a.dck", label="Riku", cpu=True
        )
    ]
    return game, stream


def _events(tmp_path):
    return [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]


THINK = {
    "kind": "cpu_think",
    "seat": "CPU1-1",
    "turn": 27,
    "step": "PRECOMBAT_MAIN",
    "ms": 3001,
    "cap_s": 3,
    "timed_out": True,
    "nodes": 212,
    "depth": 4,
    "permanents": 54,
    "stack": 1,
    "at": 1,
}


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def call(self, cmd, args=None, timeout=None):
        self.calls.append((cmd, args or {}))
        return self.responses.pop(0)


async def test_perf_records_and_busy_reach_the_stream_by_seat(tmp_path):
    game, _ = _game(tmp_path)
    busy = {"seat": "CPU1-1", "kind": "cpu_think", "since_ms": 1600, "cap_s": 3, "key": "cpu_think:CPU1-1:9"}
    game.client = FakeClient(
        [
            {"ok": True, "action_pending": False, "busy": busy, "perf": [THINK]},
            {"ok": True, "action_pending": False, "busy": busy},  # the same think: nothing new
            {"ok": True, "action_pending": False, "busy": None},
        ]
    )
    h_ = game.human_seats[0]
    for _ in range(3):
        await game.next_decision(h_)
    cmd, args = game.client.calls[0]
    assert cmd == "next_decision" and args["busy_ms"] == BUSY_MS and args["busy_known"] == ""
    assert game.client.calls[1][1]["busy_known"] == "cpu_think:CPU1-1:9"
    evs = _events(tmp_path)
    perf = [e for e in evs if e["type"] == "engine.perf"]
    assert len(perf) == 1 and perf[0]["data"]["records"][0]["seat"] == "AI-1"
    assert [e["data"] for e in evs if e["type"] == "engine.busy"] == [
        {"kind": "cpu_think", "seat": "AI-1", "since_ms": 1600, "cap_s": 3},
        {"kind": None},
    ]


def test_rollup_and_report_capture():
    records = [
        THINK,
        {**THINK, "ms": 40, "timed_out": False},
        {**THINK, "ms": 0, "timed_out": False, "memo": True},
        {"kind": "cpu_window", "seat": "AI-1", "ms": 3100, "thinks": 1},
        {"kind": "table_window", "seat": "You", "ms": 3041, "thinks": 3, "held": 2},
        {"kind": "snapshot", "seq": 7, "bytes": 4_800_000, "ms": 6200, "park_wait_ms": 3},
        {"kind": "snapshot", "seq": 9, "ms": 12, "park_wait_ms": 3, "aborted": True},
        {"kind": "answer_blocked", "seat": "You", "ms": 900, "by": "snapshot"},
    ]
    r = h.perf_rollup(records)
    # The memo's pass is counted apart, not timed: two simulations, one memo.
    assert r["thinks"] == 2 and r["memos"] == 1 and r["timeouts"] == 1 and r["think_max_ms"] == 3001
    assert r["think_p50_ms"] == round((3001 + 40) / 2, 1)
    assert r["window_p50_ms"] == 3100 and r["table_window_max_ms"] == 3041
    assert r["snapshots"] == 1 and r["snapshots_aborted"] == 1 and r["snapshot_max_mb"] == 4.8
    assert r["answer_blocked_ms"] == 900
    assert r["by_seat"]["CPU1-1"]["timeouts"] == 1

    events = [
        {"seq": 1, "type": "engine.perf", "data": {"records": records}},
        {"seq": 2, "type": "engine.busy", "data": {"kind": "cpu_think", "seat": "AI-1", "since_ms": 1500}},
    ]
    cap = rp.report_perf(events)
    assert cap is not None and len(cap["records"]) == len(records)
    assert cap["rollup"]["timeouts"] == 1 and "think_ms" not in cap["rollup"]
    assert cap["busy"]["seat"] == "AI-1"
    assert rp.report_perf([{"seq": 1, "type": "engine.message", "data": {}}]) is None


def test_health_has_an_xmage_cpu_row_and_perf_anomalies(tmp_path):
    now = datetime(2026, 9, 16, 12, tzinfo=UTC).timestamp()
    g = tmp_path / "gamecpu00001"
    g.mkdir()
    rows = [
        {"type": "game.created", "data": {"players": ["You", "AI-1"], "mode": "xmage", "cpu_seats": ["AI-1"]}},
        {"type": "engine.message", "data": {"text": "Table ready in 5s", "setup_seconds": 5.0}},
        {
            "type": "engine.perf",
            "data": {
                "records": [THINK, THINK, THINK, {"kind": "cpu_window", "seat": "AI-1", "ms": 9000, "thinks": 3}]
                + [{"kind": "snapshot", "seq": 3, "bytes": 1_000_000, "ms": 7000, "park_wait_ms": 1}]
            },
        },
    ]
    with (g / "events.jsonl").open("w") as f:
        for i, row in enumerate(rows):
            f.write(json.dumps({"seq": i, "ts": now - 600 + i, **row}) + "\n")
    m = h.metrics(tmp_path, [], live_ids=set(), now=now)
    cpu = m["by_model"]["xmage-cpu"]
    assert cpu["calls"] == 3 and cpu["actions"] == 1 and cpu["decision_median_ms"] == 9000 and cpu["timeouts"] == 3
    (anomaly,) = m["anomalies"]
    assert "CPU thinks hit the cap 3 times" in anomaly["reasons"]
    assert "snapshot write 7s" in anomaly["reasons"]


async def test_the_saved_board_is_the_engines_status_with_its_turn_from_the_record(tmp_path):
    """`saved_board` (#25, `game.parked.saved`): the engine's `snapshot`
    status gives the seq and size; the turn and the answers since are read
    off this session's record, whose seqs are the game's."""
    game, _ = _game(tmp_path)
    record = [
        {"seq": 2, "type": "turn_change", "turn": 1},
        {"seq": 8, "type": "decision", "response": {"type": "boolean", "value": False}},
        {"seq": 30, "type": "turn_change", "turn": 2},
        {"seq": 41, "type": "decision", "response": {"type": "uuid", "id": "p1"}},  # the board's question
        {"seq": 44, "type": "decision", "response": {"type": "uuid", "id": "p2"}},  # answered since
        {"seq": 50, "type": "turn_change", "turn": 3},
        {"seq": 52, "type": "decision", "response": {"type": "open"}},  # asked, never answered
    ]
    (tmp_path / "server_game_events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in record))
    game.engine_game = True
    game.client = FakeClient([{"path": "x", "seq": 41, "bytes": 123456, "ms": 30, "error": None}])
    assert await game.saved_board() == {"seq": 41, "turn": 2, "bytes": 123456, "answers_since": 1}
    # `final`: the engine stops writing at this read, so it names the file that stays (#50).
    assert game.client.calls == [("snapshot", {"game_id": tmp_path.name, "final": True})]
    # The engine's own turn, taken when it wrote the file, is the one said.
    game.client = FakeClient([{"seq": 41, "turn": 3, "bytes": 123456}])
    assert (await game.saved_board())["turn"] == 3
    # No completed write this session: nothing to say.
    game.client = FakeClient([{"path": "x", "seq": None, "bytes": None, "ms": None, "error": None}])
    assert await game.saved_board() is None
    # A saved-board session's record starts mid-turn: the turn it resumed at.
    (tmp_path / "server_game_events.jsonl").write_text(json.dumps({"seq": 60, "type": "decision"}) + "\n")
    game.resumed_turn = 7
    game.client = FakeClient([{"seq": 61, "bytes": 9}])
    assert await game.saved_board() == {"seq": 61, "turn": 7, "bytes": 9, "answers_since": 0}
    # Every game keeps a board now, not only one with an XMage-AI seat.
    game.ai_seats = []
    assert game.snapshots is True
