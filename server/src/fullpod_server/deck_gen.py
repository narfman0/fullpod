"""AI deck generation by bracket, persisted in a registry.

Pipeline (one frontier-model call for the draft, one for the gameplan; ~1-2 min):
  1. commander: given, or a random popular legendary creature (EDHREC rank);
  2. candidate pool: commander-legal cards inside the commander's colour
     identity, filtered by the bracket's rules (no game changers below
     bracket 3, no mass land denial below 4, ...), most popular first;
  3. the LLM drafts ~63 nonland cards (+ a few utility lands) FROM THE POOL,
     with a name and archetype;
  4. the server assembles: drops anything not in the pool, enforces the
     game-changer budget (trims, or for brackets 4-5 tops up), fills to 63
     nonland by popularity, builds the mana base (utility lands + basics split
     by colour pips), validates with the deck validator and the bracket
     estimator, repairs, and persists to ~/.fullpod/ai-decks/<id>.json with
     its gameplan hash.

Every generated deck is kept ("persist whatever is generated"), so the
registry grows into a library of opponents per bracket.
"""

from __future__ import annotations

import json
import os
import random
import re
import time
import uuid
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from fullpod_server.brackets import (
    allowed_in_bracket,
    estimate_bracket,
    is_tutor,
    rules_for,
)
from fullpod_server.card_data import CardIndex
from fullpod_server.decks import Deck, DeckCard, to_dck, validate
from fullpod_server.gameplan import entries_from_dck, get_or_generate
from fullpod_server.paths import data_path
from fullpod_server.storage import DocumentStore, default_store
from fullpod_server.xmage_cards import implemented_cards, is_implemented

AI_DECKS_DIR = data_path("ai-decks")  # legacy JSON files, imported once
AI_COLLECTION = "ai_decks"
# Deck building is a one-time, cached call per deck and quality matters most
# here (user decision 2026-09-15): frontier model by default. Pilots stay Haiku.
DRAFT_MODEL = os.environ.get("FULLPOD_DRAFT_MODEL", "claude-opus-5")
NONLAND_TARGET = 63
LAND_TARGET = 36  # + commander = 100
MAX_UTILITY_LANDS = 8
POOL_NONLAND = 230
POOL_LANDS = 40
COMMANDER_POOL = 300

BASIC_FOR_COLOR = {"W": "Plains", "U": "Island", "B": "Swamp", "R": "Mountain", "G": "Forest"}
# Fast mana that isn't a Game Changer but still doesn't belong in brackets 1-2 (precon level)
# (Sol Ring, Arcane Signet, signets/talismans stay: precon-level).
# Hand-gridded: one name per line would triple the length for no clarity.
# fmt: off
FAST_MANA = frozenset(
    {
        "Mana Vault", "Grim Monolith", "Chrome Mox", "Mox Diamond", "Mox Opal", "Mox Amber", "Lotus Petal",
        "Lion's Eye Diamond", "Simian Spirit Guide", "Elvish Spirit Guide", "Dark Ritual", "Cabal Ritual",
        "Rite of Flame", "Seething Song", "Pyretic Ritual", "Desperate Ritual", "Culling the Weak",
        "Ancient Tomb", "City of Traitors", "Gemstone Caverns", "Mana Crypt", "Jeweled Lotus",
    }
)
# fmt: on
_PIP = re.compile(r"\{([WUBRG])(?:/[WUBRGP])?\}")


def _is_land(card: dict) -> bool:
    return "Land" in (card.get("type_line") or "")


def _is_basic(card: dict) -> bool:
    return (card.get("type_line") or "").startswith("Basic")


def pick_commander(
    index: CardIndex, rng: random.Random, name: str | None = None, implemented: frozenset[str] | None = None
) -> dict:
    if name:
        card = index.get(name)
        assert card is not None, f"unknown commander: {name}"
        assert is_implemented(name, implemented), f"{name} is not implemented in the XMage engine"
        return card
    pool = [
        c
        for c in index.legendary_creatures_by_rank(COMMANDER_POOL)
        if c.get("color_identity") and is_implemented(c["name"], implemented)
    ]
    assert pool, "no legendary creatures in the card index"
    return rng.choice(pool)


