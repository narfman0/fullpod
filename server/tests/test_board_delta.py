"""#76: a board.state stores its board as a verified changeset against the
same seat's previous board (`board_delta`) — no full copies — and every
reader folds it: the socket (with a `board.sync` for a client that starts
mid-stream), `/events`, `/board?at=`, review, a problem report's window,
a resume. The redaction tests are the security-sensitive half: a
spectator's fold never holds another seat's hand, at any seq."""

from __future__ import annotations

import copy
import json
import logging
import os
import random
import time
from functools import partial
from pathlib import Path

import pytest
from helpers import boards, make_app, sign_in
from starlette.testclient import TestClient

from fullpod_server import board_delta as bd
from fullpod_server.events import EventStream
from fullpod_server.prom import counters
from fullpod_server.review import build_transcript
from fullpod_server.routes.games import redact


def _card(cid, name, **kw):
    return {"id": cid, "name": name, **kw}


def _board(**over):
    you = {
        "name": "tester",
        "seat": "You",
        "is_you": True,
        "life": 40,
        "hand_size": 2,
        "library_size": 90,
        "land_drops": {"used": 0, "per_turn": 1},
        "hand": [_card("p1", "Lightning Bolt"), _card("p2", "Forest")],
        "battlefield": [_card("p3", "Sol Ring", tapped=False), _card("p4", "Forest", tapped=False)],
        "commanders": [_card("p5", "Norin the Wary", zone="command", tax=0)],
    }
    rival = {
        "name": "Rival (CPU)",
        "seat": "AI-1",
        "is_you": False,
        "life": 40,
        "hand_size": 7,
        "library_size": 92,
        "battlefield": [_card("q1", "Island")],
    }
    you.update(over)
    return [you, rival]


def _roundtrip(prev, new):
    delta = bd.diff(prev, new)
    assert delta is not None
    assert bd.canonical(bd.apply(prev, delta)) == bd.canonical(new)
    return delta


# ---- the format ---------------------------------------------------------


def test_a_first_board_is_the_delta_from_an_empty_board():
    board = _board()
    enc = bd.encode(None, {"board": board, "game_seq": 3})
    delta = enc.data["board_delta"]
    assert "board" not in enc.data and enc.data["game_seq"] == 3
    assert delta["seats"] == ["You", "AI-1"] and delta["add"] == {"You": board[0], "AI-1": board[1]}
    assert delta["digest"] == bd.digest(board) and len(delta["digest"]) == 16
    assert bd.apply([], delta) == board


def test_a_delta_carries_only_what_changed():
    prev = _board()
    new = copy.deepcopy(prev)
    new[0]["life"] = 37
    new[0]["battlefield"][0]["tapped"] = True  # Sol Ring taps
    moved = new[0]["hand"].pop(1)  # Forest from hand to battlefield, same id
    new[0]["battlefield"].append({**moved, "tapped": False})
    new[0]["hand_size"] = 1
    new[0]["land_drops"] = {"used": 1, "per_turn": 1}
    delta = _roundtrip(prev, new)
    assert set(delta) == {"players"}  # nobody added, same seats, AI-1 unchanged
    you = delta["players"]["You"]
    assert you["set"] == {"life": 37, "hand_size": 1, "land_drops": {"used": 1, "per_turn": 1}}
    assert you["zones"]["hand"] == {"remove": ["p2"]}
    assert you["zones"]["battlefield"] == {
        "add": [{"id": "p2", "name": "Forest", "tapped": False}],
        "change": {"p3": {"set": {"tapped": True}}},
    }
    assert bd.diff(new, new) == {}  # nothing changed: an empty delta


