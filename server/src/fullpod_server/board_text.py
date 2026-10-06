"""What a `board.state` carries of a card's text (#78): `rules` only where
the card index can't stand in for them.

The bridge attaches every card's current rules text to the board, and in a
large stream that text is 40-44 % of board bytes (docs/replay-notation.md).
For a card that is still its printed self it is only XMage's rendering of
the printed text, which a client already looks up by name
(`/api/cards/by-name/`, `CardIndex.get`). So `emit_board` drops `rules`
from a card whose text the index can supply, and keeps them wherever the
board knows something the index doesn't. `hints` ("Cards in your
graveyard: 3", "Can't attack (Pacifism)") are game state and always stay.

The bridge says a permanent is `modified` by comparing its rules with its
printed card — the view's `original` for a token or a permanent the viewer
controls, the card read from the game for anyone else's face-up permanent
(#79) — so an unflagged face-up permanent is its printed self wherever it
sits. The rule, per card:

- **Battlefield.** Drop `rules` when the name resolves to a one-faced card
  (`CardIndex.one_faced`) and either the permanent is *vouched* — not
  `modified`, not a token, a copy or face down, on any player's
  battlefield — or its rules equal a vouched permanent's of the same name
  on this board (a Scute Swarm token copying the Scute Swarm). Keep them
  otherwise: `modified` (Urborg makes a Forest tap for {B}, and only
  `rules` says so), a face-down permanent (the bridge compares an
  opponent's with nothing, so as not to give its card away), a token's
  own text (the index holds no tokens; a token named `Treasure` resolving
  to a Jumpstart theme card is a coincidence), a copy token made with an
  exception (Helm of the Host's haste) that reads differently from the
  card.
- **Every other zone** — hand, graveyard, exile, the commanders, a public
  library top, and the `revealed` / `looked_at` piles: drop `rules` when
  the name resolves to a one-faced card. These are cards, which the
  bridge never flags; their text is the printed card's save for an ability
  granted to a card outside the battlefield (Snapcaster Mage's flashback),
  which the board then shows as printed text — the known limit.
- **Never touched:** `command_zone` objects (emblems, dungeons, planes —
  rules of the game with no printed card to read), and every card when the
  game has no card index.

A face name or a multi-face card (split, adventure, MDFC, transform) keeps
its text: the index gives one face where the board shows the whole card.
The engine's result is never changed — `strip_printed` builds new dicts —
because the pilots read it (`pilot.render_situation`), not the stream.

**A board from an engine that flagged only the viewer's permanents**
(`opponents_flagged=False`: #78's rule, which `dbtool recompact` strips a
recorded game's older boards with, #80). Before pin 2026-10-06 the bridge
compared a permanent's rules only with the view's `original`, which XMage
builds for a token or a permanent the viewer controls, so an opponent's
permanent without the flag is unknown, not unmodified. A permanent is
then vouched only on the viewer's own battlefield (`is_you`) and when it
is not someone else's aura shown there (`controller`); an opponent's drops
its text only by equalling a vouched one of the same name (an opponent's
Sol Ring beside yours), and an opponent's Forest under Urborg keeps it.
That rule drops a subset of what the current one drops, so on a newer
board it is never wrong, only larger. `flags_opponents(pin)` says which
rule a recorded session's engine pin gets.
"""

from __future__ import annotations

import functools
import logging
import sqlite3

logger = logging.getLogger(__name__)

# Board-player keys that hold cards outside the battlefield; `top_card` is one card.
CARD_ZONES = ("hand", "graveyard", "exile", "commanders")
PILES = ("revealed", "looked_at")

# The engine pins whose bridge flags anyone's face-up permanent `modified`
# (#79, pin/2026-10-06). Pins are commits, not an order, so "this pin or
# later" is this set, and anything outside it — an older pin, a build that
# was never pinned, a record with no pin — gets #78's rule, which may keep
# text it could drop and never drops text the board needs. The set never
# has to grow: a later pin's boards were stripped when they were written,
# and stripping a stripped board again changes nothing under either rule.
# Only boards that still carry printed text — written before #78, so on an
# older pin — need the right one.
FLAGS_OPPONENTS_PINS = frozenset({"86f5db1659c2a61f5567dbcdd5404b21eb5e11fe"})


