"""Startup sweep of engine processes orphaned by a previous server (a crash,
a `kill -9`, an IDE restart). They keep ports and a GB of RAM each. Our
children run in their own sessions, so after the parent dies they are
re-parented and still match by command line.

Only this server's own orphans: the engine JVM runs with
`$FULLPOD_HOME/engine/seat` as its working directory, so a process whose
cwd is not under this server's home belongs to another server on the box
(a worktree's, the owner's) and is left alone (docs/multi-agent.md)."""

from __future__ import annotations

import contextlib
import logging
import os
import signal
from pathlib import Path

from fullpod_server.paths import home

logger = logging.getLogger(__name__)

MARKERS = ("mage.player.seat.SeatHost",)


def _under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def find_orphans(
    proc_root: Path = Path("/proc"), me: int | None = None, own_home: Path | None = None
) -> list[tuple[int, str]]:
    """Engine processes that are not this server's live children — and, when
    `own_home` is given, only those working under it."""
    me = os.getpid() if me is None else me
    out: list[tuple[int, str]] = []
    for entry in proc_root.iterdir():
        if not entry.name.isdigit() or int(entry.name) == me:
            continue
        try:
            cmd = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue
        if not any(m in cmd for m in MARKERS):
            continue
        try:
            ppid = int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            ppid = 0
        if ppid == me:
            continue  # ours, alive
        if own_home is not None:
            try:
                cwd = Path(os.readlink(entry / "cwd"))
            except OSError:
                continue  # gone, or not ours to look at
            if not _under(cwd, own_home):
                continue  # another server's engine
        out.append((int(entry.name), cmd))
    return out


def sweep_orphans(own_home: Path | None = None) -> int:
    orphans = find_orphans(own_home=home() if own_home is None else own_home)
    for pid, cmd in orphans:
        marker = next(m for m in MARKERS if m in cmd)
        logger.warning("killing orphaned engine process %d (%s)", pid, marker)
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
    return len(orphans)
