"""Spectate: the public games in progress, and the public games that
finished recently (docs/spectate.md). A listing, not a reading rule — what
a row opens is read under `may_see` / `history_visible` exactly as before;
this is only the first place a game can be found without a table code or
a person's name."""

from __future__ import annotations

from fastapi import APIRouter

from fullpod_server import shapes as S
from fullpod_server.deps import Ident, Svc
from fullpod_server.history import list_games
from fullpod_server.services import Services
from fullpod_server.shared_read import shared_read
from fullpod_server.social import hidden_games

router = APIRouter(prefix="/api")

# How long one walk of the index answers every viewer's Spectate tab.
SPECTATE_TTL_S = 10.0


def _hidden_by_a_participant(svc: Services, summary: dict, cache: dict[str, set[str]]) -> bool:
    """A participant's Hide leaves the game out of their own public listing
    (docs/share-replays.md); it leaves it out of Recent too — the game is
    still readable by its link, but nobody who sat at it is putting it on
    the front page."""
    for pid in (summary.get("seat_people") or {}).values():
        if not pid:
            continue
        if pid not in cache:
            cache[pid] = hidden_games(svc.users.get(pid))
        if summary["game_id"] in cache[pid]:
            return True
    return False


def spectate_lists(svc: Services, limit: int) -> tuple[list[dict], list[dict]]:
    live = {gid for gid, g in svc.registry.games.items() if g.running}
    hidden: dict[str, set[str]] = {}

    def is_live(s: dict) -> bool:
        return s.get("visibility") == "public" and s["game_id"] in live and not s["finished"]

    def is_recent(s: dict) -> bool:
        return (
            s.get("visibility") == "public"
            and s["finished"]
            and not s["aborted"]
            and s["turns"] > 0
            and not _hidden_by_a_participant(svc, s, hidden)
        )

    pin = svc.engine_pin()
    return (
        list_games(svc.registry.index, limit, live, None, None, pin, is_live),
        list_games(svc.registry.index, limit, live, None, None, pin, is_recent),
    )


@router.get("/spectate")
async def spectate(ident: Ident, svc: Svc, limit: int = 20) -> S.Spectate:
    """Public games: `live` (running now, newest first) and `recent`
    (finished, with a result and at least a turn, newest first; a game a
    participant hid stays out). No spend on the rows — this is what a
    visitor sees."""
    n = max(1, min(limit, 50))
    # The same lists for every viewer, made from the whole index once per
    # `SPECTATE_TTL_S` and shared (#132): never a walk of every public game
    # per request.
    # Keyed by the index's version too, so a game that starts, ends or
    # changes visibility shows at once.
    version = getattr(svc.registry.index, "version", 0)
    live, recent = await shared_read(svc, f"spectate:{n}", SPECTATE_TTL_S, lambda: spectate_lists(svc, n), version)
    return {"live": live, "recent": recent}
