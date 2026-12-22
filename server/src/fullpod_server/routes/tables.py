"""Tables (pods): host, join by code, pick decks, ready up, start, and the
live table websocket (docs/multiplayer-pods.md)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import random
import weakref

from fastapi import APIRouter, HTTPException, Request, Response, WebSocket, WebSocketDisconnect

from fullpod_server import shapes as S
from fullpod_server.auth import Identity
from fullpod_server.decks import commander_error, to_dck
from fullpod_server.deps import (
    Ident,
    Svc,
    check_budget,
    client_ip,
    identity_or_none,
    public_url,
    require_llm,
    require_not_maintenance,
    resolve_cpu,
    ws_services,
)
from fullpod_server.features import llm_enabled
from fullpod_server.game import normalize_visibility
from fullpod_server.models import (
    EmailIn,
    SeatPick,
    TableAI,
    TableCreate,
    TableJoin,
    TableReady,
    TableRules,
    TableSize,
    Visibility,
)
from fullpod_server.routes.decks import own_deck
from fullpod_server.routes.game_socket import socket_slot
from fullpod_server.routes.games import gate_new_plans, new_plans, person, resolve_ai_deck
from fullpod_server.routes.people import played_with
from fullpod_server.services import Services
from fullpod_server.tables import (
    INVITES_PER_HOUR,
    MAX_OPEN_TABLES,
    TABLES_PER_HOUR,
    is_invited,
    open_view,
    public_view,
)

router = APIRouter()


def _table_or_404(svc: Services, code: str) -> dict:
    t = svc.tables.by_code(code)
    if t is None:
        raise HTTPException(404, "no open table with that code")
    return t


def _view(t: dict, ident: Identity, svc: Services | None = None) -> S.TableView:
    return public_view(t, person(ident))


def _mutate(fn, *args):
    """A table rule broken (full, not the host, …) is a 409 with the reason."""
    try:
        return fn(*args)
    except AssertionError as exc:
        raise HTTPException(409, str(exc)) from exc


def _resolve_seat_deck(svc: Services, deck: dict, ident: Identity) -> dict:
    """A table seat's deck choice, validated for ownership; keeps a label for the join page."""
    kind = deck.get("kind") or ("deck" if deck.get("deck_id") else "precon" if deck.get("precon_id") else "random")
    if kind == "deck":
        d = own_deck(svc, str(deck["deck_id"]), ident)
        if why := commander_error(d):
            raise HTTPException(422, why)
        return {"kind": "deck", "deck_id": d.deck_id, "label": d.name}
    if kind == "precon":
        p = svc.precons.get(str(deck["precon_id"]), svc.cards.get)
        if p is None:
            raise HTTPException(404, "precon not found")
        return {"kind": "precon", "precon_id": deck["precon_id"], "label": p["name"]}
    return {"kind": "random", "label": "Random precon"}


def _dck_for_human(svc: Services, deck: dict | None) -> tuple[str | None, str | None]:
    """(dck text, deck name) for a human seat; None = the driver picks a random precon."""
    if not deck or deck.get("kind") == "random":
        return None, None
    if deck.get("kind") == "deck":
        d = svc.decks.get(deck["deck_id"])
        if d is None:
            raise HTTPException(404, "deck not found")
        if why := commander_error(d):
            raise HTTPException(422, why)
        return to_dck(d, svc.cards), d.name
    p = svc.precons.get(deck["precon_id"], svc.cards.get)
    if p is None:
        raise HTTPException(404, "precon not found")
    return "\n".join(p["cards"]) + "\n", p["name"]