def test_zones_appearing_and_going_are_fields_and_order_is_kept():
    prev = _board()
    new = copy.deepcopy(prev)
    del new[0]["hand"]  # an empty hand is absent on the engine's board
    new[0]["exile"] = [_card("p9", "Swords to Plowshares")]
    # A new token lands beside its kind, not at the end (the engine groups a battlefield).
    new[0]["battlefield"].insert(1, _card("t1", "Sol Ring", token=True))
    delta = _roundtrip(prev, new)
    you = delta["players"]["You"]
    assert you["unset"] == ["hand"] and you["set"] == {"exile": new[0]["exile"]}
    assert you["zones"]["battlefield"] == {"add": [new[0]["battlefield"][1]], "at": [1]}
    # The cards that stay reordered among themselves: the zone's order, whole.
    swapped = copy.deepcopy(prev)
    swapped[0]["battlefield"].reverse()
    assert _roundtrip(prev, swapped)["players"]["You"]["zones"]["battlefield"] == {"order": ["p4", "p3"]}


def test_players_joining_leaving_and_reordering():
    prev = _board()
    gone = prev[:1]
    assert _roundtrip(prev, gone) == {"seats": ["You"]}
    third = {"name": "P2", "seat": "P2", "life": 40, "hand": [_card("r1", "Mox")]}
    joined = [prev[1], prev[0], third]
    assert _roundtrip(prev, joined) == {"seats": ["AI-1", "You", "P2"], "add": {"P2": third}}
    # An older record's players without `seat` key by name.
    named = [{k: v for k, v in p.items() if k != "seat"} for p in prev]
    assert _roundtrip([], named)["seats"] == ["tester", "Rival (CPU)"]


def test_cards_without_ids_are_a_field_set_whole():
    """The scripted demo's cards carry no ids: the zone is a plain field."""
    prev = [{"name": "You", "hand": [{"name": "Island"}, {"name": "Island"}]}]
    new = [{"name": "You", "hand": [{"name": "Island"}]}]
    assert _roundtrip(prev, new) == {"players": {"You": {"set": {"hand": [{"name": "Island"}]}}}}


def test_a_board_that_cannot_be_keyed_goes_in_whole():
    twins = [{"name": "x", "life": 1}, {"name": "x", "life": 2}]
    enc = bd.encode(_board(), {"board": twins})
    assert enc.data == {"board": twins} and enc.mismatch is None


def test_a_full_board_replaces_and_a_fold_reads_both():
    """A record from before #76 stores full boards; a fold treats one as
    "replace" (and so does the writer's one-event reset)."""
    a, b = _board(), _board(life=12)
    fold = bd.Fold()
    assert fold.feed("You", {"board": a}) == a
    assert fold.feed("You", {"board_delta": bd.encode(a, {"board": b}).data["board_delta"]}) == b
    assert fold.feed("You", {"board_ref": 4}) is None  # a stripped read has no board
    assert fold.feed(None, {"board": a}) == a and fold.boards["You"] == a  # no seat: the host's


# ---- the writer: verify on write --------------------------------------


async def test_the_stream_stores_deltas_and_folds_on_load(tmp_path):
    path = tmp_path / "g1" / "events.jsonl"
    path.parent.mkdir()
    stream = EventStream(jsonl_path=path)
    a, b = _board(), _board(life=30)
    await stream.append("board.state", {"board": a, "game_seq": 1}, seat="You")
    await stream.append("engine.message", {"text": "hi"})
    await stream.append("board.state", {"board": b, "game_seq": 2}, seat="You")
    stored = [json.loads(line) for line in path.read_text().splitlines()]
    assert all("board" not in e["data"] for e in stored)
    assert stored[2]["data"]["board_delta"]["players"] == {"You": {"set": {"life": 30}}}
    assert [x for _, x in boards(stored)] == [a, b]
    # A resume loads the stream and diffs the next board against the last one it folds.
    again = EventStream.load(path)
    assert again.board("You") == b
    c = _board(life=29)
    ev = await again.append("board.state", {"board": c, "game_seq": 3}, seat="You")
    assert ev.data["board_delta"]["players"] == {"You": {"set": {"life": 29}}}


