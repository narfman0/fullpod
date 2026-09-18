"""Signed-out reads of a public game's replay (docs/share-replays.md "Share
links"). A public game was already readable by any *signed-in* account
(`may_see` in `games.py`); these routes are the same read, without an
account. Game ids are already unguessable
(`uuid.uuid4().hex[:12]`, `game.py`), so the id is the share link — no
separate token to mint, store, or revoke. `app.py`'s `PUBLIC_API` exempts
this prefix from the sign-in middleware; the routes themselves still 404 a
private game exactly as `may_see`/`history_visible` already do for a
stranger's account.

Finished games only: a link is a replay, not a spectator feed. Polling
`/events?since=` on a running game would stream every seat's board (their
own hand) to anyone with the id, unauthenticated and unrate-limited —
watching live stays a signed-in spectator's thing (`game_socket.py`).
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from fullpod_server import shapes as S
from fullpod_server.deps import Svc
from fullpod_server.routes.games import game_board_data, game_events_data, game_info_data
from fullpod_server.services import Services

router = APIRouter(prefix="/api/share")


def replay_only(svc: Services, game_id: str) -> None:
    """A running game is not shareable yet. Visibility first: a private one
    is "unknown", never "still being played" — the id is not theirs to confirm."""
    game = svc.registry.get(game_id)
    if game is None or not game.running:
        return
    if game.visibility != "public":
        raise HTTPException(404, "unknown game")
    raise HTTPException(409, "this game is still being played — the link works once it's over")


@router.get("/games/{game_id}")
async def shared_game_info(game_id: str, svc: Svc) -> S.GameInfo:
    replay_only(svc, game_id)
    return await game_info_data(game_id, None, svc)


@router.get("/games/{game_id}/events")
async def shared_game_events(game_id: str, svc: Svc, since: int = 0, boards: int = 1) -> S.GameEvents:
    replay_only(svc, game_id)
    return await game_events_data(game_id, None, svc, since, boards)


@router.get("/games/{game_id}/board")
async def shared_game_board(game_id: str, at: int, svc: Svc) -> S.BoardAt:
    replay_only(svc, game_id)
    return await game_board_data(game_id, at, None, svc)
