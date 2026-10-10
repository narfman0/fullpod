"""App health for the testing days: what is running, whether anything is
stuck, and the rollups that say whether games are going well — computed
from what already exists (the in-memory games, the persisted event streams,
the pilots' logs, the usage ledger). Nothing here is a new source of truth.

Three views, all owner-only in `app.py`:
  - `health()`      — now: engine JVM, disk, every running game
                      (turn, ages, who it waits on, pilot errors, $), the
                      last server errors. A game is **stuck** when it has
                      been quiet for `FULLPOD_STUCK_S` while nobody human is
                      being waited on (a person thinking is not a bug).
  - `metrics()`     — history by day: games started/finished/aborted/
                      interrupted, time-to-first-decision, LLM call/error
                      counts, invalid-action rate per model, $ per game,
                      cache hit rate; plus the recent games with anomalies.
  - `alerts()`      — the handful of conditions the owner wants a banner for.

Reports ("Report a problem") are documents in the store, apart from the
game they are about (`reports.py`).
"""

from __future__ import annotations

import json
import os
import shutil
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path

from fullpod_server.history import TURN_RE, as_source, list_games, spend_by_game
from fullpod_server.oplog import recent


def stuck_seconds() -> float:
    """Quiet time before a running game counts as stuck (read per call so a
    test can shorten it)."""
    return float(os.environ.get("FULLPOD_STUCK_S", "300"))


SLOW_TTFD_S = 20.0
DISK_LOW_BYTES = 1 << 30

_PILOT_CACHE: dict[Path, tuple[tuple[int, float], dict]] = {}
_PERF_CACHE: dict[Path, tuple[tuple[int, float], dict]] = {}
# A game whose CPUs ran to their think cap this often, or whose snapshot
# write took this long, is an anomaly (docs/app-health.md "Engine perf").
CPU_CAP_HITS_ANOMALY = 3
SLOW_SNAPSHOT_MS = 5_000


def _day(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, UTC).date().isoformat() if ts else None


def _median(xs: list[float]) -> float | None:
    return round(statistics.median(xs), 1) if xs else None


def _p90(xs: list[float]) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return round(s[min(len(s) - 1, int(round(0.9 * (len(s) - 1))))], 1)


# ---- now ----


def game_row(game, now: float | None = None, spend: dict[str, float] | None = None) -> dict:
    """One health row for a live `Game`: derived from its stream (turn, last
    event), its router (who it waits on) and the driver (pilot counters)."""
    now = now or time.time()
    events = game.stream.snapshot()
    turn = 0
    for ev in reversed(events):
        if ev.type == "engine.message":
            m = TURN_RE.match(str(ev.data.get("text", "")))
            if m:
                turn = int(m.group(1))
                break
    last_ts = game.stream.last_ts
    last_age = round(now - last_ts, 1) if last_ts else None
    waiting = sorted({s for s in game.router._seats.values()})
    waiting_human = [s for s in waiting if s in game.human_seats]
    errors = sum(1 for ev in events if ev.type == "error")
    driver = getattr(game.driver, "health", None)
    pilots = driver() if callable(driver) else {}
    labels = {}
    for ev in events:
        if ev.type == "game.created":
            labels = ev.data.get("seat_labels") or {}
            break
    stuck = bool(game.running and last_age is not None and last_age > stuck_seconds() and not waiting_human)
    return {
        "game_id": game.game_id,
        "owner": game.owner,
        "running": game.running,
        "seats": labels,
        "human_seats": list(game.human_seats),
        "connected": {s: n for s, n in game.connections.items() if n},
        "turn": turn,
        "age_s": round(now - game.created_at),
        "last_event_age_s": last_age,
        "events": len(events),
        "waiting_on": waiting,
        "errors": errors,
        "stuck": stuck,
        "stuck_flagged": game.stuck_flagged,
        "usd": round((spend or {}).get(game.game_id, 0.0), 4),
        **pilots,
    }


