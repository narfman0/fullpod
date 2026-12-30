"""Response shapes: what every JSON route returns, as `TypedDict`s.

A route's return annotation is its response model: FastAPI validates the
dict against it (a mismatch is a 500 in tests, never a silently wrong
field) and publishes it in the OpenAPI document, from which the client's
`web/src/types/` is generated (`make types`; docs/server-layout.md
"Client"). A key the shape doesn't name is dropped from the response, so
declare every key the route builds; a record that is genuinely open
(a report, a log line, an AI deck record) says `extra = "allow"` and
names the keys the client relies on. Request bodies are `models.py`.
"""

from __future__ import annotations

from typing import Any, Literal, NotRequired, TypedDict

from pydantic import ConfigDict

_OPEN = ConfigDict(extra="allow")

# ---- cards, printings, precons ----


class Card(TypedDict):
    """One row of the card index (`card_data.CardIndex._to_dict`): every text
    column is a string, "" when Scryfall has none (`_card_row`) — `power`,
    `toughness` and `loyalty` too, which are not numbers ("*", "1+*", "X"); a
    double-faced card's face adds `full_name` / `face`."""

    oracle_id: str
    name: str
    mana_cost: str
    cmc: float
    type_line: str
    oracle_text: str
    color_identity: list[str]
    commander_legal: str
    image: str
    image_small: str
    set_code: str
    collector_number: str
    game_changer: bool
    edhrec_rank: int | None
    keywords: list[str]
    power: str
    toughness: str
    loyalty: str
    full_name: NotRequired[str]
    face: NotRequired[int]


class CardSearch(TypedDict):
    cards: list[Card]


class Printing(TypedDict):
    """One printing as the card index stores it (`card_data._printing_dict`)."""

    set: str
    collector_number: str
    set_name: str
    released_at: str
    image: str
    image_small: str
    promo: bool
    digital: bool
    full_art: bool
    frame_effects: list[str]
    border_color: str
    finishes: list[str]
    artist: str


class Printings(TypedDict):
    printings: list[Printing]


class Precon(TypedDict):
    """A bundled precon as the lobby lists it (`precons.PreconStore.list`)."""

    precon_id: str
    name: str
    commander: str | None
    """The first of `commanders` — the seat is named after it."""
    commanders: list[str]
    set: str
    released: str
    """Release date, YYYY-MM-DD; the list is newest first."""
    strategy: str
    colors: str
    card_count: int


class Precons(TypedDict):
    precons: list[Precon]


# ---- token art (docs/decks.md "Token art") ----


class TokenPrint(TypedDict):
    """One Scryfall print of a token, as `token_art._compact` shapes it."""

    set: str
    set_name: str
    collector_number: str
    released_at: str
    image: str
    image_small: str


class TokenArtChoice(TypedDict):
    """A chosen print (player default or deck override): enough to render
    without another lookup."""

    set: str
    collector_number: str
    image: str
    image_small: str


class TokenArt(TypedDict):
    """`GET /api/tokens/art`: the signature this (name, power, toughness)
    resolves to, its system default (oldest print, None if Scryfall has no
    match), and every print for the override picker."""

    signature: str
    default: TokenPrint | None
    prints: list[TokenPrint]


class TokenArtOverrides(TypedDict):
    """The full override map after a set/clear — player-level
    (`POST /api/me/token-art`) or deck-level (`POST /api/decks/{id}/token-art`)."""

    token_art: dict[str, TokenArtChoice]


class MatChoice(TypedDict):
    """A playmat choice (`mats.normalize_choice`): a felt id from `mats.MATS`,
    or "auto" in a preference (a resolved seat mat is always a felt id)."""

    style: str
    art: bool


class MatPrefs(TypedDict):
    """An account's playmat preferences (`docs/board-ui.md "Playmats"`)."""

    default: MatChoice | None
    by_commander: dict[str, MatChoice]
    share: bool


