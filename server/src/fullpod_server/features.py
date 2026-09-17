"""Server-wide feature switches, read from the environment at call time so
tests can flip them with monkeypatch.

LLM opponents are on exactly when an LLM provider has a key (`llm/`:
`ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`) — there is no separate switch.
The environment wins (set a key to "" to force it off even on a dev box);
otherwise the dev convenience file `.env` at the repo root is consulted.
Without a provider every opponent seat is XMage's built-in AI, deck
generation is disabled and there are no budget checks. The client learns
this from GET /api/status and hides the LLM controls.
"""

from __future__ import annotations

from pathlib import Path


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


def llm_enabled() -> bool:
    from fullpod_server.llm import enabled  # llm reads keys through dotenv_values above

    return enabled()


def features() -> dict:
    return {"llm": llm_enabled()}