def health(
    registry, *, engine_info: dict | None, engine_state: str, ledger_rows: list[dict], now: float | None = None
) -> dict:
    now = now or time.time()
    spend = spend_by_game(ledger_rows)
    games = [game_row(g, now, spend) for g in registry.games.values()]
    # `games` and `orphans` are the engine's, as of the last ops tick: anything
    # the JVM still holds beyond what the app knows is a game nobody is playing
    # and nothing will free (the cold path, a table abandoned without the driver
    # getting there). The subtraction belongs to the tick that read both counts
    # together — `SeatEngine.note_orphans`, docs/app-health.md "Orphans" — and
    # no answer from the engine is no comparison, not zero orphans. `games_known`
    # is what the app holds right now.
    engine = {"state": engine_state, "orphans": None, **(engine_info or {}), "games_known": len(games)}
    try:
        du = shutil.disk_usage(registry.data_dir if registry.data_dir.exists() else registry.data_dir.parent)
        disk = {"free_bytes": du.free, "total_bytes": du.total, "low": du.free < DISK_LOW_BYTES}
    except OSError:
        disk = {"free_bytes": None, "total_bytes": None, "low": False}
    return {
        "ts": now,
        "engine": engine,
        "disk": disk,
        "games": games,
        "stuck_seconds": stuck_seconds(),
        "recent_errors": recent.rows(),
        "errors_10m": recent.count_since(now - 600),
    }


# ---- history ----


def pilot_stats(game_dir: Path) -> dict:
    """What the pilots' `<user>_llm.jsonl` logs say about one game: calls,
    errors, invalid actions (a `choose_action` the engine rejected) and the two
    latencies — the LLM round trip and the whole decision the engine waited for
    — per model. Cached per file like `summarize_game`."""
    out: dict = {"models": {}}
    for path in sorted(game_dir.glob("*_llm.jsonl")):
        try:
            st = path.stat()
        except OSError:
            continue
        key = (st.st_size, st.st_mtime)
        cached = _PILOT_CACHE.get(path)
        if cached and cached[0] == key:
            stats = cached[1]
        else:
            stats = _read_pilot_log(path)
            _PILOT_CACHE[path] = (key, stats)
        m = out["models"].setdefault(
            stats["model"], {"calls": 0, "errors": 0, "actions": 0, "invalid": 0, "latency_ms": [], "decision_ms": []}
        )
        for k in ("calls", "errors", "actions", "invalid"):
            m[k] += stats[k]
        m["latency_ms"] += stats["latency_ms"]
        m["decision_ms"] += stats["decision_ms"]
    return out


def _read_pilot_log(path: Path) -> dict:
    """One seat's log. `llm_ms` and `decision_ms` are written by the pilot
    (`pilot.PilotLog`); a log from before they were is still read the old way —
    the gap between the previous line and an `llm_response` is the round trip,
    and it has no decision clock at all."""
    model = "unknown"
    calls = errors = actions = invalid = 0
    latency: list[float] = []
    decisions: list[float] = []
    prev_ts: float | None = None
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            t = r.get("type")
            ts = _iso_ts(r.get("ts"))
            if t == "game_start":
                model = str(r.get("model") or model)
            elif t == "llm_response":
                calls += 1
                if isinstance(r.get("llm_ms"), int | float):
                    latency.append(float(r["llm_ms"]))
                elif ts is not None and prev_ts is not None:
                    latency.append(round((ts - prev_ts) * 1000))
            elif t == "llm_error":
                errors += 1
            elif t == "tool_call" and r.get("tool") == "choose_action":
                actions += 1
                if isinstance(r.get("decision_ms"), int | float):
                    decisions.append(float(r["decision_ms"]))
                res = r.get("result")
                try:
                    parsed = json.loads(res) if isinstance(res, str) else res
                except ValueError:
                    parsed = None
                if isinstance(parsed, dict) and parsed.get("error"):
                    invalid += 1
            if ts is not None:
                prev_ts = ts
    return {
        "model": model,
        "calls": calls,
        "errors": errors,
        "actions": actions,
        "invalid": invalid,
        "latency_ms": latency,
        "decision_ms": decisions,
    }


def perf_records(events) -> list[dict]:
    """Every record of a game's `engine.perf` events, oldest first
    (docs/engine.md "Perf records"). `events` are stream dicts."""
    out: list[dict] = []
    for e in events:
        if e.get("type") != "engine.perf":
            continue
        for r in (e.get("data") or {}).get("records") or []:
            if isinstance(r, dict):
                out.append(r)
    return out


