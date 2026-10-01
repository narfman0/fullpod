"""End to end (needs the built engine and an Anthropic key in the environment or .env):
play a Haiku game to turn 3, SIGKILL the server, start a new one, resume the
game, keep playing to turn 5. Prints E2E OK / FAILED. Run from server/:

    uv run python tests/e2e/resume.py /tmp/some-dir            # vs Haiku: resumes from the saved board
    uv run python tests/e2e/resume.py /tmp/some-dir --cpu      # vs XMage's AI: free, the saved board too
    uv run python tests/e2e/resume.py /tmp/some-dir --replay   # vs Haiku, the board deleted: replays the record

Every game keeps a saved board (#25), so both opponents resume from it;
`--replay` deletes it after the crash to prove the fallback a missing or
refused board takes (not with --cpu: the CPU's moves can't be replayed).
Not collected by pytest (no test_ prefix): it costs a little Haiku money and
~4 minutes (nothing, with --cpu). docs/save-resume.md records the runs.
"""

import asyncio
import contextlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from fullpod_server.client import PLAY_LANDS, FullPod, local_owner_cookie

os.environ.setdefault("FULLPOD_OWNER_EMAIL", "narfman0@gmail.com")
BOARD_WAIT_S = 25  # past the engine's 20 s snapshot interval


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(port, log):
    return subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "fullpod_server.app:app", "--host", "127.0.0.1", "--port", str(port)],
        stdout=log,
        stderr=subprocess.STDOUT,
        env={**os.environ, "FULLPOD_LOG_FORMAT": "text"},
        start_new_session=True,
    )


def kill_engine_orphans():
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            continue
        if b"java" in cmd and ("/workspace/fullpod/" in cwd or "/.fullpod/" in cwd):
            with contextlib.suppress(OSError):
                os.kill(int(pid), signal.SIGKILL)


async def wait_healthy(fp, proc, secs=120):
    import httpx

    for _ in range(secs * 2):
        if proc.poll() is not None:
            raise SystemExit(f"server exited {proc.returncode}")
        with contextlib.suppress(Exception):
            async with httpx.AsyncClient(timeout=3) as h:
                if (await h.get(fp.base_url + "/healthz")).status_code < 500:
                    return
        await asyncio.sleep(0.5)
    raise SystemExit("no healthz")


async def main():
    S = Path(sys.argv[1])
    cpu = "--cpu" in sys.argv[2:]
    replay = "--replay" in sys.argv[2:]
    assert not (cpu and replay), "a CPU game can't be replayed"
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    log = open(S / "e2e-server-a.log", "wb")  # noqa: SIM115
    a = start_server(port, log)
    fp = FullPod(base, cookie=local_owner_cookie())
    await wait_healthy(fp, a)
    await fp.wait_engine(600)
    gid = await fp.create_game({"opponents": [{"cpu": cpu}]})
    print("game", gid, flush=True)
    r1 = await fp.play(gid, PLAY_LANDS, until_turn=3, timeout=420)
    turn = r1.stopped_at_turn
    last = r1.events[-1]["seq"] if r1.events else 0
    print(
        f"session A: decisions={r1.decisions} stopped_at_turn={turn} events={len(r1.events)} finished={r1.finished}",
        flush=True,
    )
    # The engine writes the board at a question still open 1.5 s after it was
    # asked, at most once every 20 s (docs/save-resume.md "The write never
    # holds up an answer", "How often"), and this script answers everything at
    # once: leave the last one open the way a person putting the phone down
    # does, past the interval (a question asked inside it is written when it
    # ends, pin/2026-10-01c), so the board is the question it stopped at.
    await asyncio.sleep(BOARD_WAIT_S)
    # crash: SIGKILL the server (no graceful abort) and every engine process
    os.killpg(os.getpgid(a.pid), signal.SIGKILL)
    a.wait()
    kill_engine_orphans()
    await asyncio.sleep(3)
    games_dir = Path(os.environ.get("FULLPOD_HOME", "~/.fullpod")).expanduser() / "games"
    info_before = json.loads((games_dir / gid / "events.jsonl").read_text().splitlines()[-1])
    print("last event before restart:", info_before["type"], info_before["seq"], flush=True)
    board = games_dir / gid / "snapshot.bin"
    print("saved board after the crash:", board.stat().st_size if board.exists() else None, "bytes", flush=True)
    assert board.exists(), "every game keeps a saved board (#25)"
    if replay:
        board.unlink()  # the fallback: a missing board replays the record
    port2 = free_port()
    base2 = f"http://127.0.0.1:{port2}"
    log2 = open(S / "e2e-server-b.log", "wb")  # noqa: SIM115
    b = start_server(port2, log2)
    fp2 = FullPod(base2, cookie=local_owner_cookie())
    await wait_healthy(fp2, b)
    await fp2.wait_engine(600)
    info = await fp2.game(gid)
    print("after restart:", info["status"], info["resume"], flush=True)
    assert info["resume"]["resumable"], info["resume"]
    res = await fp2._json("POST", f"/api/games/{gid}/resume")
    print("resume:", res, flush=True)
    assert res.get("from_snapshot") is (not replay), res
    t0 = time.time()
    seen = []

    def on_event(e):
        t = e.get("type")
        txt = str((e.get("data") or {}).get("text") or (e.get("data") or {}).get("why") or "")
        if (
            t in ("game.resumed", "game.resume_failed")
            or txt.startswith("Replaying")
            or txt.startswith("Resumed")
            or t == "error"
        ):
            seen.append((round(time.time() - t0, 1), t, txt[:400]))
            print("  ", seen[-1], flush=True)

    r2 = await fp2.play(gid, PLAY_LANDS, until_turn=turn + 2, timeout=420, since=last + 1, on_event=on_event)
    print(
        f"session B: decisions={r2.decisions} stopped_at_turn={r2.stopped_at_turn} finished={r2.finished}", flush=True
    )
    games = Path(os.environ.get("FULLPOD_HOME", "~/.fullpod")).expanduser() / "games"
    if replay:
        status = json.loads((games / gid / "replay_status.json").read_text())
    else:
        resumed_line = any(txt.startswith("Resumed from the saved board") for _, _, txt in seen)
        status = {"done": resumed_line, "snapshot_bytes": (games / gid / "snapshot.bin").stat().st_size}
    print("replay_status:", status, flush=True)
    # A graceful stop parks the game (the promotion path, `shutdown_all`), and
    # the park says which board it left (`game.parked.saved`) — this session's
    # own, once the last question has stayed open long enough to be written.
    await asyncio.sleep(BOARD_WAIT_S)
    os.killpg(os.getpgid(b.pid), signal.SIGTERM)
    b.wait(timeout=60)
    kill_engine_orphans()
    parked = [
        json.loads(line) for line in (games / gid / "events.jsonl").read_text().splitlines() if '"game.parked"' in line
    ]
    saved = parked[-1]["data"].get("saved") if parked else None
    print("parked on SIGTERM:", parked[-1]["data"] if parked else None, flush=True)
    ok = status.get("done") and not status.get("divergence") and r2.decisions > 0
    ok = ok and bool(saved) and saved.get("turn") is not None and saved["turn"] >= turn
    print("E2E", "OK" if ok else "FAILED", flush=True)


asyncio.run(main())
