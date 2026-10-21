"""`client.py status` — one tested reader for what is live on a box
(docs/deploy-fly.md §10): the line, the JSON shape, the card-data age, the
wait-for-quiet exit codes, and that it needs no sign-in. Against a real
uvicorn like test_client.py."""

from __future__ import annotations

import argparse
import asyncio
import calendar
import json
import time

import httpx
import pytest
from test_client import server  # noqa: F401 — the uvicorn fixture

from fullpod_server import client as c
from fullpod_server.auth import SESSION_COOKIE


def run(base: str, capsys, *argv: str) -> tuple[int, str, str]:
    rc = c.main(["--base", base, "status", *argv])
    got = capsys.readouterr()
    return rc, got.out, got.err


def test_reading_and_its_line(monkeypatch):
    now = calendar.timegm(time.strptime("2026-09-19", "%Y-%m-%d"))
    # status_view reads the clock for the card data's age; pin it, or the
    # fixture's 2026-09-15 snapshot turns "stale" a month after it was written.
    monkeypatch.setattr(c, "card_data_age", lambda data, now=now, age=c.card_data_age: age(data, now=now))
    api = {
        "features": {"llm": True, "open_signin": False, "maintenance": True},
        "engine": "ready",
        "games_running": 2,
        "games_pin_bound": 1,
        "games_on_engine": 3,
        "version": {
            "sha": "abc1234def5678",
            "engine_pin": "9876543210fedcba",
            "data": {"cards": {"source_modified": "2026-09-15", "built_at": "2026-09-16"}},
        },
    }
    view = c.status_view("https://fullpod-dev.fly.dev/", api)
    assert view == {
        "host": "fullpod-dev.fly.dev",
        "engine": "ready",
        "games_running": 2,
        "games_pin_bound": 1,
        "games_on_engine": 3,  # one the app has let go of: the Health panel alerts, the line doesn't
        "sha": "abc1234def5678",
        "engine_pin": "9876543210fedcba",
        "card_data": "2026-09-15",
        "features": ["llm", "maintenance"],
    }
    assert c.status_row(view) == (
        "fullpod-dev.fly.dev: engine ready, 2 game(s) running, build abc1234def56, "
        "engine pin 9876543210fe, card data 2026-09-15, flags llm,maintenance"
    )

    # The snapshot date is what matters; over 30 days it says so. No manifest,
    # no date: say that rather than guess.
    old = {"cards": {"source_modified": "2026-07-01", "built_at": None}}
    assert c.card_data_age(old, now=now) == "2026-07-01 (stale: 80 days old)"
    assert c.card_data_age({"cards": {"source_modified": None, "built_at": "2026-09-19"}}, now=now) == "2026-09-19"
    assert c.card_data_age({}, now=now) == "no manifest"
    assert c.card_data_age({"cards": {"source_modified": "whenever"}}, now=now) == "whenever"
    assert c.status_row(c.status_view("http://127.0.0.1:8484", {}))  # an answer with nothing in it still prints
    # A box from before #21 doesn't count the pin-bound games: every running
    # game is, which is what moving the pin meant there.
    assert c.status_view("http://x", {"games_running": 4})["games_pin_bound"] == 4


def test_status_needs_no_sign_in(server, capsys, monkeypatch):  # noqa: F811
    """`/api/status` is public: no cookie is minted, so CI reads a box with no
    secret at all."""
    monkeypatch.setattr(c, "local_owner_cookie", lambda: pytest.fail("status minted a sign-in"))
    rc, out, _ = run(server, capsys)
    assert rc == 0
    assert out.startswith(f"{c.host_of(server)}: engine off, 0 game(s) running, build ")
    assert "card data no manifest" in out


def test_json_is_the_same_reading(server, capsys):  # noqa: F811
    rc, out, _ = run(server, capsys, "--json")
    view = json.loads(out)
    assert rc == 0 and view["engine"] == "off" and view["games_running"] == 0
    assert view["host"] == c.host_of(server) and view["engine_pin"] and view["sha"]


def test_wait_quiet(server, capsys):  # noqa: F811
    # Nothing running: quiet at once.
    rc, out, _ = run(server, capsys, "--wait-quiet", "30")
    assert rc == 0 and "quiet after 0s — no games running" in out

    # A game that is waiting on a decision keeps the box busy, so the wait
    # runs out and the caller hears which box and how many.
    cookie = c.local_owner_cookie()
    r = httpx.post(f"{server}/api/games", json={}, cookies={SESSION_COOKIE: cookie})
    assert r.status_code == 200, r.text
    rc, out, err = run(server, capsys, "--wait-quiet", "0.1")
    assert rc == 1 and "1 game(s) running" in err and "quiet" not in out
    httpx.delete(f"{server}/api/games/{r.json()['game_id']}", cookies={SESSION_COOKIE: cookie})