def flags_opponents(pin: object) -> bool:
    """Did the engine at `pin` flag opponents' permanents (`strip_printed`'s
    `opponents_flagged`)?"""
    return isinstance(pin, str) and pin in FLAGS_OPPONENTS_PINS


@functools.lru_cache(maxsize=8192)
def _one_faced(index: object, name: str) -> bool:
    """`index.one_faced(name)`, once per name: `emit_board` runs per decision
    and a board names the same cards every time. The index is read-only at
    runtime, so the answer never goes stale."""
    lookup = getattr(index, "one_faced", None)
    if lookup is None:
        return False
    try:
        return bool(lookup(name))
    except sqlite3.Error:
        logger.warning("card index unreadable; boards keep their rules text", exc_info=True)
        return False


def _vouched(card: dict) -> bool:
    """A permanent whose `rules` the bridge compared with its printed card
    and found the same."""
    return not (card.get("modified") or card.get("token") or card.get("copy") or card.get("face_down"))


def _without_rules(card: dict) -> dict:
    return {k: v for k, v in card.items() if k != "rules"}


def strip_printed(data: dict, index: object | None, *, opponents_flagged: bool = True) -> dict:
    """`data` (a `board.state`'s payload) with `rules` dropped from every
    card whose text the card index supplies (module docstring). A new dict;
    `data` and everything in it are left as they were. `opponents_flagged`
    False is #78's rule, for a board from an engine before #79's."""
    if index is None:
        return data

    def printed(card: object) -> bool:
        return isinstance(card, dict) and bool(card.get("rules")) and _one_faced(index, str(card.get("name") or ""))

    board = data.get("board")
    players = [p for p in board if isinstance(p, dict)] if isinstance(board, list) else []

    def vouched_on(p: dict, card: dict) -> bool:
        if opponents_flagged:
            return _vouched(card)
        # #78: the bridge compared only the viewer's own permanents.
        return bool(p.get("is_you")) and not card.get("controller") and _vouched(card)

    # Rules text the bridge vouched for, by name: every plain face-up
    # permanent (the viewer's own, on an engine before #79).
    vouched: dict[str, set[tuple]] = {}
    for p in players:
        for c in p.get("battlefield") or []:
            if printed(c) and vouched_on(p, c):
                vouched.setdefault(c["name"], set()).add(tuple(c["rules"]))

    def on_battlefield(p: dict, card: object) -> object:
        if not printed(card) or not isinstance(card, dict) or card.get("modified"):
            return card
        if vouched_on(p, card) or tuple(card["rules"]) in vouched.get(card["name"], ()):
            return _without_rules(card)
        return card

    def elsewhere(card: object) -> object:
        return _without_rules(card) if printed(card) and isinstance(card, dict) else card

    def player(p: object) -> object:
        if not isinstance(p, dict):
            return p
        out = dict(p)
        if isinstance(p.get("battlefield"), list):
            out["battlefield"] = [on_battlefield(p, c) for c in p["battlefield"]]
        for zone in CARD_ZONES:
            if isinstance(p.get(zone), list):
                out[zone] = [elsewhere(c) for c in p[zone]]
        if isinstance(p.get("top_card"), dict):
            out["top_card"] = elsewhere(p["top_card"])
        return out

    out = dict(data)
    if isinstance(board, list):
        out["board"] = [player(p) for p in board]
    for key in PILES:
        piles = data.get(key)
        if isinstance(piles, list):
            out[key] = [
                {**pile, "cards": [elsewhere(c) for c in pile["cards"]]}
                if isinstance(pile, dict) and isinstance(pile.get("cards"), list)
                else pile
                for pile in piles
            ]
    return out
