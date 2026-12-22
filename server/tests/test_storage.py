"""Conformance tests for every DocumentStore backend. Postgres runs when
FULLPOD_TEST_PG_URL points at a database — CI's server job always sets it
(a service container); locally, a podman postgres."""

import io
import os
import threading

import pytest

from fullpod_server import dbtool
from fullpod_server.storage import PostgresStore, SqliteStore, default_store, open_store

PG_URL = os.environ.get("FULLPOD_TEST_PG_URL")
needs_pg = pytest.mark.skipif(not PG_URL, reason="FULLPOD_TEST_PG_URL is not set")


def _empty_pg() -> PostgresStore:
    import psycopg

    pg = PostgresStore(PG_URL)
    with psycopg.connect(PG_URL, autocommit=True) as conn:
        conn.execute("DELETE FROM documents; DELETE FROM logs;")
    return pg


def _backends(tmp_path):
    yield "sqlite", SqliteStore(tmp_path / "t.sqlite3")
    if PG_URL:
        yield "postgres", _empty_pg()


def test_documents_and_logs_conformance(tmp_path):
    for name, s in _backends(tmp_path):
        assert s.get("decks", "a") is None and s.count("decks") == 0, name
        s.put("decks", "b", {"deck_id": "b", "n": 2})
        s.put("decks", "a", {"deck_id": "a", "n": 1})
        s.put("decks", "a", {"deck_id": "a", "n": 11})  # upsert
        assert s.get("decks", "a") == {"deck_id": "a", "n": 11}, name
        assert [d["deck_id"] for d in s.list("decks")] == ["a", "b"], name  # id order
        assert s.count("decks") == 2 and s.list("other") == [], name
        assert s.delete("decks", "b") and not s.delete("decks", "b"), name
        for i in range(3):
            s.append("usage", {"i": i, "nested": {"x": [1, 2]}})
        assert [r["i"] for r in s.rows("usage")] == [0, 1, 2] and s.rows("none") == [], name
        assert s.rows("usage")[2]["nested"] == {"x": [1, 2]}, name
        s.close()


def test_patch_writes_only_the_named_fields_conformance(tmp_path):
    """`patch` (#134): set or remove top-level fields of one existing
    document, whole values replaced, every other field as the database has
    it — never a field from the caller's older read."""
    for name, s in _backends(tmp_path):
        s.put("users", "u1", {"user_id": "u1", "credits": 4.5, "mats": {"a": 1, "b": 2}, "password": "x"})
        s.put("users", "u2", {"user_id": "u2", "credits": 1.0})
        assert s.patch("users", "u1", {"name": 'it\'s "quoted"', "mats": {"c": [1, True, None]}, "n": 3}), name
        assert s.get("users", "u1") == {
            "user_id": "u1",
            "credits": 4.5,
            "mats": {"c": [1, True, None]},  # replaced whole, not merged
            "password": "x",
            "name": 'it\'s "quoted"',
            "n": 3,
        }, name
        assert s.patch("users", "u1", {}, ("password", "absent")), name
        assert "password" not in s.get("users", "u1") and s.get("users", "u1")["credits"] == 4.5, name
        assert s.patch("users", "u1", {"credits": 4.25, "ok": False}, ("n",)), name
        assert s.get("users", "u1")["credits"] == 4.25 and s.get("users", "u1")["ok"] is False, name
        assert "n" not in s.get("users", "u1"), name
        assert s.get("users", "u2") == {"user_id": "u2", "credits": 1.0}, name  # no other document
        assert not s.patch("users", "nobody", {"credits": 1.0}) and s.get("users", "nobody") is None, name
        for bad in ("a.b", "a b", '"', ""):
            with pytest.raises(ValueError):
                s.patch("users", "u1", {bad: 1})
            with pytest.raises(ValueError):
                s.patch("users", "u1", {}, (bad,))
        s.close()


