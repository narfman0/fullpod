"""Following and other people's histories (docs/share-replays.md).

Following is a bookmark: no approval, nothing changes for the person
followed. What a follower — or anyone — may see of a person's history is
the person's own setting (`history_visibility`, public by default) and the
per-game rule that already exists (`game.visibility`, the host's; a
participant can also hide one game from their public history). Reading a
replay is governed by the game alone (`routes.games.history_visible`);
this module only decides what is *listed*.
"""

from __future__ import annotations

import time

from fullpod_server.history import is_participant
from fullpod_server.storage import DocumentStore, default_store

FOLLOWS = "follows"
HISTORY_VISIBILITIES = ("public", "private")


class FollowStore:
    """`follows/<follower>:<followee>` documents; idempotent both ways."""

    def __init__(self, store: DocumentStore | None = None):
        self.store = store or default_store()

    @staticmethod
    def _id(follower: str, followee: str) -> str:
        return f"{follower}:{followee}"

    def follow(self, follower: str, followee: str) -> bool:
        """True when this created the follow (False: it already existed)."""
        if self.is_following(follower, followee):
            return False
        self.store.put(
            FOLLOWS, self._id(follower, followee), {"follower": follower, "followee": followee, "created": time.time()}
        )
        return True

    def unfollow(self, follower: str, followee: str) -> bool:
        return self.store.delete(FOLLOWS, self._id(follower, followee))

    def is_following(self, follower: str, followee: str) -> bool:
        return self.store.get(FOLLOWS, self._id(follower, followee)) is not None

    def following(self, follower: str) -> list[str]:
        """Who `follower` follows, oldest first."""
        rows = self.store.list(FOLLOWS, where={"follower": follower})
        return [r["followee"] for r in sorted(rows, key=lambda r: r.get("created") or 0)]

    def count_following(self, follower: str) -> int:
        return len(self.store.list(FOLLOWS, where={"follower": follower}))

    def followers(self, followee: str) -> list[str]:
        """Who follows `followee` (one filtered read)."""
        return [r["follower"] for r in self.store.list(FOLLOWS, where={"followee": followee})]


def history_visibility(user: dict | None) -> str:
    v = (user or {}).get("history_visibility")
    return v if v in HISTORY_VISIBILITIES else "public"


def hidden_games(user: dict | None) -> set[str]:
    return set((user or {}).get("hidden_games") or [])


def listed_for(summary: dict, person: dict, viewer_id: str, viewer_is_owner: bool) -> bool:
    """Whether one of `person`'s games is in their history as `viewer` sees it.
    The person and the owner see everything (rows carry `hidden` so the
    person can undo it); everyone else sees a public account's public games,
    minus the ones the person hid — plus any game the viewer sat at."""
    if viewer_id == person["user_id"] or viewer_is_owner:
        return True
    if is_participant(summary, viewer_id):
        return True
    if history_visibility(person) == "private" or summary["game_id"] in hidden_games(person):
        return False
    return summary.get("visibility") == "public"
