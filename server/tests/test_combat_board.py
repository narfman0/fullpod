"""#89: a board.state carries the current combat's groups (`combat`), each
defender resolved to a seat id, so a pod shows which creature attacks whom."""

from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.seat_loop import board_data, emit_board
from fullpod_server.xmage_game import HumanSeat, XMageGame

USERS = {"You-1": "You", "AI1-x": "AI-1", "AI2-y": "AI-2"}


def _game(tmp_path) -> tuple[XMageGame, HumanSeat]:
    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    game = XMageGame(stream, DecisionRouter(stream=stream), tmp_path)
    game.seat_of_user = dict(USERS)
    return game, HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")


def _result(combat=None, seq=1):
    board = [
        {"name": "You-1", "is_you": True, "life": 40, "battlefield": []},
        {"name": "AI1-x", "life": 40, "battlefield": [{"id": "a1", "name": "Bear", "types": ["Creature"]}]},
        {"name": "AI2-y", "life": 40, "battlefield": [{"id": "w1", "name": "Jace", "types": ["Planeswalker"]}]},
    ]
    out: dict = {"board": board, "game_seq": seq}
    if combat is not None:
        out["combat"] = combat
    return out


GROUPS = [
    {"defending": "You-1", "blocked": False, "attackers": [{"id": "a1", "name": "Bear"}]},
    {"defending": "Jace", "blocked": False, "attackers": [{"id": "a2", "name": "Elf"}]},
    {"defending": "Nobody Known", "attackers": [{"id": "a3", "name": "Ox"}]},
]


async def test_combat_lands_on_board_state_with_defenders_as_seats(tmp_path):
    game, h = _game(tmp_path)
    await emit_board(game, h, board_data(_result(GROUPS)))
    (event,) = [e for e in game.stream.snapshot(0) if e.type == "board.state"]
    combat = event.data["combat"]
    # A player defender is its seat id; the engine username never reaches the client.
    assert combat[0]["defending"] == "You" and "defender" not in combat[0]
    assert combat[0]["attackers"] == [{"id": "a1", "name": "Bear"}]
    # A planeswalker keeps its name and gets its controller's seat.
    assert combat[1]["defending"] == "AI-2" and combat[1]["defender"] == "Jace"
    # A name nothing resolves keeps the name alone.
    assert "defending" not in combat[2] and combat[2]["defender"] == "Nobody Known"


async def test_a_board_whose_only_change_is_combat_is_still_appended(tmp_path):
    game, h = _game(tmp_path)
    await emit_board(game, h, board_data(_result()))
    await emit_board(game, h, board_data(_result(GROUPS[:1])))  # attackers declared, board unchanged
    await emit_board(game, h, board_data(_result(GROUPS[:1])))  # the same again: nothing new
    await emit_board(game, h, board_data(_result()))  # combat over
    boards = [e for e in game.stream.snapshot(0) if e.type == "board.state"]
    assert [bool(e.data.get("combat")) for e in boards] == [False, True, False]


def test_board_data_leaves_out_an_empty_combat():
    assert "combat" not in board_data(_result([]))
    assert board_data(_result(GROUPS))["combat"] == GROUPS
