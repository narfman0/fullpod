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
the repo root) — keys initialize providers, nothing more. One key means
that provider; no key means LLM features off; the `llm_provider` feature
flag (Admin page, `flags.py`: `none` / `anthropic` / `openrouter`) chooses
between configured providers and `none` switches LLM features off with
the keys in place — a runtime switch, no redeploy (owner decision
2026-09-18). `features.llm_enabled()` is `provider() is not None`; who may
*use* LLM features is a separate gate (`deps.llm_allowed`: the plan, and
the `llm_owner_only` flag).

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


def providers() -> list[Provider]:
    """Every provider with a key."""
    return [p for p in _all() if p.available()]


def provider() -> Provider | None:
    """The active provider: the `llm_provider` flag's choice among the
    configured ones; `none` is off; a lone configured provider is used
    whatever the flag says (it can't pick one without a key)."""
    configured = providers()
    if not configured:
        return None
    from fullpod_server.flags import FlagStore  # the store, not the env: flipped at runtime

    wanted = FlagStore().value("llm_provider")
    if wanted == "none":
        return None
    return next((p for p in configured if p.name == wanted), configured[0] if len(configured) == 1 else None)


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
