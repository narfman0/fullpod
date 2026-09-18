"""Playmats: the styled surface behind each player's board (docs/board-ui.md
"Playmats").

A mat is a style, not an image: a named felt the client paints from its own
CSS tokens (`web/src/mats.ts` carries the same ids), optionally with the
player's commander art over it — a Scryfall art crop the client hotlinks at
runtime like every other card image, so nothing is bundled. A player's
preference lives on their account (`UserStore.set_mats`): a default choice,
one per commander, and whether opponents see it. The driver resolves each
seat's mat once, at `seat.joined`, so every viewer and every replay agrees.
"""

from __future__ import annotations

import re

# The felts, in the order the picker shows them. Neutrals first, then one per
# colour, gold for a multicolour deck and steel for a colourless one.
MATS = ("felt", "slate", "walnut", "midnight", "ivory", "ocean", "onyx", "ember", "forest", "gold", "steel")
BY_COLOR = {"W": "ivory", "U": "ocean", "B": "onyx", "R": "ember", "G": "forest"}
AUTO = "auto"  # "pick from my commander's colour identity"
DEFAULT_CHOICE = {"style": AUTO, "art": False}

_SB_LINE = re.compile(r"^SB:\s*\d+\s+(?:\[[^\]]*\]\s*)?(.+?)\s*$")


def dck_commanders(text: str) -> list[str]:
    """The commander(s) of an XMage .dck: every `SB:` line (XMage takes the
    command zone from the sideboard)."""
    out = []
    for line in text.splitlines():
        m = _SB_LINE.match(line)
        if m:
            out.append(m.group(1))
    return out


def commander_key(commanders: list[str]) -> str:
    """The `by_commander` key: the commander's name; partners by both names,
    sorted, so the pair is one key whichever way the deck lists them."""
    return " / ".join(sorted(commanders))


def auto_style(color_identity: set[str] | list[str] | None) -> str:
    """The felt for a colour identity: the colour's own for a mono-coloured
    deck, gold for more than one colour, steel for none."""
    colors = set(color_identity or []) & set(BY_COLOR)
    if not colors:
        return "steel"
    if len(colors) == 1:
        return BY_COLOR[next(iter(colors))]
    return "gold"


def normalize_choice(raw: object) -> dict | None:
    """A mat choice as stored: `{style: <mat id> | "auto", art: bool}`; None
    for anything that isn't one (an unknown id falls back to auto)."""
    if not isinstance(raw, dict):
        return None
    style = raw.get("style")
    if style not in MATS:
        style = AUTO
    return {"style": style, "art": bool(raw.get("art"))}


def normalize_prefs(raw: object) -> dict:
    """An account's mat preferences, every field present and valid."""
    src = raw if isinstance(raw, dict) else {}
    by_commander = {}
    for key, choice in (src.get("by_commander") or {}).items() if isinstance(src.get("by_commander"), dict) else ():
        c = normalize_choice(choice)
        if isinstance(key, str) and key and c is not None:
            by_commander[key] = c
    share = src.get("share")
    return {
        "default": normalize_choice(src.get("default")),
        "by_commander": by_commander,
        "share": True if share is None else bool(share),
    }


def resolve(prefs: dict | None, commanders: list[str], color_identity: set[str] | list[str] | None) -> dict | None:
    """The mat a seat shows for these preferences and this deck: the choice
    for the commander(s) being played, else the default, with `auto` made
    concrete from the colour identity. None when the player keeps their mat
    to themselves (`share: false`) — opponents then get the plain felt."""
    p = normalize_prefs(prefs)
    if not p["share"]:
        return None
    choice = p["by_commander"].get(commander_key(commanders)) or p["default"] or DEFAULT_CHOICE
    style = choice["style"] if choice["style"] != AUTO else auto_style(color_identity)
    # Art needs a commander to show; a choice without one is the felt alone.
    return {"style": style, "art": bool(choice["art"] and commanders)}


def seat_mat(prefs: dict | None, commanders: list[str], lookup) -> dict | None:
    """`resolve` with the colour identity read from the card index (`lookup`
    is `CardIndex.get`, or None when no index is at hand)."""
    identity: set[str] = set()
    for name in commanders:
        card = lookup(name) if lookup is not None else None
        identity.update((card or {}).get("color_identity") or [])
    return resolve(prefs, commanders, identity)