class Mats(TypedDict):
    mats: MatPrefs


# ---- decks ----


class DeckCard(TypedDict):
    """`decks.DeckCard.to_dict`: the chosen printing only when there is one."""

    name: str
    count: int
    set_code: NotRequired[str]
    collector_number: NotRequired[str]
    image: NotRequired[str]
    image_small: NotRequired[str]
    # The player's own tags on the line, only when there are any.
    tags: NotRequired[list[str]]


class BracketEstimate(TypedDict):
    __pydantic_config__ = _OPEN  # type: ignore[misc]
    bracket: int
    label: str
    game_changers: list[str]
    mass_land_denial: list[str]
    extra_turns: list[str]
    tutors: list[str]
    reasons: list[str]
    # The rules that produced it (`brackets.RULES_VERSION`); absent only on an
    # estimate stored before estimates carried one.
    version: NotRequired[int]


class DeckValidation(TypedDict):
    """`decks.validate`."""

    ok: bool
    card_count: int
    unresolved: list[str]
    off_identity: list[str]
    banned: list[str]
    duplicates: list[str]
    unsupported: list[str]
    color_identity: list[str]
    warnings: list[str]
    bracket: BracketEstimate


class DeckOrigin(TypedDict):
    """Where a deck's list is maintained when it isn't here: the Moxfield deck
    it is kept on, as a link to follow and nothing more (`docs/decks.md` "The
    Moxfield link"). Empty = not linked."""

    moxfield: NotRequired[str]


class DeckSummary(TypedDict):
    """A lobby row (`decks.DeckStore.list`); colours and bracket when a card index was at hand."""

    deck_id: str
    name: str
    card_count: int
    commanders: list[str]
    source: DeckOrigin
    colors: NotRequired[str]
    bracket: NotRequired[int]


class Decks(TypedDict):
    decks: list[DeckSummary]


class Deck(TypedDict):
    """`decks.Deck.to_dict` plus its validation. A commander is a `DeckCard`
    (count 1) so it carries a chosen printing like a mainboard line."""

    deck_id: str
    name: str
    commanders: list[DeckCard]
    mainboard: list[DeckCard]
    # Cards being thought about, outside the 100 (`docs/decks.md` "Considering").
    considering: list[DeckCard]
    card_count: int
    user_id: str | None
    validation: DeckValidation
    token_art: dict[str, TokenArtChoice]
    source: DeckOrigin
    # The plan an AI pilot follows when it plays this deck, the list it was
    # written for, and the list as it stands — equal unless the deck changed
    # since (`docs/decks.md` "Gameplan").
    gameplan: str
    gameplan_hash: str
    list_hash: str


class DeckGameplan(Deck):
    """`POST /api/decks/{id}/gameplan`: the deck with the plan the model wrote
    for its list, `cached` when that list already had one (no call, no cost)."""

    cached: bool


class PreconDeck(Deck):
    """`GET /api/precons/{id}`: a bundled precon in the deck shape, so the
    deckbuilder can open it read-only (`docs/decks.md` "Precons"). The parse is
    the clone path's; `deck_id` is the `precon_id` (nothing is stored) and
    `strategy` is the line the box came with."""

    strategy: str


class ParsedDeck(TypedDict):
    mainboard: list[DeckCard]
    commanders: list[DeckCard]
    considering: list[DeckCard]
    unknown: list[str]


class Deleted(TypedDict):
    deleted: bool


class AIDeckSummary(TypedDict):
    """A registry row: a golden deck (`golden_decks.GoldenDeckStore.list`,
    `golden: true`) or one generated before generation left the product
    (`deck_gen.AIDeckStore.list`)."""

    __pydantic_config__ = _OPEN  # type: ignore[misc]
    deck_id: str
    name: str
    commander: str
    bracket: int
    archetype: str
    colors: str
    created: float
    estimate: NotRequired[BracketEstimate]
    golden: NotRequired[bool]
    notes: NotRequired[str]
    provenance: NotRequired[str]


