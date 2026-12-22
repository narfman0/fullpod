"""People: following, other people's histories, your own history's
visibility (docs/share-replays.md)."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query

from fullpod_server import auth
from fullpod_server import shapes as S
from fullpod_server.auth import Identity
from fullpod_server.deps import Ident, Svc
from fullpod_server.features import llm_enabled
from fullpod_server.history import is_participant, list_games
from fullpod_server.models import Hidden, Visibility
from fullpod_server.routes.games import visible_record
from fullpod_server.services import Services
from fullpod_server.shared_read import shared_read
from fullpod_server.social import HISTORY_VISIBILITIES, hidden_games, history_visibility, listed_for
from fullpod_server.usage import ledger

router = APIRouter(prefix="/api")

# People search (#132): the names of every account are read once per
# `SEARCH_TTL_S` and shared by every search; a search finds at most
# `SEARCH_LIMIT`. Follows: at most `MAX_FOLLOWING` per account (the owner
# is not capped) — each is a document, and the People tab reads them all.
SEARCH_TTL_S = 30.0
SEARCH_LIMIT = 20
MAX_FOLLOWING = 500


def person_view(user: dict, ident: Identity, svc: Services) -> S.Person:
    return {
        "user_id": user["user_id"],
        "name": user.get("name") or user["user_id"],
        "history_visibility": history_visibility(user),
        "following": svc.follows.is_following(ident.user_id, user["user_id"]),
    }


def _person(svc: Services, user_id: str) -> dict:
    user = svc.users.get(user_id)
    if user is None:
        raise HTTPException(404, "unknown person")
    return user


async def played_with(svc: Services, user_id: str) -> list[str]:
    """Everyone who sat at one of this person's last hundred games, newest first."""
    mine = await asyncio.to_thread(list_games, svc.registry.index, 100, None, user_id)
    seen: dict[str, None] = {}
    for g in mine:
        for pid in (g.get("seat_people") or {}).values():
            if pid and pid != user_id:
                seen.setdefault(pid)
    return list(seen)


@router.get("/people")
async def people(ident: Ident, svc: Svc) -> S.People:
    """Who you follow, and everyone you have sat at a table with (from your
    games' seats) — the two places a follow starts from."""
    met_ids = await played_with(svc, ident.user_id)

    def read() -> S.People:
        # One store read per person, so off the loop (#132).
        following = [
            person_view(u, ident, svc) for fid in svc.follows.following(ident.user_id) if (u := svc.users.get(fid))
        ]
        met = [u for pid in met_ids if (u := svc.users.get(pid))]
        return {"following": following, "played_with": [person_view(u, ident, svc) for u in met]}

    return await asyncio.to_thread(read)


@router.get("/people/search")
async def search_people(ident: Ident, svc: Svc, q: str = Query("", max_length=64)) -> S.PeopleFound:
    """Accounts by display name (substring, case-insensitive); never yourself.
    The names are read from every account once per `SEARCH_TTL_S` and shared
    (#132); a search is a scan of that list in memory, and the people it
    finds are read in a thread."""
    needle = q.strip().lower()
    if not needle:
        return {"people": []}
    names = await shared_read(svc, "people:names", SEARCH_TTL_S, svc.users.searchable, auth.NAMES_VERSION)
    ids = [uid for name, uid in names if needle in name and uid != ident.user_id][:SEARCH_LIMIT]

    def views() -> list[S.Person]:
        return [person_view(u, ident, svc) for uid in ids if (u := svc.users.get(uid))]

    return {"people": await asyncio.to_thread(views)}


@router.post("/users/{user_id}/follow")
async def follow(user_id: str, ident: Ident, svc: Svc) -> S.Following:
    """A bookmark: no approval, idempotent. Following yourself is a 400."""
    if user_id == ident.user_id:
        raise HTTPException(400, "that's you")
    _person(svc, user_id)
    if (
        not ident.is_owner
        and not svc.follows.is_following(ident.user_id, user_id)
        and await asyncio.to_thread(svc.follows.count_following, ident.user_id) >= MAX_FOLLOWING
    ):
        raise HTTPException(409, f"You follow {MAX_FOLLOWING} people — unfollow someone first")
    svc.follows.follow(ident.user_id, user_id)
    return {"user_id": user_id, "following": True}


@router.delete("/users/{user_id}/follow")
async def unfollow(user_id: str, ident: Ident, svc: Svc) -> S.Following:
    svc.follows.unfollow(ident.user_id, user_id)
    return {"user_id": user_id, "following": False}


@router.get("/users/{user_id}/games")
async def person_games(user_id: str, ident: Ident, svc: Svc, limit: int = 20) -> S.PersonGames:
    """One person's games as you may see them: the person and the owner see
    all of them (with `hidden` marked); anyone else sees a public account's
    public games minus the hidden ones — and every game they sat at
    themselves. A private account lists nothing, and says so."""
    user = _person(svc, user_id)
    own = ident.user_id == user_id or ident.is_owner
    live = {gid for gid, g in svc.registry.games.items() if g.task is None or not g.task.done()}
    spend = ledger().game_spend if llm_enabled() and own else None  # this page's games only (#132)
    games = await asyncio.to_thread(
        list_games,
        svc.registry.index,
        max(1, min(limit, 100)),
        live,
        user_id,
        spend,
        svc.engine_pin(),
        lambda s: listed_for(s, user, ident.user_id, ident.is_owner),
        hidden_games(user) if own else None,
    )
    return {"user": person_view(user, ident, svc), "visibility": history_visibility(user), "games": games}


@router.post("/me/history-visibility")
async def set_history_visibility(body: Visibility, ident: Ident, svc: Svc) -> S.HistoryVisibility:
    """Whether your history is listed to other people. Public by default;
    private lists nothing to anyone but you and the owner. A game's own
    visibility (the host's) still decides who can open its replay."""
    if body.visibility not in HISTORY_VISIBILITIES:
        raise HTTPException(400, "visibility is public or private")
    user = svc.users.set_history_visibility(ident.user_id, body.visibility)
    return {"history_visibility": history_visibility(user)}


@router.post("/games/{game_id}/hide")
async def hide_game(game_id: str, body: Hidden, ident: Ident, svc: Svc) -> S.GameHidden:
    """Hide one game you sat at from your public history (or return it).
    Your own History still lists it, marked; other participants' histories
    are theirs."""
    # The visibility rule's read: a private game's index row refuses a
    # stranger before the record is read or fetched (#132).
    s = await visible_record(svc, game_id, ident)
    if not is_participant(s, ident.user_id):
        raise HTTPException(404, "unknown game")
    svc.users.set_hidden(ident.user_id, game_id, body.hidden)
    return {"game_id": game_id, "hidden": body.hidden}