def perf_rollup(records: list[dict]) -> dict:
    """What the engine's perf records say about one game: the CPU thinks
    (count, p50/p90/max ms, how many ran to their cap; memo passes counted
    apart), the CPU windows (the CPU seats' decision clock), the table windows
    (all the CPUs' thinking between two answers a person gave), the snapshot
    writes (p50/max ms, max MB, aborted) and the time answers waited on the
    lock; per seat too."""

    def ms_of(kind: str) -> list[float]:
        return [float(r["ms"]) for r in records if r.get("kind") == kind and isinstance(r.get("ms"), int | float)]

    # A think passed from the CPU's memo (the same trigger it just passed on,
    # `memo: true`, 0 ms) is counted, not timed: the percentiles are the simulations'.
    memos = sum(1 for r in records if r.get("kind") == "cpu_think" and r.get("memo"))
    thinks = [
        r
        for r in records
        if r.get("kind") == "cpu_think" and not r.get("memo") and isinstance(r.get("ms"), int | float)
    ]
    windows = ms_of("cpu_window")
    # All the CPUs' thinking between two answers a person gave: what the window ceiling bounds.
    table = ms_of("table_window")
    snaps = [r for r in records if r.get("kind") == "snapshot"]
    written = [r for r in snaps if isinstance(r.get("ms"), int | float) and not r.get("aborted") and not r.get("error")]
    blocked = ms_of("answer_blocked")
    think_ms = [float(r["ms"]) for r in thinks]
    by_seat: dict[str, dict] = {}
    for r in thinks:
        b = by_seat.setdefault(str(r.get("seat")), {"thinks": 0, "timeouts": 0, "think_ms": []})
        b["thinks"] += 1
        b["timeouts"] += 1 if r.get("timed_out") else 0
        b["think_ms"].append(float(r["ms"]))
    return {
        "thinks": len(thinks),
        "memos": memos,
        "think_ms": think_ms,
        "think_p50_ms": _median(think_ms),
        "think_p90_ms": _p90(think_ms),
        "think_max_ms": max(think_ms) if think_ms else None,
        "timeouts": sum(1 for r in thinks if r.get("timed_out")),
        "window_ms": windows,
        "window_p50_ms": _median(windows),
        "window_max_ms": max(windows) if windows else None,
        "table_window_p90_ms": _p90(table),
        "table_window_max_ms": max(table) if table else None,
        "snapshots": len(written),
        "snapshots_aborted": sum(1 for r in snaps if r.get("aborted")),
        "snapshot_p50_ms": _median([float(r["ms"]) for r in written]),
        "snapshot_max_ms": max((float(r["ms"]) for r in written), default=None),
        "snapshot_max_mb": max((round(float(r.get("bytes") or 0) / 1e6, 2) for r in written), default=None),
        "answer_blocked_ms": round(sum(blocked)),
        "by_seat": {
            seat: {
                "thinks": b["thinks"],
                "timeouts": b["timeouts"],
                "think_p50_ms": _median(b["think_ms"]),
                "think_p90_ms": _p90(b["think_ms"]),
                "think_max_ms": max(b["think_ms"]),
            }
            for seat, b in sorted(by_seat.items())
        },
    }


def perf_stats(game_dir: Path) -> dict:
    """`perf_rollup` of one game's stream, cached per file like `pilot_stats`."""
    path = game_dir / "events.jsonl"
    try:
        st = path.stat()
    except OSError:
        return perf_rollup([])
    key = (st.st_size, st.st_mtime)
    cached = _PERF_CACHE.get(path)
    if cached and cached[0] == key:
        return cached[1]
    events = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if '"engine.perf"' not in line:
                continue
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
    stats = perf_rollup(perf_records(events))
    _PERF_CACHE[path] = (key, stats)
    return stats


def _iso_ts(s) -> float | None:
    if not isinstance(s, str):
        return None
    try:
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None


