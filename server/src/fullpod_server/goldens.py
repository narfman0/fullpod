"""Golden games: recorded engine games, replayed on every engine build
(docs/engine.md "Golden games").

A golden is one directory under `server/tests/goldens/<name>/`: `golden.json`
(seed, format, seats and their decks, the pin it was recorded on), the `.dck`
files, `record.jsonl` — the engine's own `server_game_events.jsonl` for that
game — and, for a scripted golden, `decisions.jsonl`: every question as the
seat saw it (the rendered `next_decision` result) with the answer given.

Two replays, each a diff against what is committed:

- **Through the feeder** (`replay_resume`): the game is created with
  `replay_from`, the engine's replay feeder answers every recorded decision
  (the resume path, docs/save-resume.md), and the new engine record must
  equal the golden's event by event — every log line, turn and phase, every
  recorded id resolving to the same-named object. This is the proof that a
  paused game still resumes on this engine.
- **Through the seats** (`replay_seats`): the seats are driven from
  `decisions.jsonl` — each question the engine asks must render exactly as
  recorded (choices, actions, ids, combat, the board), and is answered with
  the recorded answer. This is the proof that the seat's view is unchanged:
  a missing playable, a renamed object, a changed short id, a dropped
  attacker is the first differing decision, printed as a diff.

`record()` plays a scripted game (the fork harness's ScriptedSeat, in
Python: keep, play a land, cast what it can, attack with everything, block
with the first pairing, decline the rest) to turn N and writes both files.
`import_game()` turns a real game's directory into a golden with the record
only (no XMage CPU seats: their choices are not query events, so a CPU game
never replays; the app's seats answer through options, not the raw result,
so there is no decision stream to replay by seat).

    python -m fullpod_server.goldens record NAME --deck SLUG --deck SLUG [--seed N] [--turns N]
    python -m fullpod_server.goldens replay [NAME ...]
    python -m fullpod_server.goldens import GAME_DIR NAME

The runner starts a SeatHost JVM of its own (never the app's — two JVMs
can't share one H2 card DB), from the engine checkout at
`FULLPOD_GOLDENS_MAGE_ROOT` (default `engine/mage`, the only place `make
engine` builds). `tests/test_goldens.py` replays every golden under pytest
when that engine is built and skips otherwise; `make goldens` requires it.
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import contextlib
import difflib
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from fullpod_server.bridge_protocol import can_remember, parse_context
from fullpod_server.paths import data_path, repo_root
from fullpod_server.seat_engine import (
    HEAP_SEAT,
    JVM_OPENS,
    MAIN_CLASS,
    SEAT_MODULE,
    SeatClient,
    engine_pin,
    seat_classpath,
)

GOLDENS_DIR = repo_root() / "server" / "tests" / "goldens"
PRECONS_DIR = repo_root() / "server" / "data" / "precons"
GOLDEN_DECKS_DIR = repo_root() / "server" / "data" / "golden"
META = "golden.json"
RECORD = "record.jsonl"
DECISIONS = "decisions.jsonl"
ENGINE_RECORD = "server_game_events.jsonl"
STATUS = "replay_status.json"
# The engine's log lines name objects with a three-hex-digit ref derived from
# their UUID ("Evolving Wilds [2ef]"), new every run; the fork's own
# divergence check strips them the same way (ReplayScript.LOG_REF).
LOG_REF = re.compile(r"\s*\[[0-9a-f]{3}\]")
# Per-request noise in a rendered decision, and card text (from the card DB,
# not the seat) that would fail every golden on an oracle wording change —
# and the engine's hints beside it, which are its wording too.
DECISION_NOISE = frozenset({"id", "ok", "recent_chat", "engine_stack", "perf", "busy"})
# Text the seat derives for a card rather than reads off the engine: its
# rules and hints, and why an unlit card is unlit (`not_playable`, engine
# `Unlit`). None of it is a choice the seat makes, all of it is reworded as
# the engine's wording changes, and the engine harness is what tests it.
CARD_TEXT = frozenset({"rules", "hints", "not_playable"})
# The same for an ask: `auto_answer_text` is the question again with the
# source's name as {this}, so the message beside it is what a golden proves.
DERIVED_TEXT = frozenset({"auto_answer_text"})
# Run-specific values inside events and decisions: a permanent's `uid` is the
# same UUID-derived ref as in the log lines, and an ask's `original_id` is the
# asking ability's — a fresh UUID every game (the key a remembered answer is
# kept under for that game; docs/board-ui.md "Remembered answers").
VOLATILE_KEYS = frozenset({"uid", "original_id"})
# No list is compared as a set: every list a seat renders or the record
# writes comes out in the same order every run of the same game — by name and
# short id, two of one name with no short id yet by the game's own order, two
# triggers by their source's short id (`pin/2026-10-01b`, issue #33) — so a
# choice's `index`, a trigger's short id and `ability_index` are compared
# like everything else, and an index answer replays.
# A scripted game that asks this often is looping (a cast the engine keeps
# offering and cancelling); stop recording rather than fill the disk.
MAX_DECISIONS_PER_SEAT = 3000


def engine_root() -> Path:
    """The engine checkout the golden runner boots. Not `FULLPOD_MAGE_ROOT`:
    the test suite points that at a fixture tree so it runs without an
    engine; the goldens want the real one, built by `make engine`."""
    return Path(os.environ.get("FULLPOD_GOLDENS_MAGE_ROOT") or repo_root() / "engine" / "mage")


def engine_missing(root: Path) -> str | None:
    """Why no engine can start from `root`, or None when one can."""
    if not shutil.which("java"):
        return "no java on PATH"
    module = root / SEAT_MODULE
    if not (module / "target" / "classes").is_dir():
        return f"no built engine at {root} (make engine)"
    if not (module / "db").is_dir():
        return f"no card DB under {module} (make engine builds it)"
    return None


class SeatProcess:
    """A SeatHost JVM started synchronously (a pytest session fixture can hold
    it) with its card DB copied under `data_dir`, apart from the app's."""

    def __init__(self, data_dir: Path, root: Path):
        self.data_dir = data_dir
        self.root = root
        self.port = 0
        self.proc: subprocess.Popen | None = None
        self.log_path = data_dir / "seat-host.log"

    @property
    def pin(self) -> str:
        return engine_pin(self.root)

    def start(self, timeout: float = 300.0) -> int:
        cwd = self.data_dir / "seat"
        cwd.mkdir(parents=True, exist_ok=True)
        seed_db = self.root / SEAT_MODULE / "db"
        if not (cwd / "db").exists():
            shutil.copytree(seed_db, cwd / "db")
        log = self.log_path.open("wb")
        cmd = ["java", JVM_OPENS, f"-Xmx{HEAP_SEAT}", "-cp", seat_classpath(self.root), MAIN_CLASS, "--port", "0"]
        self.proc = subprocess.Popen(cmd, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"the seat host exited during boot (rc={self.proc.returncode}); see {self.log_path}")
            for line in self.log_path.read_text(errors="replace").splitlines():
                if line.startswith("SEATHOST_PORT="):
                    self.port = int(line.split("=", 1)[1].strip())
                    return self.port
            time.sleep(0.2)
        self.stop()
        raise TimeoutError(f"the seat host printed no port within {timeout:.0f}s; see {self.log_path}")

    def stop(self) -> None:
        if self.proc is None or self.proc.poll() is not None:
            return
        try:
            os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
            self.proc.wait(10)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            with contextlib.suppress(ProcessLookupError):
                os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)

    async def connect(self) -> SeatClient:
        client = SeatClient("127.0.0.1", self.port)
        await client.connect()
        return client


