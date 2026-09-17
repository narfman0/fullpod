"""XMage-backed game driver: real rules-enforced Magic with you in seat 1.

Process topology per game (all children of this server, killed on shutdown):
  - XMage server        (mvn exec:java in Mage.Server, unique port)
  - Observer spectator  (headless; creates the table from players config and
                         writes game_events.jsonl / server_game_events.jsonl)
  - AI pilot            (magebench pilot CLI: Haiku via native adapter, cached)
    with its own bridge JVM
  - Human bridge        (Mage.Client.Bridge JVM; we drive it over JSON-RPC and
                         route each pending decision to the browser)

Engine events are tailed from server_game_events.jsonl into the event stream.
Sharp edges honored (from the integration notes): unique usernames, XMage's
300s idle auto-concede (maxSecondsIdle raised in our server config copy),
matchTimeLimit left unset for human games.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import random
import re
from dataclasses import dataclass, field
from pathlib import Path

import httpx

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
from fullpod_server.features import llm_enabled
from fullpod_server.gameplan import (
    compose_system_prompt,
    entries_from_dck,
    get_or_generate,
)
from fullpod_server.oplog import log_event
from fullpod_server.usage import ledger
from fullpod_server.xmage_launch import (
    HEAP_BRIDGE,
    HEAP_OBSERVER,
    MAGE_ROOT,
    compute_classpath,
    engine_pin,
    engine_version,
    free_port,
    java_cmd,
    wait_port,
)

logger = logging.getLogger(__name__)

HUMAN_SEAT = "You"
AI_SEAT = "Haiku Rival"


def _mage_env_with_key(required: bool = True) -> dict[str, str]:
    from fullpod_server.xmage_launch import _mage_env

    env = _mage_env()
    if required:
        assert env.get("ANTHROPIC_API_KEY"), "ANTHROPIC_API_KEY required for LLM seats (env or engine/mage-bench/.env)"
    return env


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
    warm_bridge: object | None = None  # pre-started bridge the pilot attaches to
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
    warm_bridge: object | None = None
    bridge: BridgeClient | None = None
    # The bridge's state log (every board change, BridgeStateLog) and the
    # newest game_seq this seat has been sent, so boards never go backwards
    # when the log tail and a priority-stop result both carry one.
    state_path: Path | None = None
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


def _lean_board(players: list[dict]) -> list[dict]:
    """A continuous board without the rules text of unmodified cards: that text
    is the printed oracle text the client already has, and it is ~40% of a
    board. Cards the engine flags `modified` keep theirs — that is the only
    place the current text differs from the printed card."""
    out = []
    for p in players:
        q = dict(p)
        for zone in ("hand", "battlefield", "graveyard", "exile"):
            cards = p.get(zone)
            if isinstance(cards, list):
                q[zone] = [
                    {k: v for k, v in c.items() if k != "rules"} if isinstance(c, dict) and not c.get("modified") else c
                    for c in cards
                ]
        out.append(q)
    return out


def _read_from(path: Path, offset: int) -> bytes:
    """The bytes appended to `path` since `offset` (a log tail without re-reading the file)."""
    with path.open("rb") as f:
        f.seek(offset)
        return f.read()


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


class BridgeClient:
    """Plain JSON-RPC-over-HTTP client for the bridge's MCP endpoint."""

    def __init__(self, mcp_port: int):
        self._url = f"http://127.0.0.1:{mcp_port}/mcp"
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=None))
        self._next_id = 0

    async def call(self, tool: str, arguments: dict | None = None) -> dict:
        self._next_id += 1
        payload = {
            "jsonrpc": "2.0",
            "id": self._next_id,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments or {}},
        }
        response = await self._client.post(self._url, json=payload)
        response.raise_for_status()
        body = response.json()
        assert "result" in body, f"bridge error for {tool}: {body}"
        return json.loads(body["result"]["content"][0]["text"])

    async def close(self) -> None:
        await self._client.aclose()


