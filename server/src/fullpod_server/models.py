"""Request bodies for the state-changing routes (pydantic), so validation is
declared rather than hand-rolled and the OpenAPI document carries every body.
Optional fields default to the same "absent" the dict-reading code used, and
`extra="ignore"` keeps older clients working. Responses are `shapes.py`."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from fullpod_server.features import llm_enabled
from fullpod_server.gameplan import MAX_PLAN_CHARS
from fullpod_server.seats import cpu_speed_of


class Body(BaseModel):
    model_config = ConfigDict(extra="ignore")


# Field caps on what a request can store (#118): each sits well over the
# largest real value (a card name is under 150 characters, a Scryfall image
# URL under 200, a 100-card list with set codes and tags under 10 KB pasted)
# and far under what would make a stored row a cost on every read. The whole
# body has its own ceiling (`body_limit.py`).
MAX_URL = 1000
MAX_CARD_NAME = 200
MAX_TAGS = 10
MAX_TAG = 40
MAX_LIST = 250  # a mainboard, or a considering list: 100 cards is a deck
MAX_PASTE = 50_000  # characters: a full list exported from Moxfield with every category is ~10 KB
MAX_MATS = 200  # commanders with their own playmat
Url = Annotated[str, StringConstraints(max_length=MAX_URL)]
CardName = Annotated[str, StringConstraints(max_length=MAX_CARD_NAME)]
Tag = Annotated[str, StringConstraints(max_length=MAX_TAG)]
Short = Annotated[str, StringConstraints(max_length=40)]


# ---- account ----


class Rename(Body):
    name: str = ""


# An address is at most 254 characters (RFC 5321); a password past 1 KB is
# no one's. Both bound what one sign-in request makes the server hash and
# hold (issue #115).
EMAIL_MAX = 254
PASSWORD_MAX = 1024


class EmailIn(Body):
    email: str = Field("", max_length=EMAIL_MAX)


class PasswordSignIn(Body):
    email: str = Field("", max_length=EMAIL_MAX)
    password: str = Field("", max_length=PASSWORD_MAX)


class PasswordIn(Body):
    password: str = Field("", max_length=PASSWORD_MAX)
    current: str = Field("", max_length=PASSWORD_MAX)


class TokenCreate(Body):
    label: str = ""


class TokenArtChoiceIn(Body):
    set: Short = ""
    collector_number: Short = ""
    image: Url = ""
    image_small: Url = ""


class TokenArtSet(Body):
    """A token-art override, player- or deck-level (`docs/decks.md "Token art"`):
    `choice` omitted (or null) clears it back to the system default."""

    signature: str = Field(default="", max_length=MAX_CARD_NAME)
    choice: TokenArtChoiceIn | None = None


class MatChoiceIn(Body):
    """One playmat choice: a felt id from `mats.MATS` or "auto" (from the
    commander's colour identity), and whether the commander's art shows over it."""

    style: Short = "auto"
    art: bool = False


class MatsSet(Body):
    """`POST /api/me/mats`: the whole preference record (`docs/board-ui.md "Playmats"`)."""

    default: MatChoiceIn | None = None
    # Keyed by `mats.commander_key`: one name, or two partners'.
    by_commander: dict[Annotated[str, StringConstraints(max_length=2 * MAX_CARD_NAME + 8)], MatChoiceIn] = Field(
        default_factory=dict, max_length=MAX_MATS
    )
    share: bool = True


# ---- admin ----


class FlagSet(Body):
    enabled: bool = False  # boolean flags
    value: str | None = None  # choice flags: one of the flag's choices


class PlanIn(Body):
    plan: str = ""


class RoleIn(Body):
    role: str = ""


class CreditGrant(Body):
    """Put credit into (or take it out of) one account (docs/credits.md).
    `usd` may be negative — that is the correction, and it says so."""

    usd: float = 0.0
    reason: str = "grant"
    note: str = ""


# ---- reports (docs/app-health.md) ----


class ReportIn(Body):
    game_id: str | None = None
    seat: str | None = None
    note: str = ""
    expected: str = ""
    category: str = ""
    cards: list[str] = Field(default_factory=list)
    event_seq: int | None = None
    request_id: str | None = None
    kind: str | None = None
    context: str | None = None
    console: list[str] = Field(default_factory=list)


class ReportPatch(Body):
    state: str | None = None
    labels: list[str] | None = None
    external_ref: str | None = None


class NoteIn(Body):
    text: str = ""


class NoticeIn(Body):
    """An owner notice: a scheduled agent or a maintenance script saying what it
    found (`docs/app-health.md` "Being told")."""

    subject: str = ""
    text: str = ""


class Verify(Body):
    worked: bool = False
    note: str = ""


# ---- tables ----


class TableCreate(Body):
    name: str = ""
    seats: int = 2
    visibility: str | None = None  # public | private (default private: a code is an invitation)


class Visibility(Body):
    """`POST …/visibility` for a table or a game: {visibility: public|private}."""

    visibility: str = ""


class TableJoin(Body):
    name: str = ""


class SeatDeck(Body):
    kind: str | None = None
    deck_id: str | None = None
    precon_id: str | None = None
    ai_deck_id: str | None = None
    bracket: int | None = None
    label: str | None = None


class SeatPick(Body):
    deck: SeatDeck | None = None
    name: str | None = None


class TableReady(Body):
    ready: bool = True


class TableAI(Body):
    cpu: bool | None = None
    deck: SeatDeck | None = None


class TableSize(Body):
    size: int = 2


class SkipSeat(Body):
    seat: str = ""


class CpuSpeed(Body):
    """`POST /api/games/{id}/cpu-speed`: the table's CPU speed, mid-game
    (docs/ai-opponents.md "CPU speed")."""

    cpu_speed: Literal["quick", "normal", "patient"]


# ---- decks ----


class DeckParse(Body):
    text: str = Field(default="", max_length=MAX_PASTE)


class DeckCardIn(Body):
    """A deck line from the builder (mainboard or commander); the chosen
    printing rides along."""

    name: CardName
    count: int = 1
    set_code: Short | None = None
    collector_number: Short | None = None
    image: Url | None = None
    image_small: Url | None = None
    # The player's own notes on the line ("ramp", "cut?"); `docs/decks.md` "Tags".
    tags: list[Tag] = Field(default_factory=list, max_length=MAX_TAGS)


class StrengthenRequest(Body):
    """`POST /api/decks/{id}/strengthen` (docs/deck-strengthen.md): the bracket
    to keep the deck in (default: the estimator's reading of it — never higher
    unasked) and what the player wants out of the pass, in their own words
    ("more interaction", "faster")."""

    bracket: int | None = None
    goal: str = Field(default="", max_length=1000)


class MoxfieldLink(Body):
    """`POST /api/decks/{id}/moxfield`: the Moxfield deck this list is
    maintained on, as its URL or bare public id — a link to follow, never
    fetched. An empty `url` unlinks."""

    url: Url = ""


class DeckSave(Body):
    """`POST /api/decks`, four shapes: `paste` imports a list (with `name`;
    `deck_id` re-imports in place), `precon_id` clones a bundled precon and
    `ai_deck_id` a generated one into your decks (with `name`), otherwise the
    structured deck from the builder (`name`, `commanders`, `mainboard`;
    `deck_id` to update). A `paste` that is just a Moxfield deck URL is
    refused: export the list there and paste that (`docs/decks.md`)."""

    deck_id: str | None = None
    name: str | None = Field(default=None, max_length=MAX_CARD_NAME)
    paste: str | None = Field(default=None, max_length=MAX_PASTE)
    precon_id: str | None = None
    ai_deck_id: str | None = None
    # A bare name still works (clients from before commanders carried a printing).
    commanders: list[DeckCardIn | CardName] = Field(default_factory=list, max_length=4)
    mainboard: list[DeckCardIn] = Field(default_factory=list, max_length=MAX_LIST)
    # Cards being thought about, outside the 100 (`docs/decks.md` "Considering").
    considering: list[DeckCardIn] = Field(default_factory=list, max_length=MAX_LIST)
    # The plan an AI pilot follows when it plays this deck (`docs/decks.md`
    # "Gameplan"). Absent = keep what the stored deck has; "" clears it.
    gameplan: str | None = Field(default=None, max_length=MAX_PLAN_CHARS)


# ---- games ----

MAX_OPPONENTS = 3
# An unspecified seat is XMage's built-in AI (free); LLM pilots are opt-in per seat.
DEFAULT_CPU = True


class SeatIn(Body):
    """Your seat: one of your decks, a bundled precon, a registry deck — golden
    or generated — (the deck view's "Play"), or `{}` for a random precon."""

    deck_id: str | None = None
    precon_id: str | None = None
    ai_deck_id: str | None = None

    @model_validator(mode="after")
    def _one_of(self):
        assert sum(1 for v in (self.deck_id, self.precon_id, self.ai_deck_id) if v) <= 1, (
            "a seat is a deck, a precon or a generated deck, not several"
        )
        return self


class OpponentIn(Body):
    """An AI seat: one of your own decks (`deck_id` — the list you built or a
    variant of it, with the gameplan it carries; `docs/ai-opponents.md` "Your
    own deck as the opponent's"), a precon, a registry deck by id, a random
    registry deck of a bracket (a golden deck first — nothing is generated at
    request time, docs/golden-decks.md), or `{}` for a random precon; `cpu` =
    XMage's own AI pilots it (the default, free), `cpu: false` seats an LLM
    pilot."""

    deck_id: str | None = None
    precon_id: str | None = None
    ai_deck_id: str | None = None
    bracket: int | None = Field(default=None, ge=1, le=5)
    cpu: bool = DEFAULT_CPU

    @model_validator(mode="after")
    def _one_of(self):
        assert sum(1 for v in (self.deck_id, self.precon_id, self.ai_deck_id, self.bracket) if v) <= 1, (
            "an opponent is one of your decks, a precon, an AI deck or a bracket, not several"
        )
        if not llm_enabled():
            self.cpu = True  # no Anthropic key: XMage's AI pilots every opponent
        return self


class TableRules(Body):
    """The table's rules (docs/game-runtime.md "Table rules"): the London
    mulligan's free count — 0 as the rule is written, 1 the common multiplayer
    table rule — and who goes first: the host chooses (the engine's way),
    a coin toss picks who chooses, a d20 roll-off (highest first, ties
    re-roll, every roll a log line), or a random seat with no prompt. `chat`
    is the table's text channel between its people (docs/game-runtime.md
    "Player chat"): on unless the host turns it off, and no business of the
    engine's. `cpu_speed` is how long each XMage-AI think may run
    (docs/ai-opponents.md "CPU speed"); the host changes it mid-game too
    (`POST /api/games/{id}/cpu-speed`)."""

    free_mulligans: int = Field(default=0, ge=0, le=1)
    starting_player: Literal["host", "toss", "roll", "random"] = "host"
    chat: bool = True
    cpu_speed: Literal["quick", "normal", "patient"] = "quick"

    @field_validator("starting_player", mode="before")
    @classmethod
    def _known_rule(cls, v):
        v = str(v or "").strip().lower()
        return v if v in ("host", "toss", "roll", "random") else "host"

    @field_validator("cpu_speed", mode="before")
    @classmethod
    def _known_speed(cls, v):
        return cpu_speed_of(v)


class GameCreate(Body):
    """`POST /api/games` (docs/api.md). A solo game against AI is public unless
    asked otherwise: nothing to hide, and a replay is the thing worth showing."""

    seat: SeatIn = Field(default_factory=SeatIn)
    opponents: list[OpponentIn] = Field(default_factory=lambda: [OpponentIn()], min_length=1, max_length=MAX_OPPONENTS)
    player_name: str | None = None
    visibility: Literal["public", "private"] = "public"
    rules: TableRules = Field(default_factory=TableRules)

    @field_validator("player_name", mode="before")
    @classmethod
    def _trim_name(cls, v):
        return str(v or "").strip()[:24] or None

    @field_validator("visibility", mode="before")
    @classmethod
    def _lower_visibility(cls, v):
        v = str(v or "").strip().lower()
        return v if v in ("public", "private") else "public"


class Hidden(Body):
    """`POST /api/games/{id}/hide`: hide one game from (or return it to) your public history."""

    hidden: bool = True


class ReviewRequest(Body):
    """`POST /api/games/{id}/review`: which seat to review (default: yours);
    `force` regenerates a cached review (owner only — it spends)."""

    seat: str | None = None
    force: bool = False
