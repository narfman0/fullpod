"""App health for the testing days: what is running, whether anything is
stuck, and the rollups that say whether games are going well — computed
from what already exists (the in-memory games, the persisted event streams,
the pilots' logs, the usage ledger). Nothing here is a new source of truth.

Three views, all owner-only in `app.py`:
  - `health()`      — now: engine JVM, warm pool, disk, every running game
                      (turn, ages, who it waits on, pilot errors, $), the
                      last server errors. A game is **stuck** when it has
                      been quiet for `FULLPOD_STUCK_S` while nobody human is
                      being waited on (a person thinking is not a bug).
  - `metrics()`     — history by day: games started/finished/aborted/
                      interrupted, time-to-first-decision, LLM call/error
                      counts, invalid-action rate per model, $ per game,
                      cache hit rate; plus the recent games with anomalies.
  - `alerts()`      — the handful of conditions the owner wants a banner for.

Reports ("Report a problem") live next to the game they are about:
`<game_dir>/reports/<id>.json` with the last events and the pending decision.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import statistics
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from fullpod_server.history import TURN_RE, list_games, spend_by_game
from fullpod_server.oplog import recent


def stuck_seconds() -> float:
    """Quiet time before a running game counts as stuck (read per call so a
    test can shorten it)."""
    return float(os.environ.get("FULLPOD_STUCK_S", "300"))


STARVED_WINDOW_S = 15 * 60
SLOW_TTFD_S = 20.0
DISK_LOW_BYTES = 1 << 30

_PILOT_CACHE: dict[Path, tuple[tuple[int, float], dict]] = {}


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
    try:
        du = shutil.disk_usage(registry.data_dir if registry.data_dir.exists() else registry.data_dir.parent)
        disk = {"free_bytes": du.free, "total_bytes": du.total, "low": du.free < DISK_LOW_BYTES}
    except OSError:
        disk = {"free_bytes": None, "total_bytes": None, "low": False}
    pool = (engine_info or {}).get("pool") or None
    starved = bool(pool and pool.get("last_cold_spawn") and now - pool["last_cold_spawn"] < STARVED_WINDOW_S)
    return {
        "ts": now,
        "engine": {"state": engine_state, **(engine_info or {})},
        "pool_starved": starved,
        "disk": disk,
        "games": games,
        "stuck_seconds": stuck_seconds(),
        "recent_errors": recent.rows(),
        "errors_10m": recent.count_since(now - 600),
    }


# ---- history ----


def pilot_stats(game_dir: Path) -> dict:
    """What the pilots' `<user>_llm.jsonl` logs say about one game: calls,
    errors, invalid actions (a `choose_action` the engine rejected) and LLM
    latency, per model. Cached per file like `summarize_game`."""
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
            stats["model"], {"calls": 0, "errors": 0, "actions": 0, "invalid": 0, "latency_ms": []}
        )
        for k in ("calls", "errors", "actions", "invalid"):
            m[k] += stats[k]
        m["latency_ms"] += stats["latency_ms"]
    return out


def _read_pilot_log(path: Path) -> dict:
    model = "unknown"
    calls = errors = actions = invalid = 0
    latency: list[float] = []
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
                if ts is not None and prev_ts is not None:
                    latency.append(round((ts - prev_ts) * 1000))
            elif t == "llm_error":
                errors += 1
            elif t == "tool_call" and r.get("tool") == "choose_action":
                actions += 1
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
    }


def _iso_ts(s) -> float | None:
    if not isinstance(s, str):
        return None
    try:
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None


def metrics(
    data_dir: Path, ledger_rows: list[dict], *, live_ids: set[str], days: int = 14, now: float | None = None
) -> dict:
    """Rollups by UTC day over the last `days` days of games, plus the recent
    games with anomalies (interrupted, LLM errors, slow start, engine errors)."""
    now = now or time.time()
    since = now - days * 86400
    spend = spend_by_game(ledger_rows)
    games = [
        g
        for g in list_games(data_dir, limit=10_000, live_ids=live_ids, spend=spend)
        if (g.get("started") or 0) >= since
    ]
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
                # came back, and how often the replay diverged instead.
                "resumed": 0,
                "diverged": 0,
                "ttfd": [],
                "usd": 0.0,
                "llm_calls": 0,
                "llm_errors": 0,
                "actions": 0,
                "invalid": 0,
                "latency_ms": [],
                "prompt_tokens": 0,
                "cached_tokens": 0,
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
        b["resumed"] += int(g.get("resumes") or 0)
        if g.get("diverged"):
            b["diverged"] += 1
        if g.get("ttfd") is not None:
            b["ttfd"].append(g["ttfd"])
        b["usd"] += g.get("usd") or 0.0
        ps = pilot_stats(data_dir / g["game_id"])
        for model, m in ps["models"].items():
            b["llm_calls"] += m["calls"]
            b["llm_errors"] += m["errors"]
            b["actions"] += m["actions"]
            b["invalid"] += m["invalid"]
            b["latency_ms"] += m["latency_ms"]
            bm = by_model.setdefault(model, {"calls": 0, "errors": 0, "actions": 0, "invalid": 0, "latency_ms": []})
            for k in ("calls", "errors", "actions", "invalid"):
                bm[k] += m[k]
            bm["latency_ms"] += m["latency_ms"]
        reasons = []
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

    for r in ledger_rows:
        if r.get("kind") != "pilot" or (r.get("ts") or 0) < since:
            continue
        d = _day(r["ts"])
        if d is None:
            continue
        b = day_bucket(d)
        b["prompt_tokens"] += int(r.get("input_tokens") or 0) + int(r.get("cache_read") or 0)
        b["cached_tokens"] += int(r.get("cache_read") or 0)

    def finish(b: dict) -> dict:
        n = b["started"]
        return {
            **{k: v for k, v in b.items() if k not in ("ttfd", "latency_ms", "prompt_tokens", "cached_tokens")},
            "usd": round(b["usd"], 4),
            "usd_per_game": round(b["usd"] / n, 4) if n else None,
            "ttfd_median_s": _median(b["ttfd"]),
            "ttfd_p90_s": _p90(b["ttfd"]),
            "latency_median_ms": _median(b["latency_ms"]),
            "llm_error_rate": round(b["llm_errors"] / b["llm_calls"], 4) if b["llm_calls"] else None,
            "invalid_rate": round(b["invalid"] / b["actions"], 4) if b["actions"] else None,
            "cache_hit_rate": round(b["cached_tokens"] / b["prompt_tokens"], 3) if b["prompt_tokens"] else None,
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
            }
            for model, m in sorted(by_model.items())
            if m["calls"] or m["actions"]  # an empty pilot log has no model line
        },
        "anomalies": anomalies[:50],
        "games": len(games),
    }


def digest_text(m: dict, usage: dict) -> str:
    """The daily digest: yesterday and today from `metrics()`, plain text."""
    lines = [f"Full Pod daily digest — {datetime.now(UTC).date().isoformat()}", ""]
    for d in m["days"][:2]:
        lines.append(
            f"{d['date']}: {d['started']} started, {d['finished']} finished, {d['aborted']} aborted, "
            f"{d['interrupted']} interrupted, {d['stuck']} stuck"
            + (f", {d['resumed']} resumed ({d['diverged']} diverged)" if d["resumed"] or d["diverged"] else "")
            + f"; ${d['usd']:.2f}"
            + (f" (${d['usd_per_game']:.2f}/game)" if d["usd_per_game"] is not None else "")
            + (f"; TTFD median {d['ttfd_median_s']}s p90 {d['ttfd_p90_s']}s" if d["ttfd_median_s"] is not None else "")
            + (f"; LLM errors {d['llm_errors']}/{d['llm_calls']}" if d["llm_calls"] else "")
            + (f"; invalid actions {d['invalid']}/{d['actions']}" if d["actions"] else "")
            + (f"; cache {d['cache_hit_rate'] * 100:.0f}%" if d["cache_hit_rate"] is not None else "")
        )
    if not m["days"]:
        lines.append("No games in the window.")
    for model, bm in m["by_model"].items():
        rate = f"{bm['invalid_rate'] * 100:.1f}%" if bm["invalid_rate"] is not None else "n/a"
        lat = f"{bm['latency_median_ms'] / 1000:.1f}s" if bm["latency_median_ms"] is not None else "n/a"
        lines.append(f"{model}: {bm['calls']} calls, invalid-action rate {rate}, median latency {lat}")
    lines.append(
        f"Spend: today ${usage.get('today_usd', 0):.2f}, month ${usage.get('month_usd', 0):.2f}"
        + (f", budget ${usage['daily_budget_usd']:.2f}/day" if usage.get("daily_budget_usd") else "")
    )
    if m["anomalies"]:
        lines.append("")
        lines.append("Games with anomalies:")
        for g in m["anomalies"][:10]:
            lines.append(f"  {g['game_id']}: {', '.join(g['reasons'])}")
    return "\n".join(lines)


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
    if h.get("pool_starved"):
        out.append(
            {
                "key": "pool_starved",
                "level": "warn",
                "text": "The warm pool ran dry — a game had to cold-start its engine processes",
            }
        )
    if h["disk"].get("low"):
        free = (h["disk"].get("free_bytes") or 0) / (1 << 30)
        out.append({"key": "disk_low", "level": "error", "text": f"Disk is nearly full ({free:.1f} GB free)"})
    if usage.get("cache_warning"):
        out.append(
            {
                "key": "cache",
                "level": "warn",
                "text": f"Prompt cache hit rate regressed to {(usage.get('cache_hit_rate') or 0) * 100:.0f}%",
            }
        )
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


# ---- problem reports ----

REPORT_CATEGORIES = ("rules", "ui", "opponent", "stuck", "idea")
REPORT_ID_RE = re.compile(r"[0-9a-f]{10}")


def save_report(
    data_dir: Path,
    *,
    game_id: str | None,
    user: str,
    seat: str | None,
    note: str,
    events: list[dict],
    pending: list[dict],
    client: str,
    expected: str = "",
    category: str = "",
    cards: list[str] | None = None,
    step: dict | None = None,
    provenance: dict | None = None,
    console: list[str] | None = None,
) -> dict:
    """Persist one report at the data root, where it outlives the game's logs.

    `step` is where the reporter was (event seq, pending request, turn/phase)
    — the replay-at-step link every reader opens first; `provenance` is what
    a reproduction needs (seed, engine pin, decklists). No lifecycle yet:
    that is the queue API (TODO), and nothing here presumes it."""
    rid = uuid.uuid4().hex[:10]
    rec = {
        "id": rid,
        "ts": time.time(),
        "game_id": game_id,
        "user": user,
        "seat": seat,
        "category": category if category in REPORT_CATEGORIES else "",
        "note": note[:2000],
        "expected": expected[:2000],
        "cards": [str(c)[:80] for c in (cards or [])][:20],
        "step": step or {},
        "client": client[:300],
        "console": [str(line)[:500] for line in (console or [])][-40:],
        "pending": pending,
        "events": events,
        "provenance": provenance or {},
    }
    d = data_dir / "reports"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{rid}.json").write_text(json.dumps(rec, separators=(",", ":")), encoding="utf-8")
    return rec


def report_step(payload: dict) -> dict:
    """The reporter's position, from what the client sends: the event seq it
    was showing, the decision it was on, and the turn/phase parsed from the
    decision's context. Anything missing is simply absent."""
    from fullpod_server.bridge_protocol import parse_context

    step: dict = {}
    seq = payload.get("event_seq")
    if isinstance(seq, int) and seq >= 0:
        step["event_seq"] = seq
    for key in ("request_id", "kind", "context"):
        val = payload.get(key)
        if isinstance(val, str) and val:
            step[key] = val[:200]
    if step.get("context"):
        ctx = parse_context(step["context"])
        if ctx["turn"] is not None:
            step["turn"] = ctx["turn"]
            step["phase"] = ctx["step"]
    return step


