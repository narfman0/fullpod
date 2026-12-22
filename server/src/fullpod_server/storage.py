"""Storage interface: small JSON documents in named collections + append-only
logs. Two backends behind one `DocumentStore` protocol:

- `SqliteStore`   — the default, one file `$FULLPOD_HOME/fullpod.sqlite3`.
- `PostgresStore` — `FULLPOD_DB_URL=postgresql://…` (needs the `postgres`
                    extra: `uv sync --extra postgres`; the image has it).

Every product store (decks, AI decks, gameplans, printings cache, usage
ledger, users, tables, …) is written against the protocol, so switching a
deployment from files-on-a-volume to a managed database is a URL change, and
`python -m fullpod_server.dbtool copy` moves a sqlite home's rows across.
Per-game event streams and engine logs are *not* documents; they stay files
under `$FULLPOD_HOME/games/<id>/` (append-heavy, MBs), and a stopped game's
directory is copied to the bucket (`archive.py`). The two tables themselves
go to the bucket nightly (`store_dump.py`).

**Filtered reads.** `list(collection, where=…)` and `rows(log, where=…)`
return only the documents / log rows whose fields equal the given values, so
a caller looking for one table by its code, or one person's reviews, does
not fetch the whole collection — free on sqlite, a round trip of everything
on a database a network away. `where` is deliberately small:

- keys are field names, a dot reaching into a nested object
  (`{"patreon.id": "123"}`);
- a value is a string, number or bool, compared for equality, or a
  tuple / list / set of them, meaning "any of" (`{"status": ("open",
  "starting")}`);
- a field holding an array matches when the array contains the value —
  membership, which is how "a person's games" is asked of the `games`
  index (`{"people": user_id}`, `games_index.py`); a field holding an
  object never matches a scalar;
- every key must match (AND); there is no "not equal", no range, no null
  (a missing field and a null one are the same thing on sqlite and not on
  Postgres, so `None` is refused rather than meaning two things).

Anything richer stays a Python filter over the narrowed result. One known
seam between the backends, used by no caller: on sqlite `true` equals `1`.

**Field updates.** `put` writes a whole document, so a read-modify-`put`
writes back every field it read, including one another writer changed in
between. `patch(collection, id, fields, drop=…)` sets (or removes) only the
named top-level fields of an existing document, in one statement, so two
writers of different fields never undo each other. The user record is
written this way: the credit ledger moves its cached balance while the
account renames itself or changes a preference (#134, docs/credits.md).
"""

from __future__ import annotations

import atexit
import json
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, Protocol, TypeVar

from fullpod_server.paths import home

Scalar = str | int | float | bool
Where = Mapping[str, Scalar | tuple[Scalar, ...] | list[Scalar] | set[Scalar] | frozenset[Scalar]]

T = TypeVar("T")


class DocumentStore(Protocol):
    def get(self, collection: str, doc_id: str) -> dict | None: ...
    def put(self, collection: str, doc_id: str, doc: dict) -> None: ...
    def patch(self, collection: str, doc_id: str, fields: Mapping[str, Any], drop: Iterable[str] = ()) -> bool: ...
    def delete(self, collection: str, doc_id: str) -> bool: ...
    def delete_older(self, collection: str, before: float) -> int: ...
    def list(self, collection: str, where: Where | None = None) -> list[dict]: ...
    def count(self, collection: str) -> int: ...
    def append(self, log: str, row: dict) -> None: ...
    def rows(self, log: str, where: Where | None = None) -> list[dict]: ...
    def close(self) -> None: ...


_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")


def _clauses(where: Where | None) -> list[tuple[list[str], tuple[Scalar, ...]]]:
    """`where` as (path, allowed values) pairs, validated once for both
    backends: a bad key or a None is a programming error, never a query."""
    out = []
    for key, value in (where or {}).items():
        if not _KEY.fullmatch(key):
            raise ValueError(f"where: bad field name {key!r}")
        values = tuple(value) if isinstance(value, tuple | list | set | frozenset) else (value,)
        if not values or any(v is None or not isinstance(v, Scalar) for v in values):
            raise ValueError(f"where: {key!r} needs a string, number or bool (or a non-empty collection of them)")
        out.append((key.split("."), values))
    return out


