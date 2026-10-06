"""Face-down cards on a board (#83): what the controller may read, and what
nobody else ever gets.

XMage names a face-down card `"<Kind>: <name>"` for its controller (and for
everyone once the game has ended) and just `"<Kind>"` for anyone else
(`CardUtil.getCardNameForGUI`). The kinds are a fixed set, the engine's
`TokenRepository.XMAGE_IMAGE_NAME_FACE_DOWN_*`: `Face Down` (a card exiled
or turned face down by an effect — Hideaway), `Manifest`, `Cloak`, `Morph`,
`Disguise`, `Foretell`. Outside the battlefield and the stack the engine
sends a face-down card no ability text, so a foretold card reached the
stream as `{"id": "p17", "name": "Foretell: Delayed Blast Fireball"}` and
the card sheet, looking it up by that name, had nothing to read.

**Annotation** (`annotate`, at `seat_loop.emit_board` beside
`board_text.strip_printed`). Every card in every zone of every player —
hand, battlefield, graveyard, exile, the commanders, a public library top —
and in the `revealed` / `looked_at` piles:

- `"<Kind>: <rest>"` with `<Kind>` in the set and `<rest>` resolving in the
  card index (`CardIndex.get`, so a split card's full name or a face name
  counts) gets `face_down: true`, `face_down_kind` and `printed_name:
  "<rest>"`. Both conditions, so a real card whose name has a colon in it
  ("Circle of Protection: Red") is never touched.
- a bare `"<Kind>"` that is not itself a card gets `face_down` and
  `face_down_kind` only — it is someone else's, and its name is all the
  engine said.

`face_down_kind` is the kind in lower case — `face down`, `manifest`,
`cloak`, `morph`, `disguise`, `foretell` — the same strings the bridge sends
on a face-down permanent (`Views.permanentInfo`: morph / manifest /
disguise / cloak). A battlefield permanent the bridge already flagged keeps
its own `face_down_kind` and only gains `printed_name`. `name` is left as
the engine sent it: options and log lines name the card that way. No card
index (a test, a broken install): nothing is annotated.

**Redaction** (`hide`, `hide_change`; `board_delta.redact_board` /
`redact_delta`, `games.redact`). Each human seat's board is that seat's own
engine view, so a `"<Kind>: <name>"` on it is a card that seat controls —
the engine names it so for nobody else. Every other viewer (a spectator,
another seat) gets the card as the engine would have shown it to them:
`name` the bare `<Kind>`, no `printed_name`, no `original_card` (which the
bridge fills from `CardView.alternateName`, the real name for the
controller). The prefix alone decides it there, index or no index: no
printed card is named `"Morph: …"`, and hiding one would cost nothing.
"""

from __future__ import annotations

import functools
import logging
import sqlite3
from collections.abc import Callable

from fullpod_server.board_text import CARD_ZONES, PILES

logger = logging.getLogger(__name__)

# XMage's face-down image names (`TokenRepository.XMAGE_IMAGE_NAME_FACE_DOWN_*`).
KINDS = frozenset({"Face Down", "Manifest", "Cloak", "Morph", "Disguise", "Foretell"})
# What only the card's controller may see on a face-down card.
SECRET = ("printed_name", "original_card")
# Every board-player key holding a list of cards.
ZONES = ("battlefield", *CARD_ZONES)


def split(name: object) -> tuple[str, str | None] | None:
    """(kind, rest) for a face-down name — rest None for a bare kind — or
    None when the name doesn't read as one."""
    if not isinstance(name, str):
        return None
    if name in KINDS:
        return name, None
    kind, sep, rest = name.partition(": ")
    if sep and kind in KINDS and rest:
        return kind, rest
    return None


@functools.lru_cache(maxsize=4096)
def _resolves(index: object, name: str) -> bool:
    lookup = getattr(index, "get", None)
    if lookup is None:
        return False
    try:
        return lookup(name) is not None
    except sqlite3.Error:
        logger.warning("card index unreadable; face-down cards keep the engine's name only", exc_info=True)
        return False


def _annotated(card: object, index: object) -> object:
    if not isinstance(card, dict):
        return card
    parsed = split(card.get("name"))
    if parsed is None:
        return card
    kind, rest = parsed
    if rest is None:
        if _resolves(index, kind):
            return card
        extra: dict = {}
    elif _resolves(index, rest):
        extra = {"printed_name": rest}
    else:
        return card
    out = {**card, **extra, "face_down": True}
    out.setdefault("face_down_kind", kind.lower())
    return out


def annotate(data: dict, index: object | None) -> dict:
    """`data` (a `board.state`'s payload) with every face-down card flagged
    and, where the engine named it for its controller, its printed name
    beside (module docstring). A new dict; `data` is left as it was."""
    if index is None:
        return data
    return _map_cards(data, lambda c: _annotated(c, index))


def hide(card: object) -> object:
    """A card as anyone but its controller gets it: a face-down card named
    by its bare kind, without its printed or original name."""
    if not isinstance(card, dict):
        return card
    parsed = split(card.get("name"))
    if parsed is None and not card.get("face_down"):
        return card
    out = {k: v for k, v in card.items() if k not in SECRET}
    if parsed is not None:
        out["name"] = parsed[0]
    return out


def hide_change(change: dict) -> dict:
    """A card's field change (`{"set", "unset"}` of a board delta) as anyone
    but its controller gets it, so it folds onto a hidden card into exactly
    `hide` of the new one: a name set to a face-down name becomes the bare
    kind, and a change that makes or keeps the card face down carries no
    printed or original name. `printed_name` exists only on a face-down card
    of the board's own seat, so it never passes. The known limit: a change to
    `original_card` alone on a card already face down would pass; the bridge
    takes it from the card underneath, which a face-down card keeps."""
    s = change.get("set")
    if not isinstance(s, dict):
        return change
    parsed = split(s.get("name"))
    face_down = parsed is not None or s.get("face_down") is True
    drop = SECRET if face_down else ("printed_name",)
    out_set = {k: v for k, v in s.items() if k not in drop}
    if parsed is not None:
        out_set["name"] = parsed[0]
    out = {k: v for k, v in change.items() if k != "set"}
    if out_set:
        out["set"] = out_set
    if isinstance(out.get("unset"), list):
        out["unset"] = [f for f in out["unset"] if f != "printed_name"]
        if not out["unset"]:
            del out["unset"]
    return out


def map_player(p: dict, fn: Callable[[object], object]) -> dict:
    """One board player with `fn` over every card in its zones."""
    out = dict(p)
    for zone in ZONES:
        if isinstance(p.get(zone), list):
            out[zone] = [fn(c) for c in p[zone]]
    if isinstance(p.get("top_card"), dict):
        out["top_card"] = fn(p["top_card"])
    return out


def map_piles(piles: object, fn: Callable[[object], object]) -> object:
    """`revealed` / `looked_at` with `fn` over every card."""
    if not isinstance(piles, list):
        return piles
    return [
        {**pile, "cards": [fn(c) for c in pile["cards"]]}
        if isinstance(pile, dict) and isinstance(pile.get("cards"), list)
        else pile
        for pile in piles
    ]


def _map_cards(data: dict, fn: Callable[[object], object]) -> dict:
    out = dict(data)
    if isinstance(data.get("board"), list):
        out["board"] = [map_player(p, fn) if isinstance(p, dict) else p for p in data["board"]]
    for key in PILES:
        if isinstance(data.get(key), list):
            out[key] = map_piles(data[key], fn)
    return out
