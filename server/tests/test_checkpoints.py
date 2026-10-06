"""Step 6 of the volume plan (#73, docs/production.md): a park uploads the
game inside its bound, a running game checkpoints at every turn line, and a
game whose directory is gone — a fresh disk after a deploy, or after a
crash that parked nothing — resumes from the bucket's copy: from its saved
board on the same engine pin, by replaying its record across a pin move."""

import asyncio
import json
import shutil
import threading
import time

import pytest
from helpers import make_app, sign_in
from starlette.testclient import TestClient

from fullpod_server import archive as ar
from fullpod_server import blobs
from fullpod_server.decisions import DecisionOption
from fullpod_server.games_index import GamesIndex
from fullpod_server.history import TURN_RE
from fullpod_server.storage import SqliteStore

PIN_A, PIN_B = "pin-A", "pin-B"


class TurnGame:
    """A driver that plays like the engine as the registry sees it: the
    record (`server_game_events.jsonl`), a saved board per turn when a CPU
    sits at the table, a turn line on the stream per turn — then a question
    to You that nobody answers, so the game stays running."""

    def __init__(self, stream, router, *, turns=3, cpu=True, pin=PIN_A, **kw):
        self.stream, self.router, self.kw = stream, router, kw
        self.turns, self.cpu, self.pin = turns, cpu, pin
        self.dir = kw["game_dir"]
        self.played = asyncio.Event()

    def _record(self, line: dict) -> None:
        with (self.dir / "server_game_events.jsonl").open("a") as f:
            f.write(json.dumps(line) + "\n")

    async def run(self) -> None:
        start = 1
        if "resume_seed" in self.kw:
            prior = [json.loads(x) for x in (self.dir / "events.jsonl").read_text().splitlines()]
            texts = [e["data"]["text"] for e in prior if e["type"] == "engine.message"]
            start = 1 + max(int(m.group(1)) for t in texts if (m := TURN_RE.match(t)))
            await self.stream.append(
                "game.resumed",
                {
                    "from_snapshot": "snapshot_from" in self.kw,
                    "engine": {"pin": self.pin},
                    **({"engine_pin_from": self.kw["resume_pin_from"]} if "resume_pin_from" in self.kw else {}),
                },
            )
        else:
            owner = self.kw.get("owner")
            await self.stream.append(
                "game.created",
                {
                    "players": ["You", "AI-1"],
                    "seat_labels": {"You": "Jon", "AI-1": "Rival"},
                    "owner": owner,
                    "seat_people": {"You": owner},
                    "human_seats": ["You"],
                    "seed": 7,
                    "engine": {"pin": self.pin},
                    "cpu_seats": ["AI-1"] if self.cpu else [],
                    "visibility": "private",
                },
            )
            (self.dir / "My-Deck.dck").write_text("1 Island\n")
            (self.dir / "ai1-Their-Deck.dck").write_text("1 Swamp\n")
            await self.stream.append("seat.joined", {"deck": "My Deck"}, seat="You")
            await self.stream.append("seat.joined", {"deck": "Their Deck", "cpu": self.cpu}, seat="AI-1")
            (self.dir / "AI-1_llm.jsonl").write_text('{"type": "game_start", "model": "fake-pilot"}\n')
        self._record({"seq": 0, "type": "game_start", "players": [{"name": "You-x"}, {"name": "AI1-x"}]})
        for turn in range(start, start + self.turns):
            self._record({"seq": 10 * turn, "type": "turn_change", "turn": turn})
            self._record(
                {
                    "seq": 10 * turn + 1,
                    "type": "decision",
                    "player": "You-x",
                    "query_type": "ASK",
                    "response": {"type": "boolean", "value": False},
                }
            )
            if self.cpu or "snapshot_from" in self.kw:
                (self.dir / "snapshot.bin").write_bytes(f"board at turn {turn} on {self.pin}".encode() * 50)
            with (self.dir / "AI-1_llm.jsonl").open("a") as f:
                f.write('{"type": "llm_response", "llm_ms": 900}\n')
            await self.stream.append("engine.message", {"text": f"— Turn {turn} (Jon) —"})
        self.played.set()
        await self.router.ask("You", "Your move?", [DecisionOption("pass", "Pass priority")])


