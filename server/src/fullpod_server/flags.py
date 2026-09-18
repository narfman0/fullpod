"""Feature flags the owner flips at runtime from the Admin page.

A flag is a boolean with a code default, persisted in the document store
(collection `flags`) so it survives restarts and needs no redeploy. Add a
flag by appending to FLAGS; the Admin page renders whatever is registered.
Environment variables are for things fixed at deploy time (keys, paths,
sizes) — anything an operator wants to flip while the server runs belongs
here instead.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass

from fullpod_server.storage import DocumentStore, default_store

COLLECTION = "flags"


@dataclass(frozen=True)
class Flag:
    key: str
    label: str
    description: str
    default: bool = False
    caution: str = ""  # shown in red on the Admin page when set


FLAGS: tuple[Flag, ...] = (
    Flag(
        "open_signin",
        "Open sign-in",
        "Typing an email on the sign-in screen creates the account (if new) and signs in at once — "
        "no verification link, no allowlist check. Addresses used this way are added to the allowlist "
        "so they keep working when this is switched off again.",
        caution="Anyone who knows an address can sign in as that person. Testing days on a private URL only.",
    ),
    Flag(
        "maintenance",
        "Maintenance mode",
        "New games are refused with 'back soon'; running games finish; the lobby shows a banner.",
    ),
    Flag(
        "llm_openrouter",
        "Model calls through OpenRouter",
        "With both provider keys set, new games, gameplans, drafts and reviews go through OpenRouter "
        "(DeepSeek Flash per turn and for reviews) instead of Anthropic (Haiku per turn, Sonnet for reviews). "
        "With one key set this does nothing. A running game keeps the pilot it started with; a review is "
        "cached per model, so flipping this reviews a game again beside the first.",
    ),
    Flag(
        "llm_owner_only",
        "LLM features for the owner only",
        "LLM opponents, deck generation and reviews are switched off for every other account (they see "
        "the controls locked, as on the free plan); the owner keeps them. For trying a model or a prompt "
        "before anyone else pays for it.",
    ),
)
_BY_KEY = {f.key: f for f in FLAGS}


class FlagStore:
    def __init__(self, store: DocumentStore | None = None):
        self.store = store or default_store()

    def enabled(self, key: str) -> bool:
        flag = _BY_KEY[key]
        doc = self.store.get(COLLECTION, key)
        return bool(doc["enabled"]) if doc and "enabled" in doc else flag.default

    def set(self, key: str, enabled: bool, by: str = "") -> dict:
        if key not in _BY_KEY:
            raise KeyError(key)
        doc = {"enabled": bool(enabled), "updated": time.time(), "updated_by": by}
        self.store.put(COLLECTION, key, doc)
        return self.describe(key)

    def describe(self, key: str) -> dict:
        flag = _BY_KEY[key]
        doc = self.store.get(COLLECTION, key) or {}
        return {
            **asdict(flag),
            "enabled": self.enabled(key),
            "updated": doc.get("updated"),
            "updated_by": doc.get("updated_by", ""),
        }

    def list(self) -> list[dict]:
        return [self.describe(f.key) for f in FLAGS]

    def public(self) -> dict[str, bool]:
        """The subset the signed-out client needs (GET /api/status)."""
        return {"open_signin": self.enabled("open_signin"), "maintenance": self.enabled("maintenance")}
