"""The XMage driver on the seat engine (docs/rearch.md §9): the same game
record, streams and decision routing as `XMageGame`, with the engine seam
being one socket to the SeatHost JVM instead of an observer, a bridge per
seat and MCP. What differs is only how a game starts (`create_game`) and how
a seat is driven (`next_decision` / `choose_action`)."""

from __future__ import annotations

import asyncio
import contextlib
import random
from dataclasses import dataclass, field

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
from fullpod_server.features import anthropic_api_key
from fullpod_server.pilot import PILOT_RULES, LLMPilot
from fullpod_server.seat_engine import seat_pin, seat_version
from fullpod_server.xmage_game import HUMAN_SEAT, HumanSeat, XMageGame, _Warm

# How long one next_decision may wait on the host before it comes back empty
# (the loop just asks again); the client gives the socket a little longer.
DECISION_WAIT_MS = 60_000


@dataclass
class SeatGame(XMageGame):
    engine: object | None = None  # SeatEngine
    client: object | None = None  # SeatClient, opened per game
    _pilots: list[asyncio.Task] = field(default_factory=list)

    def _pilot_rules(self) -> str:
        return PILOT_RULES

    def _engine_info(self) -> dict:
        return {"xmage": seat_version(), "pin": seat_pin(), "kind": "seat"}

    async def _run(self, env: dict, rng: random.Random) -> None:
        started = asyncio.get_running_loop().time()
        # No warm processes here; `_assemble_seats` pairs each guest with a
        # (possibly absent) warm bridge, so give it one None per guest.
        plan = await self._assemble_seats(rng, _Warm(guest_bridges=[None] * len(self.guests)))
        # `_assemble_seats` leaves the seed unset without a warm observer; here
        # the seed rides on create_game, so every game is seeded. A resume
        # replays the record under its own seed (docs/save-resume.md).
        self.seed = self.resume_seed if self.resume_from is not None else rng.getrandbits(62)
        await self._announce_seats(plan)
        await self._prepare_gameplans(plan.llm_seats, env)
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
        await self._play(started, [])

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