class AIDecks(TypedDict):
    decks: list[AIDeckSummary]


class AIDeckRecord(AIDeckSummary):
    """The full registry record (`deck_gen.generate_ai_deck`, or a golden deck's
    file): the list plus the deck itself."""

    cards: list[DeckCard]
    dck: str
    model: NotRequired[str]
    gameplan_hash: NotRequired[str]
    gameplan: NotRequired[str]
    created_by: NotRequired[str]


# One proposed change: this card out, that card in, and why. Declared the
# functional way because `in` is a Python keyword and the field is `in`.
StrengthenSwap = TypedDict("StrengthenSwap", {"out": str, "in": str, "why": str})


class Strengthen(TypedDict):
    """An LLM pass over one of your decks (docs/deck-strengthen.md): advice,
    never a generated deck. Every `in` was validated against the card index,
    the colour identity, the deck and the engine before it got here; what was
    dropped says so in `warnings`."""

    version: int
    deck_id: str
    deck_name: str
    key: str  # the cache key: this list, at this bracket, for this goal
    by: str | None  # the account that paid for it
    bracket: int
    goal: str
    model: str
    created: float
    seconds: float
    usd: float | None
    assessment: str
    target_bracket: int
    swaps: list[StrengthenSwap]
    keep: list[str]
    warnings: list[str]
    cached: bool


# ---- status, usage, account ----


class Features(TypedDict):
    """`features()` plus the public flags; `llmLocked` only on the client's view.
    `llm` is false while LLM features are held to the owner and testers, so a
    signed-out visitor learns nothing; the account's own answer is /api/me."""

    llm: bool
    maintenance: NotRequired[bool]
    llmLocked: NotRequired[bool]


class CardCoverage(TypedDict):
    """`preprocess.coverage()`: how much of what the engine implements the card
    index can actually resolve. Only the engine card list's manifest has one."""

    implemented: int
    resolved: int
    # Implemented in XMage's own unofficial sets or Arena-only ones, which
    # Scryfall's bulk doesn't carry the same way — expected, not a gap.
    off_scryfall: int
    # Implemented only in a set that was not out on the day of the check and
    # not in the card data yet: waited for, not a gap. Absent on a manifest
    # stamped before the check knew the difference.
    unreleased: NotRequired[int]
    checked_at: str
    generator: str


class DataManifest(TypedDict):
    source: str | None
    source_modified: str | None
    rows: int | None
    built_at: str | None
    coverage: NotRequired[CardCoverage]


class ServerVersion(TypedDict):
    """What is deployed: the commit, the engine pin, each seeded artifact's manifest (None = no manifest).

    `dirty` is a by-hand deploy of uncommitted work: the box is not `sha`, it
    is `sha` plus whatever was on someone's disk (docs/deploy-fly.md §8).
    """

    sha: str
    dirty: bool
    engine_pin: str
    data: dict[str, DataManifest | None]


EngineState = Literal["ready", "warming", "down", "off"]
# Who may see a game or table (docs/multiplayer-pods.md "Visibility").
Visibility = Literal["public", "private"]
# How long a table's XMage-AI seats may think (docs/ai-opponents.md "CPU speed").
CpuSpeedName = Literal["quick", "normal", "patient"]


class ServerStatus(TypedDict):
    features: Features
    engine: EngineState
    games_running: int
    # The most the box runs at once; a start past it is a 503 (0 = no cap).
    max_games: int
    # Of those, the ones an engine pin move would end: parked now, they could
    # not resume on another pin (a saved board with no replayable record —
    # an XMage-AI seat, or a session started from a board; #21). What a
    # promotion that moves the pin waits for (docs/deploy-fly.md §10).
    games_pin_bound: int
    # The engine's own count of the games it holds, as of the last ops ping;
    # None when it has not answered (docs/app-health.md "Orphans").
    games_on_engine: int | None
    version: ServerVersion


