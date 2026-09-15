"""Per-deck gameplans for AI pilots: generated once, cached by decklist hash.

The pilot otherwise sees its deck one castable card at a time. A compact plan
(win conditions, engine pieces, mulligan guide, sequencing, tutor targets,
what to hold up, what not to do) goes into the pilot's system prompt — the
stable, cached prefix — so a cheap model plays its own deck on purpose.

Cache: ~/.fullpod/gameplans/<hash>.json, keyed by the sorted decklist and
GAMEPLAN_VERSION (bump when the prompt or structure changes).

CLI (pre-generate, e.g. for precons):
  uv run python -m fullpod_server.gameplan spike/mage-bench/data/decks/commander/*.json
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path

from fullpod_server.paths import data_path
from fullpod_server.storage import DocumentStore, default_store

# v2: plans are written by Sonnet (one-time per deck, cached; user decision
# 2026-09-15 — pilots stay Haiku, the plan is where quality is cheap).
GAMEPLAN_VERSION = 3  # v3: cite-only-listed-cards + no invented combos rules
GAMEPLAN_MODEL = os.environ.get("FULLPOD_GAMEPLAN_MODEL", "claude-sonnet-5")

CACHE_DIR = data_path("gameplans")  # legacy JSON files, imported once
PLAN_COLLECTION = "gameplans"

SECTIONS = [
    "Deck identity",
    "Win conditions",
    "Key pieces and engine",
    "Mulligan guide",
    "Sequencing by turn",
    "Tutor and search targets",
    "Interaction",
    "Don'ts",
]

_DCK_LINE = re.compile(r"^(?:SB:\s*)?(\d+)\s+(?:\[[^\]]*\]\s+)?(.+?)\s*$")


def entries_from_dck(lines: list[str]) -> list[tuple[int, str]]:
    """XMage .dck lines ("1 [C13:67] Wonder", "SB: 1 [X:1] Y") -> [(count, name)].
    Sideboard lines (the commander in XMage decks) are included."""
    entries: list[tuple[int, str]] = []
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith(("#", "//", "NAME:", "LAYOUT")):
            continue
        m = _DCK_LINE.match(line)
        if not m:
            continue
        entries.append((int(m.group(1)), m.group(2)))
    return entries


def deck_hash(entries: list[tuple[int, str]]) -> str:
    """Stable id for a decklist: order-independent, version-scoped."""
    canon = "\n".join(f"{n} {name.lower()}" for n, name in sorted(entries, key=lambda e: e[1].lower()))
    return hashlib.sha256(f"v{GAMEPLAN_VERSION}\n{canon}".encode()).hexdigest()[:16]


def _card_line(name: str, count: int, card: dict | None) -> str:
    if card is None:
        return f"- {count}x {name}"
    cost = card.get("mana_cost") or ""
    type_line = card.get("type_line") or ""
    text = (card.get("oracle_text") or "").replace("\n", " ")
    if len(text) > 260:
        text = text[:257] + "…"
    head = f"- {count}x {name} {cost}".rstrip() + f" — {type_line}"
    return f"{head}: {text}" if text else head


def build_prompt(
    deck_name: str, entries: list[tuple[int, str]], lookup: Callable[[str], dict | None]
) -> tuple[str, str]:
    """(system, user) messages for the plan generator."""
    lines = [_card_line(name, count, lookup(name)) for count, name in entries]
    system = (
        "You are an expert Commander (EDH) player and coach. You write short, concrete gameplans "
        "for an AI pilot that will play the exact deck below in a 1v1 Commander game. The pilot "
        "only ever picks among engine-enumerated legal actions; your job is to tell it WHAT to "
        "want. Name specific cards. No fluff, no general Magic advice.\n\n"
        "Output Markdown with EXACTLY these level-2 headings, in this order:\n"
        + "\n".join(f"## {s}" for s in SECTIONS)
        + "\n\nGuidance per section:\n"
        "- Deck identity: archetype, speed, how it wins, in 2–3 sentences.\n"
        "- Win conditions: the actual lines, with the cards that close the game.\n"
        "- Key pieces and engine: the 6–12 cards that matter most, what each enables, and what "
        "enables them (mana, protection, draw).\n"
        "- Mulligan guide: what a keepable 7 needs (lands, ramp, an early play); what to ship.\n"
        "- Sequencing by turn: T1–T2, T3–T4, T5+ priorities; when to deploy vs hold; commander timing.\n"
        "- Tutor and search targets: for each tutor/search effect in the deck, the target by "
        "situation (behind / ahead / need lands / going for the win). If there are none, say so.\n"
        "- Interaction: what to hold up and against what; what is worth countering/removing; "
        "when NOT to fire a board wipe.\n"
        "- Don'ts: 4–8 concrete mistakes this deck's pilot must avoid.\n\n"
        "Accuracy rules (the pilot will act on every claim):\n"
        "- Name ONLY cards that appear in the decklist below. Never suggest a card that isn't in it.\n"
        "- Only call something a combo, lock or infinite loop if EVERY piece is in the list AND the "
        "interaction actually works by the printed rules text given. If you're not certain, describe "
        "it as synergy, not a combo. An invented combo is worse than no combo.\n"
        "- Don't invent abilities: use the oracle text provided; if a card's text isn't shown, say what "
        "it does only if you're sure.\n"
        "- Prefer fewer, correct instructions over many speculative ones.\n"
        "Hard limit 900 words."
    )
    user = f"# Deck: {deck_name}\n\nDecklist with oracle text:\n" + "\n".join(lines)
    return system, user


def _default_generate(system: str, user: str, api_key: str) -> str:
    import anthropic

    client = anthropic.Anthropic(api_key=api_key, max_retries=2, timeout=240)
    response = client.messages.create(
        model=GAMEPLAN_MODEL,
        max_tokens=2500,
        system=system,
        messages=[{"role": "user", "content": user}],
    )
    from fullpod_server.usage import ledger

    ledger().record_anthropic("gameplan", GAMEPLAN_MODEL, response.usage)
    return "".join(block.text for block in response.content if block.type == "text").strip()


def validate_plan(plan: str) -> list[str]:
    """Names of required sections missing from the plan (empty = OK)."""
    return [s for s in SECTIONS if f"## {s}" not in plan]


def get_or_generate(
    deck_name: str,
    entries: list[tuple[int, str]],
    lookup: Callable[[str], dict | None],
    api_key: str,
    *,
    store: DocumentStore | None = None,
    generate: Callable[[str, str, str], str] = _default_generate,
) -> dict:
    """Return {"plan", "hash", "cached", "model", "deck_name"}; generates + caches on a miss."""
    store = store or default_store()
    h = deck_hash(entries)
    data = store.get(PLAN_COLLECTION, h)
    if data and data.get("version") == GAMEPLAN_VERSION and data.get("plan"):
        return {**data, "cached": True}
    system, user = build_prompt(deck_name, entries, lookup)
    plan = generate(system, user, api_key)
    missing = validate_plan(plan)
    if missing:
        # One retry with the omission spelled out; then take what we got.
        plan = generate(
            system, user + "\n\nYour previous answer omitted these headings: " + ", ".join(missing), api_key
        )
    data = {
        "version": GAMEPLAN_VERSION,
        "hash": h,
        "deck_name": deck_name,
        "model": GAMEPLAN_MODEL,
        "created": time.time(),
        "plan": plan,
    }
    store.put(PLAN_COLLECTION, h, data)
    return {**data, "cached": False}


def import_legacy_plans(store: DocumentStore | None = None, cache_dir: Path = CACHE_DIR) -> int:
    """One-time import of `gameplans/<hash>.json` files into the store."""
    store = store or default_store()
    if not cache_dir.exists() or store.count(PLAN_COLLECTION):
        return 0
    n = 0
    for path in sorted(cache_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text())
        except ValueError:
            continue
        if data.get("hash") and data.get("plan"):
            store.put(PLAN_COLLECTION, data["hash"], data)
            n += 1
    return n


def compose_system_prompt(default_prompt: str, deck_name: str, plan: str) -> str:
    """Pilot system prompt = the harness default + this deck's plan (stable prefix, cached)."""
    return (
        f"{default_prompt.rstrip()}\n\n"
        f"# Your deck: {deck_name}\n\n"
        "You are piloting the deck below. Follow this gameplan; it was written for this exact "
        "decklist. When choosing what to cast, what to tutor for, what to hold up, or whether "
        "to keep a hand, consult it first.\n\n"
        f"{plan.strip()}\n"
    )


def main(argv: list[str]) -> int:
    """Pre-generate plans for precon JSON files ({"name", "cards": [dck lines]})."""
    from fullpod_server.card_data import CardIndex
    from fullpod_server.features import anthropic_api_key

    api_key = anthropic_api_key()
    assert api_key, "ANTHROPIC_API_KEY required (env or engine/mage-bench/.env)"
    index = CardIndex()
    index.build()
    for arg in argv:
        deck = json.loads(Path(arg).read_text())
        entries = entries_from_dck(deck["cards"])
        result = get_or_generate(deck["name"], entries, index.get, api_key)
        print(
            f"{'cached ' if result['cached'] else 'generated'} {result['hash']}  {deck['name']}  ({len(result['plan'])} chars)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
