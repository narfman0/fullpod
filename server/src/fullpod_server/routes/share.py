"""Signed-out reads of a public game's replay (docs/share-replays.md "Share
links"). A public game was already readable by any *signed-in* account
(`may_see` in `games.py`); these routes are the same read, without an
account. Game ids are already unguessable
(`uuid.uuid4().hex[:12]`, `game.py`), so the id is the share link — no
separate token to mint, store, or revoke. `app.py`'s `PUBLIC_API` exempts
this prefix from the sign-in middleware; the routes themselves still 404 a
private game exactly as `may_see`/`history_visible` already do for a
stranger's account. Live or over: a running public game reads the same way
(the stream so far), as it already did for any signed-in account. A read
that costs a whole record is charged to the reader's address
(`SHARE_READS_PER_HOUR`, #126).
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request

from fullpod_server import shapes as S
from fullpod_server.deps import Svc, client_ip
from fullpod_server.routes.games import Charge, game_board_data, game_events_data, game_info_data
from fullpod_server.services import Services

router = APIRouter(prefix="/api/share")

# Signed-out reads that cost a whole record, per address an hour (#126): a
# replay's first load is one info read and one events read; a live game's
# short tail (`?since=` on a game in memory, at most `LIVE_TAIL_EVENTS`,
# #128) and a finished game's first load served from `replay_cache` are
# free. Far over a viewer's real use.
SHARE_READS_PER_HOUR = 120


def _charge(svc: Services, request: Request) -> Charge:
    """The rate limit a costly share read is charged to: the store-backed
    limiter the sign-in routes use, keyed by `client_ip` (Fly-Client-IP on
    Fly, an IPv6 address by its /64)."""
    key = f"share:{client_ip(request)}"

    async def charge() -> None:
        if await asyncio.to_thread(svc.links.limited, key, SHARE_READS_PER_HOUR, 3600):
            raise HTTPException(429, "Too many replays opened from here — try again in a while")

    return charge


@router.get("/games/{game_id}")
async def shared_game_info(game_id: str, request: Request, svc: Svc) -> S.GameInfo:
    return await game_info_data(game_id, None, svc, _charge(svc, request))


@router.get("/games/{game_id}/events")
async def shared_game_events(game_id: str, request: Request, svc: Svc, since: int = 0, boards: int = 1) -> S.GameEvents:
    return await game_events_data(game_id, None, svc, since, boards, _charge(svc, request))


@router.get("/games/{game_id}/board")
async def shared_game_board(game_id: str, at: int, request: Request, svc: Svc) -> S.BoardAt:
    return await game_board_data(game_id, at, None, svc, _charge(svc, request))