def metrics(
    games_source, ledger_rows: list[dict], *, live_ids: set[str], days: int = 14, now: float | None = None
) -> dict:
    """Rollups by UTC day over the last `days` days of games, plus the recent
    games with anomalies (interrupted, LLM errors, slow start, engine errors).
    The games are the `games` index's rows (or a directory to scan, in a
    test), and each game's pilot and perf numbers the stats row written
    beside it when it stopped (`GamesIndex.stats`); only a running game's
    are read from its directory. No game is fetched from the bucket."""
    now = now or time.time()
    since = now - days * 86400
    spend = spend_by_game(ledger_rows)
    source = as_source(games_source)
    games = [
        g for g in list_games(source, limit=10_000, live_ids=live_ids, spend=spend) if (g.get("started") or 0) >= since
    ]
    stats = source.stats({g["game_id"] for g in games}, live_ids)
    no_stats = {"pilot": {"models": {}}, "perf": perf_rollup([])}
    by_day: dict[str, dict] = {}
    by_model: dict[str, dict] = {}
    anomalies: list[dict] = []

    def day_bucket(d: str) -> dict:
        return by_day.setdefault(
            d,
            {
                "date": d,
                "started": 0,
                "finished": 0,
                "aborted": 0,
                "interrupted": 0,
                "stuck": 0,
                # Resume (docs/save-resume.md phase 6): how often a paused game
                # came back — from the engine's saved board or by replaying its
                # record ("Snapshots") — and how often the replay diverged instead.
                "resumed": 0,
                "resumed_snapshot": 0,
                "resumed_replay": 0,
                "diverged": 0,
                # Replays across an engine pin (#21), and how many of those
                # games diverged after one.
                "resumed_cross_pin": 0,
                "cross_pin_diverged": 0,
                "ttfd": [],
                "usd": 0.0,
                "llm_calls": 0,
                "llm_errors": 0,
                "actions": 0,
                "invalid": 0,
                "latency_ms": [],
                "decision_ms": [],
            },
        )

    for g in games:
        d = _day(g["started"])
        if d is None:
            continue
        b = day_bucket(d)
        b["started"] += 1
        interrupted = not g["finished"] and not g["live"]
        if g["aborted"]:
            b["aborted"] += 1
        elif g["finished"]:
            b["finished"] += 1
        elif interrupted:
            b["interrupted"] += 1
        if g.get("stuck"):
            b["stuck"] += 1
        resumes = int(g.get("resumes") or 0)
        from_board = min(resumes, int(g.get("snapshot_resumes") or 0))
        b["resumed"] += resumes
        b["resumed_snapshot"] += from_board
        b["resumed_replay"] += resumes - from_board
        if g.get("diverged"):
            b["diverged"] += 1
        b["resumed_cross_pin"] += int(g.get("pin_crossings") or 0)
        if g.get("crossed_diverged"):
            b["cross_pin_diverged"] += 1
        if g.get("ttfd") is not None:
            b["ttfd"].append(g["ttfd"])
        b["usd"] += g.get("usd") or 0.0
        ps = stats.get(g["game_id"], no_stats)["pilot"]
        for model, m in ps["models"].items():
            b["llm_calls"] += m["calls"]
            b["llm_errors"] += m["errors"]
            b["actions"] += m["actions"]
            b["invalid"] += m["invalid"]
            b["latency_ms"] += m["latency_ms"]
            b["decision_ms"] += m["decision_ms"]
            bm = by_model.setdefault(
                model, {"calls": 0, "errors": 0, "actions": 0, "invalid": 0, "latency_ms": [], "decision_ms": []}
            )
            for k in ("calls", "errors", "actions", "invalid"):
                bm[k] += m[k]
            bm["latency_ms"] += m["latency_ms"]
            bm["decision_ms"] += m["decision_ms"]
        # The XMage CPUs' clock, next to the pilots' (docs/app-health.md
        # "Engine perf"): a think is a call, a window is a decision.
        perf = stats.get(g["game_id"], no_stats)["perf"]
        if perf["thinks"] or perf["window_ms"]:
            bm = by_model.setdefault(
                "xmage-cpu",
                {
                    "calls": 0,
                    "errors": 0,
                    "actions": 0,
                    "invalid": 0,
                    "latency_ms": [],
                    "decision_ms": [],
                    "timeouts": 0,
                },
            )
            bm["calls"] += perf["thinks"]
            bm["actions"] += len(perf["window_ms"])
            bm["latency_ms"] += perf["think_ms"]
            bm["decision_ms"] += perf["window_ms"]
            bm["timeouts"] = bm.get("timeouts", 0) + perf["timeouts"]
        reasons = []
        if perf["timeouts"] >= CPU_CAP_HITS_ANOMALY:
            reasons.append(f"CPU thinks hit the cap {perf['timeouts']} times")
        if (perf["snapshot_max_ms"] or 0) > SLOW_SNAPSHOT_MS:
            reasons.append(f"snapshot write {perf['snapshot_max_ms'] / 1000:.0f}s")
        if interrupted:
            reasons.append("interrupted")
        if g.get("stuck"):
            reasons.append("stuck")
        if g.get("diverged"):
            reasons.append("resume diverged")
        if g.get("llm_errors"):
            reasons.append(f"{g['llm_errors']} LLM error{'s' if g['llm_errors'] > 1 else ''}")
        if g.get("ttfd") is not None and g["ttfd"] > SLOW_TTFD_S:
            reasons.append(f"slow start ({g['ttfd']:.0f}s)")
        other_errors = (g.get("errors") or 0) - (g.get("llm_errors") or 0)
        if other_errors > 0:
            reasons.append(f"{other_errors} error{'s' if other_errors > 1 else ''}")
        if reasons:
            anomalies.append({**g, "reasons": reasons})

    def finish(b: dict) -> dict:
        n = b["started"]
        return {
            **{k: v for k, v in b.items() if k not in ("ttfd", "latency_ms", "decision_ms")},
            "usd": round(b["usd"], 4),
            "usd_per_game": round(b["usd"] / n, 4) if n else None,
            "ttfd_median_s": _median(b["ttfd"]),
            "ttfd_p90_s": _p90(b["ttfd"]),
            "latency_median_ms": _median(b["latency_ms"]),
            "decision_median_ms": _median(b["decision_ms"]),
            "llm_error_rate": round(b["llm_errors"] / b["llm_calls"], 4) if b["llm_calls"] else None,
            "invalid_rate": round(b["invalid"] / b["actions"], 4) if b["actions"] else None,
        }

    return {
        "since": since,
        "days": [finish(by_day[d]) for d in sorted(by_day, reverse=True)],
        "by_model": {
            model: {
                "calls": m["calls"],
                "errors": m["errors"],
                "actions": m["actions"],
                "invalid": m["invalid"],
                "invalid_rate": round(m["invalid"] / m["actions"], 4) if m["actions"] else None,
                "latency_median_ms": _median(m["latency_ms"]),
                "decision_median_ms": _median(m["decision_ms"]),
                "decision_p90_ms": _p90(m["decision_ms"]),
                **({"timeouts": m["timeouts"]} if "timeouts" in m else {}),
            }
            for model, m in sorted(by_model.items())
            if m["calls"] or m["actions"]  # an empty pilot log has no model line
        },
        "anomalies": anomalies[:50],
        "games": len(games),
    }