def _patch_keys(fields: Mapping[str, Any], drop: Iterable[str]) -> tuple[list[str], list[str]]:
    """`patch`'s top-level field names, validated once for both backends."""
    keys, gone = list(fields), list(drop)
    for key in (*keys, *gone):
        if "." in key or not _KEY.fullmatch(key):
            raise ValueError(f"patch: bad field name {key!r}")
    return keys, gone


_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    collection TEXT NOT NULL,
    id TEXT NOT NULL,
    body TEXT NOT NULL,
    updated REAL NOT NULL,
    PRIMARY KEY (collection, id)
);
CREATE TABLE IF NOT EXISTS logs (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    log TEXT NOT NULL,
    body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS logs_by_log ON logs(log, seq);
"""


class SqliteStore:
    """Thread-safe: one connection per thread (sqlite connections must not be
    shared across threads), a process lock around writes, WAL for readers."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._write_lock = threading.Lock()
        with self._conn() as c:
            c.executescript(_SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, isolation_level=None, timeout=30)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = conn
        return conn

    @staticmethod
    def _where_sql(where: Where | None) -> tuple[str, list]:
        """Each clause as `json_extract … IN (…)`, or — when the field holds
        an array — a `json_each` over it for any element in the values."""
        sql, params = "", []
        for path, values in _clauses(where):
            marks = ",".join("?" * len(values))
            sql += (
                " AND CASE json_type(body, ?)"
                f" WHEN 'array' THEN EXISTS (SELECT 1 FROM json_each(body, ?) AS e WHERE e.value IN ({marks}))"
                f" ELSE json_extract(body, ?) IN ({marks}) END"
            )
            p = "$." + ".".join(path)
            params += [p, p, *values, p, *values]
        return sql, params

    def get(self, collection: str, doc_id: str) -> dict | None:
        row = (
            self._conn()
            .execute("SELECT body FROM documents WHERE collection=? AND id=?", (collection, doc_id))
            .fetchone()
        )
        return json.loads(row[0]) if row else None

    def put(self, collection: str, doc_id: str, doc: dict) -> None:
        with self._write_lock:
            self._conn().execute(
                "INSERT INTO documents(collection, id, body, updated) VALUES (?,?,?,?) "
                "ON CONFLICT(collection, id) DO UPDATE SET body=excluded.body, updated=excluded.updated",
                (collection, doc_id, json.dumps(doc), time.time()),
            )

    def patch(self, collection: str, doc_id: str, fields: Mapping[str, Any], drop: Iterable[str] = ()) -> bool:
        """Set `fields` and remove `drop` — top-level fields of one existing
        document — in one statement, leaving every other field as the
        database holds it (the module docstring, "Field updates"). False
        when there is no such document; nothing is created."""
        keys, gone = _patch_keys(fields, drop)
        body, params = "body", []
        if keys:
            body = f"json_set({body}, {', '.join('?, json(?)' for _ in keys)})"
            for k in keys:
                params += [f'$."{k}"', json.dumps(fields[k])]
        if gone:
            body = f"json_remove({body}, {', '.join('?' for _ in gone)})"
            params += [f'$."{k}"' for k in gone]
        with self._write_lock:
            cur = self._conn().execute(
                f"UPDATE documents SET body={body}, updated=? WHERE collection=? AND id=?",
                (*params, time.time(), collection, doc_id),
            )
            return cur.rowcount > 0

    def delete(self, collection: str, doc_id: str) -> bool:
        with self._write_lock:
            cur = self._conn().execute("DELETE FROM documents WHERE collection=? AND id=?", (collection, doc_id))
            return cur.rowcount > 0

    def delete_older(self, collection: str, before: float) -> int:
        """Delete every document in `collection` last written before `before`
        (epoch seconds), in one statement; how many went."""
        with self._write_lock:
            cur = self._conn().execute("DELETE FROM documents WHERE collection=? AND updated<?", (collection, before))
            return cur.rowcount

    def list(self, collection: str, where: Where | None = None) -> list[dict]:
        sql, params = self._where_sql(where)
        rows = (
            self._conn()
            .execute(f"SELECT body FROM documents WHERE collection=?{sql} ORDER BY id", (collection, *params))
            .fetchall()
        )
        return [json.loads(r[0]) for r in rows]

    def count(self, collection: str) -> int:
        return int(
            self._conn().execute("SELECT COUNT(*) FROM documents WHERE collection=?", (collection,)).fetchone()[0]
        )

    def append(self, log: str, row: dict) -> None:
        with self._write_lock:
            self._conn().execute("INSERT INTO logs(log, body) VALUES (?,?)", (log, json.dumps(row)))

    def rows(self, log: str, where: Where | None = None) -> list[dict]:
        sql, params = self._where_sql(where)
        rows = self._conn().execute(f"SELECT body FROM logs WHERE log=?{sql} ORDER BY seq", (log, *params)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def export(self) -> tuple[list[tuple[str, str, dict, float]], list[tuple[str, dict]]]:
        """Every document (collection, id, body, updated) and log row (log,
        body), in id and sequence order: the nightly dump (`store_dump.py`)."""
        conn = self._conn()
        docs = [
            (c, i, json.loads(b), float(u))
            for c, i, b, u in conn.execute(
                "SELECT collection, id, body, updated FROM documents ORDER BY collection, id"
            )
        ]
        logs = [(lg, json.loads(b)) for lg, b in conn.execute("SELECT log, body FROM logs ORDER BY seq")]
        return docs, logs

    def load(
        self,
        documents: Iterable[tuple[str, str, dict, float]],
        logs: Iterable[tuple[str, dict]],
    ) -> None:
        """`PostgresStore.load` on sqlite: into an empty store only, all or nothing."""
        with self._write_lock:
            conn = self._conn()
            conn.execute("BEGIN")
            try:
                n = conn.execute("SELECT (SELECT COUNT(*) FROM documents) + (SELECT COUNT(*) FROM logs)").fetchone()[0]
                if n:
                    raise ValueError("the target store already has documents or log rows")
                conn.executemany(
                    "INSERT INTO documents(collection, id, body, updated) VALUES (?,?,?,?)",
                    [(c, i, json.dumps(b), u) for c, i, b, u in documents],
                )
                conn.executemany("INSERT INTO logs(log, body) VALUES (?,?)", [(lg, json.dumps(r)) for lg, r in logs])
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None


class PostgresStore:
    """Same shape on PostgreSQL: psycopg 3 in autocommit, a connection pool
    (`psycopg_pool`) shared by every thread. Schema is created on first use.

    **A dropped connection is retried once.** A managed database closes
    connections on its own schedule — Neon suspends after five idle minutes,
    any provider restarts for maintenance — and a pooled connection does not
    know until it is used. So every call runs on a pooled connection, and
    when it fails *because the connection broke* (`conn.broken`; a query
    error on a live connection is not retried), the pool checks its idle
    connections, replacing dead ones, and the call runs once more; a second
    failure is the caller's. Connections idle for four minutes are closed by
    the pool first, so the retry is the exception, not the path. One limit:
    a connection that breaks *after* an `append` reached the server but
    before its reply would append that row twice on the retry; every other
    call is idempotent."""

    _SCHEMA = """
    CREATE TABLE IF NOT EXISTS documents (
        collection TEXT NOT NULL,
        id TEXT NOT NULL,
        body JSONB NOT NULL,
        updated DOUBLE PRECISION NOT NULL,
        PRIMARY KEY (collection, id)
    );
    CREATE TABLE IF NOT EXISTS logs (
        seq BIGSERIAL PRIMARY KEY,
        log TEXT NOT NULL,
        body JSONB NOT NULL
    );
    CREATE INDEX IF NOT EXISTS logs_by_log ON logs(log, seq);
    CREATE INDEX IF NOT EXISTS documents_body ON documents USING GIN (body jsonb_path_ops);
    """

    POOL_MAX = 10  # the app's sync routes run on a thread pool; ten is plenty for one box
    IDLE_S = 240  # under Neon's five-minute suspend: the pool closes a connection before the database does

    def __init__(self, url: str):
        try:
            import psycopg
            from psycopg_pool import ConnectionPool
        except ImportError as exc:  # pragma: no cover - depends on the optional group
            raise RuntimeError(
                "FULLPOD_DB_URL is postgresql:// but psycopg is not installed (uv sync --extra postgres)"
            ) from exc
        self.url = url
        # The schema on a plain connection first: a wrong URL or a database
        # that is down fails here, with the driver's own message, rather than
        # as a pool timeout thirty seconds into the first request.
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(self._SCHEMA)
        self._pool = ConnectionPool(
            url,
            min_size=1,
            max_size=self.POOL_MAX,
            max_idle=self.IDLE_S,
            kwargs={"autocommit": True},
            name="fullpod-store",
            open=True,
        )
        # The pool's worker threads cannot be joined once the interpreter is
        # finalizing; closing it at exit keeps a clean shutdown quiet.
        atexit.register(self._pool.close)

    def _run(self, fn: Callable[[Any], T]) -> T:
        """`fn(cursor)` on a pooled connection, once more on a fresh one if
        the database dropped the first (the class docstring)."""
        import psycopg
        from psycopg_pool import PoolTimeout

        for attempt in (1, 2):
            conn = None
            try:
                with self._pool.connection() as conn, conn.cursor() as cur:
                    return fn(cur)
            except PoolTimeout:
                raise
            except psycopg.OperationalError:
                if attempt == 2 or conn is None or not (conn.broken or conn.closed):
                    raise
                self._pool.check()
        raise AssertionError("unreachable")

    @staticmethod
    def _where_sql(where: Where | None) -> tuple[str, list]:
        """Each clause as JSONB containment (`body @> '{"a": {"b": v}}'`),
        which the GIN index on `body` serves; "any of" is an OR of them.
        Containment does not reach from `{"a": v}` into an array at `a`, so
        each value is also asked as `{"a": [v]}` — the array holds it."""
        from psycopg.types.json import Jsonb

        sql, params = "", []
        for path, values in _clauses(where):
            alts = []
            for v in values:
                for leaf in (v, [v]):
                    doc: Any = leaf
                    for part in reversed(path):
                        doc = {part: doc}
                    alts.append("body @> %s")
                    params.append(Jsonb(doc))
            sql += f" AND ({' OR '.join(alts)})"
        return sql, params

    def get(self, collection: str, doc_id: str) -> dict | None:
        def q(cur):
            cur.execute("SELECT body FROM documents WHERE collection=%s AND id=%s", (collection, doc_id))
            return cur.fetchone()

        row = self._run(q)
        return row[0] if row else None

    def put(self, collection: str, doc_id: str, doc: dict) -> None:
        from psycopg.types.json import Jsonb

        self._run(
            lambda cur: cur.execute(
                "INSERT INTO documents(collection, id, body, updated) VALUES (%s,%s,%s,%s) "
                "ON CONFLICT (collection, id) DO UPDATE SET body=EXCLUDED.body, updated=EXCLUDED.updated",
                (collection, doc_id, Jsonb(doc), time.time()),
            )
        )

    def patch(self, collection: str, doc_id: str, fields: Mapping[str, Any], drop: Iterable[str] = ()) -> bool:
        """`SqliteStore.patch`: `body || fields`, which replaces top-level
        keys whole, then `- drop`."""
        from psycopg.types.json import Jsonb

        keys, gone = _patch_keys(fields, drop)

        def q(cur):
            cur.execute(
                "UPDATE documents SET body=(body || %s) - %s::text[], updated=%s WHERE collection=%s AND id=%s",
                (Jsonb({k: fields[k] for k in keys}), gone, time.time(), collection, doc_id),
            )
            return cur.rowcount > 0

        return self._run(q)

    def delete(self, collection: str, doc_id: str) -> bool:
        def q(cur):
            cur.execute("DELETE FROM documents WHERE collection=%s AND id=%s", (collection, doc_id))
            return cur.rowcount > 0

        return self._run(q)

    def delete_older(self, collection: str, before: float) -> int:
        """Delete every document in `collection` last written before `before`
        (epoch seconds), in one statement; how many went."""

        def q(cur):
            cur.execute("DELETE FROM documents WHERE collection=%s AND updated<%s", (collection, before))
            return cur.rowcount

        return self._run(q)

    def list(self, collection: str, where: Where | None = None) -> list[dict]:
        sql, params = self._where_sql(where)

        def q(cur):
            cur.execute(f"SELECT body FROM documents WHERE collection=%s{sql} ORDER BY id", (collection, *params))
            return [r[0] for r in cur.fetchall()]

        return self._run(q)

    def count(self, collection: str) -> int:
        def q(cur):
            cur.execute("SELECT COUNT(*) FROM documents WHERE collection=%s", (collection,))
            return int(cur.fetchone()[0])

        return self._run(q)

    def append(self, log: str, row: dict) -> None:
        from psycopg.types.json import Jsonb

        self._run(lambda cur: cur.execute("INSERT INTO logs(log, body) VALUES (%s,%s)", (log, Jsonb(row))))

    def rows(self, log: str, where: Where | None = None) -> list[dict]:
        sql, params = self._where_sql(where)

        def q(cur):
            cur.execute(f"SELECT body FROM logs WHERE log=%s{sql} ORDER BY seq", (log, *params))
            return [r[0] for r in cur.fetchall()]

        return self._run(q)

    def export(self) -> tuple[list[tuple[str, str, dict, float]], list[tuple[str, dict]]]:
        """Every document (collection, id, body, updated) and log row (log,
        body), in id and sequence order: the nightly dump (`store_dump.py`)."""

        def q(cur):
            cur.execute("SELECT collection, id, body, updated FROM documents ORDER BY collection, id")
            docs = [(c, i, b, float(u)) for c, i, b, u in cur.fetchall()]
            cur.execute("SELECT log, body FROM logs ORDER BY seq")
            return docs, [(lg, b) for lg, b in cur.fetchall()]

        return self._run(q)

    def load(
        self,
        documents: Iterable[tuple[str, str, dict, float]],
        logs: Iterable[tuple[str, dict]],
    ) -> None:
        """Bulk-load (collection, id, body, updated) documents and (log, row)
        log rows in one transaction, into an empty database only — what
        `dbtool copy` and `dbtool restore` do. Either all of it lands or
        none of it does."""
        from psycopg.types.json import Jsonb

        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("SELECT (SELECT COUNT(*) FROM documents) + (SELECT COUNT(*) FROM logs)")
            if cur.fetchone()[0]:
                raise ValueError("the target database already has documents or log rows")
            cur.executemany(
                "INSERT INTO documents(collection, id, body, updated) VALUES (%s,%s,%s,%s)",
                [(c, i, Jsonb(b), u) for c, i, b, u in documents],
            )
            cur.executemany("INSERT INTO logs(log, body) VALUES (%s,%s)", [(lg, Jsonb(r)) for lg, r in logs])

    def close(self) -> None:
        self._pool.close()


def default_db_url() -> str:
    return os.environ.get("FULLPOD_DB_URL") or f"sqlite:///{home() / 'fullpod.sqlite3'}"


def open_store(url: str | None = None) -> DocumentStore:
    url = url or default_db_url()
    if url.startswith("sqlite:///"):
        return SqliteStore(Path(url[len("sqlite:///") :]))
    if url.startswith(("postgresql://", "postgres://")):
        return PostgresStore(url)
    raise ValueError(f"unsupported FULLPOD_DB_URL: {url}")


_STORES: dict[str, DocumentStore] = {}
_STORES_LOCK = threading.Lock()


def default_store() -> DocumentStore:
    """Process-wide store for the configured URL (stores that get no explicit
    backend share it, so the app, generators and the ledger see one database)."""
    url = default_db_url()
    with _STORES_LOCK:
        store = _STORES.get(url)
        if store is None:
            store = _STORES[url] = open_store(url)
        return store
