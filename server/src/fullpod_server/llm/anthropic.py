"""Anthropic, first-party, through the official SDK. The system prompt can
carry a prompt-cache breakpoint (the pilot's gameplan prefix); a forced
tool call is `tool_choice: {"type": "tool"}`."""

from __future__ import annotations

from typing import Any

from fullpod_server.llm import Completion, Provider, Tool, Usage
from fullpod_server.usage import estimate_usd

RETRIES = 2  # the SDK retries 408/429/5xx and connection errors itself


class AnthropicProvider(Provider):
    name = "anthropic"
    key_env = "ANTHROPIC_API_KEY"
    defaults = {
        "pilot": "claude-haiku-4-5",
        "gameplan": "claude-sonnet-5",
        "draft": "claude-opus-5",
        "changelog": "claude-haiku-4-5",
        "review": "claude-haiku-4-5",  # the bake-off candidate against DeepSeek Flash (docs/game-review.md "Tier and cost")
    }

    def __init__(self) -> None:
        self._async_client: Any = None  # one per provider instance: the pilot keeps its connection pool

    def price(self, model: str, usage: Usage) -> float | None:
        return estimate_usd(model, usage.input_tokens, usage.output_tokens, usage.cache_read, usage.cache_write)

    def _params(
        self, tier: str, system: str, user: str, max_tokens: int, tool: Tool | None, cache_system: bool
    ) -> dict[str, Any]:
        system_block: dict[str, Any] = {"type": "text", "text": system}
        if cache_system:
            system_block["cache_control"] = {"type": "ephemeral"}
        params: dict[str, Any] = {
            "model": self.model(tier),
            "max_tokens": max_tokens,
            "system": [system_block],
            "messages": [{"role": "user", "content": user}],
        }
        if tool is not None:
            params["tools"] = [{"name": tool.name, "description": tool.description, "input_schema": tool.input_schema}]
            params["tool_choice"] = {"type": "tool", "name": tool.name}
        return params

    def _completion(self, response: Any, model: str) -> Completion:
        text = "".join(b.text for b in response.content if b.type == "text")
        tool_input = next(
            (b.input for b in response.content if b.type == "tool_use" and isinstance(b.input, dict)), None
        )
        u = response.usage
        usage = Usage(
            input_tokens=int(getattr(u, "input_tokens", 0) or 0),
            output_tokens=int(getattr(u, "output_tokens", 0) or 0),
            cache_read=int(getattr(u, "cache_read_input_tokens", 0) or 0),
            cache_write=int(getattr(u, "cache_creation_input_tokens", 0) or 0),
        )
        return Completion(
            text=text, usage=usage, model=model, provider=self.name, tool_input=tool_input, usd=self.price(model, usage)
        )

    def complete(self, tier, system, user, *, max_tokens, timeout, tool=None, cache_system=False) -> Completion:
        import anthropic

        client = anthropic.Anthropic(api_key=self.key(), max_retries=RETRIES, timeout=timeout)
        params = self._params(tier, system, user, max_tokens, tool, cache_system)
        return self._completion(client.messages.create(**params), params["model"])

    async def acomplete(self, tier, system, user, *, max_tokens, timeout, tool=None, cache_system=False) -> Completion:
        import anthropic

        if self._async_client is None:
            self._async_client = anthropic.AsyncAnthropic(api_key=self.key(), max_retries=RETRIES, timeout=timeout)
        params = self._params(tier, system, user, max_tokens, tool, cache_system)
        return self._completion(await self._async_client.messages.create(**params), params["model"])
