"""Per-deck gameplans for AI pilots: generated once, cached by decklist hash.

The pilot otherwise sees its deck one castable card at a time. A compact plan
(win conditions, engine pieces, mulligan guide, sequencing, tutor targets,
what to hold up, what not to do) goes into the pilot's system prompt — the
stable, cached prefix — so a cheap model plays its own deck on purpose.

Cache: ~/.fullpod/gameplans/<hash>.json, keyed by the sorted decklist and
GAMEPLAN_VERSION (bump when the prompt or structure changes).

CLI (generate into the cache for decklist files; the bundled precons carry
reviewed plans instead, data/precon-gameplans):
  uv run python -m fullpod_server.gameplan some-deck.json
"""

from __future__ import annotations

import functools
import hashlib
import json
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path

from fullpod_server import llm
from fullpod_server.paths import data_path
from fullpod_server.storage import DocumentStore, default_store

# v2: plans are written by the `gameplan` tier — Sonnet on Anthropic (one-time
# per deck, cached; user decision 2026-09-15 — pilots stay Haiku, the plan is
# where quality is cheap).
# v3: cite-only-listed-cards + no invented combos rules.
# v4 (#98): the model reads what the pilot's cards say — every card's whole
# oracle text (it was cut at 260 characters), every face of a card that has
# more than one, power/toughness and loyalty — and is told which card is the
# commander; the cache key carries the commander.
GAMEPLAN_VERSION = 4

CACHE_DIR = data_path("gameplans")  # legacy JSON files, imported once
PLAN_COLLECTION = "gameplans"

# A plan a player writes onto their own deck (`decks.Deck.gameplan`) sits in the
# pilot's cached prompt prefix on every call, so it is bounded: a few thousand
# words, several times what the model's own plans run (~900), and refused above.
MAX_PLAN_CHARS = 24_000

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


def _canonical(entries: list[tuple[int, str]]) -> str:
    return "\n".join(f"{n} {name.lower()}" for n, name in sorted(entries, key=lambda e: e[1].lower()))


def deck_hash(entries: list[tuple[int, str]], commanders: list[str] | None = None) -> str:
    """Stable id for a deck as a plan is written for it: order-independent,
    version-scoped — the cache key, so a new prompt or structure regenerates
    every plan. The commander is part of it: the plan is written around the
    one the model was told of, and the same hundred cards under another of
    their legends are another deck."""
    seed = f"v{GAMEPLAN_VERSION}\n{_canonical(entries)}"
    if commanders:
        seed += "\ncommanders: " + " | ".join(sorted(c.lower() for c in commanders))
    return hashlib.sha256(seed.encode()).hexdigest()[:16]


def decklist_hash(entries: list[tuple[int, str]]) -> str:
    """The list alone, no plan version: what a hand-reviewed plan is keyed to
    (`golden_decks`). A golden deck's plan was read against these exact cards;
    a later prompt version doesn't make a person's review stale, an edited
    list does."""
    return hashlib.sha256(_canonical(entries).encode()).hexdigest()[:16]


def _face_text(card: dict) -> tuple[str, str]:
    """(`{cost} — Type (2/2)`, text) for a card or one face of one. The text is
    whole: cut at 260 characters, as it was until v4, a plan was written from
    half a card and said so as fact (#98)."""
    cost = card.get("mana_cost") or ""
    type_line = card.get("type_line") or ""
    if card.get("power") or card.get("toughness"):
        type_line += f" ({card.get('power') or ''}/{card.get('toughness') or ''})"
    if card.get("loyalty"):
        type_line += f" (loyalty {card['loyalty']})"
    head = f"{cost} — {type_line}".strip() if type_line else cost
    return head, (card.get("oracle_text") or "").replace("\n", " ")


def _card_line(name: str, count: int, card: dict | None, commander: bool = False) -> str:
    mark = " [COMMANDER]" if commander else ""
    if card is None:
        return f"- {count}x {name}{mark}"
    if faces := card.get("faces"):
        # Each face under its own name: the model must not read an adventure's
        # spell as an ability of its creature, or a back face as the front's.
        parts = []
        for face in faces:
            head, text = _face_text(face)
            parts.append(f"{face.get('name') or ''} {head}".strip() + (f": {text}" if text else ""))
        return f"- {count}x {name}{mark} — {len(faces)} faces: " + " // ".join(parts)
    head, text = _face_text(card)
    head = f"- {count}x {name} {head}".rstrip() + mark
    return f"{head}: {text}" if text else head


