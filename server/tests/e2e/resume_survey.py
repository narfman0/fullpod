"""Divergence survey (docs/save-resume.md phase 6): pause and resume real games
and record what the engine's replay feeder reports. Needs the built engine;
scenarios with an LLM seat need an Anthropic key in the environment or .env
(Haiku, a few cents per game). Run from server/:

    uv run python tests/e2e/resume_survey.py /tmp/some-dir [scenario ...]

Scenarios (default: all): `<humans>h<ai>ai@<turn>` — e.g. `1h1ai@4` is a solo
game against one Haiku pilot paused at turn 4; `2h0ai@6` is a two-human table
(free: no LLM, both seats played by this script) paused at turn 6. Every game
is played with the headless client's PLAY_LANDS policy, paused at the turn,
resumed, and played two more turns. Prints one line per game and writes
`survey.json` in the directory. Not collected by pytest.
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
GAMES = Path(os.environ.get("FULLPOD_HOME", str(Path.home() / ".fullpod"))) / "games"
DEFAULT = ["2h0ai@4", "1h1ai@4", "1h1ai@7", "2h1ai@5", "1h2ai@5"]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def guest_cookie(email: str) -> str:
    from fullpod_server.auth import UserStore, make_cookie

    return make_cookie(UserStore().upsert_by_email(email)["user_id"])


def parse(spec: str) -> dict:
    left, turn = spec.split("@")
    humans, ai = left.split("h")
    return {"spec": spec, "humans": int(humans), "ai": int(ai.removesuffix("ai")), "turn": int(turn)}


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


class ResumeFailed(Exception):
    """Raised from the event callback so a failed resume ends the session at once."""


async def play_all(players: list[FullPod], gid: str, **kw) -> list:
    return await asyncio.gather(*(p.play(gid, PLAY_LANDS, **kw) for p in players), return_exceptions=True)


async def run_one(host: FullPod, guest: FullPod, sc: dict) -> dict:
    row = {**sc, "game_id": None, "ok": False}
    if sc["humans"] == 1:
        gid = await host.create_game({"opponents": [{"cpu": False}] * sc["ai"]})
        players = [host]
    else:
        t = await host.host_table("Host", sc["humans"] + sc["ai"])
        code = t["code"]
        await guest._json("POST", f"/api/tables/{code}/join", json={"name": "Guest"})
        for _ in range(sc["ai"]):
            await host.add_ai(code, cpu=False)
        await host.ready(code, True)
        await guest.ready(code, True)
        gid = await host.start_table(code)
        players = [host, guest]
    row["game_id"] = gid
    print(f"[{sc['spec']}] game {gid}", flush=True)
    t0 = time.time()
    rs = await play_all(players, gid, until_turn=sc["turn"], timeout=900)
    errs = [r for r in rs if isinstance(r, Exception)]
    if errs:
        row["error"] = f"session A: {errs[0]}"
        with contextlib.suppress(Exception):
            await host.leave(gid)
        return row
    r1 = rs[0]
    last = max((e["seq"] for r in rs for e in r.events), default=0)
    row["decisions_a"] = sum(r.decisions for r in rs)
    row["turn_a"] = r1.stopped_at_turn
    row["seconds_a"] = round(time.time() - t0, 1)
    if r1.finished:
        row["error"] = "game ended before the pause turn"
        return row
    p = await host._json("POST", f"/api/games/{gid}/pause")
    row["parked"] = p.get("parked")
    if not p.get("parked"):
        row["error"] = f"not parked: {p.get('why')}"
        return row
    info = await host.game(gid)
    row["resume_state"] = info["resume"]
    if not info["resume"]["resumable"]:
        row["error"] = f"not resumable: {info['resume']}"
        return row
    t1 = time.time()
    res = await host._json("POST", f"/api/games/{gid}/resume")
    row["replaying"] = res.get("replaying")
    marks: dict[str, float] = {}

    def on_event(e):
        txt = str((e.get("data") or {}).get("text") or "")
        if e["type"] == "game.resumed":
            marks.setdefault("resumed_event", round(time.time() - t1, 1))
        elif txt.startswith("Resumed —"):
            marks.setdefault("replay_done", round(time.time() - t1, 1))
        elif e["type"] == "game.resume_failed":
            marks.setdefault("resume_failed", round(time.time() - t1, 1))
            raise ResumeFailed(str((e.get("data") or {}).get("why")))

    rs2 = await play_all(players, gid, until_turn=sc["turn"] + 2, timeout=900, since=last + 1, on_event=on_event)
    row["marks"] = marks
    errs = [r for r in rs2 if isinstance(r, Exception)]
    status_path = GAMES / gid / "replay_status.json"
    status = json.loads(status_path.read_text()) if status_path.exists() else None
    row["replay_status"] = status
    if any(isinstance(r, ResumeFailed) for r in errs):
        row["error"] = f"resume failed: {next(r for r in errs if isinstance(r, ResumeFailed))}"
    elif errs:
        row["error"] = f"session B: {errs[0]}"
    else:
        r2 = rs2[0]
        row["decisions_b"] = sum(r.decisions for r in rs2)
        row["turn_b"] = r2.stopped_at_turn
        row["seconds_b"] = round(time.time() - t1, 1)
        row["ok"] = bool(status and status.get("done") and not status.get("divergence") and r2.decisions > 0)
    with contextlib.suppress(Exception):
        await host.leave(gid)
    return row


async def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    specs = [parse(s) for s in (sys.argv[2:] or DEFAULT)]
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    log = open(out / "survey-server.log", "wb")  # noqa: SIM115
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "fullpod_server.app:app", "--host", "127.0.0.1", "--port", str(port)],
        stdout=log,
        stderr=subprocess.STDOUT,
        env={**os.environ, "FULLPOD_LOG_FORMAT": "text", "FULLPOD_DISCONNECT_GRACE_S": "5"},
        start_new_session=True,
    )
    rows = []
    try:
        async with (
            FullPod(base, cookie=local_owner_cookie()) as host,
            FullPod(base, cookie=guest_cookie("survey-guest@example.com")) as guest,
        ):
            await wait_healthy(host, proc)
            await host.wait_engine(600)
            for sc in specs:
                try:
                    row = await run_one(host, guest, sc)
                except Exception as exc:  # keep surveying
                    row = {**sc, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
                rows.append(row)
                st = row.get("replay_status") or {}
                print(
                    f"[{sc['spec']}] {'OK' if row['ok'] else 'FAIL'} game={row.get('game_id')} "
                    f"paused_at=T{row.get('turn_a')} replayed={st.get('fed')}/{st.get('total')} "
                    f"divergence={st.get('divergence')!r} resumed_in={row.get('marks', {}).get('replay_done')}s "
                    f"continued_to=T{row.get('turn_b')} error={row.get('error')!r}",
                    flush=True,
                )
                (out / "survey.json").write_text(json.dumps(rows, indent=1))
    finally:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        with contextlib.suppress(Exception):
            proc.wait(timeout=60)
    ok = sum(1 for r in rows if r["ok"])
    print(f"SURVEY {ok}/{len(rows)} resumed without divergence", flush=True)


asyncio.run(main())
