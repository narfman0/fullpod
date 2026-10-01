"""`client.py engine-log` — the box's JVM log as a CLI instead of an `fly ssh
sftp` recipe (docs/app-health.md "Reading the engine log"): the bounded
tail, the owner-only route, the fixed output. Against a real uvicorn like
test_client_reports.py."""

from __future__ import annotations

import httpx
from test_client import server  # noqa: F401 — the uvicorn fixture

from fullpod_server import client as c
from fullpod_server import seat_engine


def test_tail_log_is_bounded(tmp_path, monkeypatch):
    log = tmp_path / "seat-host.log"
    assert seat_engine.tail_log(log) == {
        "path": str(log),
        "exists": False,
        "size": 0,
        "mtime": None,
        "lines": [],
        "cut": False,
    }
    log.write_text("".join(f"line {i}\n" for i in range(10)))
    out = seat_engine.tail_log(log, 3)
    assert out["exists"] and out["lines"] == ["line 7", "line 8", "line 9"] and out["cut"]
    out = seat_engine.tail_log(log, 50)
    assert len(out["lines"]) == 10 and not out["cut"] and out["size"] == log.stat().st_size
    assert seat_engine.tail_log(log, 0)["lines"] == ["line 9"]  # at least one
    # Never more than TAIL_MAX_LINES, and never from before the last
    # TAIL_MAX_BYTES — whose first, partial line is dropped.
    monkeypatch.setattr(seat_engine, "TAIL_MAX_BYTES", 20)
    monkeypatch.setattr(seat_engine, "TAIL_MAX_LINES", 5)
    out = seat_engine.tail_log(log, 1000)
    assert out["lines"] == ["line 8", "line 9"] and out["cut"]  # "ine 7" was cut mid-line


def test_engine_log_cli(server, capsys, tmp_path, monkeypatch):  # noqa: F811
    log = tmp_path / "engine" / "seat-host.log"
    monkeypatch.setattr(seat_engine, "engine_log_path", lambda: log)
    cookie = c.local_owner_cookie()

    rc = c.main(["--base", server, "--cookie", cookie, "engine-log"])
    host = c.host_of(server)
    assert rc == 1 and capsys.readouterr().out == f"# {host}: no engine log at {log}\n"

    log.parent.mkdir()
    log.write_text("boot\nWARN AI player thinks too long\nINFO seat stall\n")
    rc = c.main(["--base", server, "--cookie", cookie, "engine-log", "--lines", "2"])
    head, *lines = capsys.readouterr().out.splitlines()
    assert rc == 0 and lines == ["WARN AI player thinks too long", "INFO seat stall"]
    assert head.startswith(f"# {host}: {log}, {log.stat().st_size} bytes, modified ")
    assert head.endswith("; last 2 line(s) (more above)")

    # The owner's alone.
    assert httpx.get(f"{server}/api/admin/engine-log").status_code in (401, 403)
