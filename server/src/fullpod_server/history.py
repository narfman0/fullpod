"""Recent games for the lobby: a cheap summary of each persisted event stream.

Every game leaves `<data_dir>/<game_id>/events.jsonl`; `summarize_game`
reads only the handful of event types the lobby needs (created, seats, turn
markers, the finish) and caches the summary per file (path, size, mtime).
The summary is what the `games` index stores per game (`games_index.py`),
and the index is what every listing reads; the paging and filters here run
over either it or a scan of the directories (`DirScan`).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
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
    "cpu_seat": "Has an XMage-AI seat and no saved board: its moves aren't recorded, so the game can't be recreated.",
    "board_lost": "Was resumed from a saved board that is gone now: its record starts mid-game, so it can't be replayed.",
    "overlapped": "Another game ran on the engine at the same time (before every game had its own generator), so its shuffles can't be reproduced.",
    "engine_changed": "The engine was updated since this game was saved: its saved board only loads on the engine that wrote it, and its record can't be replayed instead.",
    "diverged": "A resume was tried and the game didn't replay the same way — it can be replayed, not continued.",
}


SNAPSHOT_FILE = "snapshot.bin"  # the engine keeps it in the game dir (mage.player.seat.Snapshot)


def pin_moved(summary: dict, engine_pin: str | None) -> bool:
    """The box runs another engine than the game's last session ran on (an
    unknown pin on either side never invents a move)."""
    return bool(engine_pin and summary.get("engine_pin") and summary["engine_pin"] != engine_pin)


def replayable(summary: dict) -> bool:
    """Can the record be replayed from the seed — the only route across an
    engine pin (#21)? Not with an XMage-AI seat (its moves aren't recorded),
    and not once a session started from a saved board (its record starts
    mid-game, and the shared generator drew for it)."""
    return summary.get("seed") is not None and not summary.get("cpu_seats") and not summary.get("snapshot_resumes")


def survives_pin_move(summary: dict) -> bool:
    """Would this game, parked now, still resume on another engine pin? What
    a promotion that moves the pin waits for (`/api/status.games_pin_bound`,
    docs/deploy-fly.md §10)."""
    return resume_state({**summary, "finished": False}, False, "\0another pin")["resumable"]


def resume_state(summary: dict, live: bool, engine_pin: str | None) -> dict:
    """{"state": running|paused|ended, "resumable": bool, "reason": code|None, "why": text}.
    A pin skew is a try, not a refusal, when the record can be replayed: the
    replay checks itself against the record and parks `diverged` if it
    doesn't hold (#21)."""
    if live:
        return {"state": "running", "resumable": False, "reason": None, "why": "In progress."}
    if summary.get("finished"):
        why = "Left before the end." if summary.get("aborted") else "Over."
        return {"state": "ended", "resumable": False, "reason": None, "why": why}
    reason = None
    if summary.get("seed") is None:
        reason = "unseeded"
    elif summary.get("cpu_seats") and not summary.get("snapshot"):
        reason = "cpu_seat"
    elif summary.get("snapshot_resumes") and not summary.get("snapshot"):
        # Replay needs the record from the seed, and a saved-board session's
        # record starts at the board (docs/save-resume.md "Snapshots").
        reason = "board_lost"
    elif summary.get("diverged"):
        reason = "diverged"
    elif summary.get("overlapped"):
        reason = "overlapped"
    elif pin_moved(summary, engine_pin) and not replayable(summary):
        # The saved board names the old build's classes; only a replay
        # crosses a pin.
        reason = "engine_changed"
    if reason:
        return {"state": "paused", "resumable": False, "reason": reason, "why": RESUME_REASONS[reason]}
    if pin_moved(summary, engine_pin):
        return {
            "state": "paused",
            "resumable": True,
            "reason": None,
            "why": "Paused — the engine was updated since; resume replays the game and checks it holds.",
        }
    return {
        "state": "paused",
        "resumable": True,
        "reason": None,
        "why": "Paused — resume picks up from the saved board."
        if summary.get("snapshot")
        else "Paused — resume picks up exactly where it stopped.",
    }


def summarize_game(game_dir: Path, stream: str = "events.jsonl") -> dict | None:
    """One lobby row for a game directory, or None if it never got a game.created.
    `stream` names another file in it to read instead (`dbtool recompact`
    compares its rewrite's summary with the original's)."""
    path = game_dir / stream
    try:
        st = path.stat()
    except OSError:
        return None
    key = (st.st_size, st.st_mtime)
    # The engine's snapshot of the board at the last top-level question
    # (docs/save-resume.md "Snapshots"): how a game with an XMage-AI seat
    # resumes, since its moves can't be replayed. It comes and goes without
    # the stream changing, so it is read every time, outside the cache.
    snapshot = (game_dir / SNAPSHOT_FILE).exists()
    cached = _CACHE.get(path)
    if cached and cached[0] == key:
        return {**cached[1], "snapshot": snapshot}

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
    snapshot_resumes = 0
    # The pin of the session that wrote the current record and board: the
    # game's, then each resume's (`game.resumed.engine`). A resume that moved
    # it says where from (`engine_pin_from`); Health counts those, and
    # whether the replay after one diverged.
    session_pin: str | None = None
    pin_crossings = 0
    crossed = crossed_diverged = False
    # What the last park said the saved board was (`game.parked.saved`); a
    # resume after it starts a new session, so it is cleared there.
    saved: dict | None = None
    cpu_seats: list[str] = []
    cpu_to_llm: set[str] = set()  # XMage-AI seats a resume handed to an LLM pilot (`game.resumed.cpu_to_llm`)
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
                session_pin = (data.get("engine") or {}).get("pin")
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
                if data.get("from_snapshot"):
                    snapshot_resumes += 1
                session_pin = (data.get("engine") or {}).get("pin") or session_pin
                crossed = bool(data.get("engine_pin_from"))
                cpu_to_llm |= set(data.get("cpu_to_llm") or [])
                pin_crossings += int(crossed)
                saved = None
            elif t == "game.parked":
                saved = data.get("saved") if isinstance(data.get("saved"), dict) else None
            elif t == "game.resume_failed":
                diverged = True
                crossed_diverged = crossed_diverged or crossed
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
        # The last session's pin: what the record and the saved board were
        # written on, which is what a resume compares with the box's.
        "engine_pin": session_pin,
        "pin_crossings": pin_crossings,
        "crossed_diverged": crossed_diverged,
        "cpu_seats": sorted(set(cpu_seats) | set(created.get("cpu_seats") or [])),
        "cpu_to_llm": sorted(cpu_to_llm),
        "overlapped": overlapped,
        "diverged": diverged,
        "resumes": resumes,
        # How many of those loaded the engine's saved board (the rest replayed
        # the record): Health splits `resumed` by it.
        "snapshot_resumes": snapshot_resumes,
        "snapshot": snapshot,
        # The board a resume would load, as the last park described it
        # ({seq, turn, bytes, answers_since}): History's "Resume · turn N".
        "saved": saved,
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


# ---- paging and filters (docs/api.md `GET /api/games`) ----
# A listing comes from a source — the `games` index (`games_index.py`), which
# every reader uses, or `DirScan`, the scan of the game directories it
# replaced, kept for the index's backfill, its check and these functions'
# own tests. Both give (order, game_id, summary) newest first: the index's
# order is when the row was last written, the scan's the directory's mtime.
# The listing is ordered by that, then game id desc — a total order — and a
# page cursor is the last row's (order, game_id); the next page starts
# strictly after it. A game written between two pages (it finished, it was
# resumed) moves above the cursor and drops out of the paged view until the
# next fresh load; accepted.


class DirScan:
    """Every game directory under `data_dir`, newest mtime first."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)

    def listing(
        self, person: str | None = None, live_ids: set[str] | None = None
    ) -> list[tuple[float, str, Callable[[], dict | None]]]:
        if not self.data_dir.exists():
            return []
        return sorted(
            ((d.stat().st_mtime, d.name, lambda d=d: summarize_game(d)) for d in self.data_dir.iterdir() if d.is_dir()),
            key=lambda t: (t[0], t[1]),
            reverse=True,
        )

    def stats(self, game_ids: set[str], live_ids: set[str] | None = None) -> dict[str, dict]:
        """`GamesIndex.stats`, read from each directory."""
        from fullpod_server.health import perf_stats, pilot_stats

        return {
            gid: {"pilot": pilot_stats(self.data_dir / gid), "perf": perf_stats(self.data_dir / gid)}
            for gid in game_ids
        }


def as_source(source):
    """A games source: the index, or a directory (scanned)."""
    return DirScan(source) if isinstance(source, Path) else source


RESULTS = ("won", "lost", "done", "aborted", "paused", "live")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def encode_cursor(mtime: float, game_id: str) -> str:
    return f"{mtime!r}:{game_id}"


def decode_cursor(cursor: str) -> tuple[float, str]:
    """The (mtime, game_id) a cursor names; ValueError for anything else."""
    mtime, sep, game_id = cursor.partition(":")
    if not sep or not game_id:
        raise ValueError(f"bad cursor: {cursor!r}")
    return float(mtime), game_id


def parse_when(value: str, *, end: bool = False) -> float:
    """`YYYY-MM-DD` (a UTC day; `end` = the last instant of it) or epoch seconds."""
    if _DAY_RE.match(value):
        day = datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC)
        return (day + timedelta(days=1)).timestamp() if end else day.timestamp()
    return float(value)


def viewer_seat(summary: dict, viewer: str | None) -> str | None:
    """The seat `viewer` sat at: named in `seat_people`, else "You" for the
    game's creator; None when they were not at the game."""
    if viewer is None:
        return None
    for seat, who in (summary.get("seat_people") or {}).items():
        if who == viewer:
            return seat
    return "You" if (summary.get("owner") or "owner") == viewer else None


def game_filter(
    *,
    q: str | None = None,
    result: str | None = None,
    format: str | None = None,
    since: str | None = None,
    until: str | None = None,
    person: str | None = None,
) -> Callable[[dict, str | None], bool] | None:
    """The predicate a History query asks for, over a listed row (`live` and
    `resume` set) and the viewer's user id; None when nothing is asked.
    ValueError names a bad `result`, `since` or `until`."""
    if result is not None and result not in RESULTS:
        raise ValueError(f"result must be one of {', '.join(RESULTS)}")
    lo = parse_when(since) if since else None
    hi = parse_when(until, end=True) if until else None
    needle = q.strip().lower() if q else None
    if not any((needle, result, format, lo is not None, hi is not None, person)):
        return None

    def match(s: dict, viewer: str | None) -> bool:
        if person and not is_participant(s, person):
            return False
        if format and s.get("format") != format:
            return False
        started = s.get("started")
        if lo is not None and (started is None or started < lo):
            return False
        if hi is not None and (started is None or started >= hi):
            return False
        if result and not _has_result(s, result, viewer):
            return False
        if needle:
            hay = [s["game_id"], s.get("format") or "", s.get("result") or ""]
            for seat in s.get("seats") or []:
                hay += [seat.get("label") or "", seat.get("deck") or ""]
            if not any(needle in h.lower() for h in hay):
                return False
        return True

    return match


def _has_result(s: dict, result: str, viewer: str | None) -> bool:
    if result == "live":
        return bool(s.get("live"))
    if result == "paused":
        return not s.get("live") and not s.get("finished")
    if result == "aborted":
        return bool(s.get("aborted"))
    done = bool(s.get("finished")) and not s.get("aborted")
    if result == "done":
        return done
    seat = viewer_seat(s, viewer)
    winner = s.get("winner")
    if not done or not winner or seat is None:
        return False
    label = next((x.get("label") for x in s.get("seats") or [] if x.get("seat") == seat), seat)
    return (winner == label) == (result == "won")


def page_games(
    source,
    limit: int = 20,
    live_ids: set[str] | None = None,
    person: str | None = None,
    spend: dict[str, float] | Callable[[tuple[str, ...]], dict[str, float]] | None = None,
    engine_pin: str | None = None,
    keep: Callable[[dict], bool] | None = None,
    hidden: set[str] | None = None,
    *,
    cursor: str | None = None,
    match: Callable[[dict, str | None], bool] | None = None,
    viewer: str | None = None,
) -> tuple[list[dict], str | None]:
    """One page of `list_games`, newest first, and the cursor of the next page
    (None on the last). `source` is the `games` index or a directory to
    scan (`as_source`). `cursor` is a previous call's; `match`
    (`game_filter`) is judged on the finished row with `viewer` — the
    requesting account — for won/lost. The walk stops as soon as the page
    is full and one more matching game is known to exist."""
    after = decode_cursor(cursor) if cursor else None
    rows = as_source(source).listing(person, live_ids)
    out: list[dict] = []
    for mtime, name, summary in rows:
        if len(out) > limit:
            break
        if after is not None and (mtime, name) >= after:
            continue
        s = summary()
        if s is None or (person is not None and not is_participant(s, person)) or (keep is not None and not keep(s)):
            continue
        if hidden is not None:
            s["hidden"] = name in hidden
        s["live"] = name in (live_ids or set()) and not s["finished"]
        s["resume"] = resume_state(s, s["live"], engine_pin)
        if not s["finished"]:
            # The shuffle seed of a game still to be played on is no reader's
            # (#113, `games.redact`): `resume` already says what it decides.
            s["seed"] = None
        if s["resume"]["state"] == "paused":
            s["result"] = s["resume"]["why"]
        s["duration"] = round(s["ended"] - s["started"]) if s.get("ended") and s.get("started") else None
        if match is not None and not match(s, viewer):
            continue
        s["_mtime"] = mtime
        out.append(s)
    next_cursor = encode_cursor(out[limit - 1]["_mtime"], out[limit - 1]["game_id"]) if len(out) > limit else None
    out = out[:limit]
    # `spend` is a game_id -> USD map, or (a request's) a function asked for
    # this page's games only (`UsageLedger.game_spend`, #132).
    prices = spend(tuple(s["game_id"] for s in out)) if callable(spend) else (spend or {})
    for s in out:
        del s["_mtime"]
        s["usd"] = round(prices.get(s["game_id"], 0.0), 4)
    return out, next_cursor


def list_games(
    source,
    limit: int = 20,
    live_ids: set[str] | None = None,
    person: str | None = None,
    spend: dict[str, float] | Callable[[tuple[str, ...]], dict[str, float]] | None = None,
    engine_pin: str | None = None,
    keep: Callable[[dict], bool] | None = None,
    hidden: set[str] | None = None,
) -> list[dict]:
    """Newest first. `live_ids` marks games the server still holds in memory;
    an unfinished game that is not live is paused (resumable or read-only —
    `resume` says which and why). `person` keeps only the games that account
    created or sat at (None = every game on the box); `keep` is a further
    filter on the summary (a viewer's visibility rule, `social.listed_for`).
    `spend` (game_id -> USD, or a function asked for the page's games —
    `UsageLedger.game_spend`) adds a `usd` per row;
    `engine_pin` is the running engine's; `hidden` marks the games `person`
    hid from their public history. `source` is the `games` index or a
    directory to scan. The first page of `page_games`."""
    return page_games(source, limit, live_ids, person, spend, engine_pin, keep, hidden)[0]


def delete_game_dir(data_dir: Path, game_id: str) -> bool:
    """Remove a finished game's directory (logs, decks, event stream)."""
    import shutil

    d = data_dir / game_id
    if not d.is_dir() or not (d / "events.jsonl").exists():
        return False
    shutil.rmtree(d)
    forget_summary(d)
    return True


def forget_summary(game_dir: Path) -> None:
    """Drop the cached summary of a directory that is gone (deleted, evicted)."""
    _CACHE.pop(game_dir / "events.jsonl", None)
