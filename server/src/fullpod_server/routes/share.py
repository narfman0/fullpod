"""Signed-out reads of a public game's replay (docs/share-replays.md "Share
links"). A public game was already readable by any *signed-in* account
(`may_see` in `games.py`); these routes are the same read, without an
account. Game ids are already unguessable
(`uuid.uuid4().hex[:12]`, `game.py`), so the id is the share link — no
separate token to mint, store, or revoke. `app.py`'s `PUBLIC_API` exempts
this prefix from the sign-in middleware; the routes themselves still 404 a
private game exactly as `may_see`/`history_visible` already do for a
stranger's account. Live or over: a running public game reads the same way
(the stream so far), as it already did for any signed-in account.
"""

from __future__ import annotations

from fastapi import APIRouter

from fullpod_server import shapes as S
from fullpod_server.deps import Svc
from fullpod_server.routes.games import game_board_data, game_events_data, game_info_data

router = APIRouter(prefix="/api/share")


@router.get("/games/{game_id}")
async def shared_game_info(game_id: str, svc: Svc) -> S.GameInfo:
    return await game_info_data(game_id, None, svc)


@router.get("/games/{game_id}/events")
async def shared_game_events(game_id: str, svc: Svc, since: int = 0, boards: int = 1) -> S.GameEvents:
    return await game_events_data(game_id, None, svc, since, boards)


@router.get("/games/{game_id}/board")
async def shared_game_board(game_id: str, at: int, svc: Svc) -> S.BoardAt:
    return await game_board_data(game_id, at, None, svc)