class ChangelogEntry(TypedDict):
    """One promotion, player-facing (`fullpod_server/changelog.py`)."""

    date: str
    sha: str
    summary: str
    fixes: list[str]
    changes: list[str]


class ChangelogView(TypedDict):
    entries: list[ChangelogEntry]


class UsageSummary(TypedDict):
    today_usd: float
    month_usd: float
    total_usd: float
    calls: int
    by_kind: dict[str, float]
    by_user: dict[str, float]
    by_provider: dict[str, float]
    credit_liability_usd: float
    daily_budget_usd: float | None
    over_budget: bool
    budget_warning: bool


class UsagePartial(TypedDict, total=False):
    """`UsageSummary` when LLM features are off: `{}`."""

    today_usd: float
    month_usd: float
    total_usd: float
    calls: int
    by_kind: dict[str, float]
    by_user: dict[str, float]
    by_provider: dict[str, float]
    credit_liability_usd: float
    daily_budget_usd: float | None
    over_budget: bool
    budget_warning: bool


class Budget(TypedDict):
    daily_usd: float | None
    monthly_usd: float | None
    today_usd: float
    month_usd: float


class Credits(TypedDict):
    """A player's balance (docs/credits.md): what is left, what this account's
    running games hold, what it has been charged this month, and what each
    LLM action is expected to cost."""

    balance_usd: float
    reserved_usd: float
    month_charged_usd: float
    estimates_usd: dict[str, float]


class CreditEntry(TypedDict):
    """One row of the credits ledger: money in (grant, purchase, refund) or
    out (charge), what it was for, and who posted it."""

    ts: float
    user_id: str
    delta_usd: float
    reason: Literal["grant", "purchase", "charge", "refund", "adjust"]
    ref: str | None
    by: str


class MyCredits(TypedDict):
    """`GET /api/me/credits`: the balance and this account's own ledger."""

    credits: Credits
    entries: list[CreditEntry]


class CreditAccount(TypedDict):
    """One account's balance, for the owner's list."""

    user_id: str
    name: str
    email: str
    plan: str
    balance_usd: float
    month_charged_usd: float


class CreditAccounts(TypedDict):
    accounts: list[CreditAccount]


class CreditAccountView(TypedDict):
    """One account's balance with its ledger (the owner's `credits show`)."""

    account: CreditAccount
    entries: list[CreditEntry]


class PatreonLink(TypedDict):
    """A linked Patreon account as its owner sees it: who, what the pledge is
    and what plan it is worth here. `status` is Patreon's `patron_status`, or
    `unlinked` when Patreon stopped honouring the link (link again)."""

    name: str
    status: str | None
    cents: int
    plan: Literal["free", "supporter", "pro"]
    linked: float
    checked: float


class PatreonAuthorize(TypedDict):
    url: str


class Plan(TypedDict):
    """One plan on the plans sheet (docs/plans.md)."""

    id: Literal["free", "supporter", "pro"]
    name: str
    blurb: str
    perks: list[str]
    ads: bool
    monthly_credit_usd: float
    price_usd: float | None
    """The monthly Patreon pledge worth this plan; None for the free plan."""


class PatreonInfo(TypedDict):
    enabled: bool
    url: str


class Plans(TypedDict):
    plans: list[Plan]
    estimates_usd: dict[str, float]
    patreon: PatreonInfo


class Me(TypedDict):
    user_id: str
    name: str
    role: Literal["owner", "friend", "tester"]
    email: str
    budget: Budget | None
    credits: Credits | None
    """The balance LLM features draw down (docs/credits.md); None when the
    server has no LLM provider and nothing can spend, or when LLM features
    are hidden from this account (`llm_visible`)."""
    plan: Literal["free", "supporter", "pro", "owner"]
    llm_allowed: bool
    llm_visible: bool
    """False: show this account no LLM feature at all, not even locked (`deps.llm_visible`)."""
    ads: bool
    """Whether this account sees the ad slots (docs/plans.md "Ads")."""
    patreon: PatreonLink | None
    """This account's Patreon link, when it has one (docs/patreon.md)."""
    has_password: bool
    history_visibility: Visibility
    report_emails: bool
    """Whether closing one of this account's problem reports emails it what was done."""
    token_art: dict[str, TokenArtChoice]
    """This account's standing token-art preferences, by signature
    (`token_art.signature`) — the default before a deck's own override."""
    mats: MatPrefs


