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
`summarize_game`, because what follows reads the directory anyway.

**The backfill.** `backfill()` (at boot, in the background) indexes every
game directory the index does not know, with the directory's mtime as
`touched`, and rewrites any document left `running` by a process that
died without parking — idempotent, so every boot runs it and only the
first one after this shipped has work. `compare()` is the check that the
index and the scan agree (`python -m fullpod_server.dbtool games`).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path

from fullpod_server.history import summarize_game
from fullpod_server.storage import DocumentStore, default_store

logger = logging.getLogger(__name__)

COLLECTION = "games"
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
                self.store.put(COLLECTION, game_id, {**doc, "state": "running", "touched": time.time()})

    def update(
        self, game_id: str, live: bool | Callable[[str], bool] = False, *, touched: float | None = None
    ) -> dict | None:
        """Rewrite one game's row from its stream. `live` (or a function of
        the id, asked under the lock) says whether a session holds it now.
        Returns the row written, None when there is no stream and no row."""
        with self._lock(game_id):
            summary = summarize_game(self.data_dir / game_id)
            prev = self.store.get(COLLECTION, game_id)
            if summary is None and prev is None:
                return None
            is_live = live(game_id) if callable(live) else live
            doc = document(game_id, summary, live=is_live, touched=touched or time.time(), prev=prev)
            self.store.put(COLLECTION, game_id, doc)
            return doc

    def forget(self, game_id: str) -> None:
        with self._lock(game_id):
            self.store.delete(COLLECTION, game_id)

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
        return {
            "dirs": len(dirs),
            "indexed": self.store.count(COLLECTION),
            "backfilled": backfilled,
            "reconciled": reconciled,
        }

    def compare(self) -> dict:
        """Does the index say what the scan says? For every game directory
        with a `game.created`: a row whose summary is the one the stream
        gives now, in the state it implies (`running` rows are listed, not
        compared: whether a session holds one is the running process's to
        know). Rows with a summary and no directory are `extra`.
        {"dirs", "rows", "running", "missing", "extra", "differ": {id: [field, …]}, "agree": bool}."""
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
        extra = sorted(gid for gid, doc in docs.items() if gid not in seen and doc.get("summary") is not None)
        return {
            "dirs": len(seen),
            "rows": len(docs),
            "running": sorted(running),
            "missing": sorted(missing),
            "extra": extra,
            "differ": differ,
            "agree": not missing and not extra and not differ,
        }