async def test_an_unchanged_board_is_not_appended_unless_it_carries_news():
    stream = EventStream()
    a = _board()
    assert await stream.append_board({"board": a, "game_seq": 1}, seat="You") is not None
    assert await stream.append_board({"board": copy.deepcopy(a), "game_seq": 2}, seat="You") is None
    moved = await stream.append_board({"board": a, "moves": [{"name": "Forest"}]}, seat="You")
    assert moved is not None and set(moved.data["board_delta"]) == {"digest"}
    piles = {"board": a, "revealed": [{"name": "Tutor", "cards": [_card("p8", "Bear")]}]}
    assert await stream.append_board(piles, seat="You") is not None
    assert await stream.append_board(piles, seat="You") is None
    # Another seat's run is its own: its first board is a delta from empty.
    other = await stream.append_board({"board": a}, seat="P2")
    assert other is not None and set(other.data["board_delta"]["add"]) == {"You", "AI-1"}


async def test_a_delta_that_fails_its_check_is_written_whole_and_said(monkeypatch, caplog):
    """Forced mismatch: the writer's own apply is made wrong. The event goes
    in as the full board (a reset), `board.delta_mismatch` is logged with
    the seq and the differing paths, the metric counts it — and the next
    board is a delta against the reset."""
    counters.reset()
    caplog.set_level(logging.WARNING)
    stream = EventStream()
    a, b = _board(), _board(life=25)
    await stream.append("board.state", {"board": a}, seat="You")
    real = bd.apply

    def wrong(prev, delta):
        out = real(prev, delta)
        return [{**out[0], "life": 1}, *out[1:]] if out else out

    monkeypatch.setattr(bd, "apply", wrong)
    ev = await stream.append("board.state", {"board": b, "game_seq": 9}, seat="You")
    monkeypatch.setattr(bd, "apply", real)
    assert ev.data == {"board": b, "game_seq": 9}
    (rec,) = [r for r in caplog.records if getattr(r, "fullpod_event", None) == "board.delta_mismatch"]
    fields = rec.fullpod_fields  # type: ignore[attr-defined]
    assert fields["seq"] == ev.seq and fields["seat"] == "You" and fields["paths"] == ["board[0].life"]
    assert [(n, v) for n, _, v in counters.items() if n == "fullpod_board_delta_mismatches_total"] == [
        ("fullpod_board_delta_mismatches_total", 1.0)
    ]
    c = _board(life=24)
    nxt = await stream.append("board.state", {"board": c}, seat="You")
    assert nxt.data["board_delta"]["players"] == {"You": {"set": {"life": 24}}}
    assert [x for _, x in boards(stream.snapshot())] == [a, b, c]


# ---- reads ---------------------------------------------------------------


def test_a_legacy_read_is_re_encoded_as_deltas():
    a, b, c = _board(), _board(life=3), _board(life=2)
    events = [
        {"seq": 0, "type": "board.state", "seat": "You", "data": {"board": a}},
        {"seq": 1, "type": "engine.message", "data": {"text": "x"}},
        {"seq": 2, "type": "board.state", "seat": "You", "data": {"board": b}},
        {
            "seq": 3,
            "type": "board.state",
            "seat": "You",
            "data": {"board_delta": bd.encode(b, {"board": c}).data["board_delta"]},
        },
    ]
    out = bd.as_deltas(events)
    assert out[0] == events[0]  # the seat's first board stays whole
    assert out[2]["data"]["board_delta"]["players"] == {"You": {"set": {"life": 3}}}
    assert [x for _, x in boards(out)] == [a, b, c]
    # A read from mid-stream can't diff against what it doesn't have.
    tail = bd.as_deltas(events[3:], since=3)
    assert tail == events[3:]


def test_a_report_window_carries_each_seats_first_board_whole():
    stream = []
    prev: list | None = None
    for i in range(6):
        board = _board(life=40 - i)
        enc = bd.encode(prev, {"board": board})
        prev = enc.board
        stream.append({"seq": i, "type": "board.state", "seat": "You", "data": enc.data})
    window = bd.whole_first(stream, stream[3:])
    assert window[0]["data"]["board"] == _board(life=37) and "board_delta" not in window[0]["data"]
    assert all("board_delta" in e["data"] for e in window[1:])
    assert [x for _, x in boards(window)] == [_board(life=40 - i) for i in range(3, 6)]


