"""`fullpod_server.load` (docs/engine.md "Numbers under load"): the arithmetic,
the fixed table, and a run against the scripted server."""

from __future__ import annotations

import asyncio

from test_client import server  # noqa: F401 — a real uvicorn, engine off

from fullpod_server import client as c
from fullpod_server import load as ld


def test_waits_are_the_gaps_between_my_questions():
    events = [
        {"type": "decision.requested", "seat": "You", "ts": 10.0},
        {"type": "decision.requested", "seat": "P2", "ts": 11.0},
        {"type": "engine.message", "ts": 12.0},
        {"type": "decision.requested", "seat": "You", "ts": 13.5},
        {"type": "decision.requested", "seat": "You", "ts": 13.75},
    ]
    assert ld.decision_waits(events, "You") == [3.5, 0.25]
    assert ld.decision_waits(events, "P3") == []


def test_percentile_is_nearest_rank():
    xs = [float(i) for i in range(1, 11)]
    assert (ld.percentile(xs, 50), ld.percentile(xs, 90), ld.percentile(xs, 100)) == (5.0, 9.0, 10.0)
    assert ld.percentile([7.0], 90) == 7.0 and ld.percentile([], 50) is None


def test_a_scrape_is_read_by_name_with_labels_summed():
    text = (
        "# HELP fullpod_games_running Games\n# TYPE fullpod_games_running gauge\nfullpod_games_running 2\n"
        'fullpod_llm_calls_total{kind="pilot"} 3\nfullpod_llm_calls_total{kind="review"} 1\n'
    )
    assert ld.parse_metrics(text) == {"fullpod_games_running": 2.0, "fullpod_llm_calls_total": 4.0}


def test_the_table_is_fixed():
    runs = [
        ld.GameRun(
            n=1, outcome="ok", turn=12, seconds=61.25, decisions=40, first_decision_s=0.4, waits=[0.5, 1.5, 6.0]
        ),
        ld.GameRun(n=2, outcome="refused", why="POST /api/games -> 503: full"),
    ]
    mb = 1 << 20
    samples = [
        {
            "fullpod_engine_rss_bytes": 900 * mb,
            "fullpod_engine_heap_max_bytes": 1536 * mb,
            "fullpod_cpu_thinks_total": 10,
        },
        {
            "fullpod_engine_rss_bytes": 1400 * mb,
            "fullpod_engine_heap_max_bytes": 1536 * mb,
            "fullpod_cpu_thinks_total": 60,
            "fullpod_cpu_think_timeouts_total": 5,
            "fullpod_cpu_think_seconds_total": 42,
            "fullpod_games_on_engine": 1,
        },
        {
            "fullpod_engine_rss_bytes": 1300 * mb,
            "fullpod_engine_heap_max_bytes": 1536 * mb,
            "fullpod_cpu_thinks_total": 60,
            "fullpod_cpu_think_timeouts_total": 5,
            "fullpod_cpu_think_seconds_total": 42,
        },
    ]
    assert ld.report(runs, samples, 62.0, 12).splitlines() == [
        "game outcome   turn    secs  decisions  first    p50    p90    max",
        "1    ok          12    61.2         40    0.4    1.5    6.0    6.0",
        "2    refused      0     0.0          0      -      -      -      -  POST /api/games -> 503: full",
        "",
        "games: 1/2 played to turn 12 or their end (1 refused, 0 failed) in 62s",
        "wait between decisions (s): p50 1.5  p90 6.0  max 6.0  over 3",
        "engine rss: start 900 MB  peak 1400 MB  heap ceiling 1536 MB",
        "cpu thinks: 50, 5 ran to their cap (10%), 42s thinking",
        "games on engine: peak 1.0  engine restarts: 0  samples: 3",
    ]
    assert ld.report(runs, [], 62.0, 12).splitlines()[-1].startswith("engine: no /metrics to read")


def test_load_runs_its_games_together(server):  # noqa: F811
    async def run(games):
        async with c.FullPod(server, cookie=c.local_owner_cookie()) as fp:
            return await ld.load(fp, games=games, turns=3, cpus=1, timeout=20)

    table, ok = asyncio.run(run(3))
    assert ok and "games: 3/3 played to turn 3 or their end (0 refused, 0 failed)" in table


def test_an_error_event_ends_the_wait_for_that_game():
    import pytest

    ld._stop_on_error({"type": "engine.message", "data": {}})
    with pytest.raises(ld._Crashed, match="engine crashed"):
        ld._stop_on_error({"type": "error", "data": {"message": "The game engine crashed (game thread died)"}})