# ---- records and diffs -----------------------------------------------------


def read_jsonl(path: Path) -> list[dict]:
    out = []
    for line in path.read_text().splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def load_meta(golden_dir: Path) -> dict:
    return json.loads((golden_dir / META).read_text())


def golden_dirs(root: Path = GOLDENS_DIR) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if (p / META).exists())


def has_decisions(golden_dir: Path) -> bool:
    return (golden_dir / DECISIONS).exists()


def answered(events: list[dict]) -> list[dict]:
    """The record's decisions that were answered — not the question a game
    ended on, which the engine writes with an "open" response and a replay
    skips."""
    return [e for e in events if e.get("type") == "decision" and (e.get("response") or {}).get("type") != "open"]


def known_failure(golden_dir: Path, mode: str) -> str | None:
    """Why this golden is expected to fail its `mode` ("resume" or "seats")
    replay on the current engine — a golden that documents a bug carries
    `known_failures: {mode: why}` in golden.json until the engine is fixed."""
    return (load_meta(golden_dir).get("known_failures") or {}).get(mode)


def canon(value):
    """The comparable form of an event or decision: run-specific object refs
    stripped from every string and the volatile keys dropped."""

    def walk(v):
        if isinstance(v, dict):
            drop = VOLATILE_KEYS
            # An ability or a mode is no game object: in a seat's game it is
            # named when the question renders, but through the feeder nothing
            # renders and the record names it when it writes the answer, so
            # the record's response id differs between the two replays. Its
            # position (`ability_index`, `mode_index`) and text are the answer,
            # and are compared.
            if "ability_index" in v or "mode_index" in v:
                drop = VOLATILE_KEYS | {"id"}
            # A keyed choice's key can be new every run (a replacement
            # effect's is its effect and ability ids, #49): its position
            # (`choice_index`) and text are the answer, and are compared.
            if "choice_index" in v:
                drop = VOLATILE_KEYS | {"value"}
            return {k: walk(x) for k, x in v.items() if k not in drop}
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, str):
            return LOG_REF.sub("", v)
        return v

    return walk(value)


def slim_decision(result: dict) -> dict:
    """A rendered decision as the golden stores it: without the request
    noise, the volatile keys and the text the seat restates (DECISION_NOISE,
    VOLATILE_KEYS, CARD_TEXT, DERIVED_TEXT)."""
    drop = CARD_TEXT | DERIVED_TEXT | VOLATILE_KEYS

    def strip(v):
        if isinstance(v, dict):
            return {k: strip(x) for k, x in v.items() if k not in drop}
        if isinstance(v, list):
            return [strip(x) for x in v]
        return v

    return strip({k: v for k, v in result.items() if k not in DECISION_NOISE})


