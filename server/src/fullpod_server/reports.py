"""Problem reports: capture, storage, and a lifecycle the app keeps but never
drives (docs/app-health.md "Report a problem", TODO "Feedback queue").

A report is a JSON file at `<data_root>/reports/<id>.json`: what the reporter
said, where they were (the step), the events window, the pending decision and
the game's provenance — plus `state`, `labels`, `external_ref`, a `notes[]`
log and a `history[]` of state changes. Something outside the app (an agent
workflow, a person with curl) works the queue through the API; the app
validates transitions, timestamps them, and tells the reporter. Nothing here
interprets a note or decides what a report means.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from pathlib import Path

from fullpod_server.health import perf_records, perf_rollup
from fullpod_server.oplog import log_event

logger = logging.getLogger(__name__)

REPORT_CATEGORIES = ("rules", "ui", "opponent", "stuck", "idea")
REPORT_ID_RE = re.compile(r"[0-9a-f]{10}")

# The lifecycle (user decision 2026-09-16: "a combo box — no status, in
# progress, closed"). `new` = no status; `in_progress`; `closed` = done for
# ever — it leaves every list and is swept after the retention window. Any
# change is allowed (it is a dropdown); the notes log is "what was done".
STATES = ("new", "in_progress", "closed")
CLOSED = frozenset({"closed"})
# States from the first version of the lifecycle, read as today's three.
_LEGACY_STATES = {
    "triaged": "new",
    "approved": "in_progress",
    "on_dev": "in_progress",
    "fixed": "closed",
    "not_a_bug": "closed",
    "duplicate": "closed",
}
# States the reporter hears about (an email, when mail is configured).
NOTIFY_REPORTER = frozenset({"closed"})

_lock = threading.Lock()


# ---- capture ----


def save_report(
    data_dir: Path,
    *,
    game_id: str | None,
    user_id: str,
    reporter: str,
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
    perf: dict | None = None,
) -> dict:
    """Persist one report at the data root, where it outlives the game's logs.

    `step` is where the reporter was (event seq, pending request, turn/phase)
    — the replay-at-step link every reader opens first; `provenance` is what
    a reproduction needs (seed, engine pin, decklists). `reporter` is a
    display name: the record never carries an email."""
    rid = uuid.uuid4().hex[:10]
    now = time.time()
    rec = {
        "id": rid,
        "ts": now,
        "game_id": game_id,
        "links": report_links(game_id, seat, step or {}),
        "user_id": user_id,
        "reporter": reporter,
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
        **({"perf": perf} if perf else {}),
        "state": "new",
        "ship": False,
        "labels": [],
        "external_ref": "",
        "notes": [],
        "history": [{"ts": now, "by": user_id, "from": None, "to": "new"}],
        "updated": now,
    }
    _write(data_dir, rec)
    return rec


def report_links(game_id: str | None, seat: str | None, step: dict) -> dict:
    """Where to look, spelled out on the record so a consumer composes
    nothing: the replay at the step (from the reporter's seat), the full
    event stream, and the game dir holding the engine record a seed-based
    resume feeds (docs/save-resume.md). Relative to the host."""
    if not game_id:
        return {}
    at = step.get("event_seq")
    q = "" if at is None else f"?at={at}" + (f"&pov={seat}" if seat else "")
    return {
        "replay": f"/#replay/{game_id}{q}",
        "events": f"/api/games/{game_id}/events",
        "game": f"/api/games/{game_id}",
        "game_dir": f"<data_root>/{game_id}",
        "engine_record": f"<data_root>/{game_id}/server_game_events.jsonl",
    }


def open_report_games(data_dir: Path) -> set[str]:
    """Games an open report points at: their directories are what a
    reproduction needs, so they are kept until the report closes."""
    out: set[str] = set()
    for f in _report_files(data_dir):
        rec = _read(f)
        if rec is not None and rec.get("game_id") and rec.get("state") not in ("fixed", "not_a_bug", "duplicate"):
            out.add(str(rec["game_id"]))
    return out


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


# The stream's engine timings (docs/engine.md "Perf records"): kept out of a
# report's events window, captured in its `perf` field instead.
PERF_TYPES = frozenset({"engine.perf", "engine.busy"})


def report_perf(events: list[dict]) -> dict | None:
    """What made this game wait, up to the reported step: the last 100 perf
    records and the rollup per game and per CPU seat (`health.perf_rollup`).
    None when the stream has none (an older game, no CPU and no snapshot)."""
    records = perf_records(events)
    if not records:
        return None
    rollup = {k: v for k, v in perf_rollup(records).items() if k not in ("think_ms", "window_ms")}
    busy = next((e.get("data") for e in reversed(events) if e.get("type") == "engine.busy"), None)
    return {"records": records[-100:], "rollup": rollup, **({"busy": busy} if busy else {})}


# ---- storage ----


def _path(data_dir: Path, report_id: str) -> Path:
    return data_dir / "reports" / f"{report_id}.json"


def _write(data_dir: Path, rec: dict) -> None:
    d = data_dir / "reports"
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f".{rec['id']}.tmp"
    tmp.write_text(json.dumps(rec, separators=(",", ":")), encoding="utf-8")
    tmp.replace(d / f"{rec['id']}.json")


def _report_files(data_dir: Path) -> list[Path]:
    # Reports at the root, plus the ones older versions kept under the game.
    return [*data_dir.glob("reports/*.json"), *data_dir.glob("*/reports/*.json")]


def _read(f: Path) -> dict | None:
    try:
        rec = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    # Records from before the lifecycle existed read as new, unlabelled; the
    # first lifecycle's eight states read as today's three. Every field the
    # response models require is defaulted here: one legacy record short of a
    # field is otherwise a 500 for the whole list (`ResponseValidationError`).
    rec["state"] = _LEGACY_STATES.get(rec.get("state") or "new", rec.get("state") or "new")
    rec.setdefault("labels", [])
    rec.setdefault("external_ref", "")
    rec.setdefault("notes", [])
    rec.setdefault("history", [])
    rec.setdefault("ship", False)
    rec.setdefault("updated", rec.get("ts"))
    rec.setdefault("game_id", None)
    rec.setdefault("seat", None)
    rec.setdefault("category", "")
    rec.setdefault("note", "")
    rec.setdefault("expected", "")
    rec.setdefault("cards", [])
    rec.setdefault("step", {})
    rec.setdefault("client", "")
    rec.setdefault("events", [])
    rec.setdefault("pending", [])
    rec.setdefault("provenance", {})
    rec.setdefault("console", [])
    if "reporter" not in rec:
        # Legacy: `user` held the email; show what is safe.
        rec["reporter"] = str(rec.get("user") or "").split("@")[0]
    return rec


_LIST_OMIT = ("events", "pending", "provenance", "console", "user", "perf")


def latest_note(rec: dict) -> dict | None:
    """The last entry of the notes log, or None: what every list row carries
    so a reader (a triage run looking for its `Triaged` marker) need not
    walk the log (docs/app-health.md "Being told")."""
    return (rec.get("notes") or [None])[-1]


def summary(rec: dict) -> dict:
    """A list row: everything but the payloads, and never an email."""
    row = {k: v for k, v in rec.items() if k not in _LIST_OMIT}
    row["events"] = len(rec.get("events") or [])
    row["latest_note"] = latest_note(rec)
    return row


def list_reports(
    data_dir: Path,
    limit: int = 100,
    *,
    state: str | None = None,
    user_id: str | None = None,
    include_closed: bool = False,
) -> list[dict]:
    """Newest first without the payloads; `state` / `user_id` filter. Closed
    reports are done for ever and stay out unless asked for."""
    rows: list[dict] = []
    if not data_dir.exists():
        return rows
    for f in _report_files(data_dir):
        rec = _read(f)
        if rec is None:
            continue
        if state and rec.get("state") != state:
            continue
        if not include_closed and not state and rec.get("state") in CLOSED:
            continue
        if user_id and rec.get("user_id") != user_id:
            continue
        rows.append(summary(rec))
    rows.sort(key=lambda r: r.get("ts") or 0, reverse=True)
    return rows[:limit]


def queue(data_dir: Path, state: str = "new", limit: int = 50) -> list[dict]:
    """The work queue for a consumer: oldest first, full capture, so one call
    is enough to decide (docs/app-health.md). Emails never appear."""
    rows: list[dict] = []
    for f in _report_files(data_dir):
        rec = _read(f)
        if rec is not None and rec.get("state") == state:
            rows.append({**{k: v for k, v in rec.items() if k != "user"}, "latest_note": latest_note(rec)})
    rows.sort(key=lambda r: r.get("ts") or 0)
    return rows[:limit]


def load_report(data_dir: Path, report_id: str, game_id: str | None = None) -> dict | None:
    if not REPORT_ID_RE.fullmatch(report_id):
        return None
    candidates = [_path(data_dir, report_id)]
    if game_id and re.fullmatch(r"[0-9a-f]{12}", game_id):
        candidates.append(data_dir / game_id / "reports" / f"{report_id}.json")
    for f in candidates:
        if f.is_file():
            rec = _read(f)
            if rec is not None:
                rec.pop("user", None)
                rec["latest_note"] = latest_note(rec)
            return rec
    return None


def sweep_reports(data_dir: Path, keep_days: int, now: float | None = None) -> int:
    """Delete closed reports `keep_days` after their last change; open ones
    stay. Legacy records with no lifecycle count as closed by age since
    filing. Returns how many went."""
    if keep_days <= 0:
        return 0
    cutoff = (now if now is not None else time.time()) - keep_days * 86400
    removed = 0
    for f in _report_files(data_dir):
        rec = _read(f)
        if rec is None:
            continue
        closed = rec.get("state") in CLOSED or not rec.get("history")
        if closed and float(rec.get("updated") or rec.get("ts") or f.stat().st_mtime) < cutoff:
            try:
                f.unlink()
                removed += 1
            except OSError:
                continue
    return removed


# ---- lifecycle ----


class Transition(ValueError):
    """A state change the lifecycle doesn't allow."""


def _mutate(data_dir: Path, report_id: str, fn) -> dict | None:
    """Read-modify-write one report under the module lock; None = unknown.
    A report filed before the lifecycle (under its game dir) is migrated to
    the root on its first change, so it can be worked like the others."""
    if not REPORT_ID_RE.fullmatch(report_id):
        return None
    with _lock:
        f = _path(data_dir, report_id)
        legacy = None
        if not f.is_file():
            legacy = next((p for p in data_dir.glob(f"*/reports/{report_id}.json")), None)
            if legacy is None:
                return None
            f = legacy
        rec = _read(f)
        if rec is None:
            return None
        rec.pop("user", None)
        fn(rec)
        rec["updated"] = time.time()
        _write(data_dir, rec)
        if legacy is not None:
            legacy.unlink(missing_ok=True)
        return rec


def set_state(data_dir: Path, report_id: str, state: str, *, by: str) -> dict | None:
    """Set the dropdown; any change between the three is allowed. Raises
    Transition for a state that isn't one of them."""
    state = _LEGACY_STATES.get(state, state)
    if state not in STATES:
        raise Transition(f"unknown state {state!r}")

    def fn(rec: dict) -> None:
        cur = rec["state"]
        if state == cur:
            return
        rec["history"].append({"ts": time.time(), "by": by, "from": cur, "to": state})
        rec["state"] = state
        log_event(logger, "report.state", report_id=rec["id"], state=state, by=by)

    return _mutate(data_dir, report_id, fn)


def patch(
    data_dir: Path, report_id: str, *, labels: list[str] | None = None, external_ref: str | None = None
) -> dict | None:
    def fn(rec: dict) -> None:
        if labels is not None:
            rec["labels"] = sorted({str(x).strip()[:40] for x in labels if str(x).strip()})[:20]
        if external_ref is not None:
            rec["external_ref"] = str(external_ref)[:300]

    return _mutate(data_dir, report_id, fn)


def add_note(data_dir: Path, report_id: str, *, author: str, text: str) -> dict | None:
    """Append to the notes log (the consumer's TL;DR, "test this", a reason).
    The app never interprets the text."""
    text = text.strip()[:4000]
    if not text:
        return None

    def fn(rec: dict) -> None:
        rec["notes"].append({"ts": time.time(), "author": author, "text": text})

    return _mutate(data_dir, report_id, fn)


def verify(data_dir: Path, report_id: str, *, worked: bool, by: str, note: str = "") -> dict | None:
    """The reporter's answer once something was done: closes it, or sets it
    back to no status with the note attached so the reason is on record."""
    target = "closed" if worked else "new"

    def fn(rec: dict) -> None:
        cur = rec["state"]
        if cur == "new" and target == "new":
            raise Transition("nothing to verify yet")
        if note.strip():
            rec["notes"].append({"ts": time.time(), "author": by, "text": note.strip()[:4000]})
        if cur != target:
            rec["history"].append({"ts": time.time(), "by": by, "from": cur, "to": target, "verify": worked})
            rec["state"] = target
            log_event(logger, "report.state", report_id=rec["id"], state=target, by=by, verify=worked)

    return _mutate(data_dir, report_id, fn)


# ---- telling the world ----


def report_emails(user: dict | None) -> bool:
    """Whether this account wants the closing email (`report_emails` on the
    user document; absent = on). The Account sheet shows what was done
    either way."""
    return bool((user or {}).get("report_emails", True))


def reporter_message(rec: dict, public_url: str) -> tuple[str, str] | None:
    """Subject and body for the reporter when a report is closed; None for
    other states. Carries what was done, and how to stop these emails."""
    if rec.get("state") not in NOTIFY_REPORTER:
        return None
    done = "\n\n".join(n.get("text", "") for n in (rec.get("notes") or []) if n.get("text"))
    what = rec.get("note", "")[:120]
    subject = f"Full Pod: your report is closed — {what}"
    body = f'Your report — "{what}" — is closed.\n\n'
    if done:
        body += f"What was done:\n{done}\n\n"
    body += "Thanks for testing.\n\n"
    body += f"Don't want these emails? Account → Your reports at {public_url} turns them off.\n"
    return subject, body


def post_webhook(url: str, rec: dict) -> None:
    """`FULLPOD_REPORT_WEBHOOK`: POST every state change so a consumer can be
    event-driven instead of polling. Best effort; failures are logged."""
    import urllib.request

    body = json.dumps({"report_id": rec["id"], "state": rec["state"], "game_id": rec.get("game_id")}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            if r.status >= 300:
                logger.warning("report webhook: HTTP %s", r.status)
    except Exception as e:  # noqa: BLE001 — a hook must never fail the request
        logger.warning("report webhook failed: %s", e)
