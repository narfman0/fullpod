"""Make this deck stronger (docs/deck-strengthen.md): one `draft`-tier call
over a deck the player already has, answering with **advice** — an
assessment and a handful of concrete swaps with reasons — that the player
applies card by card in the deckbuilder.

This is not deck generation (owner decision 2026-09-16): nothing here writes
a decklist, generates a gameplan, or puts a deck into the registry. The
server never edits the deck; the report is a document, and the only thing
that changes a list is the player pressing Apply and then Save.

Every proposed `in` is checked against the card index, the commander's colour
identity, the deck itself, the target bracket and the engine's implemented
cards (`xmage_cards.py`) before it is shown — a card that fails is dropped
with a line in `warnings`, never passed on because the model said it. Swaps
are capped at MAX_SWAPS: a report that rewrites half the deck is the
generator wearing a hat.

Cached by (decklist hash, bracket, goal) under the deck, with model, version
and usd, so re-opening is free and changing one card invalidates.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

from fullpod_server import llm
from fullpod_server.brackets import allowed_in_bracket, estimate_bracket, rules_for
from fullpod_server.card_data import CardIndex, fold_name
from fullpod_server.decks import Deck
from fullpod_server.gameplan import PLAN_COLLECTION
from fullpod_server.gameplan import deck_hash as gameplan_hash
from fullpod_server.llm import Tool
from fullpod_server.storage import DocumentStore, default_store
from fullpod_server.xmage_cards import implemented_cards, is_implemented

STRENGTHEN_VERSION = 1
STRENGTHEN_COLLECTION = "strengthen"

# A report is advice, not a rebuild: ten swaps is already most of what a
# player will sit through applying one at a time.
MAX_SWAPS = 10
MAX_KEEP = 12
MAX_GOAL_CHARS = 200
# Oracle text per card in the prompt (the deck is ~100 lines, ~10 k tokens).
MAX_ORACLE_CHARS = 240

TOOL = Tool(
    name="strengthen_deck",
    description="Your read on this deck and the swaps that would make it stronger, as advice for its pilot.",
    input_schema={
        "type": "object",
        "properties": {
            "assessment": {
                "type": "string",
                "description": "Three to five sentences to the deck's owner: what the deck is trying to do, what it "
                "does well, and where it is weakest. Concrete and about this list.",
            },
            "target_bracket": {
                "type": "integer",
                "description": "The bracket this advice keeps the deck in (1-5) — the one you were asked for.",
            },
            "swaps": {
                "type": "array",
                "maxItems": MAX_SWAPS,
                "description": "At most ten swaps, best first. Each takes one card out and puts one in.",
                "items": {
                    "type": "object",
                    "properties": {
                        "out": {"type": "string", "description": "Exact name of a card in the decklist below."},
                        "in": {
                            "type": "string",
                            "description": "Exact name of a real Commander-legal card in the commander's colour "
                            "identity that is not already in the deck.",
                        },
                        "why": {
                            "type": "string",
                            "description": "Why this is better in THIS deck, one or two sentences. Name the synergy.",
                        },
                    },
                    "required": ["out", "in", "why"],
                },
            },
            "keep": {
                "type": "array",
                "maxItems": MAX_KEEP,
                "items": {"type": "string"},
                "description": "Cards in the deck that are carrying it and should not be cut, by exact name.",
            },
            "warnings": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Anything the owner should know that isn't a swap: a missing category, a mana base "
                "that won't cast the deck, a card whose bracket is above the target.",
            },
        },
        "required": ["assessment", "target_bracket", "swaps", "keep", "warnings"],
    },
)

SYSTEM_PROMPT = """You are an expert Commander (EDH) deckbuilder reviewing ONE deck that a player already owns \
and plays. You are giving ADVICE, not building a deck: the player will apply your swaps one at a time, or not at \
all. Never rewrite the deck, never propose a new list, never suggest changing the commander.

Write to the player in the second person. Every swap must be something they can act on today: one card out, one \
card in, and why it is better in THIS deck — the synergy with the commander, the missing category, the card that \
is too slow for the curve. Fewer, sharper swaps beat a long list; if the deck is good, say so and propose two.

