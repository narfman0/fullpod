"""The `games` index (games_index.py, docs/production.md step 4): written
beside the directory scan and compared with it, the backfill that fills it
from existing game directories, the per-person counts over it, and the
`dbtool games` check — on sqlite, and on Postgres when FULLPOD_TEST_PG_URL
is set."""

import io
import json
import os
import shutil
import time

from helpers import make_app, sign_in
from starlette.testclient import TestClient
from test_api import _paused_game, client  # noqa: F401 — the app fixture

from fullpod_server import backup, dbtool
from fullpod_server.games_index import COLLECTION, GamesIndex
from fullpod_server.history import DirScan, page_games
from fullpod_server.storage import SqliteStore

PG_URL = os.environ.get("FULLPOD_TEST_PG_URL")


def _stores(tmp_path):
    yield "sqlite", SqliteStore(tmp_path / "idx.sqlite3")
    if PG_URL:
        import psycopg

        from fullpod_server.storage import PostgresStore

        pg = PostgresStore(PG_URL)  # the schema first
        with psycopg.connect(PG_URL, autocommit=True) as conn:
            conn.execute("DELETE FROM documents WHERE collection = %s", (COLLECTION,))
        yield "postgres", pg


def _write(data_dir, game_id, *, owner, seat_people=None, finished=False, mtime=None, extra=()):
    d = data_dir / game_id
    d.mkdir(parents=True)
    created = {
        "players": ["You", *(seat_people or {}), "AI-1"],
        "owner": owner,
        "seat_people": {"You": owner, **(seat_people or {})},
        "human_seats": ["You", *(seat_people or {})],
        "visibility": "public",
        "seed": 5,
        "engine": {"pin": "p1"},
    }
    events = [
        {"seq": 0, "ts": 100.0, "type": "game.created", "data": created},
        {"seq": 1, "ts": 101.0, "type": "seat.joined", "seat": "You", "data": {"deck": "Mine"}},
        {"seq": 2, "ts": 102.0, "type": "engine.message", "data": {"text": "— Turn 4 (x) —"}},
        *extra,
    ]
    if finished:
        events.append({"seq": len(events), "ts": 200.0, "type": "game.finished", "data": {"result": "over"}})
    (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    if mtime is not None:
        os.utime(d, (mtime, mtime))
    return d


def test_the_backfill_indexes_every_directory_once_and_lets_go_of_dead_running_rows(tmp_path):
    games = tmp_path / "games"
    _write(games, "aaa", owner="ann", finished=True, mtime=1_000)
    _write(games, "bbb", owner="ann", seat_people={"P2": "7bob"}, mtime=2_000)
    _write(games, "ccc", owner=None, mtime=3_000)  # from before owners were stamped
    (games / "empty").mkdir()  # a game that never recorded its game.created
    for name, store in _stores(tmp_path):
        idx = GamesIndex(games, store)
        assert idx.backfill() == {"dirs": 3, "indexed": 3, "backfilled": 3, "reconciled": 0}, name
        assert idx.backfill() == {"dirs": 3, "indexed": 3, "backfilled": 0, "reconciled": 0}, name  # idempotent
        a, b, c = idx.get("aaa"), idx.get("bbb"), idx.get("ccc")
        assert (a["state"], b["state"], c["state"]) == ("finished", "parked", "parked"), name
        # the directory's mtime is the row's place in the listing, as it was the scan's
        assert (a["touched"], b["touched"], c["touched"]) == (1_000, 2_000, 3_000), name
        assert b["people"] == ["ann", "7bob"] and c["owner"] == "owner" and c["people"] == ["owner"], name
        assert b["engine_pin"] == "p1" and b["visibility"] == "public" and b["host"] is None, name
        assert b["summary"]["turns"] == 4 and b["summary"]["seats"][0]["deck"] == "Mine", name
        # membership: a person's games, by any seat
        assert [g for _, g, _ in idx.listing("7bob")] == ["bbb"], name
        assert [g for _, g, _ in idx.listing("ann")] == ["bbb", "aaa"], name
        assert [g for _, g, _ in idx.listing()] == ["ccc", "bbb", "aaa"], name
        # a row a dead process left running is rewritten from its stream;
        # one a live session holds is not
        store.put(COLLECTION, "bbb", {**b, "state": "running"})
        store.put(COLLECTION, "ccc", {**c, "state": "running"})
        n = idx.backfill(live=lambda gid: gid == "ccc")
        assert n["reconciled"] == 1 and idx.get("bbb")["state"] == "parked" and idx.get("ccc")["state"] == "running"
        assert idx.get("bbb")["touched"] == 2_000, name  # the reconcile keeps its place
        store.close()


def test_the_index_and_the_scan_agree_and_the_check_says_where_they_dont(tmp_path):
    games = tmp_path / "games"
    for i, gid in enumerate(("g1", "g2", "g3")):
        _write(games, gid, owner="ann", finished=gid == "g1", mtime=1_000 + i)
    idx = GamesIndex(games, SqliteStore(tmp_path / "s.sqlite3"))
    idx.backfill()
    assert idx.compare() == {
        "dirs": 3,
        "rows": 3,
        "running": [],
        "missing": [],
        "extra": [],
        "differ": {},
        "stored": 0,
        "pending": [],
        "orphaned": [],
        "agree": True,
    }
    # The same pages, row for row, from either source.
    assert page_games(idx, 10, engine_pin="p1") == page_games(DirScan(games), 10, engine_pin="p1")
    # a game the index never heard of, a row with no directory, a stream that moved on
    _write(games, "g4", owner="ann")
    idx.store.put(COLLECTION, "gone", {**idx.get("g2"), "game_id": "gone"})
    with (games / "g3" / "events.jsonl").open("a") as fh:
        fh.write(json.dumps({"seq": 3, "ts": 300.0, "type": "game.finished", "data": {"result": "x"}}) + "\n")
    r = idx.compare()
    assert r["missing"] == ["g4"] and r["extra"] == ["gone"] and not r["agree"]
    assert r["differ"] == {"g3": ["ended", "finished", "result", "state"]}
    out = io.StringIO()
    assert dbtool.games(f"sqlite:///{tmp_path / 's.sqlite3'}", games, out=out) == 1
    text = out.getvalue()
    assert "missing  1" in text and "  differ  g3: ended, finished, result, state" in text and "agree    no" in text
    idx.backfill()
    idx.update("g3")
    idx.forget("gone")
    url = f"sqlite:///{tmp_path / 's.sqlite3'}"
    # The index and the directories agree; the bucket has none of it yet.
    assert idx.compare()["agree"]
    out = io.StringIO()
    assert dbtool.games(url, games, out=out) == 1
    assert "pending  4" in out.getvalue() and "stored   0" in out.getvalue()
    assert backup.main(["now", "--home", str(tmp_path), "--url", url]) == 0
    assert dbtool.main(["games", "--url", url, "--home", str(tmp_path)]) == 0
    # A game whose directory is gone from this machine is still agreed on:
    # its row and its manifest say where it is.
    shutil.rmtree(games / "g1")
    out = io.StringIO()
    assert dbtool.games(url, games, out=out) == 0, out.getvalue()
    assert "dirs     3" in out.getvalue() and "stored   4" in out.getvalue()
    # A manifest with no row is orphaned.
    idx.forget("g2")
    out = io.StringIO()
    assert dbtool.games(url, games, out=out) == 1 and "  orphaned g2" in out.getvalue()


def test_every_lifecycle_write_keeps_the_index_and_the_scan_in_step(client, monkeypatch):  # noqa: F811
    """Played through the app: games created, left, parked, resumed and
    running — the index says what the scan says, and the lobby reads it."""
    games = client.app.state.services.data_dir
    games.mkdir(parents=True, exist_ok=True)
    _paused_game(games, "park1", decisions=2)
    monkeypatch.setattr("fullpod_server.seat_engine.engine_pin", lambda: "abc")
    # A restart on the same home: its boot backfill finds the game on disk.
    with TestClient(make_app()) as c:
        sign_in(c)
        svc = c.app.state.services
        svc.engine_pin = lambda: "abc"
        idx = svc.registry.index
        assert idx.get("park1")["state"] == "parked"
        running = c.post("/api/games", json={}).json()["game_id"]
        left = c.post("/api/games", json={}).json()["game_id"]
        assert idx.get(running)["state"] == "running" and idx.get(running)["people"] == ["owner"]
        assert c.delete(f"/api/games/{left}").status_code == 200
        assert idx.get(left)["state"] == "finished" and idx.get(left)["summary"]["aborted"] is True
        assert c.post("/api/games/park1/resume").status_code == 200
        assert idx.get("park1")["state"] == "running"
        assert c.post("/api/games/park1/pause").json()["parked"] is True
        assert idx.get("park1")["state"] == "parked"

        r = idx.compare()
        assert r["agree"] and r["running"] == [running] and r["dirs"] == 3, r
        live = {g for g in svc.registry.games if svc.registry.live(g)}
        by_index = page_games(idx, 10, live, engine_pin="abc")[0]
        by_scan = page_games(DirScan(games), 10, live, engine_pin="abc")[0]
        assert sorted(by_index, key=lambda g: g["game_id"]) == sorted(by_scan, key=lambda g: g["game_id"])
        assert {g["game_id"] for g in c.get("/api/games").json()["games"]} == {running, left, "park1"}

        # a game deleted from history leaves the index with its directory
        assert c.delete(f"/api/games/{left}/history").json()["deleted"] is True
        assert idx.get(left) is None and idx.compare()["agree"]


def test_the_per_person_counts_are_the_indexs_and_outlive_a_restart(tmp_path):
    store = SqliteStore(tmp_path / "c.sqlite3")
    idx = GamesIndex(tmp_path / "games", store)
    now = time.time()
    idx.stub("a", owner="bob", seat_people={"You": "bob"}, visibility="public", now=now - 4000)
    idx.stub("b", owner="bob", seat_people={"You": "bob"}, visibility="public", now=now - 60)
    idx.stub("c", owner="ann", seat_people={"You": "ann", "P2": "bob"}, visibility="public", now=now)
    again = GamesIndex(tmp_path / "games", store)  # a new process, the same store
    assert again.running_owned_by("bob") == 2 and again.started_by_since("bob", now - 3600) == 1
    assert {d["game_id"] for d in again.rows({"people": "bob"})} == {"a", "b", "c"}
    assert page_games(again, 10, person="bob") == ([], None)  # no summary yet: nothing to list


def test_require_room_counts_from_the_index(client):  # noqa: F811
    """`user_max_games` counts the games a person hosts that the index says
    are running — including one another process wrote."""
    svc = client.app.state.services
    svc.user_max_games = 2
    bob = sign_in(client, "bob@example.com")
    svc.registry.index.stub("elsewhere", owner=bob, seat_people={"You": bob}, visibility="public")
    assert client.post("/api/games", json={}).status_code == 200
    r = client.post("/api/games", json={})
    assert r.status_code == 429 and "already have 2 games running" in r.json()["detail"]
    svc.registry.index.forget("elsewhere")
    assert client.post("/api/games", json={}).status_code == 200