def test_review_reads_a_delta_stream():
    a = _board()
    enc = bd.encode(None, {"board": a})
    events = [
        {"seq": 0, "type": "game.created", "data": {"human_seats": ["You"], "seat_labels": {"You": "tester"}}},
        {"seq": 1, "type": "engine.message", "data": {"text": "— Turn 1 (tester) —"}},
        {"seq": 2, "type": "board.state", "seat": "You", "data": enc.data},
    ]
    text = build_transcript(events, "You")
    assert "tester 40 life, 2 in hand, battlefield: Sol Ring, Forest | Rival (CPU) 40 life" in text


# ---- redaction -----------------------------------------------------------

SECRET = "Secret"  # every hand card's name starts with it, and no other card's does


def _game_boards(rng: random.Random, steps: int) -> list[list]:
    """A run of one seat's boards with hands drawn, played, discarded,
    reordered and emptied, cards that change while in hand, players that
    come and go, and an `is_you` that flips — everything a hand delta can say."""
    next_id = [0]

    def nid() -> str:
        next_id[0] += 1
        return f"c{next_id[0]}"

    def player(seat, you):
        p = {"name": seat.lower(), "seat": seat, "is_you": you, "life": 40, "hand_size": 0, "battlefield": []}
        if rng.random() < 0.8:
            p["hand"] = [_card(nid(), f"{SECRET} {seat} {i}") for i in range(rng.randint(0, 4))]
        return p

    board = [player("You", True), player("P2", False), player("AI-1", False)]
    out = []
    for _ in range(steps):
        board = copy.deepcopy(board)
        for p in board:
            hand = p.get("hand")
            r = rng.random()
            if r < 0.2:
                p.setdefault("hand", []).append(_card(nid(), f"{SECRET} draw {next_id[0]}"))
            elif r < 0.35 and hand:
                c = hand.pop(rng.randrange(len(hand)))  # cast: the card keeps its id on the battlefield
                p["battlefield"].append({"id": c["id"], "name": "Public Bear", "tapped": False})
            elif r < 0.45 and hand:
                rng.shuffle(hand)
            elif r < 0.5 and hand:
                hand[0] = {**hand[0], "not_playable": {"reason": "sorcery speed"}}
            elif r < 0.55:
                p.pop("hand", None)
            elif r < 0.6:
                p["hand"] = []
            elif r < 0.63:
                p["is_you"] = not p["is_you"]
            p["hand_size"] = len(p.get("hand") or [])
            for c in p["battlefield"]:
                if rng.random() < 0.2:
                    c["tapped"] = not c["tapped"]
            p["life"] -= rng.randint(0, 1)
        if rng.random() < 0.05 and len(board) > 1:
            board.pop()
        elif rng.random() < 0.05 and len(board) < 3:
            board.append(player("AI-1", False))
        if rng.random() < 0.05:
            board.reverse()
        out.append(board)
    return out


def _encoded(seq_boards: list[list], seat: str) -> list[dict]:
    events, prev = [], None
    for i, b in enumerate(seq_boards):
        enc = bd.encode(prev, {"board": b, "game_seq": i})
        assert enc.mismatch is None
        prev = enc.board
        events.append({"seq": i, "ts": 0.0, "type": "board.state", "seat": seat, "data": enc.data})
    return events


