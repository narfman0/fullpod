"""Games: history, event streams, creation, pause / resume / leave, and the
game websocket (docs/game-runtime.md, docs/api.md). The visibility and seat
helpers here are shared with tables and reports: `may_see` is the read
rule (participants, admitted spectators, anyone for a public game),
`may_touch` the act rule (participants only)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import random

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from fullpod_server import reports as rp
from fullpod_server.auth import OWNER_ID, Identity
from fullpod_server.deck_gen import as_engine_deck, generate_ai_deck
from fullpod_server.decks import to_dck, validate
from fullpod_server.deps import (
    Ident,
    Svc,
    check_budget,
    identity_or_none,
    require_not_maintenance,
    resolve_cpu,
    ws_services,
)
from fullpod_server.events import EventStream
from fullpod_server.features import llm_enabled
from fullpod_server.game import normalize_visibility
from fullpod_server.game_config import normalize_game_config
from fullpod_server.history import (
    TURN_RE,
    delete_game_dir,
    is_participant,
    list_games,
    resume_state,
    spend_by_game,
    summarize_game,
)
from fullpod_server.models import SkipSeat, Visibility
from fullpod_server.routes.decks import api_key, own_deck
from fullpod_server.services import Services
from fullpod_server.usage import ledger

router = APIRouter()


# ---- who may see / touch a game ----


def person(ident: Identity) -> str:
    """Who is sitting at a table seat: the account."""
    return ident.user_id


def my_seat(game, ident: Identity) -> str | None:
    people = game.seat_people()
    me = person(ident)
    for seat, who in people.items():
        if who and who == me:
            return seat
    if not any(people.values()) and game.owner in (None, ident.user_id):
        return "You"  # legacy games without seat people: the owner is the human
    return None


def may_touch(game, ident: Identity) -> bool:
    """Act on a live game (pause, leave, answer, skip): the owner, whoever
    created it, and everyone seated. Watching is not touching."""
    return ident.is_owner or game.owner in (None, ident.user_id) or my_seat(game, ident) is not None


def may_see(game, ident: Identity) -> bool:
    """Read a live game (info, events, the socket as a spectator): the
    participants, the spectators its table's code admitted, and — when the
    game is public — anyone signed in (docs/multiplayer-pods.md)."""
    return may_touch(game, ident) or ident.user_id in game.spectators or game.visibility == "public"


def is_host(game, ident: Identity) -> bool:
    """The table's host (seat "You") or the owner: who may skip a seat, and
    who decides whether the game is public or private."""
    return ident.is_owner or game.owner == ident.user_id or my_seat(game, ident) == "You"


def history_visible(svc: Services, game_id: str, ident: Identity) -> dict:
    """A recorded game is visible to the owner, whoever created it, everyone
    who sat at it (a table's guests need their paused game), and — when it
    is public — anyone signed in. A private game a stranger asks for is
    404, not 403: the id is not theirs to confirm."""
    s = summarize_game(svc.data_dir / game_id)
    if s is None:
        raise HTTPException(404, "unknown game")
    if not ident.is_owner and not is_participant(s, ident.user_id) and s.get("visibility") != "public":
        raise HTTPException(404, "unknown game")
    return s


def record_host(summary: dict, ident: Identity) -> bool:
    """`is_host` for a game that is on disk only."""
    return ident.is_owner or (summary.get("owner") or OWNER_ID) == ident.user_id


def load_events(svc: Services, game_id: str, since: int = 0) -> list[dict]:
    """A persisted stream from disk (events with seq >= since)."""
    path = svc.data_dir / game_id / "events.jsonl"
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        with contextlib.suppress(ValueError):
            ev = json.loads(line)
            if int(ev.get("seq", 0)) >= since:
                out.append(ev)
    return out


async def resolve_ai_deck(svc: Services, spec: dict | None, *, rng: random.Random, cpu: bool) -> dict | None:
    """An AI seat's engine deck from its spec: a precon, a registry deck, a
    random registry deck of a bracket (generated when that bracket is empty),
    or None — a random precon, picked by the driver. Both game-creation paths
    (`POST /api/games` and a table start) go through here so a missing id or
    an empty bracket is an error on both, never a silent random precon."""
    spec = spec or {}
    deck: dict | None = None
    if spec.get("precon_id"):
        deck = svc.precons.get(spec["precon_id"], svc.cards.get)
        if deck is None:
            raise HTTPException(404, f"precon not found: {spec['precon_id']}")
    elif spec.get("ai_deck_id"):
        rec = svc.ai_decks.get(spec["ai_deck_id"])
        if rec is None:
            raise HTTPException(404, f"AI deck not found: {spec['ai_deck_id']}")
        deck = as_engine_deck(rec)
    elif spec.get("bracket"):
        bracket = int(spec["bracket"])
        rec = svc.ai_decks.random_for_bracket(bracket, rng)
        if rec is None:
            if not llm_enabled():
                raise HTTPException(
                    503, f"no generated deck at bracket {bracket} and generation is disabled (no ANTHROPIC_API_KEY)"
                )
            rec = await asyncio.to_thread(generate_ai_deck, svc.cards, bracket, api_key=api_key(), store=svc.ai_decks)
        deck = as_engine_deck(rec)
    if cpu:
        # XMage's built-in AI pilots this seat: no LLM, no gameplan, no pilot process.
        deck = {**(deck or {}), "cpu": True}
    return deck


# ---- routes ----


@router.get("/api/games")
async def recent_games(ident: Ident, svc: Svc, limit: int = 20, everyone: int = Query(0, alias="all")) -> JSONResponse:
    """Your games: the ones you created or sat at, newest first. `?all=1`
    (owner only; ignored for anyone else) lists every game on the box."""
    live = {gid for gid, g in svc.registry.games.items() if g.task is None or not g.task.done()}
    person = None if (everyone and ident.is_owner) else ident.user_id
    spend = spend_by_game(ledger().rows()) if llm_enabled() else {}
    games = await asyncio.to_thread(
        list_games, svc.data_dir, max(1, min(limit, 100)), live, person, spend, svc.engine_pin()
    )
    return JSONResponse({"games": games})


def strip_boards(events: list[dict]) -> list[dict]:
    """Boards are 85–97 % of a game's stream (docs/replay-notation.md); a
    replay only needs one at a time. Each board.state keeps everything but
    the board itself (moves, stack, combat — what motion reads) and gains
    `board_ref`, the seq to fetch it by."""
    out = []
    for e in events:
        if e.get("type") == "board.state" and "board" in (e.get("data") or {}):
            data = {k: v for k, v in e["data"].items() if k != "board"}
            data["board_ref"] = e.get("seq")
            e = {**e, "data": data}
        out.append(e)
    return out


async def _events_for(svc: Services, game_id: str, ident: Identity, since: int = 0) -> list[dict]:
    """A game's events, live from memory or from disk, with the visibility rule."""
    game = svc.registry.get(game_id)
    if game is not None:
        if not may_see(game, ident):
            raise HTTPException(404, "unknown game")
        return [e.to_dict() for e in game.stream.snapshot(max(0, since))]
    history_visible(svc, game_id, ident)
    return await asyncio.to_thread(load_events, svc, game_id, max(0, since))


@router.get("/api/games/{game_id}/events")
async def game_events(game_id: str, ident: Ident, svc: Svc, since: int = 0, boards: int = 1) -> JSONResponse:
    """The event stream of a game (for replays): live from memory, else from
    disk. `?since=<seq>` returns only events from that seq on (cheap resume);
    `?boards=0` leaves the board payloads out (fetch one with /board?at=)."""
    events = await _events_for(svc, game_id, ident, since)
    return JSONResponse({"events": strip_boards(events) if not boards else events})


@router.get("/api/games/{game_id}/board")
async def game_board(game_id: str, at: int, ident: Ident, svc: Svc) -> JSONResponse:
    """One keyframe: the board.state event with seq `at` (from a `board_ref`)."""
    for e in await _events_for(svc, game_id, ident, at):
        if e.get("seq") == at and e.get("type") == "board.state":
            return JSONResponse({"seq": at, "seat": e.get("seat"), "board": (e.get("data") or {}).get("board")})
        if e.get("seq", 0) > at:
            break
    raise HTTPException(404, "no board at that seq")


@router.get("/api/games/{game_id}")
async def game_info(game_id: str, ident: Ident, svc: Svc) -> JSONResponse:
    """What a client needs before (or instead of) reading the stream: seats
    and labels, which seat is mine, status, turn, last seq, who it waits on."""
    game = svc.registry.get(game_id)
    if game is not None:
        if not may_see(game, ident):
            raise HTTPException(404, "unknown game")
        events = game.stream.snapshot()
        created = next((e.data for e in events if e.type == "game.created"), {})
        decks = {e.seat: e.data.get("deck") for e in events if e.type == "seat.joined"}
        finished = next((e.data for e in reversed(events) if e.type == "game.finished"), None)
        labels = created.get("seat_labels") or {}
        turn = 0
        for e in reversed(events):
            if e.type == "engine.message":
                m = TURN_RE.match(str(e.data.get("text", "")))
                if m:
                    turn = int(m.group(1))
                    break
        return JSONResponse(
            {
                "game_id": game_id,
                "live": game.running,
                "status": "running" if game.running else ("aborted" if (finished or {}).get("aborted") else "finished"),
                "resume": resume_state(
                    {"finished": finished is not None, "aborted": bool((finished or {}).get("aborted"))},
                    game.running,
                    svc.engine_pin(),
                ),
                "format": created.get("format"),
                "seats": [
                    {"seat": s, "label": labels.get(s, s), "deck": decks.get(s), "human": s in game.human_seats}
                    for s in (created.get("players") or game.human_seats)
                ],
                "human_seats": list(game.human_seats),
                "my_seat": my_seat(game, ident),
                "visibility": game.visibility,
                "can_host": is_host(game, ident),
                "turn": turn,
                "last_seq": events[-1].seq if events else -1,
                "waiting_on": sorted(set(game.router._seats.values())),
                "result": (finished or {}).get("result"),
                "winner": (finished or {}).get("winner"),
            }
        )
    s = history_visible(svc, game_id, ident)
    events = await asyncio.to_thread(load_events, svc, game_id)
    created = next((e["data"] for e in events if e["type"] == "game.created"), {})
    people = created.get("seat_people") or {}
    humans = created.get("human_seats") or ["You"]
    mine = next((seat for seat, who in people.items() if who == ident.user_id), None)
    if mine is None and not people and (s.get("owner") or OWNER_ID) == ident.user_id:
        mine = "You"
    return JSONResponse(
        {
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
            "last_seq": events[-1]["seq"] if events else -1,
            "waiting_on": [],
            "result": s.get("result"),
            "winner": s.get("winner"),
        }
    )


@router.post("/api/games/{game_id}/visibility")
async def set_visibility(game_id: str, body: Visibility, ident: Ident, svc: Svc) -> JSONResponse:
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
        s = history_visible(svc, game_id, ident)
        if not record_host(s, ident):
            raise HTTPException(403, "only the host changes who can watch")
        if s["visibility"] != visibility:
            stream = await asyncio.to_thread(EventStream.load, svc.data_dir / game_id / "events.jsonl")
            await stream.append("game.visibility", {"visibility": visibility, "by": ident.user_id})
    table = svc.tables.by_game(game_id)
    if table is not None and table.get("visibility") != visibility:
        svc.tables.set_visibility(table, None, visibility)
    return JSONResponse({"game_id": game_id, "visibility": visibility})


@router.post("/api/games/{game_id}/resume")
async def resume_game(game_id: str, ident: Ident, svc: Svc) -> JSONResponse:
    """Continue a paused game (docs/save-resume.md). Refused, with the
    reason, unless the resume model says resumable; the engine has to be
    idle (one RNG per JVM: a concurrent game would break the replay)."""
    if svc.registry.get(game_id) is not None:
        raise HTTPException(409, "this game is already running — rejoin it")
    s = history_visible(svc, game_id, ident)
    state = resume_state(s, False, svc.engine_pin())
    if not state["resumable"]:
        raise HTTPException(409, state["why"])
    if svc.registry.running():
        raise HTTPException(409, "another game is running — resume needs the engine to itself; try again when it ends")
    try:
        game = svc.registry.resume(game_id)
    except Exception as exc:
        raise HTTPException(500, f"couldn't resume: {exc}") from exc
    return JSONResponse({"game_id": game_id, "replaying": game.resume_total})


@router.delete("/api/games/{game_id}/history")
async def delete_history(game_id: str, ident: Ident, svc: Svc) -> JSONResponse:
    if svc.registry.get(game_id) is not None:
        raise HTTPException(409, "game is still running — leave it first")
    history_visible(svc, game_id, ident)
    # A reported game's directory is the reproduction (the full stream,
    # the engine record); it stays until the report is closed.
    if game_id in await asyncio.to_thread(rp.open_report_games, svc.data_dir):
        raise HTTPException(409, "this game has an open problem report — its logs are kept until it is closed")
    return JSONResponse({"deleted": await asyncio.to_thread(delete_game_dir, svc.data_dir, game_id)})


@router.post("/api/games")
async def create_game(ident: Ident, svc: Svc, config: dict | None = None) -> JSONResponse:
    try:
        cfg = normalize_game_config(config)
    except AssertionError as exc:
        raise HTTPException(400, str(exc)) from exc
    await svc.await_engine()
    # The config names each seat explicitly (the wizard sends cpu true/false);
    # resolve_cpu refuses an LLM seat this account may not have.
    cpu_seats = [resolve_cpu(ident, bool(o.get("cpu"))) for o in cfg["opponents"]]
    if not all(cpu_seats):
        check_budget(svc, ident)
    else:
        require_not_maintenance(svc)

    # Your seat: one of your decks, a bundled precon, or a random precon.
    deck_dck: str | None = None
    deck_name: str | None = None
    seat = cfg["seat"]
    if seat.get("deck_id"):
        deck = own_deck(svc, seat["deck_id"], ident)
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
        deck_dck = to_dck(deck, svc.cards)
        deck_name = deck.name
    elif seat.get("precon_id"):
        precon = svc.precons.get(seat["precon_id"], svc.cards.get)
        if precon is None:
            raise HTTPException(404, "precon not found")
        deck_dck = "\n".join(precon["cards"]) + "\n"
        deck_name = precon["name"]

    rng = random.Random()
    ai_decks = [
        await resolve_ai_deck(svc, o, rng=rng, cpu=cpu) for o, cpu in zip(cfg["opponents"], cpu_seats, strict=True)
    ]

    game = svc.registry.create(
        human_deck_dck=deck_dck,
        human_deck_name=deck_name,
        ai_decks=ai_decks,
        player_name=cfg["player_name"] or (ident.name or None),
        owner=ident.user_id,
        host_person=person(ident),
        visibility=cfg["visibility"],
    )
    return JSONResponse({"game_id": game.game_id, "ai_decks": [(d or {}).get("name") for d in ai_decks]})


@router.post("/api/games/{game_id}/pause")
async def pause_game(game_id: str, ident: Ident, svc: Svc) -> JSONResponse:
    """Pause = park (docs/save-resume.md): stop the processes, keep the
    record, come back with Resume. A game that can't be resumed is left
    (ended) instead; the response says which and why."""
    game = svc.registry.get(game_id)
    if game is None or not may_touch(game, ident):
        raise HTTPException(404, "unknown game")
    return JSONResponse({"game_id": game_id, **(await svc.registry.pause(game_id))})


@router.post("/api/games/{game_id}/skip")
async def skip_seat(game_id: str, body: SkipSeat, ident: Ident, svc: Svc) -> JSONResponse:
    """The host skips a present-but-idle player's decision: answered with the
    safe default (pass / no blocks), the same path the disconnect grace uses.
    Says so on the stream so the table knows it wasn't the player."""
    game = svc.registry.get(game_id)
    if game is None or not may_see(game, ident):
        raise HTTPException(404, "unknown game")
    if not is_host(game, ident):
        raise HTTPException(403, "only the host skips a seat")
    if body.seat not in game.human_seats or body.seat == my_seat(game, ident):
        raise HTTPException(400, "skip names another human seat")
    answered = game.skip(body.seat)
    if answered:
        labels = next((e.data.get("seat_labels", {}) for e in game.stream.snapshot() if e.type == "game.created"), {})
        await game.stream.append(
            "engine.message", {"text": f"{labels.get(body.seat, body.seat)}'s decision was skipped by the host"}
        )
    return JSONResponse({"skipped": answered})


@router.delete("/api/games/{game_id}")
async def abort_game(game_id: str, ident: Ident, svc: Svc) -> JSONResponse:
    """Leave = stop: kills the AI pilot and engine processes for this game."""
    game = svc.registry.get(game_id)
    if game is None or not may_touch(game, ident):
        raise HTTPException(404, "unknown game")
    await svc.registry.abort(game_id)
    return JSONResponse({"aborted": game_id})


# ---- the game websocket (docs/api.md) ----


@router.websocket("/ws/games/{game_id}")
async def game_socket(ws: WebSocket, game_id: str, since: int = 0) -> None:
    svc = ws_services(ws)
    # Accept before refusing: a close() before accept() is sent as an HTTP
    # 403 handshake rejection, which reaches the browser as a bare 1006 —
    # indistinguishable from a dropped network, so the client retried a
    # game the server no longer had, forever ("reconnecting…" after a
    # phone slept through a machine restart). After accept, the 4xxx
    # close codes below actually arrive.
    await ws.accept()
    game = svc.registry.get(game_id)
    if game is None:
        await ws.close(code=4004, reason="unknown game")
        return
    ident = identity_or_none(svc, ws.cookies, ws.headers)
    if ident is None:
        await ws.close(code=4401, reason="sign in required")
        return
    if not may_see(game, ident):
        await ws.close(code=4403, reason="not your game")
        return
    seat = my_seat(game, ident)
    human_seats: list[str] = list(game.human_seats)
    # Tell the client which seat it is (None = spectator); the client keys
    # its hand/decisions off this instead of assuming "You".
    await ws.send_text(json.dumps({"type": "seat", "seat": seat, "human_seats": human_seats}))
    if seat is not None:
        game.seat_connected(seat)

    def visible(event) -> dict | None:
        """Per-seat privacy: your own board (with your hand) and your own
        decisions; other humans' boards are dropped (spectators get the
        first human's board with hands stripped) and their decisions become
        a 'waiting for <seat>' marker."""
        d = event.to_dict()
        if event.seat is None or event.seat == seat or event.seat not in human_seats:
            return d
        if event.type == "board.state":
            # Another human's view: keep it (the table state is public) but
            # strip hands and the is_you flag; the client prefers its own
            # seat's boards and uses these only until one arrives.
            board = [{**p, "hand": [], "is_you": False} for p in (event.data.get("board") or [])]
            return {**d, "data": {**event.data, "board": board}}
        if event.type == "decision.requested":
            return {
                **d,
                "type": "decision.waiting",
                "data": {
                    "seat": event.seat,
                    "kind": event.data.get("kind"),
                    "request_id": event.data.get("request_id"),
                },
            }
        return d

    async def pump_events() -> None:
        async for event in game.stream.subscribe(since_seq=since):
            # A watcher of a game the host just made private is shown out.
            if seat is None and event.type == "game.visibility" and not may_see(game, ident):
                await ws.close(code=4403, reason="this game is now private")
                return
            out = visible(event)
            if out is not None:
                await ws.send_text(json.dumps({"type": "event", "event": out}))

    pump = asyncio.create_task(pump_events())
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            kind = msg.get("type")
            if kind == "decision":
                ok = seat is not None and game.router.answer(str(msg["request_id"]), str(msg["choice"]), seat=seat)
                if not ok:
                    await ws.send_text(
                        json.dumps({"type": "error", "message": "decision already answered, unknown, or not yours"})
                    )
            elif kind == "ping":
                await ws.send_text(json.dumps({"type": "pong"}))
            elif kind == "undo":
                # Undo = answer our pending decision with the rollback marker;
                # the driver turns it into the engine's rollback request.
                turns = max(0, min(3, int(msg.get("turns") or 0)))
                pending = game.router.pending_for(seat) if seat else []
                ok = bool(pending) and game.router.answer(pending[0], f"__undo__:{turns}", seat=seat)
                if not ok:
                    await ws.send_text(
                        json.dumps(
                            {"type": "error", "message": "Undo needs a pending decision (wait for your priority)"}
                        )
                    )
            elif kind == "stops":
                applied = seat is not None and game.set_full_control(bool(msg.get("full_control")), seat=seat)
                await ws.send_text(
                    json.dumps({"type": "stops", "full_control": bool(msg.get("full_control")), "applied": applied})
                )
            else:
                await ws.send_text(json.dumps({"type": "error", "message": f"unknown message type: {kind}"}))
    except WebSocketDisconnect:
        pass
    finally:
        pump.cancel()
        with contextlib.suppress(BaseException):
            await pump
        if seat is not None:
            label = next(
                (e.data.get("seat_labels", {}).get(seat) for e in game.stream.snapshot() if e.type == "game.created"),
                None,
            )
            game.seat_disconnected(seat, svc.disconnect_grace_s, label)
