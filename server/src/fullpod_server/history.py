"""Recent games for the lobby: a cheap summary of each persisted event stream.

Every game leaves `<data_dir>/<game_id>/events.jsonl`; this reads only the
handful of event types the lobby needs (created, seats, turn markers, the
finish) and caches the summary per file (path, size, mtime), so listing
stays cheap even with hundreds of games and multi-megabyte streams.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

TURN_RE = re.compile(r"^— Turn (\d+)")
# `error` events the pilot log tail writes (docs/ai-opponents.md): an LLM
# failure, not an engine or deck problem.
LLM_ERROR_RE = re.compile(r"LLM error|gave up|switched to autopilot")
_CACHE: dict[Path, tuple[tuple[int, float], dict]] = {}


# ---- the resume model (docs/save-resume.md) ----
# Every game is in exactly one state: running (a process holds it), ended
# (game.finished, won/lost/left), or paused (nothing holds it, it never
# finished). A paused game is resumable only if what a resume must reproduce
# was recorded and is reproducible; otherwise it is read-only — replayable,
# never playable again — and the reason is part of the model so the lobby
# can say it.
RESUME_REASONS = {
    "unseeded": "Played before games were seeded — it can be replayed, not resumed.",
    "cpu_seat": "Has an XMage-AI seat: its moves aren't recorded, so the game can't be recreated.",
    "overlapped": "Another game ran on the engine at the same time (before every game had its own generator), so its shuffles can't be reproduced.",
    "engine_changed": "The engine was updated since this game was played — card behaviour may differ.",
    "diverged": "A resume was tried and the game didn't replay the same way — it can be replayed, not continued.",
}


def resume_state(summary: dict, live: bool, engine_pin: str | None) -> dict:
    """{"state": running|paused|ended, "resumable": bool, "reason": code|None, "why": text}."""
    if live:
        return {"state": "running", "resumable": False, "reason": None, "why": "In progress."}
    if summary.get("finished"):
        why = "Left before the end." if summary.get("aborted") else "Over."
        return {"state": "ended", "resumable": False, "reason": None, "why": why}
    reason = None
    if summary.get("seed") is None:
        reason = "unseeded"
    elif summary.get("cpu_seats"):
        reason = "cpu_seat"
    elif summary.get("diverged"):
        reason = "diverged"
    elif summary.get("overlapped"):
        reason = "overlapped"
    elif engine_pin and summary.get("engine_pin") and summary["engine_pin"] != engine_pin:
        reason = "engine_changed"
    if reason:
        return {"state": "paused", "resumable": False, "reason": reason, "why": RESUME_REASONS[reason]}
    return {
        "state": "paused",
        "resumable": True,
        "reason": None,
        "why": "Paused — resume picks up exactly where it stopped.",
    }


def summarize_game(game_dir: Path) -> dict | None:
    """One lobby row for a game directory, or None if it never got a game.created."""
    path = game_dir / "events.jsonl"
    try:
        st = path.stat()
    except OSError:
        return None
    key = (st.st_size, st.st_mtime)
    cached = _CACHE.get(path)
    if cached and cached[0] == key:
        return dict(cached[1])

    created: dict | None = None
    seats: dict[str, dict] = {}
    turns = 0
    finished: dict | None = None
    started: float | None = None
    ended: float | None = None
    ttfd: float | None = None  # "Table ready in Ns": created -> first decision
    errors = llm_errors = 0
    stuck = False
    overlapped = False
    diverged = False
    resumes = 0
    cpu_seats: list[str] = []
    visibility = "private"  # a record from before visibility existed was never readable by strangers
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            t = ev.get("type")
            data = ev.get("data") or {}
            if t == "game.created" and created is None:  # a resume never re-creates; the first record is the one
                created = data
                started = ev.get("ts")
                if data.get("visibility") in ("public", "private"):
                    visibility = data["visibility"]
                for p in data.get("players") or []:
                    seats[p] = {"seat": p, "label": (data.get("seat_labels") or {}).get(p, p), "deck": None}
            elif t == "seat.joined":
                seat = ev.get("seat") or ""
                seats.setdefault(seat, {"seat": seat, "label": seat, "deck": None})["deck"] = data.get("deck")
                if data.get("cpu"):
                    cpu_seats.append(seat)
            elif t == "game.visibility":
                if data.get("visibility") in ("public", "private"):
                    visibility = data["visibility"]
            elif t == "game.overlapped":
                overlapped = True
            elif t == "game.resumed":
                resumes += 1
            elif t == "game.resume_failed":
                diverged = True
            elif t == "engine.message":
                m = TURN_RE.match(str(data.get("text", "")))
                if m:
                    turns = max(turns, int(m.group(1)))
                elif "setup_seconds" in data:
                    ttfd = float(data["setup_seconds"])
            elif t == "error":
                errors += 1
                msg = str(data.get("message", ""))
                if LLM_ERROR_RE.search(msg):
                    llm_errors += 1
                if data.get("stuck"):
                    stuck = True
            elif t == "game.finished":
                finished = data
                ended = ev.get("ts")
    if created is None:
        return None
    summary = {
        "game_id": game_dir.name,
        "started": started,
        "ended": ended,
        "format": created.get("format"),
        "owner": created.get("owner"),
        "visibility": visibility,
        "seats": list(seats.values()),
        "turns": turns,
        "finished": finished is not None,
        "aborted": bool(finished and finished.get("aborted")),
        "result": (finished or {}).get("result"),
        "winner": (finished or {}).get("winner"),
        # Provenance for resume (docs/save-resume.md).
        "seed": created.get("seed"),
        "engine_pin": (created.get("engine") or {}).get("pin"),
        "cpu_seats": sorted(set(cpu_seats) | set(created.get("cpu_seats") or [])),
        "overlapped": overlapped,
        "diverged": diverged,
        "resumes": resumes,
        "human_seats": created.get("human_seats") or ["You"],
        "seat_people": created.get("seat_people") or {},
        # Health (docs/app-health.md): the lobby ignores these.
        "ttfd": ttfd,
        "errors": errors,
        "llm_errors": llm_errors,
        "stuck": stuck,
    }
    _CACHE[path] = (key, summary)
    return dict(summary)


def spend_by_game(rows: list[dict]) -> dict[str, float]:
    out: dict[str, float] = {}
    for r in rows:
        gid = r.get("game_id")
        if gid:
            out[gid] = out.get(gid, 0.0) + float(r.get("usd") or 0)
    return out


def is_participant(summary: dict, person: str) -> bool:
    """Did this account create the game or sit at it? (A game recorded
    before owners were stamped belongs to the owner account.)"""
    return (summary.get("owner") or "owner") == person or person in (summary.get("seat_people") or {}).values()


def list_games(
    data_dir: Path,
    limit: int = 20,
    live_ids: set[str] | None = None,
    person: str | None = None,
    spend: dict[str, float] | None = None,
    engine_pin: str | None = None,
    keep: Callable[[dict], bool] | None = None,
    hidden: set[str] | None = None,
) -> list[dict]:
    """Newest first. `live_ids` marks games the server still holds in memory;
    an unfinished game that is not live is paused (resumable or read-only —
    `resume` says which and why). `person` keeps only the games that account
    created or sat at (None = every game on the box); `keep` is a further
    filter on the summary (a viewer's visibility rule, `social.listed_for`).
    `spend` (game_id -> USD, from the usage ledger) adds a `usd` per row;
    `engine_pin` is the running engine's; `hidden` marks the games `person`
    hid from their public history."""
    if not data_dir.exists():
        return []
    dirs = sorted((d for d in data_dir.iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime, reverse=True)
    out: list[dict] = []
    for d in dirs:
        if len(out) >= limit:
            break
        s = summarize_game(d)
        if s is None or (person is not None and not is_participant(s, person)) or (keep is not None and not keep(s)):
            continue
        if hidden is not None:
            s["hidden"] = d.name in hidden
        s["live"] = d.name in (live_ids or set()) and not s["finished"]
        s["resume"] = resume_state(s, s["live"], engine_pin)
        if s["resume"]["state"] == "paused":
            s["result"] = s["resume"]["why"]
        s["usd"] = round((spend or {}).get(d.name, 0.0), 4)
        s["duration"] = round(s["ended"] - s["started"]) if s.get("ended") and s.get("started") else None
        out.append(s)
    return out


def delete_game_dir(data_dir: Path, game_id: str) -> bool:
    """Remove a finished game's directory (logs, decks, event stream)."""
    import shutil

    d = data_dir / game_id
    if not d.is_dir() or not (d / "events.jsonl").exists():
        return False
    shutil.rmtree(d)
    _CACHE.pop(d / "events.jsonl", None)
    return True