def candidate_pool(
    index: CardIndex, identity: set[str], bracket: int, implemented: frozenset[str] | None = None
) -> tuple[list[dict], list[dict]]:
    """(nonland, nonbasic lands) inside the identity, allowed at this bracket,
    implemented in the engine, popular first."""
    nonland: list[dict] = []
    lands: list[dict] = []
    for card in index.commander_legal_by_rank(6000):
        if not set(card["color_identity"]).issubset(identity) or _is_basic(card):
            continue
        if not allowed_in_bracket(card, bracket) or not is_implemented(card["name"], implemented):
            continue
        if bracket <= 2 and card["name"] in FAST_MANA:
            continue
        if "Legendary Creature" in card["type_line"] and card.get("edhrec_rank", 10**9) > 3000:
            continue  # obscure legends are usually commander-only picks
        (lands if _is_land(card) else nonland).append(card)
        if len(nonland) >= POOL_NONLAND and len(lands) >= POOL_LANDS:
            break
    return nonland[:POOL_NONLAND], lands[:POOL_LANDS]


# EDHREC rank at or under which a card counts as a generic staple (Sol Ring,
# Swords, Rhystic Study…). Brackets 1–3 cap how many of them a deck runs so
# the list reads as an archetype rather than a pile of the same 40 cards.
STAPLE_RANK = 200
MAX_STAPLES = {1: 8, 2: 12, 3: 16}


def is_staple(card: dict) -> bool:
    return (card.get("edhrec_rank") or 10**9) <= STAPLE_RANK and not _is_land(card)


def build_draft_prompt(commander: dict, bracket: int, nonland: list[dict], lands: list[dict]) -> tuple[str, str]:
    rules = rules_for(bracket)
    gc_in_pool = [c["name"] for c in nonland if c.get("game_changer")]
    staple_cap = MAX_STAPLES.get(bracket)

    def line(c: dict) -> str:
        text = (c.get("oracle_text") or "").replace("\n", " ")
        if len(text) > 140:
            text = text[:137] + "…"
        tag = " [GAME CHANGER]" if c.get("game_changer") else ""
        if staple_cap is not None and is_staple(c):
            tag += " [STAPLE]"
        return f"- {c['name']} {c.get('mana_cost') or ''} — {c['type_line']}{tag}: {text}"

    system = (
        "You are an expert Commander (EDH) deckbuilder. Build a focused, coherent 1v1 Commander deck "
        f"for the commander below at WotC bracket {bracket} ({rules['label']}). Pick ONLY from the "
        "candidate pool — any card not in the pool is discarded. Prefer synergy with the commander "
        "over raw power; a real archetype with a plan beats a pile of staples.\n\n"
        "Deck shape: exactly 63 nonland cards — roughly 10 ramp (rocks/dorks/land ramp), 8-10 card "
        "advantage, 8-10 interaction (removal/counters/wipes as fits the colours), the rest "
        "creatures/threats/synergy pieces on a sane curve. "
        + (
            f"At most {staple_cap} cards tagged [STAPLE] (the format's most-played generic cards) — the rest must earn "
            "their slot through synergy with the commander or the archetype. "
            if staple_cap is not None
            else ""
        )
        + "Then up to 6 nonbasic utility lands from "
        "the land pool; basics are added automatically.\n"
        + (
            f"Game changers: include exactly {min(rules['target_game_changers'], len(gc_in_pool))} "
            f"(pool has: {', '.join(gc_in_pool) or 'none'}).\n"
            if rules["max_game_changers"]
            else "Game changers: none are allowed at this bracket (none are in the pool).\n"
        )
        + (
            "Bracket 1: keep it casual and janky — no tutors beyond one, no infinite combos, slower curve.\n"
            if bracket == 1
            else "Bracket 2: precon power level — no 2-card infinite combos, no mass land denial, no extra-turn chains.\n"
            if bracket == 2
            else "Bracket 3: upgraded — strong synergies OK, no mass land denial, at most one extra-turn spell, no early 2-card infinite combos.\n"
            if bracket == 3
            else "Bracket 4: optimized — fast mana, tutors, compact combos are all fine.\n"
            if bracket == 4
            else "Bracket 5: cEDH — maximum efficiency: fast mana, every tutor, the tightest win lines the pool allows.\n"
        )
        + "\nRespond with JSON only, no prose, exactly this shape:\n"
        '{"name": "<evocative deck name, no WotC trademarks>", "archetype": "<one line>", '
        '"nonland": ["<63 card names>"], "lands": ["<0-6 nonbasic land names>"]}'
    )
    cmd_text = (commander.get("oracle_text") or "").replace("\n", " ")
    user = (
        f"# Commander\n{commander['name']} {commander.get('mana_cost') or ''} — {commander['type_line']}: {cmd_text}\n"
        f"Colour identity: {''.join(commander['color_identity']) or 'colourless'}\n\n"
        "# Candidate pool — nonland\n"
        + "\n".join(line(c) for c in nonland)
        + "\n\n# Candidate pool — lands\n"
        + "\n".join(line(c) for c in lands)
    )
    return system, user