def digest_text(m: dict, usage: dict, now_alerts: list[dict] | None = None) -> str:
    """The daily digest: yesterday and today from `metrics()`, plain text, and
    whatever `alerts()` says is wrong right now — the digest and the lobby
    banner are the alerting (docs/app-health.md), so a condition the owner
    would only see by opening Admin (orphaned engine games) belongs in it."""
    lines = [f"Full Pod daily digest — {datetime.now(UTC).date().isoformat()}", ""]
    for d in m["days"][:2]:
        lines.append(
            f"{d['date']}: {d['started']} started, {d['finished']} finished, {d['aborted']} aborted, "
            f"{d['interrupted']} interrupted, {d['stuck']} stuck"
            + (
                f", {d['resumed']} resumed ({d['resumed_snapshot']} from the saved board, "
                f"{d['resumed_replay']} replayed, {d['diverged']} diverged"
                + (
                    f"; {d['resumed_cross_pin']} across an engine update, {d['cross_pin_diverged']} of them diverged"
                    if d["resumed_cross_pin"]
                    else ""
                )
                + ")"
                if d["resumed"] or d["diverged"]
                else ""
            )
            + f"; ${d['usd']:.2f}"
            + (f" (${d['usd_per_game']:.2f}/game)" if d["usd_per_game"] is not None else "")
            + (f"; TTFD median {d['ttfd_median_s']}s p90 {d['ttfd_p90_s']}s" if d["ttfd_median_s"] is not None else "")
            + (f"; LLM errors {d['llm_errors']}/{d['llm_calls']}" if d["llm_calls"] else "")
            + (f"; invalid actions {d['invalid']}/{d['actions']}" if d["actions"] else "")
        )
    if not m["days"]:
        lines.append("No games in the window.")
    for model, bm in m["by_model"].items():
        rate = f"{bm['invalid_rate'] * 100:.1f}%" if bm["invalid_rate"] is not None else "n/a"
        lat = f"{bm['latency_median_ms'] / 1000:.1f}s" if bm["latency_median_ms"] is not None else "n/a"
        # Two clocks: what the model took, and what the engine waited for.
        dec = f", median decision {bm['decision_median_ms'] / 1000:.1f}s" if bm.get("decision_median_ms") else ""
        lines.append(f"{model}: {bm['calls']} calls, invalid-action rate {rate}, median latency {lat}{dec}")
    lines.append(
        f"Spend: today ${usage.get('today_usd', 0):.2f}, month ${usage.get('month_usd', 0):.2f}"
        + (f", budget ${usage['daily_budget_usd']:.2f}/day" if usage.get("daily_budget_usd") else "")
    )
    # What we owe people, next to what we spent (docs/credits.md): credit
    # granted and not yet used is a promise we have to be able to keep.
    lines.append(f"Credit outstanding: ${usage.get('credit_liability_usd', 0):.2f}")
    if now_alerts:
        lines.append("")
        lines.append("Alerts right now:")
        lines += [f"  [{a['level']}] {a['text']}" for a in now_alerts]
    if m["anomalies"]:
        lines.append("")
        lines.append("Games with anomalies:")
        for g in m["anomalies"][:10]:
            lines.append(f"  {g['game_id']}: {', '.join(g['reasons'])}")
    return "\n".join(lines)


