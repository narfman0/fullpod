"""game.finished must reach the stream when the engine ends the game (regression:
a won game looked like a hang because the tail was cancelled before game_end)."""

import json

import pytest
from helpers import boards as folded

from fullpod_server.decisions import DecisionRouter
from fullpod_server.engine_record import drain_engine_events, emit_finished_from_host, forward_engine_event
from fullpod_server.events import EventStream
from fullpod_server.seat_loop import emit_board
from fullpod_server.xmage_game import XMageGame


def _game(tmp_path):
    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    game = XMageGame(stream, DecisionRouter(stream=stream), tmp_path)
    game.display = {"You-1": "You", "AI-1": "Haiku Rival"}
    return game, stream


async def test_drain_forwards_game_end_with_display_names(tmp_path):
    game, _ = _game(tmp_path)
    (tmp_path / "server_game_events.jsonl").write_text(
        json.dumps({"seq": 1, "type": "game_action", "message": "AI-1 has lost the game."})
        + "\n"
        + json.dumps({"seq": 2, "type": "game_end", "winner": "You-1", "life_totals": {"You-1": 38, "AI-1": 13}})
        + "\n"
    )
    await drain_engine_events(game)
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    finished = [e for e in events if e["type"] == "game.finished"]
    assert len(finished) == 1
    assert finished[0]["data"]["result"] == "Winner: You" and finished[0]["data"]["life_totals"] == {
        "You": 38,
        "Haiku Rival": 13,
    }
    assert game.finished is True
    # Draining again forwards nothing new (offset advanced), and a second game_end is ignored.
    await drain_engine_events(game)
    await forward_engine_event(game, {"type": "game_end", "winner": "AI-1"})
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert len([e for e in events if e["type"] == "game.finished"]) == 1


async def test_host_fallback_when_engine_never_wrote_game_end(tmp_path):
    game, _ = _game(tmp_path)
    await emit_finished_from_host(game, {"game_over": True, "winner": "You-1"})
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert events[-1]["type"] == "game.finished" and events[-1]["data"] == {
        "result": "Winner: You",
        "winner": "You",
        "source": "host",
    }
    game2, _ = _game(tmp_path / "b")
    (tmp_path / "b").mkdir()
    game2.stream = EventStream(jsonl_path=tmp_path / "b" / "events.jsonl")
    await emit_finished_from_host(game2, {"game_over": True, "player_dead": True})
    events = [json.loads(line) for line in (tmp_path / "b" / "events.jsonl").read_text().splitlines()]
    assert events[-1]["data"]["result"] == "You lost"


async def test_host_result_names_the_seat_or_says_draw(tmp_path):
    """The host's `winner` is the winning seat's engine username
    (pin/2026-09-24a), shown by its label; a real draw says so. Before, the
    host sent XMage's sentence and the board read "Winner: Player You-1 is
    the winner" — or, for a crashed game, "Winner: Game is a draw"."""
    game, _ = _game(tmp_path)
    await emit_finished_from_host(game, {"game_over": True, "winner": "AI-1"})
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert events[-1]["data"]["result"] == "Winner: Haiku Rival" and events[-1]["data"]["winner"] == "Haiku Rival"
    (tmp_path / "d").mkdir()
    game.stream = EventStream(jsonl_path=tmp_path / "d" / "events.jsonl")
    await emit_finished_from_host(game, {"game_over": True, "draw": True})
    events = [json.loads(line) for line in (tmp_path / "d" / "events.jsonl").read_text().splitlines()]
    assert events[-1]["data"] == {"result": "Draw", "source": "host"}


def test_ai_seat_named_after_commander():
    from fullpod_server.xmage_game import ai_label, commander_of

    deck = {"name": "Evasive Maneuvers", "cards": ["1 [C13:67] Wonder", "SB: 1 [C13:186] Derevi, Empyrial Tactician"]}
    assert commander_of(deck) == "Derevi, Empyrial Tactician"
    assert ai_label(deck) == "Derevi, Empyrial Tactician"
    assert ai_label({"name": "Animated Army (RG)", "cards": ["1 [X:1] Goblin Guide"]}) == "Animated Army (RG)"
    assert ai_label({"cards": []}) == "Haiku Rival"