@router.get("/api/tables")
async def my_tables(ident: Ident, svc: Svc) -> S.Tables:
    """The tables you sit at, and the open ones you may join without typing
    a code: the host invited you, follows you, or has played with you. The
    relation is the host's — following a host shows you nothing of theirs,
    so a private table is never found by a stranger
    (docs/multiplayer-pods.md "Invite and join without a code")."""
    me = person(ident)
    # Having played together is the same fact from either seat, so the
    # caller's own games answer it for every host at once; who follows the
    # caller is one read. The tables are asked for those hosts and the
    # caller's invites only, in a thread — never every open table on the
    # box, one store read each, on the loop (#132).
    met = await played_with(svc, me)

    def read() -> tuple[list[dict], list[dict]]:
        hosts = set(met) | set(svc.follows.followers(me))
        return svc.tables.open_to(me, hosts), svc.tables.open_for(me)

    open_tables, mine = await asyncio.to_thread(read)
    joinable = [open_view(t, me) for t in open_tables]
    joinable.sort(key=lambda v: not v["invited"])
    return {"tables": [public_view(t, me) for t in mine], "joinable": joinable}


@router.post("/api/tables")
async def create_table(ident: Ident, svc: Svc, body: TableCreate | None = None) -> S.TableView:
    body = body or TableCreate()
    name = (body.name or ident.name or "Host")[:24]
    visibility = normalize_visibility(body.visibility, "private")
    me = person(ident)
    if ident.is_owner:
        return _view(await asyncio.to_thread(svc.tables.create, me, name, body.seats or 2, visibility), ident, svc)
    # What one account may open (#132): every lobby it can reach reads them.
    # The count and the create are one step per host, so creates sent at
    # once can't all pass the count before any is written.
    async with _host_lock(me):
        if await asyncio.to_thread(svc.tables.open_hosted_by, me) >= MAX_OPEN_TABLES:
            raise HTTPException(409, f"You have {MAX_OPEN_TABLES} open tables — start or leave one first")
        if await asyncio.to_thread(svc.links.limited, f"tables:{me}", TABLES_PER_HOUR, 3600):
            raise HTTPException(429, f"That's {TABLES_PER_HOUR} tables this hour — try again later")
        t = await asyncio.to_thread(svc.tables.create, me, name, body.seats or 2, visibility)
    return _view(t, ident, svc)


_host_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()


def _host_lock(host: str) -> asyncio.Lock:
    lock = _host_locks.get(host)
    if lock is None:
        lock = _host_locks[host] = asyncio.Lock()
    return lock


@router.get("/api/tables/{code}")
async def get_table(code: str, ident: Ident, svc: Svc) -> S.TableView:
    return _view(_table_or_404(svc, code), ident)


