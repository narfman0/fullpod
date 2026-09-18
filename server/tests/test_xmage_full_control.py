"""Full control has an engine half: the window right after the seat's own
cast, which the engine passes by default (the way XMage's client does) and
asks under full control. The driver forwards the toggle as `set
{full_control}` once the engine game exists (docs/game-runtime.md, Undo /
Decisions in play)."""

import asyncio

from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.game import Game
from fullpod_server.seats import HUMAN_SEAT, HumanSeat
from fullpod_server.xmage_game import XMageGame


class _Client:
    def __init__(self):
        self.calls = []

    async def call(self, cmd, args):
        self.calls.append((cmd, args))
        return {"ok": True}


def _game(tmp_path):
    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    game = XMageGame(stream, DecisionRouter(stream=stream), tmp_path)
    game.human_seats = [HumanSeat(seat=HUMAN_SEAT, user="You-1", dck=tmp_path / "x.dck", label="You", person=None)]
    game.client = _Client()
    return game


async def test_full_control_reaches_the_engine_once_the_game_exists(tmp_path):
    game = _game(tmp_path)
    game.set_full_control(True, HUMAN_SEAT)
    assert game.stops_for(HUMAN_SEAT) is True
    await asyncio.sleep(0)
    assert game.client.calls == []  # no engine game yet: nothing to send
    game.engine_game = True
    game.set_full_control(False, HUMAN_SEAT)
    await asyncio.sleep(0)
    assert game.stops_for(HUMAN_SEAT) is False
    assert game.client.calls == [("set", {"game_id": tmp_path.name, "seat": "You-1", "full_control": False})]


async def test_the_registry_prefers_the_drivers_method(tmp_path):
    game = _game(tmp_path)
    game.engine_game = True
    g = Game(game_id="x", stream=None, router=None, driver=game)  # type: ignore[arg-type]
    assert g.set_full_control(True, seat=HUMAN_SEAT) is True
    await asyncio.sleep(0)
    assert game.stops_for(HUMAN_SEAT) is True
    assert game.client.calls[-1] == ("set", {"game_id": tmp_path.name, "seat": "You-1", "full_control": True})
