"""Divergence survey (docs/save-resume.md phase 6): pause and resume real games
and record what the engine's replay feeder reports. Needs the built engine;
scenarios with an LLM seat need an Anthropic key in the environment or .env
(Haiku, a few cents per game). Run from server/:

    uv run python tests/e2e/resume_survey.py /tmp/some-dir [scenario ...]

Scenarios (default: all): `<humans>h<ai>ai@<turn>` — e.g. `1h1ai@4` is a solo
game against one Haiku pilot paused at turn 4; `2h0ai@6` is a two-human table
(free: no LLM, both seats played by this script) paused at turn 6. Every game
is played with the headless client's PLAY_LANDS policy, paused at the turn,
resumed, and played two more turns. Every game keeps a saved board (#25), so
a resume loads it when there is one: `--hold` sits 25 s on the last question
before pausing so there is (this script otherwise answers too fast for the
engine to write any, and the survey is of the replay fallback); `--replay`
deletes it at the pause to survey the replay
fallback instead. `<humans>h<n>cpu@<turn>` seats XMage's AI instead (free).
`--pin-move` moves `engine/mage.pin` while each game is parked and puts it
back after (#21): the same engine build, so it is a pin move the game never
touched — a replayable game must replay on, its old board skipped and gone
and `game.resumed` naming the move; a CPU game must be refused
`engine_changed`. Prints one line per game and writes
`survey.json` in the directory. Not collected by pytest.
"""

import asyncio
import contextlib
import json
import os
import re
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


PIN_FILE = Path(__file__).resolve().parents[3] / "engine" / "mage.pin"
ORIGINAL_PIN = PIN_FILE.read_text().strip()


def parse(spec: str) -> dict:
    left, turn = spec.split("@")
    humans, ai = left.split("h")
    cpu = ai.endswith("cpu")
    n = int(ai.removesuffix("cpu").removesuffix("ai"))
    return {"spec": spec, "humans": int(humans), "ai": n, "cpu": cpu, "turn": int(turn)}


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
        gid = await host.create_game({"opponents": [{"cpu": sc["cpu"]}] * sc["ai"]})
        players = [host]
    else:
        t = await host.host_table("Host", sc["humans"] + sc["ai"])
        code = t["code"]
        await guest._json("POST", f"/api/tables/{code}/join", json={"name": "Guest"})
        for _ in range(sc["ai"]):
            await host.add_ai(code, cpu=sc["cpu"])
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
    if "--hold" in sys.argv[2:]:
        # Sit on the last question the way a person does before pressing
        # Pause, past the engine's 1.5 s debounce and 20 s interval, so the
        # park finds a board; without it this script answers everything at
        # once and the engine never writes one (the replay fallback).
        await asyncio.sleep(25)
    p = await host._json("POST", f"/api/games/{gid}/pause")
    row["parked"] = p.get("parked")
    if not p.get("parked"):
        row["error"] = f"not parked: {p.get('why')}"
        return row
    # Which board the park left (#25): `game.parked.saved`, and whether the file is there.
    parked = [json.loads(ln) for ln in (GAMES / gid / "events.jsonl").read_text().splitlines() if '"game.parked"' in ln]
    row["saved"] = parked[-1]["data"].get("saved") if parked else None
    # The game may have run on past the pause turn before the pause landed
    # (the server passes trivial stops for a seat): session B reads from the
    # end of the record and plays two turns past the last one it shows.
    recorded = [json.loads(ln) for ln in (GAMES / gid / "events.jsonl").read_text().splitlines()]
    last = max(last, *(e["seq"] for e in recorded))
    turns = [re.match(r"— Turn (\d+)", str((e.get("data") or {}).get("text") or "")) for e in recorded]
    row["turn_parked"] = max([int(m.group(1)) for m in turns if m] or [sc["turn"]])
    if "--replay" in sys.argv[2:]:
        (GAMES / gid / "snapshot.bin").unlink(missing_ok=True)  # the fallback route
    pin_move = "--pin-move" in sys.argv[2:]
    if pin_move:
        # The box's engine pin moves while the game is parked (#21): the same
        # engine build, so this is a pin move the game never touched.
        row["board_before"] = (GAMES / gid / "snapshot.bin").exists()
        PIN_FILE.write_text(f"survey-moved-{ORIGINAL_PIN}\n")
    try:
        info = await host.game(gid)
        row["resume_state"] = info["resume"]
        if not info["resume"]["resumable"]:
            # Across a pin a CPU game has no route: that refusal is the pass.
            row["ok"] = pin_move and sc["cpu"] and info["resume"]["reason"] == "engine_changed"
            if not row["ok"]:
                row["error"] = f"not resumable: {info['resume']}"
            return row
        if pin_move and sc["cpu"]:
            row["error"] = f"a CPU game was offered across a pin: {info['resume']}"
            return row
        return await resume_and_play(host, players, gid, sc, row, last)
    finally:
        if pin_move:
            PIN_FILE.write_text(ORIGINAL_PIN + "\n")


