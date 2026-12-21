"""Problem reports: capture, storage, and a lifecycle the app keeps but never
drives (docs/app-health.md "Report a problem", "The report queue").

A report is two documents in the store (`storage.py`), both by its id: the
**record** in `reports` — what the reporter said, where they were (the
step), `links` to its game, `state`, `labels`, `external_ref`, a `notes[]`
log and a `history[]` of state changes — and its **capture** in
`report_captures`: the events window, the pending decision, the game's
provenance, the perf records and the console tail. The capture is 95 % of
a report's weight (the window's events carried whole boards before #76:
0.2 MB median, 0.7 MB the largest on `fullpod-dev`; now each seat's first
board in it is whole and the rest are deltas), and only a reader of one report — or
the queue, which hands a consumer everything — wants it, so the lists and
every lifecycle write touch the record alone. Something outside the app
(an agent workflow, a person with the CLI) works the queue through the
API; the app validates transitions, timestamps them, and tells the
reporter. Nothing here interprets a note or decides what a report means.

Reports used to be JSON files, `games/reports/<id>.json` and before that
`games/<game>/reports/<id>.json`; `ReportStore.import_legacy_files` brings
both in once (the files are kept, nothing reads them after).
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
from fullpod_server.storage import DocumentStore, default_store

logger = logging.getLogger(__name__)

COLLECTION = "reports"
CAPTURES = "report_captures"
# The one-time import of the files is recorded here, so it runs once even
# after the sweep has emptied the collection (`import_legacy_files`).
IMPORTED = ("ops", "reports_imported")

REPORT_CATEGORIES = ("rules", "ui", "opponent", "stuck", "idea")
REPORT_ID_RE = re.compile(r"[0-9a-f]{10}")

# The lifecycle (user decision 2026-09-16: "a combo box — no status, in
# progress, closed"). `new` = no status; `in_progress`; `closed` = done for
# ever — it leaves every list and is swept after the retention window. Any
# change is allowed (it is a dropdown); the notes log is "what was done".
STATES = ("new", "in_progress", "closed")
CLOSED = frozenset({"closed"})
OPEN = ("new", "in_progress")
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

# The capture: the fields that live in `report_captures`, with what a record
# from before each of them reads as. `perf` is absent when there was none.
_CAPTURE_DEFAULTS: dict[str, object] = {"events": [], "pending": [], "provenance": {}, "console": []}
CAPTURE_FIELDS = (*_CAPTURE_DEFAULTS, "perf")


# ---- capture ----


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


# ---- reading ----


def _normalize(rec: dict) -> dict:
    """Every field the response models require, defaulted: records from
    before the lifecycle existed read as new and unlabelled, the first
    lifecycle's eight states as today's three, and a legacy `user` (an
    email) becomes the safe `reporter` and goes. One record short of a field
    is otherwise a 500 for the whole list (`ResponseValidationError`)."""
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
    if "reporter" not in rec:
        # Legacy: `user` held the email; show what is safe.
        rec["reporter"] = str(rec.get("user") or "").split("@")[0]
    rec.pop("user", None)
    return rec


def _split(rec: dict) -> tuple[dict, dict]:
    """A full report as (record, capture): the payloads go to the capture,
    the record keeps how many events the window holds for the list rows."""
    record = {k: v for k, v in rec.items() if k not in CAPTURE_FIELDS}
    record["event_count"] = len(rec.get("events") or [])
    capture = {"id": rec["id"], **{k: rec[k] for k in CAPTURE_FIELDS if k in rec}}
    return record, capture


def latest_note(rec: dict) -> dict | None:
    """The last entry of the notes log, or None: what every list row carries
    so a reader (a triage run looking for its `Triaged` marker) need not
    walk the log (docs/app-health.md "Being told")."""
    return (rec.get("notes") or [None])[-1]


def summary(rec: dict) -> dict:
    """A list row: everything but the payloads, and never an email. `rec` is
    a record (events counted on it) or a full report (events listed)."""
    row = {k: v for k, v in rec.items() if k not in (*CAPTURE_FIELDS, "event_count", "user")}
    row["events"] = int(rec["event_count"]) if "event_count" in rec else len(rec.get("events") or [])
    row["latest_note"] = latest_note(rec)
    return row


# ---- lifecycle ----


class Transition(ValueError):
    """A state change the lifecycle doesn't allow."""


