"""XMage-backed game driver: real rules-enforced Magic with you in seat 1.

The engine is one JVM (`seat_engine.py`, docs/rearch.md) hosting the game
in-process. This driver creates the game over the seat host's socket,
drives every human seat (`next_decision` / `choose_action`, routed to the
browser through the DecisionRouter) and every LLM seat (`pilot.py`), and
tails the engine's own record (`server_game_events.jsonl`, written in the
game dir by the engine's collector) into the event stream. The decision
JSON is what mage-bench's bridge published, translated by
`bridge_protocol.py`; the client sees only the event stream.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
import re
from dataclasses import dataclass, field
from pathlib import Path

from fullpod_server.bridge_protocol import (
    action_args_for,
    decision_meta,
    is_empty_priority_window,
    is_game_over,
    label_for_choice,
    options_for,
    should_auto_pass,
    summarize_decision,
    unassigned_blocks,
)
from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.features import anthropic_api_key, llm_enabled
from fullpod_server.gameplan import (
    compose_system_prompt,
    entries_from_dck,
    get_or_generate,
)
from fullpod_server.pilot import PILOT_RULES, LLMPilot
from fullpod_server.seat_engine import engine_pin, engine_version

logger = logging.getLogger(__name__)

HUMAN_SEAT = "You"
AI_SEAT = "Haiku Rival"

# How long one next_decision may wait on the host before it comes back empty
# (the loop just asks again); the socket call gets a little longer.
DECISION_WAIT_MS = 60_000


def _pick_decks(rng: random.Random, n: int = 2, lookup=None) -> list[dict]:
    """n distinct precons, each with its commander on an SB: line (PreconStore
    infers it for the lists that keep the commander in the mainboard)."""
    from fullpod_server.precons import PreconStore

    store = PreconStore()
    ids = store.ids()
    assert len(ids) >= n, f"need at least {n} precons in {store.precon_dir}"
    decks = [store.get(i, lookup) for i in rng.sample(ids, n)]
    return [d for d in decks if d is not None]


@dataclass
class AISeat:
    seat: str  # stream seat id, "AI-1"
    user: str  # engine username, "AI1-<gid>"
    deck: dict
    dck: Path
    label: str
    prompt_path: Path | None = None
    cpu: bool = False  # XMage's built-in AI: no LLM pilot, no gameplan, no bridge
    llm_errors: int = 0  # from the pilot's log tail (health page)
    llm_calls: int = 0
    llm_invalid: int = 0  # answers the engine or the option list rejected (in-house pilot)
    gave_up: bool = False


@dataclass
class HumanSeat:
    seat: str  # stream seat id: "You" for the host, "P2".. for guests at a table
    user: str  # engine username (the bridge's login)
    dck: Path
    label: str
    person: str | None = None  # who sits here (account or anon client id)
    # The newest game_seq this seat has been sent, so boards never go backwards.
    board_seq: int = -1
    board_sig: str = ""


# Keys whose values are engine usernames on purpose (the client's own map,
# the seat→person map): never rewrite inside these.
_RAW_KEYS = frozenset({"display", "seat_people", "user", "username"})


def make_prettifier(display: dict[str, str]):
    """An EventStream rewrite that replaces engine usernames (`AI1-2d5933`,
    `You-006-af5a`, `CPU2-…`) with display names in every string of an event,
    so the log, prompts, option labels, board player names and results all
    read the same. Longest names first so a prefix can't shadow a longer one."""
    names = sorted((k for k in display if k and display[k] and display[k] != k), key=len, reverse=True)
    if not names:
        return lambda _t, d: d
    pattern = re.compile("|".join(re.escape(n) for n in names))

    def sub(s: str) -> str:
        return pattern.sub(lambda m: display[m.group(0)], s) if s else s

    def walk(v, key=None):
        if key in _RAW_KEYS:
            return v
        if isinstance(v, str):
            return sub(v)
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, dict):
            return {k: walk(x, k) for k, x in v.items()}
        return v

    return lambda _t, d: walk(d)


def commander_of(deck: dict) -> str | None:
    """Commander name from a deck record's dck lines ("SB: 1 [SET:NUM] Name")."""
    for line in deck.get("cards") or []:
        if line.startswith("SB:"):
            m = re.match(r"^SB:\s*\d+\s+(?:\[[^\]]*\]\s*)?(.+?)\s*$", line)
            if m:
                return m.group(1)
    return None


