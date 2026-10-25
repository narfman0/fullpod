"""The `games` index: one document per game in the document store, so the
lobby's history, Spectate, people pages, the per-person game counts and the
Health/digest numbers read rows instead of scanning `games/<id>/`
(docs/production.md step 4).

A document is::

    {"game_id", "state": running|parked|finished, "touched": <epoch s>,
     "owner", "people": [user ids], "visibility", "engine_pin", "started",
     "host": None, "summary": <history.summarize_game, or None>}

- `summary` is exactly what `history.summarize_game` computes from the
  game's `events.jsonl`; None until the stream has its `game.created`.
- `state` is `finished` once the summary says so, else `running` while the
  registry holds a live session, else `parked`.
- `people` is everyone who may call the game theirs — the creator (`owner`,
  "owner" for a record from before owners were stamped) and every seated
  person — so "a person's games" is `where={"people": user_id}`, an array
  membership the store answers on both backends.
- `touched` is when the document was last written: the listing's order,
  newest first (the scan's was the directory's mtime; a backfilled row
  keeps that).
- `host` is stage 2's (which game host holds a running game); one box
  leaves it None.
- `gen`, `fingerprint`, `stored_gen`, `stored_at` are the bucket's
  (docs/production.md step 5, `archive.py`): `gen` moves on each time a
  rewrite finds the stopped game's files changed (`fingerprint`), and
  `stored_gen` is the gen the bucket's copy is. A row from before step 5
  has neither until it is written again or `backup now` uploads it.
- `stats` says the game's pilot and perf numbers are in `game_stats`
  (`STATS`), written when it stops: what Health and the digest read.

**When it is written.** The registry writes a stub at create (what it
knows before the driver records anything: owner, seats' people,
visibility) and marks a resume running, both synchronously, so the
per-person counts behind `require_room` see the game before anything is
awaited. Then the stream's lifecycle events — `game.created`,
`seat.joined`, `game.visibility`, `game.resumed`, `game.resume_failed`,
`game.parked`, `game.finished` — each rewrite the document from the
stream, and so do the end of a park, an abort, and a driver that stops
on its own. `update` re-reads the stream (`summarize_game`, cached per
file, so a second write of an unchanged stream is a stat) under a lock
per game, so the last writer always wrote the newest state.

**What stays a read of the directory.** A running game's row is
refreshed from its own stream when it is listed (its turn count moves
every turn, which no lifecycle event marks); the game is on this box by
definition. One game's page — a replay, its review, a hide — still reads
`summarize_game`, through `GameArchive.game_dir`, which fetches a game
that is only in the bucket, because what follows reads the directory
anyway. A game whose directory is not here keeps its row's summary when
the row is rewritten: no local directory is not "no game".

**The backfill.** `backfill()` (at boot, in the background) indexes every
game directory the index does not know, with the directory's mtime as
`touched`, rewrites any document left `running` by a process that died
without parking, and writes the stats row of any stopped game that has
none — idempotent, so every boot runs it. `compare()` is the check that
the index, the games here and the bucket's manifests agree (`python -m
fullpod_server.dbtool games`).
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

from fullpod_server.history import summarize_game
from fullpod_server.storage import DocumentStore, default_store

logger = logging.getLogger(__name__)

COLLECTION = "games"
# A game's pilot and perf numbers (`GamesIndex.stats`), apart from its row:
# the listings read every row, and these carry every latency of the game.
STATS = "game_stats"
# What a rewrite from the stream keeps from the row before it: the archive's
# bookkeeping (`archive.py`) and whether the stats row exists.
CARRIED = ("gen", "stored_gen", "stored_at", "stats", "fingerprint")
# What of a game directory is the game (and is uploaded, `archive.py`): not
# symlinks (the five-JVM engine's log links point outside it), not dotfiles
# (the cache's `.read` mark), not a rewrite's working copies (`dbtool
# recompact` keeps `events.jsonl.orig` until the bucket has the new form).
SKIPPED_SUFFIXES = (".orig", ".new", ".tmp")


def local_files(d: Path) -> Iterator[tuple[str, Path]]:
    """(relative path, path) for every file of a game directory that is the game."""
    for dirpath, dirs, files in os.walk(d):
        dirs[:] = sorted(x for x in dirs if not x.startswith(".") and not Path(dirpath, x).is_symlink())
        for name in sorted(files):
            p = Path(dirpath, name)
            if name.startswith(".") or name.endswith(SKIPPED_SUFFIXES) or p.is_symlink() or not p.is_file():
                continue
            yield p.relative_to(d).as_posix(), p


def fingerprint(d: Path) -> str:
    """Every file's name, size and mtime, hashed: what says a stopped game
    was written to since its row was."""
    h = hashlib.sha256()
    for rel, p in local_files(d):
        with contextlib.suppress(OSError):
            st = p.stat()
            h.update(f"{rel}\0{st.st_size}\0{st.st_mtime_ns}\n".encode())
    return h.hexdigest()[:32]


STATES = ("running", "parked", "finished")
# What the stream records that changes a game's row: its seats, its
# visibility, its sessions and its end.
INDEXED_EVENTS = frozenset(
    {
        "game.created",
        "seat.joined",
        "game.visibility",
        "game.resumed",
        "game.resume_failed",
        "game.parked",
        "game.finished",
    }
)


def people_of(owner: str | None, seat_people: dict | None) -> list[str]:
    """`history.is_participant` as a list: the creator, then each seated person."""
    out = [owner or "owner"]
    for pid in (seat_people or {}).values():
        if pid and pid not in out:
            out.append(pid)
    return out


def state_of(summary: dict | None, live: bool) -> str:
    if summary is not None and summary.get("finished"):
        return "finished"
    return "running" if live else "parked"


def document(game_id: str, summary: dict | None, *, live: bool, touched: float, prev: dict | None = None) -> dict:
    """The index row for a game from its summary (or, before its
    `game.created`, from the stub the registry wrote)."""
    prev = prev or {}
    if summary is None:
        return {**prev, "game_id": game_id, "state": state_of(None, live), "touched": touched}
    return {
        "game_id": game_id,
        "state": state_of(summary, live),
        "touched": touched,
        "owner": summary.get("owner") or "owner",
        "people": people_of(summary.get("owner"), summary.get("seat_people")),
        "visibility": summary.get("visibility") or "private",
        "engine_pin": summary.get("engine_pin"),
        "started": summary.get("started"),
        "host": prev.get("host"),
        "summary": summary,
    }


class GamesIndex:
    def __init__(self, data_dir: Path, store: DocumentStore | None = None):
        self.data_dir = Path(data_dir)
        self._store = store
        self._locks: dict[str, threading.Lock] = {}
        self._locks_lock = threading.Lock()
        # Moves on every write to a game's row, in this process: the ops
        # loop asks it before re-reading the whole index for the archive's
        # retry (`GameArchive.pending`), so a quiet minute costs no query.
        self.version = 0
        # (version, monotonic time, found work) of the ops loop's last
        # look at `pending`; it skips the read while the version stands.
        self.pending_seen: tuple[int, float, bool] | None = None

    @property
    def store(self) -> DocumentStore:
        # Resolved on use, like the other stores' defaults: a test that
        # points FULLPOD_DB_URL elsewhere before building the app gets its own.
        if self._store is None:
            self._store = default_store()
        return self._store

    def _lock(self, game_id: str) -> threading.Lock:
        with self._locks_lock:
            return self._locks.setdefault(game_id, threading.Lock())

    # ---- writes ----

    def stub(
        self, game_id: str, *, owner: str | None, seat_people: dict | None, visibility: str, now: float | None = None
    ) -> None:
        """A new game, before its driver has recorded anything: running, its
        people known, no summary yet (listings skip it until it has one)."""
        now = now or time.time()
        with self._lock(game_id):
            self.version += 1
            self.store.put(
                COLLECTION,
                game_id,
                {
                    "game_id": game_id,
                    "state": "running",
                    "touched": now,
                    "owner": owner or "owner",
                    "people": people_of(owner, seat_people),
                    "visibility": visibility,
                    "engine_pin": None,
                    "started": now,
                    "host": None,
                    "summary": None,
                },
            )

    def mark_running(self, game_id: str) -> None:
        """A resume, before its driver records `game.resumed`: the state only
        (re-reading a long stream here would hold the event loop)."""
        with self._lock(game_id):
            doc = self.store.get(COLLECTION, game_id)
            if doc is not None:
                self.version += 1
                self.store.put(COLLECTION, game_id, {**doc, "state": "running", "touched": time.time()})

    def update(
        self, game_id: str, live: bool | Callable[[str], bool] = False, *, touched: float | None = None
    ) -> dict | None:
        """Rewrite one game's row from its stream. `live` (or a function of
        the id, asked under the lock) says whether a session holds it now.
        Returns the row written, None when there is no stream and no row.

        A game whose directory is not on this machine (in the bucket, out of
        the cache) keeps the summary its row has: no local stream is not "no
        game". A rewrite that leaves the game not running, from a local
        directory that changed since the row last said (`fingerprint`), is
        a write to it: `gen` moves on, so the archive uploads the game again
        (`archive.py`), and the game's pilot and perf numbers are written
        beside the row (`STATS`). A rewrite of an unchanged game (a
        shutdown walking every game it holds) moves nothing."""
        d = self.data_dir / game_id
        with self._lock(game_id):
            local = (d / "events.jsonl").exists()
            summary = summarize_game(d) if local else None
            prev = self.store.get(COLLECTION, game_id)
            if summary is None and prev is None:
                return None
            if summary is None and not local and prev is not None and prev.get("summary"):
                summary = prev["summary"]
            is_live = live(game_id) if callable(live) else live
            doc = document(game_id, summary, live=is_live, touched=touched or time.time(), prev=prev)
            for k in CARRIED:
                if prev is not None and k in prev:
                    doc[k] = prev[k]
            if local and summary is not None and doc["state"] != "running":
                fp = fingerprint(d)
                if fp != (prev or {}).get("fingerprint") or (prev or {}).get("gen") is None:
                    doc["gen"] = int((prev or {}).get("gen") or 0) + 1
                    doc["fingerprint"] = fp
                    doc["stats"] = self._write_stats(game_id)
            self.version += 1
            self.store.put(COLLECTION, game_id, doc)
            return doc

    def mark_stored(self, game_id: str, gen: int, stored_at: float | None = None) -> dict | None:
        """The archive uploaded `gen` of this game: the row records it as
        `stored_gen` (a row from before `gen` existed gets that gen too)."""
        with self._lock(game_id):
            doc = self.store.get(COLLECTION, game_id)
            if doc is None:
                return None
            if doc.get("gen") is not None and int(doc.get("stored_gen") or 0) >= gen:
                return doc
            doc = {**doc, "stored_gen": gen, "stored_at": stored_at or time.time()}
            if doc.get("gen") is None:
                doc["gen"] = gen
            self.version += 1
            self.store.put(COLLECTION, game_id, doc)
            return doc

    def forget(self, game_id: str) -> None:
        with self._lock(game_id):
            self.version += 1
            self.store.delete(COLLECTION, game_id)
            self.store.delete(STATS, game_id)

    # ---- per-game numbers for Health and the digest ----

    def _write_stats(self, game_id: str) -> bool:
        """What `health.metrics` needs from a game's own files — the pilots'
        logs and the engine's perf records — read when the game stops
        running, so the digest reads rows instead of every directory."""
        from fullpod_server.health import perf_stats, pilot_stats

        d = self.data_dir / game_id
        try:
            self.store.put(STATS, game_id, {"game_id": game_id, "pilot": pilot_stats(d), "perf": perf_stats(d)})
        except Exception:
            logger.exception("games index: couldn't write the stats of %s", game_id)
            return False
        return True

    def stats(self, game_ids: set[str], live_ids: set[str] | None = None) -> dict[str, dict]:
        """{game_id: {"pilot", "perf"}} for these games: a running one (on this
        box by definition) from its directory, every other from `STATS`, and
        one with no stats row yet from its directory when that is here."""
        from fullpod_server.health import perf_stats, pilot_stats

        live = live_ids or set()
        stored = {d["game_id"]: d for d in self.store.list(STATS)} if game_ids - live else {}
        out: dict[str, dict] = {}
        for gid in game_ids:
            d = self.data_dir / gid
            if gid not in live and gid in stored:
                out[gid] = stored[gid]
            elif (d / "events.jsonl").exists():
                out[gid] = {"pilot": pilot_stats(d), "perf": perf_stats(d)}
        return out

    # ---- reads ----

    def get(self, game_id: str) -> dict | None:
        return self.store.get(COLLECTION, game_id)

    def rows(self, where: dict | None = None) -> list[dict]:
        return self.store.list(COLLECTION, where=where)

    def listing(
        self, person: str | None = None, live_ids: set[str] | None = None
    ) -> list[tuple[float, str, Callable[[], dict | None]]]:
        """(order, game_id, summary) for `history.page_games`, newest first:
        `person`'s games, or every game. A game in `live_ids` is read from
        its own stream (`summarize_game`, cached) so its turn count is now's."""
        docs = self.rows({"people": person} if person is not None else None)
        live = live_ids or set()
        out = []
        for d in docs:
            gid = d["game_id"]
            stored = d.get("summary")
            if gid in live:

                def fresh(gid=gid, stored=stored):
                    return summarize_game(self.data_dir / gid) or (dict(stored) if stored else None)

                out.append((float(d.get("touched") or 0), gid, fresh))
            else:
                out.append((float(d.get("touched") or 0), gid, lambda stored=stored: dict(stored) if stored else None))
        out.sort(key=lambda t: (t[0], t[1]), reverse=True)
        return out

    def running_owned_by(self, user_id: str) -> int:
        """Games this person created that a session holds now (`require_room`'s share)."""
        return len(self.rows({"state": "running", "owner": user_id}))

    def started_by_since(self, user_id: str, since: float) -> int:
        """Games this person created since `since` (`require_room`'s games an hour)."""
        return sum(1 for d in self.rows({"owner": user_id}) if (d.get("started") or 0) >= since)

    # ---- the backfill and the check ----

    def _dirs(self) -> list[Path]:
        if not self.data_dir.is_dir():
            return []
        return [d for d in self.data_dir.iterdir() if d.is_dir() and (d / "events.jsonl").exists()]

    def backfill(self, live: Callable[[str], bool] = lambda _gid: False) -> dict:
        """Index every game directory the index does not have (its mtime as
        `touched`), and rewrite every row left `running` that no session
        holds (a process that died without parking). Idempotent. Returns
        {"dirs", "indexed", "backfilled", "reconciled"}."""
        known = {d["game_id"]: d for d in self.rows()}
        backfilled = reconciled = 0
        dirs = self._dirs()
        for d in dirs:
            if d.name in known:
                continue
            with self._lock(d.name):
                if self.store.get(COLLECTION, d.name) is not None:
                    continue  # a game created while this ran wrote its own
            try:
                mtime = d.stat().st_mtime
            except OSError:
                continue
            if self.update(d.name, live, touched=mtime) is not None:
                backfilled += 1
        for gid, doc in known.items():
            if doc.get("state") == "running" and not live(gid):
                self.update(gid, live, touched=doc.get("touched"))
                reconciled += 1
            elif doc.get("state") != "running" and not doc.get("stats") and (self.data_dir / gid).is_dir():
                # A row from before the stats were kept beside it: written
                # once, from the directory, without touching the row's gen.
                with self._lock(gid):
                    if self._write_stats(gid):
                        fresh = self.store.get(COLLECTION, gid)
                        if fresh is not None:
                            self.version += 1
                            self.store.put(COLLECTION, gid, {**fresh, "stats": True})
        return {
            "dirs": len(dirs),
            "indexed": self.store.count(COLLECTION),
            "backfilled": backfilled,
            "reconciled": reconciled,
        }

    def compare(self, manifests: dict[str, int] | None = None) -> dict:
        """Does the index say what the games say? For every game directory
        on this machine with a `game.created`: a row whose summary is the
        one the stream gives now, in the state it implies (`running` rows
        are listed, not compared: whether a session holds one is the
        running process's to know).

        `manifests` is the bucket's ({game_id: gen}, `GameArchive.manifests`);
        with it, a game is where its row says when it is local or stored,
        and every row that is not running must have its current `gen` in
        the bucket. Without it (a unit test, a box before step 5), only the
        directories count.

        {"dirs", "rows", "running", "missing", "extra", "differ": {id: [field, …]},
        "stored", "pending", "orphaned", "agree": bool}: `missing` a game
        here with no row; `extra` a row with a summary and no game (no
        directory, no manifest); `pending` a row whose current gen is not
        the bucket's; `orphaned` a manifest with no row."""
        docs = {d["game_id"]: d for d in self.rows()}
        missing: list[str] = []
        differ: dict[str, list[str]] = {}
        running: list[str] = []
        seen: set[str] = set()
        for d in self._dirs():
            s = summarize_game(d)
            if s is None:
                continue
            seen.add(d.name)
            doc = docs.get(d.name)
            if doc is None:
                missing.append(d.name)
                continue
            if doc.get("state") == "running":
                running.append(d.name)
                continue
            stored = doc.get("summary") or {}
            fields = sorted(k for k in set(s) | set(stored) if s.get(k) != stored.get(k))
            if doc.get("state") != state_of(s, False):
                fields.append("state")
            want = document(d.name, s, live=False, touched=0)
            fields += [k for k in ("owner", "people", "visibility", "engine_pin") if doc.get(k) != want[k]]
            if fields:
                differ[d.name] = fields
        stored = manifests or {}
        extra = sorted(
            gid for gid, doc in docs.items() if gid not in seen and gid not in stored and doc.get("summary") is not None
        )
        pending: list[str] = []
        orphaned: list[str] = []
        if manifests is not None:
            for gid, doc in docs.items():
                if doc.get("state") == "running" or doc.get("summary") is None:
                    continue
                gen = doc.get("gen")
                if doc.get("stored_gen") is None or doc.get("stored_gen") != gen or stored.get(gid) != gen:
                    pending.append(gid)
            orphaned = sorted(gid for gid in stored if gid not in docs)
        return {
            "dirs": len(seen),
            "rows": len(docs),
            "running": sorted(running),
            "missing": sorted(missing),
            "extra": extra,
            "differ": differ,
            "stored": len(stored),
            "pending": sorted(pending),
            "orphaned": orphaned,
            "agree": not missing and not extra and not differ and not pending and not orphaned,
        }