def _default_generate(system: str, user: str, api_key: str) -> str:
    import anthropic

    client = anthropic.Anthropic(api_key=api_key, max_retries=2, timeout=300)
    response = client.messages.create(
        model=DRAFT_MODEL, max_tokens=6000, system=system, messages=[{"role": "user", "content": user}]
    )
    from fullpod_server.usage import ledger

    ledger().record_anthropic("deck_draft", DRAFT_MODEL, response.usage)
    return "".join(b.text for b in response.content if b.type == "text")


def parse_draft(text: str) -> dict:
    """Tolerant JSON extraction (models love code fences)."""
    m = re.search(r"\{.*\}", text, re.DOTALL)
    assert m, f"draft is not JSON: {text[:200]!r}"
    data = json.loads(m.group(0))
    assert isinstance(data.get("nonland"), list), "draft missing 'nonland' list"
    data.setdefault("lands", [])
    data.setdefault("name", "Generated deck")
    data.setdefault("archetype", "")
    return data


def _pip_weights(cards: list[dict], identity: set[str]) -> Counter:
    weights: Counter = Counter()
    for c in cards:
        for pip in _PIP.findall(c.get("mana_cost") or ""):
            if pip in identity:
                weights[pip] += 1
    for col in identity:
        weights[col] += 1  # every colour gets at least a floor
    return weights