def test_a_box_that_does_not_answer(capsys):
    """A deploy decides for itself what "didn't answer" means, so it is an exit
    code (3), not a crash."""
    rc, out, err = run("http://127.0.0.1:1", capsys)
    assert rc == 3 and out == "" and "no answer from /api/status" in err


def test_a_200_that_is_not_json_is_not_an_answer(capsys):
    """A proxy or maintenance page answering 200 with HTML is not the app
    answering: the same exit code 3, not a traceback."""

    async def go() -> int:
        fp = c.FullPod(base_url="http://box.invalid")
        fp._http = httpx.AsyncClient(
            base_url=fp.base_url,
            transport=httpx.MockTransport(lambda req: httpx.Response(200, html="<h1>maintenance</h1>")),
        )
        try:
            return await c.status_cmd(fp, argparse.Namespace(json=False, wait_quiet=None))
        finally:
            await fp._http.aclose()

    rc = asyncio.run(go())
    out, err = capsys.readouterr()
    assert rc == 3 and out == "" and "no answer from /api/status" in err and "not JSON" in err


def run_scripted(*answers, wait_quiet, pin_move=False) -> tuple[int, int]:
    """`status_cmd` against a box whose `/api/status` answers from a script:
    an exception is a poll that didn't answer, a dict is the answer (the last
    one repeats). Returns the exit code and how many polls were made."""
    script = list(answers)
    calls = 0

    def answer(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        got = script.pop(0) if len(script) > 1 else script[0]
        if isinstance(got, BaseException):
            raise got
        return httpx.Response(200, json=got)

    async def go() -> int:
        fp = c.FullPod(base_url="http://box.invalid")
        await fp._http.aclose()
        fp._http = httpx.AsyncClient(base_url=fp.base_url, transport=httpx.MockTransport(answer))
        try:
            return await c.status_cmd(fp, argparse.Namespace(json=False, wait_quiet=wait_quiet, pin_move=pin_move))
        finally:
            await fp._http.aclose()

    return asyncio.run(go()), calls


def test_wait_quiet_for_a_pin_move_counts_only_the_games_it_would_end(capsys, monkeypatch):
    """`--wait-quiet --pin-move` (#21): replayable games cross the pin, so a
    box playing only those is quiet enough; one that can't cross holds it up
    until it is over, and the line says which kind it waited for."""
    monkeypatch.setattr(c, "QUIET_POLL_S", 0.01)
    rc, calls = run_scripted({"games_running": 3, "games_pin_bound": 0}, wait_quiet=5, pin_move=True)
    out, err = capsys.readouterr()
    assert rc == 0 and calls == 1 and err == ""
    assert "box.invalid: quiet enough to move the engine pin after 0s" in out

    busy = {"games_running": 3, "games_pin_bound": 1}
    rc, calls = run_scripted(busy, busy, {"games_running": 2, "games_pin_bound": 0}, wait_quiet=5, pin_move=True)
    out, err = capsys.readouterr()
    assert rc == 0 and calls == 3 and "quiet enough to move the engine pin" in out

    rc, _ = run_scripted(busy, wait_quiet=0.05, pin_move=True)
    err = capsys.readouterr().err
    assert rc == 1 and "still 1 game(s) after" in err and "that a new engine pin would end" in err

    # Without --pin-move every running game counts, as before.
    rc, _ = run_scripted({"games_running": 3, "games_pin_bound": 0}, wait_quiet=0.05)
    assert rc == 1 and "still 3 game(s) running" in capsys.readouterr().err


def test_wait_quiet_first_poll_is_a_blip_too(capsys, monkeypatch):
    """With `--wait-quiet` the first read is a poll like the others: a miss
    (a read timeout on a busy box, whose `str()` is empty) is asked again
    until the deadline, not reported as "no answer" (the 2026-09-24
    promotion)."""
    monkeypatch.setattr(c, "QUIET_POLL_S", 0.01)
    rc, calls = run_scripted(httpx.ReadTimeout(""), {"games_running": 0}, wait_quiet=5)
    out, err = capsys.readouterr()
    assert rc == 0 and calls == 2 and err == ""
    assert "box.invalid: quiet after 0s — no games running" in out


def test_wait_quiet_with_no_answer_at_all_is_exit_3(capsys, monkeypatch):
    """Only a deadline with no answer at all is "no answer", and the reason is
    named even when the exception's text is empty."""
    monkeypatch.setattr(c, "QUIET_POLL_S", 0.01)
    rc, calls = run_scripted(httpx.ReadTimeout(""), wait_quiet=0.05)
    out, err = capsys.readouterr()
    assert rc == 3 and out == "" and calls >= 2
    assert "box.invalid: no answer from /api/status (ReadTimeout)" in err

    # Without `--wait-quiet` one read is the whole question.
    rc, calls = run_scripted(httpx.ConnectError(""), wait_quiet=None)
    assert rc == 3 and calls == 1 and "(ConnectError)" in capsys.readouterr().err
