"""AI deck generation by bracket: the local authoring CLI, and the registry
it used to fill.

Generation is not a player-facing feature (owner decision, 2026-09-16): a
deck reaches a game through a registry, and the way a new one gets there is a
person running this module and committing what it wrote
(`docs/golden-decks.md`) —

    uv run python -m fullpod_server.deck_gen --commander "Meren of Clan Nel Toth" --bracket 3
    uv run python -m fullpod_server.deck_gen --from list.txt --bracket 3 --provenance "…"
    uv run python -m fullpod_server.deck_gen --check     # re-validate what is committed
    uv run python -m fullpod_server.deck_gen review <slug> --notes "…" --swap "Old=New" --plan-replace "old=new"

— which writes a candidate into `server/data/golden/<slug>.json` for review,
in the same standing as `precon_sync` writes `server/data/precons`. The
generated registry (`AIDeckStore`, the decks drafted before that decision)
is still served and still playable; `generate_ai_deck` is reachable on the
box only by the owner.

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

import argparse
import itertools
import json
import random
import re
import sys
import time
import uuid
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from fullpod_server import llm
from fullpod_server.brackets import (
    allowed_in_bracket,
    estimate_bracket,
    is_stale,
    is_tutor,
    rules_for,
)
from fullpod_server.card_data import CardIndex
from fullpod_server.decks import Deck, DeckCard, canonicalize, parse_decklist, slugify, to_dck, validate
from fullpod_server.gameplan import decklist_hash, entries_from_dck, get_or_generate
from fullpod_server.golden_decks import GOLDEN_DIR, slug_ok
from fullpod_server.golden_decks import check as check_golden
from fullpod_server.golden_decks import problems as golden_problems
from fullpod_server.mats import dck_commanders
from fullpod_server.paths import data_path
from fullpod_server.storage import DocumentStore, default_store
from fullpod_server.xmage_cards import implemented_cards, is_implemented

AI_DECKS_DIR = data_path("ai-decks")  # legacy JSON files, imported once
AI_COLLECTION = "ai_decks"
# Deck building is a one-time, cached call per deck and quality matters most
# here (user decision 2026-09-15): the `draft` tier is the frontier model
# (Opus on Anthropic; `FULLPOD_DRAFT_MODEL` overrides). Pilots stay Haiku.
DRAFT_MAX_TOKENS = 16000  # thinking + a 100-card JSON list, see _default_generate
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


def _default_generate(system: str, user: str) -> str:
    from fullpod_server.usage import ledger

    # The frontier models think before they write, and the thinking comes out
    # of `max_tokens`: at 6000 a draft could spend the whole budget deciding
    # and hand back no text at all (two of the first five golden drafts did,
    # 2026-09-30). A 100-card list is ~3k tokens; the rest is room to think.
    completion = llm.require().complete("draft", system, user, max_tokens=DRAFT_MAX_TOKENS, timeout=600)
    ledger().record_completion("deck_draft", completion)
    assert completion.text, (
        f"the draft came back with no text after {completion.usage.output_tokens} output tokens: "
        f"the model spent its whole budget thinking (DRAFT_MAX_TOKENS={DRAFT_MAX_TOKENS})"
    )
    return completion.text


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
    return Deck(
        name=name, commanders=[DeckCard(commander, 1)], mainboard=[DeckCard(n, c) for c, n in entries if n != commander]
    )


class AIDeckStore:
    """Registry of generated AI decks (document collection `ai_decks`)."""

    def __init__(self, store: DocumentStore | None = None):
        self.store = store or default_store()

    def save(self, deck: dict) -> dict:
        self.store.put(AI_COLLECTION, deck["deck_id"], deck)
        return deck

    def get(self, deck_id: str, lookup=None) -> dict | None:
        record = self.store.get(AI_COLLECTION, deck_id)
        return self._reestimated(record, lookup) if record else None

    def _reestimated(self, record: dict, lookup) -> dict:
        """The record, its bracket estimate recomputed and written back when
        the stored one predates today's rules (`brackets.RULES_VERSION`). The
        estimate is written once, at generation, and shown ever after (the
        lobby row), so without this a rules change would only reach the decks
        someone happened to regenerate. A lookup that resolves none of the
        deck's cards is a box with no card index, not a deck of unknown
        cards: it leaves the stored estimate alone."""
        if lookup is None or not is_stale(record.get("estimate")):
            return record
        entries = [(int(c.get("count") or 1), c["name"]) for c in record.get("cards") or []]
        if not any(lookup(name) for _, name in entries):
            return record
        return self.save({**record, "estimate": estimate_bracket(entries, lookup)})

    def list(self, lookup=None) -> list[dict]:
        out = []
        for d in self.store.list(AI_COLLECTION):
            d = self._reestimated(d, lookup)
            # A record written before the estimate existed has none: leave the
            # key out rather than send a null the client's row shape refuses.
            out.append(
                {
                    k: d.get(k)
                    for k in ("deck_id", "name", "commander", "bracket", "archetype", "colors", "created", "estimate")
                    if k != "estimate" or d.get(k) is not None
                }
            )
        return sorted(out, key=lambda d: d.get("created") or 0, reverse=True)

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
    commander: str | None = None,
    rng: random.Random | None = None,
    generate: Callable[[str, str], str] = _default_generate,
    plan_generate: Callable[[str, str], str] | None = None,
    store: AIDeckStore | None = None,
    engine_cards: bool = True,
    plan_store: DocumentStore | None = None,
) -> dict:
    """Generate, validate, plan, and persist one AI deck. Returns the registry record.
    `engine_cards=False` skips the XMage-implemented filter (tests / demo mode)."""
    store = store or AIDeckStore()
    drafted = draft_deck(index, bracket, commander=commander, rng=rng, generate=generate, engine_cards=engine_cards)
    plan = _plan_for(drafted, index, plan_generate, plan_store)
    record = {
        "deck_id": uuid.uuid4().hex[:12],
        "name": drafted["name"],
        "commander": drafted["commander"],
        "bracket": bracket,
        "archetype": drafted["archetype"],
        "colors": drafted["colors"],
        "created": time.time(),
        "model": llm.model_for("draft"),
        "estimate": drafted["estimate"],
        "cards": [{"name": n, "count": c} for c, n in drafted["entries"]],
        "dck": drafted["dck"],
        "gameplan_hash": plan["hash"],
        "info": drafted["info"],
    }
    return store.save(record)


def draft_deck(
    index: CardIndex,
    bracket: int,
    *,
    commander: str | None = None,
    rng: random.Random | None = None,
    generate: Callable[[str, str], str] = _default_generate,
    engine_cards: bool = True,
) -> dict:
    """One drafted, assembled and validated deck — everything but the gameplan
    and where it is kept. Shared by the registry (`generate_ai_deck`) and the
    golden-deck authoring CLI (`main`), so both draft the same way."""
    rng = rng or random.Random()
    implemented = implemented_cards() if engine_cards else None
    cmd = pick_commander(index, rng, commander, implemented)
    identity = set(cmd["color_identity"])
    nonland_pool, land_pool = candidate_pool(index, identity, bracket, implemented)
    assert len(nonland_pool) >= NONLAND_TARGET, f"pool too small for {cmd['name']}: {len(nonland_pool)} nonland"

    system, user = build_draft_prompt(cmd, bracket, nonland_pool, land_pool)
    draft = parse_draft(generate(system, user))
    entries, info = assemble(cmd, draft, nonland_pool, land_pool, bracket, rng)

    deck = entries_to_deck(draft["name"], cmd["name"], entries)
    check = validate(deck, index)
    assert check["ok"] and check["card_count"] == 100, f"assembled deck invalid: {check}"
    return {
        "name": deck.name,
        "commander": cmd["name"],
        "archetype": draft.get("archetype", ""),
        "colors": "".join(sorted(identity)),
        "entries": entries,
        "dck": to_dck(deck, index),
        "estimate": estimate_bracket(entries, index.get),
        "info": info,
    }


def _plan_for(
    drafted: dict,
    index: CardIndex,
    plan_generate: Callable[[str, str], str] | None,
    plan_store: DocumentStore | None,
) -> dict:
    kwargs: dict = {"generate": plan_generate} if plan_generate else {}
    if plan_store is not None:
        kwargs["store"] = plan_store
    dck = drafted["dck"]
    return get_or_generate(
        drafted["name"], entries_from_dck(dck.splitlines()), index.whole, commanders=dck_commanders(dck), **kwargs
    )


def as_engine_deck(record: dict) -> dict:
    """Shape the XMage driver expects for an AI seat: {name, strategy, cards(dck lines)}.
    A golden deck's hand-reviewed gameplan travels with it, so the driver plays
    the plan in the repo instead of generating one (`golden_decks`)."""
    deck = {
        "name": record["name"],
        "strategy": record.get("archetype", ""),
        "cards": [ln for ln in record["dck"].splitlines() if ln and not ln.startswith("NAME:")],
        "ai_deck_id": record["deck_id"],
    }
    if record.get("gameplan"):
        deck["gameplan"] = record["gameplan"]
        deck["gameplan_hash"] = record.get("gameplan_hash", "")
    return deck


# ---- the authoring CLI (docs/golden-decks.md) ------------------------------


def decklist_lines(path: Path, index: CardIndex) -> tuple[str, list[str]]:
    """(name, .dck lines) from a file an author brings: a registry `.json`
    ({name, cards}), an XMage `.dck`, or a plain decklist export — the shape
    Moxfield's "Export → .txt" writes, printings and all (`decks.parse_decklist`).
    There is no Moxfield sync to build (docs/golden-decks.md "Moxfield")."""
    if path.suffix == ".json":
        data = json.loads(path.read_text())
        return data.get("name") or path.stem, list(data["cards"])
    text = path.read_text()
    if path.suffix == ".dck":
        name = next((ln[5:].strip() for ln in text.splitlines() if ln.startswith("NAME:")), path.stem)
        return name, [ln for ln in text.splitlines() if ln.strip() and not ln.startswith(("NAME:", "LAYOUT"))]
    deck = parse_decklist(text, name=path.stem, index=index)
    canonicalize(deck, index)
    dck = to_dck(deck, index)
    return deck.name, [ln for ln in dck.splitlines() if ln and not ln.startswith("NAME:")]


def golden_candidate(
    index: CardIndex,
    bracket: int,
    *,
    commander: str | None = None,
    source: Path | None = None,
    name: str | None = None,
    archetype: str = "",
    notes: str = "",
    provenance: str = "",
    rng: random.Random | None = None,
    generate: Callable[[str, str], str] = _default_generate,
    plan_generate: Callable[[str, str], str] | None = None,
    plan_store: DocumentStore | None = None,
    engine_cards: bool = True,
) -> tuple[str, dict]:
    """(slug, candidate record) for `server/data/golden/`: a drafted deck, or
    the list in `source`, with a gameplan generated as the first draft of the
    one a person reviews before committing. Nothing is written here and
    nothing reaches a game — review is the whole point of the pipeline."""
    if source is not None:
        deck_name, cards = decklist_lines(source, index)
        drafted = {"name": name or deck_name, "archetype": archetype, "dck": "\n".join(cards) + "\n"}
        entries = entries_from_dck(cards)
    else:
        drafted = draft_deck(index, bracket, commander=commander, rng=rng, generate=generate, engine_cards=engine_cards)
        drafted["name"] = name or drafted["name"]
        drafted["archetype"] = archetype or drafted["archetype"]
        cards = [ln for ln in drafted["dck"].splitlines() if ln and not ln.startswith("NAME:")]
        entries = drafted["entries"]
        provenance = provenance or f"deck_gen draft, {llm.model_for('draft')}, {time.strftime('%Y-%m-%d')}"
    plan = _plan_for(drafted, index, plan_generate, plan_store)
    record = {
        "name": drafted["name"],
        "bracket": bracket,
        "archetype": drafted["archetype"],
        "notes": notes,
        "provenance": provenance,
        "cards": cards,
        "gameplan": plan["plan"],
        "gameplan_hash": decklist_hash(entries),
    }
    return slugify(record["name"]), record


def _refuse_overwrite(directory: Path, slug: str | None, force: bool) -> Path | None:
    """The candidate's path, or a refusal: a committed golden deck is reviewed,
    and re-drafting one over the top of it is a change someone chose to make."""
    if slug is None:
        return None
    path = directory / f"{slug}.json"
    if path.exists() and not force:
        raise SystemExit(f"{path} already exists: re-drafting a committed deck is a reviewed change (--force)")
    return path


def _beside(directory: Path, slug: str) -> Path:
    """Somewhere free to put a draft whose name is already taken. A draft is
    paid for — Opus once, and the plan cache doesn't hold it — so it is never
    thrown away to say the file exists; it lands next to the committed deck as
    `<slug>.candidate.json` for the author to diff. The stem is not a slug, so
    the registry never serves it (`golden_decks.GoldenDeckStore`)."""
    for n in itertools.count(1):
        path = directory / (f"{slug}.candidate.json" if n == 1 else f"{slug}.candidate-{n}.json")
        if not path.exists():
            return path
    raise AssertionError("unreachable")


# ---- review: the edit a person makes before committing (docs/golden-decks.md) ----


class ReviewRefused(ValueError):
    """A review that would leave the record lying about itself; nothing is written."""


def _pair(text: str, what: str) -> tuple[str, str]:
    old, sep, new = text.partition("=")
    if not sep or not old.strip() or not new.strip():
        raise ReviewRefused(f"{what} {text!r} is not OLD=NEW")
    return old.strip(), new.strip()


def review(
    data: dict,
    index: CardIndex,
    *,
    notes: str | None = None,
    swaps: list[tuple[str, str]] = (),
    plan_replace: list[tuple[str, str]] = (),
) -> tuple[dict, list[str]]:
    """(the reviewed record, what changed as lines to print). A swap keeps the
    line's count and its `SB:` place and takes the index's printing of the new
    card; a plan replacement is literal text, every occurrence. Refused —
    `ReviewRefused`, nothing changed — when a swapped-out card isn't in the list,
    the new card isn't a card or is already in it, a plan text isn't in the
    plan, or the plan still names a swapped-out card once the replacements are
    made: a plan that names a card the deck no longer has is the failure the
    hash exists to catch, and recomputing the hash would hide it. A swap is
    written in the notes, so it needs `notes`. The hash is recomputed from the
    new list: the review is what makes the plan current for it."""
    if swaps and not (notes or "").strip():
        raise ReviewRefused("a swap is written in the notes: say what changed and why (--notes)")
    out = dict(data)
    cards = list(data["cards"])
    plan = data.get("gameplan") or ""
    said: list[str] = []
    names = {name.casefold() for _, name in entries_from_dck(cards)}
    for old, new in swaps:
        at = [
            i for i, ln in enumerate(cards) if (entries_from_dck([ln]) or [(0, "")])[0][1].casefold() == old.casefold()
        ]
        if not at:
            raise ReviewRefused(f"{old!r} is not in the list")
        card = index.get(new)
        if card is None:
            raise ReviewRefused(f"{new!r} is not a card the index knows")
        if card["name"].casefold() in names and "Basic Land" not in (card.get("type_line") or ""):
            raise ReviewRefused(f"{card['name']} is already in the list")
        for i in at:
            line = cards[i]
            prefix = "SB: " if line.startswith("SB:") else ""
            count = entries_from_dck([line])[0][0]
            dck = to_dck(Deck(name="-", mainboard=[DeckCard(card["name"], count)]), index)
            cards[i] = prefix + dck.splitlines()[1]
        names = (names - {old.casefold()}) | {card["name"].casefold()}
        said.append(f"swapped {old} -> {card['name']}")
    for old, new in plan_replace:
        n = plan.count(old)
        if not n:
            raise ReviewRefused(f"the plan does not say {old!r}")
        plan = plan.replace(old, new)
        said.append(f"plan: {old!r} -> {new!r} ({n}x)")
    still = [old for old, _ in swaps if re.search(rf"(?<!\w){re.escape(old)}(?!\w)", plan, re.IGNORECASE)]
    if still:
        raise ReviewRefused(
            "the plan still names " + ", ".join(still) + ': replace it in the plan too (--plan-replace "old=new")'
        )
    if notes is not None and notes.strip():
        out["notes"] = notes.strip()
        said.append("notes rewritten")
    out["cards"] = cards
    out["gameplan"] = plan
    out["gameplan_hash"] = decklist_hash(entries_from_dck(cards))
    if out["gameplan_hash"] != data.get("gameplan_hash"):
        said.append(f"gameplan_hash {data.get('gameplan_hash') or '-'} -> {out['gameplan_hash']}")
    return out, said


def review_main(argv: list[str]) -> int:
    """`deck_gen review <slug> …`: one committed (or candidate) record edited in
    place, then held to `problems()`. Exit 0 = it passes, 1 = it still has
    problems (printed), 2 = refused (nothing written)."""
    ap = argparse.ArgumentParser(
        prog="python -m fullpod_server.deck_gen review",
        description="Review a golden deck: its notes, a card swap with the plan edited to match, the hash recomputed.",
    )
    ap.add_argument("slug", help="the file stem in the registry directory")
    ap.add_argument("--notes", help="the deck's notes, replaced whole (required with --swap)")
    ap.add_argument("--swap", action="append", default=[], metavar="OLD=NEW", help="swap a card (repeat)")
    ap.add_argument(
        "--plan-replace", action="append", default=[], metavar="OLD=NEW", help="replace text in the gameplan (repeat)"
    )
    ap.add_argument("--dir", type=Path, default=GOLDEN_DIR, help="the registry directory")
    args = ap.parse_args(argv)
    if not slug_ok(args.slug.removesuffix(".candidate")) or "/" in args.slug:
        ap.error(f"{args.slug!r} is not a slug")
    path = args.dir / f"{args.slug}.json"
    if not path.exists():
        ap.error(f"{path} does not exist")
    if not (args.notes or args.swap or args.plan_replace):
        ap.error("nothing to review: --notes, --swap or --plan-replace")
    index = CardIndex()
    index.build()
    try:
        swaps = [_pair(s, "--swap") for s in args.swap]
        replaces = [_pair(s, "--plan-replace") for s in args.plan_replace]
        data, said = review(json.loads(path.read_text()), index, notes=args.notes, swaps=swaps, plan_replace=replaces)
    except ReviewRefused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    print(f"reviewed {path}")
    for line in said:
        print(f"  {line}")
    why = golden_problems(data, index, implemented_cards())
    for line in why:
        print(f"  needs work: {line}")
    if not why:
        print("  problems(): none — commit it")
    return 1 if why else 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["review"]:
        return review_main(argv[1:])
    ap = argparse.ArgumentParser(
        prog="python -m fullpod_server.deck_gen",
        description="Write a golden deck candidate into server/data/golden for review.",
    )
    ap.add_argument("--bracket", type=int, choices=range(1, 6), help="the target bracket")
    ap.add_argument("--commander", help="draft around this commander (default: a random popular legend)")
    ap.add_argument(
        "--from", dest="source", type=Path, help="a decklist to adopt instead of drafting (.txt/.dck/.json)"
    )
    ap.add_argument("--name", help="the deck's name (default: the draft's, or the file's)")
    ap.add_argument("--archetype", default="", help="one line: what the deck does")
    ap.add_argument("--notes", default="", help="playstyle notes: aggression, interaction, politics, speed")
    ap.add_argument("--provenance", default="", help="where the list came from (required with --from)")
    ap.add_argument("--slug", help="the file stem (default: the name, slugified)")
    ap.add_argument("--dir", type=Path, default=GOLDEN_DIR, help="the registry directory")
    ap.add_argument("--force", action="store_true", help="overwrite a committed deck (a reviewed change)")
    ap.add_argument("--check", action="store_true", help="only re-validate the committed golden decks")
    args = ap.parse_args(argv)

    index = CardIndex()
    index.build()
    engine = implemented_cards()
    if args.check:
        return 1 if check_golden(args.dir, index, engine) else 0
    if not args.bracket:
        ap.error("--bracket is required")
    if args.source and not args.provenance:
        ap.error("--provenance is required with --from: a committed list says where it came from")
    llm.require()
    # A name or a slug given up front settles the file before anything is
    # drafted: no one should pay for an Opus draft to be told the file exists.
    _refuse_overwrite(args.dir, args.slug or (slugify(args.name) if args.name else None), args.force)
    slug, record = golden_candidate(
        index,
        args.bracket,
        commander=args.commander,
        source=args.source,
        name=args.name,
        archetype=args.archetype,
        notes=args.notes,
        provenance=args.provenance,
    )
    slug = args.slug or slug
    committed = args.dir / f"{slug}.json"
    path = committed
    if committed.exists() and not args.force:
        # Adopting a list again costs nothing (the source file is still there),
        # so `--from` onto a committed deck is still the refusal. A draft is not
        # free and Opus tends to reuse a deck's name, so it is written beside it.
        _refuse_overwrite(args.dir, slug if args.source else None, args.force)
        path = _beside(args.dir, slug)
    args.dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {path}")
    if path != committed:
        print(f"  {committed.name} is committed; this draft is beside it — diff the two, then move it over.")
    for why in golden_problems(record, index, engine):
        print(f"  needs work: {why}")
    print("  review the gameplan and the notes, then commit it; `goldens record` gives it a golden game.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