def compare_records(golden: list[dict], new: list[dict]) -> str | None:
    """The first way the replayed engine record differs from the golden, or
    None. The golden must be a prefix of the new record: a golden that
    stopped at turn N holds nothing of the ending (`record()` trims what
    `end_game` writes — who "lost" depends on which seat was waiting), and
    the replay's own ending follows it."""
    for i, g in enumerate(golden):
        if i >= len(new):
            last = f"seq {new[-1].get('seq')} ({new[-1].get('type')})" if new else "nothing"
            return f"the replay stopped short: {len(new)} events, the golden has {len(golden)}; the last replayed was {last}"
        a, b = canon(g), canon(new[i])
        if a != b:
            head = f"the engine record differs first at seq {g.get('seq')} (event {i + 1} of {len(golden)}, {g.get('type')})"
            return head + ":\n" + _diff(a, b)
    return None


def compare_decision(stored: dict, live: dict) -> str | None:
    """How a live rendered decision differs from the stored one, or None."""
    a, b = canon(slim_decision(stored)), canon(slim_decision(live))
    if a == b:
        return None
    return _diff(a, b)


END_OF_GAME = re.compile(r" has (lost|won) the game\.?$")


def trim_ending(events: list[dict]) -> list[dict]:
    """The record without what ending a game writes: the `game_end`, the
    "has lost / has won the game" lines, and the turn and phase changes the
    engine slips between them. Trailing turn or phase changes with no
    ending behind them stay."""
    cut = len(events)
    saw_end = False
    for i in range(len(events) - 1, -1, -1):
        e = events[i]
        kind = e.get("type")
        is_open = kind == "decision" and (e.get("response") or {}).get("type") == "open"
        if (
            kind == "game_end"
            or is_open  # the question the game ended on, written by the ending
            or (kind == "game_action" and END_OF_GAME.search(str(e.get("message", ""))))
        ):
            saw_end = True
            cut = i
        elif kind in ("turn_change", "phase_change"):
            cut = i
        else:
            break
    return list(events[:cut]) if saw_end else list(events)


def _diff(golden: dict, new: dict, limit: int = 80) -> str:
    a = json.dumps(golden, indent=1, sort_keys=True).splitlines()
    b = json.dumps(new, indent=1, sort_keys=True).splitlines()
    lines = list(difflib.unified_diff(a, b, fromfile="golden", tofile="replay", lineterm="", n=2))
    if len(lines) > limit:
        lines = lines[:limit] + [f"... ({len(lines) - limit} more lines)"]
    return "\n".join(lines)


# ---- the scripted policy ---------------------------------------------------


