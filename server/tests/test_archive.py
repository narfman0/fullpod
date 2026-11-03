"""Step 5 of the volume plan (#72, docs/production.md): every game in a
bucket, local disk a read-through cache. The blob layer on both backends
(a directory, and S3 through moto), the round trip a backup is for — play,
back up, restore into an empty home, boot on it, read the replay and the
decks — the readers that fetch a game the cache no longer has, the prune,
and the nightly store dump."""

import io
import json
import os
import time

import boto3
import pytest
from helpers import make_app, recv_until, sign_in
from moto import mock_aws
from starlette.testclient import TestClient

from fullpod_server import archive as ar
from fullpod_server import backup, blobs, dbtool, health, store_dump
from fullpod_server.games_index import GamesIndex
from fullpod_server.storage import SqliteStore

DECK = "1 Sol Ring\n1 Command Tower\n"
PILOT_LOG = [
    {"type": "game_start", "model": "fake-pilot"},
    {"type": "llm_response", "llm_ms": 900},
    {"type": "tool_call", "tool": "choose_action", "decision_ms": 1200, "result": json.dumps({"ok": True})},
]


# ---- the blob layer ----


def _conformance(b) -> None:
    assert b.list("") == [] and not b.exists("games/a/manifest.json")
    with pytest.raises(KeyError):
        b.get("games/a/manifest.json")
    b.put("games/a/manifest.json", b"{}")
    b.put("games/a/events.jsonl.zst", blobs.compress(b"x" * 10_000))
    b.put("games/ab/manifest.json", b"{}")
    b.put("store/2026-10-06.jsonl.zst", b"z")
    b.put("games/a/Heads-I-Win,-Tails-(UR).dck.zst", b"d")  # a deck's name, as the driver writes it
    assert b.exists("games/a/manifest.json") and b.get("games/a/manifest.json") == b"{}"
    assert blobs.decompress(b.get("games/a/events.jsonl.zst")) == b"x" * 10_000
    assert b.list("games/a/") == [
        "games/a/Heads-I-Win,-Tails-(UR).dck.zst",
        "games/a/events.jsonl.zst",
        "games/a/manifest.json",
    ]
    assert len(b.list("games/")) == 4 and b.list("store/") == ["store/2026-10-06.jsonl.zst"]
    b.put("games/a/manifest.json", b'{"gen": 2}')  # overwrite
    assert b.get("games/a/manifest.json") == b'{"gen": 2}'
    b.delete("games/a/manifest.json")
    b.delete("games/a/manifest.json")  # missing is fine
    assert not b.exists("games/a/manifest.json")
    for bad in ("", "/a", "a//b", "a/../b", "a/./b", "a\\b"):
        with pytest.raises(ValueError):
            b.put(bad, b"")


def test_the_directory_backend(tmp_path):
    _conformance(blobs.DirBlobs(tmp_path / "bucket"))


def test_the_s3_backend_through_boto3():
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="fullpod-test")
        _conformance(blobs.S3Blobs("fullpod-test", boto3.client("s3", region_name="us-east-1")))


def test_the_backend_comes_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("FULLPOD_BLOB_DIR", str(tmp_path / "b"))
    b = blobs.from_env()
    assert isinstance(b, blobs.DirBlobs) and b.where == f"dir:{tmp_path / 'b'}"
    monkeypatch.delenv("FULLPOD_BLOB_DIR")
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    assert blobs.from_env().where == f"dir:{tmp_path / 'home' / 'bucket'}"
    monkeypatch.setenv("BUCKET_NAME", "fullpod-dev")
    monkeypatch.setenv("AWS_ENDPOINT_URL_S3", "https://storage.example")
    monkeypatch.setenv("AWS_REGION", "auto")
    s3 = blobs.from_env()
    assert isinstance(s3, blobs.S3Blobs) and s3.where == "s3://fullpod-dev"
    assert s3.client.meta.endpoint_url == "https://storage.example"