@dataclass
class _Warm:
    """Engine processes taken from the warm pool for one game (None = cold path)."""

    observer: object | None = None
    bridge: object | None = None
    guest_bridges: list = field(default_factory=list)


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
    server_host: str
    server_port: int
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
    # Warm pool (pre-started observer + human bridge); None = spawn cold.
    pool: object | None = None
    procs: list[asyncio.subprocess.Process] = field(default_factory=list)
    bridge: BridgeClient | None = None
    human_user: str = "You"
    ai_user: str = "AI"
    # Stops: False = Arena-style (main phases, blocks, EOT, non-empty stack);
    # True = ask at every priority window. Toggled live from the client.
    full_control: bool = False
    _display: dict = field(default_factory=dict)
    _engine_offset: int = 0
    seed: int | None = None  # the engine RNG seed for this game (game.created)
    # Resume (docs/save-resume.md): replay this recorded engine log through the
    # server's feeder while every bridge holds through the last recorded seq.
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
        needs_key = any(not (d and d.get("cpu")) for d in specs_preview)
        env = _mage_env_with_key(required=needs_key)
        rng = random.Random()
        try:
            await self._run(env, rng)
        finally:
            await self._cleanup()

    @staticmethod
    def _maybe_xvfb(args: list[str]) -> list[str]:
        """Wrap a JVM launch in xvfb-run when headless (observer needs a display)."""
        import shutil

        if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
            return args
        xvfb = shutil.which("xvfb-run")
        assert xvfb is not None, "headless: install xvfb (dnf install xorg-x11-server-Xvfb)"
        return [xvfb, "--auto-servernum", "--server-args=-screen 0 1920x1080x24", *args]

    async def _spawn(
        self, name: str, args: list[str], cwd: Path, env: dict, maven_opts: str = ""
    ) -> asyncio.subprocess.Process:
        spawn_env = dict(env)
        if maven_opts:
            spawn_env["MAVEN_OPTS"] = maven_opts
        log = await asyncio.to_thread((self.game_dir / f"{name}.log").open, "ab")
        proc = await asyncio.create_subprocess_exec(
            *args, cwd=str(cwd), env=spawn_env, stdout=log, stderr=log, start_new_session=True
        )
        self.procs.append(proc)
        return proc

    async def _run(self, env: dict, rng: random.Random) -> None:
        """One game, start to finish: take warm engine processes, decide who
        sits where with which deck, announce the game on the stream, prepare
        gameplans, create the table and seat every bridge and pilot, then run
        the human loops until it ends. Each step is its own method below."""
        started = asyncio.get_running_loop().time()
        warm = await self._take_warm_processes()
        plan = await self._assemble_seats(rng, warm)
        await self._announce_seats(plan)
        await self._prepare_gameplans(plan.llm_seats, env)
        table_id = await self._start_observer(env, warm, plan)
        await self._join_seats(env, warm, plan, table_id)
        await self._play(started, plan.llm_seats)

    async def _take_warm_processes(self) -> _Warm:
        """Warm observer + bridges: take them now so the pool refills while we
        prepare decks and gameplans. The bridge's username is the human seat;
        each guest gets a bridge too. A resume needs the warm observer (only
        its table command carries a seed and a record to replay)."""
        warm = _Warm()
        if self.pool is not None:
            warm.observer = await self.pool.acquire_observer()  # type: ignore[attr-defined]
            self._warm_observer = warm.observer
            warm.bridge = await self.pool.acquire_bridge()  # type: ignore[attr-defined]
            self.procs.extend([warm.observer.proc, warm.bridge.proc])
        if self.resume_from is not None and warm.observer is None:
            raise RuntimeError("resume needs the warm engine pool: a cold-spawned observer can't seed the game")
        for _ in self.guests:
            gb = await self.pool.acquire_bridge() if self.pool is not None else None  # type: ignore[attr-defined]
            if gb is not None:
                self.procs.append(gb.proc)
            warm.guest_bridges.append(gb)
        return warm

    async def _assemble_seats(self, rng: random.Random, warm: _Warm) -> _SeatPlan:
        """Who sits where, with which deck and which engine username. Sets
        `ai_seats`, `human_user`, `_display` (engine usernames → labels; from
        here on nothing downstream sees a username), `seed` and the resume
        hold on every warm bridge; returns the plan the later steps read."""
        # Per-game unique XMage usernames so a stray process from a prior game
        # can't collide with this one (duplicate usernames kick each other on
        # the shared server). Display labels stay clean via _display.
        suffix = self.game_dir.name[:6]
        self.human_user = warm.bridge.username if warm.bridge else f"You-{suffix}"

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
            wb = None
            if self.pool is not None and not cpu:
                wb = await self.pool.acquire_ai_bridge()  # type: ignore[attr-defined]
                self.procs.append(wb.proc)
            self.ai_seats.append(
                AISeat(
                    seat=f"AI-{i}",
                    user=wb.username if wb else (f"CPU{i}-{suffix}" if cpu else f"AI{i}-{suffix}"),
                    deck=deck,
                    dck=_write_dck(self.game_dir, f"ai{i}-{deck['name']}", deck["cards"]),
                    label=ai_label(deck) + (" (CPU)" if cpu and llm_enabled() else ""),
                    warm_bridge=wb,
                    cpu=cpu,
                )
            )
        self.ai_user = self.ai_seats[0].user if self.ai_seats else "AI"  # 1v1 alias
        if self.resume_from is not None:
            # Every bridge holds while the feeder replays; a pooled bridge is
            # already running, so it's told through its MCP port before joining.
            for wb in [warm.bridge, *warm.guest_bridges, *(a.warm_bridge for a in self.ai_seats)]:
                if wb is not None:
                    client = BridgeClient(wb.mcp_port)  # type: ignore[attr-defined]
                    try:
                        await client.call("hold_for_replay", {"through_game_seq": self.resume_hold_seq})
                    finally:
                        await client.close()

        # Display labels: engine usernames -> what people see. The AI is named
        # after its commander; the human after their chosen name.
        human_label = (self.player_name or "").strip()[:24] or HUMAN_SEAT
        guest_seats: list[HumanSeat] = []
        for i, (g, gb) in enumerate(zip(self.guests, warm.guest_bridges, strict=True), start=2):
            g_dck = self.game_dir / f"guest{i}.dck"
            g_dck.write_text(g["dck"])
            guest_seats.append(
                HumanSeat(
                    seat=f"P{i}",
                    user=gb.username if gb else f"P{i}-{suffix}",
                    dck=g_dck,
                    label=(g.get("name") or f"Player {i}")[:24],
                    person=g.get("person"),
                    warm_bridge=gb,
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
        # game, and what a resume would have to reproduce is written down —
        # the seed, the engine build, and each seat's exact decklist.
        # Only the warm observer's table command carries a seed; a cold-spawned
        # observer creates its table unseeded, and the record says so (the game
        # is then read-only, never falsely "resumable").
        if self.resume_from is not None:
            self.seed = self.resume_seed
        else:
            self.seed = rng.getrandbits(62) if warm.observer is not None else None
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

    async def _prepare_gameplans(self, llm_seats: list[AISeat], env: dict) -> None:
        """Each AI's gameplan: cached per decklist, generated once. It becomes the
        pilot's system prompt suffix — the cached stable prefix. In parallel."""
        if self.card_index is None or not llm_seats:
            return
        names = ", ".join(a.deck["name"] for a in llm_seats)
        await self.stream.append(
            "engine.message", {"text": f"Preparing the AI gameplan{'s' if len(llm_seats) > 1 else ''} for {names}…"}
        )
        await asyncio.gather(*(self._prepare_gameplan(a, env) for a in llm_seats))

    async def _start_observer(self, env: dict, warm: _Warm, plan: _SeatPlan) -> str | None:
        """The observer creates the table and writes the engine event stream;
        returns the table id. Warm: one stdin command on the pooled observer
        (the only path that carries a seed / a record to replay). Cold: a
        fresh headless observer JVM."""
        await self.stream.append("engine.message", {"text": "Creating table on the shared engine…"})
        players_config = json.dumps(
            {
                "players": [
                    {"type": "pilot", "name": self.human_user, "deck": str(plan.human_dck)},
                    *({"type": "pilot", "name": h.user, "deck": str(h.dck)} for h in plan.guest_seats),
                    *({"type": "cpu" if a.cpu else "pilot", "name": a.user, "deck": str(a.dck)} for a in self.ai_seats),
                ],
                "gameType": "Commander Free For All",
                "deckType": "Variant Magic - Freeform Commander",
            }
        )
        if warm.observer is not None:
            table_id: str | None = await warm.observer.create_table(
                self.game_dir, json.loads(players_config), game_seed=self.seed, replay_from=self.resume_from
            )
            with contextlib.suppress(OSError):
                (self.game_dir / "observer.log").symlink_to(warm.observer.log_path)
        else:
            table_id = await self._spawn_observer(env, self.server_host, self.server_port, plan.suffix, players_config)
        await self.stream.append("engine.message", {"text": "Table up. Seating players…"})
        return table_id

    async def _join_seats(self, env: dict, warm: _Warm, plan: _SeatPlan, table_id: str | None) -> None:
        """Seat every bridge and pilot at the table, in parallel where it can
        be: the human bridge and the guests join while the pilots start up.
        Ends with `self.bridge` and `self.human_seats` set — what the human
        loops drive."""
        host, port = self.server_host, self.server_port
        join_task = None
        if warm.bridge is not None:
            join_bridge = BridgeClient(warm.bridge.mcp_port)
            join_task = asyncio.create_task(
                join_bridge.call("join_table", {"deck_path": str(plan.human_dck), "table_id": table_id})
            )
        guest_joins: list[asyncio.Task] = []
        for h in plan.guest_seats:
            if h.warm_bridge is not None:
                guest_joins.append(
                    asyncio.create_task(
                        BridgeClient(h.warm_bridge.mcp_port).call(  # type: ignore[attr-defined]
                            "join_table", {"deck_path": str(h.dck), "table_id": table_id}
                        )
                    )
                )
            else:
                # Cold path: a bridge JVM per guest, pinned to this table.
                g_port = free_port(19300 + 10 * len(guest_joins) + 1)
                g_props = {
                    "xmage.bridge.server": host,
                    "xmage.bridge.port": str(port),
                    "xmage.bridge.mcpPort": str(g_port),
                    "xmage.bridge.username": h.user,
                    "xmage.bridge.deck": str(h.dck),
                    "xmage.bridge.maxInteractionsPerTurn": "500",
                    "xmage.bridge.stateLog": str(self.game_dir / f"guest-bridge-{h.seat}-state.jsonl"),
                    **({"xmage.bridge.tableId": table_id} if table_id else {}),
                }
                h.state_path = self.game_dir / f"guest-bridge-{h.seat}-state.jsonl"
                await self._spawn(
                    f"guest-bridge-{h.seat}",
                    java_cmd("Mage.Client.Bridge", "mage.client.bridge.BridgeClient", g_props, max_heap=HEAP_BRIDGE),
                    MAGE_ROOT / "Mage.Client.Bridge",
                    env,
                )
                h.bridge = BridgeClient(g_port)
                guest_joins.append(asyncio.create_task(wait_port(host, g_port, 240)))

        # AI pilots (each spawns its own bridge JVM via the magebench CLI). Pinned
        # to this game's table_id so they never join a stale table on the shared
        # server (that regressed startup to ~4 min). The bridge JVM launches from
        # our cached classpath instead of `mvn exec:java` (Maven boot every game).
        pilot_env = dict(env)
        pilot_env["MAGEBENCH_BRIDGE_CLASSPATH"] = compute_classpath("Mage.Client.Bridge")
        for a in plan.llm_seats:
            # Grouped flag-with-value per line.
            # fmt: off
            ai_pilot_cmd = [
                str(MAGE_ROOT / ".venv" / "bin" / "python"), "-m", "magebench.pilot.pilot",
                "--server", host, "--port", str(port),
                "--username", a.user, "--project-root", str(MAGE_ROOT), "--deck", str(a.dck),
                "--model", "claude-haiku-4-5", "--provider", "anthropic",
                "--game-dir", str(self.game_dir), "--cache-control", '{"type": "ephemeral"}',
            ]
            # fmt: on
            if table_id:
                ai_pilot_cmd += ["--table-id", table_id]
            if a.prompt_path is not None:
                ai_pilot_cmd += ["--system-prompt", a.prompt_path.read_text()]
            if a.warm_bridge is not None:
                # Attach to the pre-warmed bridge instead of booting a JVM.
                ai_pilot_cmd += ["--bridge-url", f"http://127.0.0.1:{a.warm_bridge.mcp_port}/mcp"]  # type: ignore[attr-defined]
                with contextlib.suppress(OSError):
                    (self.game_dir / f"{a.user}_bridge.log").symlink_to(a.warm_bridge.log_path)  # type: ignore[attr-defined]
            await self._spawn(f"ai-pilot-{a.seat}", ai_pilot_cmd, MAGE_ROOT, pilot_env)

        if warm.bridge is not None and join_task is not None:
            # Blocks until the observer starts the game — unless the engine is
            # rejecting our deck ("Card not found - X - SET - N"), which the
            # bridge retries forever; then fail fast with the card's name.
            joined = await self._await_join(join_task, warm.bridge.log_path)
            assert joined.get("joined"), f"warm bridge failed to join: {joined}"
            with contextlib.suppress(OSError):
                (self.game_dir / "human-bridge.log").symlink_to(warm.bridge.log_path)
            host_state_path = self._adopt_state_log(warm.bridge.state_path, "human-bridge-state.jsonl")
            self.bridge = BridgeClient(warm.bridge.mcp_port)
        else:
            # Human bridge: direct java -cp, pinned to this game's table_id.
            mcp_port = free_port(19300)  # cold-path human bridge; the warm pool uses 19100+
            bridge_props = {
                "xmage.bridge.server": host,
                "xmage.bridge.port": str(port),
                "xmage.bridge.mcpPort": str(mcp_port),
                "xmage.bridge.username": self.human_user,
                "xmage.bridge.deck": str(plan.human_dck),
                "xmage.bridge.maxInteractionsPerTurn": "500",
                "xmage.bridge.stateLog": str(self.game_dir / "human-bridge-state.jsonl"),
            }
            host_state_path = self.game_dir / "human-bridge-state.jsonl"
            if table_id:
                bridge_props["xmage.bridge.tableId"] = table_id
            bridge_cmd = java_cmd(
                "Mage.Client.Bridge", "mage.client.bridge.BridgeClient", bridge_props, max_heap=HEAP_BRIDGE
            )
            await self._spawn("human-bridge", bridge_cmd, MAGE_ROOT / "Mage.Client.Bridge", env)
            await wait_port(host, mcp_port, 240)
            self.bridge = BridgeClient(mcp_port)
        await self.stream.append("engine.message", {"text": f"{plan.human_label} seated"})
        for h, jt in zip(plan.guest_seats, guest_joins, strict=True):
            await self.stream.append("engine.message", {"text": f"Seating {h.label}…"})
            joined = await jt
            if h.warm_bridge is not None:
                assert (joined or {}).get("joined"), f"guest bridge {h.seat} failed to join: {joined}"
                h.bridge = BridgeClient(h.warm_bridge.mcp_port)  # type: ignore[attr-defined]
                h.state_path = self._adopt_state_log(h.warm_bridge.state_path, f"guest-bridge-{h.seat}-state.jsonl")  # type: ignore[attr-defined]
            await self.stream.append("engine.message", {"text": f"{h.label} seated"})
        self.human_seats = [
            HumanSeat(
                seat=HUMAN_SEAT,
                user=self.human_user,
                dck=plan.human_dck,
                label=plan.human_label,
                person=self.host_person,
                bridge=self.bridge,
                state_path=host_state_path,
            ),
            *plan.guest_seats,
        ]

    async def _play(self, started: float, llm_seats: list[AISeat]) -> None:
        """Run the human loops to the end with the tails (engine events, bridge
        state, pilot logs, process logs) alongside; then make sure the winner
        reaches the stream."""
        tails = [
            asyncio.create_task(self._tail_engine_events()),
            *([asyncio.create_task(self._watch_replay())] if self.resume_from is not None else []),
            *(asyncio.create_task(self._tail_bridge_state(h)) for h in self.human_seats if h.state_path),
            *(asyncio.create_task(self._tail_pilot_log(a)) for a in llm_seats),
            asyncio.create_task(self._tee_process_logs()),
        ]
        final: dict | None = None
        self._started = started
        try:
            final = await self._human_loops()
        finally:
            for t in tails:
                t.cancel()
            # The bridge reports game over before the engine's game_end line is
            # tailed; drain once more so the winner reaches the stream, and fall
            # back to the bridge's result if the engine never wrote one.
            with contextlib.suppress(Exception):
                await self._drain_engine_events()
            if final is not None and not self._finished and not final.get("resume_failed"):
                await self._emit_finished_from_bridge(final)

    async def _spawn_observer(self, env: dict, host: str, port: int, suffix: str, players_config: str) -> str | None:
        """Cold path: spawn a fresh observer that creates the table; returns its id."""
        # Unique observer username too: two concurrent games whose observers
        # both log in as "spectator" kick each other off the shared server.
        spectator = f"spec-{suffix}"
        observer_env = dict(env)
        observer_env.update(
            {
                "XMAGE_AI_PUPPETEER": "1",
                "XMAGE_AI_PUPPETEER_USER": spectator,
                "XMAGE_AI_PUPPETEER_PASSWORD": "",
                "XMAGE_AI_PUPPETEER_SERVER": host,
                "XMAGE_AI_PUPPETEER_PORT": str(port),
                "XMAGE_AI_PUPPETEER_DISABLE_WHATS_NEW": "1",
                "XMAGE_AI_PUPPETEER_PLAYERS_CONFIG": players_config,
            }
        )
        observer_cmd = java_cmd(
            "Mage.Client.Observer",
            "mage.client.observer.ObserverMain",
            {
                "sun.java2d.xrender": "true",
                "xmage.observer.noWindow": "true",
                "xmage.aiPuppeteer.autoConnect": "true",
                "xmage.aiPuppeteer.autoStart": "true",
                "xmage.aiPuppeteer.disableWhatsNew": "true",
                "xmage.aiPuppeteer.server": host,
                "xmage.aiPuppeteer.port": str(port),
                "xmage.aiPuppeteer.user": spectator,
                "xmage.aiPuppeteer.password": "",
                "xmage.observer.gameDir": str(self.game_dir),
            },
            max_heap=HEAP_OBSERVER,
        )
        await self._spawn("observer", self._maybe_xvfb(observer_cmd), MAGE_ROOT / "Mage.Client.Observer", observer_env)
        return await self._await_table_id()

    async def _await_table_id(self) -> str | None:
        """Wait for the observer to create the table; return its id from the log."""
        path = self.game_dir / "observer.log"
        deadline = asyncio.get_running_loop().time() + 240
        pattern = re.compile(r"join table ([0-9a-f-]{36})")
        while True:
            if path.exists():
                content = await asyncio.to_thread(path.read_text, errors="replace")
                if "waiting for" in content:
                    m = pattern.search(content)
                    return m.group(1) if m else None
            if asyncio.get_running_loop().time() > deadline:
                raise TimeoutError("observer never created a table")
            await asyncio.sleep(1)

    _CARD_NOT_FOUND = re.compile(r"Card not found - (.+?) - ([A-Z0-9]+) - (\S+) in deck")

    async def _await_join(self, join_task: asyncio.Task, bridge_log: Path) -> dict:
        """Await the bridge's join_table; watch its log meanwhile for a deck the
        engine refuses, and abort with that message instead of a 4-minute timeout."""
        while True:
            done, _ = await asyncio.wait({join_task}, timeout=2.0)
            if done:
                return join_task.result()
            text = await asyncio.to_thread(
                lambda: bridge_log.read_text(errors="replace") if bridge_log.exists() else ""
            )
            m = self._CARD_NOT_FOUND.search(text)
            if m:
                join_task.cancel()
                card, set_code, number = m.group(1), m.group(2), m.group(3)
                raise RuntimeError(
                    f"The game engine doesn't have {card} ({set_code} {number}) — the deck can't load. "
                    "Swap that card out (it may be unimplemented in XMage) and try again."
                )

    async def _wait_for_log(self, name: str, needle: str, timeout: float) -> None:
        path = self.game_dir / name
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            if path.exists():
                content = await asyncio.to_thread(path.read_text, errors="replace")
                if needle in content:
                    return
            if asyncio.get_running_loop().time() > deadline:
                raise TimeoutError(f"{name}: never saw {needle!r}")
            await asyncio.sleep(2)

    def _adopt_state_log(self, warm_path: Path, name: str) -> Path:
        """A warm bridge writes its state log in the pool dir; link it into the
        game dir (cleanup moves the real file over the link)."""
        link = self.game_dir / name
        with contextlib.suppress(OSError):
            link.symlink_to(warm_path)
        return link

    async def _emit_board(self, h: HumanSeat, data: dict) -> None:
        """board.state for a seat: never older than the last one it was sent
        (the state-log tail and a priority-stop result both carry boards) and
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

    async def _tail_bridge_state(self, h: HumanSeat) -> None:
        """Forward the bridge's state log — every board change it sees, with
        the zone moves since the last — as board.state for the seat. This is
        what makes the board move between the seat's own priority stops.

        Lines that land within one poll are coalesced: the newest board goes
        out carrying every move since the last one sent, so a burst of engine
        updates is one board for the client (which skips to the final state
        anyway when it can't keep up) and not a flood in the event log."""
        assert h.state_path is not None
        offset = 0
        partial = b""
        while True:
            if h.state_path.exists():
                chunk = await asyncio.to_thread(_read_from, h.state_path, offset)
                offset += len(chunk)
                buf = partial + chunk
                lines = buf.split(b"\n")
                partial = lines.pop()  # a line still being written
                latest: dict | None = None
                moves: list = []
                for raw_line in lines:
                    try:
                        raw = json.loads(raw_line)
                    except json.JSONDecodeError:
                        continue
                    if raw.get("type") != "board" or not raw.get("players"):
                        continue
                    latest = raw
                    moves.extend(raw.get("moves") or [])
                if latest is not None and self.resume_from is not None:
                    gs = latest.get("game_seq")
                    if isinstance(gs, int) and gs <= self.resume_hold_seq:
                        latest = None  # the stream already has these boards
                if latest is not None:
                    data: dict = {"board": _lean_board(latest["players"]), "game_seq": latest.get("game_seq")}
                    if moves:
                        data["moves"] = moves
                    for key in ("stack", "combat"):
                        if latest.get(key):
                            data[key] = latest[key]
                    await self._emit_board(h, data)
            await asyncio.sleep(0.2)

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

    async def _emit_finished_from_bridge(self, result: dict) -> None:
        """game.finished from the bridge's own game-over result (no engine game_end seen)."""
        winner = result.get("winner")
        if result.get("player_dead") and not winner:
            text = "You lost"
        elif winner:
            text = f"Winner: {self._display.get(winner, winner)}"
        else:
            text = "Game over"
        self._finished = True
        await self.stream.append("game.finished", {"result": text, "source": "bridge"})

    async def _prepare_gameplan(self, seat: AISeat, env: dict) -> None:
        """Generate/load this seat's gameplan into a system-prompt file; loud but non-fatal."""
        deck = seat.deck
        try:
            entries = entries_from_dck(deck["cards"])
            plan = await asyncio.to_thread(
                get_or_generate,
                deck["name"],
                entries,
                self.card_index.get,
                env["ANTHROPIC_API_KEY"],  # type: ignore[attr-defined]
            )
            seat.prompt_path = self.game_dir / f"{seat.seat}-system-prompt.md"
            seat.prompt_path.write_text(compose_system_prompt(self._pilot_rules(), deck["name"], plan["plan"]))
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

    def _engine_info(self) -> dict:
        """What the game was played on, recorded on game.created; a resume needs the same."""
        return {"xmage": engine_version(), "pin": engine_pin()}

    def _pilot_rules(self) -> str:
        """The harness rules the gameplan is appended to (mage-bench's pilot prompt here)."""
        return (MAGE_ROOT / "puppeteer" / "prompts" / "default.md").read_text()

    async def _tail_pilot_log(self, seat: AISeat) -> None:
        """Surface an AI pilot's LLM failures in the game log. A silently
        failing pilot just passes every turn and looks like bad play."""
        path = self.game_dir / f"{seat.user}_llm.jsonl"
        offset = 0
        while True:
            if path.exists():
                text = await asyncio.to_thread(path.read_text)
                for line in text[offset:].splitlines(keepends=True):
                    if not line.endswith("\n"):
                        break
                    offset += len(line)
                    try:
                        raw = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    etype = raw.get("type")
                    if etype == "llm_response" and raw.get("usage"):
                        seat.llm_calls += 1
                        # The pilot logs prompt_tokens (whole prompt) and cached_tokens;
                        # cache writes aren't broken out, so they're priced as input.
                        u = raw["usage"]
                        cached = int(u.get("cached_tokens") or 0)
                        ledger().record(
                            "pilot",
                            str(raw.get("model") or "claude-haiku-4-5"),
                            input_tokens=max(0, int(u.get("prompt_tokens") or 0) - cached),
                            cache_read=cached,
                            output_tokens=int(u.get("completion_tokens") or 0),
                            user=self.owner or self.player_name,
                            game_id=self.game_dir.name,
                            seat=seat.seat,
                        )
                    elif etype == "llm_error":
                        seat.llm_errors += 1
                        errors = seat.llm_errors
                        msg = str(raw.get("error_message", ""))[:200]
                        log_event(
                            logger,
                            "pilot.llm_error",
                            logging.WARNING,
                            game_id=self.game_dir.name,
                            seat=seat.seat,
                            n=errors,
                            error_type=raw.get("error_type"),
                            message=msg,
                        )
                        # First failure loudly, then every 10th so a broken pilot stays visible without flooding.
                        if errors == 1 or errors % 10 == 0:
                            await self.stream.append(
                                "error",
                                {"message": f"{seat.label}: LLM error #{errors}: {raw.get('error_type')}: {msg}"},
                            )
                    elif etype == "permanent_llm_failure":
                        seat.gave_up = True
                        await self.stream.append("error", {"message": f"{seat.label} gave up: {raw.get('reason')}"})
                    elif etype == "auto_pilot_mode":
                        seat.gave_up = True
                        await self.stream.append(
                            "error",
                            {
                                "message": f"{seat.label} switched to autopilot (passing everything): {raw.get('reason')}"
                            },
                        )
            await asyncio.sleep(2)

    # Lines from the JVM / pilot process logs worth a WARN in the server log.
    # JVM native-access nags and the observer's missing sound files are not.
    _LOG_SIGNAL = re.compile(r"\bERROR\b|Exception|Traceback|\bFATAL\b")
    _LOG_NOISE = re.compile(
        r"sounds/|native access|Restricted method|JavaFX configuration|System::load|WhatsNew|Ping failed"
    )
    _TEE_MAX = 20  # per file per game; a wedged JVM can log the same stack forever

    async def _tee_process_logs(self) -> None:
        """Tee ERROR-ish lines of the per-game process logs (observer, bridges,
        pilots) into the structured server log, so `fly logs` shows an engine
        failure next to the game it belongs to. The files stay on disk."""
        names = ["observer.log", "human-bridge.log", *(f"ai-pilot-{a.seat}.log" for a in self.ai_seats if not a.cpu)]
        names += [f"{a.user}_bridge.log" for a in self.ai_seats if not a.cpu]
        offsets = dict.fromkeys(names, 0)
        sent = dict.fromkeys(names, 0)
        while True:
            for name in names:
                path = self.game_dir / name
                if sent[name] >= self._TEE_MAX or not path.exists():
                    continue
                try:
                    chunk = await asyncio.to_thread(_read_from, path, offsets[name])
                except OSError:
                    continue
                offsets[name] += len(chunk)
                for line in chunk.decode("utf-8", errors="replace").splitlines():
                    if self._LOG_SIGNAL.search(line) and not self._LOG_NOISE.search(line):
                        sent[name] += 1
                        log_event(
                            logger,
                            "process.log",
                            logging.WARNING,
                            game_id=self.game_dir.name,
                            file=name,
                            line=line.strip()[:400],
                        )
                        if sent[name] >= self._TEE_MAX:
                            log_event(logger, "process.log.muted", game_id=self.game_dir.name, file=name)
                            break
            await asyncio.sleep(5)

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
        """The bridge's own messages — "[System] Couldn't pay for X…" when it
        cancels a cast for lack of mana — arrive as `recent_chat` on the next
        result and were never shown; a spell then vanished without a word
        (a report on 2026-09-16). Each is delivered once, to that seat."""
        for line in result.get("recent_chat") or []:
            text = str(line)
            if text.startswith("[System] "):
                await self.stream.append("engine.message", {"text": text.removeprefix("[System] ")}, seat=h.seat)

    async def _human_loop(self, h: HumanSeat) -> dict:
        """Drive one human seat until the game ends; returns the final bridge result."""
        assert h.bridge is not None
        bridge = h.bridge
        # A person decides what pays for a spell by tapping sources first (Crystal
        # Vein's sacrifice, not the Forest); pilots keep the auto-tapper alone.
        await bridge.call("offer_mana_sources", {"enabled": True})
        result = await bridge.call("pass_priority", {})
        if h.seat == HUMAN_SEAT:
            # Startup metric for the always-hot-engine work: created -> first decision.
            elapsed = asyncio.get_running_loop().time() - self._started
            await self.stream.append(
                "engine.message", {"text": f"Table ready in {elapsed:.0f}s", "setup_seconds": round(elapsed, 1)}
            )
        while True:
            await self._relay_chat(h, result)
            if is_game_over(result):
                return result
            if not result.get("action_pending"):
                result = await bridge.call("pass_priority", {})
                continue

            board = result.get("board")
            if board:
                await self._emit_board(h, {"board": board, "game_seq": result.get("game_seq")})
            # "Play instants and activated abilities?" with nothing castable:
            # answer it here so the player isn't asked at every step of every
            # turn. The board above still refreshes on each of these stops.
            if is_empty_priority_window(result) or should_auto_pass(result, h.user, self.stops_for(h.seat)):
                result = await bridge.call("choose_action", {"choice": "no"})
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
                # Undo: XMage rolls the game back to a turn start once the other
                # bridges grant it (they auto-grant; CPU seats aren't asked). The
                # engine then re-asks whatever comes first; resync from there.
                turns = int(choice.split(":", 1)[1] or 0)
                rb = await bridge.call("rollback_turns", {"turns": turns})
                if not rb.get("success"):
                    await self.stream.append(
                        "engine.message",
                        {"text": f"Undo not possible: {rb.get('error') or 'engine declined'}"},
                        seat=h.seat,
                    )
                await asyncio.sleep(1.5)
                result = await bridge.call("get_action_choices", {})
                continue
            result = await bridge.call("choose_action", action_args_for(choice))
            if choice.startswith("blk:") and not result.get("error"):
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
            if result.get("error"):
                note = f"Engine rejected that: {result['error']}"
                if result.get("retryable"):
                    await self.stream.append("engine.message", {"text": note}, seat=h.seat)
                    result = await bridge.call("get_action_choices", {})
                else:
                    await self.stream.append("error", {"message": note}, seat=h.seat)
                    result = await bridge.call("pass_priority", {})

    async def _cleanup(self) -> None:
        # Ending the table on the engine comes first: killing our processes
        # alone leaves the match running with its CPU players.
        obs = getattr(self, "_warm_observer", None)
        if obs is not None:
            with contextlib.suppress(Exception):
                await asyncio.shield(obs.end_table())
        # Warm bridges wrote their state log in the pool dir; keep it with the
        # game (replays and reports read the game dir) instead of a dangling link.
        for h in self.human_seats:
            if h.state_path is not None and h.state_path.is_symlink():
                with contextlib.suppress(OSError):
                    real = h.state_path.resolve()
                    h.state_path.unlink()
                    os.replace(real, h.state_path)
        if self.bridge is not None:
            await self.bridge.close()
        for h in self.human_seats:
            if h.bridge is not None and h.bridge is not self.bridge:
                with contextlib.suppress(Exception):
                    await h.bridge.close()
        for proc in self.procs:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(os.getpgid(proc.pid), 15)
        await asyncio.sleep(0)