def scripted_answer(result: dict, prefer: tuple[str, ...] = (), remember: bool = False) -> dict:
    """`choose_action` arguments for one decision: the fork harness's
    ScriptedSeat — keep, play a land, cast what it can, attack with
    everything, block with the first pairing, take the first target or
    ability, decline the rest. Deterministic, so the same seed and decks
    record the same game. `prefer` names cards to pick first whenever a
    priority window or a target question offers them (any play but a mana
    tap), which is how a golden is steered into a scenario. `remember` answers
    every yes/no the engine offers a memory for with "yes, always for this
    ability" and every trigger order with "this one, and the rest of the run
    auto-ordered" (docs/board-ui.md "Remembered answers", "Trigger order:
    Auto-order"), which is how a golden covers a game the engine goes on
    answering by itself."""
    action = result.get("action_type")
    response = result.get("response_type")
    combat = result.get("combat_phase")
    choices = [c for c in (result.get("choices") or []) if isinstance(c, dict)]
    preferred = next(
        (c for c in choices if c.get("name") in prefer and c.get("action") != "mana" and c.get("index") is not None),
        None,
    )
    if remember and action == "GAME_ASK" and can_remember(result):
        return {"choice": "yes", "remember": "ability"}
    if remember and action == "GAME_TARGET" and choices and all(c.get("target_type") == "ability" for c in choices):
        return {"choice": "0", "remember": "rest"}
    if action == "GAME_TARGET":
        # A pick-several question ("selected 1 of 5"): one card is enough,
        # and picking the same first card again would only unpick it.
        picked = re.search(r"\(selected (\d+) of \d+\)", str(result.get("message") or ""))
        if picked and int(picked.group(1)) >= 1 and not result.get("required"):
            return {"choice": "no"}
        if preferred is not None:
            return {"choice": str(preferred["index"])}
    if action == "GAME_SELECT":
        if combat == "declare_attackers":
            if result.get("confirm"):
                return {"choice": "no"}  # everything is attacking: Done
            if any(c.get("choice_type") == "attacker" for c in choices):
                # At a pod, everything at a preferred seat (`--prefer P3`) when
                # one is named; else bare, and the engine's own defender
                # question is answered like any target.
                defenders = [d for d in (result.get("defenders") or []) if isinstance(d, dict)]
                at = next((d for d in defenders if d.get("name") in prefer), None) if len(defenders) > 1 else None
                return {"attackers": f"all>{at['id']}" if at else "all"}
            return {"choice": "no"}
        if combat == "declare_blockers":
            incoming = [a for a in (result.get("incoming_attackers") or []) if isinstance(a, dict)]
            for c in choices:
                if c.get("choice_type") == "blocker" and incoming:
                    return {"blockers": f"{c.get('id')}:{incoming[0].get('id')}"}
            return {"choice": "no"}
        if response == "select":
            # The land drop first (a preferred spell wants the mana), then a
            # preferred card, then whatever casts.
            land = next((c for c in choices if c.get("action") == "land"), None)
            if land is not None:
                return {"choice": str(land.get("index"))}
            if preferred is not None:
                return {"choice": str(preferred["index"])}
            for c in choices:
                if c.get("action") == "cast":
                    return {"choice": str(c.get("index"))}
        return {"choice": "no"}
    if action in ("GAME_PLAY_MANA", "GAME_PLAY_XMANA"):
        return {"choice": "no"}
    if action == "GAME_TARGET":
        # The first offered target ("optional" only means the cast can be
        # cancelled; declining would re-offer the cast forever). A library
        # search offers every card and re-asks on an illegal pick; the
        # recorder's re-ask guard declines it then.
        return {"choice": "0"} if result.get("required") or choices else {"choice": "no"}
    if action in ("GAME_CHOOSE_ABILITY", "GAME_CHOOSE_CHOICE"):
        return {"choice": "0"}
    if action == "GAME_GET_AMOUNT":
        # As much as the lands can pay: the engine announces {X} with no upper
        # bound (max is Integer.MAX_VALUE), so X is the untapped lands less one
        # for the coloured pip; any other amount is its maximum.
        low, high = int(result.get("min") or 0), int(result.get("max") or 0)
        if "{X}" in str(result.get("message") or "") and result.get("untapped_lands") is not None:
            return {"amount": max(low, min(high, int(result["untapped_lands"]) - 1))}
        return {"amount": high if high < 1000 else low}
    if action == "GAME_GET_MULTI_AMOUNT":
        items = [it for it in (result.get("items") or []) if isinstance(it, dict)]
        return {"amounts": [int(it.get("default") or 0) for it in items]}
    if action == "GAME_CHOOSE_PILE":
        return {"pile": 1}
    return {"choice": "no"}


# ---- the game on the host ---------------------------------------------------


def _seat_specs(meta: dict, golden_dir: Path) -> list[dict]:
    return [{"name": s["name"], "kind": "seat", "deck": str(golden_dir / s["deck"])} for s in meta["seats"]]


async def _create(client: SeatClient, game_id: str, meta: dict, golden_dir: Path, work_dir: Path, **extra) -> None:
    work_dir.mkdir(parents=True, exist_ok=True)
    created = await client.call(
        "create_game",
        {
            "game_id": game_id,
            "format": meta.get("format", "commander"),
            "seed": meta["seed"],
            "game_log_dir": str(work_dir),
            "seats": _seat_specs(meta, golden_dir),
            "offer_mana_sources": bool(meta.get("offer_mana_sources", False)),
            **extra,
        },
    )
    if not created.get("ok"):
        raise RuntimeError(f"the engine couldn't create the game: {created.get('error')}")
    for s in meta["seats"]:
        # An imported game's pilot seats had mana sources withheld (the app's `set`).
        if "offer_mana_sources" in s:
            await client.call(
                "set", {"game_id": game_id, "seat": s["name"], "offer_mana_sources": bool(s["offer_mana_sources"])}
            )


async def _next(client: SeatClient, game_id: str, seat: str, timeout_ms: int = 2000) -> dict:
    r = await client.call("next_decision", {"game_id": game_id, "seat": seat, "timeout_ms": timeout_ms}, timeout=30)
    if not r.get("ok", True) or r.get("error"):
        raise RuntimeError(f"{seat}: {r.get('error')}")
    return r


async def _settle(client: SeatClient, game_id: str, seats: list[str], timeout: float = 30.0) -> None:
    """Return once a seat has a question or the game is over, so the game
    thread has reached the question after the record (its seq spent) before
    the game is ended and the closing `game_end` lands at the golden's seq."""

    async def poll(seat: str) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            r = await _next(client, game_id, seat, 1000)
            if r.get("action_pending") or r.get("game_over"):
                return

    tasks = [asyncio.create_task(poll(s)) for s in seats]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()


# ---- record ----------------------------------------------------------------