class Name(TypedDict):
    name: str


class Ok(TypedDict):
    ok: bool


class LinkRequest(TypedDict):
    """`auth.LinkStore.request`: always ok (no account enumeration)."""

    ok: bool
    sent: NotRequired[str]
    limited: NotRequired[bool]


class PasswordSet(TypedDict):
    ok: bool
    has_password: bool


class AccessToken(TypedDict):
    __pydantic_config__ = _OPEN  # type: ignore[misc]
    id: str
    label: str
    created: float
    last_used: float | None


class AccessTokens(TypedDict):
    tokens: list[AccessToken]


class AccessTokenCreated(AccessToken):
    """Shown once: the raw token beside its record."""

    token: str


# ---- admin ----


class FeatureFlag(TypedDict):
    key: str
    label: str
    description: str
    caution: str
    choices: list[str]  # empty for a boolean flag
    default: bool | str
    value: bool | str
    enabled: bool  # boolean flags: `value is True`
    updated: float | None
    updated_by: str


class FeatureFlags(TypedDict):
    flags: list[FeatureFlag]


class PlanSet(TypedDict):
    user_id: str
    plan: str


class RoleSet(TypedDict):
    user_id: str
    role: str


class PendingLink(TypedDict):
    email: str
    link: str
    ts: float


class PendingLinks(TypedDict):
    links: list[PendingLink]
    sender: str


class NoticeSent(TypedDict):
    to: str
    sender: str


class AdminUser(TypedDict):
    """A user record without its password, plus what it has spent."""

    __pydantic_config__ = _OPEN  # type: ignore[misc]
    user_id: str
    email: str
    name: str
    role: str
    plan: str
    created: float
    last_seen: NotRequired[float]
    total_usd: float
    today_usd: float
    month_usd: float
    credits_usd: float
    """This account's credit balance (docs/credits.md)."""
    patreon: PatreonLink | None
    """Its Patreon link, when it has one (docs/patreon.md) — never the token."""


class AdminUsers(TypedDict):
    users: list[AdminUser]


class OwnerAlert(TypedDict):
    key: str
    level: Literal["warn", "error"]
    text: str


class Alerts(TypedDict):
    alerts: list[OwnerAlert]


class PilotHealth(TypedDict):
    label: str
    llm_calls: int
    llm_errors: int
    llm_invalid: int
    gave_up: bool


class HealthGame(TypedDict):
    """`health.game_row` plus the driver's per-seat facts."""

    __pydantic_config__ = _OPEN  # type: ignore[misc]
    game_id: str
    owner: str | None
    running: bool
    seats: dict[str, str]
    human_seats: list[str]
    connected: dict[str, int]
    turn: int
    age_s: float
    last_event_age_s: float | None
    events: int
    waiting_on: list[str]
    errors: int
    stuck: bool
    stuck_flagged: bool
    usd: float
    pilots: NotRequired[dict[str, PilotHealth]]
    cpu_seats: NotRequired[list[str]]


class EngineHealth(TypedDict):
    """The engine state plus `SeatEngine.info()` when there is an engine."""

    state: EngineState
    running: NotRequired[bool]
    starting: NotRequired[bool]
    pid: NotRequired[int | None]
    returncode: NotRequired[int | None]
    port: NotRequired[int | None]
    started_at: NotRequired[float | None]
    uptime_s: NotRequired[int | None]
    restarts: NotRequired[int]
    heap: NotRequired[dict[str, str]]
    pool: NotRequired[None]
    pin: NotRequired[str]
    # Games alive on the engine, games the app knows of, and the difference.
    games: NotRequired[int | None]
    games_known: NotRequired[int]
    orphans: NotRequired[int | None]


