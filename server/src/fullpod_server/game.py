"""Game lifecycle: a Game owns its event stream, decision router, and driver task.

Drivers produce the game. Two kinds:
  - ScriptedDemoGame: no engine; walks a small script of events and human
    decisions. Exists so the client and websocket layer can be developed and
    end-to-end tested in milliseconds.
  - XMage-backed driver (xmage_game.py): the real thing.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from fullpod_server.decisions import DecisionOption, DecisionRouter
from fullpod_server.events import EventStream

logger = logging.getLogger(__name__)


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
        """Last socket for a seat closed. At a table (2+ humans): after `grace`
        seconds answer that seat's decisions with the safe default until it
        reconnects, so a dropped phone doesn't freeze the others. Solo games
        just pause (the AI only moves when you answer) and are freed after
        `abandon_after` if nobody comes back."""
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
            await self.stream.append("engine.message", {"text": f"{label} lost connection — passing for them until they're back"})
        try:
            while self.task is not None and not self.task.done():
                if not self.solo:
                    for rid in self.router.pending_for(seat):
                        choice = self.router.safe_default(rid)
                        if choice is not None:
                            self.router.answer(rid, choice, seat=seat)
                if self.everyone_gone() and asyncio.get_running_loop().time() - gone_since > self.abandon_after and self.on_abandoned is not None:
                    logger.info("game %s abandoned by every human seat; aborting", self.game_id)
                    asyncio.create_task(self.on_abandoned())  # type: ignore[operator]
                    return
                await asyncio.sleep(1.0)
        finally:
            self.absent.pop(seat, None)

    def set_full_control(self, on: bool, seat: str | None = None) -> bool:
        """Live stops toggle (per seat at a table); drivers without the setting (demo) ignore it."""
        if self.driver is None or not hasattr(self.driver, "full_control"):
            return False
        if seat and hasattr(self.driver, "full_control_by_seat"):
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
            try:
                await self.task
            except asyncio.CancelledError:
                pass


@dataclass
class GameRegistry:
    data_dir: Path
    xmage_server: object | None = None  # XMageServer, injected at app startup
    cards: object | None = None  # CardIndex, for AI gameplan generation
    games: dict[str, Game] = field(default_factory=dict)
    # Seconds every human seat may be disconnected before the game is aborted
    # (after the per-seat auto-pass grace), so a closed tab can't leave pilots
    # spending money on an empty table.
    abandon_after: float = float(__import__("os").environ.get("FULLPOD_ABANDON_S", "600"))
    # Solo games only pause while you're away; they're freed after this long.
    abandon_after_solo: float = float(__import__("os").environ.get("FULLPOD_ABANDON_SOLO_S", "3600"))

    def create(
        self,
        mode: str = "demo",
        human_deck_dck: str | None = None,
        human_deck_name: str | None = None,
        ai_decks: list[dict | None] | None = None,
        player_name: str | None = None,
        owner: str | None = None,
        host_person: str | None = None,
        guests: list[dict] | None = None,
    ) -> Game:
        game_id = uuid.uuid4().hex[:12]
        game_dir = self.data_dir / game_id
        game_dir.mkdir(parents=True, exist_ok=True)
        stream = EventStream(jsonl_path=game_dir / "events.jsonl")
        router = DecisionRouter(stream=stream)
        game = Game(game_id=game_id, stream=stream, router=router, owner=owner)
        game.seat_people_map = {"You": host_person, **{f"P{i}": g.get("person") for i, g in enumerate(guests or [], start=2)}}
        game.human_seats = list(game.seat_people_map)
        game.abandon_after = self.abandon_after if len(game.human_seats) > 1 else self.abandon_after_solo
        game.on_abandoned = lambda: self.abort(game_id, reason="Abandoned — everyone left the table")

        if mode == "demo":
            driver = ScriptedDemoGame(stream, router, owner=owner)
        elif mode == "xmage":
            from fullpod_server.xmage_game import XMageGame

            assert self.xmage_server is not None, "shared XMage server not started"
            assert self.xmage_server.running, "shared XMage server is not running"  # type: ignore[attr-defined]
            driver = XMageGame(
                stream, router, game_dir,
                server_host=self.xmage_server.host,  # type: ignore[attr-defined]
                server_port=self.xmage_server.port,  # type: ignore[attr-defined]
                human_deck_dck=human_deck_dck,
                human_deck_name=human_deck_name,
                card_index=self.cards,
                ai_decks=list(ai_decks) if ai_decks is not None else [None],
                player_name=player_name,
                owner=owner,
                host_person=host_person,
                guests=list(guests or []),
                pool=getattr(self.xmage_server, "pool", None),
            )
        else:
            raise ValueError(f"unknown game mode: {mode!r}")

        game.driver = driver
        game.task = asyncio.create_task(_run_driver(driver, stream), name=f"game-{game_id}")
        self.games[game_id] = game
        return game

    def get(self, game_id: str) -> Game | None:
        return self.games.get(game_id)

    async def abort(self, game_id: str, reason: str = "Aborted by player") -> bool:
        """Stop a game: cancel its driver (which kills the per-game engine
        processes) and close its stream with a game.finished event."""
        game = self.games.pop(game_id, None)
        if game is None:
            return False
        was_running = game.task is not None and not game.task.done()
        await game.shutdown()
        if was_running:
            await game.stream.append("game.finished", {"result": reason, "aborted": True})
        return True

    async def shutdown_all(self, timeout: float = 20.0) -> None:
        """Bounded: a wedged driver must not hold the process past the host's kill grace."""
        async def _all() -> None:
            for game_id in list(self.games):
                await self.abort(game_id, reason="Server shut down (dev restart) — start a new game")

        try:
            await asyncio.wait_for(_all(), timeout)
        except TimeoutError:
            logger.warning("shutdown_all: %d game(s) still open after %.0fs; leaving them", len(self.games), timeout)


