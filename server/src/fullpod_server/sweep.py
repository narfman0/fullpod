"""Startup sweep of engine processes orphaned by a previous server (a crash,
a `kill -9`, an IDE restart). They keep ports and a GB of RAM each. Our
children run in their own sessions, so after the parent dies they are
re-parented and still match by command line."""

from __future__ import annotations

import contextlib
import logging
import os
import signal
from pathlib import Path

logger = logging.getLogger(__name__)

# The engine JVM, and the previous engine's processes (a dev box may still
# have one running from before 2026-09-16).
MARKERS = (
    "mage.client.observer.ObserverMain",
    "mage.client.bridge.BridgeClient",
    "magebench.pilot.pilot",
    "mage.server.Main",
    "mage.player.seat.SeatHost",
)


def find_orphans(proc_root: Path = Path("/proc"), me: int | None = None) -> list[tuple[int, str]]:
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
        out.append((int(entry.name), cmd))
    return out


def sweep_orphans() -> int:
    orphans = find_orphans()
    for pid, cmd in orphans:
        marker = next(m for m in MARKERS if m in cmd)
        logger.warning("killing orphaned engine process %d (%s)", pid, marker)
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
    return len(orphans)
