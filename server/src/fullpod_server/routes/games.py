"""Games: history, event streams, creation, pause / resume / leave, and the
game websocket (docs/game-runtime.md, docs/api.md). The visibility and seat
helpers here are shared with tables and reports: `may_see` is the read
rule (participants, admitted spectators, anyone for a public game),
`may_touch` the act rule (participants only)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
import time
import weakref
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import TypeAdapter

from fullpod_server import board_delta, face_down, replay_cache
from fullpod_server import shapes as S
from fullpod_server.archive import FetchFailed
from fullpod_server.auth import OWNER_ID, Identity
from fullpod_server.deck_gen import as_engine_deck
from fullpod_server.decks import Deck, commander_error, to_dck, validate
from fullpod_server.deps import (
    Ident,
    Svc,
    check_budget,
    identity_of,
    require_llm,
    require_not_maintenance,
    resolve_cpu,
)
from fullpod_server.events import EventStream
from fullpod_server.features import llm_enabled
from fullpod_server.game import normalize_visibility
from fullpod_server.gameplan import needs_generation
from fullpod_server.history import (
    TURN_RE,
    game_filter,
    is_participant,
    page_games,
    resume_state,
    summarize_game,
)
from fullpod_server.models import CpuSpeed, GameCreate, SkipSeat, Visibility
from fullpod_server.oplog import log_event
from fullpod_server.read_gate import LIVE_TAIL_EVENTS, Reader, admit, encode_slot
from fullpod_server.routes.decks import own_deck
from fullpod_server.services import Services
from fullpod_server.social import hidden_games
from fullpod_server.usage import ledger

logger = logging.getLogger(__name__)
router = APIRouter()


# ---- who may see / touch a game ----


def person(ident: Identity) -> str:
    """Who is sitting at a table seat: the account."""
    return ident.user_id


def my_seat(game, ident: Identity | None) -> str | None:
    if ident is None:
        return None
    people = game.seat_people()
    me = person(ident)
    for seat, who in people.items():
        if who and who == me:
            return seat
    if not any(people.values()) and game.owner == ident.user_id:
        return "You"  # a game without seat people: its owner is the human (never "anyone" — #123)
    return None


def may_touch(game, ident: Identity | None) -> bool:
    """Act on a live game (pause, leave, answer, skip): the owner, whoever
    created it, and everyone seated. Watching is not touching. `None` is
    signed out — never touches anything."""
    if ident is None:
        return False
    return ident.is_owner or game.owner == ident.user_id or my_seat(game, ident) is not None


def may_see(game, ident: Identity | None) -> bool:
    """Read a live game (info, events, the socket as a spectator): the
    participants, the spectators its table's code admitted, and — when the
    game is public — anyone at all, signed in or not (docs/multiplayer-pods.md,
    docs/share-replays.md "Share links": a public game's replay is a link,
    not an account requirement)."""
    if game.visibility == "public":
        return True
    return may_touch(game, ident) or (ident is not None and ident.user_id in game.spectators)


def redact(event: dict, seat: str | None, human_seats: list[str]) -> dict | None:
    """Per-seat privacy on a live game's stream, for a viewer at `seat` (None
    = a spectator): your own board (with your hand) and your own decisions
    pass; another human's board keeps the table (public) but loses hands and
    the is_you flag — a whole board loses them (`board_delta.redact_board`)
    and a delta every change to them (`redact_delta`), so a spectator's fold
    is the redacted board at every seq — and its face-down cards' names, on
    the board and in its revealed piles (`face_down.hide`, #83: the seat's
    board is its own engine view, so a face-down card named there is one it
    controls), and what that seat looked at
    (`looked_at`, its own scry) is dropped; their decision.requested becomes a
    `decision.waiting {seat, kind, request_id}` marker — the options would
    name their hand. None for an event nobody else may see at all: the loop
    detector's banner, its `loop.detected` and the `loop.repeatable` after it
    name the card that seat keeps
    picking, which is as often as not a card in their hand
    (`game-runtime.md` "Decisions in play"), and a `private` message — "You
    look at: …" names cards in that seat's library (`seat_loop.say_looks`).
    That seat's "Repeat ×N" lines pass without the loop's labels
    (`public_repeat`, #126). The socket and the REST reads
    (`/events`, `/board`) apply the same rule, so scrubbing a live game back
    never shows a spectator more than watching it did. A finished game's
    record is read whole, as the replay always has (docs/share-replays.md);
    an unfinished one — running, paused, parked or crashed — goes through
    here for everyone but the box owner reading a game they don't sit at
    (`whole_record`, #111).

    Two things are hidden from every seat, your own included: the game's
    `seed` and `deck_hashes` on `game.created` / `game.resumed` (the engine
    shuffles from the seed, so with the decklists it is every library's
    order — the record keeps them, the resume reads them from disk, and a
    reader learns only `seeded`), and, for another human's seat, what its
    `decision.taken` picked: a tutor's, a search's or a mulligan's answer is
    labelled with the card it took, so the event keeps only its request id
    and `hidden` (#113). An AI seat's picks are hidden the same way (#123):
    an LLM pilot's `decision.taken` names the card it tutored, bottomed or
    put on top, and nothing on the event says which picks were public, so
    none is shown — what the AI did is in the engine's own lines. Its
    `ai.thought` (the pilot's reasoning, which can name its hand) and its
    `ai.gameplan` (the plan for a deck that may be a player's own, #126)
    are dropped for every seat until the game is finished, when the record
    is read whole."""
    if event.get("type") in ("game.created", "game.resumed") and (
        "seed" in (event.get("data") or {}) or "deck_hashes" in (event.get("data") or {})
    ):
        data = {k: v for k, v in event["data"].items() if k not in ("seed", "deck_hashes")}
        event = {**event, "data": {**data, "seeded": event["data"].get("seed") is not None}}
    ev_seat = event.get("seat")
    if ev_seat is None or ev_seat == seat:
        return event
    data = event.get("data") or {}
    if event.get("type") == "decision.taken":
        return {**event, "data": {"request_id": data.get("request_id"), "hidden": True}}
    if event.get("type") in ("ai.thought", "ai.gameplan"):
        return None
    if ev_seat not in human_seats:
        return event
    if event.get("type") in ("loop.detected", "loop.repeatable") or (
        event.get("type") == "engine.message" and (data.get("loop") or data.get("private"))
    ):
        return None
    if event.get("type") == "engine.message" and (data.get("repeat") or data.get("repeat_ended")):
        return {**event, "data": public_repeat(data)}
    if event.get("type") == "board.state":
        data = {k: v for k, v in data.items() if k != "looked_at"}
        if "revealed" in data:
            data["revealed"] = face_down.map_piles(data["revealed"], face_down.hide)
        if isinstance(data.get("board"), list):
            data["board"] = board_delta.redact_board(data["board"])
        if isinstance(data.get("board_delta"), dict):
            data["board_delta"] = board_delta.redact_delta(data["board_delta"])
        return {**event, "data": data}
    if event.get("type") == "decision.requested":
        return {
            **event,
            "type": "decision.waiting",
            "data": {"seat": ev_seat, "kind": data.get("kind"), "request_id": data.get("request_id")},
        }
    return event


def public_repeat(data: dict) -> dict:
    """Another seat's "Repeat ×N" lines without what the loop is: the round's
    step labels (`repeat.steps`) and the banner's label in the text name the
    card the seat keeps picking, as `loop.repeatable` and the banner do
    (#126). The count stays, and the text says the same without the label."""
    times = int(data.get("times") or (data.get("repeat") or {}).get("times") or 0)
    noun = "time" if times == 1 else "times"
    if data.get("repeat_ended"):
        done = int(data.get("done") or 0)
        text = f"Repeated a loop {times} {noun}" if done >= times else f"Repeated a loop {done} of {times} {noun}"
        out = {"text": text, "repeat_ended": True, "done": done, "times": times}
    else:
        out = {"text": f"Repeating a loop ×{times}", "repeat": {"times": times}}
    if "game_seq" in data:
        out["game_seq"] = data["game_seq"]
    return out


def whole_record(finished: bool, seat: str | None, ident: Identity | None) -> bool:
    """Is a game's record read whole, or through `redact` (#111)? Whole once
    it has a `game.finished` (a replay is the whole game), and for the box
    owner when they have no seat in it (the owner reads any record to
    reproduce a problem; at their own table they play by its rules). Not
    whether the game is running: a paused, parked or crashed game is
    resumed and played on, so it hides what a running one does."""
    return finished or (ident is not None and ident.is_owner and seat is None)


@dataclass
class InfoFold:
    """What the info read needs from a live stream, folded as it grows
    (#130): a viewer's 2 s poll asks the info read every fifth tick, and it
    scanned the whole stream each time. `seen` is how many events are in."""

    seen: int = 0
    created: dict = field(default_factory=dict)
    decks: dict = field(default_factory=dict)
    finished: dict | None = None
    turn: int = 0


def info_fold(stream: EventStream) -> InfoFold:
    """The stream's `InfoFold`, brought up to its last event."""
    fold = stream.derived.get("info")
    if fold is None:
        fold = stream.derived["info"] = InfoFold()
    for e in stream.snapshot(fold.seen):
        fold.seen += 1
        if e.type == "game.created" and not fold.created:
            fold.created = e.data
        elif e.type == "seat.joined":
            fold.decks[e.seat] = e.data.get("deck")
        elif e.type == "game.finished":
            fold.finished = e.data
        elif e.type == "engine.message":
            m = TURN_RE.match(str(e.data.get("text", "")))
            if m:
                fold.turn = int(m.group(1))
    return fold


def stream_finished(game) -> bool:
    """Does a game in the registry have its `game.finished` yet?"""
    return info_fold(game.stream).finished is not None


def record_seat(summary: dict, ident: Identity | None) -> str | None:
    """`my_seat` for a game that is on disk only (its `summarize_game`)."""
    if ident is None:
        return None
    people = summary.get("seat_people") or {}
    mine = next((seat for seat, who in people.items() if who and who == ident.user_id), None)
    if mine is None and not any(people.values()) and (summary.get("owner") or OWNER_ID) == ident.user_id:
        mine = "You"  # legacy games without seat people: the owner is the human
    return mine


def visible_events(events: list[dict], seat: str | None, humans: list[str], whole: bool) -> list[dict]:
    """A reader's view of a run of a game's events: as recorded, or redacted
    for `seat` (`whole_record` says which)."""
    if whole:
        return events
    return [r for e in events if (r := redact(e, seat, humans)) is not None]


def is_host(game, ident: Identity | None) -> bool:
    """The table's host (seat "You") or the owner: who may skip a seat, and
    who decides whether the game is public or private."""
    if ident is None:
        return False
    return ident.is_owner or game.owner == ident.user_id or my_seat(game, ident) == "You"


def history_visible(svc: Services, game_id: str, ident: Identity | None) -> dict:
    """A recorded game is visible to the owner, whoever created it, everyone
    who sat at it (a table's guests need their paused game), and — when it
    is public — anyone at all, signed in or not. A private game a stranger
    (or a signed-out viewer) asks for is 404, not 403: the id is not theirs
    to confirm.

    The record is read through `svc.game_dir`, so a finished game that is
    only in the bucket is fetched here, for whatever the caller reads next;
    it blocks on that fetch, so an async route asks `visible_record`."""
    # The index row answers "may this reader see it?" for a private game
    # without reading the record, or fetching it from the bucket (#132).
    row = svc.registry.index.get(game_id) if svc.registry.index is not None else None
    if (
        row is not None
        and row.get("summary") is not None
        and row.get("visibility") != "public"
        and (ident is None or (not ident.is_owner and ident.user_id not in (row.get("people") or [])))
    ):
        raise HTTPException(404, "unknown game")
    try:
        s = summarize_game(svc.game_dir(game_id))
    except FetchFailed as exc:
        log_event(logger, "game.fetch_failed", logging.WARNING, game_id=game_id, error=str(exc))
        raise HTTPException(503, "This game's record is in storage that isn't answering — try again shortly") from None
    if s is None:
        raise HTTPException(404, "unknown game")
    if s.get("visibility") == "public":
        return s
    if ident is None or (not ident.is_owner and not is_participant(s, ident.user_id)):
        raise HTTPException(404, "unknown game")
    return s


async def visible_record(svc: Services, game_id: str, ident: Identity | None) -> dict:
    """`history_visible` off the event loop (it may fetch from the bucket)."""
    return await asyncio.to_thread(history_visible, svc, game_id, ident)


def record_host(summary: dict, ident: Identity | None) -> bool:
    """`is_host` for a game that is on disk only."""
    return ident is not None and (ident.is_owner or (summary.get("owner") or OWNER_ID) == ident.user_id)


def load_events(svc: Services, game_id: str, since: int = 0) -> list[dict]:
    """A persisted stream (events with seq >= since), from the game's
    directory (`svc.game_dir`: fetched from the bucket when it is not here)."""
    path = svc.game_dir(game_id) / "events.jsonl"
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        with contextlib.suppress(ValueError):
            ev = json.loads(line)
            if int(ev.get("seq", 0)) >= since:
                out.append(ev)
    return out


def engine_dck(svc: Services, deck: Deck) -> str:
    """One of the player's decks as the engine takes it, or the 422 that says
    why it can't play — the same checks whichever seat it is for, yours or an
    AI opponent's (`docs/ai-opponents.md` "Your own deck as the opponent's")."""
    check = validate(deck, svc.cards)
    # Names the index can't resolve at all (a typo, or a flavor name from
    # a deck saved before we knew them) reach XMage as a placeholder
    # printing it rejects mid-launch. Stop here, with the names.
    missing = check.get("unresolved") or []
    if missing:
        raise HTTPException(
            422,
            f"{len(missing)} card name(s) in this deck aren't cards we know: "
            f"{', '.join(missing[:8])}{'…' if len(missing) > 8 else ''}. Check the spelling to play.",
        )
    bad = check.get("unsupported") or []
    if bad:
        raise HTTPException(
            422,
            f"The game engine doesn't have {len(bad)} card(s) in this deck yet: {', '.join(bad[:8])}{'…' if len(bad) > 8 else ''}. Swap them out to play.",
        )
    # Every game is Commander, so a deck with no commander would seat a
    # player with an empty command zone (the commander buried in the
    # library). Refuse it before the engine is asked to start.
    if why := commander_error(deck):
        raise HTTPException(422, why)
    return to_dck(deck, svc.cards)


async def resolve_ai_deck(
    svc: Services, spec: dict | None, *, rng: random.Random, cpu: bool, ident: Identity | None = None
) -> dict | None:
    """An AI seat's engine deck from its spec: one of the caller's own decks
    (`deck_id`, checked for ownership against `ident` — the list as it stands,
    with the gameplan it carries), a precon, a registry deck by id, a random
    registry deck of a bracket, or None — a random precon, picked by the
    driver. Both game-creation paths (`POST /api/games` and a table start) go
    through here so a missing id or an empty bracket is an error on both,
    never a silent random precon. Nothing here generates: a bracket serves a
    golden deck first, then one generated earlier, and an empty bracket is an
    error the lobby can act on (docs/golden-decks.md)."""
    spec = spec or {}
    deck: dict | None = None
    if spec.get("deck_id"):
        if ident is None:
            raise HTTPException(404, "deck not found")
        own = own_deck(svc, str(spec["deck_id"]), ident)
        deck = {
            "name": own.name,
            "strategy": "",
            "cards": [ln for ln in engine_dck(svc, own).splitlines() if ln and not ln.startswith("NAME:")],
            "deck_id": own.deck_id,
        }
        if own.gameplan:
            # The plan the player wrote or generated onto the deck: it wins
            # over the cache the way a golden deck's reviewed plan does, and
            # nothing is generated for the seat.
            deck["gameplan"] = own.gameplan
            deck["gameplan_hash"] = own.gameplan_hash
    elif spec.get("precon_id"):
        deck = svc.precons.get(spec["precon_id"], svc.cards.get)
        if deck is None:
            raise HTTPException(404, f"precon not found: {spec['precon_id']}")
    elif spec.get("ai_deck_id"):
        rec = svc.ai_deck(spec["ai_deck_id"])
        if rec is None:
            raise HTTPException(404, f"AI deck not found: {spec['ai_deck_id']}")
        deck = as_engine_deck(rec)
    elif spec.get("bracket"):
        bracket = int(spec["bracket"])
        rec = svc.golden.random_for_bracket(bracket, rng, svc.cards.get) or svc.ai_decks.random_for_bracket(
            bracket, rng
        )
        if rec is None:
            raise HTTPException(
                409,
                f"No opponent deck at bracket {bracket}: the golden registry has none yet. "
                "Pick a precon or another bracket.",
            )
        deck = as_engine_deck(rec)
    if cpu:
        # XMage's built-in AI pilots this seat: no LLM, no gameplan, no pilot process.
        deck = {**(deck or {}), "cpu": True}
    return deck


def new_plans(ai_decks: list[dict | None]) -> int:
    """How many of these AI seats the driver will generate a gameplan for
    (`gameplan.needs_generation`): a player's own deck with no plan written
    or cached. A precon's or golden deck's reviewed plan comes with it."""
    return sum(needs_generation(d) for d in ai_decks)


def gate_new_plans(svc: Services, payer: Identity, llm_seats: int, plans: int) -> None:
    """A game that will generate `plans` gameplans for its seats is gated as
    the deckbuilder's own gameplan button is, on the account that pays for
    the game: its balance must cover the seats and the plans (402), and each
    plan is one of its hourly generations (429). The plan is charged to it
    when the driver writes it (`XMageGame._prepare_gameplan`). Called after
    every other refusal, so a game that never starts never spends a count;
    the owner is uncapped by both."""
    if not plans:
        return
    check_budget(svc, payer, units=llm_seats, plans=plans)
    for _ in range(plans):
        svc.require_generation_room(payer, "gameplan")


# ---- routes ----


@router.get("/api/games")
async def recent_games(
    ident: Ident,
    svc: Svc,
    limit: int = 20,
    everyone: int = Query(0, alias="all"),
    cursor: str | None = None,
    q: str | None = None,
    result: str | None = None,
    fmt: str | None = Query(None, alias="format"),
    since: str | None = None,
    until: str | None = None,
    with_person: str | None = Query(None, alias="person"),
) -> S.Games:
    """Your games: the ones you created or sat at, newest first, a page at a
    time — `next` is the cursor of the page after this one, absent on the
    last. `?all=1` (owner only; ignored for anyone else) lists every game on
    the box. The filters (`history.game_filter`) narrow either listing: `q`
    a substring of a deck, a seat, the format, the result or the id;
    `result` one of won/lost/done/aborted/paused/live; `format` exact;
    `since`/`until` a day (UTC) or epoch seconds; `person` a participant."""
    live = {gid for gid, g in svc.registry.games.items() if g.task is None or not g.task.done()}
    person = None if (everyone and ident.is_owner) else ident.user_id
    spend = ledger().game_spend if llm_enabled() else None  # this page's games only, in the thread (#132)
    hidden = hidden_games(svc.users.get(ident.user_id)) if person else None  # your own rows say what you hid
    try:
        match = game_filter(q=q, result=result, format=fmt, since=since, until=until, person=with_person)
        games, next_cursor = await asyncio.to_thread(
            page_games,
            svc.registry.index,
            max(1, min(limit, 100)),
            live,
            person,
            spend,
            svc.engine_pin(),
            None,
            hidden,
            cursor=cursor,
            match=match,
            viewer=ident.user_id,
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {"games": games, "next": next_cursor}


def strip_boards(events: list[dict]) -> list[dict]:
    """The stream without its boards (`?boards=0`): each board.state keeps
    everything but the board or its delta (moves, stack, combat — what
    motion reads) and gains `board_ref`, the seq to fetch it whole by
    (`/board?at=`)."""
    out = []
    for e in events:
        data = e.get("data") or {}
        if e.get("type") == "board.state" and ("board" in data or "board_delta" in data):
            data = {k: v for k, v in data.items() if k not in ("board", "board_delta")}
            data["board_ref"] = e.get("seq")
            e = {**e, "data": data}
        out.append(e)
    return out


def reader_of(ident: Identity) -> Reader:
    """Who a signed-in read is charged to (`read_gate`): the account."""
    return Reader.account(ident)


async def game_events_data(
    game_id: str, ident: Identity | None, svc: Services, since: int, boards: int, reader: Reader
) -> dict | Response:
    """A game's events, live from memory or from disk, with the visibility
    rule. A finished game's first load (`since=0`) is the same for every
    reader (it is read whole), so it is encoded once and kept
    (`replay_cache`, #126). Anything longer than a live tail
    (`LIVE_TAIL_EVENTS`, #128) or read from disk goes through the read gate
    (`read_gate.admit`, #130) — charged to `reader`, seated or not, one at a
    time — and is read, redacted and encoded in a thread, in the encode slot."""
    since = max(0, since)
    game = svc.registry.get(game_id)
    if game is not None:
        if not may_see(game, ident):
            raise HTTPException(404, "unknown game")
        seat = my_seat(game, ident)
        humans = list(game.human_seats)
        finished = stream_finished(game)
        # Read here, with no await before the key: the key is the seq it ends at.
        since = min(since, game.stream.last_seq + 1)
        live = game.stream.snapshot(since)
        costly = len(live) > LIVE_TAIL_EVENTS
        gen: tuple | None = ("live", game.stream.last_seq, game.stream.last_ts) if finished else None
    else:
        s = await visible_record(svc, game_id, ident)
        seat = record_seat(s, ident)
        humans = list(s.get("human_seats") or ["You"])
        finished = bool(s["finished"])
        costly = True  # any read from disk reads the whole file
        gen = await asyncio.to_thread(_file_gen, svc, game_id) if finished else None
    key = (game_id, gen, bool(boards)) if gen is not None and since == 0 else None
    if key is not None and (hit := replay_cache.get(key)) is not None:
        return Response(hit, media_type="application/json")
    whole = whole_record(finished, seat, ident)

    def view(raw: list[dict]) -> dict:
        events = visible_events(raw, seat, humans, whole)
        if not boards:
            return {"events": strip_boards(events)}
        # Boards as deltas, a record from before #76 included: the replay folds
        # the one download (`board_delta.as_deltas`).
        return {"events": board_delta.as_deltas(events, since)}

    if not costly:
        # A live tail: a few events, on the loop.
        out = view(_as_dicts(live))
        if key is None:
            return out
        body = _GAME_EVENTS.dump_json(out)
    else:

        def encode() -> bytes:
            raw = _as_dicts(live) if game is not None else load_events(svc, game_id, since)
            return encode_events(view(raw)["events"])

        async with await admit(svc, reader, seated=seat is not None), encode_slot():
            body = await asyncio.to_thread(encode)
    if key is not None:
        replay_cache.put(key, body)
    return Response(body, media_type="application/json")


def _as_dicts(events: list) -> list[dict]:
    return [e.to_dict() for e in events]


_GAME_EVENTS = TypeAdapter(S.GameEvents)
_EVENT_LIST = TypeAdapter(list[S.GameEvent])

# Events per call of the encoder (#130): one `dump_json` is native code that
# holds the GIL for the whole call, so a long body is encoded a chunk at a
# time and the loop gets the GIL between chunks (a 12k-event body is ~25 ms
# in one call: the loop waited up to 14 ms on it, and 5 ms chunked).
ENCODE_CHUNK = 250


def encode_events(events: list[dict]) -> bytes:
    """`{"events": [...]}`, byte for byte what `_GAME_EVENTS.dump_json`
    makes, encoded `ENCODE_CHUNK` events per call."""
    parts = [_EVENT_LIST.dump_json(events[i : i + ENCODE_CHUNK])[1:-1] for i in range(0, len(events), ENCODE_CHUNK)]
    return b'{"events":[' + b",".join(parts) + b"]}"


def _file_gen(svc: Services, game_id: str) -> tuple:
    """What a recorded game's `events.jsonl` is right now (`replay_cache`):
    a rewrite renamed over it is a new inode even when it keeps the mtime."""
    st = (svc.game_dir(game_id) / "events.jsonl").stat()
    return ("file", st.st_ino, st.st_size, st.st_mtime_ns)


def last_seq_of(path: Path) -> int:
    """The seq of a record's last event, read back from the end of its file
    (#130): the info read's `last_seq` without reading the record. A line
    that doesn't parse (a write cut short) is skipped, as `load_events`
    skips it; -1 for a record with no event."""
    with open(path, "rb") as f:
        end = f.seek(0, 2)
        chunk = 8192
        while True:
            start = max(0, end - chunk)
            f.seek(start)
            lines = f.read(end - start).split(b"\n")
            for line in reversed(lines if start == 0 else lines[1:]):
                if not line.strip():
                    continue
                with contextlib.suppress(ValueError, TypeError, AttributeError):
                    return int(json.loads(line).get("seq", 0))
            if start == 0:
                return -1
            chunk *= 4


# Resumes an hour, per account (#132): each reads the whole record and
# starts an engine game.
RESUMES_PER_HOUR = 20

# How often a stopped game's visibility may change, per game (#132): each
# change rewrites its row from the whole record and uploads it again.
VISIBILITY_CHANGES_PER_HOUR = 12

_record_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()


def record_lock(game_id: str) -> asyncio.Lock:
    """The lock a write to a stopped game's record takes (`append_record_line`)."""
    lock = _record_locks.get(game_id)
    if lock is None:
        lock = _record_locks[game_id] = asyncio.Lock()
    return lock


def append_record_line(path: Path, type: str, data: dict) -> dict:
    """One event on the end of a stopped game's record, numbered after its
    last (`last_seq_of`), without reading the rest: what
    `EventStream.load(path).append` wrote, for the cost of the file's tail.
    The caller holds `record_lock`."""
    event = {"seq": last_seq_of(path) + 1, "ts": time.time(), "type": type, "data": data}
    cut = False
    with open(path, "rb") as f:
        if f.seek(0, 2):
            f.seek(-1, 2)
            cut = f.read(1) != b"\n"
    with open(path, "a", encoding="utf-8") as f:
        # A write cut short left a partial line: it stays one line, skipped by readers.
        f.write(("\n" if cut else "") + json.dumps(event, separators=(",", ":")) + "\n")
    return event


@router.get("/api/games/{game_id}/events")
async def game_events(game_id: str, ident: Ident, svc: Svc, since: int = 0, boards: int = 1) -> S.GameEvents:
    """The event stream of a game (for replays): live from memory, else from
    disk. `?since=<seq>` returns only events from that seq on (cheap resume);
    Boards are `board_delta`s to fold in order (docs/replay-notation.md
    "Boards are changesets"); `?boards=0` leaves them out (fetch one whole
    with /board?at=)."""
    return await game_events_data(game_id, ident, svc, since, boards, reader_of(ident))


async def game_board_data(game_id: str, at: int, ident: Identity | None, svc: Services, reader: Reader) -> dict:
    """The board of the board.state at `at`, whole: folded from the start of
    the stream (`board_delta.BoardIndex`, cached per game in memory), under
    the visibility rule a live game's reads apply. A fold of more than a
    live tail — a record on disk the cache doesn't hold, a live game the
    cache has fallen behind — is a costly read (`read_gate`, #130), folded
    in a thread; a board from a cached fold is free."""
    game = svc.registry.get(game_id)
    if game is not None:
        if not may_see(game, ident):
            raise HTTPException(404, "unknown game")
        seat_of_reader = my_seat(game, ident)
        humans = list(game.human_seats)
        whole = whole_record(stream_finished(game), seat_of_reader, ident)
        base = None
        if board_delta.unfolded(game_id, game.stream) > LIVE_TAIL_EVENTS:
            async with await admit(svc, reader, seated=seat_of_reader is not None), encode_slot():
                base = await asyncio.to_thread(board_delta.refold_stream, game_id, game.stream, game.stream.snapshot())
        hit = board_delta.index_for_stream(game_id, game.stream, base).board_at(at)
    else:
        s = await visible_record(svc, game_id, ident)
        seat_of_reader = record_seat(s, ident)
        humans = list(s.get("human_seats") or ["You"])
        whole = whole_record(s["finished"], seat_of_reader, ident)
        path = await asyncio.to_thread(lambda: svc.game_dir(game_id) / "events.jsonl")
        index = await asyncio.to_thread(board_delta.cached_file_index, game_id, path)
        if index is None:
            async with await admit(svc, reader, seated=seat_of_reader is not None), encode_slot():
                index = await asyncio.to_thread(board_delta.index_for_file, game_id, path)
        hit = index.board_at(at)
    if hit is None:
        raise HTTPException(404, "no board at that seq")
    seat, board = hit
    event: dict | None = {"seq": at, "type": "board.state", "seat": seat, "data": {"board": board}}
    if not whole:
        event = redact(event, seat_of_reader, humans)
    return {"seq": at, "seat": seat, "board": (event or {}).get("data", {}).get("board")}


@router.get("/api/games/{game_id}/board")
async def game_board(game_id: str, at: int, ident: Ident, svc: Svc) -> S.BoardAt:
    """The whole board of the board.state at seq `at` (a `board_ref`),
    folded from the stream's deltas."""
    return await game_board_data(game_id, at, ident, svc, reader_of(ident))


async def game_info_data(game_id: str, ident: Identity | None, svc: Services) -> dict:
    """What a client needs before (or instead of) reading the stream: seats
    and labels, which seat is mine, status, turn, last seq, who it waits on.
    Never a costly read (#130): a live game's from its `InfoFold`, a
    recorded one's from its kept summary (`summarize_game`) and the last
    line of its file — so a replay's info and events reads, sent together,
    never stand in each other's way at the read gate."""
    game = svc.registry.get(game_id)
    if game is not None:
        if not may_see(game, ident):
            raise HTTPException(404, "unknown game")
        fold = info_fold(game.stream)
        created, finished = fold.created, fold.finished
        labels = created.get("seat_labels") or {}
        return {
            "game_id": game_id,
            "live": game.running,
            # The record decides: `game.finished` is on the stream a moment
            # before the driver task unwinds and `running` drops.
            "status": (
                "running"
                if game.running and finished is None
                else ("aborted" if (finished or {}).get("aborted") else "finished")
            ),
            "resume": resume_state(
                {"finished": finished is not None, "aborted": bool((finished or {}).get("aborted"))},
                game.running,
                svc.engine_pin(),
            ),
            "format": created.get("format"),
            "seats": [
                {"seat": s, "label": labels.get(s, s), "deck": fold.decks.get(s), "human": s in game.human_seats}
                for s in (created.get("players") or game.human_seats)
            ],
            "human_seats": list(game.human_seats),
            "my_seat": my_seat(game, ident),
            "visibility": game.visibility,
            "can_host": is_host(game, ident),
            "turn": fold.turn,
            "last_seq": game.stream.last_seq,
            "waiting_on": sorted(set(game.router._seats.values())),
            "result": (finished or {}).get("result"),
            "winner": (finished or {}).get("winner"),
        }
    s = await visible_record(svc, game_id, ident)
    mine = record_seat(s, ident)
    last_seq = await asyncio.to_thread(lambda: last_seq_of(svc.game_dir(game_id) / "events.jsonl"))
    humans = s.get("human_seats") or ["You"]
    return {
        "game_id": game_id,
        "live": False,
        "status": "aborted" if s["aborted"] else ("finished" if s["finished"] else "paused"),
        "resume": resume_state(s, False, svc.engine_pin()),
        "format": s.get("format"),
        "seats": [{**seat, "human": seat["seat"] in humans} for seat in s["seats"]],
        "human_seats": humans,
        "my_seat": mine,
        "visibility": s["visibility"],
        "can_host": record_host(s, ident),
        "turn": s["turns"],
        "last_seq": last_seq,
        "waiting_on": [],
        "result": s.get("result"),
        "winner": s.get("winner"),
    }


@router.get("/api/games/{game_id}")
async def game_info(game_id: str, ident: Ident, svc: Svc) -> S.GameInfo:
    return await game_info_data(game_id, ident, svc)


@router.post("/api/games/{game_id}/visibility")
async def set_visibility(game_id: str, body: Visibility, ident: Ident, svc: Svc) -> S.GameVisibility:
    """The host makes a game public or private, live or from History. Live:
    recorded on the stream (`game.visibility`) and its table follows; on
    disk: appended to the record the same way."""
    visibility = normalize_visibility(body.visibility, "")
    if not visibility:
        raise HTTPException(400, "visibility is public or private")
    game = svc.registry.get(game_id)
    if game is not None:
        if not may_see(game, ident):
            raise HTTPException(404, "unknown game")
        if not is_host(game, ident):
            raise HTTPException(403, "only the host changes who can watch")
        await game.set_visibility(visibility, by=ident.user_id)
    else:
        s = await visible_record(svc, game_id, ident)
        if not record_host(s, ident):
            raise HTTPException(403, "only the host changes who can watch")
        if s["visibility"] != visibility:
            # A write to a stopped game: one line on its record, then its row
            # is rewritten (a new gen) and the bucket's copy uploaded again.
            # The rewrite summarizes the whole record, so it is a costly read
            # (#132): limited per game, admitted like one and done in the
            # encode slot. The line is appended without loading the record,
            # under the game's own lock so two flips never share a seq.
            async with await admit(svc, reader_of(ident), seated=True):
                if not ident.is_owner and await asyncio.to_thread(
                    svc.links.limited, f"visibility:{game_id}", VISIBILITY_CHANGES_PER_HOUR, 3600
                ):
                    raise HTTPException(429, "This game's visibility changed too often this hour — try again later")
                path = await asyncio.to_thread(lambda: svc.game_dir(game_id) / "events.jsonl")
                async with record_lock(game_id):
                    await asyncio.to_thread(
                        append_record_line, path, "game.visibility", {"visibility": visibility, "by": ident.user_id}
                    )
                async with encode_slot():
                    await svc.registry.reindex(game_id)
    table = svc.tables.by_game(game_id)
    if table is not None and table.get("visibility") != visibility:
        svc.tables.set_visibility(table, None, visibility)
    return {"game_id": game_id, "visibility": visibility}


@router.post("/api/games/{game_id}/cpu-speed")
async def set_cpu_speed(game_id: str, body: CpuSpeed, ident: Ident, svc: Svc) -> S.GameCpuSpeed:
    """The host changes how long the table's XMage-AI seats think, mid-game
    (docs/ai-opponents.md "CPU speed"): `set {seat, max_think_secs}` on every
    CPU seat, from each one's next think, and `rules.changed` on the stream,
    which a resume re-applies. A live game only: a paused one takes its
    speed from the record and can be changed again once it is back."""
    game = svc.registry.get(game_id)
    if game is None or not may_see(game, ident):
        raise HTTPException(404, "unknown game")
    if not is_host(game, ident):
        raise HTTPException(403, "only the host changes the CPU speed")
    if not game.running:
        raise HTTPException(409, "this game isn't running")
    labels = next((e.data.get("seat_labels", {}) for e in game.stream.snapshot() if e.type == "game.created"), {})
    seats = await game.set_cpu_speed(body.cpu_speed, by=ident.user_id, label=labels.get(my_seat(game, ident) or ""))
    return {"game_id": game_id, "cpu_speed": body.cpu_speed, "seats": seats}


def llm_seats_on_resume(summary: dict, opponent: str | None) -> int:
    """How many AI seats an LLM pilot plays once this record is resumed:
    every AI seat with `?opponent=llm`, else the ones that were never
    XMage's CPU plus the ones an earlier resume handed over (`cpu_to_llm`) —
    the rule `GameRegistry.resume` seats them by."""
    ai = [s["seat"] for s in summary.get("seats") or [] if str(s.get("seat", "")).startswith("AI-")]
    if opponent == "llm":
        return len(ai)
    cpu = set(summary.get("cpu_seats") or []) - set(summary.get("cpu_to_llm") or [])
    return sum(seat not in cpu for seat in ai)


def resume_payer(svc: Services, summary: dict, ident: Identity) -> Identity:
    """Whose account a resumed game's LLM seats spend: the creator's, who
    chose them, whichever of the game's people resumes it — a table's guest
    picking the host's pod back up after a promotion pays nothing
    (docs/credits.md "Who pays")."""
    creator = summary.get("owner") or OWNER_ID
    if creator == ident.user_id:
        return ident
    user = svc.users.get(creator)
    if user is None:
        raise HTTPException(409, "this game's LLM seats belong to an account that no longer exists")
    return identity_of(user)


@router.post("/api/games/{game_id}/resume")
async def resume_game(game_id: str, ident: Ident, svc: Svc, opponent: str | None = None) -> S.GameResumed:
    """Continue a paused game (docs/save-resume.md). Only the game's own
    people may — the owner, its creator, anyone seated at it — and anyone
    else gets the 404 a private game gives a stranger: a public game is
    there to be watched, not restarted. Refused, with the reason, unless the
    resume model says resumable. `?opponent=llm` hands an XMage-AI seat to
    an LLM pilot at a saved-board resume ("Snapshots"); only the creator may
    ask, because the creator's credit pays for it. Whenever the resumed game
    seats an LLM pilot, the creator's account is gated exactly as a new game
    is (`require_llm`, `check_budget` per LLM seat).
    Other games may be
    running: each seeded game has its own generator on the engine. A board
    that picks itself up after a promotion (docs/game-runtime.md "A promotion
    parks live games") asks while the new box's engine is still booting, so
    this holds the request for the engine exactly as a game start does — and
    asks again on the far side of the wait, so the second seat of a table
    resuming through the same boot gets the rejoin 409."""

    def refuse_unless_resumable() -> dict:
        if svc.registry.get(game_id) is not None:
            raise HTTPException(409, "this game is already running — rejoin it")
        summary = history_visible(svc, game_id, ident)
        if not ident.is_owner and not is_participant(summary, ident.user_id):
            raise HTTPException(404, "unknown game")
        state = resume_state(summary, False, svc.engine_pin())
        if not state["resumable"]:
            raise HTTPException(409, state["why"])
        return summary

    # Off the loop the first time: the record may come from the bucket.
    await asyncio.to_thread(refuse_unless_resumable)
    # Warming is a wait, down is a 503 with the reason; either way the
    # registry's "the engine is not running" assertion never becomes a 500.
    await svc.await_engine()
    # Every seat of a table recovers for itself, so the wait is where a
    # second seat catches up with the first: ask again, so the late one
    # rejoins the game the first one started instead of rotating its record
    # aside under it (and again below, after the last wait).
    summary = refuse_unless_resumable()
    if opponent is not None and opponent != "llm":
        raise HTTPException(422, "opponent must be llm")
    if opponent == "llm" and not llm_enabled():
        raise HTTPException(409, "no LLM provider is configured — the CPU keeps its seat")
    if opponent == "llm" and (summary.get("owner") or OWNER_ID) != ident.user_id:
        raise HTTPException(403, "only the player who started this game can hand the CPU's seat to an LLM pilot")
    payer = None
    if units := llm_seats_on_resume(summary, opponent):
        payer = resume_payer(svc, summary, ident)
        require_llm(payer)
        check_budget(svc, payer, units=units)  # priced per LLM seat, like a new game (docs/credits.md)
    svc.require_room(ident, new=False)
    # A resume reads the whole record and starts an engine game: an account
    # resumes at most `RESUMES_PER_HOUR` an hour (#132; pausing and resuming
    # in a loop was free). A second seat's resume of the same game, arriving
    # while this one prepares, waits for it and is told to rejoin.
    if (
        not ident.is_owner
        and not svc.registry.resuming(game_id)
        and await asyncio.to_thread(svc.links.limited, f"resume:{ident.user_id}", RESUMES_PER_HOUR, 3600)
    ):
        raise HTTPException(429, f"That's {RESUMES_PER_HOUR} resumes this hour — try again later")
    if payer is not None:
        # A seat handed from XMage's CPU to an LLM pilot has no plan on the
        # record: on a deck of the creator's own with none cached, the driver
        # generates one. Counting them reads the whole record, so it comes
        # after every refusal that needs no record (#134), in a thread
        # holding the encode slot, as the resume's own read does.
        async with encode_slot():
            plans = await asyncio.to_thread(svc.registry.plans_on_resume, game_id, opponent)
        gate_new_plans(svc, payer, units, plans)
    if svc.registry.get(game_id) is not None:
        raise HTTPException(409, "this game is already running — rejoin it")
    try:
        game = await svc.registry.resume_off_loop(game_id, opponent=opponent, engine_pin=svc.engine_pin())
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(500, f"couldn't resume: {exc}") from exc
    return {"game_id": game_id, "replaying": game.resume_total, "from_snapshot": game.from_snapshot}


@router.delete("/api/games/{game_id}/history")
async def delete_history(game_id: str, ident: Ident, svc: Svc) -> S.Deleted:
    """Delete a finished or parked game everywhere. Only its host (the
    creator) or the owner may: anyone else — a stranger at a public game, a
    table's guest — gets 404, as for a game they cannot see. A guest who
    wants it out of their own history hides it (`POST /api/games/{id}/hide`)."""
    if svc.registry.get(game_id) is not None:
        raise HTTPException(409, "game is still running — leave it first")
    if not record_host(await visible_record(svc, game_id, ident), ident):
        raise HTTPException(404, "unknown game")
    # A reported game's directory is the reproduction (the full stream,
    # the engine record); it stays until the report is closed.
    if await asyncio.to_thread(svc.reports.has_open, game_id):
        raise HTTPException(409, "this game has an open problem report — its logs are kept until it is closed")
    # Everywhere: the bucket's copy, this machine's and the index row.
    deleted = await asyncio.to_thread(svc.registry.delete, game_id)
    return {"deleted": deleted}


@router.post("/api/games")
async def create_game(ident: Ident, svc: Svc, config: GameCreate | None = None) -> S.GameCreated:
    cfg = config or GameCreate()
    await svc.await_engine()
    # The config names each seat explicitly (the wizard sends cpu true/false);
    # resolve_cpu refuses an LLM seat this account may not have.
    cpu_seats = [resolve_cpu(ident, o.cpu) for o in cfg.opponents]
    if not all(cpu_seats):
        check_budget(svc, ident, units=cpu_seats.count(False))  # priced per LLM seat (docs/credits.md)
    else:
        require_not_maintenance(svc)

    # Your seat: one of your decks, a bundled precon, or a random precon.
    deck_dck: str | None = None
    deck_name: str | None = None
    seat = cfg.seat
    if seat.deck_id:
        deck = own_deck(svc, seat.deck_id, ident)
        deck_dck = engine_dck(svc, deck)
        deck_name = deck.name
    elif seat.precon_id:
        precon = svc.precons.get(seat.precon_id, svc.cards.get)
        if precon is None:
            raise HTTPException(404, "precon not found")
        deck_dck = "\n".join(precon["cards"]) + "\n"
        deck_name = precon["name"]
    elif seat.ai_deck_id:
        # You pilot a generated deck yourself — the deck view's "Play"
        # (docs/decks.md "Opening a deck read-only").
        record = svc.ai_deck(seat.ai_deck_id)
        if record is None:
            raise HTTPException(404, f"AI deck not found: {seat.ai_deck_id}")
        deck_dck = "\n".join(as_engine_deck(record)["cards"]) + "\n"
        deck_name = record["name"]

    rng = random.Random()
    ai_decks = [
        await resolve_ai_deck(svc, o.model_dump(), rng=rng, cpu=cpu, ident=ident)
        for o, cpu in zip(cfg.opponents, cpu_seats, strict=True)
    ]

    plans = await asyncio.to_thread(new_plans, ai_decks)
    svc.require_room(ident)
    gate_new_plans(svc, ident, cpu_seats.count(False), plans)
    game = svc.registry.create(
        human_deck_dck=deck_dck,
        human_deck_name=deck_name,
        human_deck_ref={
            k: v
            for k, v in (("deck_id", seat.deck_id), ("precon_id", seat.precon_id), ("ai_deck_id", seat.ai_deck_id))
            if v
        },
        ai_decks=ai_decks,
        player_name=cfg.player_name or (ident.name or None),
        owner=ident.user_id,
        host_person=person(ident),
        visibility=cfg.visibility,
        rules=cfg.rules.model_dump(),
        host_mats=(svc.users.get(ident.user_id) or {}).get("mats"),
    )
    return {"game_id": game.game_id, "ai_decks": [(d or {}).get("name") for d in ai_decks]}


@router.post("/api/games/{game_id}/pause")
async def pause_game(game_id: str, ident: Ident, svc: Svc) -> S.GamePaused:
    """Pause = park (docs/save-resume.md): stop the processes, keep the
    record, come back with Resume. A game that can't be resumed is left
    (ended) instead; the response says which and why."""
    game = svc.registry.get(game_id)
    if game is None or not may_touch(game, ident):
        raise HTTPException(404, "unknown game")
    return {"game_id": game_id, **(await svc.registry.pause(game_id))}


@router.post("/api/games/{game_id}/skip")
async def skip_seat(game_id: str, body: SkipSeat, ident: Ident, svc: Svc) -> S.Skipped:
    """The host skips a present-but-idle player's decision: answered with the
    safe default (pass / no blocks; Deny for undo consent), the same path the
    disconnect grace uses. Only a decision the seat has sat on for the idle
    threshold (`FULLPOD_IDLE_SEAT_S`) — the server's check, not the
    client's: a seat with nothing that old pending is 409, so a host can't
    answer a guest's question the moment it is asked. Says so on the stream
    so the table knows it wasn't the player."""
    game = svc.registry.get(game_id)
    if game is None or not may_see(game, ident):
        raise HTTPException(404, "unknown game")
    if not is_host(game, ident):
        raise HTTPException(403, "only the host skips a seat")
    if body.seat not in game.human_seats or body.seat == my_seat(game, ident):
        raise HTTPException(400, "skip names another human seat")
    answered = game.skip(body.seat, idle_for=svc.idle_seat_s)
    if not answered and game.router.pending_for(body.seat):
        raise HTTPException(409, "that seat hasn't been idle long enough to skip")
    if answered:
        labels = next((e.data.get("seat_labels", {}) for e in game.stream.snapshot() if e.type == "game.created"), {})
        await game.stream.append(
            "engine.message", {"text": f"{labels.get(body.seat, body.seat)}'s decision was skipped by the host"}
        )
    return {"skipped": answered}


@router.post("/api/games/{game_id}/concede")
async def concede_game(game_id: str, ident: Ident, svc: Svc) -> S.Conceded:
    """Give up your seat: the engine records the loss and the game ends
    (solo) or goes on for the rest of the table (docs/game-runtime.md
    "Leaving and conceding"). Seated players only — watching isn't playing.
    Leaving is different: close the tab or go back to the lobby, and the
    seat is yours to rejoin from History."""
    game = svc.registry.get(game_id)
    if game is None or not may_see(game, ident):
        raise HTTPException(404, "unknown game")
    seat = my_seat(game, ident)
    if seat is None:
        raise HTTPException(403, "only a seated player concedes")
    if not await game.concede(seat):
        raise HTTPException(409, "this game can't be conceded (not running, or no engine behind it)")
    return {"game_id": game_id, "seat": seat}


@router.delete("/api/games/{game_id}")
async def abort_game(game_id: str, ident: Ident, svc: Svc) -> S.Aborted:
    """End the game for everyone, with no result: kills the AI pilots and
    the engine's game. The headless client's `--leave` and the owner's
    tools; the browser's Leave doesn't call it any more (the seat is kept
    for a rejoin) and its Concede is the route above."""
    game = svc.registry.get(game_id)
    if game is None or not may_touch(game, ident):
        raise HTTPException(404, "unknown game")
    await svc.registry.abort(game_id)
    return {"aborted": game_id}