def digest_news(now_alerts: list[dict], anomalies: list[dict], last: dict) -> tuple[bool, dict]:
    """Whether today's digest has anything to say, and what to remember for
    tomorrow's (owner decision, 2026-10-10: the digest goes out only when
    something broke; a quiet day sends nothing — Admin Health still has the
    numbers). It says something when an error-level alert is up — every day
    it stays up, since an engine that is still down is still news — or a
    warning that wasn't in the last digest sent (by key and text, so a count
    that moves is new), or a game with anomalies that no earlier digest
    named. `last` is the stored record of what the last digest carried."""
    seen_games = set(last.get("games") or [])
    seen_warns = {tuple(w) for w in last.get("warns") or []}
    warns = [(a["key"], a["text"]) for a in now_alerts if a["level"] != "error"]
    new_games = [g["game_id"] for g in anomalies if g["game_id"] not in seen_games]
    send = any(a["level"] == "error" for a in now_alerts) or any(w not in seen_warns for w in warns) or bool(new_games)
    # Games are remembered across quiet days too (a game named once is never
    # named again). Warnings are the ones up now: on a quiet day every one of
    # them was already carried, and one that cleared is dropped, so it is
    # news again if it comes back.
    remember = {
        "games": (list(seen_games) + new_games)[-500:],
        "warns": [list(w) for w in warns],
    }
    return send, remember


# ---- alerts ----


def alerts(h: dict, usage: dict) -> list[dict]:
    """Owner banner conditions, worst first. Each: {key, level, text}."""
    out: list[dict] = []
    eng = h["engine"]
    if eng["state"] == "down":
        out.append(
            {"key": "engine_down", "level": "error", "text": "The game engine is down — the watchdog is restarting it"}
        )
    if eng.get("restarts"):
        out.append(
            {
                "key": "engine_restarted",
                "level": "warn",
                "text": f"The engine has been restarted {eng['restarts']}× since boot",
            }
        )
    stuck = [g for g in h["games"] if g["stuck"]]
    if stuck:
        out.append(
            {
                "key": "stuck",
                "level": "error",
                "text": f"{len(stuck)} game{'s' if len(stuck) > 1 else ''} stuck (quiet for over {int(h['stuck_seconds'] // 60)} min)",
            }
        )
    orphans = eng.get("orphans")
    if orphans:
        out.append(
            {
                "key": "orphans",
                "level": "warn",
                "text": f"{orphans} game{'s' if orphans > 1 else ''} left on the engine that the app has let go of",
            }
        )
    if h["disk"].get("low"):
        free = (h["disk"].get("free_bytes") or 0) / (1 << 30)
        out.append({"key": "disk_low", "level": "error", "text": f"Disk is nearly full ({free:.1f} GB free)"})
    if usage.get("over_budget"):
        out.append(
            {"key": "budget", "level": "error", "text": "Daily budget reached — new LLM games wait until tomorrow"}
        )
    elif usage.get("budget_warning"):
        out.append(
            {
                "key": "budget",
                "level": "warn",
                "text": f"Daily budget 80% used (${usage.get('today_usd', 0):.2f} of ${usage.get('daily_budget_usd') or 0:.2f})",
            }
        )
    errs = h.get("errors_10m") or 0
    if errs >= 5:
        out.append({"key": "errors", "level": "warn", "text": f"{errs} server warnings/errors in the last 10 min"})
    return out