def test_filtered_reads_conformance(tmp_path):
    """`where`: equality, a dotted path into a nested object, "any of", AND
    across keys, numbers and bools — the same answer on every backend."""
    for name, s in _backends(tmp_path):
        s.put("t", "1", {"code": "AB", "status": "open", "size": 4, "p": {"id": "x"}, "on": True})
        s.put("t", "2", {"code": "CD", "status": "playing", "size": 2, "p": {"id": "y"}, "on": False})
        s.put("t", "3", {"code": "AB", "status": "done", "size": 4, "on": True})
        s.put("u", "1", {"code": "AB", "status": "open"})  # another collection never leaks in
        assert [d["status"] for d in s.list("t", where={"code": "AB"})] == ["open", "done"], name
        assert [d["status"] for d in s.list("t", where={"status": ("open", "playing")})] == ["open", "playing"], name
        assert [d["status"] for d in s.list("t", where={"code": "AB", "status": ["done"]})] == ["done"], name
        assert [d["code"] for d in s.list("t", where={"p.id": "y"})] == ["CD"], name
        assert [d["status"] for d in s.list("t", where={"size": 4, "on": True})] == ["open", "done"], name
        assert [d["status"] for d in s.list("t", where={"on": False})] == ["playing"], name
        assert s.list("t", where={"code": "ZZ"}) == [] and s.list("t", where={"nope.deeper": "x"}) == [], name
        assert len(s.list("t", where={})) == 3, name
        # an array field matches when it holds the value (membership: the
        # games index's "a person's games"); an object field never does
        s.put("g", "1", {"people": ["ann", "7bob"], "seat": {"You": "ann"}, "n": [1, 2]})
        s.put("g", "2", {"people": ["7bob"], "seat": {"You": "7bob"}, "n": [3]})
        s.put("g", "3", {"people": "ann", "n": 2})  # a scalar still compares as itself
        assert [d["n"] for d in s.list("g", where={"people": "ann"})] == [[1, 2], 2], name
        assert len(s.list("g", where={"people": "7bob"})) == 2, name
        assert len(s.list("g", where={"people": ("ann", "7bob")})) == 3, name
        assert [d["people"] for d in s.list("g", where={"n": 2})] == [["ann", "7bob"], "ann"], name
        assert s.list("g", where={"seat": "ann"}) == [] and s.list("g", where={"people": "cy"}) == [], name
        for i, user in enumerate(["a", "b", "a"]):
            s.append("credits", {"user_id": user, "i": i})
        assert [r["i"] for r in s.rows("credits", where={"user_id": "a"})] == [0, 2], name
        for bad in ({"status": None}, {"status": ()}, {"bad key": "x"}, {"status": {"x": 1}}):
            with pytest.raises(ValueError):
                s.list("t", where=bad)
        s.close()


