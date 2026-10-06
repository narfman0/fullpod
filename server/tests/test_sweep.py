"""The startup orphan sweep kills only this server's own engine JVMs: those
working under its FULLPOD_HOME (docs/multi-agent.md)."""

import os
from pathlib import Path

from fullpod_server.sweep import find_orphans, sweep_leftovers, sweep_secret

ENGINE = "java -cp x mage.player.seat.SeatHost --port 0"


def _proc(root: Path, pid: int, cmd: str, ppid: int, cwd: Path) -> None:
    d = root / str(pid)
    d.mkdir()
    (d / "cmdline").write_bytes(cmd.replace(" ", "\0").encode() + b"\0")
    (d / "stat").write_text(f"{pid} (java) S {ppid} 1 1 0 -1")
    cwd.mkdir(parents=True, exist_ok=True)
    os.symlink(cwd, d / "cwd")


def test_only_engines_under_our_home_are_orphans(tmp_path):
    proc = tmp_path / "proc"
    proc.mkdir()
    mine = tmp_path / "home-a"
    theirs = tmp_path / "home-b"
    _proc(proc, 100, ENGINE, 1, mine / "engine" / "seat")  # ours, re-parented after a crash
    _proc(proc, 101, ENGINE, 1, theirs / "engine" / "seat")  # another server's
    _proc(proc, 102, ENGINE, 42, mine / "engine" / "seat")  # ours, alive (our child)
    _proc(proc, 103, "python -m something", 1, mine)  # not an engine
    assert [pid for pid, _ in find_orphans(proc, me=42, own_home=mine)] == [100]
    assert [pid for pid, _ in find_orphans(proc, me=42, own_home=theirs)] == [101]
    # Without a home the sweep is the old box-wide one.
    assert sorted(pid for pid, _ in find_orphans(proc, me=42)) == [100, 101]


def test_a_process_whose_cwd_cannot_be_read_is_left_alone(tmp_path):
    proc = tmp_path / "proc"
    proc.mkdir()
    mine = tmp_path / "home"
    _proc(proc, 100, ENGINE, 1, mine / "engine" / "seat")
    os.remove(proc / "100" / "cwd")
    assert find_orphans(proc, me=42, own_home=mine) == []


def test_the_five_jvm_engines_leftovers_go_and_the_live_engines_files_stay(tmp_path):
    engine = tmp_path / "engine"
    (engine / "warm" / "cache").mkdir(parents=True)
    (engine / "warm" / "cache" / "x.bin").write_bytes(b"x")
    for name in ("xmage-server.log", "xvfb.log", "server_config.xml"):
        (engine / name).write_text("old")
    keep = [engine / "seat-host.log", engine / "seat" / "db" / "cards.h2.db", tmp_path / "classpath" / "a.jar"]
    for path in keep:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("live")

    assert sorted(sweep_leftovers(tmp_path)) == ["server_config.xml", "warm", "xmage-server.log", "xvfb.log"]
    assert sorted(p.name for p in engine.iterdir()) == ["seat", "seat-host.log"]
    assert all(path.read_text() == "live" for path in keep)
    # Once gone, every later boot finds nothing to do — and a home with no
    # engine directory at all is no error either.
    assert sweep_leftovers(tmp_path) == []
    assert sweep_leftovers(tmp_path / "fresh") == []


def test_the_generated_secret_goes_only_once_the_variable_is_the_key(tmp_path, monkeypatch):
    key = tmp_path / "secret"
    key.write_text("generated")
    # Unset: the file is the key, and stays.
    monkeypatch.delenv("FULLPOD_SECRET", raising=False)
    assert sweep_secret(tmp_path) is False and key.read_text() == "generated"
    monkeypatch.setenv("FULLPOD_SECRET", "")  # empty is unset (auth.secret reads it so)
    assert sweep_secret(tmp_path) is False and key.exists()
    # Set: nothing reads the file any more.
    monkeypatch.setenv("FULLPOD_SECRET", "from-the-provider")
    assert sweep_secret(tmp_path) is True and not key.exists()
    assert sweep_secret(tmp_path) is False  # quiet once gone