class Disk(TypedDict):
    free_bytes: int | None
    total_bytes: int | None
    low: bool


class LogRecord(TypedDict):
    """One WARN+ log line as `oplog.record_dict` shapes it."""

    __pydantic_config__ = _OPEN  # type: ignore[misc]
    ts: str
    t: float
    level: str
    logger: str
    event: NotRequired[str]
    msg: NotRequired[str]
    exc: NotRequired[str]


class EngineLog(TypedDict):
    """A tail of the engine's own log (`seat_engine.tail_log`)."""

    path: str
    exists: bool
    size: int
    mtime: float | None
    lines: list[str]
    cut: bool


class Notice(TypedDict):
    email: str
    subject: str
    text: str
    ts: float


class HealthView(TypedDict):
    ts: float
    engine: EngineHealth
    disk: Disk
    games: list[HealthGame]
    stuck_seconds: float
    recent_errors: list[LogRecord]
    errors_10m: int
    version: ServerVersion
    alerts: list[OwnerAlert]
    usage: UsagePartial
    notices: list[Notice]


class MetricsDay(TypedDict):
    date: str
    started: int
    finished: int
    aborted: int
    interrupted: int
    stuck: int
    resumed: int
    # `resumed` by mechanism: the engine's saved board loaded, or the record replayed.
    resumed_snapshot: int
    resumed_replay: int
    diverged: int
    # Replays across an engine pin (#21), and the games that diverged after one.
    resumed_cross_pin: int
    cross_pin_diverged: int
    usd: float
    usd_per_game: float | None
    ttfd_median_s: float | None
    ttfd_p90_s: float | None
    latency_median_ms: float | None
    decision_median_ms: float | None
    llm_calls: int
    llm_errors: int
    llm_error_rate: float | None
    actions: int
    invalid: int
    invalid_rate: float | None


class ModelMetrics(TypedDict):
    calls: int
    errors: int
    actions: int
    invalid: int
    invalid_rate: float | None
    # The model round trip, and the whole decision the engine waited for.
    latency_median_ms: float | None
    decision_median_ms: float | None


# ---- games, history ----


class ResumeState(TypedDict):
    """`history.resume_state`: every game is running, paused (resumable, or read-only with a reason) or ended."""

    state: Literal["running", "paused", "ended"]
    resumable: bool
    reason: Literal["unseeded", "cpu_seat", "board_lost", "overlapped", "engine_changed", "diverged"] | None
    why: str


class GameSeat(TypedDict):
    seat: str
    label: str
    deck: str | None


class SavedBoard(TypedDict):
    """`game.parked.saved`: the engine's last completed write of the board
    (docs/save-resume.md "Snapshots") — the game seq of the question it was
    written at, that question's turn, the file's size, and how many answers
    the record has after it (what a resume from it asks again)."""

    seq: int
    turn: int | None
    bytes: int | None
    answers_since: NotRequired[int]


class GameSummary(TypedDict):
    """`history.summarize_game` with what `list_games` adds (live, resume, usd, duration)."""

    game_id: str
    started: float | None
    ended: float | None
    format: str | None
    owner: str | None
    visibility: Visibility
    seats: list[GameSeat]
    turns: int
    finished: bool
    aborted: bool
    result: str | None
    winner: str | None
    seed: int | None
    engine_pin: str | None
    cpu_seats: list[str]
    overlapped: bool
    diverged: bool
    resumes: int
    snapshot_resumes: int
    # Resumes that replayed the record on another engine pin (#21), and
    # whether a replay after one diverged.
    pin_crossings: int
    crossed_diverged: bool
    snapshot: bool
    saved: SavedBoard | None
    human_seats: list[str]
    seat_people: dict[str, str | None]
    ttfd: float | None
    errors: int
    llm_errors: int
    stuck: bool
    live: NotRequired[bool]
    resume: NotRequired[ResumeState]
    usd: NotRequired[float]
    duration: NotRequired[int | None]
    hidden: NotRequired[bool]  # your own listing: hidden from your public history


