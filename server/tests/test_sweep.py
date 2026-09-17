"""The startup orphan sweep kills only this server's own engine JVMs: those
working under its FULLPOD_HOME (docs/multi-agent.md)."""

import os
from pathlib import Path

from fullpod_server.sweep import find_orphans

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
