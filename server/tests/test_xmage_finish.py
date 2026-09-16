"""game.finished must reach the stream when the engine ends the game (regression:
a won game looked like a hang because the tail was cancelled before game_end)."""

import asyncio
import json

import pytest

from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.xmage_game import XMageGame


def _game(tmp_path):
    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    game = XMageGame(stream, DecisionRouter(stream=stream), tmp_path, server_host="h", server_port=1)
    game._display = {"You-1": "You", "AI-1": "Haiku Rival"}
    return game, stream


async def test_drain_forwards_game_end_with_display_names(tmp_path):
    game, _ = _game(tmp_path)
    (tmp_path / "server_game_events.jsonl").write_text(
        json.dumps({"seq": 1, "type": "game_action", "message": "AI-1 has lost the game."})
        + "\n"
        + json.dumps({"seq": 2, "type": "game_end", "winner": "You-1", "life_totals": {"You-1": 38, "AI-1": 13}})
        + "\n"
    )
    await game._drain_engine_events()
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    finished = [e for e in events if e["type"] == "game.finished"]
    assert len(finished) == 1
    assert finished[0]["data"]["result"] == "Winner: You" and finished[0]["data"]["life_totals"] == {
        "You": 38,
        "Haiku Rival": 13,
    }
    assert game._finished is True
    # Draining again forwards nothing new (offset advanced), and a second game_end is ignored.
    await game._drain_engine_events()
    await game._forward_engine_event({"type": "game_end", "winner": "AI-1"})
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert len([e for e in events if e["type"] == "game.finished"]) == 1


async def test_bridge_fallback_when_engine_never_wrote_game_end(tmp_path):
    game, _ = _game(tmp_path)
    await game._emit_finished_from_bridge({"game_over": True, "winner": "You-1"})
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert events[-1]["type"] == "game.finished" and events[-1]["data"] == {"result": "Winner: You", "source": "bridge"}
    game2, _ = _game(tmp_path / "b")
    (tmp_path / "b").mkdir()
    game2.stream = EventStream(jsonl_path=tmp_path / "b" / "events.jsonl")
    await game2._emit_finished_from_bridge({"game_over": True, "player_dead": True})
    events = [json.loads(line) for line in (tmp_path / "b" / "events.jsonl").read_text().splitlines()]
    assert events[-1]["data"]["result"] == "You lost"


def test_ai_seat_named_after_commander():
    from fullpod_server.xmage_game import ai_label, commander_of

    deck = {"name": "Evasive Maneuvers", "cards": ["1 [C13:67] Wonder", "SB: 1 [C13:186] Derevi, Empyrial Tactician"]}
    assert commander_of(deck) == "Derevi, Empyrial Tactician"
    assert ai_label(deck) == "Derevi, Empyrial Tactician"
    assert ai_label({"name": "Animated Army (RG)", "cards": ["1 [X:1] Goblin Guide"]}) == "Animated Army (RG)"
    assert ai_label({"cards": []}) == "Haiku Rival"


def test_prettifier_rewrites_usernames_everywhere_but_the_maps():
    from fullpod_server.xmage_game import make_prettifier

    pretty = make_prettifier(
        {
            "You-006-af5a": "Jon",
            "AI1-2d5933": "Derevi, Empyrial Tactician",
            "CPU2-2d5933": "Sliver (CPU)",
            "AI1-2d5933x": "Longer",
        }
    )
    data = {
        "text": "AI1-2d5933 casts Sol Ring; You-006-af5a's library is shuffled",
        "options": [{"id": "idx:0", "label": "You-006-af5a", "ref": {"player": "You-006-af5a", "kind": "target"}}],
        "board": [{"name": "CPU2-2d5933", "is_you": False, "hand": []}],
        "display": {"You-006-af5a": "Jon"},
        "seat_people": {"You": "abc"},
        "winner": "AI1-2d5933x",
        "n": 3,
    }
    out = pretty("engine.message", data)
    assert out["text"] == "Derevi, Empyrial Tactician casts Sol Ring; Jon's library is shuffled"
    assert out["options"][0]["label"] == "Jon" and out["options"][0]["ref"]["player"] == "Jon"
    assert out["board"][0]["name"] == "Sliver (CPU)"
    assert out["display"] == {"You-006-af5a": "Jon"} and out["seat_people"] == {"You": "abc"}  # maps stay raw
    assert out["winner"] == "Longer" and out["n"] == 3  # longest match wins; non-strings untouched
    assert make_prettifier({})("x", {"a": "AI1"}) == {"a": "AI1"}