class Games(TypedDict):
    """One page of History; `next` is the cursor of the page after it (None on the last)."""

    games: list[GameSummary]
    next: str | None


class ReviewTurn(TypedDict):
    """One moment the reviewer flagged; `seq` (when the record has it) opens the replay there."""

    turn: int
    seq: int | None
    did: str
    better: str
    why: str


class Review(TypedDict):
    """A game's after-action report for one seat (docs/game-review.md), cached under the game dir."""

    version: int
    game_id: str
    seat: str
    by: str | None  # the account that paid for it
    model: str
    created: float
    seconds: float
    usd: float | None
    transcript_chars: int
    summary: str
    turns: list[ReviewTurn]
    patterns: list[str]
    deck_notes: str
    cached: bool


class MyReview(TypedDict):
    """One review an account paid for, with the game's row while its logs exist."""

    review: Review
    game: GameSummary | None


class MyReviews(TypedDict):
    reviews: list[MyReview]


class Spectate(TypedDict):
    """The Spectate tab (docs/spectate.md): public games running now, and
    public games that finished recently."""

    live: list[GameSummary]
    recent: list[GameSummary]


class Anomaly(GameSummary):
    reasons: list[str]


class MetricsView(TypedDict):
    since: float
    days: list[MetricsDay]
    by_model: dict[str, ModelMetrics]
    anomalies: list[Anomaly]
    games: int


class GameEvent(TypedDict):
    """One event of the append-only stream (`events.Event.to_dict`)."""

    seq: int
    ts: float
    type: str
    seat: NotRequired[str]
    data: dict[str, Any]


class GameEvents(TypedDict):
    events: list[GameEvent]


class BoardAt(TypedDict):
    seq: int
    seat: str | None
    board: list[dict[str, Any]] | None


class GameInfoSeat(GameSeat):
    human: bool


class GameInfo(TypedDict):
    """What a client needs before (or instead of) reading the stream."""

    game_id: str
    live: bool
    status: Literal["running", "paused", "finished", "aborted"]
    resume: ResumeState
    format: str | None
    seats: list[GameInfoSeat]
    human_seats: list[str]
    my_seat: str | None
    visibility: Visibility
    can_host: bool
    turn: int
    last_seq: int
    waiting_on: list[str]
    result: str | None
    winner: str | None


class GameVisibility(TypedDict):
    game_id: str
    visibility: Visibility


class GameCpuSpeed(TypedDict):
    """`POST /api/games/{id}/cpu-speed`: the speed now in force and how many
    CPU seats the engine was told (0 at a table without one)."""

    game_id: str
    cpu_speed: CpuSpeedName
    seats: int


class GameHidden(TypedDict):
    game_id: str
    hidden: bool


# ---- people (docs/share-replays.md) ----


class Person(TypedDict):
    """Another account as the lobby shows it: no email, no role."""

    user_id: str
    name: str
    history_visibility: Visibility
    following: bool


class People(TypedDict):
    """Who you follow, and the people you have sat at a table with."""

    following: list[Person]
    played_with: list[Person]


class PeopleFound(TypedDict):
    people: list[Person]


class Following(TypedDict):
    user_id: str
    following: bool


class PersonGames(TypedDict):
    """One person's history as the caller may see it (`social.listed_for`);
    `visibility` is the person's own setting."""

    user: Person
    visibility: Visibility
    games: list[GameSummary]


class HistoryVisibility(TypedDict):
    history_visibility: Visibility


class ReportEmails(TypedDict):
    report_emails: bool


