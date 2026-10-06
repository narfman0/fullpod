"""Every game in the bucket, the local directory a read-through cache
(docs/production.md steps 5 and 6).

**The layout.** A game is one object per regular file of its directory,
zstd level 3 (`blobs.compress`), subdirectories as key paths, plus
`games/<id>/manifest.json`:

    {"version": 1, "game_id", "gen", "stored_at", ["checkpoint": {"turn", "at"}],
     "files": {"<relative path>": {"size", "sha256", "mtime", "stored", "key"}}}

`stored` is the compressed size and `key` the object:
`games/<id>/<file>.<sha256[:16]>.zst`, named by its content (`object_key`),
so a write never replaces an object the manifest in the bucket names — an
upload or a checkpoint cut short before its manifest leaves the copy
before it whole, and the objects only that one named are deleted after
the new manifest is written. An entry without `key` is from before #73,
at `games/<id>/<file>.zst` (`file_key`). What is not uploaded
(`games_index.local_files`): symlinks (the five-JVM engine's log links
point outside the directory), dotfiles (the cache's own `.read` mark) and
a rewrite's working copies (`*.orig`, `*.new`, `*.tmp` — `dbtool
recompact` keeps `events.jsonl.orig` beside the new stream).

**`gen` and `stored_gen`.** The game's row in the `games` index carries
both (`games_index.py`): a rewrite of the row that finds the game stopped
and its files changed since the row last said (`fingerprint`: each file's
name, size and mtime) moves `gen` on — a game ending, parking, a
visibility change on a finished game, a recompacted stream — and an
upload records the gen it read as `stored_gen`. The row is the marker, not a file on the disk. An
upload reads the gen first and the files after, so a write that lands
while it runs is uploaded again on the next pass. The manifest is
written last: until it is, the bucket's copy is the previous one.

**When.** The registry uploads a game when its session stops (finished,
aborted, parked; `GameRegistry.reindex`), off the game's task — and a
shutdown's park waits for it, inside the park's bound
(`GameRegistry.park_all`); the ops loop uploads every game whose `gen` is
newer than its `stored_gen` (`pending`), so a bucket outage delays a
backup and never fails a game. Rows from before step 5 have no `gen`;
`python -m fullpod_server.backup now` uploads those (the one-time backfill).

**Checkpoints.** A running game is copied at each turn line
(`checkpoint`, `GameRegistry.checkpoint_soon`): the files a resume reads
(`checkpointed`) that changed since the last copy — the saved board
first, then the engine records, the stream last, each read whole and cut
at its last complete line, since the engine and the stream are still
appending — and, for the rest (the pilots' logs), whatever the last copy
had, until the park's upload. A whole stream is sent again each time
rather than its new tail as parts: compressed, a running game's stream is
tens to a few hundred KB, under the saved board beside it, and one object
per file keeps every reader and the manifest as they are. The
manifest's `gen` is the row's (1 for a game never stopped yet, which the
row takes too), `stored_gen` says it, and `checkpoint` says the turn — so
after a crash on a disk that did not survive, the row the boot backfill
turns `parked` points `game_dir` at that copy, and the resume starts from
it as from a park.

**Reads.** `game_dir(id)` is every reader's way to a game's directory:
the local one when it is there, else the bucket's copy fetched into it —
verified file by file against the manifest — when the row says the game
is stored (a park's copy or a running game's checkpoint). A fetch failure
raises `FetchFailed`.

**The cache is the prune.** `prune` evicts finished games whose bucket
copy is current (`stored_gen == gen`, and the manifest says so) by age
since last read (`FULLPOD_CACHE_DAYS`, default 7) and then, oldest first,
while the cached finished games total more than `FULLPOD_CACHE_MB`
(default 2048). A running or parked game is never evicted.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fullpod_server import blobs as blob_mod
from fullpod_server.blobs import Blobs
from fullpod_server.games_index import GamesIndex, local_files
from fullpod_server.oplog import log_event

logger = logging.getLogger(__name__)

PREFIX = "games/"
MANIFEST = "manifest.json"
READ_MARK = ".read"
FETCHING = ".fetching"
# A read stamps the cache's `.read` mark at most this often.
READ_MARK_EVERY_S = 600
# How many uploads and checkpoints run at once (`GameArchive.executor`).
BUCKET_THREADS = 4
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class FetchFailed(RuntimeError):
    """The game is stored, but its copy could not be read from the bucket."""


def valid_id(game_id: str) -> bool:
    return bool(_ID.fullmatch(game_id or ""))


def manifest_key(game_id: str) -> str:
    return f"{PREFIX}{game_id}/{MANIFEST}"


def file_key(game_id: str, rel: str) -> str:
    """Where a file written before #73 is: one object per file, overwritten
    in place. A manifest entry without a `key` means this one."""
    return f"{PREFIX}{game_id}/{rel}.zst"


def object_key(game_id: str, rel: str, sha256: str) -> str:
    """Where a file is written now: named by its content, so an upload never
    overwrites an object the manifest in the bucket still points at."""
    return f"{PREFIX}{game_id}/{rel}.{sha256[:16]}.zst"


def key_of(game_id: str, rel: str, meta: dict) -> str:
    return meta.get("key") or file_key(game_id, rel)


# What a checkpoint uploads (`GameArchive.checkpoint`): what a resume reads —
# the stream, the engine record and the ones a resume rotated aside, the
# seats' decks, the saved board. Not the pilots' logs and prompts, which
# grow every decision and which no resume reads; the park's upload has them.
_CHECKPOINTED = re.compile(
    r"(events\.jsonl|server_game_events(\.\d+)?\.jsonl|[^/]*-state(\.\d+)?\.jsonl|snapshot\.bin|[^/]*\.dck)"
)


def checkpointed(rel: str) -> bool:
    return bool(_CHECKPOINTED.fullmatch(rel))


def _checkpoint_order(rel: str) -> tuple[int, str]:
    """The saved board first, the stream last: each file read is at least as
    new as the one before it, so the stream a resume reads has every event
    up to the board it loads, and the record every decision up to it."""
    return (0 if rel == "snapshot.bin" else 2 if rel == "events.jsonl" else 1, rel)


def _whole_lines(data: bytes) -> bytes:
    """A file another process is appending to, up to its last complete line."""
    return data[: data.rfind(b"\n") + 1]


def cache_days() -> float:
    return float(os.environ.get("FULLPOD_CACHE_DAYS", "7"))


def cache_bytes() -> int:
    return int(float(os.environ.get("FULLPOD_CACHE_MB", "2048")) * (1 << 20))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def dir_bytes(d: Path) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(d):
        for name in files:
            with contextlib.suppress(OSError):
                total += Path(dirpath, name).lstat().st_size
    return total


def last_used(d: Path) -> float:
    """When the cache last served or wrote this game: its read mark or its stream."""
    out = 0.0
    for p in (d / READ_MARK, d / "events.jsonl"):
        with contextlib.suppress(OSError):
            out = max(out, p.stat().st_mtime)
    return out


class GameArchive:
    def __init__(self, data_dir: Path, index: GamesIndex, blobs: Blobs):
        self.data_dir = Path(data_dir)
        self.index = index
        self.blobs = blobs
        self._locks: dict[str, threading.Lock] = {}
        self._locks_lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None

    @property
    def executor(self) -> ThreadPoolExecutor:
        """The threads the registry's uploads and checkpoints run on: their
        own, so a bucket that hangs holds these and never the default pool
        every game's stream writes go through (`EventStream._append`)."""
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=BUCKET_THREADS, thread_name_prefix="bucket")
        return self._executor

    def close(self) -> None:
        """Let the threads go once nothing will be queued (the app's exit);
        one still in a call finishes it."""
        if self._executor is not None:
            self._executor.shutdown(wait=False)
            self._executor = None

    @classmethod
    def from_env(cls, home: Path | None = None, store=None) -> GameArchive:
        """The archive a CLI works on: `HOME/games` (default `$FULLPOD_HOME`),
        the configured store's index and the configured bucket."""
        from fullpod_server.paths import home as default_home

        games = Path(home or default_home()) / "games"
        return cls(games, GamesIndex(games, store), blob_mod.from_env())

    def _lock(self, game_id: str) -> threading.Lock:
        with self._locks_lock:
            return self._locks.setdefault(game_id, threading.Lock())

    # ---- the bucket's side ----

    def manifest(self, game_id: str) -> dict | None:
        try:
            return json.loads(self.blobs.get(manifest_key(game_id)))
        except KeyError:
            return None

    def stored_ids(self) -> list[str]:
        """Every game the bucket has a manifest for (one listing)."""
        n = len(PREFIX)
        return sorted(k[n:].split("/", 1)[0] for k in self.blobs.list(PREFIX) if k.endswith("/" + MANIFEST))

    def manifests(self) -> dict[str, int]:
        """{game_id: gen} for every stored game (`GamesIndex.compare`)."""
        out = {}
        for gid in self.stored_ids():
            m = self.manifest(gid)
            if m is not None:
                out[gid] = int(m.get("gen") or 0)
        return out

    # ---- upload ----

    def upload(self, game_id: str) -> dict:
        """Put the game's directory in the bucket as its row's current gen.
        {"game_id", "status": stored|current|running|missing|unknown,
        "gen", "files", "sent", "bytes", "stored"}: `sent` how many files
        changed since the last copy (the rest are already there), `bytes`
        their size here, `stored` the whole copy's size in the bucket."""
        out: dict = {"game_id": game_id, "status": "unknown", "gen": None, "files": 0, "sent": 0}
        if not valid_id(game_id):
            return out
        with self._lock(game_id):
            row = self.index.get(game_id)
            if row is None:
                return out
            if row.get("state") == "running":
                return {**out, "status": "running"}
            gen = int(row.get("gen") or 1)
            out["gen"] = gen
            d = self.data_dir / game_id
            if not (d / "events.jsonl").is_file():
                return {**out, "status": "missing"}
            prev = self.manifest(game_id)
            prev_files = (prev or {}).get("files") or {}
            files: dict[str, dict] = {}
            sent = sent_bytes = 0
            for rel, path in local_files(d):
                st = path.stat()
                sha = sha256_file(path)
                before = prev_files.get(rel)
                if before and before.get("sha256") == sha and before.get("size") == st.st_size:
                    files[rel] = {**before, "mtime": st.st_mtime}
                    continue
                data = blob_mod.compress_file(path)
                key = object_key(game_id, rel, sha)
                self.blobs.put(key, data)
                files[rel] = {"size": st.st_size, "sha256": sha, "mtime": st.st_mtime, "stored": len(data), "key": key}
                sent += 1
                sent_bytes += st.st_size
            if prev is not None and int(prev.get("gen") or 0) == gen and prev_files == files:
                self.index.mark_stored(game_id, gen, prev.get("stored_at"))
                return {**out, "status": "current", "files": len(files), "stored": _stored(files)}
            now = time.time()
            manifest = {"version": 1, "game_id": game_id, "gen": gen, "stored_at": now, "files": files}
            self._commit(game_id, manifest, prev_files)
            self.index.mark_stored(game_id, gen, now)
        log_event(logger, "game.stored", game_id=game_id, gen=gen, files=len(files), sent=sent, bytes=sent_bytes)
        return {
            **out,
            "status": "stored",
            "files": len(files),
            "sent": sent,
            "bytes": sent_bytes,
            "stored": _stored(files),
        }

    def _commit(self, game_id: str, manifest: dict, prev_files: dict[str, dict]) -> None:
        """Write the manifest — the moment the new copy becomes the copy —
        then drop the objects only the one before it named."""
        self.blobs.put(manifest_key(game_id), json.dumps(manifest, sort_keys=True).encode())
        keep = {key_of(game_id, rel, meta) for rel, meta in manifest["files"].items()}
        for rel, meta in prev_files.items():
            key = key_of(game_id, rel, meta)
            if key not in keep:
                self.blobs.delete(key)

    def checkpoint(self, game_id: str, turn: int | None = None) -> dict:
        """A running game's copy in the bucket as of now (module docstring,
        "Checkpoints"): every file a resume reads that changed since the
        last copy — the saved board, the stream and the engine record, each
        whole and cut at its last complete line — beside what the last copy
        had of the rest. {"game_id", "status": checkpointed|current|stopped|
        missing|unknown, "gen", "turn", "files", "sent", "bytes", "wrote",
        "stored", "ms"}: `sent` the files written, `bytes` their size here
        and `wrote` what went to the bucket (compressed), `stored` the whole
        copy's size there."""
        out: dict = {"game_id": game_id, "status": "unknown", "gen": None, "turn": turn, "files": 0, "sent": 0}
        if not valid_id(game_id):
            return out
        t0 = time.monotonic()
        with self._lock(game_id):
            row = self.index.get(game_id)
            if row is None:
                return out
            if row.get("state") != "running":
                # Parked or finished while this waited: the stop's own upload
                # is the copy, never one taken as the game was going down.
                return {**out, "status": "stopped"}
            d = self.data_dir / game_id
            if not (d / "events.jsonl").is_file() or not (d / "server_game_events.jsonl").is_file():
                # Before the engine's first line, or between a resume's
                # rotation and the new session's: nothing a resume could start from.
                return {**out, "status": "missing"}
            # A game never stopped yet has no gen: its copy is gen 1, which
            # its first stop moves on from (`GamesIndex.update`).
            gen = int(row.get("gen") or 1)
            out["gen"] = gen
            prev = self.manifest(game_id)
            prev_files = (prev or {}).get("files") or {}
            here = dict(local_files(d))
            files: dict[str, dict] = {}
            sent = sent_bytes = wrote = 0
            for rel in sorted(here, key=_checkpoint_order):
                before = prev_files.get(rel)
                if not checkpointed(rel):
                    if before:
                        files[rel] = before  # the last full copy's, until the park's
                    continue
                path = here[rel]
                st = path.stat()
                if before and before.get("size") == st.st_size and before.get("mtime") == st.st_mtime:
                    files[rel] = before
                    continue
                data = path.read_bytes()
                if rel.endswith(".jsonl"):
                    data = _whole_lines(data)
                sha = hashlib.sha256(data).hexdigest()
                if before and before.get("sha256") == sha:
                    files[rel] = before  # only a partial line more: next time
                    continue
                blob = blob_mod.compress(data)
                key = object_key(game_id, rel, sha)
                self.blobs.put(key, blob)
                files[rel] = {"size": len(data), "sha256": sha, "mtime": st.st_mtime, "stored": len(blob), "key": key}
                sent += 1
                sent_bytes += len(data)
                wrote += len(blob)
            out.update(files=len(files), stored=_stored(files))
            if prev is not None and prev_files == files and (prev.get("checkpoint") or {}).get("turn") == turn:
                return {**out, "status": "current", "ms": round((time.monotonic() - t0) * 1000)}
            now = time.time()
            manifest = {
                "version": 1,
                "game_id": game_id,
                "gen": gen,
                "stored_at": now,
                "checkpoint": {"turn": turn, "at": now},
                "files": files,
            }
            self._commit(game_id, manifest, prev_files)
            self.index.mark_stored(game_id, gen, now)
        ms = round((time.monotonic() - t0) * 1000)
        log_event(
            logger,
            "game.checkpoint",
            game_id=game_id,
            gen=gen,
            turn=turn,
            sent=sent,
            bytes=sent_bytes,
            wrote=wrote,
            ms=ms,
        )
        return {**out, "status": "checkpointed", "sent": sent, "bytes": sent_bytes, "wrote": wrote, "ms": ms}

    def pending(self, *, legacy: bool = False, live: Callable[[str], bool] = lambda _gid: False) -> list[str]:
        """Games whose current gen is not in the bucket, oldest row first:
        every finished or parked row with a `gen` newer than its
        `stored_gen` — and, with `legacy`, the rows from before `gen`
        existed (`backup now`; the ops loop leaves those to it)."""
        rows = self.index.rows({"state": ("finished", "parked")})
        out = []
        for r in sorted(rows, key=lambda r: (float(r.get("touched") or 0), r["game_id"])):
            gen, stored = r.get("gen"), r.get("stored_gen")
            if r.get("summary") is None or live(r["game_id"]):
                continue
            if gen is None and not legacy:
                continue
            if stored is None or int(stored) < int(gen or 1):
                out.append(r["game_id"])
        return out

    def stored_is_current(self, game_id: str) -> bool:
        """Is the bucket's copy of this game exactly what is on this disk?
        The row's `gen` is its `stored_gen`, the manifest is that gen, and
        every local file is in it with the same size and sha256 (and none
        is missing). What a tool that drops a local file needs to know
        first (`dbtool recompact --drop-originals`, #80)."""
        if not valid_id(game_id):
            return False
        row = self.index.get(game_id)
        if row is None or row.get("stored_gen") is None or row.get("stored_gen") != row.get("gen"):
            return False
        m = self.manifest(game_id)
        if m is None or m.get("gen") != row.get("gen"):
            return False
        d = self.data_dir / game_id
        if not d.is_dir():
            return True  # nothing here to differ: the bucket's is the copy
        here = dict(local_files(d))
        want = m.get("files") or {}
        if set(here) != set(want):
            return False
        return all(
            p.stat().st_size == want[rel].get("size") and sha256_file(p) == want[rel].get("sha256")
            for rel, p in here.items()
        )

    # ---- reads ----

    def game_dir(self, game_id: str) -> Path:
        """The game's local directory, fetched from the bucket first when it
        is not here and its row says it is stored. A path that does not
        exist is "no such game" to the caller, as it always was."""
        d = self.data_dir / game_id
        if not valid_id(game_id):
            return d
        if (d / "events.jsonl").is_file():
            self._mark_read(d)
            return d
        row = self.index.get(game_id)
        if row is None or row.get("stored_gen") is None:
            return d
        self.fetch(game_id)
        return d

    def _mark_read(self, d: Path) -> None:
        mark = d / READ_MARK
        try:
            if time.time() - mark.stat().st_mtime < READ_MARK_EVERY_S:
                return
        except OSError:
            pass
        with contextlib.suppress(OSError):
            mark.touch()

    def fetch(self, game_id: str, into: Path | None = None) -> dict:
        """Copy a stored game from the bucket into `into/<id>` (default this
        machine's games directory), every file checked against the manifest's
        size and sha256 and given its mtime back. Files already there are
        kept. {"game_id", "status": fetched|exists|absent, "files", "bytes"};
        a bucket that fails or a file that does not match raises FetchFailed."""
        root = Path(into) if into is not None else self.data_dir
        target = root / game_id
        if not valid_id(game_id):
            return {"game_id": game_id, "status": "absent", "files": 0, "bytes": 0}
        with self._lock(game_id):
            if (target / "events.jsonl").is_file():
                return {"game_id": game_id, "status": "exists", "files": 0, "bytes": 0}
            t0 = time.monotonic()
            try:
                m = self.manifest(game_id)
            except Exception as exc:
                raise FetchFailed(f"{game_id}: manifest: {exc}") from exc
            if m is None:
                return {"game_id": game_id, "status": "absent", "files": 0, "bytes": 0}
            (root / FETCHING).mkdir(parents=True, exist_ok=True)
            tmp = Path(tempfile.mkdtemp(prefix=f"{game_id}-", dir=root / FETCHING))
            total = 0
            try:
                for rel, meta in sorted((m.get("files") or {}).items()):
                    key = key_of(game_id, rel, meta)
                    try:
                        blob_mod.check_key(rel)
                        if not blob_mod.check_key(key).startswith(f"{PREFIX}{game_id}/"):
                            raise ValueError(key)
                    except ValueError:
                        raise FetchFailed(f"{game_id}: bad path in manifest: {rel!r}") from None
                    dest = tmp.joinpath(*rel.split("/"))
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        data = self.blobs.get(key)
                    except KeyError:
                        raise FetchFailed(f"{game_id}: {rel} is in the manifest and not in the bucket") from None
                    with dest.open("wb") as f:
                        blob_mod.copy_decompressed(data, f)
                    if dest.stat().st_size != meta.get("size") or sha256_file(dest) != meta.get("sha256"):
                        raise FetchFailed(f"{game_id}: {rel} does not match its manifest")
                    if meta.get("mtime"):
                        os.utime(dest, (meta["mtime"], meta["mtime"]))
                    total += int(meta.get("size") or 0)
                if not (tmp / "events.jsonl").is_file():
                    raise FetchFailed(f"{game_id}: the stored copy has no events.jsonl")
                if target.exists():
                    # A directory without a stream (half a delete, a stray file): fill it in.
                    for rel, _meta in (m.get("files") or {}).items():
                        dest = target.joinpath(*rel.split("/"))
                        if not dest.exists():
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            os.replace(tmp.joinpath(*rel.split("/")), dest)
                else:
                    os.replace(tmp, target)
            except FetchFailed:
                raise
            except Exception as exc:
                raise FetchFailed(f"{game_id}: {exc}") from exc
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            with contextlib.suppress(OSError):
                (target / READ_MARK).touch()
        log_event(
            logger,
            "game.fetched",
            game_id=game_id,
            files=len(m.get("files") or {}),
            bytes=total,
            ms=round((time.monotonic() - t0) * 1000),
        )
        return {"game_id": game_id, "status": "fetched", "files": len(m.get("files") or {}), "bytes": total}

    # ---- delete and prune ----

    def delete(self, game_id: str) -> bool:
        """Remove a game everywhere: its bucket objects, its local directory
        and its index row. True when there was anything to remove."""
        if not valid_id(game_id):
            return False
        from fullpod_server.history import delete_game_dir

        with self._lock(game_id):
            keys = self.blobs.list(f"{PREFIX}{game_id}/")
            # The manifest first: a copy without it is no copy, never half of one.
            for k in sorted(keys, key=lambda k: not k.endswith("/" + MANIFEST)):
                self.blobs.delete(k)
            local = delete_game_dir(self.data_dir, game_id)
            had_row = self.index.get(game_id) is not None
            self.index.forget(game_id)
        return bool(keys) or local or had_row

    def _evict(self, game_id: str) -> int:
        """Drop a finished game's local copy when the bucket's is current. Bytes freed, 0 if kept."""
        from fullpod_server import board_delta
        from fullpod_server.history import forget_summary

        d = self.data_dir / game_id
        with self._lock(game_id):
            row = self.index.get(game_id)
            if (
                row is None
                or row.get("state") != "finished"
                or row.get("stored_gen") is None
                or row.get("stored_gen") != row.get("gen")
            ):
                return 0
            m = self.manifest(game_id)
            if m is None or m.get("gen") != row.get("gen"):
                return 0
            size = dir_bytes(d)
            shutil.rmtree(d, ignore_errors=True)
            forget_summary(d)
            board_delta.forget(game_id)
        return size

    def prune(
        self,
        held: Callable[[str], bool] = lambda _gid: False,
        *,
        days: float | None = None,
        max_bytes: int | None = None,
        now: float | None = None,
    ) -> dict:
        """The cache's retention (module docstring); `held` says which games
        a session of this process still holds (never evicted, finished or
        not). {"cached", "evicted", "freed", "kept_bytes"}."""
        days = cache_days() if days is None else days
        max_bytes = cache_bytes() if max_bytes is None else max_bytes
        now = now or time.time()
        cached = []
        for r in self.index.rows({"state": "finished"}):
            gid = r["game_id"]
            if held(gid) or r.get("stored_gen") is None or r.get("stored_gen") != r.get("gen"):
                continue
            d = self.data_dir / gid
            if not d.is_dir():
                continue
            cached.append((last_used(d), gid, dir_bytes(d)))
        cached.sort()
        evicted = freed = 0
        total = sum(size for _, _, size in cached)
        for used, gid, size in cached:
            if used >= now - days * 86400 and total <= max_bytes:
                break
            got = self._evict(gid)
            if got or not (self.data_dir / gid).exists():
                evicted += 1
                freed += got
                total -= size
        return {"cached": len(cached), "evicted": evicted, "freed": freed, "kept_bytes": total}


def _stored(files: dict[str, dict]) -> int:
    return sum(int(f.get("stored") or 0) for f in files.values())


def stored_is_current(game_id: str, home: Path | None = None, store=None) -> bool:
    """`GameArchive.stored_is_current` for a CLI, on `HOME` (default
    `$FULLPOD_HOME`), the configured store and the configured bucket."""
    return GameArchive.from_env(home, store).stored_is_current(game_id)