@router.get("/api/tables/{code}/qr.svg", response_class=Response, responses={200: {"content": {"image/svg+xml": {}}}})
async def table_qr(code: str, request: Request, _: Ident, svc: Svc) -> Response:
    """QR for the join link (SVG, generated locally — no external service).
    Points at FULLPOD_PUBLIC_URL when set, else the host this request came in
    on (the LAN address a phone can reach)."""
    t = _table_or_404(svc, code)
    import qrcode
    import qrcode.image.svg

    link = f"{public_url(request)}/#t/{t['code']}"
    img = qrcode.make(link, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    return Response(content=img.to_string(), media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


@router.post("/api/tables/{code}/join")
async def join_table(code: str, ident: Ident, svc: Svc, body: TableJoin | None = None) -> S.TableView:
    name = ((body or TableJoin()).name or ident.name or "")[:24]
    return _view(_mutate(svc.tables.join, _table_or_404(svc, code), person(ident), name), ident, svc)


@router.post("/api/tables/{code}/leave")
async def leave_table(code: str, ident: Ident, svc: Svc) -> S.TableView:
    return _view(_mutate(svc.tables.leave, _table_or_404(svc, code), person(ident)), ident)


@router.post("/api/tables/{code}/seat")
async def table_seat(code: str, body: SeatPick, ident: Ident, svc: Svc) -> S.TableView:
    """Pick your deck: {deck: {kind: deck|precon|random, deck_id|precon_id}, name?}."""
    deck = _resolve_seat_deck(svc, body.deck.model_dump(exclude_none=True), ident) if body.deck else None
    return _view(_mutate(svc.tables.set_deck, _table_or_404(svc, code), person(ident), deck, body.name), ident)


@router.post("/api/tables/{code}/ready")
async def table_ready(code: str, ident: Ident, svc: Svc, body: TableReady | None = None) -> S.TableView:
    ready = (body or TableReady()).ready
    return _view(_mutate(svc.tables.set_ready, _table_or_404(svc, code), person(ident), ready), ident)


@router.post("/api/tables/{code}/ai")
async def table_add_ai(code: str, ident: Ident, svc: Svc, body: TableAI | None = None) -> S.TableView:
    body = body or TableAI()
    cpu = resolve_cpu(ident, body.cpu)
    deck = None
    if body.deck:
        d = body.deck
        if d.kind == "deck" or (not d.kind and d.deck_id):
            # One of the host's own decks for the AI seat (`docs/ai-opponents.md`
            # "Your own deck as the opponent's"): ownership and the commander
            # are checked at the pick, as for a human seat; the rest of the
            # engine checks run at start, where the game's do.
            own = own_deck(svc, str(d.deck_id), ident)
            if why := commander_error(own):
                raise HTTPException(422, why)
            deck = {"kind": "deck", "deck_id": own.deck_id, "label": own.name}
        else:
            deck = {
                "kind": d.kind or "random",
                "precon_id": d.precon_id,
                "ai_deck_id": d.ai_deck_id,
                "bracket": d.bracket,
                "label": d.label or "AI deck",
            }
    return _view(_mutate(svc.tables.add_ai, _table_or_404(svc, code), person(ident), cpu, deck), ident)


@router.delete("/api/tables/{code}/seats/{seat_id}")
async def table_remove_seat(code: str, seat_id: str, ident: Ident, svc: Svc) -> S.TableView:
    return _view(_mutate(svc.tables.remove_seat, _table_or_404(svc, code), person(ident), seat_id), ident)


@router.post("/api/tables/{code}/rules")
async def table_rules(code: str, body: TableRules, ident: Ident, svc: Svc) -> S.TableView:
    """The host sets the table's rules (free mulligans, who goes first) while it is open."""
    return _view(_mutate(svc.tables.set_rules, _table_or_404(svc, code), person(ident), body.model_dump()), ident)


@router.post("/api/tables/{code}/size")
async def table_resize(code: str, body: TableSize, ident: Ident, svc: Svc) -> S.TableView:
    return _view(_mutate(svc.tables.resize, _table_or_404(svc, code), person(ident), body.size or 2), ident)


@router.post("/api/tables/{code}/visibility")
async def table_visibility(code: str, body: Visibility, ident: Ident, svc: Svc) -> S.TableView:
    """The host makes the table public or private, before or during the
    game; a playing table's game follows (docs/multiplayer-pods.md)."""
    t = _table_or_404(svc, code)
    if t["host"] != person(ident):
        raise HTTPException(403, "only the host changes who can watch")
    visibility = normalize_visibility(body.visibility, "")
    if not visibility:
        raise HTTPException(400, "visibility is public or private")
    t = _mutate(svc.tables.set_visibility, t, person(ident), visibility)
    game = svc.registry.get(t["game_id"]) if t.get("game_id") else None
    if game is not None:
        await game.set_visibility(visibility, by=ident.user_id)
    return _view(t, ident)


@router.post("/api/tables/{code}/watch")
async def watch_table(code: str, ident: Ident, svc: Svc) -> S.TableWatch:
    """The code after the start: on a public table anyone signed in who has
    it may watch the game read-only (hands stripped, no decisions); a
    private table admits only its players. Returns the game to open."""
    t = _table_or_404(svc, code)
    if t.get("status") != "playing" or not t.get("game_id"):
        raise HTTPException(409, "nothing to watch yet")
    game = svc.registry.get(t["game_id"])
    if game is None:
        raise HTTPException(409, "that game is over")
    seated = any(s.get("person") == person(ident) for s in t["seats"])
    if not seated and not ident.is_owner:
        if game.visibility != "public":
            raise HTTPException(403, "this table is private — only its players can watch")
        game.spectators.add(person(ident))
    return {"game_id": t["game_id"]}


@router.post("/api/tables/{code}/invite")
async def invite_to_table(code: str, body: EmailIn, request: Request, ident: Ident, svc: Svc) -> S.Invited:
    """The host invites a friend by email: the address gets a sign-in link
    that lands on this table, and an account when it is clicked."""
    t = _table_or_404(svc, code)
    if t["host"] != person(ident):
        raise HTTPException(403, "only the host invites")
    email = body.email.strip().lower()
    if "@" not in email:
        raise HTTPException(400, "enter a valid email")
    out = await asyncio.to_thread(svc.links.request, email, client_ip(request), next_hash=f"#t/{t['code']}")
    return {"invited": email, **out}


@router.post("/api/tables/{code}/invite/{user_id}")
async def invite_person(code: str, user_id: str, ident: Ident, svc: Svc) -> S.TableView:
    """The host invites an account — someone they follow or have played
    with, on the table page: the table shows on that person's Play tab and
    they join without the code. No mail is sent and no address is read."""
    t = _table_or_404(svc, code)
    if t["host"] != person(ident):
        raise HTTPException(403, "only the host invites")
    if user_id == person(ident):
        raise HTTPException(400, "that's you")
    user = svc.users.get(user_id)
    if user is None:
        raise HTTPException(404, "unknown person")
    host = person(ident)
    if not ident.is_owner and not is_invited(t, user_id):
        # Only someone the host knows (#132): an invite puts the table on the
        # invitee's Play tab, so a stranger's id is not enough.
        if not svc.follows.is_following(host, user_id) and user_id not in await played_with(svc, host):
            raise HTTPException(403, "invite someone you follow or have played with")
        if await asyncio.to_thread(svc.links.limited, f"invites:{host}", INVITES_PER_HOUR, 3600):
            raise HTTPException(429, f"That's {INVITES_PER_HOUR} invites this hour — try again later")
    name = user.get("name") or user_id
    return _view(_mutate(svc.tables.invite, t, host, user_id, name), ident)


@router.delete("/api/tables/{code}/invite/{user_id}")
async def uninvite_person(code: str, user_id: str, ident: Ident, svc: Svc) -> S.TableView:
    t = _table_or_404(svc, code)
    if t["host"] != person(ident):
        raise HTTPException(403, "only the host invites")
    return _view(_mutate(svc.tables.uninvite, t, person(ident), user_id), ident)


@router.post("/api/tables/{code}/start")
async def start_table(code: str, ident: Ident, svc: Svc) -> S.TableStarted:
    t = _table_or_404(svc, code)
    if t["host"] != person(ident):
        raise HTTPException(403, "only the host starts the game")
    why = svc.tables.can_start(t)
    if why:
        raise HTTPException(409, why)
    humans = [s for s in t["seats"] if s["kind"] == "human"]
    ai_seats = [s for s in t["seats"] if s["kind"] != "human"]
    if llm_seats := sum(s["kind"] == "ai" for s in ai_seats):
        # Asked again at start, not only when the seat was added: a host whose
        # role, plan or credit access has gone since cannot start the LLM
        # seats they added earlier. With no provider key the seats fall back
        # to XMage's AI below, as they always have.
        if llm_enabled():
            require_llm(ident)
        check_budget(svc, ident, units=llm_seats)
    else:
        require_not_maintenance(svc)
    rng = random.Random()
    host_seat = next(s for s in humans if s["person"] == t["host"])
    host_dck, host_deck_name = _dck_for_human(svc, host_seat.get("deck"))
    guests = []
    for s in humans:
        if s is host_seat:
            continue
        dck, name = _dck_for_human(svc, s.get("deck"))
        if dck is None:
            # Random precon for a guest: pick now so the driver's own random
            # pick (host + AI seats) can't collide with it.
            p = svc.precons.get(rng.choice(svc.precons.ids()), svc.cards.get)
            dck, name = "\n".join(p["cards"]) + "\n", p["name"]
        guests.append(
            {
                "person": s["person"],
                "name": s["name"],
                "dck": dck,
                "deck_name": name,
                "mats": ((svc.users.get(s["person"]) if s.get("person") else None) or {}).get("mats"),
            }
        )
    # Seat kinds were settled when added (resolve_cpu); the key can have gone since.
    ai_decks = [
        # Only the host adds AI seats and only the host starts, so a seat's
        # `deck_id` is one of the starter's decks; a deck deleted since is a 404
        # here and the table reopens.
        await resolve_ai_deck(svc, s.get("deck"), rng=rng, cpu=s["kind"] == "cpu" or not llm_enabled(), ident=ident)
        for s in ai_seats
    ]
    if not ai_decks and len(humans) < 2:
        raise HTTPException(409, "need at least two seats")
    plans = await asyncio.to_thread(new_plans, ai_decks)
    await svc.await_engine()
    svc.require_room(ident)
    gate_new_plans(svc, ident, llm_seats, plans)
    svc.tables.mark_starting(t)
    try:
        game = svc.registry.create(
            human_deck_dck=host_dck,
            human_deck_name=host_deck_name,
            human_deck_ref={
                k: v for k, v in (host_seat.get("deck") or {}).items() if k in ("deck_id", "precon_id") and v
            },
            ai_decks=ai_decks,
            player_name=host_seat["name"],
            owner=ident.user_id,
            host_person=t["host"],
            guests=guests,
            visibility=t.get("visibility") or "private",
            rules=TableRules.model_validate(t.get("rules") or {}).model_dump(),
            host_mats=(svc.users.get(t["host"]) or {}).get("mats"),
        )
    except Exception:
        svc.tables.reopen(t)
        raise
    svc.tables.mark_playing(t, game.game_id)
    return {"game_id": game.game_id, **public_view(t, person(ident))}


@router.websocket("/ws/tables/{code}")
async def table_socket(ws: WebSocket, code: str) -> None:
    """Live table view for the join page: pushes the public view on every change."""
    svc = ws_services(ws)
    t = svc.tables.by_code(code)
    ident = identity_or_none(svc, ws.cookies, ws.headers)
    if t is None or ident is None:
        await ws.close(code=4004, reason="unknown table")
        return
    await ws.accept()
    # One account's table sockets are capped like its game sockets (#126):
    # each holds a subscription for as long as the table is open. Past the
    # cap it closes with 4429 (after accept, so the code arrives) and the
    # join page polls instead, as it does on any close.
    with socket_slot(ws, "table_sockets", ident.user_id) as held:
        if not held:
            await ws.close(code=4429, reason="too many open table sockets")
            return
        await _serve_table(ws, svc, t, person(ident))


async def _until_closed(ws: WebSocket) -> None:
    """Read the socket until the client goes (#128). The join page sends
    nothing, but without a read a closed tab's disconnect is never seen,
    and its socket — and its `socket_slot` — is held until the table next
    changes, so a dozen reloads could lock the account out. Anything a
    client does send is read and dropped."""
    while True:
        msg = await ws.receive()
        if msg["type"] == "websocket.disconnect":
            return


async def _serve_table(ws: WebSocket, svc, t: dict, me: str) -> None:
    q = svc.tables.hub.subscribe(t["table_id"])
    closed = asyncio.create_task(_until_closed(ws))
    try:
        await ws.send_text(json.dumps({"type": "table", "table": public_view(t, me)}))
        while True:
            # Wake on a table change (the fresh table is re-read below) or the client leaving.
            changed = asyncio.create_task(q.get())
            await asyncio.wait({changed, closed}, return_when=asyncio.FIRST_COMPLETED)
            if not changed.done():
                changed.cancel()
                break
            full = svc.tables.get(t["table_id"]) or t
            await ws.send_text(json.dumps({"type": "table", "table": public_view(full, me)}))
            if full.get("status") in ("playing", "done"):
                break
    except (WebSocketDisconnect, RuntimeError, OSError):
        # The client went between a change and its send (#130): a send on a
        # closed socket is Starlette's RuntimeError or the server's OSError
        # (`ClientDisconnected`), not an error of ours.
        pass
    finally:
        closed.cancel()
        # Retrieved, so a reader that failed (rather than saw the close) is
        # not logged as a task exception nobody retrieved.
        with contextlib.suppress(BaseException):
            await closed
        svc.tables.hub.unsubscribe(t["table_id"], q)