def test_seat_labels_are_unique_within_a_game():
    """A label is a seat's identity downstream (report fe89b4428f), so two
    seats never share one — and the number goes before " (CPU)", because the
    client reads the turn line only up to the first ")" (`rounds.ts`)."""
    from fullpod_server.xmage_game import unique_labels

    assert unique_labels(["tester", "Anhelo (CPU)", "Skrelv (CPU)", "Skrelv (CPU)"]) == [
        "tester",
        "Anhelo (CPU)",
        "Skrelv (CPU)",
        "Skrelv 2 (CPU)",
    ]
    # Three of a kind, a label with no parenthetical, and a guest who typed
    # the name an AI seat already has: the earlier seat always keeps it plain.
    assert unique_labels(["Sol Ring", "Sol Ring", "Sol Ring"]) == ["Sol Ring", "Sol Ring 2", "Sol Ring 3"]
    assert unique_labels(["Skrelv (CPU)", "Skrelv (CPU)", "Skrelv 2 (CPU)"]) == [
        "Skrelv (CPU)",
        "Skrelv 2 (CPU)",
        "Skrelv 2 2 (CPU)",
    ]
    assert len(set(unique_labels(["a"] * 4))) == 4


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
        "seat_users": {"You": "You-006-af5a"},
        "winner": "AI1-2d5933x",
        "n": 3,
    }
    out = pretty("engine.message", data)
    assert out["text"] == "Derevi, Empyrial Tactician casts Sol Ring; Jon's library is shuffled"
    assert out["options"][0]["label"] == "Jon" and out["options"][0]["ref"]["player"] == "Jon"
    assert out["board"][0]["name"] == "Sliver (CPU)"
    assert out["display"] == {"You-006-af5a": "Jon"} and out["seat_people"] == {"You": "abc"}  # maps stay raw
    assert out["seat_users"] == {"You": "You-006-af5a"}
    assert out["winner"] == "Longer" and out["n"] == 3  # longest match wins; non-strings untouched
    assert make_prettifier({})("x", {"a": "AI1"}) == {"a": "AI1"}


async def test_event_stream_rewrite_hook():
    from fullpod_server.events import EventStream

    s = EventStream()
    s.rewrite = lambda t, d: {**d, "seen": t}
    e = await s.append("engine.message", {"text": "hi"})
    assert e.data == {"text": "hi", "seen": "engine.message"}


# ---- boards: never backwards, never the same twice ----


def _seat(tmp_path):
    from fullpod_server.xmage_game import HumanSeat

    return HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")


@pytest.mark.asyncio
async def test_emit_board_gates_on_content_not_game_seq(tmp_path):
    game, stream = _game(tmp_path)
    h = _seat(tmp_path)
    board = [{"name": "You-1", "life": 40, "battlefield": [{"id": "p1", "name": "Forest", "tapped": False}]}]
    await emit_board(game, h, {"board": board, "game_seq": 5})
    # Same seq, different board (a tap): still a change worth sending.
    tapped = [{"name": "You-1", "life": 40, "battlefield": [{"id": "p1", "name": "Forest", "tapped": True}]}]
    await emit_board(game, h, {"board": tapped, "game_seq": 5})
    # Same board again (the priority-stop result after the log line): dropped.
    await emit_board(game, h, {"board": tapped, "game_seq": 5})
    # Older seq (a lagging log line): dropped.
    await emit_board(game, h, {"board": board, "game_seq": 4})
    boards = folded(stream.snapshot(0))
    assert [b[0]["battlefield"][0]["tapped"] for _, b in boards] == [False, True]
    assert all(e["seat"] == "You" for e, _ in boards)
    # The second is the tap alone, against the first (#76).
    assert boards[1][0]["data"]["board_delta"]["players"] == {
        "You-1": {"zones": {"battlefield": {"change": {"p1": {"set": {"tapped": True}}}}}}
    }
    # A revealed pile appearing with the same board is a change too, and rides along.
    from fullpod_server.seat_loop import board_data

    result = {
        "board": tapped,
        "game_seq": 6,
        "revealed": [{"name": "Worldly Tutor", "cards": [{"id": "p9", "name": "Bear"}]}],
    }
    assert board_data(result) == {"board": tapped, "game_seq": 6, "revealed": result["revealed"]}
    await emit_board(game, h, board_data(result))
    await emit_board(game, h, board_data(result))
    boards = [e for e in stream.snapshot(0) if e.type == "board.state"]
    assert len(boards) == 3 and boards[-1].data["revealed"][0]["name"] == "Worldly Tutor"
    assert "looked_at" not in boards[-1].data
    assert set(boards[-1].data["board_delta"]) == {"digest"}  # the board itself did not change
    # Moves are news with an unchanged board too: the empty delta goes in to carry them.
    await emit_board(game, h, {**board_data(result), "moves": [{"name": "Bear", "from": "library", "to": "hand"}]})
    assert len([e for e in stream.snapshot(0) if e.type == "board.state"]) == 4


