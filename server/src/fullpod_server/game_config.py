"""Normalize the create-game payload.

New shape:  {"seat": {...}, "opponents": [{...}, ...], "player_name": "..."}
  seat:      {"deck_id": ..} | {"precon_id": ..} | {} (random precon)
  opponent:  {"precon_id": ..} | {"ai_deck_id": ..} | {"bracket": 1-5} | {} (random precon)
             + optional "cpu": true — XMage's built-in AI pilots the seat (no LLM, free)
Old flat shape (deck_id / human_precon_id / precon_id / ai_deck_id / ai_bracket)
is accepted as an alias for one opponent.
"""

from __future__ import annotations

import os

from fullpod_server.features import llm_enabled

MAX_OPPONENTS = 3
# Dev boxes: FULLPOD_DEFAULT_OPPONENT=cpu makes unspecified seats XMage's built-in AI (free).
DEFAULT_CPU = os.environ.get("FULLPOD_DEFAULT_OPPONENT", "").lower() == "cpu"


def normalize_game_config(config: dict | None) -> dict:
    config = dict(config or {})
    seat = dict(config.get("seat") or {})
    if not seat:
        if config.get("deck_id"):
            seat = {"deck_id": str(config["deck_id"])}
        elif config.get("human_precon_id"):
            seat = {"precon_id": str(config["human_precon_id"])}

    opponents = config.get("opponents")
    if opponents is None:
        one: dict = {}
        if config.get("precon_id"):
            one = {"precon_id": str(config["precon_id"])}
        elif config.get("ai_deck_id"):
            one = {"ai_deck_id": str(config["ai_deck_id"])}
        elif config.get("ai_bracket") is not None:
            one = {"bracket": int(config["ai_bracket"])}
        opponents = [one]
    assert isinstance(opponents, list), "opponents must be a list"
    opponents = [dict(o or {}) for o in opponents]
    assert 1 <= len(opponents) <= MAX_OPPONENTS, f"1-{MAX_OPPONENTS} opponents, got {len(opponents)}"
    for o in opponents:
        if "bracket" in o:
            o["bracket"] = int(o["bracket"])
            assert o["bracket"] in range(1, 6), "bracket must be 1-5"
        o["cpu"] = bool(o["cpu"]) if "cpu" in o else DEFAULT_CPU
        if not llm_enabled():
            o["cpu"] = True  # no Anthropic key: XMage's AI pilots every opponent

    player_name = str(config.get("player_name") or "").strip()[:24] or None
    return {"mode": config.get("mode"), "seat": seat, "opponents": opponents, "player_name": player_name}
