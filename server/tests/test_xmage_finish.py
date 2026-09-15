"""game.finished must reach the stream when the engine ends the game (regression:
a won game looked like a hang because the tail was cancelled before game_end)."""

import json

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
        json.dumps({"seq": 1, "type": "game_action", "message": "AI-1 has lost the game."}) + "\n"
        + json.dumps({"seq": 2, "type": "game_end", "winner": "You-1", "life_totals": {"You-1": 38, "AI-1": 13}}) + "\n"
    )
    await game._drain_engine_events()
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    finished = [e for e in events if e["type"] == "game.finished"]
    assert len(finished) == 1
    assert finished[0]["data"]["result"] == "Winner: You" and finished[0]["data"]["life_totals"] == {"You": 38, "Haiku Rival": 13}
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
