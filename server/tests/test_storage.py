"""Conformance tests for every DocumentStore backend. Postgres runs only when
FULLPOD_TEST_PG_URL points at a database (e.g. a podman postgres)."""

import os
import threading

import pytest

from fullpod_server.storage import PostgresStore, SqliteStore, default_store, open_store


def _backends(tmp_path):
    yield "sqlite", SqliteStore(tmp_path / "t.sqlite3")
    if os.environ.get("FULLPOD_TEST_PG_URL"):
        pg = PostgresStore(os.environ["FULLPOD_TEST_PG_URL"])
        with pg._conn().cursor() as cur:
            cur.execute("DELETE FROM documents; DELETE FROM logs;")
        yield "postgres", pg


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


def test_open_store_urls(tmp_path, monkeypatch):
    assert isinstance(open_store(f"sqlite:///{tmp_path / 'x.sqlite3'}"), SqliteStore)
    with pytest.raises(ValueError):
        open_store("mysql://nope")
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("FULLPOD_DB_URL", raising=False)
    s = default_store()
    assert s is default_store() and (tmp_path / "home" / "fullpod.sqlite3").exists()
