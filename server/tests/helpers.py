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

    def __init__(self, answers=()):
        self.answers = list(answers)
        self.calls: list[dict] = []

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
        )

    def complete(self, tier, system, user, *, max_tokens, timeout, tool=None, cache_system=False):
        return self._next(tier, system, user, tool, cache_system)

    async def acomplete(self, tier, system, user, *, max_tokens, timeout, tool=None, cache_system=False):
        return self._next(tier, system, user, tool, cache_system)


def index_games(client) -> None:
    """Games a test wrote straight to disk reach the `games` index the way a
    box's existing games do: the backfill the app runs at boot."""
    client.app.state.services.registry.index.backfill()