def report_provenance(events: list[dict], game_dir: Path | None) -> dict:
    """What a reproduction needs, copied at report time: the game.created
    record (seed, engine pin, seats, deck hashes), the decks by seat, and the
    decklists the engine loaded (the .dck files in the game dir)."""
    created = next((e.get("data") for e in events if e.get("type") == "game.created"), None) or {}
    decks = {e.get("seat"): e.get("data") for e in events if e.get("type") == "seat.joined"}
    out: dict = {"created": created, "decks": decks}
    if game_dir is not None and game_dir.is_dir():
        lists: dict[str, list[str]] = {}
        for f in sorted(game_dir.glob("*.dck")):
            try:
                lists[f.name] = f.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
        out["decklists"] = lists
    return out


def _report_files(data_dir: Path) -> list[Path]:
    # Reports at the root, plus the ones older versions kept under the game.
    return [*data_dir.glob("reports/*.json"), *data_dir.glob("*/reports/*.json")]


_LIST_OMIT = ("events", "pending", "provenance", "console")


def list_reports(data_dir: Path, limit: int = 100) -> list[dict]:
    """Newest first, without the event payload (fetch one for that)."""
    rows: list[dict] = []
    if not data_dir.exists():
        return rows
    for f in _report_files(data_dir):
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows.append({k: v for k, v in rec.items() if k not in _LIST_OMIT} | {"events": len(rec.get("events") or [])})
    rows.sort(key=lambda r: r.get("ts") or 0, reverse=True)
    return rows[:limit]


def load_report(data_dir: Path, report_id: str, game_id: str | None = None) -> dict | None:
    if not REPORT_ID_RE.fullmatch(report_id):
        return None
    candidates = [data_dir / "reports" / f"{report_id}.json"]
    if game_id and re.fullmatch(r"[0-9a-f]{12}", game_id):
        candidates.append(data_dir / game_id / "reports" / f"{report_id}.json")
    for f in candidates:
        if f.is_file():
            try:
                return json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
    return None


def sweep_reports(data_dir: Path, keep_days: int, now: float | None = None) -> int:
    """Delete reports older than `keep_days`. Until reports have a lifecycle,
    age since filing is the only clock; returns how many were removed."""
    if keep_days <= 0:
        return 0
    cutoff = (now if now is not None else time.time()) - keep_days * 86400
    removed = 0
    for f in _report_files(data_dir):
        try:
            ts = json.loads(f.read_text(encoding="utf-8")).get("ts") or f.stat().st_mtime
            if ts < cutoff:
                f.unlink()
                removed += 1
        except (OSError, ValueError):
            continue
    return removed