async def resume_and_play(host: FullPod, players: list[FullPod], gid: str, sc: dict, row: dict, last: int) -> dict:
    t1 = time.time()
    res = await host._json("POST", f"/api/games/{gid}/resume")
    row["replaying"] = res.get("replaying")
    row["from_snapshot"] = res.get("from_snapshot")
    marks: dict[str, float] = {}

    def on_event(e):
        txt = str((e.get("data") or {}).get("text") or "")
        if e["type"] == "game.resumed":
            marks.setdefault("resumed_event", round(time.time() - t1, 1))
        elif txt.startswith("Resumed —") or txt.startswith("Resumed from the saved board"):
            marks.setdefault("replay_done", round(time.time() - t1, 1))
            if m := re.search(r"turn (\d+)", txt):
                marks.setdefault("board_turn", int(m.group(1)))
        elif e["type"] == "game.resume_failed":
            marks.setdefault("resume_failed", round(time.time() - t1, 1))
            raise ResumeFailed(str((e.get("data") or {}).get("why")))

    rs2 = await play_all(
        players, gid, until_turn=row["turn_parked"] + 2, timeout=900, since=last + 1, on_event=on_event
    )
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
        if row["from_snapshot"]:
            # The saved board: no record replayed, so no replay_status; it
            # came back when the board said so, at the turn the park named.
            row["ok"] = bool("replay_done" in marks and r2.decisions > 0)
            row["ok"] = row["ok"] and (row["saved"] or {}).get("turn") == marks.get("board_turn")
        else:
            row["ok"] = bool(status and status.get("done") and not status.get("divergence") and r2.decisions > 0)
        if "--pin-move" in sys.argv[2:]:
            # Across a pin (#21): replayed, never the old board, which is gone,
            # and the record names the move.
            resumed = [
                json.loads(ln)
                for ln in (GAMES / gid / "events.jsonl").read_text().splitlines()
                if '"game.resumed"' in ln
            ]
            row["pin_move"] = {k: resumed[-1]["data"].get(k) for k in ("engine_pin_from", "engine_pin_to")}
            row["ok"] = (
                row["ok"]
                and not row["from_snapshot"]
                and row["pin_move"]["engine_pin_from"] == ORIGINAL_PIN
                and str(row["pin_move"]["engine_pin_to"]).startswith("survey-moved-")
            )
    with contextlib.suppress(Exception):
        await host.leave(gid)
    return row


async def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    specs = [parse(s) for s in ([a for a in sys.argv[2:] if not a.startswith("--")] or DEFAULT)]
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    log = open(out / "survey-server.log", "wb")  # noqa: SIM115
    # The seats' sockets close when a session's play stops; past the grace a
    # table's "away" pass answers for them once a second, which is under the
    # engine's write debounce. `--hold` keeps them for the whole hold (#50:
    # with 5 s the hold never held at a two-human table, and the park found a
    # board from turns before).
    grace = "60" if "--hold" in sys.argv[2:] else "5"
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "fullpod_server.app:app", "--host", "127.0.0.1", "--port", str(port)],
        stdout=log,
        stderr=subprocess.STDOUT,
        env={**os.environ, "FULLPOD_LOG_FORMAT": "text", "FULLPOD_DISCONNECT_GRACE_S": grace},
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
                saved = row.get("saved") or {}
                board = (
                    f"T{saved.get('turn')}/{saved.get('bytes')}B/{saved.get('answers_since')}-since" if saved else None
                )
                print(
                    f"[{sc['spec']}] {'OK' if row['ok'] else 'FAIL'} game={row.get('game_id')} "
                    f"paused_at=T{row.get('turn_a')} parked_at=T{row.get('turn_parked')} board={board} "
                    f"from_snapshot={row.get('from_snapshot')} replayed={st.get('fed')}/{st.get('total')} "
                    f"divergence={st.get('divergence')!r} resumed_in={row.get('marks', {}).get('replay_done')}s "
                    f"continued_to=T{row.get('turn_b')} error={row.get('error')!r}"
                    + (
                        f" board_before={row.get('board_before')} resume={(row.get('resume_state') or {}).get('reason')} "
                        f"pin_move={row.get('pin_move')}"
                        if "--pin-move" in sys.argv[2:]
                        else ""
                    ),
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