async def test_board_players_and_player_options_carry_their_seat_id(tmp_path):
    """Issue #24: a seat is keyed by its id on the client, never by its label.
    The board player gets `seat` beside its (prettified) name; a player
    target and a player defender get it too, from the engine username — two
    seats sharing a label still carry two ids."""
    from fullpod_server.decisions import DecisionOption
    from fullpod_server.seat_loop import with_seats
    from fullpod_server.xmage_game import make_prettifier

    game, stream = _game(tmp_path)
    game.display = {"You-1": "tester", "CPU1-1": "Skrelv (CPU)", "CPU2-1": "Skrelv (CPU)"}
    game.seat_of_user = {"You-1": "You", "CPU1-1": "AI-1", "CPU2-1": "AI-2"}
    stream.rewrite = make_prettifier(game.display)
    h = _seat(tmp_path)
    board = [{"name": n, "life": 40} for n in ("You-1", "CPU1-1", "CPU2-1", "Nobody")]
    await emit_board(game, h, {"board": board, "game_seq": 1})
    ((_, seated_board),) = folded(stream.snapshot(0))
    assert [(p["name"], p.get("seat")) for p in seated_board] == [
        ("tester", "You"),
        ("Skrelv (CPU)", "AI-1"),
        ("Skrelv (CPU)", "AI-2"),
        ("Nobody", None),  # a name the game does not know gets no seat, never a guess
    ]
    assert "seat" not in board[1]  # the engine's result is not mutated

    options = [
        DecisionOption("idx:0", "CPU1-1", ref={"player": "CPU1-1", "kind": "target"}),
        DecisionOption("idx:1", "CPU2-1", ref={"player": "CPU2-1", "kind": "target"}),
        DecisionOption("idx:2", "Forest", ref={"card": "p1", "kind": "target"}),
    ]
    meta = {
        "defenders": [
            {"id": "p9", "name": "CPU2-1", "kind": "player"},
            {"id": "p10", "name": "Jace", "kind": "planeswalker"},
        ]
    }
    seated = with_seats(game, options, meta)
    assert [o.ref.get("seat") for o in seated] == ["AI-1", "AI-2", None]
    assert "seat" not in options[0].ref
    assert meta["defenders"] == [
        {"id": "p9", "name": "CPU2-1", "kind": "player", "seat": "AI-2"},
        {"id": "p10", "name": "Jace", "kind": "planeswalker"},
    ]


async def test_turn_one_line_waits_for_the_starting_player(tmp_path):
    """The engine's first turn_change fires before the starting player is
    chosen; the log line is held until a step names one, so every turn line
    says whose turn it is (the client counts rounds from them)."""
    game, _ = _game(tmp_path)
    await forward_engine_event(game, {"seq": 2, "type": "turn_change", "turn": 1, "active_player": None})
    await forward_engine_event(
        game, {"seq": 3, "type": "phase_change", "turn": 1, "phase": None, "active_player": None}
    )
    await forward_engine_event(
        game, {"seq": 6, "type": "game_action", "message": "You-1 chooses that AI-1 take the first turn"}
    )
    await forward_engine_event(
        game, {"seq": 10, "type": "phase_change", "turn": 1, "phase": "BEGINNING", "active_player": "AI-1"}
    )
    await forward_engine_event(game, {"seq": 24, "type": "turn_change", "turn": 2, "active_player": "You-1"})
    lines = [e.data["text"] for e in game.stream.snapshot(0) if e.type == "engine.message"]
    assert lines == ["You-1 chooses that AI-1 take the first turn", "— Turn 1 (Haiku Rival) —", "— Turn 2 (You) —"]
    assert game.pending_turn is None