What a coherent deck of this kind looks like: roughly 10 ramp (rocks, dorks, land ramp), 8-10 card advantage, \
8-10 interaction (removal, counters, wipes as the colours allow), a sane curve, and the rest threats and synergy \
pieces that do what the commander wants. Cut the cards that do none of that, that are win-more, or that need a \
board you don't have.

Bracket discipline: stay at the target bracket. Do not propose a card that would push the deck past it — no game \
changers below bracket 3, no mass land denial below 4, no extra-turn chains below 4 — and say so in `warnings` \
if the deck already sits above its target.

Accuracy rules (every suggestion is checked against a card index before the player sees it, and anything that \
fails is dropped):
- `out` must be the exact name of a card in the decklist below.
- `in` must be the exact name of a real card that is legal in Commander, inside the commander's colour identity, \
and not already in the deck.
- Use the oracle text given for the cards in the list; if you are not sure what a card you want to suggest \
actually does, suggest a card you are sure of instead.
- Never suggest a card because it is expensive, famous or generically good — it has to earn the slot here."""


class Busy(RuntimeError):
    """A strengthen pass for this deck is already running (one at a time per deck)."""


_LOCK = threading.Lock()
_RUNNING: set[str] = set()


@contextmanager
def only_one(deck_id: str) -> Iterator[None]:
    """One pass per deck at a time — a second press while one runs is `Busy`,
    not a second Opus call."""
    with _LOCK:
        if deck_id in _RUNNING:
            raise Busy(deck_id)
        _RUNNING.add(deck_id)
    try:
        yield
    finally:
        with _LOCK:
            _RUNNING.discard(deck_id)


def entries_of(deck: Deck) -> list[tuple[int, str]]:
    """The decklist as the estimator reads it: [(count, name)] incl. commanders."""
    return [(dc.count, dc.name) for dc in deck.mainboard] + [(1, name) for name in deck.commander_names]


def clean_goal(goal: str | None) -> str:
    """The player's free-text ask, normalized so it is a stable cache key."""
    return re.sub(r"\s+", " ", (goal or "").strip())[:MAX_GOAL_CHARS]


def _hash(seed: str) -> str:
    return hashlib.sha256(f"v{STRENGTHEN_VERSION}\n{seed}".encode()).hexdigest()[:16]


def list_hash(entries: list[tuple[int, str]]) -> str:
    """This decklist, order-independent: what a report is *about*. Changing one
    card changes it, and every report of the old list stops being current."""
    return _hash("\n".join(f"{n} {name.lower()}" for n, name in sorted(entries, key=lambda e: e[1].lower())))


def request_hash(entries: list[tuple[int, str]], bracket: int, goal: str) -> str:
    """The exact-match cache key: this list, at this bracket, for this ask."""
    return _hash(f"b{bracket}\ng{goal.lower()}\n{list_hash(entries)}")


def strengthen_id(deck_id: str, key: str) -> str:
    return f"{deck_id}:{key}"


def cached_strengthen(deck_id: str, key: str, store: DocumentStore | None = None) -> dict | None:
    """The stored report for this deck, list, bracket and goal, if it is this version's."""
    data = (store or default_store()).get(STRENGTHEN_COLLECTION, strengthen_id(deck_id, key))
    if data is None or data.get("version") != STRENGTHEN_VERSION:
        return None
    return {**data, "cached": True}


def latest_for(deck_id: str, entries: list[tuple[int, str]], store: DocumentStore | None = None) -> dict | None:
    """The newest report about this deck *as it now stands*, whatever bracket or
    goal it was asked with — what re-opening the sheet shows, for free. A deck
    edited since is a miss: old advice is worse than none."""
    current = list_hash(entries)
    rows = [
        r
        for r in (store or default_store()).list(STRENGTHEN_COLLECTION)
        if r.get("deck_id") == deck_id and r.get("list_hash") == current and r.get("version") == STRENGTHEN_VERSION
    ]
    rows.sort(key=lambda r: -float(r.get("created") or 0))
    return {**rows[0], "cached": True} if rows else None


def cached_gameplan(entries: list[tuple[int, str]], store: DocumentStore | None = None) -> str | None:
    """This deck's gameplan when one is already cached — what the deck is
    *trying* to do, taken as the intent. Never generates one: that is the
    pilot's call, not this feature's."""
    data = (store or default_store()).get(PLAN_COLLECTION, gameplan_hash(entries))
    return str(data.get("plan") or "") or None if data else None


