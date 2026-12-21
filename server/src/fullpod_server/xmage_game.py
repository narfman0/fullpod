"""XMage-backed game driver: real rules-enforced Magic with you in seat 1.

The engine is one JVM (`seat_engine.py`, docs/rearch.md) hosting the game
in-process. This driver creates the game over the seat host's socket,
drives every human seat (`next_decision` / `choose_action`, routed to the
browser through the DecisionRouter) and every LLM seat (`pilot.py`), and
tails the engine's own record (`server_game_events.jsonl`, written in the
game dir by the engine's collector) into the event stream. The decision
JSON (docs/engine.md) is translated by `bridge_protocol.py`; the client
sees only the event stream.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from fullpod_server import llm, prom
from fullpod_server.bridge_protocol import LoopWatch, PassUntil, Repeat, check_engine_alive
from fullpod_server.credits import credits
from fullpod_server.decisions import DecisionRouter
from fullpod_server.engine_record import drain_engine_events, emit_finished_from_host, tail_engine_events, watch_replay
from fullpod_server.events import EventStream
from fullpod_server.features import llm_enabled
from fullpod_server.gameplan import (
    compose_system_prompt,
    entries_from_dck,
    get_or_generate,
    needs_generation,
)
from fullpod_server.history import SNAPSHOT_FILE
from fullpod_server.mats import dck_commanders, seat_mat
from fullpod_server.pilot import PILOT_RULES, LLMPilot
from fullpod_server.seat_engine import engine_pin, engine_version
from fullpod_server.seat_loop import human_loops
from fullpod_server.seats import AI_SEAT, CPU_SPEEDS, HUMAN_SEAT, AISeat, HumanSeat, cpu_speed_of, cpu_think_secs

logger = logging.getLogger(__name__)


# How long one next_decision may wait on the host before it comes back empty
# (the loop just asks again); the socket call gets a little longer.
DECISION_WAIT_MS = 60_000

# The XMage CPU's think (docs/ai-opponents.md "Think time"). Skill 1 looks
# four actions deep; each think is capped by the table's CPU speed
# (`seats.CPU_SPEEDS`, `rules.cpu_speed`), and once the CPUs have spent
# CPU_WINDOW_SECS thinking between two questions to a person, the ones
# still to act get what is left (at least 1 s), so a 4-player window stays
# under ten seconds on any board whatever the speed. Play strength is not
# the goal (AGENTS.md).
CPU_SKILL = 1
CPU_WINDOW_SECS = 8
# A next_decision comes back early once a CPU think (or a snapshot write)
# has run this long, so the waiting bar can name who is thinking.
BUSY_MS = 1_500


def _record_at(record: Path, seq: int) -> tuple[int | None, int]:
    """(turn, answers after) at game seq `seq` of an engine record: the last
    `turn_change` at or before it, and how many answered decisions come after
    it. The record's seqs are the game's (`ServerGameEventLogCollector`), the
    numbers the engine's snapshot status gives too. A record that starts
    mid-game (a saved-board resume) has no turn_change before its first new
    turn: None, and the caller knows the turn it resumed at."""
    turn: int | None = None
    since = 0
    try:
        with open(record, encoding="utf-8") as fh:
            for line in fh:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                at = ev.get("seq")
                if not isinstance(at, int):
                    continue
                if at <= seq:
                    if ev.get("type") == "turn_change" and isinstance(ev.get("turn"), int):
                        turn = ev["turn"]
                elif ev.get("type") == "decision" and (ev.get("response") or {}).get("type") != "open":
                    since += 1
    except OSError:
        pass
    return turn, since


def _pick_decks(rng: random.Random, n: int = 2, lookup=None, store=None) -> list[dict]:
    """n distinct precons, each with its commander(s) on SB: lines."""
    from fullpod_server.precons import PreconStore

    store = store or PreconStore()
    ids = store.ids()
    assert len(ids) >= n, f"need at least {n} precons in {store.precon_dir}"
    decks = [store.get(i, lookup) for i in rng.sample(ids, n)]
    return [d for d in decks if d is not None]


# Keys whose values are engine usernames on purpose (the client's own map,
# the seat→person map): never rewrite inside these.
_RAW_KEYS = frozenset({"display", "seat_people", "seat_users", "user", "username"})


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


def _numbered(label: str, n: int) -> str:
    """`label` with `n` in it — before a trailing parenthetical, never after.
    The turn line reads `— Turn N (name) —` and the client parses it up to the
    first ")" (`rounds.ts` TURN_LINE), so "Skrelv (CPU) 2" would still read as
    "Skrelv (CPU" there, exactly as seat 1 does."""
    head, paren, tail = label.partition(" (")
    return f"{head} {n}{paren}{tail}"


def unique_labels(labels: Iterable[str]) -> list[str]:
    """The given labels with duplicates numbered, in seat order; the first
    seat with a name keeps it plain.

    A label is what a person reads, not an identity: the client keys a seat
    by the `seat` id a board player and a player option carry
    (`seat_loop.with_seats`). Two seats with one name still read as one
    person to the people at the table, though (report fe89b4428f: a pod with
    the same opponent deck twice, both "Skrelv, Defector Mite (CPU)"), and
    `goldens.seat_of_label` still joins a recorded username to its seat
    through the label. Nothing about a commander, a precon or a typed player
    name is unique, so uniqueness is made here, once, where every label is
    in hand."""
    out: list[str] = []
    taken: set[str] = set()
    for label in labels:
        name, n = label, 1
        while name in taken:
            n += 1
            name = _numbered(label, n)
        taken.add(name)
        out.append(name)
    return out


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
    human_ref: dict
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
    # Where the host's deck came from ({deck_id} | {precon_id} | {ai_deck_id}),
    # recorded on its `seat.joined` so a rematch can pick the same deck again.
    human_deck_ref: dict | None = None
    # Card index (oracle text) for gameplan generation; None = pilot plays without a plan.
    card_index: object | None = None
    # Where random precons come from; None = the bundled data/precons (tests pass their own).
    precons: object | None = None
    # AI seats: deck records ({name, strategy, cards}); None entries = random
    # precon (distinct). `ai_deck` is the 1v1 alias. 1-3 AI seats.
    ai_deck: dict | None = None
    ai_decks: list[dict | None] = field(default_factory=list)
    ai_seats: list[AISeat] = field(default_factory=list)
    # Human display name (lobby setting); the seat id stays "You".
    player_name: str | None = None
    owner: str | None = None  # account the game (and its spend) belongs to
    host_person: str | None = None  # person id of the "You" seat (websocket → seat mapping)
    visibility: str = "public"  # public | private, recorded on game.created (docs/multiplayer-pods.md)
    # The table's rules (models.TableRules): free mulligans, who goes first,
    # whether the table's people may chat. The first two are passed to the
    # engine at create_game; all of them are recorded on game.created.
    rules: dict = field(default_factory=dict)
    # Extra human seats at a table: [{person, name, dck, deck_name, mats?}] (docs/multiplayer-pods.md).
    guests: list[dict] = field(default_factory=list)
    # The host's playmat preferences (their account's `mats`); a guest's ride
    # on the guest record. Resolved per seat at seat.joined (mats.py).
    host_mats: dict | None = None
    human_seats: list[HumanSeat] = field(default_factory=list)
    # Per-seat smart-stops override (None = the game default `full_control`).
    full_control_by_seat: dict[str, bool] = field(default_factory=dict)
    # A "Pass until…" hold a seat armed from the held Pass button; the seat's
    # loop clears it at the chosen window or the first real decision.
    pass_until_by_seat: dict[str, PassUntil] = field(default_factory=dict)
    # The loop detector (docs/game-runtime.md "Decisions in play"): one per
    # table, fed every human seat's answer, so an opponent's answer resets the
    # others. It posts the banner, and keeps the round a "Repeat ×N" replays.
    loop_watch: LoopWatch = field(default_factory=LoopWatch)
    # A "Repeat ×N" a seat armed from the loop banner: the seat's loop gives
    # its answers until the count, or the first question it does not answer.
    repeat_by_seat: dict[str, Repeat] = field(default_factory=dict)
    client: object | None = None  # SeatClient, opened per game
    engine_game: bool = False  # create_game has returned: `set` and friends may be sent
    _pilots: list[asyncio.Task] = field(default_factory=list)
    human_user: str = "You"
    ai_user: str = "AI"
    # Stops: False = Arena-style (main phases, blocks, EOT, non-empty stack);
    # True = ask at every priority window. Toggled live from the client.
    full_control: bool = False
    display: dict = field(default_factory=dict)
    # Engine username -> stream seat id ("You", "P2", "AI-1"): what a board
    # player and a player option carry as `seat`, so the client keys a seat by
    # something no label can collide with (`seat_loop.with_seats`).
    seat_of_user: dict = field(default_factory=dict)
    engine_offset: int = 0
    # Turn 1's turn_change, held until a step names the starting player (engine_record).
    pending_turn: dict | None = None
    seed: int | None = None  # the engine RNG seed for this game (game.created)
    # Resume (docs/save-resume.md): the engine's replay feeder answers this
    # recorded log first; no seat sees a question at or below the hold.
    resume_from: Path | None = None
    resume_hold_seq: int = 0
    resume_seed: int | None = None
    resume_total: int = 0
    # The engine pin the replayed record was played on, when it isn't this
    # one (#21): `game.resumed` says engine_pin_from / engine_pin_to.
    resume_pin_from: str | None = None
    # Resume from the engine's saved board instead (docs/save-resume.md
    # "Snapshots"): the engine loads this file; nothing is replayed.
    snapshot_from: Path | None = None
    # The turn that saved board was at (the engine's create_game reply): what
    # `saved_board` says until this session's record has a turn of its own.
    resumed_turn: int | None = None
    # XMage-AI seats handed to LLM pilots at this resume (`game.resumed`).
    cpu_to_llm: list[str] = field(default_factory=list)
    _snapshot_error_said: str | None = None
    # The engine's last `busy` key (a CPU think or a snapshot write the
    # waiting bar names), so each one reaches the stream once.
    _busy_key: str | None = None
    replay_failed: asyncio.Event = field(default_factory=asyncio.Event)
    replay_failure: str = ""
    finished: bool = False
    started: float = 0.0
    # Human seats out of the game (dead or conceded) while it goes on for
    # the others; the session ends when the last one joins them.
    out_seats: set[str] = field(default_factory=set)

    @property
    def resuming(self) -> bool:
        return self.resume_from is not None or self.snapshot_from is not None

    @property
    def snapshots(self) -> bool:
        """Whether the engine keeps a saved board for this game: every game
        does (docs/save-resume.md "Snapshots", #25). A resume loads the board
        whole — instant and exact — and replay is what a record without one
        falls back to. Always on, so a game already resumed from a saved board
        (whose record starts mid-game) keeps one too."""
        return True

    async def run(self) -> None:
        specs_preview = list(self.ai_decks) if (self.ai_decks or self.guests) else [self.ai_deck]
        if llm_seats := sum(not (d and d.get("cpu")) for d in specs_preview):
            llm.require()  # LLM seats need a provider; the assertion names the switch
            # Pay as you go (docs/credits.md): a game is open-ended, so what a
            # typical one costs, per LLM seat, is held against the account that started it
            # until the game ends. Its own charges eat into the hold as they
            # land; `_cleanup` releases whatever is left. The routes check the
            # balance first (`deps.check_budget`); `strict` is the backstop that
            # refuses a hold the balance can't cover, so a pause/resume cycle
            # never buys a fresh overrun allowance on an empty account.
            # A seat whose plan the driver will generate (a player's own deck
            # with none written or cached) is held for too: that call is the
            # owner's (`_prepare_gameplan`).
            if self.owner:
                plans = await asyncio.to_thread(lambda: sum(needs_generation(d) for d in specs_preview))
                credits().reserve(self.owner, "game", self.game_dir.name, llm_seats, strict=True, plans=plans)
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
        # `id` is the stream's seat id: what every engine verb names the seat
        # by (`seat`), and what a saved board records; `name` is the engine
        # username, which XMage prints in its own log and nothing else (#24).
        seats = [{"name": h.user, "id": h.seat, "kind": "seat", "deck": str(h.dck)} for h in self.human_seats]
        speed = cpu_speed_of(self.rules.get("cpu_speed"))
        # LLM pilots sit in seats too — answered by the model instead of a person.
        seats += [
            {"name": a.user, "id": a.seat, "kind": "seat", "deck": str(a.dck)}
            if not a.cpu
            else {
                "name": a.user,
                "id": a.seat,
                "kind": "cpu",
                "deck": str(a.dck),
                "skill": CPU_SKILL,
                # The table's speed — on a resume the latest `rules.changed`
                # (Game.resume), which the engine re-applies over the saved
                # board's own value.
                "max_think_secs": CPU_SPEEDS[speed],
            }
            for a in self.ai_seats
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
                "free_mulligans": int(self.rules.get("free_mulligans") or 0),
                "starting_player": str(self.rules.get("starting_player") or "host"),
                "cpu_window_secs": CPU_WINDOW_SECS,
                # Resume: the engine's replay feeder answers the recorded decisions
                # first; no seat sees a question at or below the hold.
                **(
                    {"replay_from": str(self.resume_from), "hold_through_seq": self.resume_hold_seq}
                    if self.resume_from is not None
                    else {}
                ),
                # Saved board (docs/save-resume.md "Snapshots"): the engine keeps
                # <game_dir>/snapshot.bin current at every top-level question, and
                # loads one instead of building the game on a resume.
                "snapshot": self.snapshots,
                **({"snapshot_from": str(self.snapshot_from)} if self.snapshot_from is not None else {}),
            },
        )
        if not created.get("ok"):
            raise RuntimeError(f"the engine couldn't create the game: {created.get('error')}")
        self.engine_game = True
        if cpu_speed_of(self.rules.get("cpu_speed")) != speed:
            # The host changed the speed while the game was being created.
            await self._send_cpu_speed()
        if self.snapshot_from is not None:
            self.resumed_turn = created.get("turn")
            await self.stream.append(
                "engine.message", {"text": f"Resumed from the saved board — turn {created.get('turn')}."}
            )
        for h in self.human_seats:
            await self.stream.append("engine.message", {"text": f"{h.label} seated"})
            if self.stops_for(h.seat):
                # Full control armed before the table was ready: the engine's
                # side of it (the window after your own cast) goes with it.
                await self._engine_full_control(h, True)
        for a in plan.llm_seats:
            # Pilots keep the auto-tapper: mana sources aren't offered at priority.
            await self.client.call("set", {"game_id": self.game_dir.name, "seat": a.seat, "offer_mana_sources": False})  # type: ignore[attr-defined]
            system_prompt = a.prompt_path.read_text() if a.prompt_path else PILOT_RULES
            pilot = LLMPilot(self, a, system_prompt, llm.require())
            self._pilots.append(asyncio.create_task(pilot.run(), name=f"pilot-{a.seat}"))
        await self._play(started)

    async def _assemble_seats(self, rng: random.Random) -> _SeatPlan:
        """Who sits where, with which deck and which engine username. Sets
        `ai_seats`, `human_user`, `display` (engine usernames → labels; from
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
        randoms = _pick_decks(rng, 1 + sum(1 for d in specs if d is None or not d.get("cards")), lookup, self.precons)
        human_deck = randoms.pop()
        self.ai_seats = []
        self.cpu_to_llm = []
        for i, spec in enumerate(specs, start=1):
            cpu = bool(spec and spec.get("cpu"))
            # A seat that was the CPU's keeps its engine username across a
            # saved-board resume (the board names it), pilot or not.
            was_cpu = cpu or bool(spec and spec.get("was_cpu"))
            if was_cpu and not cpu:
                self.cpu_to_llm.append(f"AI-{i}")
            # A deck the driver picked says so (`random`), so a rematch picks
            # at random again rather than the precon this game happened to get.
            deck = spec if spec is not None and spec.get("cards") else {**randoms.pop(), "random": True}
            self.ai_seats.append(
                AISeat(
                    seat=f"AI-{i}",
                    user=f"CPU{i}-{suffix}" if was_cpu else f"AI{i}-{suffix}",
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
        # One name per seat (`unique_labels`), the human first so a player keeps
        # the name they typed and a duplicate commander is what gets numbered.
        human_label, *rest = unique_labels(
            [human_label, *(h.label for h in guest_seats), *(a.label for a in self.ai_seats)]
        )
        for at, label in zip([*guest_seats, *self.ai_seats], rest, strict=True):
            at.label = label
        self.display = {
            self.human_user: human_label,
            **{h.user: h.label for h in guest_seats},
            **{a.user: a.label for a in self.ai_seats},
        }
        self.stream.rewrite = make_prettifier(self.display)
        self.seat_of_user = {
            self.human_user: HUMAN_SEAT,
            **{h.user: h.seat for h in guest_seats},
            **{a.user: a.seat for a in self.ai_seats},
        }

        # Use the player's chosen deck if provided, else a random precon.
        if self.human_deck_dck:
            human_name = self.human_deck_name or "Your deck"
            human_dck = self.game_dir / "human.dck"
            human_dck.write_text(self.human_deck_dck)
            human_strategy = ""
            human_ref = dict(self.human_deck_ref or {})
        else:
            human_name = human_deck["name"]
            human_ref = {"precon_id": human_deck.get("precon_id"), "random": True}
            human_dck = _write_dck(self.game_dir, human_deck["name"], human_deck["cards"])
            human_strategy = human_deck.get("strategy", "")

        # Seed + provenance (docs/save-resume.md): the engine RNG is seeded per
        # game (the seed rides on create_game), and what a resume would have to
        # reproduce is written down — the seed, the engine build, and each
        # seat's exact decklist. A resume replays the record under its own seed.
        self.seed = self.resume_seed if self.resuming else rng.getrandbits(62)
        deck_hashes = {HUMAN_SEAT: _dck_hash(human_dck)}
        deck_hashes.update({h.seat: _dck_hash(h.dck) for h in guest_seats})
        deck_hashes.update({a.seat: _dck_hash(a.dck) for a in self.ai_seats})
        return _SeatPlan(
            suffix=suffix,
            human_dck=human_dck,
            human_name=human_name,
            human_strategy=human_strategy,
            human_ref=human_ref,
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

    def _seat_users(self) -> dict[str, str]:
        """Seat id -> engine username, as recorded on game.created / game.resumed."""
        return {seat: user for user, seat in self.seat_of_user.items()}

    async def _announce_seats(self, plan: _SeatPlan) -> None:
        """`game.created` (or `game.resumed` — same id, same stream, new
        engine usernames mapped to the same labels) and one `seat.joined`
        per seat: the record everything downstream is derived from."""
        stream = self.stream
        if self.resuming:
            await stream.append(
                "game.resumed",
                {
                    "seat_labels": plan.seat_labels,
                    "display": dict(self.display),
                    "seat_users": self._seat_users(),
                    "seed": self.seed,
                    "replaying": self.resume_total,
                    "hold_seq": self.resume_hold_seq,
                    "engine": self._engine_info(),
                    "from_snapshot": self.snapshot_from is not None,
                    "cpu_to_llm": list(self.cpu_to_llm),
                    **(
                        {"engine_pin_from": self.resume_pin_from, "engine_pin_to": engine_pin()}
                        if self.resume_pin_from
                        else {}
                    ),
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
                "display": dict(self.display),
                # Seat id -> engine username, the one join from a seat to what
                # the engine calls it that does not go through a label.
                "seat_users": self._seat_users(),
                "owner": self.owner,
                "visibility": self.visibility,
                "seat_people": plan.seat_people,
                "human_seats": [HUMAN_SEAT, *(h.seat for h in plan.guest_seats)],
                "seed": self.seed,
                "engine": self._engine_info(),
                "deck_hashes": plan.deck_hashes,
                "cpu_seats": [a.seat for a in self.ai_seats if a.cpu],
                # How long the CPUs may think at the start (docs/ai-opponents.md
                # "Think time"); `rules.changed` says when the speed changed.
                **(
                    {
                        "cpu": {
                            "skill": CPU_SKILL,
                            "max_think_secs": cpu_think_secs(self.rules.get("cpu_speed")),
                            "window_secs": CPU_WINDOW_SECS,
                        }
                    }
                    if any(a.cpu for a in self.ai_seats)
                    else {}
                ),
                "snapshot": self.snapshots,
                "rules": {
                    "free_mulligans": int(self.rules.get("free_mulligans") or 0),
                    "starting_player": str(self.rules.get("starting_player") or "host"),
                    # The engine never sees this one: chat is between the people.
                    "chat": bool(self.rules.get("chat", True)),
                    "cpu_speed": cpu_speed_of(self.rules.get("cpu_speed")),
                },
            },
        )
        # Each seat's playmat, resolved here once (the player's choice for the
        # commander they're playing, else their default; an AI's from its
        # colour identity) so every viewer and every replay shows the same
        # table. Absent = the player keeps their mat to themselves.
        lookup = getattr(self.card_index, "get", None)

        def mat(prefs: dict | None, dck_text: str) -> dict:
            m = seat_mat(prefs, dck_commanders(dck_text), lookup)
            return {"mat": m} if m else {}

        await stream.append(
            "seat.joined",
            {
                "deck": plan.human_name,
                "strategy": plan.human_strategy,
                # Provenance: which deck the seat was given, and whether by name
                # or at random (docs/api.md "seat.joined").
                **{k: v for k, v in plan.human_ref.items() if v},
                **mat(self.host_mats, plan.human_dck.read_text()),
            },
            seat=HUMAN_SEAT,
        )
        for h, g in zip(plan.guest_seats, self.guests, strict=True):
            await stream.append(
                "seat.joined",
                {"deck": g.get("deck_name") or "Their deck", "strategy": "", **mat(g.get("mats"), h.dck.read_text())},
                seat=h.seat,
            )
        for a in self.ai_seats:
            await stream.append(
                "seat.joined",
                {
                    "deck": a.deck["name"],
                    "strategy": a.deck.get("strategy", ""),
                    "ai_deck_id": a.deck.get("ai_deck_id"),
                    # Provenance when the seat plays one of the player's own
                    # decks: the record carries the list as played (the .dck,
                    # the plan on `ai.gameplan`), so a deck edited or deleted
                    # afterwards changes nothing about this game.
                    "deck_id": a.deck.get("deck_id"),
                    "precon_id": a.deck.get("precon_id"),
                    **({"random": True} if a.deck.get("random") else {}),
                    "cpu": a.cpu,
                    **mat(None, a.dck.read_text()),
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
            if deck.get("gameplan"):
                # The plan came with the seat: a golden deck's, reviewed by a
                # person against its exact list (docs/golden-decks.md — the repo
                # is the source of truth), or, on a resume, the one this seat was
                # already playing, read back off the stream. Nothing is generated
                # or cached either way.
                plan = {"plan": deck["gameplan"], "hash": deck.get("gameplan_hash", ""), "cached": True}
            else:
                entries = entries_from_dck(deck["cards"])
                plan = await asyncio.to_thread(
                    get_or_generate,
                    deck["name"],
                    entries,
                    # Every face of a card, where the index can say (#98).
                    getattr(self.card_index, "whole", self.card_index.get),
                    commanders=dck_commanders("\n".join(deck["cards"])),
                    # A miss is the game owner's call, charged under this
                    # game's reservation and counted against their caps.
                    account=self.owner or None,
                    game_id=self.game_dir.name,
                )
            seat.prompt_path = self.game_dir / f"{seat.seat}-system-prompt.md"
            seat.prompt_path.write_text(compose_system_prompt(PILOT_RULES, deck["name"], plan["plan"]))
            await self.stream.append(
                "ai.gameplan",
                {"deck": deck["name"], "hash": plan["hash"], "cached": plan["cached"], "plan": plan["plan"]},
                seat=seat.seat,
            )
        except Exception as exc:  # the game is the product: play on without a plan, loudly
            # The provider's own words stay in the server log: the stream is
            # public (a public game's watchers, a shared replay), and an
            # error body can carry account or key details.
            logger.exception("gameplan generation failed (%s)", type(exc).__name__)
            await self.stream.append(
                "error", {"message": f"{seat.label}: gameplan unavailable; the AI plays without one"}
            )
            seat.prompt_path = None

    async def _play(self, started: float) -> None:
        """Run the human loops to the end with the engine-record tail (and the
        replay watch on a resume) alongside; then make sure the winner reaches
        the stream."""
        tails = [
            asyncio.create_task(tail_engine_events(self)),
            *([asyncio.create_task(watch_replay(self))] if self.resume_from is not None else []),
        ]
        final: dict | None = None
        self.started = started
        try:
            final = await human_loops(self)
        finally:
            for t in tails:
                t.cancel()
            # The host reports game over before the engine's game_end line is
            # tailed; drain once more so the winner reaches the stream, and fall
            # back to the host's result if the engine never wrote one.
            with contextlib.suppress(Exception):
                await drain_engine_events(self)
            if final is not None and not self.finished and not final.get("resume_failed"):
                await emit_finished_from_host(self, final)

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

    def stops_for(self, seat: str) -> bool:
        return self.full_control_by_seat.get(seat, self.full_control)

    def set_full_control(self, on: bool, seat: str) -> None:
        """The seat's stops toggle, live. Two halves: the server's smart stops
        (`should_auto_pass` asks at every window under full control) and the
        engine's — the window right after the seat's own cast or activation,
        which the engine passes on its own by default the way XMage's client
        does (`SeatPlayer.setPassAfterOwnAction`; owner decision, 2026-09-18)
        and asks under full control, so a person can respond to their own
        spell. Sent as `set {full_control}` once the table exists."""
        self.full_control_by_seat[seat] = on
        h = next((s for s in self.human_seats if s.seat == seat), None)
        if h is not None and self.engine_game:
            # Fire-and-forget by design (a live toggle from the socket handler);
            # kept with the pilots so cleanup cancels a straggler.
            self._pilots.append(asyncio.create_task(self._engine_full_control(h, on), name=f"full-control-{seat}"))

    async def forget_answers(self, seat: str) -> bool:
        """Forget every answer this seat told the engine to keep giving —
        remembered yes/no answers, trigger order, the replacement-effect
        choice (`docs/board-ui.md` "Remembered answers"). The memory is the
        engine's, so this is one `set {forget_answers}`; from the next
        question on, everything is asked again."""
        h = next((s for s in self.human_seats if s.seat == seat), None)
        if h is None or not self.engine_game or self.client is None:
            return False
        await self.client.call("set", {"game_id": self.game_dir.name, "seat": h.seat, "forget_answers": True})  # type: ignore[attr-defined]
        return True

    async def set_cpu_speed(self, speed: str) -> int:
        """The table's CPU speed, live (docs/ai-opponents.md "CPU speed"): one
        `set {seat, max_think_secs}` per XMage-AI seat, which the engine
        applies from that CPU's next think — a think already running keeps
        the cap it started with. Before the engine game exists the rule is
        only remembered: `create_game` reads it. Returns how many CPU seats
        the engine was told."""
        speed = cpu_speed_of(speed)
        if not self.engine_game or self.client is None:
            self.rules = {**self.rules, "cpu_speed": speed}
            return 0
        # Remembered after every seat has it: a `set` that fails leaves the
        # rule as it was, so the next attempt sends again.
        told = await self._send_cpu_speed(speed)
        self.rules = {**self.rules, "cpu_speed": speed}
        return told

    async def _send_cpu_speed(self, speed: str | None = None) -> int:
        secs = cpu_think_secs(speed or self.rules.get("cpu_speed"))
        cpus = [a for a in self.ai_seats if a.cpu]
        for a in cpus:
            await self.client.call("set", {"game_id": self.game_dir.name, "seat": a.seat, "max_think_secs": secs})  # type: ignore[attr-defined]
        return len(cpus)

    async def _engine_full_control(self, h: HumanSeat, on: bool) -> None:
        await self.client.call("set", {"game_id": self.game_dir.name, "seat": h.seat, "full_control": on})  # type: ignore[attr-defined]

    def prev_seat_user(self, seat: str, result: dict | None = None) -> str | None:
        """Engine username of the seat whose turn comes right before this
        human seat's — the one whose end step is the last window before your
        untap. Read from the engine's board (`turn_order`, the seat itself
        0 and the previous seat last; `pin/2026-09-18p`): the engine's turn
        cycle runs opposite to seating order (XMage's player list inserts at
        the front), so seating order was the wrong guess at any table with
        two people — the hold named one seat and waited for another. Without
        a board (an older engine's result) the seating order is the fallback."""
        h = next((s for s in self.human_seats if s.seat == seat), None)
        if h is None:
            return None
        board = [p for p in ((result or {}).get("board") or []) if isinstance(p, dict) and p.get("name")]
        if len(board) > 1 and all(isinstance(p.get("turn_order"), int) for p in board):
            return str(max(board, key=lambda p: p["turn_order"])["name"])
        order = [x.user for x in self.human_seats] + [a.user for a in self.ai_seats]
        if len(order) < 2:
            return None
        return order[order.index(h.user) - 1]

    async def next_decision(self, h: HumanSeat) -> dict:
        assert self.client is not None
        result = await self.client.call(  # type: ignore[attr-defined]
            "next_decision",
            {
                "game_id": self.game_dir.name,
                "seat": h.seat,
                "timeout_ms": DECISION_WAIT_MS,
                "busy_ms": BUSY_MS,
                "busy_known": self._busy_key or "",
            },
            timeout=DECISION_WAIT_MS / 1000 + 15,
        )
        await self.note_perf(result)
        check_engine_alive(result)
        # The engine couldn't write the saved board (a card the engine can't
        # serialize, say): once per distinct cause, on the stream, where Health
        # counts it — the game plays on, it just wouldn't resume from here.
        err = result.get("snapshot_error")
        if err and err != self._snapshot_error_said:
            self._snapshot_error_said = err
            await self.stream.append(
                "error", {"message": f"The engine couldn't save the board for a later resume: {err}"}
            )
        return result

    def _seat_of(self, user: str | None) -> str | None:
        """The seat id (`AI-2`, `You`) a reply names: the engine addresses
        seats by id since #24 (perf and busy records say `seat: "AI-2"`), and
        an engine username — a game's content still names players by it —
        maps to its seat. The stream never carries a username (the
        prettifier would turn it into a label)."""
        for s in (*self.ai_seats, *self.human_seats):
            if user in (s.seat, s.user):
                return s.seat
        return None

    async def note_perf(self, result: dict) -> None:
        """What the engine timed since the last reply (`perf`: CPU thinks and
        windows, snapshot writes, answers that waited on the lock) as one
        `engine.perf` event, and what the table is waiting on now (`busy`)
        as `engine.busy` when it changes (docs/engine.md "Perf records").
        Neither is a line in the log or a step in Replay."""
        records = result.get("perf")
        if isinstance(records, list) and records:
            out = []
            for r in records:
                if isinstance(r, dict):
                    r = dict(r)
                    if "seat" in r:
                        r["seat"] = self._seat_of(r.get("seat")) or r.get("seat")
                    out.append(r)
            await self.stream.append("engine.perf", {"records": out})
            prom.note_perf(out)
        if "busy" in result:
            busy = result.get("busy") if isinstance(result.get("busy"), dict) else None
            key = str(busy.get("key")) if busy else None
            if key != self._busy_key:
                self._busy_key = key
                data = (
                    {
                        "kind": busy.get("kind"),
                        "seat": self._seat_of(busy.get("seat")),
                        "since_ms": busy.get("since_ms"),
                        **({"cap_s": busy["cap_s"]} if busy.get("cap_s") is not None else {}),
                    }
                    if busy
                    else {"kind": None}
                )
                await self.stream.append("engine.busy", data)

    async def answer(self, h: HumanSeat, args: dict) -> dict:
        assert self.client is not None
        # Every seat's answer, human or pilot, passes here: the one place the
        # loop watch can learn that somebody else acted and the other seats'
        # runs are no longer "with nothing between" (bridge_protocol.LoopWatch).
        self.loop_watch.answered(h.seat)
        answered = await self.client.call("choose_action", {"game_id": self.game_dir.name, "seat": h.seat, **args})  # type: ignore[attr-defined]
        # An answer the engine took that is not the driver's own pass ends
        # the looks this seat had (the engine drops its looked-at piles
        # there): the next pile it sends is a new look (`seat_loop.say_looks`).
        if answered.get("success") and not args.get("held"):
            h.looks_said = []
        return answered

    async def saved_board(self) -> dict | None:
        """What the engine's last completed write of this game's board saved
        (docs/save-resume.md "Snapshots"), for `game.parked`: `{seq, turn,
        bytes, answers_since}` — the game seq of the question it was written
        at, the turn that question was in (read off this session's record,
        whose seqs are the game's), the file's size, and how many answers
        the record has after it (what a resume from the board asks again).
        None when this session completed no write or the engine doesn't
        answer. Read-only: a park never writes a board (a question nested
        in a cast would resume a half-done action); the file it finds is
        the one the last top-level question left.

        `final`: the engine stops writing at this read and waits out a write
        in progress, so what this says is the file that stays — read without
        it, a write finishing before `end_game` replaced the board the park
        had just described (#50). The turn is the engine's, taken when the
        file was written; the record's is the fallback for an engine that
        doesn't say."""
        if self.client is None or not self.engine_game:
            return None
        try:
            status = await self.client.call("snapshot", {"game_id": self.game_dir.name, "final": True}, timeout=25)  # type: ignore[attr-defined]
        except Exception as exc:  # the engine is going down with the game: nothing to say
            logger.info("game %s: no snapshot status (%s)", self.game_dir.name, exc)
            return None
        seq = status.get("seq")
        if not isinstance(seq, int):
            return None
        turn, since = _record_at(self.game_dir / "server_game_events.jsonl", seq)
        if isinstance(status.get("turn"), int):
            turn = status["turn"]
        return {
            "seq": seq,
            "turn": turn if turn is not None else self.resumed_turn,
            "bytes": status.get("bytes"),
            "answers_since": since,
        }

    async def concede(self, seat: str) -> bool:
        """Tell the engine this human seat concedes (`docs/engine.md`). The
        engine takes it from there — the seat loses, the game ends or goes
        on for the others — and the seat's loop sees that on its next
        result. False for a seat that isn't a human at this table."""
        h = next((s for s in self.human_seats if s.seat == seat), None)
        if h is None or self.client is None:
            return False
        r = await self.client.call("concede", {"game_id": self.game_dir.name, "seat": h.seat})  # type: ignore[attr-defined]
        return bool(r.get("ok", True))

    async def _cleanup(self) -> None:
        credits().settle(self.game_dir.name)  # a game that ended holds nothing (no-op the second time)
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
        if self.finished:
            # Over: nothing to come back to (a parked game keeps its board).
            (self.game_dir / SNAPSHOT_FILE).unlink(missing_ok=True)
        await asyncio.sleep(0)