@pytest.mark.parametrize("seed", range(12))
def test_a_spectators_fold_is_the_redacted_board_at_every_seq(seed):
    rng = random.Random(seed)
    seq_boards = _game_boards(rng, 60)
    events = _encoded(seq_boards, "P2")
    # Sometimes a reset lands mid-run: a full board among the deltas.
    if seed % 3 == 0:
        events[30]["data"] = {"board": seq_boards[30], "game_seq": 30}
    for viewer in (None, "You"):  # a spectator, and another seated person
        shown = [redact(e, viewer, ["You", "P2"]) for e in events]
        assert all(e is not None for e in shown)
        text = json.dumps(shown)
        assert SECRET not in text, "a hand card reached someone it isn't theirs"
        assert '"digest"' not in text, "the whole board's digest is a test a hand could be guessed against"
        for (_, got), want in zip(boards(shown), seq_boards, strict=True):
            assert bd.canonical(got) == bd.canonical(bd.redact_board(want))
            assert all(p["hand"] == [] and p["is_you"] is False for p in got)
    # The seat's own view is the board itself, digest and all.
    own = [redact(e, "P2", ["You", "P2"]) for e in events]
    for (e, got), want in zip(boards(own), seq_boards, strict=True):
        assert got == want
        if "board_delta" in e["data"]:
            assert e["data"]["board_delta"]["digest"] == bd.digest(want)


def test_redaction_drops_looked_at_and_keeps_what_the_table_sees():
    a = _board()
    data = {
        **bd.encode(None, {"board": a}).data,
        "looked_at": [{"name": "Sensei's Divining Top", "cards": [_card("p70", "Demonic Tutor")]}],
        "revealed": [{"name": "Worldly Tutor", "cards": [_card("p71", "Craterhoof")]}],
        "moves": [{"name": "Forest", "from": "hand", "to": "battlefield"}],
    }
    out = redact({"seq": 3, "type": "board.state", "seat": "You", "data": data}, None, ["You"])
    assert out is not None
    assert "looked_at" not in out["data"] and out["data"]["revealed"] == data["revealed"]
    assert out["data"]["moves"] == data["moves"]
    added = out["data"]["board_delta"]["add"]
    assert added["You"]["hand"] == [] and added["You"]["battlefield"] == a[0]["battlefield"]
    assert added["AI-1"]["is_you"] is False


# ---- end to end: the socket and the REST reads ----------------------------


def _wait_for_question(client, gid):
    deadline = time.time() + 3
    while time.time() < deadline:
        if any(e["type"] == "decision.requested" for e in client.get(f"/api/games/{gid}/events").json()["events"]):
            return
        time.sleep(0.02)
    raise AssertionError("scripted driver never asked the human")


def _recv_through(ws, seq):
    """Messages off a game socket until the event at `seq`."""
    out = []
    for _ in range(200):
        msg = json.loads(ws.receive_text())
        out.append(msg)
        if msg["type"] == "event" and msg["event"]["seq"] >= seq:
            return out
    raise AssertionError(f"never reached seq {seq}")