def test_sqlite_is_thread_safe(tmp_path):
    s = SqliteStore(tmp_path / "t.sqlite3")

    def work(k):
        for i in range(50):
            s.put("c", f"{k}-{i}", {"k": k, "i": i})
            s.append("l", {"k": k, "i": i})

    threads = [threading.Thread(target=work, args=(k,)) for k in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert s.count("c") == 300 and len(s.rows("l")) == 300


@needs_pg
def test_postgres_pool_is_shared_across_threads():
    s = _empty_pg()

    def work(k):
        for i in range(30):
            s.put("c", f"{k}-{i}", {"k": k, "i": i})
            s.append("l", {"k": k, "i": i})

    threads = [threading.Thread(target=work, args=(k,)) for k in range(12)]  # more threads than the pool
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert s.count("c") == 360 and len(s.rows("l")) == 360
    s.close()


def _kill_store_connections():
    """What a managed database does on suspend or restart: every other
    backend on this database terminated."""
    import psycopg

    with psycopg.connect(PG_URL, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid <> pg_backend_pid()"
        )


@needs_pg
def test_postgres_retries_once_on_a_dropped_connection():
    s = _empty_pg()
    s.put("c", "a", {"n": 1})
    _kill_store_connections()
    assert s.get("c", "a") == {"n": 1}  # the pooled connection was dead; the retry ran on a new one
    _kill_store_connections()
    s.put("c", "b", {"n": 2})
    _kill_store_connections()
    s.append("l", {"n": 3})
    assert [d["n"] for d in s.list("c")] == [1, 2] and s.rows("l") == [{"n": 3}]
    s.close()


@needs_pg
def test_postgres_does_not_retry_a_query_error_or_twice(monkeypatch):
    import psycopg

    s = _empty_pg()
    calls = []

    def broken(cur):  # a query error on a live connection is the caller's, at once
        calls.append(1)
        cur.execute("SELECT * FROM no_such_table")

    with pytest.raises(psycopg.errors.UndefinedTable):
        s._run(broken)
    assert len(calls) == 1

    def always_dropped(cur):  # the connection breaks on both attempts: the second failure propagates
        calls.append(1)
        cur.connection.pgconn.finish()  # what a server-side close looks like from here
        cur.execute("SELECT 1")

    calls.clear()
    with pytest.raises(psycopg.OperationalError):
        s._run(always_dropped)
    assert len(calls) == 2
    assert s.get("c", "x") is None  # and the pool is still usable afterwards
    s.close()


@needs_pg
def test_dbtool_copy_round_trip(tmp_path):
    src = SqliteStore(tmp_path / "home" / "fullpod.sqlite3")
    src.put("users", "owner", {"user_id": "owner", "email": "o@x", "patreon": {"id": "7"}, "name": "Ö ünïcode"})
    src.put("users", "u2", {"user_id": "u2", "email": "b@x", "created": 1.5})
    src.put("tables", "t1", {"table_id": "t1", "code": "AB", "seats": [{"person": "u2"}], "status": "open"})
    for i in range(5):
        src.append("usage", {"i": i, "usd": 0.001 * i, "user": "u2"})
    src.append("credits", {"user_id": "owner", "delta_usd": 1.0})
    stamp = src._conn().execute("SELECT updated FROM documents WHERE id='u2'").fetchone()[0]
    src.close()
    _empty_pg().close()

    out = io.StringIO()
    assert dbtool.copy(tmp_path / "home", PG_URL, out=out) == 0, out.getvalue()
    text = out.getvalue()
    assert "copied 3 documents in 2 collections and 6 log rows in 2 logs; the target reads back" in text
    assert "collection  users" in text and "log         usage" in text

    src, pg = SqliteStore(tmp_path / "home" / "fullpod.sqlite3"), PostgresStore(PG_URL)
    for c in ("users", "tables"):
        assert pg.list(c) == src.list(c)
    for lg in ("usage", "credits"):
        assert pg.rows(lg) == src.rows(lg)
    assert pg.list("users", where={"patreon.id": "7"})[0]["name"] == "Ö ünïcode"
    import psycopg

    with psycopg.connect(PG_URL) as conn:
        assert conn.execute("SELECT updated FROM documents WHERE id='u2'").fetchone()[0] == stamp
    pg.close()

    # A second copy into the now non-empty database is refused and changes nothing.
    out = io.StringIO()
    assert dbtool.copy(tmp_path / "home", PG_URL, out=out) == 1
    assert "refused" in out.getvalue()
    pg = PostgresStore(PG_URL)
    assert len(pg.rows("usage")) == 5
    pg.close()


def test_dbtool_refuses_bad_inputs(tmp_path):
    out = io.StringIO()
    assert dbtool.copy(tmp_path / "nowhere", "postgresql://x/y", out=out) == 2
    SqliteStore(tmp_path / "fullpod.sqlite3").close()
    assert dbtool.copy(tmp_path, "sqlite:///elsewhere", out=out) == 2
    assert dbtool.redact("postgresql://u:secret@h:5432/db") == "postgresql://u:***@h:5432/db"
    assert dbtool.redact("postgresql://h/db") == "postgresql://h/db"


def test_dbtool_latency_on_sqlite(tmp_path):
    url = f"sqlite:///{tmp_path / 'fullpod.sqlite3'}"
    s = open_store(url)
    s.put("users", "owner", {"user_id": "owner", "email": "o@x", "last_seen": 0})
    s.close()
    out = io.StringIO()
    assert dbtool.latency(url, n=5, out=out) == 0
    lines = [ln.split()[0] for ln in out.getvalue().splitlines()]
    assert lines == ["store", "user", "open", "first", "p50", "p95", "max", "n"]
    assert dbtool.latency(url, user_id="nobody", n=1, out=io.StringIO()) == 2
    assert dbtool.main(["latency", "--url", url, "--n", "2"]) == 0


def test_open_store_urls(tmp_path, monkeypatch):
    assert isinstance(open_store(f"sqlite:///{tmp_path / 'x.sqlite3'}"), SqliteStore)
    with pytest.raises(ValueError):
        open_store("mysql://nope")
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("FULLPOD_DB_URL", raising=False)
    s = default_store()
    assert s is default_store() and (tmp_path / "home" / "fullpod.sqlite3").exists()