# ---- a game, played through the app ----


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home of its own: its store, its games, and the bucket (conftest's)."""
    h = tmp_path / "one"
    monkeypatch.setenv("FULLPOD_HOME", str(h))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{h / 'fullpod.sqlite3'}")
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", h / "games")
    # A card index of its own, whatever order the suite runs in.
    from fullpod_server.card_data import CardIndex

    bulk = tmp_path / "bulk.jsonl"
    card = {"oracle_id": "o1", "name": "Sol Ring", "layout": "normal", "type_line": "Artifact", "legalities": {}}
    bulk.write_text(json.dumps(card) + "\n")
    monkeypatch.setattr(
        "fullpod_server.app.CardIndex",
        lambda: CardIndex(db_path=tmp_path / "cards.sqlite3", bulk=bulk, flavor_names=tmp_path / "none.json"),
    )
    return h


def _play(c, visibility: str = "private") -> str:
    """A game to its end, with the files a real one leaves beside the
    stream: the seat's deck and a pilot's log."""
    reg = c.app.state.registry
    gid = c.post("/api/games", json={"visibility": visibility}).json()["game_id"]
    d = reg.data_dir / gid
    (d / "human.dck").write_text(DECK)
    (d / "AI-1_llm.jsonl").write_text("".join(json.dumps(r) + "\n" for r in PILOT_LOG))
    with c.websocket_connect(f"/ws/games/{gid}") as ws:
        for choice in ("yes", "p1"):
            req = recv_until(ws, "decision.requested")
            ws.send_text(json.dumps({"type": "decision", "request_id": req["data"]["request_id"], "choice": choice}))
        recv_until(ws, "game.finished")
    for _ in range(200):
        if not reg.live(gid):
            break
        time.sleep(0.02)
    c.portal.call(reg.settle)
    # The registry keeps a game played to its end until the process goes;
    # let go of it, as the next boot would, so its readers read the record.
    reg.games.pop(gid)
    return gid


def test_a_finished_game_is_uploaded_and_any_later_write_uploads_it_again(home):
    with TestClient(make_app()) as c:
        sign_in(c)
        reg = c.app.state.registry
        gid = _play(c)
        row = reg.index.get(gid)
        assert row["state"] == "finished" and row["stored_gen"] == row["gen"] >= 1
        m = reg.archive.manifest(gid)
        assert m["gen"] == row["gen"] and {"events.jsonl", "human.dck", "AI-1_llm.jsonl"} <= set(m["files"])
        assert reg.archive.stored_is_current(gid)
        # A visibility change on the finished game is a write to it.
        assert c.post(f"/api/games/{gid}/visibility", json={"visibility": "public"}).status_code == 200
        c.portal.call(reg.settle)
        again = reg.index.get(gid)
        assert again["gen"] == row["gen"] + 1 and again["stored_gen"] == again["gen"]
        assert again["visibility"] == "public"
        assert reg.archive.manifest(gid)["gen"] == again["gen"] and reg.archive.stored_is_current(gid)
        # ... and with the upload failing, the row says the copy is behind,
        # which the ops loop's pass picks up once the bucket is back.
        real = reg.archive.blobs
        reg.archive.blobs = _Broken()
        assert c.post(f"/api/games/{gid}/visibility", json={"visibility": "private"}).status_code == 200
        c.portal.call(reg.settle)
        assert reg.archive.pending() == [gid] and not reg.archive.stored_is_current(gid)
        reg.archive.blobs = real
        from fullpod_server.ops import _upload_pending

        c.portal.call(_upload_pending, c.app.state.services)
        c.portal.call(reg.settle)
        assert reg.archive.pending() == [] and reg.archive.stored_is_current(gid)


class _Broken:
    where = "broken"

    def __getattr__(self, name):
        def fail(*a, **k):
            raise OSError("the bucket is down")

        return fail


def test_the_round_trip_play_back_up_restore_into_an_empty_home_and_read_it(home, tmp_path, monkeypatch):
    url = f"sqlite:///{home / 'fullpod.sqlite3'}"
    with TestClient(make_app()) as c:
        sign_in(c)
        gid = _play(c)
        played = c.get(f"/api/games/{gid}/events").json()["events"]
    assert any(e["type"] == "game.finished" for e in played)
    # Nothing is left to upload (the registry did it as the game stopped),
    # and the bucket lists it beside the index's count.
    out = io.StringIO()
    assert backup.now(home, url, out=out) == 0 and "pending  0" in out.getvalue()
    out = io.StringIO()
    assert backup.list_(home, url, out=out) == 0
    assert f"  {gid}  gen " in out.getvalue() and "games    1 stored" in out.getvalue()
    assert "index    1 rows, 1 not running" in out.getvalue()

    fresh = tmp_path / "two"
    out = io.StringIO()
    assert backup.restore(fresh, out=out) == 0, out.getvalue()
    assert f"  {gid}  restored" in out.getvalue() and "restored 1, exists 0" in out.getvalue()
    assert (fresh / "games" / gid / "human.dck").read_text() == DECK
    out = io.StringIO()
    assert backup.restore(fresh, gid, out=out) == 0 and "restored 0, exists 1" in out.getvalue()

    # An app booted on the restored home, with an empty store of its own.
    monkeypatch.setenv("FULLPOD_HOME", str(fresh))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{fresh / 'fullpod.sqlite3'}")
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", fresh / "games")
    with TestClient(make_app()) as c:
        sign_in(c)
        assert c.app.state.registry.index.get(gid)["state"] == "finished"  # the boot backfill found it
        assert c.get(f"/api/games/{gid}/events").json()["events"] == played
        assert c.get(f"/api/games/{gid}").json()["status"] == "finished"
        assert gid in {g["game_id"] for g in c.get("/api/games").json()["games"]}
        rid = c.post("/api/reports", json={"game_id": gid, "note": "after the restore"}).json()["id"]
        assert c.app.state.services.reports.load(rid)["provenance"]["decklists"]["human.dck"] == DECK.splitlines()


def test_a_game_gone_from_the_cache_still_replays_shares_reviews_and_files_a_report(home):
    """Every reader goes through `game_dir`: with the local copy evicted
    (the prune), each one fetches it back from the bucket."""
    with TestClient(make_app()) as c:
        sign_in(c)
        reg, svc = c.app.state.registry, c.app.state.services
        gid = _play(c, visibility="public")
        d = reg.data_dir / gid
        played = c.get(f"/api/games/{gid}/events").json()["events"]
        info = c.get(f"/api/games/{gid}").json()

        def evict():
            r = reg.archive.prune(days=0)
            assert r["evicted"] == 1 and not d.exists(), r

        evict()
        assert c.get(f"/api/games/{gid}/events").json()["events"] == played
        assert (d / "human.dck").read_text() == DECK  # the whole directory came back
        evict()
        assert c.get(f"/api/games/{gid}").json() == info
        evict()
        c.cookies.clear()
        assert c.get(f"/api/share/games/{gid}/events").json()["events"] == played
        sign_in(c)
        evict()
        assert c.get(f"/api/games/{gid}/review").json()["detail"] == "no review yet"  # the game is there
        evict()
        rid = c.post("/api/reports", json={"game_id": gid, "note": "from history"}).json()["id"]
        rec = svc.reports.load(rid)
        assert rec["events"] and rec["provenance"]["decklists"]["human.dck"] == DECK.splitlines()
        evict()
        assert c.post(f"/api/games/{gid}/hide", json={"hidden": True}).status_code == 200
        # The digest and Health's numbers read the stats row, not the directory.
        evict()
        m = health.metrics(reg.index, [], live_ids=set())
        assert m["by_model"]["fake-pilot"]["calls"] == 1 and m["by_model"]["fake-pilot"]["actions"] == 1
        assert not d.exists()
        # The listings and /me/reviews read rows: nothing fetched.
        assert gid in {g["game_id"] for g in c.get("/api/games").json()["games"]}
        assert not d.exists()
        # A bucket that fails is a 503, not "unknown game".
        reg.archive.blobs, real = _Broken(), reg.archive.blobs
        assert c.get(f"/api/games/{gid}/events").status_code == 503
        reg.archive.blobs = real
        # Unknown and malformed ids are still 404, and ask the bucket nothing.
        assert c.get("/api/games/nosuchgame0/events").status_code == 404
        assert c.get("/api/games/..%2F..%2Fsecret/events").status_code == 404


def test_delete_history_removes_the_bucket_copy_and_the_row(home):
    with TestClient(make_app()) as c:
        sign_in(c)
        reg = c.app.state.registry
        gid = _play(c)
        assert reg.archive.blobs.list(f"games/{gid}/")
        reg.archive.prune(days=0)  # only in the bucket now
        assert c.delete(f"/api/games/{gid}/history").json()["deleted"] is True
        assert reg.archive.blobs.list(f"games/{gid}/") == [] and reg.index.get(gid) is None
        assert not (reg.data_dir / gid).exists()
        assert c.get(f"/api/games/{gid}/events").status_code == 404


def test_the_prune_keeps_running_parked_and_unstored_games_and_caps_the_size(home):
    with TestClient(make_app()) as c:
        sign_in(c)
        reg = c.app.state.registry
        old, new = _play(c), _play(c)
        running = c.post("/api/games", json={}).json()["game_id"]

        def held(gid):
            return gid in reg.games

        # A finished game whose copy is behind (a write the bucket hasn't had).
        behind = _play(c)
        reg.index.store.put("games", behind, {**reg.index.get(behind), "gen": 99})
        now = time.time()
        # By age: nothing is old enough yet.
        assert reg.archive.prune(held, days=7, max_bytes=10**9, now=now)["evicted"] == 0
        # Thirty days on, every finished game whose copy is current goes.
        r = reg.archive.prune(held, days=7, max_bytes=10**9, now=now + 30 * 86400)
        assert r["evicted"] == 2 and not (reg.data_dir / old).exists() and not (reg.data_dir / new).exists()
        assert (reg.data_dir / behind).exists() and (reg.data_dir / running).exists()
        # By size: the oldest-read first, until the rest fit.
        reg.archive.game_dir(old)
        reg.archive.game_dir(new)
        ar.os.utime(reg.data_dir / old / ar.READ_MARK, (now - 100, now - 100))
        size = ar.dir_bytes(reg.data_dir / new)
        r = reg.archive.prune(held, days=7, max_bytes=size, now=now)
        assert r["evicted"] == 1 and not (reg.data_dir / old).exists() and (reg.data_dir / new).exists()
        c.delete(f"/api/games/{running}")


def test_backup_prune_drops_stored_finished_games_and_spares_recent_and_running_ones(home):
    """The cache's retention on demand, from outside the server: a finished
    game the bucket holds goes, a running one and one written within
    `--recent` stay, and a read afterwards fetches the evicted one back."""
    with TestClient(make_app()) as c:
        sign_in(c)
        reg = c.app.state.registry
        done = _play(c)
        running = c.post("/api/games", json={}).json()["game_id"]
        url = os.environ["FULLPOD_DB_URL"]
        out = io.StringIO()
        # Just played: written within the default hour, so left alone.
        assert backup.prune(home, url, days=0, out=out) == 0
        assert "evicted  0" in out.getvalue() and (reg.data_dir / done).exists()
        out = io.StringIO()
        assert backup.prune(home, url, days=0, recent=0, out=out) == 0, out.getvalue()
        assert "evicted  1" in out.getvalue()
        assert not (reg.data_dir / done).exists() and (reg.data_dir / running).exists()
        # Back from the bucket on the next read.
        assert c.get(f"/api/games/{done}/events").status_code == 200
        assert (reg.data_dir / done).exists()
        c.delete(f"/api/games/{running}")


def test_a_parked_game_is_uploaded_and_never_evicted(tmp_path):
    from test_api import _paused_game

    games = tmp_path / "games"
    games.mkdir()
    _paused_game(games, "park1", decisions=2)
    store = SqliteStore(tmp_path / "s.sqlite3")
    idx = GamesIndex(games, store)
    idx.backfill()
    # A row from before `gen` (as the box's are): `backup now`'s, not the ops loop's.
    row = {k: v for k, v in idx.get("park1").items() if k not in ("gen", "fingerprint")}
    store.put("games", "park1", row)
    a = ar.GameArchive(games, idx, blobs.DirBlobs(tmp_path / "bucket"))
    assert a.pending() == [] and a.pending(legacy=True) == ["park1"]
    assert a.upload("park1")["status"] == "stored"
    assert a.upload("park1")["status"] == "current"  # nothing new: nothing sent
    assert idx.get("park1")["stored_gen"] == 1 and a.stored_is_current("park1")
    assert a.prune(days=0, max_bytes=0)["evicted"] == 0 and (games / "park1").is_dir()
    # A file that does not match its manifest is refused, and nothing is left half-written.
    import shutil

    shutil.rmtree(games / "park1")
    key = a.manifest("park1")["files"]["events.jsonl"]["key"]
    a.blobs.put(key, blobs.compress(b"tampered\n"))
    with pytest.raises(ar.FetchFailed):
        a.fetch("park1")
    assert not (games / "park1").exists() and not list((games / ar.FETCHING).iterdir())


def test_the_archive_works_the_same_on_s3(tmp_path):
    from test_games_index import _write

    games = tmp_path / "games"
    _write(games, "g1", owner="ann", finished=True)
    (games / "g1" / "events.jsonl.orig").write_text("the 92 MB original")
    (games / "g1" / ".read").touch()
    idx = GamesIndex(games, SqliteStore(tmp_path / "s.sqlite3"))
    idx.backfill()
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="fullpod-test")
        a = ar.GameArchive(games, idx, blobs.S3Blobs("fullpod-test", client))
        out = io.StringIO()
        assert backup.now(tmp_path, f"sqlite:///{tmp_path / 's.sqlite3'}", out=out, blobs=a.blobs) == 0
        assert "  g1  stored" in out.getvalue()
        key = a.manifest("g1")["files"]["events.jsonl"]["key"]
        assert a.blobs.list("games/g1/") == [key, "games/g1/manifest.json"]
        assert key.startswith("games/g1/events.jsonl.") and key.endswith(".zst")
        assert a.prune(days=0)["evicted"] == 1 and not (games / "g1").exists()
        assert (a.game_dir("g1") / "events.jsonl").is_file() and a.stored_is_current("g1")
        out = io.StringIO()
        assert dbtool.games(f"sqlite:///{tmp_path / 's.sqlite3'}", games, out=out, blobs=a.blobs) == 0, out.getvalue()