async def test_event_stream_rewrite_hook():
    from fullpod_server.events import EventStream

    s = EventStream()
    s.rewrite = lambda t, d: {**d, "seen": t}
    e = await s.append("engine.message", {"text": "hi"})
    assert e.data == {"text": "hi", "seen": "engine.message"}


async def test_await_join_fails_fast_on_card_not_found(tmp_path):
    import asyncio

    from fullpod_server.xmage_game import XMageGame

    log = tmp_path / "bridge.log"
    log.write_text("mage.MageException: Card not found - Cubwarden - IKO - 7 in deck Rinseri.\n")

    async def never():
        await asyncio.sleep(60)
        return {"joined": True}

    task = asyncio.create_task(never())
    with pytest.raises(RuntimeError, match=r"doesn't have Cubwarden \(IKO 7\)"):
        await XMageGame._await_join(XMageGame.__new__(XMageGame), task, log)
    with pytest.raises(asyncio.CancelledError):
        await task  # the join was cancelled, not left running


# ---- continuous boards: the bridge state log → board.state ----


def _seat(tmp_path, name="human-bridge-state.jsonl"):
    from fullpod_server.xmage_game import HumanSeat

    return HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You", state_path=tmp_path / name)


@pytest.mark.asyncio
async def test_emit_board_gates_on_content_not_game_seq(tmp_path):
    game, stream = _game(tmp_path)
    h = _seat(tmp_path)
    board = [{"name": "You-1", "life": 40, "battlefield": [{"id": "p1", "name": "Forest", "tapped": False}]}]
    await game._emit_board(h, {"board": board, "game_seq": 5})
    # Same seq, different board (a tap): still a change worth sending.
    tapped = [{"name": "You-1", "life": 40, "battlefield": [{"id": "p1", "name": "Forest", "tapped": True}]}]
    await game._emit_board(h, {"board": tapped, "game_seq": 5})
    # Same board again (the priority-stop result after the log line): dropped.
    await game._emit_board(h, {"board": tapped, "game_seq": 5})
    # Older seq (a lagging log line): dropped.
    await game._emit_board(h, {"board": board, "game_seq": 4})
    boards = [e for e in stream.snapshot(0) if e.type == "board.state"]
    assert [e.data["board"][0]["battlefield"][0]["tapped"] for e in boards] == [False, True]
    assert all(e.seat == "You" for e in boards)


@pytest.mark.asyncio
async def test_state_log_tail_coalesces_a_burst_and_keeps_every_move(tmp_path):
    game, stream = _game(tmp_path)
    h = _seat(tmp_path)
    assert h.state_path is not None
    line = lambda seq, bf, moves: json.dumps(  # noqa: E731
        {
            "type": "board",
            "game_seq": seq,
            "players": [{"name": "You-1", "life": 40, "battlefield": bf}],
            "stack": [],
            "combat": [],
            "moves": moves,
        }
    )
    plain = {"id": "p1", "name": "Forest", "rules": ["({T}: Add {G}.)"]}
    modded = {"id": "p2", "name": "Dryad Arbor", "modified": True, "rules": ["Hexproof"]}
    h.state_path.write_text(
        line(1, [plain], [{"id": "p1", "name": "Forest", "from": "hand", "to": "battlefield"}])
        + "\n"
        + line(2, [plain, modded], [{"id": "p2", "name": "Dryad Arbor", "from": None, "to": "battlefield"}])
        + "\n"
    )
    task = asyncio.create_task(game._tail_bridge_state(h))
    await asyncio.sleep(0.05)
    task.cancel()
    boards = [e for e in stream.snapshot(0) if e.type == "board.state"]
    # One board for the burst, carrying both moves, newest state.
    assert len(boards) == 1
    data = boards[0].data
    assert data["game_seq"] == 2
    assert [m["id"] for m in data["moves"]] == ["p1", "p2"]
    cards = data["board"][0]["battlefield"]
    # Rules dropped where the card is unmodified (the client has the printed
    # text), kept where the engine says the text differs.
    assert "rules" not in cards[0] and cards[1]["rules"] == ["Hexproof"]
    assert "stack" not in data and "combat" not in data  # empty ones aren't sent
