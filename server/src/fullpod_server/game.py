"""Game lifecycle: a Game owns its event stream, decision router, and driver task.

The driver (xmage_game.XMageGame) produces the game; `GameRegistry.driver_factory`
lets tests substitute a scripted one (tests/scripted_game.py).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

from fullpod_server.archive import GameArchive, valid_id
from fullpod_server.auth import OWNER_ID
from fullpod_server.bridge_protocol import EngineGameDied
from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.games_index import INDEXED_EVENTS, GamesIndex
from fullpod_server.history import TURN_RE
from fullpod_server.oplog import log_event
from fullpod_server.seats import CONCEDE, CPU_SPEEDS, cpu_speed_of

logger = logging.getLogger(__name__)

# Who may look at a game (docs/multiplayer-pods.md "Visibility"). Public: any
# signed-in account may read it (list, replay, watch with hands stripped).
# Private: only the people at it (creator, seated humans) and the owner.
VISIBILITIES = ("public", "private")

# What a shutdown says on every live stream before it parks the games
# (docs/game-runtime.md "A promotion parks live games"). One line, in the game
# log, because the sockets are usually gone by the time it is written: the
# board reads it out of the record when it reconnects.
SHUTDOWN_REASON = "Server restarting"
SHUTDOWN_PARKED = "Server update in progress — the game picks up where it left off."
SHUTDOWN_ENDED = "Server update in progress — this game ends here:"
# A game only its own engine pin can resume (a saved board and no replayable
# record, #21): the outgoing process can't know whether the update moves it.
SHUTDOWN_PARKED_PIN_BOUND = (
    "Server update in progress — the game picks up where it left off, "
    "unless the update changes the game engine: then it ends here."
)
# What the watchdog says on every game when the engine JVM exits under it
# (docs/game-runtime.md "The JVM exits"): parked like a promotion, not ended.
ENGINE_CRASH_REASON = "Game engine crashed"
ENGINE_CRASH_PARKED = (
    "The game engine crashed and is restarting — nobody won; the game is paused where it stopped. "
    "Resume it from the lobby."
)
ENGINE_CRASH_ENDED = "The game engine crashed — this game ends here:"


def normalize_visibility(value: object, default: str = "public") -> str:
    v = str(value or "").strip().lower()
    return v if v in VISIBILITIES else default


def record_visibility(events, default: str = "private") -> str:
    """A recorded game's visibility: what `game.created` said, then the last
    `game.visibility` change. `events` are Events or their dicts."""
    out = default
    for e in events:
        t = e.type if hasattr(e, "type") else e.get("type")
        data = (e.data if hasattr(e, "data") else e.get("data")) or {}
        if t in ("game.created", "game.visibility"):
            out = normalize_visibility(data.get("visibility"), out)
    return out


def record_rules(events) -> dict:
    """The table's rules as a record left them: `game.created.rules`, with
    each `rules.changed` since laid over it (the CPU speed the host changed
    mid-game). `events` are Events or their dicts."""
    out: dict = {}
    for e in events:
        t = e.type if hasattr(e, "type") else e.get("type")
        data = (e.data if hasattr(e, "data") else e.get("data")) or {}
        if t == "game.created":
            out = dict(data.get("rules") or {})
        elif t == "rules.changed":
            out.update({k: v for k, v in data.items() if k != "by"})
    return out


@dataclass
class Game:
    game_id: str
    stream: EventStream
    router: DecisionRouter
    task: asyncio.Task | None = None
    driver: object | None = None
    owner: str | None = None
    # seat id -> person id for the human seats, known at creation (before the
    # driver has emitted game.created) so a websocket can be mapped at once.
    seat_people_map: dict[str, str | None] = field(default_factory=dict)
    human_seats: list[str] = field(default_factory=lambda: ["You"])
    # Seats whose player dropped: seat -> the auto-answer task (cancelled on reconnect).
    absent: dict[str, asyncio.Task] = field(default_factory=dict)
    connections: dict[str, int] = field(default_factory=dict)
    # Called when every human seat has been gone for the abandon window; the
    # registry installs it (aborts the game so pilots stop spending).
    on_abandoned: object | None = None
    abandon_after: float = 600.0
    # Held so the abort task isn't garbage-collected mid-flight (the loop that
    # starts it returns immediately, leaving no other reference).
    abandon_task: asyncio.Task | None = None
    # Fire-and-forget appends (overlap markers) kept referenced until done.
    side_tasks: list[asyncio.Task] = field(default_factory=list)
    # Resume: how many recorded decisions the engine replays before live play.
    resume_total: int = 0
    from_snapshot: bool = False  # resumed from the engine's saved board, not a replayed record
    created_at: float = field(default_factory=time.time)
    # Set once the stuck detector has put an `error` event in the stream, so
    # a wedged game is reported once, not every sweep.
    stuck_flagged: bool = False
    # People watching read-only: reached the game through its table's code
    # after the start (docs/multiplayer-pods.md). They get the hand-less view.
    spectators: set[str] = field(default_factory=set)
    visibility: str = "public"
    # The table's rules (models.TableRules), as the game was created or
    # resumed with: the socket reads `chat` off this, the engine the rest.
    rules: dict = field(default_factory=dict)
    # When each seat last spoke, newest last (docs/game-runtime.md "Player
    # chat"): the rate limit's window, per seat rather than per socket so a
    # second tab is not a second voice.
    chat_said: dict[str, list[float]] = field(default_factory=dict)

    async def set_visibility(self, visibility: str, by: str | None = None) -> str:
        """Public or private, changed by the host mid-game; recorded on the
        stream so history, replays and a resume read the same answer."""
        visibility = normalize_visibility(visibility, self.visibility)
        if visibility != self.visibility:
            self.visibility = visibility
            if visibility == "private":
                self.spectators.clear()
            await self.stream.append("game.visibility", {"visibility": visibility, "by": by})
        return self.visibility

    async def set_cpu_speed(self, speed: str, by: str | None = None, label: str | None = None) -> int:
        """The table's CPU speed, changed mid-game by the host
        (docs/ai-opponents.md "CPU speed"): the driver tells the engine, and
        `rules.changed` records it, so a resume re-applies it and the replay
        shows when it changed. Returns how many CPU seats the engine was told
        (0 for a driver without CPUs, or the demo). No event when nothing
        changed."""
        speed = cpu_speed_of(speed)
        if speed == cpu_speed_of(self.rules.get("cpu_speed")):
            return 0
        # The rule is remembered only once the engine has it: a `set` that
        # fails leaves the table at the speed the stream says, so the host's
        # retry is a real change and not a silent no-op.
        setter = getattr(self.driver, "set_cpu_speed", None)
        told = int(await setter(speed)) if setter is not None else 0
        self.rules = {**self.rules, "cpu_speed": speed}
        await self.stream.append("rules.changed", {"cpu_speed": speed, "by": by})
        who = label or "The host"
        await self.stream.append(
            "engine.message", {"text": f"{who} set the CPUs to {speed.title()} ({CPU_SPEEDS[speed]} s a think)"}
        )
        return told

    def chat_allowed(self, seat: str, burst: int, window: float) -> bool:
        """True (and remembers the message) when this seat may say one more
        thing: at most `burst` in the last `window` seconds."""
        now = time.time()
        said = [t for t in self.chat_said.get(seat, []) if now - t < window]
        self.chat_said[seat] = said
        if len(said) >= burst:
            return False
        said.append(now)
        return True

    def skip(self, seat: str, idle_for: float) -> list[str]:
        """Answer a seat's pending decisions with the safe default — what the
        disconnect grace does, on demand, for a player who is present but not
        answering. Only the ones asked at least `idle_for` seconds ago: a
        decision the seat was just given is theirs to make. Returns the
        request ids answered."""
        done = []
        for rid in self.router.pending_for(seat, idle_for=idle_for):
            choice = self.router.safe_default(rid)
            if choice is not None and self.router.answer(rid, choice, seat=seat):
                done.append(rid)
        return done

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    async def concede(self, seat: str) -> bool:
        """A seated player gives up: the engine is told (the seat loses; the
        game ends, or goes on for the others) and the question the seat may
        be sitting on is answered with the concede marker so its loop stops
        waiting on a browser. False when this game's driver has no engine
        to tell (the demo)."""
        if self.driver is None or not hasattr(self.driver, "concede") or not self.running:
            return False
        ok = await self.driver.concede(seat)  # type: ignore[attr-defined]
        if ok:
            for rid in self.router.pending_for(seat):
                self.router.answer(rid, CONCEDE, seat=seat)
        return ok

    def seat_connected(self, seat: str) -> None:
        self.connections[seat] = self.connections.get(seat, 0) + 1
        task = self.absent.pop(seat, None)
        if task is not None:
            task.cancel()

    @property
    def solo(self) -> bool:
        """One human at the table: nobody waits on a dropped phone but its owner."""
        return len(self.human_seats) <= 1

    def seat_disconnected(self, seat: str, grace: float, label: str | None = None) -> None:
        """Last socket for a seat closed — a dropped phone or the Leave
        button, the same thing from here: the seat stays theirs and a new
        socket picks it up (`seat_connected`). At a table (2+ humans): after
        `grace` seconds answer that seat's decisions with the safe default
        until it reconnects, so one absence doesn't freeze the others. Solo
        games just wait (the AI only moves when you answer); after
        `abandon_after` with nobody back, `on_abandoned` parks the game if it
        can be resumed, else leaves it waiting (`GameRegistry._abandon`)."""
        self.connections[seat] = max(0, self.connections.get(seat, 0) - 1)
        if self.connections[seat] > 0 or seat in self.absent:
            return
        if self.task is None or self.task.done():
            return
        self.absent[seat] = asyncio.create_task(self._auto_answer(seat, grace, label or seat), name=f"absent-{seat}")

    def everyone_gone(self) -> bool:
        return bool(self.human_seats) and all(self.connections.get(s, 0) == 0 for s in self.human_seats)

    async def _auto_answer(self, seat: str, grace: float, label: str) -> None:
        gone_since = asyncio.get_running_loop().time()
        if not self.solo:
            await asyncio.sleep(grace)
            await self.stream.append(
                "engine.message", {"text": f"{label} is away — passing for them until they're back"}
            )
        try:
            while self.task is not None and not self.task.done():
                if not self.solo:
                    for rid in self.router.pending_for(seat):
                        choice = self.router.safe_default(rid)
                        if choice is not None:
                            self.router.answer(rid, choice, seat=seat)
                if (
                    self.everyone_gone()
                    and asyncio.get_running_loop().time() - gone_since > self.abandon_after
                    and self.on_abandoned is not None
                ):
                    logger.info("game %s abandoned by every human seat; aborting", self.game_id)
                    self.abandon_task = asyncio.create_task(self.on_abandoned())  # type: ignore[operator]
                    return
                await asyncio.sleep(1.0)
        finally:
            self.absent.pop(seat, None)

    async def stop_pass_until(self, seat: str) -> bool:
        """The player drops a "Pass until…" hold (the Stop control,
        docs/board-ui.md "Hold Pass"). Nothing is answered — a question the
        seat is sitting on stays theirs to answer — the driver simply stops
        passing for them, and the stream says so, which is also how the
        client's "Passing — holding…" run ends (`hold_ended`). False when
        this seat has no hold, or the driver has no holds (the demo)."""
        holds = getattr(self.driver, "pass_until_by_seat", None)
        if not isinstance(holds, dict) or holds.pop(seat, None) is None:
            return False
        await self.stream.append("engine.message", {"text": "Stopped holding", "hold_ended": True}, seat=seat)
        return True

    async def stop_repeat(self, seat: str) -> bool:
        """The player stops a "Repeat ×N" (the Stop beside "Repeating…",
        docs/game-runtime.md "Decisions in play"). Like stopping a hold it
        answers nothing: the driver gives no more of the loop's answers, the
        next question is the person's, and the stream says how far it got.
        False when this seat has no repeat running, or the driver has none
        (the demo)."""
        repeats = getattr(self.driver, "repeat_by_seat", None)
        rep = repeats.pop(seat, None) if isinstance(repeats, dict) else None
        if rep is None:
            return False
        await self.stream.append("engine.message", rep.ended("you stopped it"), seat=seat)
        return True

    async def forget_answers(self, seat: str) -> bool:
        """The player drops every remembered answer (docs/board-ui.md
        "Remembered answers"). Nothing is answered — the memory is the
        engine's, and the stream says so, so the log shows where the
        questions came back. False for a driver without the setting (the demo)."""
        forget = getattr(self.driver, "forget_answers", None)
        if forget is None or not await forget(seat):
            return False
        await self.stream.append("engine.message", {"text": "Forgot the remembered answers"}, seat=seat)
        return True

    def set_full_control(self, on: bool, seat: str | None = None) -> bool:
        """Live stops toggle (per seat at a table); drivers without the setting (demo) ignore it."""
        if self.driver is None or not hasattr(self.driver, "full_control"):
            return False
        if seat and hasattr(self.driver, "set_full_control"):
            # The engine driver: the server's stops and the engine's own-cast window together.
            self.driver.set_full_control(on, seat)  # type: ignore[attr-defined]
        elif seat and hasattr(self.driver, "full_control_by_seat"):
            self.driver.full_control_by_seat[seat] = on  # type: ignore[attr-defined]
        else:
            self.driver.full_control = on  # type: ignore[attr-defined]
        return True

    def seat_people(self) -> dict[str, str | None]:
        """seat id -> person id for the human seats."""
        return dict(self.seat_people_map)

    async def shutdown(self) -> None:
        for t in list(self.absent.values()):
            t.cancel()
        if self.task is not None and not self.task.done():
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task


def resume_ai_decks(game_dir: Path, events: list, opponent: str | None) -> list[dict]:
    """The AI seats' specs a resume seats, from the record: each seat's deck
    as it was, CPU or LLM pilot as `opponent` and earlier resumes leave it."""
    created = next((e.data for e in events if e.type == "game.created"), {})
    joined = {e.seat: e.data for e in events if e.type == "seat.joined"}
    llm_now: set[str] = set()
    for e in events:
        if e.type == "game.resumed":
            llm_now |= set(e.data.get("cpu_to_llm") or [])
    # The plan each AI seat is playing is on the stream (`ai.gameplan`, the
    # whole text), so it comes back with the seat: a golden deck's reviewed
    # plan is never regenerated behind the game's back (docs/golden-decks.md
    # — the repo is the source of truth, and nothing is generated for one),
    # and no seat's plan silently changes halfway through a game.
    plans = {e.seat: e.data for e in events if e.type == "ai.gameplan"}
    ai_decks = []
    for seat in created.get("players") or []:
        if not seat.startswith("AI-"):
            continue
        j = joined.get(seat) or {}
        dck = _dck_for(game_dir, j.get("deck"), prefix=f"ai{seat[3:]}-")
        was_cpu = bool(j.get("cpu"))
        spec = {
            "name": j.get("deck") or seat,
            "strategy": j.get("strategy", ""),
            "ai_deck_id": j.get("ai_deck_id"),
            "deck_id": j.get("deck_id"),
            "cards": dck.read_text().splitlines() if dck else [],
            "cpu": was_cpu and seat not in llm_now and opponent != "llm",
            # The engine username stays the CPU's (the saved board names it).
            "was_cpu": was_cpu,
        }
        if plan := (plans.get(seat) or {}).get("plan"):
            spec["gameplan"] = plan
            spec["gameplan_hash"] = (plans.get(seat) or {}).get("hash", "")
        ai_decks.append(spec)
    return ai_decks


@dataclass
class GameRegistry:
    data_dir: Path
    xmage_server: object | None = None  # XMageServer, injected at app startup
    driver_factory: object | None = None  # tests: (stream, router, **kw) -> driver, instead of XMageGame
    cards: object | None = None  # CardIndex, for AI gameplan generation
    games: dict[str, Game] = field(default_factory=dict)
    # Seconds every human seat may be disconnected before the game is aborted
    # (after the per-seat auto-pass grace), so a closed tab can't leave pilots
    # spending money on an empty table.
    abandon_after: float = float(__import__("os").environ.get("FULLPOD_ABANDON_S", "600"))
    # Solo games wait while you're away and are parked this long after their
    # last socket closed (owner decision, 2026-10-01: 10 minutes, down from an
    # hour, now that every game resumes from its saved board — #25).
    abandon_after_solo: float = float(__import__("os").environ.get("FULLPOD_ABANDON_SOLO_S", "600"))
    # Called with (game_id, outcome ∈ finished|crashed|aborted) when a game is
    # over for good — not on pause, which keeps the record for a resume. The
    # app uses it to close the table the game was started from.
    on_game_over: Callable[[str, str], None] | None = None
    # `pin_bound`'s answer per game, keyed to the session (Game) it was read for.
    _pin_bound: dict[str, tuple[Game, bool]] = field(default_factory=dict)
    # The `games` index (games_index.py): written at create, resume, park and
    # finish, read by every listing. None = not kept (a registry built bare
    # in a test).
    index: GamesIndex | None = None
    # Index writes started from a sync callback (a driver that stopped on its
    # own), kept referenced until done; and the uploads they start.
    _index_tasks: set[asyncio.Task] = field(default_factory=set)
    # The bucket's copy of every game and the local cache (archive.py). None
    # = no bucket at all (a registry built bare in a test): every game is
    # its local directory.
    archive: GameArchive | None = None
    _uploading: dict[str, asyncio.Task] = field(default_factory=dict)
    _upload_again: set[str] = field(default_factory=set)
    # Resumes being prepared off the loop (`resume_off_loop`), by game id.
    _resuming: dict[str, asyncio.Future] = field(default_factory=dict)
    # A running game's checkpoint in flight, and the turn the next one is for
    # (`checkpoint_soon`): a turn line during one runs it once more after.
    _checkpointing: dict[str, asyncio.Task] = field(default_factory=dict)
    _checkpoint_turn: dict[str, int | None] = field(default_factory=dict)
    _closing: bool = False

    def live(self, game_id: str) -> bool:
        """A session holds this game now (what the index calls `running`)."""
        game = self.games.get(game_id)
        return game is not None and (game.task is None or not game.task.done())

    def game_dir(self, game_id: str) -> Path:
        """Every reader's way to a game's directory (`GameArchive.game_dir`):
        the local one, fetched from the bucket when it is not here. Blocks
        on a fetch — call it off the event loop. An id that is not a game id
        (`archive.valid_id`: `..`, a path) is a directory no game has — a
        game id has no dot — so it never reaches outside `data_dir` (#126)."""
        if not valid_id(game_id):
            return self.data_dir / ".no-such-game"
        if self.archive is None:
            return self.data_dir / game_id
        return self.archive.game_dir(game_id)

    async def reindex(self, game_id: str) -> None:
        """Rewrite the game's index row from its stream, off the event loop
        (`GamesIndex.update`; a failure is logged, never the game's). A row
        that says the game stopped is a write to it: the bucket's copy is
        uploaded again, in a task of its own (`upload_soon`)."""
        if self.index is None:
            return
        try:
            doc = await asyncio.to_thread(self.index.update, game_id, self.live)
        except Exception:
            logger.exception("games index: couldn't write %s", game_id)
            return
        if doc is not None and doc.get("state") != "running" and not self.live(game_id):
            self.upload_soon(game_id)

    async def _in_bucket_thread(self, fn, *args):
        """`fn(*args)` on the archive's own threads (`GameArchive.executor`)."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self.archive.executor, fn, *args)  # type: ignore[union-attr]

    def upload_soon(self, game_id: str, *, closing_too: bool = False) -> None:
        """Upload the game off every game's task; one upload per game at a
        time, and a write during one runs it once more after. A failure is
        logged and left to the ops loop's next pass (`GameArchive.pending`).
        Not once the process is going down, except for the park's own
        (`closing_too`, `store_now`)."""
        if self.archive is None or (self._closing and not closing_too):
            return
        if game_id in self._uploading:
            self._upload_again.add(game_id)
            return

        async def run() -> None:
            try:
                while True:
                    self._upload_again.discard(game_id)
                    try:
                        await self._in_bucket_thread(self.archive.upload, game_id)  # type: ignore[union-attr]
                    except Exception as exc:
                        log_event(logger, "game.store_failed", logging.WARNING, game_id=game_id, error=repr(exc))
                        return
                    if game_id not in self._upload_again:
                        return
            finally:
                self._uploading.pop(game_id, None)

        task = asyncio.get_running_loop().create_task(run(), name=f"upload-{game_id}")
        self._uploading[game_id] = task

    async def store_now(self, game_id: str) -> None:
        """Upload the stopped game and wait for it: a shutdown's park, whose
        bound (`park_all`) is this wait's too."""
        if self.archive is None:
            return
        self.upload_soon(game_id, closing_too=True)
        task = self._uploading.get(game_id)
        if task is not None:
            await task

    def checkpoint_soon(self, game_id: str, turn: int | None = None) -> None:
        """A running game's checkpoint (`GameArchive.checkpoint`), at each
        turn line: in a task of its own on the archive's threads, so neither
        the game's task nor its stream ever waits on the bucket. One per
        game at a time; the turn lines that arrive while one runs make one
        more after it, for the newest of them — a slow bucket checkpoints
        less often, never later and later. A failure is logged and the next
        turn tries again."""
        if self.archive is None or self._closing:
            return
        self._checkpoint_turn[game_id] = turn
        if game_id in self._checkpointing:
            return

        async def run() -> None:
            try:
                while game_id in self._checkpoint_turn and self.live(game_id) and not self._closing:
                    at = self._checkpoint_turn.pop(game_id)
                    try:
                        r = await self._in_bucket_thread(self.archive.checkpoint, game_id, at)  # type: ignore[union-attr]
                    except Exception as exc:
                        log_event(logger, "game.checkpoint_failed", logging.WARNING, game_id=game_id, error=repr(exc))
                        continue
                    if r.get("status") == "checkpointed" and self.index is not None:
                        # The row says what the copy is (its turn, its saved
                        # board): what History offers if this process dies.
                        with contextlib.suppress(Exception):
                            await asyncio.to_thread(self.index.update, game_id, self.live)
            finally:
                self._checkpointing.pop(game_id, None)
                self._checkpoint_turn.pop(game_id, None)

        self._checkpointing[game_id] = asyncio.get_running_loop().create_task(run(), name=f"checkpoint-{game_id}")

    async def settle(self) -> None:
        """Wait for the index writes, uploads and checkpoints in flight (tests, shutdown)."""
        while self._index_tasks or self._uploading or self._checkpointing:
            await asyncio.gather(
                *self._index_tasks, *self._uploading.values(), *self._checkpointing.values(), return_exceptions=True
            )

    def delete(self, game_id: str) -> bool:
        """A game's history gone: its bucket copy, its directory, its row."""
        if self.archive is not None:
            return self.archive.delete(game_id)
        from fullpod_server.history import delete_game_dir

        deleted = delete_game_dir(self.data_dir, game_id)
        if deleted and self.index is not None:
            self.index.forget(game_id)
        return deleted

    def _watch(self, game_id: str, stream: EventStream) -> None:
        """Rewrite the index row on the stream's lifecycle events, and
        checkpoint the game at each turn line (`checkpoint_soon`)."""
        if self.index is None and self.archive is None:
            return

        async def on_event(event) -> None:
            if event.type in INDEXED_EVENTS:
                await self.reindex(game_id)
            elif event.type == "engine.message" and (m := TURN_RE.match(str(event.data.get("text", "")))):
                self.checkpoint_soon(game_id, int(m.group(1)))

        stream.on_event = on_event

    def _stopped(self, game_id: str, t: asyncio.Task, *, report: bool = True) -> None:
        """The driver task is done. A cancel is a pause or an abort (each
        writes the index and reports itself); otherwise it finished or
        crashed, and the index row stops saying running."""
        if t.cancelled():
            return
        if self.index is not None:
            task = asyncio.get_running_loop().create_task(self.reindex(game_id))
            self._index_tasks.add(task)
            task.add_done_callback(self._index_tasks.discard)
        if report:
            self._game_over(game_id, "crashed" if t.exception() else "finished")

    def _game_over(self, game_id: str, outcome: str) -> None:
        if self.on_game_over is None:
            return
        try:
            self.on_game_over(game_id, outcome)
        except Exception:
            logger.exception("on_game_over hook failed (%s)", game_id)

    def create(
        self,
        human_deck_dck: str | None = None,
        human_deck_name: str | None = None,
        human_deck_ref: dict | None = None,
        ai_decks: list[dict | None] | None = None,
        player_name: str | None = None,
        owner: str | None = None,
        host_person: str | None = None,
        guests: list[dict] | None = None,
        visibility: str = "public",
        rules: dict | None = None,
        host_mats: dict | None = None,
    ) -> Game:
        game_id = uuid.uuid4().hex[:12]
        game_dir = self.data_dir / game_id
        game_dir.mkdir(parents=True, exist_ok=True)
        stream = EventStream(jsonl_path=game_dir / "events.jsonl")
        router = DecisionRouter(stream=stream)
        game = Game(game_id=game_id, stream=stream, router=router, owner=owner)
        game.visibility = normalize_visibility(visibility)
        game.rules = dict(rules or {})
        game.seat_people_map = {
            "You": host_person,
            **{f"P{i}": g.get("person") for i, g in enumerate(guests or [], start=2)},
        }
        game.human_seats = list(game.seat_people_map)
        game.abandon_after = self.abandon_after if len(game.human_seats) > 1 else self.abandon_after_solo
        game.on_abandoned = lambda: self._abandon(game_id)

        if self.driver_factory is not None:
            # The seats' decks go to a test driver as they go to the engine's
            # (and as `resume` hands them), so a test can read what a seat was
            # given: `driver.kw["ai_decks"]`.
            driver = self.driver_factory(
                stream,
                router,
                owner=owner,
                game_dir=game_dir,
                human_deck_dck=human_deck_dck,
                human_deck_name=human_deck_name,
                human_deck_ref=human_deck_ref,
                ai_decks=list(ai_decks) if ai_decks is not None else [None],
                player_name=player_name,
                host_person=host_person,
                guests=list(guests or []),
                visibility=game.visibility,
                rules=dict(rules or {}),
            )  # type: ignore[operator]
        else:
            cls, engine_kw = self._driver_class()
            driver = cls(
                stream,
                router,
                game_dir,
                human_deck_dck=human_deck_dck,
                human_deck_name=human_deck_name,
                human_deck_ref=human_deck_ref,
                card_index=self.cards,
                ai_decks=list(ai_decks) if ai_decks is not None else [None],
                player_name=player_name,
                owner=owner,
                host_person=host_person,
                guests=list(guests or []),
                visibility=game.visibility,
                rules=dict(rules or {}),
                host_mats=host_mats,
                **engine_kw,
            )

        game.driver = driver
        # Games running at the same time no longer touch each other's shuffles:
        # every seeded game draws from a generator of its own on the engine
        # (pin 2026-09-17k, docs/save-resume.md phase 7). Records from before
        # carry `game.overlapped` and stay read-only; nothing writes it now.
        game.task = asyncio.create_task(_run_driver(driver, stream), name=f"game-{game_id}")
        # A cancelled task is a pause or an abort (abort reports itself below).
        game.task.add_done_callback(lambda t: self._stopped(game_id, t))
        self.games[game_id] = game
        self._watch(game_id, stream)
        if self.index is not None:
            # Before anything is awaited: `require_room` counts this game from
            # the index, so the next start sees it.
            try:
                self.index.stub(game_id, owner=owner, seat_people=game.seat_people_map, visibility=game.visibility)
            except Exception:
                logger.exception("games index: couldn't write %s", game_id)
        log_event(
            logger,
            "game.create",
            game_id=game_id,
            owner=owner,
            humans=len(game.human_seats),
            ai=[("cpu" if (d or {}).get("cpu") else "llm") for d in (ai_decks or [None])],
            visibility=game.visibility,
        )
        return game

    def _driver_class(self):
        """The engine driver a real game gets: XMageGame on the app's seat engine."""
        assert self.xmage_server is not None, "the engine was not started"
        assert self.xmage_server.running, "the engine is not running"  # type: ignore[attr-defined]
        from fullpod_server.xmage_game import XMageGame

        return XMageGame, {"engine": self.xmage_server}

    def running(self) -> list[Game]:
        return [g for g in self.games.values() if g.running]

    def plans_on_resume(self, game_id: str, opponent: str | None = None) -> int:
        """How many AI seats a resume would generate a gameplan for: an LLM
        seat the record has no plan for (it was XMage's CPU until now) whose
        list's plan is not cached — the route gates and prices those as a new
        game's (`routes.games.gate_new_plans`)."""
        from fullpod_server.gameplan import needs_generation

        game_dir = self.game_dir(game_id)
        wanted = {"game.created", "seat.joined", "game.resumed", "ai.gameplan"}
        events = []
        with open(game_dir / "events.jsonl") as fh:  # the few events it reads, no board fold
            for line in fh:
                raw = json.loads(line)
                if raw.get("type") in wanted:
                    events.append(SimpleNamespace(type=raw["type"], seat=raw.get("seat"), data=raw.get("data") or {}))
        return sum(needs_generation(d) for d in resume_ai_decks(game_dir, events, opponent))

    def resume(self, game_id: str, opponent: str | None = None, engine_pin: str | None = None) -> Game:
        """`prepare_resume` then `start_resumed`, in one call (on the loop: the
        route runs the first in a thread, `resume_off_loop`)."""
        return self.start_resumed(self.prepare_resume(game_id, opponent, engine_pin))

    async def resume_off_loop(self, game_id: str, opponent: str | None = None, engine_pin: str | None = None) -> Game:
        """`resume`, with the record's whole-file reads (its summary, the
        stream and its board fold, the engine log's span) in a thread
        holding the encode slot (`read_gate`, #132), and the start on the
        loop. A second resume of the same game while one prepares waits for
        it, then raises `ValueError` (the caller's 409: rejoin it) when it
        started the game."""
        from fullpod_server.read_gate import encode_slot

        while (pending := self._resuming.get(game_id)) is not None:
            await asyncio.shield(pending)
        if game_id in self.games:
            raise ValueError("this game is already running — rejoin it")
        done = self._resuming[game_id] = asyncio.get_running_loop().create_future()
        try:
            async with encode_slot():
                prepared = await asyncio.to_thread(self.prepare_resume, game_id, opponent, engine_pin)
            return self.start_resumed(prepared)
        finally:
            self._resuming.pop(game_id, None)
            done.set_result(None)

    def resuming(self, game_id: str) -> bool:
        """Is a resume of this game being prepared (`resume_off_loop`)?"""
        return game_id in self._resuming

    def prepare_resume(self, game_id: str, opponent: str | None = None, engine_pin: str | None = None):
        """Bring a paused game back (docs/save-resume.md): same id, same event
        stream, a fresh engine game from the recorded seed and decklists, the
        recorded decisions replayed by the engine's feeder — or, when the
        engine kept a saved board (a game with an XMage-AI seat), that board
        loaded as it was. `opponent="llm"` hands each XMage-AI seat to an
        LLM pilot at a saved-board resume (the swap is remembered on
        `game.resumed`, so a later resume keeps it). `engine_pin` is the
        box's: when it is not the pin the game was saved on, the board is
        skipped and removed (it names the old build's classes) and the record
        is replayed instead, checking itself as it goes (#21). The caller has
        checked `history.resume_state` says resumable."""
        from fullpod_server.history import SNAPSHOT_FILE, pin_moved, summarize_game

        # The route's visibility check has already fetched it if it was only
        # in the bucket (a parked game is never evicted, #73 uploads them).
        game_dir = self.game_dir(game_id)
        summary = summarize_game(game_dir)
        assert summary is not None, "no such game"
        stream = EventStream.load(game_dir / "events.jsonl")
        events = stream.snapshot()
        created = next((e.data for e in events if e.type == "game.created"), {})
        joined = {e.seat: e.data for e in events if e.type == "seat.joined"}
        # The record to replay is the engine log of the last session; it is
        # rotated aside so the new session writes a fresh (complete) one.
        n = 1 + len(list(game_dir.glob("server_game_events.*.jsonl")))
        record = game_dir / f"server_game_events.{n}.jsonl"
        (game_dir / "server_game_events.jsonl").rename(record)
        for stale in game_dir.glob("*-state.jsonl"):
            if not stale.is_symlink():
                stale.rename(stale.with_name(f"{stale.stem}.{n}.jsonl"))
        hold_seq, total = _record_span(record)
        snapshot = game_dir / SNAPSHOT_FILE
        pin_from = summary["engine_pin"] if pin_moved(summary, engine_pin) else None
        if pin_from is not None:
            # Gone, not kept: the next session writes its own board on the new
            # pin, and one left behind would be loaded by the resume after it.
            snapshot.unlink(missing_ok=True)
        from_snapshot = snapshot.exists()
        if from_snapshot:
            hold_seq, total = 0, 0  # nothing to replay: the board comes back whole
        if opponent is not None and not (from_snapshot and summary.get("cpu_seats")):
            raise ValueError("only a game with an XMage-AI seat resumed from its saved board can change opponent")
        human_deck = _dck_for(game_dir, (joined.get("You") or {}).get("deck"))
        ai_decks = resume_ai_decks(game_dir, events, opponent)
        # A record from before owners were stamped has neither an owner nor
        # seat people: it was the box owner's (the only player then), so it
        # comes back as theirs with them in the host's seat. A game with no
        # owner would seat anyone who asked (`routes.games.my_seat`, #123).
        owner = created.get("owner") or OWNER_ID
        seat_people = created.get("seat_people") or {}
        seat_labels = created.get("seat_labels") or {}
        host_person = seat_people.get("You") or owner
        # Every human seat comes back (docs/save-resume.md phase 5): the
        # guests' decklists are in the game dir (guest<N>.dck, written at
        # creation), their names and people in game.created. Seat order is
        # what it was, so the engine's name-order mapping lands each record
        # on the same seat.
        guests = []
        for seat in created.get("human_seats") or ["You"]:
            if seat == "You":
                continue
            dck = game_dir / f"guest{seat[1:]}.dck"
            assert dck.exists(), f"guest deck for seat {seat} is missing ({dck.name})"
            guests.append(
                {
                    "person": seat_people.get(seat),
                    "name": seat_labels.get(seat) or seat,
                    "dck": dck.read_text(),
                    "deck_name": (joined.get(seat) or {}).get("deck"),
                }
            )
        return SimpleNamespace(
            game_id=game_id,
            game_dir=game_dir,
            summary=summary,
            stream=stream,
            events=events,
            created=created,
            joined=joined,
            record=record,
            hold_seq=hold_seq,
            total=total,
            snapshot=snapshot,
            pin_from=pin_from,
            from_snapshot=from_snapshot,
            human_deck_dck=human_deck.read_text() if human_deck else None,
            ai_decks=ai_decks,
            owner=owner,
            host_person=host_person,
            guests=guests,
            opponent=opponent,
        )

    def start_resumed(self, p) -> Game:
        """The loop's half of a resume: the game, its driver and its task,
        from what `prepare_resume` read."""
        game_id, stream, events, created, joined = p.game_id, p.stream, p.events, p.created, p.joined
        game_dir, summary, record, hold_seq, total = p.game_dir, p.summary, p.record, p.hold_seq, p.total
        snapshot, pin_from, from_snapshot, ai_decks = p.snapshot, p.pin_from, p.from_snapshot, p.ai_decks
        owner, host_person, guests = p.owner, p.host_person, p.guests
        router = DecisionRouter(stream=stream)
        game = Game(game_id=game_id, stream=stream, router=router, owner=owner)
        game.visibility = record_visibility(events)
        game.rules = record_rules(events)
        game.seat_people_map = {"You": host_person, **{f"P{i}": g["person"] for i, g in enumerate(guests, start=2)}}
        game.human_seats = list(game.seat_people_map)
        game.abandon_after = self.abandon_after if guests else self.abandon_after_solo
        game.on_abandoned = lambda: self._abandon(game_id)
        resume_kw: dict = dict(resume_seed=summary.get("seed"), resume_total=total)
        if pin_from is not None:
            resume_kw["resume_pin_from"] = pin_from
        if from_snapshot:
            resume_kw["snapshot_from"] = snapshot
        else:
            resume_kw.update(resume_from=record, resume_hold_seq=hold_seq)
        if self.driver_factory is not None:
            driver = self.driver_factory(
                stream,
                router,
                owner=owner,
                game_dir=game_dir,
                host_person=host_person,
                guests=guests,
                ai_decks=ai_decks,
                rules=dict(game.rules),
                **resume_kw,
            )  # type: ignore[operator]
        else:
            cls, engine_kw = self._driver_class()
            driver = cls(
                stream,
                router,
                game_dir,
                human_deck_dck=p.human_deck_dck,
                human_deck_name=(joined.get("You") or {}).get("deck"),
                card_index=self.cards,
                ai_decks=ai_decks,
                player_name=(created.get("seat_labels") or {}).get("You"),
                owner=owner,
                host_person=host_person,
                guests=guests,
                # The table's rules as they stood at the pause: the CPU speed
                # goes back to the engine (the seat spec wins over the saved
                # board's own cap), and a replayed record is replayed under
                # the mulligan and first-player rules it was played with.
                rules=dict(game.rules),
                **engine_kw,
                **resume_kw,
            )
        game.driver = driver
        game.resume_total = total
        game.from_snapshot = from_snapshot
        game.task = asyncio.create_task(_run_driver(driver, stream), name=f"game-{game_id}")
        game.task.add_done_callback(lambda t: self._stopped(game_id, t, report=False))
        self.games[game_id] = game
        self._watch(game_id, stream)
        if self.index is not None:
            try:
                self.index.mark_running(game_id)
            except Exception:
                logger.exception("games index: couldn't write %s", game_id)
        log_event(
            logger,
            "game.resume",
            game_id=game_id,
            owner=owner,
            humans=len(game.human_seats),
            replaying=total,
            hold_seq=hold_seq,
            from_snapshot=from_snapshot,
            opponent=p.opponent,
            engine_pin_from=pin_from,
        )
        return game

    def get(self, game_id: str) -> Game | None:
        return self.games.get(game_id)

    async def _abandon(self, game_id: str) -> None:
        """Everyone has been gone for the abandon window: park the game if it
        can be resumed (parked, it costs nothing). A table nobody came back
        to is ended otherwise (its seats are being auto-passed; the pilots
        would play on to an empty room). A solo game that can't be parked —
        one against XMage's CPU before the engine saved its first board
        (docs/save-resume.md "Snapshots") — stays live instead: it waits on
        its one person without a clock, and History offers Rejoin (owner
        decision, 2026-09-17)."""
        game = self.games.get(game_id)
        if game is not None and game.solo and not self._resume_state(game_id)["resumable"]:
            logger.info("game %s: nobody came back and it can't be parked; it waits", game_id)
            return
        await self.pause(
            game_id, reason="Paused — nobody came back", abort_reason="Abandoned — everyone left the table"
        )

    def pin_bound(self) -> int:
        """Running games an engine pin move would end: parked now, they could
        not resume on another pin (`history.survives_pin_move`, #21). What
        decides it (the seed, the seats, how earlier sessions began) is set
        when a session starts, so each session's record is read once, not
        on every `/api/status` poll."""
        from fullpod_server.history import summarize_game, survives_pin_move

        n = 0
        for game_id, game in self.games.items():
            if game.task is not None and game.task.done():
                continue
            known = self._pin_bound.get(game_id)
            if known is None or known[0] is not game:
                summary = summarize_game(self.data_dir / game_id)
                if summary is None:
                    n += 1  # no game.created yet: nothing says it would survive
                    continue
                known = (game, not survives_pin_move(summary))
                self._pin_bound[game_id] = known
            n += known[1]
        for gone in set(self._pin_bound) - set(self.games):
            del self._pin_bound[gone]
        return n

    def _survives_pin_move(self, game_id: str) -> bool:
        from fullpod_server.history import summarize_game, survives_pin_move

        return survives_pin_move(summarize_game(self.data_dir / game_id) or {})

    def _resume_state(self, game_id: str) -> dict:
        """Could this running game be parked and picked up later (history.resume_state)?"""
        from fullpod_server.history import resume_state, summarize_game
        from fullpod_server.seat_engine import engine_pin

        summary = summarize_game(self.data_dir / game_id) or {}
        return resume_state({**summary, "finished": False}, False, engine_pin())

    async def abort(self, game_id: str, reason: str = "Aborted by player") -> bool:
        """Stop a game: cancel its driver (which kills the per-game engine
        processes) and close its stream with a game.finished event."""
        game = self.games.pop(game_id, None)
        if game is None:
            return False
        was_running = game.running
        await game.shutdown()
        if was_running:
            await game.stream.append("game.finished", {"result": reason, "aborted": True})
        from fullpod_server.history import SNAPSHOT_FILE

        (self.data_dir / game_id / SNAPSHOT_FILE).unlink(missing_ok=True)  # a left game has no board to come back to
        await self.reindex(game_id)
        self._game_over(game_id, "aborted")
        return True

    async def pause(self, game_id: str, reason: str = "Paused by player", abort_reason: str | None = None) -> dict:
        """Park a running game (docs/save-resume.md): stop its processes and
        keep its record, with no game.finished, so it is paused and — when its
        provenance allows — resumable. A game that could never be resumed is
        aborted instead (ended), because "paused forever" would be a lie.
        Returns {"parked": bool, "why": text}."""
        game = self.games.get(game_id)
        if game is None:
            return {"parked": False, "why": "unknown game"}
        state = self._resume_state(game_id)
        if not state["resumable"]:
            await self.abort(game_id, reason=abort_reason or f"Left — {state['why']}")
            return {"parked": False, "why": state["why"]}
        self.games.pop(game_id, None)
        was_running = game.running
        # What the board on disk is, asked before the driver's cleanup sends
        # `end_game` (which drops the engine's game and its status with it).
        saved = await self._saved_board(game) if was_running else None
        await game.shutdown()
        if was_running:
            await game.stream.append("game.parked", {"reason": reason, **({"saved": saved} if saved else {})})
        else:
            await self.reindex(game_id)  # it stopped on its own before this: no event says so
        return {"parked": True, "why": state["why"]}

    async def _saved_board(self, game: Game) -> dict | None:
        """`saved` for `game.parked` (docs/save-resume.md "Snapshots"): the
        engine's word on the board a resume will load — `{seq, turn, bytes,
        answers_since}` (`XMageGame.saved_board`) — or, for a game resumed
        from a board that has written none since, what the park before said
        about that same file. None when there is no file: the resume replays."""
        from fullpod_server.history import SNAPSHOT_FILE

        # Asked before the file is looked for: the engine's read stops its
        # writes (#50), so a first board that lands while it waits is seen.
        ask = getattr(game.driver, "saved_board", None)
        saved = None
        if ask is not None:
            with contextlib.suppress(Exception):
                saved = await asyncio.wait_for(ask(), 30)
        if not (self.data_dir / game.game_id / SNAPSHOT_FILE).exists():
            return None
        if saved is None and game.from_snapshot:
            before = [e.data.get("saved") for e in game.stream.snapshot() if e.type == "game.parked"]
            if before and isinstance(before[-1], dict):
                saved = {k: v for k, v in before[-1].items() if k != "answers_since"}
        return saved

    async def shutdown_all(self, timeout: float = 20.0) -> None:
        """The process is going away — a promotion replaces the machine
        (docs/deploy-fly.md), or a dev restart. Park what can be picked up
        again instead of ending it (`park_all`). Bounded: a wedged driver
        must not hold the process past the host's kill grace (Fly's
        kill_timeout is 60 s). Each game is uploaded as soon as it is parked,
        inside the same bound (`store`): the copy the next machine resumes
        from when this one's disk goes with it. An upload the bound cuts
        short leaves the game parked here, its row's gen newer than its
        `stored_gen`, and the ops loop uploads it after the boot."""
        self._closing = True
        await self.park_all(
            parked=SHUTDOWN_PARKED,
            parked_pin_bound=SHUTDOWN_PARKED_PIN_BOUND,
            ended=SHUTDOWN_ENDED,
            reason=SHUTDOWN_REASON,
            abort_reason="Server restarted — this game couldn't be parked",
            store=True,
            timeout=timeout,
        )

    async def engine_crashed(self, timeout: float = 20.0) -> int:
        """The engine JVM exited under its games (an OutOfMemoryError exits it
        on purpose, `seat_engine.py`), and the watchdog is about to start a
        new one. Every game's players lived in the dead JVM, but the game is
        not over: park each one (`park_all`), so its saved board or its record
        resumes it on the new engine. A game whose driver already failed on
        the dead socket gets the same line, since that is why it stopped.
        Returns how many games it parked or ended."""
        return await self.park_all(
            parked=ENGINE_CRASH_PARKED,
            ended=ENGINE_CRASH_ENDED,
            reason=ENGINE_CRASH_REASON,
            abort_reason="The game engine crashed — this game couldn't be parked",
            crashed_too=True,
            timeout=timeout,
        )

    async def park_all(
        self,
        *,
        parked: str,
        ended: str,
        reason: str,
        abort_reason: str,
        crashed_too: bool = False,
        parked_pin_bound: str | None = None,
        store: bool = False,
        timeout: float = 20.0,
    ) -> int:
        """Park every game in the registry: each live one hears why on its
        stream first (`parked`, or `ended` and why not when its provenance
        could never be resumed; `parked_pin_bound` instead of `parked` for
        one only the same engine pin can resume — this process can't know
        whether the next one moves it, #21), then `pause` parks it (no game.finished, so
        the board resumes itself and History offers Resume) or ends it with
        `abort_reason`. One that is already over is left exactly as it ended;
        with `crashed_too`, one whose driver crashed (no game.finished) is
        told `parked` when it can be resumed, and ended like the others when
        it can't. Games are parked together, not
        one after another, so a table's worth of them fits in `timeout`.
        With `store`, each game is uploaded right after it stops
        (`store_now`), inside the same `timeout`: a game parked early is
        uploading while a slow one is still parking.
        Returns how many games it parked or ended (not the ones already over)."""
        n = 0
        stored: set[str] = set()

        async def _park(game_id: str) -> None:
            await _stop(game_id)
            if store and game_id not in self.games:
                await self.store_now(game_id)
                stored.add(game_id)

        async def _stop(game_id: str) -> None:
            nonlocal n
            game = self.games.get(game_id)
            if game is None:
                return
            if not game.running:
                # A game that already finished or crashed is still in the
                # registry (only abort/pause drop one) and has nothing to
                # park: a finished record is closed, so a line about picking
                # it up again would be a lie appended after its game.finished.
                # Let go of its watchers and leave that stream alone.
                crashed = crashed_too and _driver_crashed(game)
                await game.shutdown()
                self.games.pop(game_id, None)
                await self.reindex(game_id)
                if crashed:
                    n += 1
                    # Stopped by what `parked` is about, with no game.finished:
                    # say so, and end the one that could never be resumed
                    # rather than leave it paused forever.
                    state = self._resume_state(game_id)
                    if state["resumable"]:
                        await game.stream.append("engine.message", {"text": parked})
                    else:
                        await game.stream.append("engine.message", {"text": f"{ended} {state['why']}"})
                        await game.stream.append(
                            "game.finished", {"result": f"{abort_reason}: {state['why']}", "aborted": True}
                        )
                        self._game_over(game_id, "aborted")
                return
            n += 1
            state = self._resume_state(game_id)
            # The line goes on the stream before the game stops, so it is in
            # the record every board reads when it reconnects — a promotion
            # closes the sockets long before any of this reaches a browser.
            text = parked if state["resumable"] else f"{ended} {state['why']}"
            if state["resumable"] and parked_pin_bound is not None and not self._survives_pin_move(game_id):
                text = parked_pin_bound
            await game.stream.append("engine.message", {"text": text})
            await self.pause(game_id, reason=reason, abort_reason=f"{abort_reason}: {state['why']}")

        async def _all() -> None:
            await asyncio.gather(*(_park(game_id) for game_id in list(self.games)))

        games = list(self.games)
        try:
            await asyncio.wait_for(_all(), timeout)
        except TimeoutError:
            logger.warning("park_all: %d game(s) still open after %.0fs; leaving them", len(self.games), timeout)
            if store:
                late = sorted(g for g in games if g not in self.games and g not in stored)
                if late:
                    # Parked here; the ops loop's pass after the boot uploads them.
                    log_event(logger, "games.park_upload_late", logging.WARNING, games=late, timeout_s=timeout)
        return n


def _record_span(record: Path) -> tuple[int, int]:
    """(last answered decision seq, answered decision count) of a recorded
    engine log. A question the game ended on is in the record with an
    "open" response; the feeder skips it and the live game asks it again,
    so it must not be held."""
    hold, total = 0, 0
    with open(record, encoding="utf-8") as fh:
        for line in fh:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "decision" and (ev.get("response") or {}).get("type") != "open":
                total += 1
                hold = max(hold, int(ev.get("seq") or 0))
    return hold, total


def _dck_for(game_dir: Path, deck_name: str | None, prefix: str = "") -> Path | None:
    """The .dck the engine loaded for a seat (written by the driver as
    <prefix><name with spaces as dashes>.dck; the human's may be human.dck)."""
    if deck_name:
        safe = deck_name.replace(" ", "-").replace("'", "").replace("/", "-")
        p = game_dir / f"{prefix}{safe}.dck"
        if p.exists():
            return p
    if not prefix and (game_dir / "human.dck").exists():
        return game_dir / "human.dck"
    matches = sorted(game_dir.glob(f"{prefix}*.dck")) if prefix else []
    return matches[0] if matches else None


def _driver_crashed(game: Game) -> bool:
    """The game's driver stopped on an exception (a dead engine socket, a
    dead game thread) — not cancelled, not finished normally."""
    task = game.task
    return task is not None and task.done() and not task.cancelled() and task.exception() is not None


async def _run_driver(driver, stream: EventStream) -> None:
    try:
        await driver.run()
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # surface crashes into the stream, then re-raise
        log_event(logger, "game.crashed", logging.ERROR, game_id=stream.game_id, error=f"{type(exc).__name__}: {exc}")
        logger.exception("game driver crashed (game %s)", stream.game_id)
        if isinstance(exc, EngineGameDied):
            # Not a result: the game stops where it was, paused (no
            # game.finished), with the engine's own reason.
            await stream.append("error", {"message": engine_died_message(exc), "engine_died": True})
        else:
            # A fixed line: the stream is public for a public game, and an
            # exception's text is not (#128 — `NotEnoughCredit` states the
            # owner's shortfall). The detail is in the log above.
            await stream.append("error", {"message": DRIVER_CRASHED})
        raise


# What the stream says when the driver stops on anything but the engine's
# own death (`_run_driver`).
DRIVER_CRASHED = "The game stopped on an error. Nobody won; the details are in the server log."


def engine_died_message(exc: BaseException) -> str:
    """What the board says when the engine's game thread died under a live
    game (report fa5cec13dd, where it read "Winner: Game is a draw")."""
    return (
        f"The game engine crashed ({exc}). Nobody won — the game is paused where it stopped; Resume it from the lobby."
    )