# ---- the nightly store dump ----


def test_the_store_dump_round_trips_through_dbtool_and_keeps_the_last_n(tmp_path, monkeypatch):
    src = SqliteStore(tmp_path / "src.sqlite3")
    src.put("users", "u1", {"user_id": "u1", "email": "a@example.com"})
    src.put("games", "g1", {"game_id": "g1", "state": "finished", "people": ["u1"]})
    src.append("usage", {"usd": 0.01, "kind": "pilot"})
    src.append("usage", {"usd": 0.02, "kind": "review"})
    bucket = blobs.DirBlobs(tmp_path / "bucket")
    monkeypatch.setenv("FULLPOD_STORE_DUMPS_KEEP", "2")
    for day in ("2026-10-01", "2026-10-02", "2026-10-03"):
        r = store_dump.write(src, bucket, day)
    assert r == {
        "key": "store/2026-10-03.jsonl.zst",
        "documents": 2,
        "logs": 2,
        "bytes": r["bytes"],
        "removed": ["store/2026-10-01.jsonl.zst"],
    }
    assert store_dump.dumps(bucket) == ["store/2026-10-02.jsonl.zst", "store/2026-10-03.jsonl.zst"]
    target = f"sqlite:///{tmp_path / 'restored.sqlite3'}"
    out = io.StringIO()
    assert dbtool.restore("store/2026-10-03.jsonl.zst", target, out=out, blobs=bucket) == 0, out.getvalue()
    assert "the target reads back the same counts" in out.getvalue()
    back = SqliteStore(tmp_path / "restored.sqlite3")
    assert back.get("users", "u1") == {"user_id": "u1", "email": "a@example.com"}
    assert back.rows("usage") == src.rows("usage")
    assert back.list("games", where={"people": "u1"})[0]["game_id"] == "g1"
    # A store that has rows is refused; so is a dump that isn't one.
    assert dbtool.restore("store/2026-10-03.jsonl.zst", target, out=io.StringIO(), blobs=bucket) == 1
    (tmp_path / "junk.zst").write_bytes(blobs.compress(b"{}\n"))
    assert dbtool.restore(str(tmp_path / "junk.zst"), target, out=io.StringIO(), blobs=bucket) == 2
    # `dbtool dump --file` writes the same format.
    assert dbtool.dump(f"sqlite:///{tmp_path / 'src.sqlite3'}", tmp_path / "now.zst", out=io.StringIO()) == 0
    assert store_dump.decode((tmp_path / "now.zst").read_bytes())[0][0][0] == "games"


