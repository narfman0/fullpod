"""Server-wide feature switches, read from the environment at call time so
tests can flip them with monkeypatch.

LLM opponents are on exactly when an Anthropic key is configured — there is
no separate switch. `ANTHROPIC_API_KEY` in the environment wins (set it to
"" to force LLM features off even on a dev box); otherwise the dev
convenience file `engine/mage-bench/.env` is consulted. Without a key every
opponent seat is XMage's built-in AI, deck generation is disabled, no warm
AI bridges are spawned and there are no budget checks. The client learns
this from GET /api/status and hides the LLM controls.
"""

from __future__ import annotations

import os
from pathlib import Path

from fullpod_server.paths import mage_root


def dotenv_values(path: Path) -> dict[str, str]:
    """`KEY=value` lines (quotes stripped, `#` comments skipped); {} if absent."""
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip("\"'")
    return values


def anthropic_api_key() -> str:
    """The configured key, or "" when LLM features are off."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if key is not None:
        return key.strip()
    return dotenv_values(mage_root() / ".env").get("ANTHROPIC_API_KEY", "").strip()


def llm_enabled() -> bool:
    return bool(anthropic_api_key())


def features() -> dict:
    return {"llm": llm_enabled()}
