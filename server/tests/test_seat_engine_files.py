"""What the engine needs on disk comes from the image on every boot, not
from whatever an earlier boot left on the volume (#81, docs/engine.md
"The engine's files"): the card DB, the classpath file, and the log's
WARN+ lines on stdout."""

from __future__ import annotations

import asyncio
import logging

import pytest

from fullpod_server import seat_engine
from fullpod_server.seat_engine import FORWARD_PER_MIN, LOG4J_CONFIG, LOG_PREFIX, SeatEngine, seed_card_db


def _db(path, **files):
    path.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (path / name).write_text(text)


def test_the_card_db_is_replaced_by_the_images_on_every_boot(tmp_path):
    seed, cwd = tmp_path / "image" / "db", tmp_path / "seat"
    _db(seed, **{"cards.h2.mv.db": "pin B"})
    # What an earlier engine left: its DB, and a file the image's doesn't have.
    _db(cwd / "db", **{"cards.h2.mv.db": "pin A", "cards.h2.trace.db": "old trace"})
    copied = seed_card_db(seed, cwd)
    assert copied is not None and copied["seconds"] >= 0
    assert sorted(p.name for p in (cwd / "db").iterdir()) == ["cards.h2.mv.db"]
    assert (cwd / "db" / "cards.h2.mv.db").read_text() == "pin B"
    assert sorted(p.name for p in cwd.iterdir()) == ["db"]  # no db.new / db.old left
    # And again on the next boot, after the engine wrote into its copy.
    (cwd / "db" / "cards.h2.mv.db").write_text("written by the JVM")
    seed_card_db(seed, cwd)
    assert (cwd / "db" / "cards.h2.mv.db").read_text() == "pin B"


def test_an_interrupted_copy_is_cleared_and_a_missing_db_is_copied(tmp_path):
    seed, cwd = tmp_path / "image" / "db", tmp_path / "seat"
    _db(seed, **{"cards.h2.mv.db": "pin B"})
    _db(cwd / "db.new", **{"cards.h2.mv.db": "half"})  # a boot died mid-copy
    _db(cwd / "db.old", **{"cards.h2.mv.db": "pin A"})  # ...or mid-swap
    seed_card_db(seed, cwd)
    assert (cwd / "db" / "cards.h2.mv.db").read_text() == "pin B"
    assert sorted(p.name for p in cwd.iterdir()) == ["db"]


def test_with_no_image_db_the_homes_own_db_stays(tmp_path):
    cwd = tmp_path / "seat"
    _db(cwd / "db", **{"cards.h2.mv.db": "built here"})
    assert seed_card_db(tmp_path / "no-such" / "db", cwd) is None
    assert (cwd / "db" / "cards.h2.mv.db").read_text() == "built here"


async def test_boot_copies_the_db_before_the_jvm_starts(tmp_path, monkeypatch):
    root = tmp_path / "mage"
    _db(root / seat_engine.SEAT_MODULE / "db", **{"cards.h2.mv.db": "pin B"})
    home = tmp_path / "engine"
    _db(home / "seat" / "db", **{"cards.h2.mv.db": "pin A"})
    monkeypatch.setattr(seat_engine, "SEAT_ROOT", root)
    monkeypatch.setattr(seat_engine, "seat_classpath", lambda: "cp")
    seen = {}

    async def spawn(*cmd, cwd, **kw):
        seen["db"] = (tmp_path / "engine" / "seat" / "db" / "cards.h2.mv.db").read_text()
        seen["log4j"] = (tmp_path / "engine" / "seat" / "log4j.properties").read_text()
        raise RuntimeError("no JVM in this test")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    engine = SeatEngine(home)
    with pytest.raises(RuntimeError, match="no JVM"):
        await engine.start()
    assert seen == {"db": "pin B", "log4j": LOG4J_CONFIG}


def test_the_shipped_classpath_rewrites_the_cached_one(tmp_path, monkeypatch):
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    root = tmp_path / "mage"
    (root / ".git").mkdir(parents=True)
    (root / ".git" / "HEAD").write_text("abcdef1234567890\n")
    shipped = root / seat_engine.SEAT_MODULE / "target" / "classpath.txt"
    shipped.parent.mkdir(parents=True)
    shipped.write_text("/opt/m2/new.jar")
    cache = tmp_path / "home" / "classpath" / "seat-abcdef123456.deps.txt"
    cache.parent.mkdir(parents=True)
    cache.write_text("/opt/m2/stale.jar")

    def no_maven(*a, **kw):
        raise AssertionError("Maven runs only where nothing was shipped or cached")

    monkeypatch.setattr(seat_engine.subprocess, "run", no_maven)
    assert seat_engine.seat_classpath(root).endswith(":/opt/m2/new.jar")
    assert cache.read_text() == "/opt/m2/new.jar"
    assert [p.name for p in cache.parent.iterdir()] == [cache.name]  # no temp file left
    # A checkout with no shipped file keeps the one it resolved before.
    shipped.unlink()
    cache.write_text("/m2/resolved.jar")
    assert seat_engine.seat_classpath(root).endswith(":/m2/resolved.jar")


def test_log4j_writes_warn_and_above_to_stdout_behind_the_prefix():
    assert "log4j.appender.warn.Target=System.out" in LOG4J_CONFIG
    assert "log4j.appender.warn.Threshold=WARN" in LOG4J_CONFIG
    assert f"ConversionPattern={LOG_PREFIX.decode()}" in LOG4J_CONFIG
    assert "%throwable{0}" in LOG4J_CONFIG  # the stack trace stays in the file


def _engine_with_log(tmp_path) -> SeatEngine:
    engine = SeatEngine(tmp_path)
    engine._log = (tmp_path / "seat-host.log").open("ab")
    return engine


def test_prefixed_lines_go_to_the_apps_log_and_the_rest_to_the_file(tmp_path, caplog):
    engine = _engine_with_log(tmp_path)
    caplog.set_level(logging.INFO, logger="fullpod_server.seat_engine")
    engine._stdout_line(b"SEATHOST_PORT=4242\n")
    engine._stdout_line(LOG_PREFIX + b"WARN  [AI] ComputerPlayer6 AI player thinks too long\n")
    engine._log.close()
    assert (tmp_path / "seat-host.log").read_bytes() == b"SEATHOST_PORT=4242\n"
    [rec] = [r for r in caplog.records if r.getMessage() == "engine.log"]
    # INFO, so the app's own WARN+ count (health page, errors_10m) stays the app's.
    assert rec.levelno == logging.INFO
    assert rec.fullpod_fields == {"engine_level": "WARN", "line": "[AI] ComputerPlayer6 AI player thinks too long"}


def test_forwarding_is_bounded_per_minute(tmp_path, caplog):
    engine = _engine_with_log(tmp_path)
    caplog.set_level(logging.INFO, logger="fullpod_server.seat_engine")
    for i in range(FORWARD_PER_MIN + 5):
        engine._forward(f"WARN [AI] think {i}", now=1000.0 + i / 100)
    events = [r.getMessage() for r in caplog.records]
    assert events.count("engine.log") == FORWARD_PER_MIN and "engine.log_suppressed" not in events
    engine._forward("ERROR [game] next minute", now=1061.0)
    [said] = [r for r in caplog.records if r.getMessage() == "engine.log_suppressed"]
    assert said.fullpod_fields["lines"] == 5
    assert caplog.records[-1].fullpod_fields["line"] == "[game] next minute"
    engine._log.close()