def test_the_ops_loop_dumps_the_store_once_a_day(home, monkeypatch):
    from fullpod_server.ops import _maybe_dump_store

    monkeypatch.setenv("FULLPOD_STORE_DUMP_HOUR", "0")
    with TestClient(make_app()) as c:
        svc = c.app.state.services
        c.portal.call(_maybe_dump_store, svc)
        c.portal.call(_maybe_dump_store, svc)
        keys = store_dump.dumps(svc.registry.archive.blobs)
        assert len(keys) == 1
        docs, _logs = store_dump.decode(svc.registry.archive.blobs.get(keys[0]))
        assert any(coll == "users" for coll, *_ in docs)


def test_the_ops_loop_reads_the_games_index_for_the_retry_only_when_a_row_changed(home, monkeypatch):
    """Every Postgres read is bytes off the free plan's allowance, so a quiet
    minute must not re-read every finished game's row (Neon 80% warning)."""
    from fullpod_server import ops
    from fullpod_server.ops import _upload_pending

    # The app's own ops loop would run the same step on its first tick, racing
    # the calls below past the guard (two reads counted); keep it out.
    monkeypatch.setattr(ops, "BACKUP_INTERVAL_S", float("inf"))
    with TestClient(make_app()) as c:
        svc = c.app.state.services
        reg = svc.registry
        reads = []
        real = reg.archive.pending
        monkeypatch.setattr(reg.archive, "pending", lambda **kw: reads.append(1) or real(**kw))
        c.portal.call(_upload_pending, svc)
        c.portal.call(_upload_pending, svc)
        c.portal.call(_upload_pending, svc)
        assert len(reads) == 1  # the first look; nothing changed since
        reg.index.stub("g1", owner=None, seat_people={}, visibility="private")  # a write to a row
        c.portal.call(_upload_pending, svc)
        c.portal.call(_upload_pending, svc)
        assert len(reads) == 2
        # The net for a write made outside this process: look again after a while.
        monkeypatch.setattr(ops, "BACKUP_RECHECK_S", 0.0)
        c.portal.call(_upload_pending, svc)
        assert len(reads) == 3


def test_the_ops_loop_keeps_looking_while_a_game_is_waiting_for_its_upload(home, monkeypatch):
    """A failed upload must be retried every pass, not once per change."""
    from fullpod_server.ops import _upload_pending

    with TestClient(make_app()) as c:
        sign_in(c)
        svc = c.app.state.services
        reg = svc.registry
        gid = _play(c)
        real = reg.archive.blobs
        reg.archive.blobs = _Broken()
        assert c.post(f"/api/games/{gid}/visibility", json={"visibility": "public"}).status_code == 200
        c.portal.call(reg.settle)
        assert reg.archive.pending() == [gid]
        c.portal.call(_upload_pending, svc)  # still broken: fails, the row stays behind
        c.portal.call(reg.settle)
        assert reg.index.pending_seen[2] is True
        reg.archive.blobs = real
        c.portal.call(_upload_pending, svc)  # no row changed, but work was waiting
        c.portal.call(reg.settle)
        assert reg.archive.pending() == [] and reg.index.pending_seen is not None
