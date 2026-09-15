"""The headless client (client.py) against a real uvicorn on a free port
(the websocket library needs a socket, not an ASGI TestClient) — engine off,
scripted driver."""

from __future__ import annotations

import asyncio
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from helpers import make_app

from fullpod_server import client as c


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    cfg = uvicorn.Config(make_app(), host="127.0.0.1", port=port, log_level="warning")
    srv = uvicorn.Server(cfg)
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(f"{base}/healthz").status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.05)
    else:
        raise AssertionError("uvicorn never came up")
    yield base
    srv.should_exit = True
    t.join(10)


def test_play_scripted_game_to_the_end(server):
    async def run():
        async with c.FullPod(server, cookie=c.local_owner_cookie()) as fp:
            assert (await fp.wait_engine(5))["engine"] == "off"
            gid = await fp.create_game({})
            info = await fp.game(gid)
            assert info["live"] and info["my_seat"] == "You" and info["status"] == "running"
            r = await fp.play(gid, c.PASS, timeout=10)
            assert r.finished and r.my_seat == "You" and r.decisions == 2 and not r.errors
            assert r.first_decision_s is not None
            fin = next(e for e in r.events if e["type"] == "game.finished")
            assert "Demo complete" in fin["data"]["result"]
            # Resume cheaply from a seq; the info route works for a finished game too.
            tail = await fp.events(gid, since=fin["seq"] - 1)
            assert [e["seq"] for e in tail] == [fin["seq"] - 1, fin["seq"]]
            info = await fp.game(gid)
            assert info["status"] == "finished" and info["last_seq"] == fin["seq"] and info["my_seat"] == "You"
            await asyncio.sleep(0.05)  # the driver task unwinds
            await fp.leave(gid)
            # From disk after the registry dropped it.
            for _ in range(20):
                info = await fp.game(gid)
                if not info["live"]:
                    break
                await asyncio.sleep(0.05)
            assert info["status"] == "finished" and info["seats"][0]["human"] and info["my_seat"] == "You"

    asyncio.run(run())


def test_policies_and_until_turn(server):
    async def run():
        async with c.FullPod(server, cookie=c.local_owner_cookie()) as fp:
            gid = await fp.create_game({})
            # The scripted game announces "Turn 1 — You" without the dash form; a
            # policy that mulligans, then whatever comes.
            pol = c.scripted(["no", "zzz-not-offered"], then=c.FIRST)
            r = await fp.play(gid, pol, timeout=10)
            taken = [e["data"]["choice"] for e in r.events if e["type"] == "decision.taken" and e.get("seat") == "You"]
            assert taken[0] == "no" and len(taken) == 2
            await fp.leave(gid)
            # A game the account can't see is refused, not retried forever.
            with pytest.raises(c.FullPodError):
                await fp.play("nope", c.PASS, timeout=5)

    asyncio.run(run())


def test_helpers():
    req = {"options": [{"id": "idx:0", "label": "Cast X"}, {"id": "no", "label": "Pass"}]}
    assert c.PASS(req, []) == "no" and c.FIRST(req, []) == "idx:0"
    land = {
        "kind": "priority",
        "options": [
            {"id": "idx:0", "label": "Cast X", "ref": {"kind": "cast"}},
            {"id": "idx:1", "label": "Island", "ref": {"kind": "land"}},
            {"id": "no", "label": "Pass"},
        ],
    }
    assert c.PLAY_LANDS(land, []) == "idx:1" and c.PLAY_LANDS({**land, "kind": "target"}, []) == "no"
    assert c.random_legal(1)({"options": [{"id": "__undo__:0", "label": "Undo"}, {"id": "a", "label": "a"}]}, []) == "a"
    assert c.turn_of([{"type": "engine.message", "data": {"text": "— Turn 4 (Me) —"}}]) == 4
