"""The LLM seam: every model call (pilot decisions, gameplans, deck drafts)
goes through one `Provider`, and "is an LLM available?" means "does any
configured provider have a key", not "is `ANTHROPIC_API_KEY` set".

Product code names a **tier**, never a model: `pilot` (per-decision, cheap),
`gameplan` (one-time per deck, cached), `draft` (one-time per AI deck),
`changelog` (one call per promotion, `fullpod_server/changelog.py`), `review`
(one call per finished game and seat, cached; `review.py`).
Each provider maps a tier to its default model; `FULLPOD_<TIER>_MODEL`
overrides the mapping for whichever provider is active (owner decision
2026-09-15: Haiku pilots, Sonnet plans, Opus drafts).

Selection: `providers()` is every provider whose key resolves (the
environment wins; `""` forces it off; unset falls back to the dev `.env` at
the repo root). One key means that provider; no key means LLM features
off; two keys is a misconfiguration and `provider()` raises — the server
checks at boot, so a box never silently picks one (owner decision
2026-09-18). `features.llm_enabled()` is `provider() is not None`.

Adding a provider is one module here and one entry in `ALL`; nothing
outside `llm/` names a provider.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from fullpod_server.features import dotenv_values
from fullpod_server.paths import repo_root

TIERS = ("pilot", "gameplan", "draft", "changelog", "review")


@dataclass
class Usage:
    """Token counts as the ledger records them: `input_tokens` is the UNCACHED remainder."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read: int = 0
    cache_write: int = 0


@dataclass
class Completion:
    text: str
    usage: Usage
    model: str
    provider: str
    tool_input: dict | None = None  # the arguments of the forced tool call, when one was asked for
    usd: float | None = None  # the provider's own price for the call, when it reports one


@dataclass
class Tool:
    """A forced single tool call, in the neutral (Anthropic-shaped) form; each provider translates."""

    name: str
    description: str
    input_schema: dict = field(default_factory=dict)


class Provider:
    """One backend. Subclasses set `name`, `key_env`, `defaults` and implement
    `complete`/`acomplete`; the base class owns keys, tiers and pricing hooks."""

    name: str = ""
    key_env: str = ""
    defaults: dict[str, str] = {}

    def key(self) -> str:
        value = os.environ.get(self.key_env)
        if value is not None:
            return value.strip()
        return dotenv_values(repo_root() / ".env").get(self.key_env, "").strip()

    def available(self) -> bool:
        return bool(self.key())

    def model(self, tier: str) -> str:
        assert tier in TIERS, tier
        return os.environ.get(f"FULLPOD_{tier.upper()}_MODEL") or self.defaults[tier]

    def price(self, model: str, usage: Usage) -> float | None:
        """USD for one call, or None when this provider can't price the model."""
        return None

    def complete(
        self,
        tier: str,
        system: str,
        user: str,
        *,
        max_tokens: int,
        timeout: float,
        tool: Tool | None = None,
        cache_system: bool = False,
    ) -> Completion:
        raise NotImplementedError

    async def acomplete(
        self,
        tier: str,
        system: str,
        user: str,
        *,
        max_tokens: int,
        timeout: float,
        tool: Tool | None = None,
        cache_system: bool = False,
    ) -> Completion:
        raise NotImplementedError


def _all() -> list[Provider]:
    from fullpod_server.llm.anthropic import AnthropicProvider
    from fullpod_server.llm.openrouter import OpenRouterProvider

    return [AnthropicProvider(), OpenRouterProvider()]


class ProviderConflict(RuntimeError):
    """More than one provider key is set; the server refuses to guess."""


def providers() -> list[Provider]:
    """Every provider with a key."""
    return [p for p in _all() if p.available()]


def provider() -> Provider | None:
    """The one configured provider, None when there is none; ProviderConflict when there are several."""
    configured = providers()
    if len(configured) > 1:
        keys = " and ".join(p.key_env for p in configured)
        raise ProviderConflict(f"{keys} are both set — unset one; this server uses exactly one LLM provider")
    return configured[0] if configured else None


def enabled() -> bool:
    return provider() is not None


def require() -> Provider:
    """The active provider, or an AssertionError naming the switch (callers gate on `enabled()` first)."""
    p = provider()
    assert p is not None, "no LLM provider configured (ANTHROPIC_API_KEY or OPENROUTER_API_KEY, env or .env)"
    return p


def model_for(tier: str) -> str | None:
    """The model the active provider would use for `tier` (for records that name their model)."""
    p = provider()
    return p.model(tier) if p else None
