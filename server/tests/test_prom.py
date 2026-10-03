"""`/metrics` (docs/app-health.md "Saturation"): the text a scrape reads."""

import asyncio
import urllib.request

import pytest
from helpers import make_app
from test_api import client  # noqa: F401 — the app fixture

from fullpod_server import prom
from fullpod_server.usage import UsageLedger


@pytest.fixture(autouse=True)
def fresh_counters():
    prom.counters.reset()
    yield
    prom.counters.reset()


def _values(text: str) -> dict[str, float]:
    return {
        line.rsplit(" ", 1)[0]: float(line.rsplit(" ", 1)[1]) for line in text.splitlines() if not line.startswith("#")
    }


def test_the_scrape_says_how_full_the_box_is(client):  # noqa: F811
    svc = client.app.state.services
    svc.max_games = 1
    assert client.post("/api/games", json={}).status_code == 200
    assert client.post("/api/games", json={}).status_code == 503
    text = prom.render(svc)
    v = _values(text)
    assert v["fullpod_games_running"] == 1 and v["fullpod_games_max"] == 1
    assert v['fullpod_games_started_total{how="new"}'] == 1
    assert v['fullpod_games_refused_total{reason="full"}'] == 1
    # No engine in the test app: what only it knows is left out, not zeroed.
    assert v["fullpod_engine_up"] == 0
    assert "fullpod_engine_rss_bytes" not in v and "fullpod_games_on_engine" not in v
    assert "# TYPE fullpod_games_running gauge" in text and "# TYPE fullpod_games_started_total counter" in text


def test_perf_records_and_the_ledger_become_counters(tmp_path):
    prom.note_perf(
        [
            {"kind": "cpu_think", "ms": 3004, "timed_out": True},
            {"kind": "cpu_think", "ms": 0, "timed_out": False, "memo": True},
            {"kind": "cpu_window", "ms": 3150, "thinks": 1},
            {"kind": "table_window", "ms": 9012, "thinks": 6},
            {"kind": "snapshot", "ms": 380, "aborted": True},
        ]
    )
    from fullpod_server.storage import SqliteStore

    UsageLedger(SqliteStore(tmp_path / "l.sqlite3")).record("pilot", "claude-haiku-4-5", usd=0.25, user="u1")
    got = {(n, labels): v for n, labels, v in prom.counters.items()}
    assert got == {
        ("fullpod_cpu_thinks_total", ()): 2,
        ("fullpod_cpu_think_timeouts_total", ()): 1,
        ("fullpod_cpu_think_seconds_total", ()): pytest.approx(3.004),
        ("fullpod_table_waits_total", ()): 1,
        ("fullpod_table_wait_seconds_total", ()): pytest.approx(9.012),
        ("fullpod_snapshot_seconds_total", ()): pytest.approx(0.38),
        ("fullpod_llm_calls_total", (("kind", "pilot"),)): 1,
        ("fullpod_llm_usd_total", (("kind", "pilot"),)): 0.25,
    }


def test_heap_and_rss_are_read_not_guessed(tmp_path):
    assert prom.heap_bytes("1536m") == 1536 << 20 and prom.heap_bytes("2g") == 2 << 30
    assert prom.heap_bytes("") is None
    (tmp_path / "42").mkdir()
    (tmp_path / "42" / "status").write_text("Name:\tjava\nVmRSS:\t  934000 kB\n")
    assert prom.rss_bytes(42, tmp_path) == 934000 * 1024
    assert prom.rss_bytes(43, tmp_path) is None and prom.rss_bytes(None) is None


def test_the_listener_serves_metrics_and_nothing_else(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()

    async def scrape():
        server = await prom.serve(app.state.services, port=0, host="127.0.0.1")
        port = server.sockets[0].getsockname()[1]

        def get(path):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
                    return r.status, r.read().decode()
            except urllib.error.HTTPError as e:
                return e.code, ""

        try:
            return await asyncio.to_thread(get, "/metrics"), await asyncio.to_thread(get, "/api/admin/users")
        finally:
            server.close()

    (ok, body), (missing, _) = asyncio.run(scrape())
    assert ok == 200 and "fullpod_games_running 0" in body
    assert missing == 404