def build_prompt(
    deck_name: str,
    entries: list[tuple[int, str]],
    lookup: Callable[[str], dict | None],
    commanders: list[str] | None = None,
) -> tuple[str, str]:
    """(system, user) messages for the plan generator. `lookup` is the card
    index's `whole` where there is one (every face of a multi-face card);
    `commanders` are named above the list and marked in it."""
    led = {c.casefold() for c in commanders or []}
    lines = [_card_line(name, count, lookup(name), name.casefold() in led) for count, name in entries]
    # The list's own spelling of each, in the order given; a commander the
    # list does not hold is named as given.
    spelled = {name.casefold(): name for _, name in entries}
    named = [spelled.get(c.casefold(), c) for c in commanders or []]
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
        "Reading the decklist:\n"
        "- Each line is a card's complete oracle text. A creature's power/toughness and a "
        "planeswalker's starting loyalty follow its type line in parentheses.\n"
        "- A card of several faces (an adventure, a split card, a double-faced card) lists every "
        "face under that face's own name, cost and type.\n"
        "- The deck's commander is named above the list and its line is marked [COMMANDER]. It "
        "starts in the command zone and can be cast from there all game: commander timing and "
        "commander damage are about that card and no other legendary creature of the list.\n\n"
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
    user = f"# Deck: {deck_name}\n\n"
    if named:
        user += f"Commander{'s' if len(named) > 1 else ''}: {' and '.join(named)}\n\n"
    user += "Decklist with oracle text:\n" + "\n".join(lines)
    return system, user


def _default_generate(system: str, user: str, *, account: str | None = None, game_id: str | None = None) -> str:
    from fullpod_server.usage import ledger

    # Thinking counts against `max_tokens` on the current models (deck_gen._default_generate):
    # a plan is ~1.5k tokens, the rest is room to think before writing it.
    completion = llm.require().complete("gameplan", system, user, max_tokens=8000, timeout=300)
    # Every plan is someone's on the ledger, so it is charged and counted
    # against their caps: the player's who asked for it from the deckbuilder,
    # or the owner's of the game that generated it for a seat, under that
    # game's reservation (`game_id`). Only a call with no account behind it
    # (the CLI, a boot-time warm) is the house's.
    attrs = {k: v for k, v in (("user", account), ("game_id", game_id)) if v}
    ledger().record_completion("gameplan", completion, **attrs)
    return completion.text.strip()


def validate_plan(plan: str) -> list[str]:
    """Names of required sections missing from the plan (empty = OK)."""
    return [s for s in SECTIONS if f"## {s}" not in plan]


def get_or_generate(
    deck_name: str,
    entries: list[tuple[int, str]],
    lookup: Callable[[str], dict | None],
    *,
    store: DocumentStore | None = None,
    generate: Callable[[str, str], str] | None = None,
    account: str | None = None,
    commanders: list[str] | None = None,
    game_id: str | None = None,
) -> dict:
    """Return {"plan", "hash", "cached", "model", "deck_name", "commanders"}; generates +
    caches on a miss. `account` is who pays for a miss, for the ledger (a player
    from the builder, a game's owner for its seat; `game_id` is that game).
    `commanders`: the deck's, named to the model and part of the key."""
    store = store or default_store()
    if generate is None:
        generate = functools.partial(_default_generate, account=account, game_id=game_id)
    h = deck_hash(entries, commanders)
    if data := _cached(store, h):
        return {**data, "cached": True}
    system, user = build_prompt(deck_name, entries, lookup, commanders)
    plan = generate(system, user)
    missing = validate_plan(plan)
    if missing:
        # One retry with the omission spelled out; then take what we got.
        plan = generate(system, user + "\n\nYour previous answer omitted these headings: " + ", ".join(missing))
    data = {
        "version": GAMEPLAN_VERSION,
        "hash": h,
        "deck_name": deck_name,
        "commanders": list(commanders or []),
        "model": llm.model_for("gameplan"),
        "created": time.time(),
        "plan": plan,
    }
    store.put(PLAN_COLLECTION, h, data)
    return {**data, "cached": False}


def _cached(store: DocumentStore, h: str) -> dict | None:
    data = store.get(PLAN_COLLECTION, h)
    return data if data and data.get("version") == GAMEPLAN_VERSION and data.get("plan") else None


def needs_generation(spec: dict | None, store: DocumentStore | None = None) -> bool:
    """Will the game driver call the model for this AI seat's plan? Only for
    an LLM seat whose list came with no plan (a precon's and a golden deck's
    reviewed plans travel with them, as does a player's own written plan)
    and whose plan is not cached — in practice a player's own deck, the one
    list a player can change at will. The routes gate and price a game on it
    (`routes.games.gate_new_plans`); a random precon (`None`) never does."""
    if not spec or spec.get("cpu") or spec.get("gameplan") or not spec.get("cards"):
        return False
    from fullpod_server.mats import dck_commanders

    cards = list(spec["cards"])
    h = deck_hash(entries_from_dck(cards), dck_commanders("\n".join(cards)))
    return _cached(store or default_store(), h) is None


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
    from fullpod_server.mats import dck_commanders

    llm.require()
    index = CardIndex()
    index.build()
    for arg in argv:
        deck = json.loads(Path(arg).read_text())
        entries = entries_from_dck(deck["cards"])
        commanders = dck_commanders("\n".join(deck["cards"]))
        result = get_or_generate(deck["name"], entries, index.whole, commanders=commanders)
        print(
            f"{'cached ' if result['cached'] else 'generated'} {result['hash']}  {deck['name']}  ({len(result['plan'])} chars)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
