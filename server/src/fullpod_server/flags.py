"""Feature flags the owner flips at runtime from the Admin page.

A flag is a boolean, or a choice among a few strings, with a code default,
persisted in the document store (collection `flags`) so it survives
restarts and needs no redeploy. Add a flag by appending to FLAGS; the Admin
page renders whatever is registered (a button for a boolean, a select for
a choice). Environment variables are for things fixed at deploy time (keys,
paths, sizes) — anything an operator wants to flip while the server runs
belongs here instead.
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
    default: bool | str = False
    caution: str = ""  # shown in red on the Admin page when set
    choices: tuple[str, ...] = ()  # a choice flag: the value is one of these; empty = a boolean

    @property
    def boolean(self) -> bool:
        return not self.choices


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
        "open_signup",
        "Open sign-up",
        "Any address on the sign-in screen gets a sign-in link, not only allowlisted ones; the account is "
        "created when the link is clicked, so the address is proven. Addresses that sign in this way join "
        "the allowlist so they keep working when this is switched off again. Off, an address not on the "
        "allowlist gets nothing and lands in Access requests.",
    ),
    Flag(
        "maintenance",
        "Maintenance mode",
        "New games are refused with 'back soon'; running games finish; the lobby shows a banner.",
    ),
    Flag(
        "llm_provider",
        "LLM provider",
        "Which configured provider new games, gameplans, drafts and reviews go through: anthropic (Haiku per "
        "turn, Sonnet for reviews) or openrouter (DeepSeek Flash for both); none switches LLM features off "
        "with the keys left in place. A provider without a key can't be chosen — with one key set, that "
        "provider is used whatever this says. A running game keeps the pilot it started with; a review is "
        "cached per model, so switching reviews a game again beside the first.",
        default="anthropic",
        choices=("none", "anthropic", "openrouter"),
    ),
    Flag(
        "llm_owner_only",
        "LLM features for the owner and testers only",
        "LLM opponents, deck generation and reviews are switched off for every other account (they see "
        "the controls locked, as on the free plan); the owner and the accounts marked tester in People "
        "below keep them. For trying a model or a prompt before anyone else pays for it.",
    ),
    Flag(
        "ads",
        "Ad slots for free accounts",
        "Accounts on the free plan see the ad slot (in the lobby — never on the board). No ad network "
        "is connected: the slot shows the house ad, which opens Plans. Supporter and pro accounts, and "
        "the owner, never see it.",
    ),
)
_BY_KEY = {f.key: f for f in FLAGS}


class FlagStore:
    def __init__(self, store: DocumentStore | None = None):
        self.store = store or default_store()

    def value(self, key: str) -> bool | str:
        """The flag's current value: the stored one when it is still valid, else the code default."""
        flag = _BY_KEY[key]
        doc = self.store.get(COLLECTION, key) or {}
        stored = doc.get("value", doc.get("enabled"))  # `enabled` is how boolean flags were stored before choices
        if flag.boolean:
            return bool(stored) if isinstance(stored, bool) else flag.default
        return stored if stored in flag.choices else flag.default

    def enabled(self, key: str) -> bool:
        assert _BY_KEY[key].boolean, f"{key} is a choice flag: use value()"
        return bool(self.value(key))

    def set(self, key: str, value: bool | str, by: str = "") -> dict:
        """Store a value; KeyError for an unknown flag, ValueError for one the flag doesn't take."""
        if key not in _BY_KEY:
            raise KeyError(key)
        flag = _BY_KEY[key]
        if flag.boolean:
            value = bool(value)
        elif value not in flag.choices:
            raise ValueError(f"{key} takes one of {', '.join(flag.choices)}, not {value!r}")
        self.store.put(COLLECTION, key, {"value": value, "updated": time.time(), "updated_by": by})
        return self.describe(key)

    def describe(self, key: str) -> dict:
        flag = _BY_KEY[key]
        doc = self.store.get(COLLECTION, key) or {}
        value = self.value(key)
        return {
            **asdict(flag),
            "value": value,
            "enabled": value is True,  # boolean flags; a choice flag's state is `value`
            "updated": doc.get("updated"),
            "updated_by": doc.get("updated_by", ""),
        }

    def list(self) -> list[dict]:
        return [self.describe(f.key) for f in FLAGS]

    def public(self) -> dict[str, bool]:
        """The subset the signed-out client needs (GET /api/status)."""
        return {
            "open_signin": self.enabled("open_signin"),
            "open_signup": self.enabled("open_signup"),
            "maintenance": self.enabled("maintenance"),
        }
