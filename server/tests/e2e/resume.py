"""End to end (needs the built engine and an Anthropic key in the environment or .env):
play a Haiku game to turn 3, SIGKILL the server, start a new one, resume the
game, keep playing to turn 5. Prints E2E OK / FAILED. Run from server/:

    uv run python tests/e2e/resume.py /tmp/some-dir
    uv run python tests/e2e/resume.py /tmp/some-dir --cpu   # vs XMage's AI: free, resumes from the saved board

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
    # crash: SIGKILL the server (no graceful abort) and every engine process
    os.killpg(os.getpgid(a.pid), signal.SIGKILL)
    a.wait()
    kill_engine_orphans()
    await asyncio.sleep(3)
    games_dir = Path(os.environ.get("FULLPOD_HOME", "~/.fullpod")).expanduser() / "games"
    info_before = json.loads((games_dir / gid / "events.jsonl").read_text().splitlines()[-1])
    print("last event before restart:", info_before["type"], info_before["seq"], flush=True)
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
    assert res.get("from_snapshot") is cpu, res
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
    if cpu:
        status = {"done": True, "snapshot_bytes": (games / gid / "snapshot.bin").stat().st_size}
    else:
        status = json.loads((games / gid / "replay_status.json").read_text())
    print("replay_status:", status, flush=True)
    with contextlib.suppress(Exception):
        await fp2.leave(gid)
    os.killpg(os.getpgid(b.pid), signal.SIGTERM)
    b.wait(timeout=60)
    kill_engine_orphans()
    ok = status.get("done") and not status.get("divergence") and r2.decisions > 0
    print("E2E", "OK" if ok else "FAILED", flush=True)


asyncio.run(main())