def resolve_deck(spec: str) -> tuple[str, str]:
    """A `--deck` argument to (stem, .dck text): a golden deck slug from
    server/data/golden, a precon slug from server/data/precons, a deck JSON
    ({cards: [...]}) or a .dck file. A golden deck's own golden game — its
    proof that it still runs on the next engine — is recorded by slug
    (docs/golden-decks.md)."""
    path = Path(spec)
    if path.suffix == ".dck" and path.exists():
        return path.stem, path.read_text()
    if path.suffix == ".json" and path.exists():
        deck = json.loads(path.read_text())
        return path.stem, "\n".join(deck["cards"]) + "\n"
    for registry in (GOLDEN_DECKS_DIR, PRECONS_DIR):
        candidate = registry / f"{spec}.json"
        if candidate.exists():
            deck = json.loads(candidate.read_text())
            return candidate.stem, "\n".join(deck["cards"]) + "\n"
    raise SystemExit(
        f"no deck {spec!r}: give a golden deck or precon slug (server/data/golden, server/data/precons), "
        "a deck .json or a .dck file"
    )


async def record(
    client: SeatClient,
    *,
    name: str,
    decks: list[str],
    seed: int,
    turns: int,
    fmt: str = "commander",
    note: str = "",
    prefer: tuple[str, ...] = (),
    remember: bool = False,
    offer_mana_sources: bool = False,
    out_dir: Path = GOLDENS_DIR,
    root: Path | None = None,
) -> Path:
    """Play a scripted game on the seat host to the end of turn `turns` (or
    the game's end) and write it as the golden `out_dir/name`. Replaces an
    existing golden of that name: regenerating one is a reviewed change."""
    if len(decks) < 2:
        raise SystemExit("a game needs at least two decks")
    golden_dir = out_dir / name
    if golden_dir.exists():
        shutil.rmtree(golden_dir)
    golden_dir.mkdir(parents=True)
    seats: list[dict] = []
    for i, spec in enumerate(decks, start=1):
        stem, text = resolve_deck(spec)
        dck = golden_dir / f"seat{i}-{stem}.dck"
        dck.write_text(text)
        seats.append({"name": f"P{i}", "deck": dck.name})
    # Mana sources offered at priority is the person's view (the app's default
    # for human seats); pilots get them withheld. The script never taps one.
    meta = {"name": name, "format": fmt, "seed": seed, "seats": seats, "offer_mana_sources": offer_mana_sources}
    if prefer:
        meta["prefer"] = list(prefer)
    if remember:
        meta["remember"] = True
    work = golden_dir / "work"
    game_id = f"golden-{name}-{time.time_ns()}"
    await _create(client, game_id, meta, golden_dir, work)
    stop = asyncio.Event()
    decisions: list[dict] = []
    counts = {"turn": 0, "casts": 0, "activations": 0, "attacks": 0, "blocks": 0}

    async def drive(seat: str) -> None:
        answered = 0
        recent: collections.deque[tuple] = collections.deque(maxlen=8)
        while not stop.is_set():
            r = await _next(client, game_id, seat)
            if r.get("game_over"):
                counts["game_over"] = True
                stop.set()
                return
            if r.get("player_dead"):
                return
            if not r.get("action_pending"):
                continue
            turn = parse_context(r.get("context"))["turn"] or 0
            counts["turn"] = max(counts["turn"], turn)
            if turn > turns:
                stop.set()
                return
            answered += 1
            if answered > MAX_DECISIONS_PER_SEAT:
                raise RuntimeError(f"{seat} answered {answered} questions by turn {turn}: the script is looping")
            answer = scripted_answer(r, prefer, remember=remember)
            # The engine re-asks a question answered with an illegal choice (a
            # library search picked a non-basic), or alternates two forever (a
            # cast whose mana prompt is cancelled is offered again): the third
            # time the same question comes round in the last eight, decline
            # it; the sixth is a stop.
            key = (
                r.get("action_type"),
                r.get("message"),
                r.get("context"),
                json.dumps(r.get("choices"), sort_keys=True),
                # Three triggers resolving one by one are three honest priority
                # windows in one step; what is on the stack tells them apart.
                json.dumps(r.get("stack"), sort_keys=True),
            )
            seen = recent.count(key)
            recent.append(key)
            if seen >= 5:
                raise RuntimeError(
                    f"{seat} keeps being asked {r.get('action_type')} {r.get('message')!r}: the script is looping"
                )
            if seen >= 2:
                answer = {"choice": "no"}
            # Answered by index, the way the board answers: a choice's index is
            # the same every run of the same game (`pin/2026-10-01b`, issue #33),
            # so the seat replay proves an index answer replays.
            a = await client.call("choose_action", {"game_id": game_id, "seat": seat, **answer})
            if not a.get("success") and answer != {"choice": "no"}:
                answer = {"choice": "no"}
                a = await client.call("choose_action", {"game_id": game_id, "seat": seat, **answer})
            if not a.get("success"):
                raise RuntimeError(f"{seat}: the engine rejected {answer} on {r.get('action_type')}: {a.get('error')}")
            decisions.append({"seq": r.get("game_seq"), "seat": seat, "decision": slim_decision(r), "answer": answer})
            if "attackers" in answer:
                counts["attacks"] += 1
            elif "blockers" in answer:
                counts["blocks"] += 1
            elif answer.get("choice", "no") != "no" and r.get("response_type") == "select":
                chosen = next((c for c in r.get("choices") or [] if str(c.get("index")) == answer["choice"]), {})
                counts["casts"] += chosen.get("action") == "cast"
                counts["activations"] += chosen.get("action") == "activate"

    try:
        await asyncio.gather(*(drive(s["name"]) for s in seats))
    finally:
        await client.call("end_game", {"game_id": game_id})
    events = read_jsonl(work / ENGINE_RECORD)
    if not counts.get("game_over"):
        events = trim_ending(events)
    shutil.rmtree(work)
    with (golden_dir / RECORD).open("w") as f:
        for e in events:
            f.write(json.dumps(e, separators=(",", ":")) + "\n")
    decisions.sort(key=lambda d: int(d["seq"] or 0))
    with (golden_dir / DECISIONS).open("w") as f:
        for d in decisions:
            f.write(json.dumps(d) + "\n")
    meta.update(
        {
            "turns": turns,
            "policy": "scripted",
            "ended": "game over" if counts.get("game_over") else f"stopped after turn {turns}",
            "decisions": len(decisions),
            "record_decisions": len(answered(events)),
            "events": len(events),
            "reached_turn": counts["turn"],
            "casts": counts["casts"],
            "activations": counts["activations"],
            "attacks": counts["attacks"],
            "blocks": counts["blocks"],
            "recorded_on": engine_pin(root) if root else "unknown",
            "note": note,
        }
    )
    (golden_dir / META).write_text(json.dumps(meta, indent=1) + "\n")
    return golden_dir