def assemble(
    commander: dict,
    draft: dict,
    nonland_pool: list[dict],
    land_pool: list[dict],
    bracket: int,
    rng: random.Random,
) -> tuple[list[tuple[int, str]], dict]:
    """Turn the LLM's draft into a legal 100-card list. Returns (entries, info)."""
    rules = rules_for(bracket)
    identity = set(commander["color_identity"])
    by_name = {c["name"]: c for c in nonland_pool}
    land_by_name = {c["name"]: c for c in land_pool}
    dropped: list[str] = []

    picks: list[dict] = []
    seen: set[str] = {commander["name"]}
    for name in draft.get("nonland", []):
        card = by_name.get(name)
        if card is None or name in seen:
            dropped.append(name)
            continue
        seen.add(name)
        picks.append(card)

    # Game-changer budget: trim extras (least popular first) or top up for high brackets.
    gcs = [c for c in picks if c.get("game_changer")]
    target = min(rules["target_game_changers"], len([c for c in nonland_pool if c.get("game_changer")]))
    if len(gcs) > rules["max_game_changers"]:
        for c in sorted(gcs, key=lambda c: c.get("edhrec_rank") or 10**9, reverse=True)[
            : len(gcs) - rules["max_game_changers"]
        ]:
            picks.remove(c)
            dropped.append(c["name"])
    elif len(gcs) < target:
        for c in nonland_pool:
            if len([p for p in picks if p.get("game_changer")]) >= target:
                break
            if c.get("game_changer") and c["name"] not in seen:
                picks.append(c)
                seen.add(c["name"])

    # Tutor cap (bracket 1: one, bracket 2: three): drop the least popular extras.
    max_tutors = rules["max_tutors"]
    tutors = [c for c in picks if is_tutor(c)]
    if len(tutors) > max_tutors:
        for c in sorted(tutors, key=lambda c: c.get("edhrec_rank") or 10**9, reverse=True)[: len(tutors) - max_tutors]:
            picks.remove(c)
            seen.discard(c["name"])
            dropped.append(c["name"])

    # Staple cap (brackets 1–3): trim the least popular staples over the cap
    # so the deck keeps its synergy picks, then fill the gap from the pool's
    # non-staples first.
    staple_cap = MAX_STAPLES.get(bracket)
    if staple_cap is not None:
        staples = [c for c in picks if is_staple(c)]
        if len(staples) > staple_cap:
            for c in sorted(staples, key=lambda c: c.get("edhrec_rank") or 10**9, reverse=True)[
                : len(staples) - staple_cap
            ]:
                picks.remove(c)
                dropped.append(c["name"])
                seen.discard(c["name"])
    # Fill / trim nonland to the target by popularity (respecting the tutor and
    # staple caps): non-staples first at brackets 1–3, then whatever is left.
    tutor_count = len([c for c in picks if is_tutor(c)])
    staple_count = len([c for c in picks if is_staple(c)])
    fill_order = (
        nonland_pool
        if staple_cap is None
        else [c for c in nonland_pool if not is_staple(c)] + [c for c in nonland_pool if is_staple(c)]
    )
    for c in fill_order:
        if len(picks) >= NONLAND_TARGET:
            break
        if c["name"] in seen or c["name"] in dropped:
            continue
        if is_tutor(c):
            if tutor_count >= max_tutors:
                continue
            tutor_count += 1
        if staple_cap is not None and is_staple(c):
            if staple_count >= staple_cap:
                continue
            staple_count += 1
        picks.append(c)
        seen.add(c["name"])
    # A small pool (tests, narrow identities) may not reach the target without
    # staples: deck size wins over the staple preference.
    for c in nonland_pool:
        if len(picks) >= NONLAND_TARGET:
            break
        if c["name"] in seen or c["name"] in dropped or (is_tutor(c) and tutor_count >= max_tutors):
            continue
        picks.append(c)
        seen.add(c["name"])
    picks = picks[:NONLAND_TARGET]

    # Mana base: chosen utility lands (capped), then basics by pip weight.
    # Game-changer lands (Ancient Tomb, ...) count against the same budget.
    utility: list[dict] = []
    gc_used = len([p for p in picks if p.get("game_changer")])
    for name in draft.get("lands", []):
        card = land_by_name.get(name)
        if card is None or name in seen or len(utility) >= MAX_UTILITY_LANDS:
            continue
        if name == "Command Tower" and len(identity) <= 1:
            dropped.append(name)  # a worse basic in mono-colour
            continue
        if card.get("game_changer"):
            if gc_used >= rules["max_game_changers"]:
                dropped.append(name)
                continue
            gc_used += 1
        utility.append(card)
        seen.add(name)
    if (
        len(identity) > 1
        and "Command Tower" in land_by_name
        and "Command Tower" not in seen
        and len(utility) < MAX_UTILITY_LANDS
    ):
        utility.append(land_by_name["Command Tower"])
        seen.add("Command Tower")
    basics_needed = LAND_TARGET - len(utility)
    entries: list[tuple[int, str]] = [(1, c["name"]) for c in picks] + [(1, c["name"]) for c in utility]
    if identity:
        weights = _pip_weights(picks, identity)
        total = sum(weights.values())
        alloc = {col: int(basics_needed * w / total) for col, w in weights.items()}
        for col in sorted(identity, key=lambda c: weights[c], reverse=True):
            if sum(alloc.values()) >= basics_needed:
                break
            alloc[col] += 1
        for col, n in alloc.items():
            if n > 0:
                entries.append((n, BASIC_FOR_COLOR[col]))
    else:
        entries.append((basics_needed, "Wastes"))
    entries.append((1, commander["name"]))
    return entries, {
        "dropped": dropped,
        "utility_lands": [c["name"] for c in utility],
        "game_changers": [c["name"] for c in picks + utility if c.get("game_changer")],
        "tutors": [c["name"] for c in picks if is_tutor(c)],
    }


def entries_to_deck(name: str, commander: str, entries: list[tuple[int, str]]) -> Deck:
    return Deck(name=name, commanders=[commander], mainboard=[DeckCard(n, c) for c, n in entries if n != commander])