def ai_label(deck: dict) -> str:
    """The AI seat is named after what it's piloting: its commander, else the deck."""
    return commander_of(deck) or deck.get("name") or AI_SEAT


def _dck_hash(path: Path) -> str:
    """Identity of a seat's exact decklist (the .dck the engine loaded)."""
    import hashlib

    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    except OSError:
        return "unknown"


def _write_dck(game_dir: Path, name: str, cards: list[str]) -> Path:
    safe = name.replace(" ", "-").replace("'", "").replace("/", "-")
    path = game_dir / f"{safe}.dck"
    path.write_text("\n".join(cards) + "\n")
    return path


@dataclass
class _SeatPlan:
    """What `_assemble_seats` decided, read by the steps after it."""

    suffix: str
    human_dck: Path
    human_name: str
    human_strategy: str
    human_label: str
    guest_seats: list[HumanSeat]
    llm_seats: list[AISeat]
    seat_labels: dict
    seat_people: dict
    deck_hashes: dict


@dataclass
class XMageGame:
    stream: EventStream
    router: DecisionRouter
    game_dir: Path
    engine: object | None = None  # SeatEngine (the app's); None only in tests
    human_deck_dck: str | None = None
    human_deck_name: str | None = None
    # Card index (oracle text) for gameplan generation; None = pilot plays without a plan.
    card_index: object | None = None
    # AI seats: deck records ({name, strategy, cards}); None entries = random
    # precon (distinct). `ai_deck` is the 1v1 alias. 1-3 AI seats.
    ai_deck: dict | None = None
    ai_decks: list[dict | None] = field(default_factory=list)
    ai_seats: list[AISeat] = field(default_factory=list)
    # Human display name (lobby setting); the seat id stays "You".
    player_name: str | None = None
    owner: str | None = None  # account the game (and its spend) belongs to
    host_person: str | None = None  # person id of the "You" seat (websocket → seat mapping)
    # Extra human seats at a table: [{person, name, dck, deck_name}] (docs/multiplayer-pods.md).
    guests: list[dict] = field(default_factory=list)
    human_seats: list[HumanSeat] = field(default_factory=list)
    # Per-seat smart-stops override (None = the game default `full_control`).
    full_control_by_seat: dict[str, bool] = field(default_factory=dict)
    client: object | None = None  # SeatClient, opened per game
    _pilots: list[asyncio.Task] = field(default_factory=list)
    human_user: str = "You"
    ai_user: str = "AI"
    # Stops: False = Arena-style (main phases, blocks, EOT, non-empty stack);
    # True = ask at every priority window. Toggled live from the client.
    full_control: bool = False
    _display: dict = field(default_factory=dict)
    _engine_offset: int = 0
    seed: int | None = None  # the engine RNG seed for this game (game.created)
    # Resume (docs/save-resume.md): the engine's replay feeder answers this
    # recorded log first; no seat sees a question at or below the hold.
    resume_from: Path | None = None
    resume_hold_seq: int = 0
    resume_seed: int | None = None
    resume_total: int = 0
    _replay_failed: asyncio.Event = field(default_factory=asyncio.Event)
    _replay_failure: str = ""
    _finished: bool = False
    _started: float = 0.0

    async def run(self) -> None:
        specs_preview = list(self.ai_decks) if (self.ai_decks or self.guests) else [self.ai_deck]
        if any(not (d and d.get("cpu")) for d in specs_preview):
            assert anthropic_api_key(), "ANTHROPIC_API_KEY required for LLM seats (env or .env)"
        rng = random.Random()
        try:
            await self._run(rng)
        finally:
            await self._cleanup()

    async def _run(self, rng: random.Random) -> None:
        """One game, start to finish: decide who sits where with which deck,
        announce it on the stream, prepare gameplans, create the game on the
        engine, start the pilots, then run the human loops until it ends."""
        started = asyncio.get_running_loop().time()
        plan = await self._assemble_seats(rng)
        await self._announce_seats(plan)
        await self._prepare_gameplans(plan.llm_seats)
        self.human_seats = [
            HumanSeat(
                seat=HUMAN_SEAT,
                user=self.human_user,
                dck=plan.human_dck,
                label=plan.human_label,
                person=self.host_person,
            ),
            *plan.guest_seats,
        ]
        seats = [{"name": h.user, "kind": "seat", "deck": str(h.dck)} for h in self.human_seats]
        # LLM pilots sit in seats too — answered by the model instead of a person.
        seats += [
            {"name": a.user, "kind": "cpu" if a.cpu else "seat", "deck": str(a.dck), "skill": 6} for a in self.ai_seats
        ]
        assert self.engine is not None, "seat engine not started"
        self.client = await self.engine.connect()  # type: ignore[attr-defined]
        created = await self.client.call(  # type: ignore[attr-defined]
            "create_game",
            {
                "game_id": self.game_dir.name,
                "format": "commander",
                "seed": self.seed,
                "game_log_dir": str(self.game_dir),
                "seats": seats,
                # A person decides what pays for a spell by tapping sources first
                # (Crystal Vein's sacrifice, not the Forest); the engine pays the rest.
                "offer_mana_sources": True,
                # Resume: the engine's replay feeder answers the recorded decisions
                # first; no seat sees a question at or below the hold.
                **(
                    {"replay_from": str(self.resume_from), "hold_through_seq": self.resume_hold_seq}
                    if self.resume_from is not None
                    else {}
                ),
            },
        )
        if not created.get("ok"):
            raise RuntimeError(f"the engine couldn't create the game: {created.get('error')}")
        for h in self.human_seats:
            await self.stream.append("engine.message", {"text": f"{h.label} seated"})
        for a in plan.llm_seats:
            # Pilots keep the auto-tapper: mana sources aren't offered at priority.
            await self.client.call("set", {"game_id": self.game_dir.name, "seat": a.user, "offer_mana_sources": False})  # type: ignore[attr-defined]
            system_prompt = a.prompt_path.read_text() if a.prompt_path else PILOT_RULES
            pilot = LLMPilot(self, a, system_prompt, anthropic_api_key())
            self._pilots.append(asyncio.create_task(pilot.run(), name=f"pilot-{a.seat}"))
        await self._play(started)

    async def _assemble_seats(self, rng: random.Random) -> _SeatPlan:
        """Who sits where, with which deck and which engine username. Sets
        `ai_seats`, `human_user`, `_display` (engine usernames → labels; from
        here on nothing downstream sees a username) and `seed`; returns the
        plan the later steps read."""
        # Per-game unique XMage usernames so a stray process from a prior game
        # can't collide with this one (duplicate usernames kick each other on
        # the shared server). Display labels stay clean via _display.
        suffix = self.game_dir.name[:6]
        self.human_user = f"You-{suffix}"

        # Seats: the human + 1-3 AIs. Unspecified AI decks are distinct random precons.
        specs: list[dict | None] = list(self.ai_decks) if (self.ai_decks or self.guests) else [self.ai_deck]
        assert 0 <= len(specs) <= 3, f"0-3 AI seats, got {len(specs)}"
        assert len(specs) + len(self.guests) >= 1, "a game needs at least two seats"
        lookup = getattr(self.card_index, "get", None)
        randoms = _pick_decks(rng, 1 + sum(1 for d in specs if d is None or not d.get("cards")), lookup)
        human_deck = randoms.pop()
        self.ai_seats = []
        for i, spec in enumerate(specs, start=1):
            cpu = bool(spec and spec.get("cpu"))
            deck = spec if spec is not None and spec.get("cards") else randoms.pop()
            self.ai_seats.append(
                AISeat(
                    seat=f"AI-{i}",
                    user=f"CPU{i}-{suffix}" if cpu else f"AI{i}-{suffix}",
                    deck=deck,
                    dck=_write_dck(self.game_dir, f"ai{i}-{deck['name']}", deck["cards"]),
                    label=ai_label(deck) + (" (CPU)" if cpu and llm_enabled() else ""),
                    cpu=cpu,
                )
            )
        self.ai_user = self.ai_seats[0].user if self.ai_seats else "AI"  # 1v1 alias
        # Display labels: engine usernames -> what people see. The AI is named
        # after its commander; the human after their chosen name.
        human_label = (self.player_name or "").strip()[:24] or HUMAN_SEAT
        guest_seats: list[HumanSeat] = []
        for i, g in enumerate(self.guests, start=2):
            g_dck = self.game_dir / f"guest{i}.dck"
            g_dck.write_text(g["dck"])
            guest_seats.append(
                HumanSeat(
                    seat=f"P{i}",
                    user=f"P{i}-{suffix}",
                    dck=g_dck,
                    label=(g.get("name") or f"Player {i}")[:24],
                    person=g.get("person"),
                )
            )
        self._display = {
            self.human_user: human_label,
            **{h.user: h.label for h in guest_seats},
            **{a.user: a.label for a in self.ai_seats},
        }
        self.stream.rewrite = make_prettifier(self._display)

        # Use the player's chosen deck if provided, else a random precon.
        if self.human_deck_dck:
            human_name = self.human_deck_name or "Your deck"
            human_dck = self.game_dir / "human.dck"
            human_dck.write_text(self.human_deck_dck)
            human_strategy = ""
        else:
            human_name = human_deck["name"]
            human_dck = _write_dck(self.game_dir, human_deck["name"], human_deck["cards"])
            human_strategy = human_deck.get("strategy", "")

        # Seed + provenance (docs/save-resume.md): the engine RNG is seeded per
        # game (the seed rides on create_game), and what a resume would have to
        # reproduce is written down — the seed, the engine build, and each
        # seat's exact decklist. A resume replays the record under its own seed.
        self.seed = self.resume_seed if self.resume_from is not None else rng.getrandbits(62)
        deck_hashes = {HUMAN_SEAT: _dck_hash(human_dck)}
        deck_hashes.update({h.seat: _dck_hash(h.dck) for h in guest_seats})
        deck_hashes.update({a.seat: _dck_hash(a.dck) for a in self.ai_seats})
        return _SeatPlan(
            suffix=suffix,
            human_dck=human_dck,
            human_name=human_name,
            human_strategy=human_strategy,
            human_label=human_label,
            guest_seats=guest_seats,
            llm_seats=[a for a in self.ai_seats if not a.cpu],
            seat_labels={
                HUMAN_SEAT: human_label,
                **{h.seat: h.label for h in guest_seats},
                **{a.seat: a.label for a in self.ai_seats},
            },
            seat_people={HUMAN_SEAT: self.host_person, **{h.seat: h.person for h in guest_seats}},
            deck_hashes=deck_hashes,
        )

    async def _announce_seats(self, plan: _SeatPlan) -> None:
        """`game.created` (or `game.resumed` — same id, same stream, new
        engine usernames mapped to the same labels) and one `seat.joined`
        per seat: the record everything downstream is derived from."""
        stream = self.stream
        if self.resume_from is not None:
            await stream.append(
                "game.resumed",
                {
                    "seat_labels": plan.seat_labels,
                    "display": dict(self._display),
                    "seed": self.seed,
                    "replaying": self.resume_total,
                    "hold_seq": self.resume_hold_seq,
                    "engine": self._engine_info(),
                },
            )
            return
        n_players = 1 + len(plan.guest_seats) + len(self.ai_seats)
        await stream.append(
            "game.created",
            {
                "players": [HUMAN_SEAT, *(h.seat for h in plan.guest_seats), *(a.seat for a in self.ai_seats)],
                "mode": "xmage",
                "format": "Commander (1v1)" if n_players == 2 else f"Commander ({n_players} players)",
                "seat_labels": plan.seat_labels,
                "display": dict(self._display),
                "owner": self.owner,
                "seat_people": plan.seat_people,
                "human_seats": [HUMAN_SEAT, *(h.seat for h in plan.guest_seats)],
                "seed": self.seed,
                "engine": self._engine_info(),
                "deck_hashes": plan.deck_hashes,
                "cpu_seats": [a.seat for a in self.ai_seats if a.cpu],
            },
        )
        await stream.append("seat.joined", {"deck": plan.human_name, "strategy": plan.human_strategy}, seat=HUMAN_SEAT)
        for h, g in zip(plan.guest_seats, self.guests, strict=True):
            await stream.append(
                "seat.joined", {"deck": g.get("deck_name") or "Their deck", "strategy": ""}, seat=h.seat
            )
        for a in self.ai_seats:
            await stream.append(
                "seat.joined",
                {
                    "deck": a.deck["name"],
                    "strategy": a.deck.get("strategy", ""),
                    "ai_deck_id": a.deck.get("ai_deck_id"),
                    "cpu": a.cpu,
                },
                seat=a.seat,
            )

    async def _prepare_gameplans(self, llm_seats: list[AISeat]) -> None:
        """Each AI's gameplan: cached per decklist, generated once. It becomes the
        pilot's system prompt suffix — the cached stable prefix. In parallel."""
        if self.card_index is None or not llm_seats:
            return
        names = ", ".join(a.deck["name"] for a in llm_seats)
        await self.stream.append(
            "engine.message", {"text": f"Preparing the AI gameplan{'s' if len(llm_seats) > 1 else ''} for {names}…"}
        )
        await asyncio.gather(*(self._prepare_gameplan(a) for a in llm_seats))

    async def _prepare_gameplan(self, seat: AISeat) -> None:
        """Generate/load this seat's gameplan into a system-prompt file; loud but non-fatal."""
        deck = seat.deck
        try:
            entries = entries_from_dck(deck["cards"])
            plan = await asyncio.to_thread(
                get_or_generate,
                deck["name"],
                entries,
                self.card_index.get,
                anthropic_api_key(),
            )
            seat.prompt_path = self.game_dir / f"{seat.seat}-system-prompt.md"
            seat.prompt_path.write_text(compose_system_prompt(PILOT_RULES, deck["name"], plan["plan"]))
            await self.stream.append(
                "ai.gameplan",
                {"deck": deck["name"], "hash": plan["hash"], "cached": plan["cached"], "plan": plan["plan"]},
                seat=seat.seat,
            )
        except Exception as exc:  # the game is the product: play on without a plan, loudly
            logger.exception("gameplan generation failed")
            await self.stream.append(
                "error",
                {
                    "message": f"{seat.label}: gameplan unavailable ({type(exc).__name__}: {exc}); the AI plays without one"
                },
            )
            seat.prompt_path = None

    async def _play(self, started: float) -> None:
        """Run the human loops to the end with the engine-record tail (and the
        replay watch on a resume) alongside; then make sure the winner reaches
        the stream."""
        tails = [
            asyncio.create_task(self._tail_engine_events()),
            *([asyncio.create_task(self._watch_replay())] if self.resume_from is not None else []),
        ]
        final: dict | None = None
        self._started = started
        try:
            final = await self._human_loops()
        finally:
            for t in tails:
                t.cancel()
            # The host reports game over before the engine's game_end line is
            # tailed; drain once more so the winner reaches the stream, and fall
            # back to the host's result if the engine never wrote one.
            with contextlib.suppress(Exception):
                await self._drain_engine_events()
            if final is not None and not self._finished and not final.get("resume_failed"):
                await self._emit_finished_from_host(final)

    async def _emit_board(self, h: HumanSeat, data: dict) -> None:
        """board.state for a seat: never older than the last one it was sent and
        never the same board twice. Same game_seq is not the same board — the
        engine's seq doesn't tick on every view change — so the gate is content."""
        seq = data.get("game_seq")
        if isinstance(seq, int):
            if seq < h.board_seq:
                return
            h.board_seq = seq
        sig = json.dumps(data.get("board"), sort_keys=True, separators=(",", ":"))
        if sig == h.board_sig and not data.get("moves"):
            return
        h.board_sig = sig
        await self.stream.append("board.state", data, seat=h.seat)

    async def _watch_replay(self) -> None:
        """Follow the feeder's replay_status.json: progress into the log, and
        a divergence into game.resume_failed (the game stays paused, read-only)."""
        path = self.game_dir / "replay_status.json"
        last_said = -1
        while True:
            status: dict | None = None
            if path.exists():
                with contextlib.suppress(OSError, json.JSONDecodeError):
                    status = json.loads(await asyncio.to_thread(path.read_text))
            if status:
                fed, total = int(status.get("fed") or 0), int(status.get("total") or self.resume_total)
                if status.get("divergence"):
                    why = str(status["divergence"])
                    self._replay_failure = why
                    await self.stream.append("game.resume_failed", {"why": why, "fed": fed, "total": total})
                    await self.stream.append(
                        "error",
                        {
                            "message": f"Couldn't resume: the game didn't replay the same way ({why}). It stays replayable."
                        },
                    )
                    self._replay_failed.set()
                    return
                if status.get("done"):
                    await self.stream.append("engine.message", {"text": f"Resumed — replayed {fed} decisions."})
                    return
                step = max(1, total // 10)
                if last_said < 0 or fed // step != last_said // step:
                    last_said = fed
                    await self.stream.append("engine.message", {"text": f"Replaying decisions… {fed}/{total}"})
            await asyncio.sleep(0.5)

    async def _tail_engine_events(self) -> None:
        """Forward server_game_events.jsonl into the stream as it grows."""
        while True:
            await self._drain_engine_events()
            await asyncio.sleep(0.5)

    async def _drain_engine_events(self) -> None:
        """Forward every complete new line of the engine's event log."""
        path = self.game_dir / "server_game_events.jsonl"
        if not path.exists():
            return
        text = await asyncio.to_thread(path.read_text)
        for line in text[self._engine_offset :].splitlines(keepends=True):
            if not line.endswith("\n"):
                break
            self._engine_offset += len(line)
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                continue
            await self._forward_engine_event(raw)

    async def _emit_finished_from_host(self, result: dict) -> None:
        """game.finished from the host's own game-over result (no engine game_end seen)."""
        winner = result.get("winner")
        if result.get("player_dead") and not winner:
            text = "You lost"
        elif winner:
            text = f"Winner: {self._display.get(winner, winner)}"
        else:
            text = "Game over"
        self._finished = True
        await self.stream.append("game.finished", {"result": text, "source": "host"})

    def _engine_info(self) -> dict:
        """What the game was played on, recorded on game.created; a resume needs the same."""
        return {"xmage": engine_version(), "pin": engine_pin(), "kind": "seat"}

    def health(self) -> dict:
        """Per-seat pilot facts for the admin health page."""
        return {
            "pilots": {
                a.seat: {
                    "label": a.label,
                    "llm_calls": a.llm_calls,
                    "llm_errors": a.llm_errors,
                    "llm_invalid": a.llm_invalid,
                    "gave_up": a.gave_up,
                }
                for a in self.ai_seats
                if not a.cpu
            },
            "cpu_seats": [a.seat for a in self.ai_seats if a.cpu],
        }

    async def _forward_engine_event(self, raw: dict) -> None:
        etype = raw.get("type")
        # Replaying a record re-emits everything the stream already has (same
        # seqs, by construction); only what comes after the record is new.
        if self.resume_from is not None and etype != "game_end":
            seq = raw.get("seq")
            if isinstance(seq, int) and seq <= self.resume_hold_seq:
                return
        if etype == "turn_change":
            actor = self._display.get(raw.get("active_player"), raw.get("active_player"))
            await self.stream.append(
                "engine.message", {"text": f"— Turn {raw.get('turn')} ({actor}) —", "game_seq": raw.get("seq")}
            )
        elif etype == "game_action":
            await self.stream.append("engine.message", {"text": raw.get("message", ""), "game_seq": raw.get("seq")})
        elif etype == "decision" and raw.get("player") in {a.user for a in self.ai_seats}:
            seat = next(a.seat for a in self.ai_seats if a.user == raw.get("player"))
            response = raw.get("response") or {}
            label = response.get("name") or response.get("value") or response.get("type")
            await self.stream.append(
                "decision.taken",
                {"request_id": f"engine-{raw.get('seq')}", "choice": str(label), "label": str(label)},
                seat=seat,
            )
        elif etype == "game_end":
            if self._finished:
                return
            self._finished = True
            winner = raw.get("winner")
            await self.stream.append(
                "game.finished",
                {
                    "result": f"Winner: {self._display.get(winner, winner)}",
                    "winner": self._display.get(winner, winner),
                    "life_totals": {self._display.get(k, k): v for k, v in (raw.get("life_totals") or {}).items()},
                },
            )

    def stops_for(self, seat: str) -> bool:
        return self.full_control_by_seat.get(seat, self.full_control)

    async def _human_loops(self) -> dict:
        """One loop per human seat; the game is over when any of them sees it.
        On a resume, a replay that diverges ends the session too (no
        game.finished: the game stays paused, read-only, with the reason)."""
        tasks = [asyncio.create_task(self._human_loop(h), name=f"seat-{h.seat}") for h in self.human_seats]
        if self.resume_from is not None:
            tasks.append(asyncio.create_task(self._replay_failed.wait(), name="replay-failed"))
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            first = next(iter(done))
            if first.get_name() == "replay-failed":
                return {"resume_failed": self._replay_failure}
            return first.result()
        finally:
            for t in tasks:
                t.cancel()
            for t in tasks:
                with contextlib.suppress(BaseException):
                    await t

    async def _relay_chat(self, h: HumanSeat, result: dict) -> None:
        """The engine's messages to this seat — "[System] Couldn't pay for X…"
        when a cast is cancelled for lack of mana — arrive as `recent_chat` on
        the next result. Each is delivered once, to that seat."""
        for line in result.get("recent_chat") or []:
            text = str(line)
            if text.startswith("[System] "):
                await self.stream.append("engine.message", {"text": text.removeprefix("[System] ")}, seat=h.seat)

    async def _next(self, h: HumanSeat) -> dict:
        assert self.client is not None
        return await self.client.call(  # type: ignore[attr-defined]
            "next_decision",
            {"game_id": self.game_dir.name, "seat": h.user, "timeout_ms": DECISION_WAIT_MS},
            timeout=DECISION_WAIT_MS / 1000 + 15,
        )

    async def _answer(self, h: HumanSeat, args: dict) -> dict:
        assert self.client is not None
        return await self.client.call("choose_action", {"game_id": self.game_dir.name, "seat": h.user, **args})  # type: ignore[attr-defined]

    async def _human_loop(self, h: HumanSeat) -> dict:
        """Drive one human seat until the game ends; returns the final result."""
        result = await self._next(h)
        if h.seat == HUMAN_SEAT:
            elapsed = asyncio.get_running_loop().time() - self._started
            await self.stream.append(
                "engine.message", {"text": f"Table ready in {elapsed:.0f}s", "setup_seconds": round(elapsed, 1)}
            )
        while True:
            await self._relay_chat(h, result)
            if is_game_over(result):
                return result
            if not result.get("action_pending"):
                result = await self._next(h)
                continue
            board = result.get("board")
            if board:
                await self._emit_board(h, {"board": board, "game_seq": result.get("game_seq")})
            if is_empty_priority_window(result) or should_auto_pass(result, h.user, self.stops_for(h.seat)):
                await self._answer(h, {"choice": "no"})
                result = await self._next(h)
                continue
            choice = await self.router.ask(
                h.seat,
                summarize_decision(result),
                options_for(result),
                meta=decision_meta(result),
                labeler=lambda c: (
                    "Undo (to the start of this turn)"
                    if c == "__undo__:0"
                    else "Undo (to the start of last turn)"
                    if c.startswith("__undo__")
                    else label_for_choice(c)
                ),
            )
            if choice.startswith("__undo__:"):
                turns = int(choice.split(":", 1)[1] or 0)
                rb = await self.client.call("rollback", {"game_id": self.game_dir.name, "seat": h.user, "turns": turns})  # type: ignore[attr-defined]
                if not rb.get("success"):
                    await self.stream.append(
                        "engine.message",
                        {"text": f"Undo not possible: {rb.get('error') or 'the engine declined'}"},
                        seat=h.seat,
                    )
                result = await self._next(h)
                continue
            answered = await self._answer(h, action_args_for(choice))
            if not answered.get("success"):
                note = f"Engine rejected that: {answered.get('error')}"
                if answered.get("retryable", True):
                    # The question is still pending; next_decision returns it again.
                    await self.stream.append("engine.message", {"text": note}, seat=h.seat)
                else:
                    await self.stream.append("error", {"message": note}, seat=h.seat)
                result = await self._next(h)
                continue
            result = await self._next(h)
            if choice.startswith("blk:"):
                lost = unassigned_blocks(choice, result)
                if lost:
                    names = {
                        c.get("id"): c.get("name")
                        for p in (result.get("board") or [])
                        for c in (p.get("battlefield") or [])
                    }
                    for b_id, a_id in lost:
                        await self.stream.append(
                            "engine.message",
                            {
                                "text": f"{names.get(b_id, b_id)} can't block {names.get(a_id, a_id)} — the engine left it unassigned"
                            },
                            seat=h.seat,
                        )

    async def _cleanup(self) -> None:
        for t in self._pilots:
            t.cancel()
        for t in self._pilots:
            with contextlib.suppress(BaseException):
                await t
        if self.client is not None:
            with contextlib.suppress(Exception):
                await asyncio.shield(self.client.call("end_game", {"game_id": self.game_dir.name}, timeout=15))  # type: ignore[attr-defined]
            with contextlib.suppress(Exception):
                await self.client.close()  # type: ignore[attr-defined]
        await asyncio.sleep(0)