# ---- replay ----------------------------------------------------------------


@dataclass
class ReplayResult:
    name: str
    mode: str  # "resume" (the feeder) or "seats"
    mismatch: str | None
    seconds: float
    recorded_on: str = "unknown"
    replayed_on: str = "unknown"
    status: dict = field(default_factory=dict)  # the feeder's replay_status.json
    answered: int = 0  # decisions replayed through the seats
    new: list[dict] = field(default_factory=list)  # the new engine record

    @property
    def ok(self) -> bool:
        return self.mismatch is None

    def report(self) -> str:
        if self.mode == "resume":
            head = f"{self.name} through the feeder: {self.status.get('fed')}/{self.status.get('total')} decisions"
        else:
            head = f"{self.name} through the seats: {self.answered} decisions"
        head += f" in {self.seconds:.1f}s"
        if self.recorded_on != self.replayed_on:
            head += f" (recorded on engine {self.recorded_on[:12]}, replayed on {self.replayed_on[:12]})"
        return head + (f"\n{self.mismatch}" if self.mismatch else " — same")


async def replay_resume(client: SeatClient, golden_dir: Path, work_dir: Path, root: Path | None = None) -> ReplayResult:
    """Replay one golden through the engine's feeder and diff the record."""
    meta = load_meta(golden_dir)
    golden = read_jsonl(golden_dir / RECORD)
    decisions = answered(golden)
    # Hold the seats through the last answered decision; the question after
    # it (the one the recording stopped at) reaches a seat, as it did then.
    hold = max((int(e["seq"]) for e in decisions), default=0)
    game_id = f"golden-{meta['name']}-resume-{time.time_ns()}"
    started = time.monotonic()
    await _create(
        client, game_id, meta, golden_dir, work_dir, replay_from=str(golden_dir / RECORD), hold_through_seq=hold
    )
    status: dict = {}
    mismatch: str | None = None
    try:
        status = await _wait_replay(work_dir / STATUS, timeout=60 + 0.5 * len(decisions))
        if status.get("divergence"):
            mismatch = (
                f"the feeder diverged after {status.get('fed')}/{status.get('total')} decisions: {status['divergence']}"
            )
        elif not status.get("done"):
            mismatch = f"the replay did not finish: {status.get('fed')}/{status.get('total')} decisions fed"
        else:
            await _settle(client, game_id, [s["name"] for s in meta["seats"]])
    finally:
        await client.call("end_game", {"game_id": game_id})
    new = read_jsonl(work_dir / ENGINE_RECORD) if (work_dir / ENGINE_RECORD).exists() else []
    diff = compare_records(golden, new)
    mismatch = "\n".join(m for m in (mismatch, diff) if m) or None
    return ReplayResult(
        name=meta["name"],
        mode="resume",
        mismatch=mismatch,
        seconds=time.monotonic() - started,
        recorded_on=str(meta.get("recorded_on", "unknown")),
        replayed_on=engine_pin(root) if root else "unknown",
        status=status,
        new=new,
    )


async def _wait_replay(path: Path, timeout: float) -> dict:
    deadline = time.monotonic() + timeout
    status: dict = {}
    while time.monotonic() < deadline:
        if path.exists():
            try:
                status = json.loads(path.read_text())
            except (OSError, json.JSONDecodeError):
                status = {}
            if status.get("done"):
                return status
        await asyncio.sleep(0.1)
    return status