class ReportStore:
    """The `reports` and `report_captures` collections. Every query reads by
    field (`state`, `user_id`, `game_id`) rather than the whole collection;
    a read-modify-write of one record holds a process lock, which is enough
    for one box (a second writer is stage 2's)."""

    def __init__(self, store: DocumentStore | None = None):
        self.store = store or default_store()
        self._lock = threading.Lock()

    # ---- writing a new one ----

    def save(
        self,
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
        """Persist one report, apart from its game, so it outlives the
        game's logs. Returns the full report.

        `step` is where the reporter was (event seq, pending request,
        turn/phase) — the replay-at-step link every reader opens first;
        `provenance` is what a reproduction needs (seed, engine pin,
        decklists). `reporter` is a display name: the record never carries
        an email."""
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
        self._put(rec)
        return rec

    def _put(self, rec: dict) -> None:
        # The capture first: a record is never listed without one.
        record, capture = _split(rec)
        self.store.put(CAPTURES, rec["id"], capture)
        self.store.put(COLLECTION, rec["id"], record)

    # ---- reading ----

    def _record(self, report_id: str) -> dict | None:
        if not REPORT_ID_RE.fullmatch(report_id):
            return None
        rec = self.store.get(COLLECTION, report_id)
        return _normalize(rec) if rec is not None else None

    def _full(self, rec: dict) -> dict:
        """The record with its capture: what one reader, or the queue, gets."""
        cap = self.store.get(CAPTURES, rec["id"]) or {}
        out = {k: v for k, v in rec.items() if k != "event_count"}
        for k, default in _CAPTURE_DEFAULTS.items():
            out[k] = cap.get(k, default)
        if cap.get("perf"):
            out["perf"] = cap["perf"]
        out["latest_note"] = latest_note(rec)
        return out

    def load(self, report_id: str) -> dict | None:
        """One report with its capture, or None."""
        rec = self._record(report_id)
        return self._full(rec) if rec is not None else None

    def list(
        self,
        limit: int = 100,
        *,
        state: str | None = None,
        user_id: str | None = None,
        include_closed: bool = False,
    ) -> list[dict]:
        """Newest first without the payloads; `state` / `user_id` filter. Closed
        reports are done for ever and stay out unless asked for."""
        where: dict = {}
        if state:
            where["state"] = state
        elif not include_closed:
            where["state"] = OPEN
        if user_id:
            where["user_id"] = user_id
        rows = [summary(_normalize(r)) for r in self.store.list(COLLECTION, where=where)]
        rows.sort(key=lambda r: r.get("ts") or 0, reverse=True)
        return rows[:limit]

    def queue(self, state: str = "new", limit: int = 50) -> list[dict]:
        """The work queue for a consumer: oldest first, full capture, so one call
        is enough to decide (docs/app-health.md). Emails never appear."""
        recs = [_normalize(r) for r in self.store.list(COLLECTION, where={"state": state})]
        recs.sort(key=lambda r: r.get("ts") or 0)
        return [self._full(r) for r in recs[:limit]]

    def has_open(self, game_id: str) -> bool:
        """Whether an open report points at this game: its directory is what a
        reproduction needs, so it is kept until the report closes."""
        return bool(self.store.list(COLLECTION, where={"game_id": game_id, "state": OPEN}))

    def sweep(self, keep_days: int, now: float | None = None) -> int:
        """Delete closed reports `keep_days` after their last change; open ones
        stay. Imported records with no lifecycle count as closed by age since
        filing. Returns how many went."""
        if keep_days <= 0:
            return 0
        cutoff = (now if now is not None else time.time()) - keep_days * 86400
        removed = 0
        # Every record, not `state=closed`: a lifecycle-less one may read as new.
        for rec in self.store.list(COLLECTION):
            rec = _normalize(rec)
            closed = rec["state"] in CLOSED or not rec["history"]
            if closed and float(rec.get("updated") or rec.get("ts") or 0) < cutoff:
                self.store.delete(COLLECTION, rec["id"])
                self.store.delete(CAPTURES, rec["id"])
                removed += 1
        return removed

    # ---- changing one ----

    def _mutate(self, report_id: str, fn) -> dict | None:
        """Read-modify-write one record under the lock; None = unknown. The
        capture is never rewritten. Returns the record (no payloads)."""
        with self._lock:
            rec = self._record(report_id)
            if rec is None:
                return None
            fn(rec)
            rec["updated"] = time.time()
            self.store.put(COLLECTION, report_id, rec)
            return rec

    def set_state(self, report_id: str, state: str, *, by: str) -> dict | None:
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

        return self._mutate(report_id, fn)

    def patch(self, report_id: str, *, labels: list[str] | None = None, external_ref: str | None = None) -> dict | None:
        def fn(rec: dict) -> None:
            if labels is not None:
                rec["labels"] = sorted({str(x).strip()[:40] for x in labels if str(x).strip()})[:20]
            if external_ref is not None:
                rec["external_ref"] = str(external_ref)[:300]

        return self._mutate(report_id, fn)

    def add_note(self, report_id: str, *, author: str, text: str) -> dict | None:
        """Append to the notes log (the consumer's TL;DR, "test this", a reason).
        The app never interprets the text."""
        text = text.strip()[:4000]
        if not text:
            return None

        def fn(rec: dict) -> None:
            rec["notes"].append({"ts": time.time(), "author": author, "text": text})

        return self._mutate(report_id, fn)

    def verify(self, report_id: str, *, worked: bool, by: str, note: str = "") -> dict | None:
        """The reporter's answer once something was done: closes it, or sets it
        back to no status with the note attached so the reason is on record.
        Only an answer that moves it is taken, and never from no status: a
        report the owner hasn't touched has nothing to verify, and sent back
        it is `new` again, so each answer needs an owner move first (#121 —
        the reporter can't flip one back and forth on their own)."""
        target = "closed" if worked else "new"

        def fn(rec: dict) -> None:
            cur = rec["state"]
            if cur == "new":
                raise Transition("nothing to verify yet")
            if cur == target:
                raise Transition(f"already {cur}")
            if note.strip():
                rec["notes"].append({"ts": time.time(), "author": by, "text": note.strip()[:4000]})
            rec["history"].append({"ts": time.time(), "by": by, "from": cur, "to": target, "verify": worked})
            rec["state"] = target
            log_event(logger, "report.state", report_id=rec["id"], state=target, by=by, verify=worked)

        return self._mutate(report_id, fn)

    def claim_closing_notice(self, report_id: str) -> bool:
        """Whether the reporter may be sent this report's closing email now:
        true once per report, the first time it is asked while closed (the
        claim is written, so a reopen and a second close stay quiet, #121)."""
        claimed: list[bool] = []

        def fn(rec: dict) -> None:
            if rec["state"] in NOTIFY_REPORTER and not rec.get("closing_notice"):
                rec["closing_notice"] = time.time()
                claimed.append(True)

        self._mutate(report_id, fn)
        return bool(claimed)

    # ---- the files reports used to be ----

    def import_legacy_files(self, data_dir: Path) -> int:
        """One-time import of `<data_dir>/reports/*.json` and the older
        `<data_dir>/<game>/reports/*.json` (files are kept). Each is
        normalized on the way in — today's states, no email — so every
        query can filter on the stored fields. Per id, so an interrupted
        import resumes and the root file wins over a per-game copy of the
        same report; then a marker, so the import never runs again (not
        even once the sweep has emptied the collection, which would bring
        swept reports back from their files)."""
        if self.store.get(*IMPORTED) is not None:
            return 0
        n = 0
        files = [*sorted(data_dir.glob("reports/*.json")), *sorted(data_dir.glob("*/reports/*.json"))]
        for f in files:
            try:
                rec = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            rid = str(rec.get("id") or "") if isinstance(rec, dict) else ""
            if not REPORT_ID_RE.fullmatch(rid) or self.store.get(COLLECTION, rid) is not None:
                continue
            if not rec.get("updated"):
                rec["updated"] = rec.get("ts") or f.stat().st_mtime
            self._put(_normalize(rec))
            n += 1
        self.store.put(*IMPORTED, {"ts": time.time(), "imported": n})
        return n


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
