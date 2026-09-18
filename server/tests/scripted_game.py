"""A scripted stand-in for the XMage driver: no engine, walks a small script
of events and human decisions so the websocket/lifecycle layer can be tested
end to end in milliseconds. Tests inject it through `create_app(engine=False,
driver_factory=scripted_driver)`."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from fullpod_server.decisions import DecisionOption, DecisionRouter
from fullpod_server.events import EventStream


def scripted_driver(stream: EventStream, router: DecisionRouter, **kw):
    game = ScriptedDemoGame(stream, router, owner=kw.get("owner"), visibility=kw.get("visibility") or "public")
    game.kw = kw  # what the registry passed (tests read resume_* here)
    return game


@dataclass
class ScriptedDemoGame:
    """Tiny fake game exercising every event type the client renders."""

    stream: EventStream
    router: DecisionRouter
    owner: str | None = None
    visibility: str = "public"

    async def run(self) -> None:
        # Same human seat label as the XMage driver so the client (which only
        # surfaces decisions addressed to "You") can play the demo.
        you = "You"
        await self.stream.append(
            "game.created",
            {"players": [you, "Haiku Rival"], "mode": "demo", "owner": self.owner, "visibility": self.visibility},
        )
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
            seat=you,  # the XMage driver stamps every board with its seat (docs/multiplayer-pods.md)
        )

        await self.stream.append("ai.thinking", {}, seat="Haiku Rival")
        await asyncio.sleep(0.05)
        await self.stream.append(
            "decision.taken",
            {
                "request_id": "demo-ai-1",
                "choice": "yes",
                "label": "Keep",
                "rationale": "Three lands and a curve — easy keep.",
            },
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
