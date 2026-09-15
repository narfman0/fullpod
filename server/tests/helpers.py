"""Shared test plumbing: an engine-less app with the scripted driver, and
cookie-based sign-in (auth is always on)."""

from __future__ import annotations

from scripted_game import scripted_driver

from fullpod_server.app import create_app
from fullpod_server.auth import SESSION_COOKIE, UserStore, make_cookie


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
