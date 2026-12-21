"""Shared test plumbing: an engine-less app with the scripted driver,
cookie-based sign-in (auth is always on), and a scripted LLM provider."""

from __future__ import annotations

from scripted_game import scripted_driver

from fullpod_server.app import create_app
from fullpod_server.auth import SESSION_COOKIE, UserStore, make_cookie
from fullpod_server.llm import Completion, Provider, Usage


def boards(events) -> list[tuple[dict, list]]:
    """Each board.state of a stream (Event objects or dicts) with the board
    it folds to (#76: a board is stored as a delta against the seat's last)."""
    from fullpod_server.board_delta import Fold

    fold = Fold()
    out = []
    for e in events:
        d = e if isinstance(e, dict) else e.to_dict()
        board = fold.event(d)
        if board is not None:
            out.append((d, board))
    return out


def recv_until(ws, event_type: str, limit: int = 50) -> dict:
    """Receive events on a game websocket until one of event_type arrives; return its event dict."""
    import json

    for _ in range(limit):
        msg = json.loads(ws.receive_text())
        if msg["type"] == "seat":
            continue  # the hello that names the caller's seat
        assert msg["type"] == "event", msg
        if msg["event"]["type"] == event_type:
            return msg["event"]
    raise AssertionError(f"never saw {event_type}")


def make_app(**kw):
    kw.setdefault("engine", False)
    kw.setdefault("driver_factory", scripted_driver)
    return create_app(**kw)


def sign_in(client, email: str | None = None) -> str:
    """Set a session cookie for the owner (default) or for `email` (created as a friend). Returns the user id."""
    if email is None:
        user_id = UserStore().ensure_owner()["user_id"]  # the lifespan does this too; tests may skip it
    else:
        user_id = UserStore().upsert_by_email(email)["user_id"]
    client.cookies.set(SESSION_COOKIE, make_cookie(user_id))
    return user_id


class FakeProvider(Provider):
    """An `llm.Provider` that answers from a script: each entry is the text (or
    the tool input dict) of the next completion. Records every call."""

    name = "fake"
    key_env = "FAKE_KEY"
    defaults = {
        "pilot": "fake-pilot",
        "gameplan": "fake-gameplan",
        "draft": "fake-draft",
        "changelog": "fake-changelog",
        "review": "fake-review",
    }

    def __init__(self, answers=(), usd: float | None = None):
        self.answers = list(answers)
        self.calls: list[dict] = []
        self.usd = usd  # what each call reports it cost, as OpenRouter does

    def available(self):
        return True

    def _next(self, tier, system, user, tool, cache_system):
        self.calls.append({"tier": tier, "system": system, "user": user, "tool": tool, "cache_system": cache_system})
        answer = self.answers.pop(0) if self.answers else ""
        return Completion(
            text=answer if isinstance(answer, str) else "",
            usage=Usage(input_tokens=10, output_tokens=5),
            model=self.model(tier),
            provider=self.name,
            tool_input=answer if isinstance(answer, dict) else None,
            usd=self.usd,
        )

    def complete(self, tier, system, user, *, max_tokens, timeout, tool=None, cache_system=False):
        return self._next(tier, system, user, tool, cache_system)

    async def acomplete(self, tier, system, user, *, max_tokens, timeout, tool=None, cache_system=False):
        return self._next(tier, system, user, tool, cache_system)


def index_games(client) -> None:
    """Games a test wrote straight to disk reach the `games` index the way a
    box's existing games do: the backfill the app runs at boot."""
    client.app.state.services.registry.index.backfill()


# ---- a two-person table with hidden information on its stream (#111–#113) ----

HAND_CARD = "Sun Titan"  # in the host's hand
LOOKED_AT = "Top Card Of Library"  # the host's scry
TUTORED = "Demonic Tutor Target"  # what the host's library search takes
SEED = 4242424242