async def _run_driver(driver, stream: EventStream) -> None:
    try:
        await driver.run()
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # surface crashes into the stream, then re-raise
        logger.exception("game driver crashed")
        await stream.append("error", {"message": f"{type(exc).__name__}: {exc}"})
        raise


@dataclass
class ScriptedDemoGame:
    """Tiny fake game exercising every event type the client renders."""

    stream: EventStream
    router: DecisionRouter
    owner: str | None = None

    async def run(self) -> None:
        # Same human seat label as the XMage driver so the client (which only
        # surfaces decisions addressed to "You") can play the demo.
        you = "You"
        await self.stream.append("game.created", {"players": [you, "Haiku Rival"], "mode": "demo", "owner": self.owner})
        await self.stream.append("seat.joined", {"deck": "Your Deck"}, seat=you)
        await self.stream.append("seat.joined", {"deck": "Evasive Maneuvers"}, seat="Haiku Rival")
        await self.stream.append("engine.message", {"text": f"Turn 1 — {you}"})

        keep = await self.router.ask(
            you,
            "Keep this hand? (Island, Island, Plains, Azorius Charm, Wall of Denial, Sun Titan, Mulldrifter)",
            [DecisionOption("yes", "Keep"), DecisionOption("no", "Mulligan")],
        )
        await self.stream.append("engine.message", {"text": f"You chose to {'keep' if keep == 'yes' else 'mulligan'}."})
        # A small board so the visual table renders without the engine.
        hand = ["Island", "Island", "Plains", "Azorius Charm", "Wall of Denial", "Sun Titan", "Mulldrifter"]
        await self.stream.append(
            "board.state",
            {
                "board": [
                    {
                        "name": "Haiku Rival",
                        "life": 40,
                        "hand_size": 7,
                        "library_size": 92,
                        "battlefield": [{"name": "Sol Ring", "tapped": True}],
                    },
                    {
                        "name": you,
                        "life": 40,
                        "is_you": True,
                        "is_active": True,
                        "library_size": 92,
                        "hand": [{"name": n} for n in hand],
                        "battlefield": [{"name": "Mulldrifter", "power": "2", "toughness": "2"}],
                    },
                ],
                "game_seq": 1,
            },
        )

        await self.stream.append("ai.thinking", {}, seat="Haiku Rival")
        await asyncio.sleep(0.05)
        await self.stream.append(
            "decision.taken",
            {"request_id": "demo-ai-1", "choice": "yes", "label": "Keep", "rationale": "Three lands and a curve — easy keep."},
            seat="Haiku Rival",
        )

        play = await self.router.ask(
            you,
            "Precombat main. What do you play?",
            [
                DecisionOption("p1", "Play Island"),
                DecisionOption("p2", "Cast Azorius Charm", "Instant — {W}{U}"),
                DecisionOption("no", "Pass priority"),
            ],
        )
        await self.stream.append("engine.message", {"text": f"Resolved your choice ({play})."})
        await self.stream.append("game.finished", {"result": "Demo complete — the pipes work."})
