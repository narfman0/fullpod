"""OpenRouter: the OpenAI-compatible chat-completions API over httpx (no SDK
— one POST). It proves the seam and is the cheapest way to try another
model family: the defaults route to the same Claude tiers, a
`FULLPOD_<TIER>_MODEL` override picks anything on openrouter.ai/models.

Pricing comes back on every response (`usage.cost`, USD), so the ledger
records the exact charge instead of estimating. `cache_control` on the
system message is passed through to Anthropic models and ignored by the
rest."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx

from fullpod_server.llm import Completion, Provider, Tool, Usage

BASE_URL = "https://openrouter.ai/api/v1"
RETRIES = 2  # 429/5xx and transport errors, 1 s then 2 s — the same policy the Anthropic SDK applies


class OpenRouterProvider(Provider):
    name = "openrouter"
    key_env = "OPENROUTER_API_KEY"
    defaults = {
        "pilot": "deepseek/deepseek-v4-flash",  # owner 2026-09-18: Flash per turn and for the review, for now
        "gameplan": "anthropic/claude-sonnet-5",
        "draft": "anthropic/claude-opus-5",
        "changelog": "anthropic/claude-haiku-4.5",
        "review": "deepseek/deepseek-v4-flash",
    }

    def __init__(self) -> None:
        self._async_client: httpx.AsyncClient | None = None

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.key()}", "X-Title": "Full Pod"}

    def _body(
        self, tier: str, system: str, user: str, max_tokens: int, tool: Tool | None, cache_system: bool
    ) -> dict[str, Any]:
        system_content: Any = system
        if cache_system:
            system_content = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
        body: dict[str, Any] = {
            "model": self.model(tier),
            "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system_content}, {"role": "user", "content": user}],
        }
        if tool is not None:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {"name": tool.name, "description": tool.description, "parameters": tool.input_schema},
                }
            ]
            body["tool_choice"] = {"type": "function", "function": {"name": tool.name}}
        return body

    def _completion(self, data: dict, model: str) -> Completion:
        if "error" in data and not data.get("choices"):
            raise RuntimeError(
                f"openrouter: {data['error'].get('message') if isinstance(data['error'], dict) else data['error']}"
            )
        message = (data.get("choices") or [{}])[0].get("message") or {}
        text = message.get("content") or ""
        tool_input = None
        for call in message.get("tool_calls") or []:
            args = (call.get("function") or {}).get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = None
            if isinstance(args, dict):
                tool_input = args
                break
        u = data.get("usage") or {}
        details = u.get("prompt_tokens_details") or {}
        cache_read = int(details.get("cached_tokens") or 0)
        cache_write = int(details.get("cache_write_tokens") or 0)
        usage = Usage(
            input_tokens=max(0, int(u.get("prompt_tokens") or 0) - cache_read - cache_write),
            output_tokens=int(u.get("completion_tokens") or 0),
            cache_read=cache_read,
            cache_write=cache_write,
        )
        cost = u.get("cost")
        usd = float(cost) if isinstance(cost, int | float) else None
        return Completion(
            text=text if isinstance(text, str) else "",
            usage=usage,
            model=str(data.get("model") or model),
            provider=self.name,
            tool_input=tool_input,
            usd=usd,
        )

    @staticmethod
    def _retryable(exc: Exception) -> bool:
        if isinstance(exc, httpx.HTTPStatusError):
            return exc.response.status_code == 429 or exc.response.status_code >= 500
        return isinstance(exc, httpx.TransportError)

    def complete(self, tier, system, user, *, max_tokens, timeout, tool=None, cache_system=False) -> Completion:
        body = self._body(tier, system, user, max_tokens, tool, cache_system)
        with httpx.Client(base_url=BASE_URL, headers=self._headers(), timeout=timeout) as client:
            for attempt in range(RETRIES + 1):
                try:
                    response = client.post("/chat/completions", json=body)
                    response.raise_for_status()
                    return self._completion(response.json(), body["model"])
                except (httpx.HTTPStatusError, httpx.TransportError) as exc:
                    if attempt == RETRIES or not self._retryable(exc):
                        raise
                    time.sleep(2**attempt)
        raise AssertionError("unreachable")

    async def acomplete(self, tier, system, user, *, max_tokens, timeout, tool=None, cache_system=False) -> Completion:
        body = self._body(tier, system, user, max_tokens, tool, cache_system)
        if self._async_client is None:
            self._async_client = httpx.AsyncClient(base_url=BASE_URL, headers=self._headers(), timeout=timeout)
        for attempt in range(RETRIES + 1):
            try:
                response = await self._async_client.post("/chat/completions", json=body)
                response.raise_for_status()
                return self._completion(response.json(), body["model"])
            except (httpx.HTTPStatusError, httpx.TransportError) as exc:
                if attempt == RETRIES or not self._retryable(exc):
                    raise
                await asyncio.sleep(2**attempt)
        raise AssertionError("unreachable")
