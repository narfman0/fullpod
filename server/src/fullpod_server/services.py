"""The app's shared state, built once by `create_app` and handed to every
route through `deps.services` — instead of forty routes closing over the
locals of one 1500-line function. Routers import nothing from `app.py`;
anything a test wants to patch (data dir, grace periods, the engine pin) is
read by `create_app` at construction and lives here as a value."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import HTTPException

from fullpod_server.auth import AccessTokens, Identity, MagicLinks, UserStore
from fullpod_server.card_data import CardIndex
from fullpod_server.changelog import ChangelogStore
from fullpod_server.deck_gen import AIDeckStore
from fullpod_server.decks import DeckStore
from fullpod_server.features import features
from fullpod_server.flags import FlagStore
from fullpod_server.game import GameRegistry
from fullpod_server.golden_decks import GoldenDeckStore
from fullpod_server.health import health as health_view
from fullpod_server.keepalive import Keepalive
from fullpod_server.precons import PreconStore
from fullpod_server.prom import counters
from fullpod_server.reports import ReportStore
from fullpod_server.social import FollowStore
from fullpod_server.tables import TableStore
from fullpod_server.token_art import TokenArtIndex
from fullpod_server.usage import ledger


def version_stamp(raw: str) -> dict:
    """Split the image's build stamp into what `/api/status.version` reports.

    `deploy.sh` stamps `GIT_SHA=<commit>`, with `-dirty` appended when the
    build context was an unclean tree (docs/deploy-fly.md §8). The suffix is
    lifted off into `dirty` here so `sha` stays a commit: the Health heading
    can shorten it without hiding the warning, and a consumer that asks git
    about it (`client.py reports`, whose `deployed` walks ancestry) gets a
    ref git knows. No stamp at all — a checkout, `make server` — is "dev".
    """
    stamp = (raw or "").strip() or "dev"
    dirty = stamp.endswith("-dirty")
    return {"sha": stamp[: -len("-dirty")] if dirty else stamp, "dirty": dirty}


# What a person past `user_generations_per_hour` is told, by kind: the
# sentence is the whole answer the deckbuilder or the sheet shows.
GENERATION_REFUSED = {
    "gameplan": "That's a lot of generated gameplans in an hour — try again in a little while, or write this one yourself",
    "strengthen": "That's a lot of strengthen passes in an hour — try again in a little while",
    "review": "That's a lot of game reviews in an hour — try again in a little while",
}


@dataclass
class Services:
    registry: GameRegistry
    cards: CardIndex
    decks: DeckStore
    ai_decks: AIDeckStore
    golden: GoldenDeckStore
    precons: PreconStore
    changelog: ChangelogStore
    token_art: TokenArtIndex
    users: UserStore
    links: MagicLinks
    tokens: AccessTokens
    tables: TableStore
    follows: FollowStore
    flags: FlagStore
    # Problem reports and their captures (docs/app-health.md).
    reports: ReportStore
    # `engine=False` is the test/CI app: no JVM, a scripted driver.
    engine: bool = True
    engine_pin: Callable[[], str] = field(default=lambda: "unknown")
    # Deploy provenance (docs/deploy-fly.md §8): the commit and the seeded data.
    git_sha: str = "dev"
    data_provenance: dict = field(default_factory=dict)
    # Reports (docs/app-health.md): retention and the optional webhook.
    report_keep_days: int = 90
    report_webhook: str = ""
    # A dropped seat's decisions are auto-passed after this until it reconnects.
    disconnect_grace_s: float = 90.0
    # A connected seat's unanswered decision is idle after this; the client
    # shows the marker and the host's Skip (sent in the socket's hello).
    idle_seat_s: float = 300.0
    # Games the box runs at once: every game shares the one JVM's heap, so
    # one too many ends them all (docs/game-runtime.md "A full box"). 0 = no cap.
    max_games: int = 0
    # One person's share: games they host at once, and games they start an
    # hour, so one account or one script can't take the box
    # (docs/soft-launch-auth.md "Games per person"). 0 = no limit; the owner
    # is exempt from these two, never from `max_games`.
    user_max_games: int = 0
    user_games_per_hour: int = 0
    # The model calls a person asks for themselves — a deck's gameplan, a
    # strengthen pass, a game review — an hour, each kind counted on its own
    # (docs/credits.md "How often"). Credit bounds what they cost; this bounds
    # how often. 0 = no limit; the owner is exempt.
    user_generations_per_hour: int = 0
    # Holds the box up while a game runs (`keepalive.py`); off without a URL.
    keepalive: Keepalive = field(default_factory=lambda: Keepalive(url=""))

    @property
    def data_dir(self) -> Path:
        return self.registry.data_dir

    def game_dir(self, game_id: str) -> Path:
        """A game's directory for a reader, fetched from the bucket when it is
        not on this machine (`GameArchive.game_dir`). Blocks on a fetch: an
        async route calls it through `asyncio.to_thread`."""
        return self.registry.game_dir(game_id)

    def ai_deck(self, deck_id: str) -> dict | None:
        """One opponent deck from the registries by id: the golden decks in
        the repo first (by slug), then the decks generated before generation
        left the product. Every route that reads a deck id goes through here,
        so a golden deck is playable, clonable and readable exactly where a
        generated one is (docs/golden-decks.md)."""
        return self.golden.get(deck_id, self.cards.get) or self.ai_decks.get(deck_id, self.cards.get)

    def maintenance(self) -> bool:
        return self.flags.enabled("maintenance")

    def engine_state(self) -> str:
        server = self.registry.xmage_server
        if not self.engine:
            return "off"
        if server is not None and getattr(server, "starting", False):
            return "warming"  # the lifespan is booting it in the background
        if server is None or not getattr(server, "running", False):
            return "down"
        return "ready"

    def games_running(self) -> int:
        return sum(1 for g in self.registry.games.values() if g.task is None or not g.task.done())

    def require_room(self, ident: Identity, *, new: bool = True) -> None:
        """Refuse a game the box has no heap for, or that is more than this
        person's share. Called with nothing awaited between it and the
        registry's create/resume, so two starts can't both take the last
        place. The owner is exempt from the per-person limits, not from the
        box's: the heap is the limit. `new=False` is a resume, which is not
        a start against the hourly count."""
        if self.max_games and self.games_running() >= self.max_games:
            counters.inc("fullpod_games_refused_total", reason="full")
            raise HTTPException(503, "Every table is taken right now — try again in a few minutes")
        if not ident.is_owner:
            self._require_share(ident, new)
        counters.inc("fullpod_games_started_total", how="new" if new else "resume")

    def _require_share(self, ident: Identity, new: bool) -> None:
        """Both counts are over the `games` index (games_index.py), not this
        process's memory: the registry writes a game's row before anything
        is awaited after this, and a restart forgets nothing."""
        index = self.registry.index
        if index is None:
            return
        if self.user_max_games:
            mine = index.running_owned_by(ident.user_id)
            if mine >= self.user_max_games:
                counters.inc("fullpod_games_refused_total", reason="share")
                raise HTTPException(429, f"You already have {mine} games running — finish or leave one first")
        if (
            new
            and self.user_games_per_hour
            and index.started_by_since(ident.user_id, time.time() - 3600) >= self.user_games_per_hour
        ):
            counters.inc("fullpod_games_refused_total", reason="rate")
            raise HTTPException(429, "That's a lot of new games in an hour — try again in a little while")

    def require_generation_room(self, ident: Identity, kind: str) -> None:
        """Refuse a person's own model call past their hourly count for that
        kind (429 with the sentence the sheet shows). Asked on the miss path
        only, after the plan and budget gates — a cached answer is free and a
        refused one is not a call, so neither counts."""
        if ident.is_owner or not self.user_generations_per_hour:
            return
        if self.links.limited(f"gen:{kind}:{ident.user_id}", self.user_generations_per_hour, 3600):
            counters.inc("fullpod_generations_refused_total", kind=kind)
            raise HTTPException(429, GENERATION_REFUSED[kind])

    def status(self) -> dict:
        """`/api/status`: features, engine state, load, and what is deployed."""
        return {
            # `llm` reads false while `llm_owner_only` holds the features
            # back: this route is public, and the rest of the world is not to
            # know they exist (deps.llm_visible). /api/me answers per account.
            "features": {
                **features(),
                **({"llm": False} if self.flags.enabled("llm_owner_only") else {}),
                **self.flags.public(),
            },
            "engine": self.engine_state(),
            "games_running": self.games_running(),
            "max_games": self.max_games,
            # Of those, the ones a promotion that moves the engine pin would
            # end (docs/deploy-fly.md §10, #21); the rest ride the park.
            "games_pin_bound": self.registry.pin_bound(),
            # What the JVM itself says it is holding, as of the last ops ping:
            # more than the app knows about means games nobody is playing are
            # still on the engine (docs/app-health.md "Orphans"). None = it has
            # not answered (no engine, or not running).
            "games_on_engine": getattr(self.registry.xmage_server, "games_on_engine", None),
            # Deploy drift (docs/deploy-fly.md §8): the commit this build came
            # from (stamped by deploy.sh; "dev" when running from a checkout),
            # whether that tree was clean, the engine pin and each seeded
            # artifact's manifest.
            "version": {**version_stamp(self.git_sha), "engine_pin": self.engine_pin(), "data": self.data_provenance},
        }

    async def await_engine(self, timeout: float = 150.0) -> None:
        """Hold a game-start request while the engine finishes booting (cold
        wake after auto-stop) instead of bouncing it: the client's "Starting…"
        becomes the wait. 503 only if it is down or takes far too long."""
        if not self.engine:
            return
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            state = self.engine_state()
            if state == "ready":
                return
            if state == "down":
                raise HTTPException(503, "The game engine is down — a restart is on its way; try again shortly")
            if asyncio.get_running_loop().time() > deadline:
                raise HTTPException(503, "The game engine is taking unusually long to warm up — try again in a minute")
            await asyncio.sleep(1.0)

    def health(self) -> dict:
        """The owner's health view (docs/app-health.md), with the version."""
        server = self.registry.xmage_server
        info = server.info() if server is not None and hasattr(server, "info") else None
        st = self.status()
        return health_view(self.registry, engine_info=info, engine_state=st["engine"], ledger_rows=ledger().rows()) | {
            "version": st["version"]
        }