class GameResumed(TypedDict):
    game_id: str
    replaying: int
    from_snapshot: bool


class GameCreated(TypedDict):
    game_id: str
    ai_decks: list[str | None]


class GamePaused(TypedDict):
    game_id: str
    parked: bool
    why: str


class Skipped(TypedDict):
    skipped: list[str]


class Aborted(TypedDict):
    aborted: str


class Conceded(TypedDict):
    game_id: str
    seat: str


# ---- tables (pods) ----


class SeatDeckChoice(TypedDict):
    __pydantic_config__ = _OPEN  # type: ignore[misc]
    kind: str
    deck_id: NotRequired[str]
    precon_id: NotRequired[str | None]
    ai_deck_id: NotRequired[str | None]
    bracket: NotRequired[int | None]
    label: NotRequired[str]


class TableSeat(TypedDict):
    seat: str
    kind: Literal["human", "ai", "cpu"]
    name: str
    ready: bool
    is_host: bool
    you: bool
    deck_label: str | None
    deck: SeatDeckChoice | None


class RulesView(TypedDict):
    """The table's rules (`models.TableRules`)."""

    free_mulligans: int
    starting_player: Literal["host", "toss", "roll", "random"]
    chat: bool
    cpu_speed: CpuSpeedName


class TableInvitee(TypedDict):
    user_id: str
    name: str


class OpenTable(TypedDict):
    """`tables.open_view`: an open table the caller may join without the
    code — the host invited them, follows them, or has played with them."""

    code: str
    host_name: str
    seats: list[str]
    size: int
    invited: bool


class TableView(TypedDict):
    """`tables.public_view`: what the join page sees. `invited` is the
    host's own list (empty for everyone else)."""

    table_id: str
    code: str
    status: Literal["open", "starting", "playing", "done"]
    visibility: Visibility
    size: int
    rules: RulesView
    seats: list[TableSeat]
    game_id: str | None
    you_are_host: bool
    invited: list[TableInvitee]
    can_start: str | None


class Tables(TypedDict):
    """The tables you sit at, and the open ones you may join without a code."""

    tables: list[TableView]
    joinable: list[OpenTable]


class TableStarted(TableView):
    game_id: str  # type: ignore[misc]


class TableWatch(TypedDict):
    game_id: str


class Invited(LinkRequest):
    invited: str


# ---- reports ----


class ReportNote(TypedDict):
    ts: float
    author: str
    text: str


ReportState = Literal["new", "in_progress", "closed"]


class _ReportFields(TypedDict):
    __pydantic_config__ = _OPEN  # type: ignore[misc]
    id: str
    ts: float
    game_id: str | None
    user_id: NotRequired[str]
    reporter: str
    seat: str | None
    category: str
    note: str
    expected: str
    cards: list[str]
    step: dict[str, Any]
    client: str
    state: ReportState
    ship: bool
    labels: list[str]
    external_ref: str
    notes: list[ReportNote]
    updated: float


class ProblemReport(_ReportFields):
    """A list row (`reports.summary`): the record without its payloads, the events counted."""

    events: int
    latest_note: ReportNote | None


class ProblemReportRecord(_ReportFields):
    """The full record (`ReportStore.load`): the record and the capture that reproduces the problem."""

    events: list[dict[str, Any]]
    pending: list[dict[str, Any]]
    provenance: dict[str, Any]
    console: list[str]
    history: list[dict[str, Any]]
    # The last entry of `notes` (`reports.latest_note`), as on a list row.
    latest_note: ReportNote | None
    # What made the game wait (engine perf records and their rollup); absent
    # on a report from before them or a game without any.
    perf: NotRequired[dict[str, Any]]


class ProblemReports(TypedDict):
    reports: list[ProblemReport]


class ProblemReportRecords(TypedDict):
    reports: list[ProblemReportRecord]


class ReportFiled(TypedDict):
    id: str
    game_id: str | None
    events: int