def factory(**opts):
    made: list[TurnGame] = []

    def make(stream, router, **kw):
        game = TurnGame(stream, router, **{**opts, **kw})
        made.append(game)
        return game

    make.made = made  # type: ignore[attr-defined]
    return make


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home of its own (its store, games and bucket) on engine pin A."""
    h = tmp_path / "one"
    monkeypatch.setenv("FULLPOD_HOME", str(h))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{h / 'fullpod.sqlite3'}")
    monkeypatch.setenv("FULLPOD_BLOB_DIR", str(tmp_path / "bucket"))
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", h / "games")
    from fullpod_server.card_data import CardIndex

    bulk = tmp_path / "bulk.jsonl"
    card = {"oracle_id": "o1", "name": "Sol Ring", "layout": "normal", "type_line": "Artifact", "legalities": {}}
    bulk.write_text(json.dumps(card) + "\n")
    monkeypatch.setattr(
        "fullpod_server.app.CardIndex",
        lambda: CardIndex(db_path=tmp_path / "cards.sqlite3", bulk=bulk, flavor_names=tmp_path / "none.json"),
    )
    on_pin(monkeypatch, PIN_A)
    return h


def on_pin(monkeypatch, pin: str) -> None:
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: pin)
    monkeypatch.setattr("fullpod_server.seat_engine.engine_pin", lambda: pin)


def _start(c, drivers) -> str:
    gid = c.post("/api/games", json={}).json()["game_id"]
    game = drivers.made[-1]
    for _ in range(200):
        if game.played.is_set():
            break
        time.sleep(0.01)
    assert game.played.is_set()
    c.portal.call(c.app.state.registry.settle)
    return gid


def _stream(d) -> list[dict]:
    return [json.loads(x) for x in (d / "events.jsonl").read_text().splitlines()]


def _turn_lines(events) -> list[str]:
    return [e["data"]["text"] for e in events if e["type"] == "engine.message" and "Turn" in e["data"]["text"]]


def test_a_running_game_checkpoints_each_turn_with_only_what_a_resume_reads(home):
    drivers = factory(turns=3)
    with TestClient(make_app(driver_factory=drivers)) as c:
        sign_in(c)
        reg = c.app.state.registry
        gid = _start(c, drivers)
        d = reg.data_dir / gid
        m = reg.archive.manifest(gid)
        assert m["checkpoint"]["turn"] == 3 and m["gen"] == 1
        assert set(m["files"]) == {
            "events.jsonl",
            "server_game_events.jsonl",
            "snapshot.bin",
            "My-Deck.dck",
            "ai1-Their-Deck.dck",
        }  # the pilot's log is the park's to upload
        # The copy is exactly the local files as they were at turn 3.
        for rel, meta in m["files"].items():
            assert blobs.decompress(reg.archive.blobs.get(meta["key"])) == (d / rel).read_bytes()
        row = reg.index.get(gid)
        assert row["state"] == "running" and row["stored_gen"] == row["gen"] == 1
        assert row["summary"]["turns"] == 3 and row["summary"]["snapshot"] is True
        # Nothing changed since: nothing is sent, the manifest stays.
        assert reg.archive.checkpoint(gid, 3)["status"] == "current"
        # A line the engine is half-way through writing is left for the next one.
        record = (d / "server_game_events.jsonl").read_bytes()
        with (d / "server_game_events.jsonl").open("a") as f:
            f.write('{"seq": 98, "type": "phase_change"}\n{"seq": 99, "type": "deci')
        r = reg.archive.checkpoint(gid, 3)
        assert r["status"] == "checkpointed" and r["sent"] == 1
        stored = reg.archive.manifest(gid)["files"]["server_game_events.jsonl"]
        assert (
            blobs.decompress(reg.archive.blobs.get(stored["key"])) == record + b'{"seq": 98, "type": "phase_change"}\n'
        )
        assert reg.archive.checkpoint(gid, 3)["status"] == "current"  # half a line is not a change
        # Only the objects the manifest names are kept.
        keys = {meta["key"] for meta in reg.archive.manifest(gid)["files"].values()}
        assert set(reg.archive.blobs.list(f"games/{gid}/")) == keys | {ar.manifest_key(gid)}
        c.delete(f"/api/games/{gid}")


def test_a_park_uploads_the_game_and_a_fresh_disk_resumes_it_from_its_saved_board(home):
    drivers = factory(turns=2)
    with TestClient(make_app(driver_factory=drivers)) as c:
        sign_in(c)
        gid = _start(c, drivers)
        d = c.app.state.registry.data_dir / gid
    # The shutdown parked it and uploaded it inside the park's bound: the
    # pilot's log too, and the stream with its game.parked.
    reg_index = GamesIndex(home / "games", SqliteStore(home / "fullpod.sqlite3"))
    row = reg_index.get(gid)
    assert row["state"] == "parked" and row["stored_gen"] == row["gen"] == 2
    a = ar.GameArchive(home / "games", reg_index, blobs.from_env())
    assert a.stored_is_current(gid) and "AI-1_llm.jsonl" in a.manifest(gid)["files"]
    played = _stream(d)
    assert played[-1]["type"] == "game.parked"
    board = (d / "snapshot.bin").read_bytes()

    shutil.rmtree(d)  # the next machine's disk is empty
    drivers = factory(turns=1)
    with TestClient(make_app(driver_factory=drivers)) as c:
        sign_in(c)
        reg = c.app.state.registry
        listed = {g["game_id"]: g for g in c.get("/api/games").json()["games"]}[gid]
        assert listed["resume"]["resumable"] is True
        r = c.post(f"/api/games/{gid}/resume")
        assert r.status_code == 200, r.text
        assert r.json() == {"game_id": gid, "replaying": 0, "from_snapshot": True}
        kw = drivers.made[-1].kw
        assert kw["snapshot_from"] == d / "snapshot.bin" and "resume_from" not in kw
        assert _stream(d)[: len(played)] == played
        assert (d / "server_game_events.1.jsonl").exists()
        game = drivers.made[-1]
        for _ in range(200):
            if game.played.is_set():
                break
            time.sleep(0.01)
        assert board != (d / "snapshot.bin").read_bytes()  # turn 3's board
        c.portal.call(reg.settle)
        # The resume's rotation is in the bucket's copy from its first checkpoint.
        m = reg.archive.manifest(gid)
        assert m["checkpoint"]["turn"] == 3
        assert {"server_game_events.1.jsonl", "server_game_events.jsonl"} <= set(m["files"])
        assert "AI-1_llm.jsonl" in m["files"]  # the park's copy of it, until the next park
        c.delete(f"/api/games/{gid}")


def test_a_park_on_a_fresh_disk_resumes_across_a_pin_move_by_replaying(home, monkeypatch):
    drivers = factory(turns=2, cpu=False)
    with TestClient(make_app(driver_factory=drivers)) as c:
        sign_in(c)
        gid = _start(c, drivers)
        d = c.app.state.registry.data_dir / gid
        # A table of LLM seats on a box that kept a board anyway (#21).
        (d / "snapshot.bin").write_bytes(b"written on pin A")
    played = _stream(d)
    shutil.rmtree(d)

    on_pin(monkeypatch, PIN_B)
    drivers = factory(turns=1, cpu=False, pin=PIN_B)
    with TestClient(make_app(driver_factory=drivers)) as c:
        sign_in(c)
        reg = c.app.state.registry
        r = c.post(f"/api/games/{gid}/resume")
        assert r.status_code == 200, r.text
        assert r.json() == {"game_id": gid, "replaying": 2, "from_snapshot": False}
        kw = drivers.made[-1].kw
        assert kw["resume_pin_from"] == PIN_A and kw["resume_from"] == d / "server_game_events.1.jsonl"
        assert "snapshot_from" not in kw and not (d / "snapshot.bin").exists()
        assert _stream(d)[: len(played)] == played
        game = drivers.made[-1]
        for _ in range(200):
            if game.played.is_set():
                break
            time.sleep(0.01)
        c.portal.call(reg.settle)
        # The board the resume removed is gone from the bucket's copy too.
        m = reg.archive.manifest(gid)
        assert m["checkpoint"]["turn"] == 3 and "snapshot.bin" not in m["files"]
        assert {"server_game_events.1.jsonl", "server_game_events.jsonl"} <= set(m["files"])
        c.delete(f"/api/games/{gid}")


def test_a_game_killed_without_a_park_resumes_from_its_last_checkpoint(home):
    drivers = factory(turns=3)
    with TestClient(make_app(driver_factory=drivers)) as c:
        sign_in(c)
        reg = c.app.state.registry
        gid = _start(c, drivers)
        d = reg.data_dir / gid
        checkpointed = _stream(d)
        board = (d / "snapshot.bin").read_bytes()
        # Then the bucket stops answering, the game plays on a little...
        reg.archive.blobs, real = _Broken(), reg.archive.blobs
        c.portal.call(reg.games[gid].stream.append, "engine.message", {"text": "— Turn 4 (Jon) —"})
        c.portal.call(reg.settle)
        # ... and the process is killed: no park, no upload, the row still running.
        reg.archive.blobs = real
        game = reg.games.pop(gid)
        c.portal.call(game.shutdown)
    assert GamesIndex(home / "games", SqliteStore(home / "fullpod.sqlite3")).get(gid)["state"] == "running"
    shutil.rmtree(d)  # an ephemeral disk

    drivers = factory(turns=1)
    with TestClient(make_app(driver_factory=drivers)) as c:
        sign_in(c)
        reg = c.app.state.registry
        for _ in range(200):  # the boot backfill reconciles the row the dead process left
            if reg.index.get(gid)["state"] == "parked":
                break
            time.sleep(0.01)
        listed = {g["game_id"]: g for g in c.get("/api/games").json()["games"]}[gid]
        assert listed["resume"]["resumable"] is True and listed["turns"] == 3
        assert not d.exists()
        r = c.post(f"/api/games/{gid}/resume")
        assert r.status_code == 200, r.text
        assert r.json()["from_snapshot"] is True
        resumed = _stream(d)
        assert resumed[: len(checkpointed)] == checkpointed
        assert _turn_lines(resumed[: len(checkpointed) + 1])[-1] == "— Turn 3 (Jon) —"  # turn 4 was lost
        assert drivers.made[-1].kw["snapshot_from"].read_bytes() == board
        c.delete(f"/api/games/{gid}")


class _Broken:
    where = "broken"

    def __getattr__(self, name):
        def fail(*a, **k):
            raise OSError("the bucket is down")

        return fail


class _Slow:
    """A bucket that takes its time over every write, and counts the copies."""

    def __init__(self, inner, delay: float):
        self.inner, self.delay = inner, delay
        self.where = inner.where
        self.manifests = 0
        self.lock = threading.Lock()

    def put(self, key, data):
        time.sleep(self.delay)
        if key.endswith("/manifest.json"):
            with self.lock:
                self.manifests += 1
        self.inner.put(key, data)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def test_checkpoints_coalesce_under_a_slow_bucket_and_never_slow_the_game(home):
    drivers = factory(turns=1)
    with TestClient(make_app(driver_factory=drivers)) as c:
        sign_in(c)
        reg = c.app.state.registry
        gid = _start(c, drivers)
        reg.archive.blobs = slow = _Slow(reg.archive.blobs, 0.2)
        stream = reg.games[gid].stream

        async def ten_turns() -> float:
            t0 = time.monotonic()
            for turn in range(2, 12):
                (reg.data_dir / gid / "snapshot.bin").write_bytes(f"board {turn}".encode())
                await stream.append("engine.message", {"text": f"— Turn {turn} (Jon) —"})
            return time.monotonic() - t0

        took = c.portal.call(ten_turns)
        # Ten turn lines appended without waiting on one upload (each takes
        # 0.2 s a write here, three writes a copy).
        assert took < 0.5, took
        c.portal.call(reg.settle)
        # The one in flight, then one more for the newest turn: not ten.
        assert slow.manifests == 2, slow.manifests
        m = reg.archive.manifest(gid)
        assert m["checkpoint"]["turn"] == 11
        assert blobs.decompress(reg.archive.blobs.get(m["files"]["snapshot.bin"]["key"])) == b"board 11"
        reg.archive.blobs = slow.inner
        c.delete(f"/api/games/{gid}")


def test_a_park_whose_upload_misses_the_bound_still_parks_and_the_ops_loop_finishes_it(home):
    drivers = factory(turns=1)
    app = make_app(driver_factory=drivers)
    with TestClient(app) as c:
        sign_in(c)
        reg = c.app.state.registry
        gid = _start(c, drivers)
        reg.archive.blobs = slow = _Slow(reg.archive.blobs, 1.0)
        t0 = time.monotonic()
        c.portal.call(lambda: reg.shutdown_all(timeout=0.3))
        assert time.monotonic() - t0 < 0.9
        row = reg.index.get(gid)
        assert row["state"] == "parked" and row["gen"] > (row.get("stored_gen") or 0)
        assert _stream(reg.data_dir / gid)[-1]["type"] == "game.parked"  # parked here all the same
        assert reg.archive.pending() == [gid]
        reg.archive.blobs = slow.inner  # the cut-short upload's thread finishes on it
        from fullpod_server.ops import _upload_pending

        reg._closing = False  # the next boot's ops loop
        c.portal.call(_upload_pending, c.app.state.services)
        c.portal.call(reg.settle)
        assert reg.archive.pending() == [] and reg.archive.stored_is_current(gid)


def test_a_copy_cut_short_before_its_manifest_leaves_the_last_one_whole(tmp_path):
    """Objects are named by their content: a checkpoint that dies after
    writing the new stream and before its manifest never overwrote what
    the manifest in the bucket points at."""
    from test_api import _paused_game

    games = tmp_path / "games"
    games.mkdir()
    d = _paused_game(games, "park1", decisions=2)
    idx = GamesIndex(games, SqliteStore(tmp_path / "s.sqlite3"))
    idx.backfill()
    bucket = blobs.DirBlobs(tmp_path / "bucket")
    a = ar.GameArchive(games, idx, bucket)
    assert a.upload("park1")["status"] == "stored"
    before = (d / "events.jsonl").read_bytes()
    idx.mark_running("park1")
    with (d / "events.jsonl").open("a") as f:
        f.write('{"seq": 9, "ts": 3.0, "type": "engine.message", "data": {"text": "— Turn 2 (Jon) —"}}\n')

    class NoManifest:
        where = "dying"

        def put(self, key, data):
            if key.endswith("/manifest.json"):
                raise OSError("killed")
            bucket.put(key, data)

        def __getattr__(self, name):
            return getattr(bucket, name)

    a.blobs = NoManifest()
    with pytest.raises(OSError):
        a.checkpoint("park1", 2)
    a.blobs = bucket
    shutil.rmtree(d)
    assert a.fetch("park1")["status"] == "fetched"
    assert (d / "events.jsonl").read_bytes() == before