async def replay_seats(client: SeatClient, golden_dir: Path, work_dir: Path, root: Path | None = None) -> ReplayResult:
    """Replay one scripted golden by driving the seats: every question must
    render as recorded and is answered as recorded; then the engine record
    must match too."""
    meta = load_meta(golden_dir)
    golden = read_jsonl(golden_dir / RECORD)
    stored = {int(d["seq"]): d for d in read_jsonl(golden_dir / DECISIONS)}
    game_id = f"golden-{meta['name']}-seats-{time.time_ns()}"
    seats = [s["name"] for s in meta["seats"]]
    started = time.monotonic()
    await _create(client, game_id, meta, golden_dir, work_dir)
    stop = asyncio.Event()
    answered = 0
    problems: list[str] = []

    async def drive(seat: str) -> None:
        nonlocal answered
        while not stop.is_set():
            r = await _next(client, game_id, seat)
            if r.get("game_over"):
                stop.set()
                return
            if r.get("player_dead"):
                return
            if not r.get("action_pending"):
                continue
            seq = int(r.get("game_seq") or 0)
            d = stored.get(seq)
            if d is None:
                if answered < len(stored):
                    problems.append(
                        f"{seat} was asked a question at seq {seq} ({r.get('action_type')}: {r.get('message')}) "
                        f"that the golden has no decision for; {answered} of {len(stored)} replayed"
                    )
                stop.set()  # past the record (the question the recording stopped at), or diverged
                return
            if d["seat"] != seat:
                problems.append(f"seq {seq} went to {seat}; the golden has it for {d['seat']}")
                stop.set()
                return
            diff = compare_decision(d["decision"], r)
            if diff:
                problems.append(
                    f"the decision at seq {seq} ({seat}, {r.get('action_type')}) renders differently:\n{diff}"
                )
                stop.set()
                return
            a = await client.call("choose_action", {"game_id": game_id, "seat": seat, **d["answer"]})
            if not a.get("success"):
                problems.append(
                    f"seq {seq}: the engine now rejects the recorded answer {d['answer']}: {a.get('error')}"
                )
                stop.set()
                return
            answered += 1

    try:
        await asyncio.gather(*(drive(s) for s in seats))
        if not problems and answered < len(stored):
            problems.append(f"the game ended after {answered} of {len(stored)} recorded decisions")
    finally:
        await client.call("end_game", {"game_id": game_id})
    new = read_jsonl(work_dir / ENGINE_RECORD) if (work_dir / ENGINE_RECORD).exists() else []
    if not problems:
        diff = compare_records(golden, new)
        if diff:
            problems.append(diff)
    return ReplayResult(
        name=meta["name"],
        mode="seats",
        mismatch="\n".join(problems) or None,
        seconds=time.monotonic() - started,
        recorded_on=str(meta.get("recorded_on", "unknown")),
        replayed_on=engine_pin(root) if root else "unknown",
        answered=answered,
        new=new,
    )


# ---- import a real game ----------------------------------------------------


def played_game_dir(arg: Path) -> Path:
    """`goldens import`'s argument: a directory as given, or a game id on
    `$FULLPOD_HOME`, read through the archive (`GameArchive.game_dir`), so
    a game that is only in the bucket is fetched first."""
    if arg.is_dir() or len(arg.parts) != 1:
        return arg
    from fullpod_server.archive import GameArchive

    return GameArchive.from_env().game_dir(str(arg))


def import_game(game_dir: Path, name: str, out_dir: Path = GOLDENS_DIR, note: str = "") -> Path:
    """A played game's directory (`$FULLPOD_HOME/games/<id>`) as a golden:
    its engine record and decks, the seed from `game.created`, each engine
    username's deck found by the hash the record carries. Refuses a game
    with XMage CPU seats (their choices are not in the record)."""
    events = read_jsonl(game_dir / "events.jsonl")
    created = next((e["data"] for e in events if e.get("type") == "game.created"), None)
    if created is None:
        raise SystemExit(f"{game_dir}: no game.created in events.jsonl")
    if created.get("cpu_seats"):
        raise SystemExit(f"{game_dir}: has XMage CPU seats ({created['cpu_seats']}); a CPU game never replays")
    if created.get("seed") is None:
        raise SystemExit(f"{game_dir}: unseeded game")
    record = read_jsonl(game_dir / ENGINE_RECORD)
    if not record or record[0].get("type") != "game_start":
        raise SystemExit(f"{game_dir}: no engine record")
    display: dict = created.get("display") or {}
    seat_of_label = {v: k for k, v in (created.get("seat_labels") or {}).items()}
    deck_hashes: dict = created.get("deck_hashes") or {}
    dcks = {hashlib.sha256(p.read_bytes()).hexdigest()[:16]: p for p in game_dir.glob("*.dck")}
    golden_dir = out_dir / name
    if golden_dir.exists():
        shutil.rmtree(golden_dir)
    golden_dir.mkdir(parents=True)
    seats = []
    for p in record[0]["players"]:
        user = p["name"]
        seat_id = seat_of_label.get(display.get(user, ""))
        dck = dcks.get(deck_hashes.get(seat_id, ""))
        if seat_id is None or dck is None:
            raise SystemExit(f"{game_dir}: can't tell which .dck {user} played (seat {seat_id}, hashes {deck_hashes})")
        dst = golden_dir / f"{seat_id.lower()}-{dck.stem}.dck"
        shutil.copy(dck, dst)
        seat = {"name": user, "deck": dst.name}
        if seat_id.startswith("AI-"):
            seat["offer_mana_sources"] = False
        seats.append(seat)
    shutil.copy(game_dir / ENGINE_RECORD, golden_dir / RECORD)
    fmt = "commander" if "Commander" in str(created.get("format", "Commander")) else "duel"
    meta = {
        "name": name,
        "format": fmt,
        "seed": created["seed"],
        "seats": seats,
        "offer_mana_sources": True,
        "policy": "played",
        "decisions": len(answered(record)),
        "events": len(record),
        "recorded_on": str((created.get("engine") or {}).get("pin", "unknown")),
        "source_game": game_dir.name,
        "note": note,
    }
    (golden_dir / META).write_text(json.dumps(meta, indent=1) + "\n")
    return golden_dir