def _card_line(name: str, count: int, card: dict | None) -> str:
    if card is None:
        return f"- {count}x {name} (not in the card index)"
    text = (card.get("oracle_text") or "").replace("\n", " ")
    if len(text) > MAX_ORACLE_CHARS:
        text = text[: MAX_ORACLE_CHARS - 1] + "…"
    tag = " [GAME CHANGER]" if card.get("game_changer") else ""
    head = f"- {count}x {name} {card.get('mana_cost') or ''}".rstrip() + f" — {card.get('type_line') or ''}{tag}"
    return f"{head}: {text}" if text else head


def build_prompt(
    deck: Deck,
    index: CardIndex,
    *,
    bracket: int,
    goal: str,
    estimate: dict,
    gameplan: str | None = None,
) -> tuple[str, str]:
    """(system, user) for one strengthen pass: the deck with oracle text, what
    the estimator makes of it, the deck's own gameplan when there is one, and
    what the player asked for."""
    rules = rules_for(bracket)
    lines = [_card_line(dc.name, dc.count, index.get(dc.name)) for dc in deck.mainboard]
    colors = _identity(deck, index)
    identity = "unknown" if colors is None else "".join(sorted(colors)) or "colourless"
    user = (
        f"# Deck: {deck.name}\n"
        f"Commander: {' & '.join(deck.commander_names) or 'none'}\n"
        f"Colour identity: {identity}\n"
        f"Target bracket: {bracket} ({rules['label']}); at most {rules['max_game_changers']} game changers\n"
        f"The estimator reads this list as bracket {estimate['bracket']} ({estimate['label']}): "
        f"{'; '.join(estimate['reasons'])}\n"
        + (f"Game changers in it: {', '.join(estimate['game_changers'])}\n" if estimate["game_changers"] else "")
        + (f"\nWhat the player asked for: {goal}\n" if goal else "")
        + (
            f"\n# The deck's gameplan (what it means to do; take this as the intent)\n{gameplan.strip()}\n"
            if gameplan
            else ""
        )
        + "\n# Commander(s)\n"
        + "\n".join(_card_line(c.name, 1, index.get(c.name)) for c in deck.commanders)
        + "\n\n# The decklist with oracle text\n"
        + "\n".join(lines)
    )
    return SYSTEM_PROMPT, user


def _key(name: str) -> str:
    """Names compare folded and case-insensitively — the index resolves that
    way, and a decklist's spelling of a card is not the index's."""
    return fold_name(name).casefold()


def _identity(deck: Deck, index: CardIndex) -> set[str] | None:
    """The commanders' colour identity — empty for a colourless commander
    (Kozilek, Karn), which still rules out every coloured card. `None` only
    when there is nothing to judge by: no commander, or none the index knows."""
    known = [card for card in (index.get(name) for name in deck.commander_names) if card]
    if not known:
        return None
    identity: set[str] = set()
    for card in known:
        identity.update(card["color_identity"])
    return identity


def _refused(card: dict | None, *, in_deck: bool, identity: set[str] | None, bracket: int, engine) -> str | None:
    """Why this card can't be suggested, or None. The model is never trusted
    for any of it."""
    if card is None:
        return "no card by that name"
    if card.get("commander_legal") != "legal":
        return "not legal in Commander"
    if identity is not None and not set(card["color_identity"]).issubset(identity):
        return "outside the commander's colour identity"
    if in_deck:
        return "already in the deck"
    if not is_implemented(card["name"], engine):
        return "not in the game engine yet"
    if not allowed_in_bracket(card, bracket):
        return f"above bracket {bracket}"
    return None


