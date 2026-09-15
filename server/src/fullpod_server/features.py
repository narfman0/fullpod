"""Server-wide feature switches, read from the environment at call time so
tests can flip them with monkeypatch and so a deploy can turn LLM opponents
off with one variable.

FULLPOD_LLM=off  → no Anthropic key needed: every opponent seat is XMage's
                   built-in AI, deck generation is disabled, no warm AI
                   bridges, no budget checks. The client learns this from
                   GET /api/status and hides the LLM controls.
"""

from __future__ import annotations

import os

_OFF = {"off", "0", "false", "no"}


def llm_enabled() -> bool:
    return os.environ.get("FULLPOD_LLM", "on").strip().lower() not in _OFF


def features() -> dict:
    return {"llm": llm_enabled()}