class AIDeckStore:
    """Registry of generated AI decks (document collection `ai_decks`)."""

    def __init__(self, store: DocumentStore | None = None):
        self.store = store or default_store()

    def save(self, deck: dict) -> dict:
        self.store.put(AI_COLLECTION, deck["deck_id"], deck)
        return deck

    def get(self, deck_id: str) -> dict | None:
        return self.store.get(AI_COLLECTION, deck_id)

    def list(self) -> list[dict]:
        out = []
        for d in self.store.list(AI_COLLECTION):
            out.append(
                {
                    k: d.get(k)
                    for k in ("deck_id", "name", "commander", "bracket", "archetype", "colors", "created", "estimate")
                }
            )
        return sorted(out, key=lambda d: d.get("created") or 0, reverse=True)

    def delete(self, deck_id: str) -> bool:
        return self.store.delete(AI_COLLECTION, deck_id)

    def import_legacy_files(self, decks_dir: Path = AI_DECKS_DIR) -> int:
        if not decks_dir.exists() or self.store.count(AI_COLLECTION):
            return 0
        n = 0
        for path in sorted(decks_dir.glob("*.json")):
            d = json.loads(path.read_text())
            if d.get("deck_id"):
                self.store.put(AI_COLLECTION, d["deck_id"], d)
                n += 1
        return n

    def random_for_bracket(self, bracket: int, rng: random.Random) -> dict | None:
        candidates = [d for d in self.list() if d.get("bracket") == bracket]
        return self.get(rng.choice(candidates)["deck_id"]) if candidates else None


def generate_ai_deck(
    index: CardIndex,
    bracket: int,
    *,
    api_key: str,
    commander: str | None = None,
    rng: random.Random | None = None,
    generate: Callable[[str, str, str], str] = _default_generate,
    plan_generate: Callable[[str, str, str], str] | None = None,
    store: AIDeckStore | None = None,
    engine_cards: bool = True,
    plan_store: DocumentStore | None = None,
) -> dict:
    """Generate, validate, plan, and persist one AI deck. Returns the registry record.
    `engine_cards=False` skips the XMage-implemented filter (tests / demo mode)."""
    rng = rng or random.Random()
    store = store or AIDeckStore()
    implemented = implemented_cards() if engine_cards else None
    cmd = pick_commander(index, rng, commander, implemented)
    identity = set(cmd["color_identity"])
    nonland_pool, land_pool = candidate_pool(index, identity, bracket, implemented)
    assert len(nonland_pool) >= NONLAND_TARGET, f"pool too small for {cmd['name']}: {len(nonland_pool)} nonland"

    system, user = build_draft_prompt(cmd, bracket, nonland_pool, land_pool)
    draft = parse_draft(generate(system, user, api_key))
    entries, info = assemble(cmd, draft, nonland_pool, land_pool, bracket, rng)

    deck = entries_to_deck(draft["name"], cmd["name"], entries)
    check = validate(deck, index)
    assert check["ok"] and check["card_count"] == 100, f"assembled deck invalid: {check}"
    estimate = estimate_bracket(entries, index.get)

    dck = to_dck(deck, index)
    plan_kwargs: dict = {"generate": plan_generate} if plan_generate else {}
    if plan_store is not None:
        plan_kwargs["store"] = plan_store
    plan = get_or_generate(deck.name, entries_from_dck(dck.splitlines()), index.get, api_key, **plan_kwargs)

    record = {
        "deck_id": uuid.uuid4().hex[:12],
        "name": deck.name,
        "commander": cmd["name"],
        "bracket": bracket,
        "archetype": draft.get("archetype", ""),
        "colors": "".join(sorted(identity)),
        "created": time.time(),
        "model": DRAFT_MODEL,
        "estimate": estimate,
        "cards": [{"name": n, "count": c} for c, n in entries],
        "dck": dck,
        "gameplan_hash": plan["hash"],
        "info": info,
    }
    return store.save(record)


def as_engine_deck(record: dict) -> dict:
    """Shape the XMage driver expects for an AI seat: {name, strategy, cards(dck lines)}."""
    return {
        "name": record["name"],
        "strategy": record.get("archetype", ""),
        "cards": [ln for ln in record["dck"].splitlines() if ln and not ln.startswith("NAME:")],
        "ai_deck_id": record["deck_id"],
    }