def check_swaps(data: dict, deck: Deck, index: CardIndex, *, bracket: int) -> tuple[list[dict], list[str]]:
    """The model's swaps, filtered to the ones a player could actually apply:
    `out` is a mainboard card of this deck, `in` is a real, legal, in-identity,
    not-already-here, engine-implemented card at or under the target bracket.
    Returns (swaps, warnings) — every drop says why."""
    engine = implemented_cards()
    identity = _identity(deck, index)
    by_folded = {_key(dc.name): dc.name for dc in deck.mainboard}
    held = {_key(name) for name in [*by_folded, *deck.commander_names]}
    warnings: list[str] = []
    swaps: list[dict] = []
    seen_out: set[str] = set()
    seen_in: set[str] = set()
    for raw in data.get("swaps") or []:
        if not isinstance(raw, dict) or len(swaps) >= MAX_SWAPS:
            continue
        out_name, in_name = str(raw.get("out") or "").strip(), str(raw.get("in") or "").strip()
        out = by_folded.get(_key(out_name))
        if out is None:
            warnings.append(f"Skipped “{out_name or '?'}” → “{in_name or '?'}”: that card isn't in this deck.")
            continue
        card = index.get(in_name)
        name = card["name"] if card else in_name
        why = _refused(card, in_deck=_key(name) in held, identity=identity, bracket=bracket, engine=engine)
        if why:
            warnings.append(f"Skipped {out} → {in_name or '?'}: {why}.")
            continue
        if _key(out) in seen_out or _key(name) in seen_in:
            continue  # the same card twice: one swap is the swap
        seen_out.add(_key(out))
        seen_in.add(_key(name))
        swaps.append({"out": out, "in": name, "why": str(raw.get("why") or "").strip()})
    return swaps, warnings


def _keep(data: dict, deck: Deck) -> list[str]:
    """The "don't cut these" list, kept to cards this deck actually has."""
    by_folded = {_key(dc.name): dc.name for dc in [*deck.mainboard, *deck.commanders]}
    out: list[str] = []
    for raw in data.get("keep") or []:
        name = by_folded.get(_key(str(raw or "")))
        if name and name not in out:
            out.append(name)
    return out[:MAX_KEEP]


def strengthen_deck(
    deck: Deck,
    index: CardIndex,
    *,
    bracket: int,
    goal: str = "",
    provider: llm.Provider | None = None,
    user: str | None = None,
    store: DocumentStore | None = None,
) -> dict:
    """The stored report for this list, bracket and goal, or a fresh one: one
    `draft`-tier call ("Haiku shouldn't build decks" — this is deck-building
    knowledge), validated, recorded in the ledger as `kind: strengthen` against
    the deck and the account that asked. Advice only: the deck is not touched."""
    store = store or default_store()
    goal = clean_goal(goal)
    entries = entries_of(deck)
    key = request_hash(entries, bracket, goal)
    if (data := cached_strengthen(deck.deck_id, key, store)) is not None:
        return data
    estimate = estimate_bracket(entries, index.get)
    # The intent: the plan the player wrote onto the deck when there is one —
    # their words about what the deck means to do beat a generated guess — else
    # the cached generated plan, else nothing.
    system, prompt = build_prompt(
        deck,
        index,
        bracket=bracket,
        goal=goal,
        estimate=estimate,
        gameplan=deck.gameplan or cached_gameplan(entries, store),
    )
    p = provider or llm.require()
    t0 = time.monotonic()
    completion = p.complete("draft", system, prompt, tool=TOOL, max_tokens=3000, timeout=240)
    from fullpod_server.usage import ledger

    # `kind: strengthen` against the account that asked; which deck it was for
    # is on the report, not on the usage row (the ledger's refs are games).
    row = ledger().record_completion("strengthen", completion, user=user)
    data = completion.tool_input or {}
    swaps, dropped = check_swaps(data, deck, index, bracket=bracket)
    warnings = [str(w).strip() for w in (data.get("warnings") or []) if str(w).strip()]
    try:
        target = int(data.get("target_bracket") or bracket)
    except (TypeError, ValueError):
        target = bracket
    doc = {
        "version": STRENGTHEN_VERSION,
        "deck_id": deck.deck_id,
        "deck_name": deck.name,
        "key": key,
        "list_hash": list_hash(entries),
        "by": user,
        "bracket": bracket,
        "goal": goal,
        "model": completion.model,
        "created": time.time(),
        "seconds": round(time.monotonic() - t0, 1),
        "usd": row.get("usd"),
        "assessment": str(data.get("assessment") or "").strip(),
        "target_bracket": target if target in range(1, 6) else bracket,
        "swaps": swaps,
        "keep": _keep(data, deck),
        "warnings": warnings + dropped,
    }
    store.put(STRENGTHEN_COLLECTION, strengthen_id(deck.deck_id, key), doc)
    return {**doc, "cached": False}