def test_live_reads_fold_and_a_socket_from_mid_stream_gets_a_redacted_sync(tmp_path, monkeypatch):
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'delta.sqlite3'}")
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path / "games")
    with TestClient(make_app()) as client:
        sign_in(client)
        gid = client.post("/api/games", json={}).json()["game_id"]
        _wait_for_question(client, gid)
        game = client.app.state.registry.get(gid)
        seq_boards = [
            [{**p, "name": p["seat"]} for p in b] for b in _game_boards(random.Random(7), 25)
        ]  # names a label rewrite can't touch
        last = None
        for b in seq_boards:
            last = client.portal.call(partial(game.stream.append, "board.state", {"board": b}, seat="You"))
        assert last is not None
        mid = last.seq - 10  # a socket that starts here has boards before it

        # The host's own socket from mid-stream: its own board whole, hand and all.
        with client.websocket_connect(f"/ws/games/{gid}?since={mid}") as ws:
            msgs = _recv_through(ws, last.seq)
        syncs = [m for m in msgs if m["type"] == "board.sync"]
        assert len(syncs) == 1 and syncs[0]["seat"] == "You" and syncs[0]["seq"] < mid
        expect = {
            e.seq: b
            for e, b in zip([e for e in game.stream.snapshot() if e.type == "board.state"], seq_boards, strict=True)
        }
        assert syncs[0]["board"] == expect[syncs[0]["seq"]]
        events = [{"seq": syncs[0]["seq"], "type": "board.state", "seat": "You", "data": {"board": syncs[0]["board"]}}]
        events += [m["event"] for m in msgs if m["type"] == "event"]
        for e, b in boards(events):
            assert b == expect[e["seq"]]

        # A spectator (the game is public): the sync and every delta after it
        # fold to the redacted board; no hand card in anything sent.
        sign_in(client, "erin@example.com")
        with client.websocket_connect(f"/ws/games/{gid}?since={mid}") as ws:
            msgs = _recv_through(ws, last.seq)
        assert msgs[0]["type"] == "seat" and msgs[0]["seat"] is None
        assert SECRET not in json.dumps(msgs)
        (sync,) = [m for m in msgs if m["type"] == "board.sync"]
        events = [{"seq": sync["seq"], "type": "board.state", "seat": "You", "data": {"board": sync["board"]}}]
        events += [m["event"] for m in msgs if m["type"] == "event"]
        folded = boards(events)
        assert len(folded) == 12
        for e, b in folded:
            assert bd.canonical(b) == bd.canonical(bd.redact_board(expect[e["seq"]]))
        # ...and from the start, the same over the socket and over REST.
        with client.websocket_connect(f"/ws/games/{gid}") as ws:
            msgs = _recv_through(ws, last.seq)
        assert not [m for m in msgs if m["type"] == "board.sync"]  # from seq 0 the deltas have their base
        rest = client.get(f"/api/games/{gid}/events").json()["events"]
        for stream_events in ([m["event"] for m in msgs if m["type"] == "event"], rest):
            assert SECRET not in json.dumps(stream_events)
            for e, b in boards(stream_events):
                assert bd.canonical(b) == bd.canonical(bd.redact_board(expect[e["seq"]]))
        for seq in (mid, last.seq):
            at = client.get(f"/api/games/{gid}/board?at={seq}").json()
            assert at["board"] == bd.redact_board(expect[seq])


# ---- the real streams --------------------------------------------------------

REAL = os.environ.get("FULLPOD_DELTA_STREAMS")


@pytest.mark.skipif(not REAL, reason="FULLPOD_DELTA_STREAMS (a dir of fullpod-dev events.jsonl files) not set")
@pytest.mark.parametrize("name", sorted(p.name for p in Path(REAL).glob("*.jsonl")) if REAL else [])
async def test_real_streams_round_trip_at_every_seq(name, tmp_path):
    """Re-encode a pulled fullpod-dev stream (never committed) through #78's
    stripping and the stream's writer; the fold of what was written is the
    stripped original at every seq, with no reset and every digest right."""
    from fullpod_server.board_text import strip_printed
    from fullpod_server.card_data import CardIndex

    index = CardIndex(Path.home() / ".fullpod" / "cards.sqlite3")
    raw = [json.loads(line) for line in (Path(REAL) / name).open()]
    stripped = [{**e, "data": strip_printed(e["data"], index)} if e["type"] == "board.state" else e for e in raw]
    path = tmp_path / "g" / "events.jsonl"
    path.parent.mkdir()
    stream = EventStream(jsonl_path=path)
    for e in stripped:
        await stream.append(e["type"], e["data"], seat=e.get("seat"))
    written = [json.loads(line) for line in path.open()]
    want = {e["seq"]: e["data"]["board"] for e in stripped if e["type"] == "board.state"}
    folded = boards(written)
    assert len(folded) == len(want)
    for e, b in folded:
        assert "board_delta" in e["data"], f"seq {e['seq']} was written whole"
        assert bd.canonical(b) == bd.canonical(want[e["seq"]]), f"seq {e['seq']}"
        assert e["data"]["board_delta"]["digest"] == bd.digest(b)
    spectator = boards([r for e in written if (r := redact(e, None, ["You"])) is not None])
    for (e, b), (_, own) in zip(spectator, folded, strict=True):
        assert bd.canonical(b) == bd.canonical(bd.redact_board(own)), f"seq {e['seq']}"
