"""The LLM seam: provider selection from keys, tiers and their overrides, and
each provider's translation of a request and a response (no network)."""

from types import SimpleNamespace

import httpx
import pytest
from helpers import FakeProvider

from fullpod_server import llm
from fullpod_server.flags import FlagStore
from fullpod_server.llm import Tool
from fullpod_server.llm.anthropic import AnthropicProvider
from fullpod_server.llm.openrouter import OpenRouterProvider

CHOOSE = Tool(name="choose_action", description="pick one", input_schema={"type": "object", "properties": {}})


@pytest.fixture
def no_keys(monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "repo_root", lambda: tmp_path)  # no dev .env
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)


def test_selection_is_the_keys_then_the_flag(no_keys, monkeypatch, tmp_path):
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'flags.sqlite3'}")
    assert llm.providers() == [] and llm.provider() is None and not llm.enabled()
    with pytest.raises(AssertionError, match="no LLM provider"):
        llm.require()
    monkeypatch.setenv("OPENROUTER_API_KEY", "or")
    assert llm.provider().name == "openrouter" and llm.enabled()  # one key: that provider, whatever the flag says
    monkeypatch.setenv("ANTHROPIC_API_KEY", "an")
    assert {p.name for p in llm.providers()} == {"anthropic", "openrouter"}
    assert llm.provider().name == "anthropic"  # both keys: the flag's choice, anthropic by default
    FlagStore().set("llm_provider", "openrouter")
    assert llm.provider().name == "openrouter"  # switched at runtime, no restart
    FlagStore().set("llm_provider", "none")
    assert llm.provider() is None and not llm.enabled()  # off with the keys in place
    with pytest.raises(ValueError, match="takes one of none, anthropic, openrouter"):
        FlagStore().set("llm_provider", "gemini")
    FlagStore().set("llm_provider", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")  # "" forces one off; the lone remaining provider is used
    assert llm.provider().name == "anthropic"


def test_tiers_and_overrides(no_keys, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "an")
    assert llm.model_for("pilot") == "claude-haiku-4-5"
    assert llm.model_for("gameplan") == "claude-sonnet-5" and llm.model_for("draft") == "claude-opus-5"
    monkeypatch.setenv("FULLPOD_GAMEPLAN_MODEL", "claude-opus-5")
    assert llm.model_for("gameplan") == "claude-opus-5"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or")
    assert llm.model_for("gameplan") == "claude-opus-5"  # the override applies to whichever provider is active
    assert llm.model_for("pilot") == llm.model_for("review") == "deepseek/deepseek-v4-flash"  # baked in per provider
    with pytest.raises(AssertionError):
        llm.provider().model("judge")


def test_fake_provider_stands_in():
    fake = FakeProvider(["## plan", {"option": "idx:1", "reason": "curve"}])
    plan = fake.complete("gameplan", "sys", "deck", max_tokens=10, timeout=1)
    assert plan.text == "## plan" and plan.model == "fake-gameplan" and plan.provider == "fake"
    move = fake.complete("pilot", "sys", "q", max_tokens=10, timeout=1, tool=CHOOSE, cache_system=True)
    assert move.tool_input == {"option": "idx:1", "reason": "curve"}
    assert fake.calls[1]["tool"] is CHOOSE and fake.calls[1]["cache_system"]


def test_anthropic_request_and_response_shape(monkeypatch):
    monkeypatch.setenv("FULLPOD_PILOT_MODEL", "claude-haiku-4-5")
    p = AnthropicProvider()
    params = p._params("pilot", "rules", "question", 200, CHOOSE, True)
    assert params["model"] == "claude-haiku-4-5" and params["max_tokens"] == 200
    assert params["system"] == [{"type": "text", "text": "rules", "cache_control": {"type": "ephemeral"}}]
    assert params["tool_choice"] == {"type": "tool", "name": "choose_action"}
    assert params["tools"][0]["input_schema"] == CHOOSE.input_schema
    plain = p._params("gameplan", "sys", "deck", 2500, None, False)
    assert "cache_control" not in plain["system"][0] and "tools" not in plain

    response = SimpleNamespace(
        content=[
            SimpleNamespace(type="text", text="thinking…"),
            SimpleNamespace(type="tool_use", input={"option": "no", "reason": "hold"}),
        ],
        usage=SimpleNamespace(
            input_tokens=120, output_tokens=30, cache_read_input_tokens=4000, cache_creation_input_tokens=None
        ),
    )
    c = p._completion(response, "claude-haiku-4-5")
    assert c.text == "thinking…" and c.tool_input == {"option": "no", "reason": "hold"}
    assert (c.usage.input_tokens, c.usage.output_tokens, c.usage.cache_read, c.usage.cache_write) == (120, 30, 4000, 0)
    assert c.provider == "anthropic" and c.usd is not None and c.usd > 0


def test_openrouter_request_and_response_shape(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "or")
    monkeypatch.delenv("FULLPOD_PILOT_MODEL", raising=False)
    p = OpenRouterProvider()
    body = p._body("pilot", "rules", "question", 200, CHOOSE, True)
    assert body["model"] == "deepseek/deepseek-v4-flash"
    assert body["messages"][0] == {
        "role": "system",
        "content": [{"type": "text", "text": "rules", "cache_control": {"type": "ephemeral"}}],
    }
    assert body["messages"][1] == {"role": "user", "content": "question"}
    assert body["tools"][0]["function"]["parameters"] == CHOOSE.input_schema
    assert body["tool_choice"] == {"type": "function", "function": {"name": "choose_action"}}
    plain = p._body("draft", "sys", "deck", 6000, None, False)
    assert plain["messages"][0] == {"role": "system", "content": "sys"} and "tools" not in plain
    assert p._headers()["Authorization"] == "Bearer or"

    data = {
        "model": "anthropic/claude-haiku-4.5",
        "choices": [
            {
                "message": {
                    "content": None,
                    "tool_calls": [{"function": {"name": "choose_action", "arguments": '{"option": "idx:2"}'}}],
                }
            }
        ],
        "usage": {
            "prompt_tokens": 4120,
            "completion_tokens": 30,
            "prompt_tokens_details": {"cached_tokens": 4000, "cache_write_tokens": 0},
            "cost": 0.00042,
        },
    }
    c = p._completion(data, "anthropic/claude-haiku-4.5")
    assert c.tool_input == {"option": "idx:2"} and c.text == ""
    assert (c.usage.input_tokens, c.usage.cache_read, c.usage.output_tokens) == (120, 4000, 30)
    assert c.usd == 0.00042 and c.provider == "openrouter"
    with pytest.raises(RuntimeError, match="openrouter: rate limited"):
        p._completion({"error": {"message": "rate limited"}}, "m")


def test_openrouter_retries_only_what_is_transient():
    r = OpenRouterProvider._retryable
    req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    status = lambda code: httpx.HTTPStatusError("x", request=req, response=httpx.Response(code, request=req))  # noqa: E731
    assert r(status(429)) and r(status(503)) and not r(status(400)) and not r(status(401))
    assert r(httpx.ConnectError("down", request=req)) and not r(ValueError("bad json"))
