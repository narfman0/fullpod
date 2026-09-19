"""Commander bracket estimate (WotC brackets 1–5), and the rules a generated
deck must satisfy per bracket.

Signals we can measure from a decklist + oracle data:
  - Game Changers: Scryfall's `game_changer` flag (kept current by the card sync).
  - Mass land denial and extra-turn cards: small curated lists (oracle text
    heuristics are too noisy for these).
  - Tutors: "search your library" in oracle text (information only; the
    official framework doesn't count tutors, it counts what they find).
Two-card infinite combos are NOT detected (would need Commander Spellbook data).

An estimate is stored with the deck it was made for (`deck_gen.AIDeckStore`),
so it carries `RULES_VERSION`: a record made by older rules is re-estimated
the next time it is read, rather than waiting to be noticed by hand.
"""

from __future__ import annotations

import re
from collections.abc import Callable

# Hand-gridded: one name per line would triple the length for no clarity.
# fmt: off
MASS_LAND_DENIAL = frozenset(
    {
        "Armageddon", "Ravages of War", "Catastrophe", "Decree of Annihilation", "Jokulhaups",
        "Obliterate", "Devastation", "Sunder", "Fall of the Thran", "Impending Disaster",
        "Winter Orb", "Static Orb", "Stasis", "Rising Waters", "Hokori, Dust Drinker",
        "Numot, the Devastator", "Wildfire", "Burning of Xinye", "Ruination", "Boil",
        "Boiling Seas", "Flashfires", "Choke", "Cataclysm", "Bend or Break", "Tsunami",
        "Global Ruin", "Epicenter", "Keldon Firebombers", "Myojin of Infinite Rage",
        "Worldslayer", "Blood Moon", "Magus of the Moon", "Back to Basics",
    }
)

EXTRA_TURNS = frozenset(
    {
        "Time Warp", "Temporal Mastery", "Capture of Jingzhou", "Temporal Manipulation", "Time Stretch",
        "Nexus of Fate", "Expropriate", "Alrund's Epiphany", "Karn's Temporal Sundering", "Part the Waterveil",
        "Walk the Aeons", "Temporal Trespass", "Savor the Moment", "Beacon of Tomorrows", "Time Sieve",
        "Magistrate's Scepter", "Timestream Navigator", "Wanderwine Prophets", "Sage of Hours",
        "Medomai the Ageless", "Emrakul, the Aeons Torn", "Notorious Throng", "Warrior's Oath",
        "Final Fortune", "Last Chance", "Lighthouse Chronologist", "Plea for Power", "Seedtime",
        "Temporal Cascade", "Gonti's Aether Heart", "Stitch in Time",
    }
)
# fmt: on

# Bump when a list, a threshold or a signal below changes — every stored
# estimate carrying an older version recomputes on the next load.
RULES_VERSION = 1

_TUTOR = re.compile(r"search your library for (?!a basic land)(?!up to \w+ basic land)", re.IGNORECASE)

# What a generated deck may contain per requested bracket.
# One line per bracket: a comparison table, read down the column.
# fmt: off
BRACKET_RULES: dict[int, dict] = {
    1: {"label": "Exhibition", "max_game_changers": 0, "mass_land_denial": False, "max_extra_turns": 0, "max_tutors": 1, "target_game_changers": 0},
    2: {"label": "Core", "max_game_changers": 0, "mass_land_denial": False, "max_extra_turns": 0, "max_tutors": 3, "target_game_changers": 0},
    3: {"label": "Upgraded", "max_game_changers": 3, "mass_land_denial": False, "max_extra_turns": 1, "max_tutors": 99, "target_game_changers": 2},
    4: {"label": "Optimized", "max_game_changers": 99, "mass_land_denial": True, "max_extra_turns": 99, "max_tutors": 99, "target_game_changers": 5},
    5: {"label": "cEDH", "max_game_changers": 99, "mass_land_denial": True, "max_extra_turns": 99, "max_tutors": 99, "target_game_changers": 9},
}
# fmt: on


def is_tutor(card: dict | None) -> bool:
    return bool(card and _TUTOR.search(card.get("oracle_text") or ""))


def estimate_bracket(entries: list[tuple[int, str]], lookup: Callable[[str], dict | None]) -> dict:
    """Bracket estimate for a decklist [(count, name)] incl. commander(s)."""
    game_changers: list[str] = []
    mld: list[str] = []
    extra_turns: list[str] = []
    tutors: list[str] = []
    for _, name in entries:
        card = lookup(name)
        if card and card.get("game_changer"):
            game_changers.append(name)
        if name in MASS_LAND_DENIAL:
            mld.append(name)
        if name in EXTRA_TURNS:
            extra_turns.append(name)
        if is_tutor(card):
            tutors.append(name)

    reasons: list[str] = []
    if mld:
        bracket = 4
        reasons.append(f"mass land denial: {', '.join(mld)}")
    elif len(game_changers) > 3:
        bracket = 4
        reasons.append(f"{len(game_changers)} game changers (bracket 3 allows 3)")
    elif len(extra_turns) > 1:
        bracket = 4
        reasons.append(f"extra-turn chaining: {', '.join(extra_turns)}")
    elif game_changers or extra_turns:
        bracket = 3
        if game_changers:
            reasons.append(f"game changers: {', '.join(game_changers)}")
        if extra_turns:
            reasons.append(f"extra turn: {', '.join(extra_turns)}")
    elif len(tutors) > 1:
        bracket = 2
        reasons.append(f"{len(tutors)} tutors")
    else:
        bracket = 1 if len(tutors) <= 1 else 2
        reasons.append("no game changers, land denial or extra turns")
    return {
        "version": RULES_VERSION,
        "bracket": bracket,
        "label": BRACKET_RULES[bracket]["label"],
        "game_changers": game_changers,
        "mass_land_denial": mld,
        "extra_turns": extra_turns,
        "tutors": tutors,
        "reasons": reasons,
    }


def is_stale(estimate: dict | None) -> bool:
    """Whether a stored estimate was made by rules older than today's."""
    return (estimate or {}).get("version") != RULES_VERSION


def rules_for(bracket: int) -> dict:
    assert bracket in BRACKET_RULES, f"bracket must be 1-5, got {bracket!r}"
    return BRACKET_RULES[bracket]


def allowed_in_bracket(card: dict, bracket: int) -> bool:
    """Whether a single card may appear in a deck generated for this bracket."""
    rules = rules_for(bracket)
    name = card["name"]
    if card.get("game_changer") and rules["max_game_changers"] == 0:
        return False
    if name in MASS_LAND_DENIAL and not rules["mass_land_denial"]:
        return False
    return not (name in EXTRA_TURNS and rules["max_extra_turns"] == 0)