# ---- CLI -------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m fullpod_server.goldens", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    rec = sub.add_parser("record", help="play a scripted game and write it as a golden")
    rec.add_argument("name")
    rec.add_argument(
        "--deck",
        action="append",
        required=True,
        help="golden deck or precon slug, deck .json or .dck; one per seat",
    )
    rec.add_argument("--seed", type=int, default=1)
    rec.add_argument("--turns", type=int, default=8, help="stop at the end of this turn")
    rec.add_argument("--format", default="commander", choices=["commander", "duel"])
    rec.add_argument("--prefer", action="append", default=[], help="a card name to play or target first when offered")
    rec.add_argument(
        "--offer-mana-sources", action="store_true", help="the person's view: lands offered as taps at priority"
    )
    rec.add_argument(
        "--remember",
        action="store_true",
        help='answer every "always?" yes/no with yes, remembered for that ability; auto-order every run of triggers',
    )
    rec.add_argument("--note", default="")
    rep = sub.add_parser("replay", help="replay goldens both ways and diff (all by default)")
    rep.add_argument("names", nargs="*")
    imp = sub.add_parser("import", help="a played game (its directory, or its id on this home) as a golden")
    imp.add_argument("game_dir", type=Path)
    imp.add_argument("name")
    imp.add_argument("--note", default="")
    args = ap.parse_args(argv)

    if args.cmd == "import":
        out = import_game(played_game_dir(args.game_dir), args.name, note=args.note)
        print(f"wrote {out} — replay it: python -m fullpod_server.goldens replay {args.name}", file=sys.stderr)
        return 0

    root = engine_root()
    why = engine_missing(root)
    if why:
        print(why, file=sys.stderr)
        return 2
    proc = SeatProcess(data_path("goldens"), root)
    print(f"starting the seat host from {root} (pin {proc.pin[:12]})…", file=sys.stderr)
    proc.start()
    try:
        return asyncio.run(_run(proc, args))
    finally:
        proc.stop()


async def _run(proc: SeatProcess, args) -> int:
    client = await proc.connect()
    try:
        if args.cmd == "record":
            out = await record(
                client,
                name=args.name,
                decks=args.deck,
                seed=args.seed,
                turns=args.turns,
                fmt=args.format,
                note=args.note,
                prefer=tuple(args.prefer),
                remember=args.remember,
                offer_mana_sources=args.offer_mana_sources,
                root=proc.root,
            )
            m = load_meta(out)
            print(
                f"wrote {out}: {m['decisions']} decisions, {m['events']} events, reached turn {m['reached_turn']}; "
                f"{m['casts']} casts, {m['activations']} activations, {m['attacks']} attacks, {m['blocks']} blocks",
                file=sys.stderr,
            )
            return 0
        dirs = golden_dirs()
        if args.names:
            dirs = [d for d in dirs if d.name in args.names]
            missing = set(args.names) - {d.name for d in dirs}
            if missing:
                print(f"no such golden: {', '.join(sorted(missing))}", file=sys.stderr)
                return 2
        if not dirs:
            print(f"no goldens under {GOLDENS_DIR}", file=sys.stderr)
            return 2
        failed = 0
        for d in dirs:
            work = proc.data_dir / "replays" / d.name
            shutil.rmtree(work, ignore_errors=True)
            runs = [replay_resume(client, d, work / "resume", root=proc.root)]
            if has_decisions(d):
                runs.append(replay_seats(client, d, work / "seats", root=proc.root))
            for run in runs:
                r = await run
                known = known_failure(d, r.mode)
                if r.ok and known:
                    print(f"FIXED {r.report()} — drop known_failures[{r.mode!r}] ({known})", file=sys.stderr)
                    failed += 1
                elif r.ok:
                    print("OK    " + r.report(), file=sys.stderr)
                elif known:
                    print(f"KNOWN {r.name} through the {r.mode}: {known}", file=sys.stderr)
                else:
                    print("DIFF  " + r.report(), file=sys.stderr)
                    failed += 1
        return 1 if failed else 0
    finally:
        await client.close()


if __name__ == "__main__":
    sys.exit(main())
