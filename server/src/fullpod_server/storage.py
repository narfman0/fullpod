"""Storage interface: small JSON documents in named collections + append-only
logs. Two backends behind one `DocumentStore` protocol:

- `SqliteStore`   — the default, one file `$FULLPOD_HOME/fullpod.sqlite3`.
- `PostgresStore` — `FULLPOD_DB_URL=postgresql://…` (needs the `postgres`
                    dependency group: `uv sync --extra postgres`).

Every product store (decks, AI decks, gameplans, printings cache, usage
ledger, later users/tables) is written against the protocol, so switching a
deployment from files-on-a-volume to a managed database is a URL change.
Per-game event streams and engine logs are *not* documents; they stay files
under `$FULLPOD_HOME/games/<id>/` (append-heavy, MBs).
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Protocol

from fullpod_server.paths import home


class DocumentStore(Protocol):
    def get(self, collection: str, doc_id: str) -> dict | None: ...
    def put(self, collection: str, doc_id: str, doc: dict) -> None: ...
    def delete(self, collection: str, doc_id: str) -> bool: ...
    def list(self, collection: str) -> list[dict]: ...
    def count(self, collection: str) -> int: ...
    def append(self, log: str, row: dict) -> None: ...
    def rows(self, log: str) -> list[dict]: ...
    def close(self) -> None: ...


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

    def delete(self, collection: str, doc_id: str) -> bool:
        with self._write_lock:
            cur = self._conn().execute("DELETE FROM documents WHERE collection=? AND id=?", (collection, doc_id))
            return cur.rowcount > 0

    def list(self, collection: str) -> list[dict]:
        rows = (
            self._conn().execute("SELECT body FROM documents WHERE collection=? ORDER BY id", (collection,)).fetchall()
        )
        return [json.loads(r[0]) for r in rows]

    def count(self, collection: str) -> int:
        return int(
            self._conn().execute("SELECT COUNT(*) FROM documents WHERE collection=?", (collection,)).fetchone()[0]
        )

    def append(self, log: str, row: dict) -> None:
        with self._write_lock:
            self._conn().execute("INSERT INTO logs(log, body) VALUES (?,?)", (log, json.dumps(row)))

    def rows(self, log: str) -> list[dict]:
        rows = self._conn().execute("SELECT body FROM logs WHERE log=? ORDER BY seq", (log,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None


class PostgresStore:
    """Same shape on PostgreSQL (psycopg 3, autocommit, one connection per
    thread). Schema is created on first use."""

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
    """

    def __init__(self, url: str):
        try:
            import psycopg  # noqa: F401
        except ImportError as exc:  # pragma: no cover - depends on the optional group
            raise RuntimeError(
                "FULLPOD_DB_URL is postgresql:// but psycopg is not installed (uv sync --extra postgres)"
            ) from exc
        self.url = url
        self._local = threading.local()
        with self._conn().cursor() as cur:
            cur.execute(self._SCHEMA)

    def _conn(self):
        import psycopg

        conn = getattr(self._local, "conn", None)
        if conn is None or conn.closed:
            conn = psycopg.connect(self.url, autocommit=True)
            self._local.conn = conn
        return conn

    def get(self, collection: str, doc_id: str) -> dict | None:
        with self._conn().cursor() as cur:
            cur.execute("SELECT body FROM documents WHERE collection=%s AND id=%s", (collection, doc_id))
            row = cur.fetchone()
        return row[0] if row else None

    def put(self, collection: str, doc_id: str, doc: dict) -> None:
        from psycopg.types.json import Jsonb

        with self._conn().cursor() as cur:
            cur.execute(
                "INSERT INTO documents(collection, id, body, updated) VALUES (%s,%s,%s,%s) "
                "ON CONFLICT (collection, id) DO UPDATE SET body=EXCLUDED.body, updated=EXCLUDED.updated",
                (collection, doc_id, Jsonb(doc), time.time()),
            )

    def delete(self, collection: str, doc_id: str) -> bool:
        with self._conn().cursor() as cur:
            cur.execute("DELETE FROM documents WHERE collection=%s AND id=%s", (collection, doc_id))
            return cur.rowcount > 0

    def list(self, collection: str) -> list[dict]:
        with self._conn().cursor() as cur:
            cur.execute("SELECT body FROM documents WHERE collection=%s ORDER BY id", (collection,))
            return [r[0] for r in cur.fetchall()]

    def count(self, collection: str) -> int:
        with self._conn().cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM documents WHERE collection=%s", (collection,))
            return int(cur.fetchone()[0])

    def append(self, log: str, row: dict) -> None:
        from psycopg.types.json import Jsonb

        with self._conn().cursor() as cur:
            cur.execute("INSERT INTO logs(log, body) VALUES (%s,%s)", (log, Jsonb(row)))

    def rows(self, log: str) -> list[dict]:
        with self._conn().cursor() as cur:
            cur.execute("SELECT body FROM logs WHERE log=%s ORDER BY seq", (log,))
            return [r[0] for r in cur.fetchall()]

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None and not conn.closed:
            conn.close()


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