class TwoHumans:
    """A driver for a table of two people and an AI: the host's board (its
    hand and its scry) on the stream, a library search the host answers
    (`choice` names the card it takes), then a question the host is left
    waiting on that names the hand card. `crash=True` raises after the
    board instead: a game that stops with no `game.finished`."""

    crash = False

    def __init__(self, stream, router, **kw):
        self.stream, self.router, self.kw = stream, router, kw

    async def run(self):
        import asyncio

        from fullpod_server.decisions import DecisionOption

        guests = self.kw.get("guests") or []
        await self.stream.append(
            "game.created",
            {
                "players": ["You", "P2", "AI-1"],
                "owner": self.kw.get("owner"),
                "visibility": self.kw.get("visibility"),
                "seat_people": {"You": self.kw.get("host_person"), "P2": guests[0]["person"] if guests else None},
                "human_seats": ["You", "P2"],
                "seed": SEED,
                "deck_hashes": {"You": "hash-you", "P2": "hash-p2"},
            },
        )
        await self.stream.append(
            "board.state",
            {
                "board": [
                    {
                        "name": "Host",
                        "seat": "You",
                        "is_you": True,
                        "life": 40,
                        "hand": [{"id": "c1", "name": HAND_CARD}],
                    },
                    {"name": "Guest", "seat": "P2", "life": 40, "hand_size": 7},
                ],
                "looked_at": [{"name": "Scry", "cards": [{"id": "c9", "name": LOOKED_AT}]}],
                "game_seq": 1,
            },
            seat="You",
        )
        if self.crash:
            raise RuntimeError("the engine went away")
        await self.router.ask(
            "You", "Search your library for a card", [DecisionOption("t1", TUTORED), DecisionOption("t2", "Island")]
        )
        await self.router.ask(
            "You", "What do you play?", [DecisionOption("p1", f"Cast {HAND_CARD}"), DecisionOption("no", "Pass")]
        )
        await asyncio.sleep(3600)


class CrashingTable(TwoHumans):
    crash = True


def table_game(client, driver_waits_for: str = "decision.requested", visibility: str = "private") -> dict:
    """Start a `TwoHumans` table: the owner hosts, bob@example.com sits at P2.
    Waits until the stream has `driver_waits_for`, answers the host's
    library search with the card (so the stream has its `decision.taken`)
    and waits for the next question. Returns the game id and each side's
    cookies; the client is left signed in as the guest."""
    import json
    import time

    host = sign_in(client)
    host_cookies = dict(client.cookies)
    t = client.post("/api/tables", json={"name": "Host", "seats": 2, "visibility": visibility}).json()
    client.cookies.clear()
    guest = sign_in(client, "bob@example.com")
    client.post(f"/api/tables/{t['code']}/join", json={"name": "Bob"})
    client.post(f"/api/tables/{t['code']}/ready", json={"ready": True})
    guest_cookies = dict(client.cookies)
    client.cookies.clear()
    client.cookies.update(host_cookies)
    client.post(f"/api/tables/{t['code']}/ready", json={"ready": True})
    r = client.post(f"/api/tables/{t['code']}/start")
    assert r.status_code == 200, r.text
    gid = r.json()["game_id"]

    def events():
        return client.get(f"/api/games/{gid}/events").json()["events"]

    deadline = time.time() + 5
    while time.time() < deadline and not any(e["type"] == driver_waits_for for e in events()):
        time.sleep(0.02)
    if driver_waits_for == "decision.requested":
        with client.websocket_connect(f"/ws/games/{gid}") as ws:
            ask = recv_until(ws, "decision.requested")
            ws.send_text(json.dumps({"type": "decision", "request_id": ask["data"]["request_id"], "choice": "t1"}))
            recv_until(ws, "decision.taken")
            recv_until(ws, "decision.requested")
    client.cookies.clear()
    client.cookies.update(guest_cookies)
    return {"game_id": gid, "host": host, "guest": guest, "host_cookies": host_cookies, "guest_cookies": guest_cookies}
