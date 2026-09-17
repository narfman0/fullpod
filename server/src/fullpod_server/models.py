"""Request bodies for the state-changing routes (pydantic), so validation is
declared rather than hand-rolled and the OpenAPI schema stops being empty.
Optional fields default to the same "absent" the dict-reading code used, and
`extra="ignore"` keeps older clients working. The game-creation config keeps
its own normaliser (`game_config.py`): its shape is a union the client builds."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class Body(BaseModel):
    model_config = ConfigDict(extra="ignore")


# ---- account ----


class Rename(Body):
    name: str = ""


class EmailIn(Body):
    email: str = ""


class PasswordSignIn(Body):
    email: str = ""
    password: str = ""


class PasswordSet(Body):
    password: str = ""
    current: str = ""


class TokenCreate(Body):
    label: str = ""


# ---- admin ----


class FlagSet(Body):
    enabled: bool = False


class PlanSet(Body):
    plan: str = ""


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


class TableSeat(Body):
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


# ---- decks ----


class AIDeckCreate(Body):
    bracket: int = 2
    commander: str | None = None


class DeckParse(Body):
    text: str = ""
