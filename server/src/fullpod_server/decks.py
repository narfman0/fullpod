"""Deck model: parse/build/validate/persist decks, export to XMage .dck.

A deck is mainboard cards + optional commander(s). Persisted as JSON under
`~/.fullpod/decks/`. Users can paste decklists (Arena/MTGO/plain), and the
user's existing `~/workspace/mtg/decks/*.txt` are importable.
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from fullpod_server.card_data import CardIndex, fold_name
from fullpod_server.paths import data_path
from fullpod_server.storage import DocumentStore, default_store
from fullpod_server.token_art import set_override

# Legacy per-deck JSON files (imported once into the document store).
DECKS_DIR = data_path("decks")
# Optional one-time import of plain-text decklists from a folder.
# `FULLPOD_MTG_DECKS` is the old name, still honoured for existing dev boxes.
_IMPORT_DECKS_DEFAULT = str(Path.home() / "workspace/mtg/decks")
USER_DECK_IMPORT_DIR = Path(
    os.environ.get("FULLPOD_IMPORT_DECKS") or os.environ.get("FULLPOD_MTG_DECKS") or _IMPORT_DECKS_DEFAULT
)
COLLECTION = "decks"

# "2 Sol Ring", "2x Sol Ring", "1 Sol Ring (CMM) 391", "1 Sol Ring (CMM) 391 *F*",
# "SB: 1 [C13:186] Derevi". Moxfield's "(SET) NUM" is kept as the chosen printing.
# A collector number is whatever the printing is called, not a word: the special
# and foil-only ones carry a mark ("184★", "12†", "5φ"), and a number the group
# can't match takes the whole printing with it — the line then reads as a card
# named "Ajani, the Greathearted (WAR) 184★", which no index knows (found by
# syncing a real deck, 2026-09-28). Anything but whitespace, a bracket, a tag's
# `#` or the foil marker's `*`.
_LINE = re.compile(
    r"^(?:(?P<sb>SB:)\s*)?(?P<count>\d+)x?\s+(?:\[(?P<xset>[^\]:]+):(?P<xnum>[^\]]+)\]\s*)?(?P<name>.+?)"
    r"(?:\s+\((?P<set>[A-Za-z0-9]{2,6})\)\s*(?P<num>[^\s()\[\]#*]+)?)?(?:\s+\*[A-Za-z]\*)?"
    r"(?P<tags>(?:\s+#[^\s#]+)+)?\s*$"
)


def clean_tags(tags: object) -> list[str]:
    """Tags as stored: trimmed, without a leading `#`, no blanks, no repeats,
    in the order given. Anything that isn't a list of strings is no tags."""
    out: list[str] = []
    for t in tags if isinstance(tags, list | tuple) else []:
        tag = str(t).strip().lstrip("#").strip()
        if tag and tag not in out:
            out.append(tag)
    return out


def slugify(name: str) -> str:
    """A deck name as a registry file stem ("Everyone's Invited!" ->
    "everyones-invited"): one rule for the precon and the golden registries."""
    return re.sub(r"[^a-z0-9]+", "-", re.sub(r"['\u2019]", "", name.lower())).strip("-")


@dataclass
class DeckCard:
    name: str
    count: int
    # Chosen printing (Moxfield-style); None = whatever the index defaults to.
    set_code: str | None = None
    collector_number: str | None = None
    image: str | None = None
    image_small: str | None = None
    # Moxfield-style tags ("ramp", "wincon", "cut?"): the player's own notes on
    # a line. Nothing else reads them — not the engine, the pilot or Strengthen.
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        out: dict = {"name": self.name, "count": self.count}
        for k in ("set_code", "collector_number", "image", "image_small"):
            if getattr(self, k):
                out[k] = getattr(self, k)
        if self.tags:
            out["tags"] = list(self.tags)
        return out

    @staticmethod
    def from_dict(c: dict | str) -> DeckCard:
        # A bare name is a commander from before commanders carried a
        # printing (stored decks upgrade on read; `Deck.from_dict`).
        if isinstance(c, str):
            return DeckCard(c, 1)
        return DeckCard(
            c["name"],
            int(c.get("count", 1)),
            set_code=(c.get("set_code") or None) and str(c["set_code"]).upper(),
            collector_number=(c.get("collector_number") or None) and str(c["collector_number"]),
            image=c.get("image") or None,
            image_small=c.get("image_small") or None,
            tags=clean_tags(c.get("tags")),
        )


@dataclass
class Deck:
    name: str
    mainboard: list[DeckCard] = field(default_factory=list)
    # One DeckCard per commander (count 1) so a commander can carry a chosen
    # printing like any mainboard line; `commander_names` for the callers
    # that only want the names (lobby rows, mats, validation).
    commanders: list[DeckCard] = field(default_factory=list)
    # Cards being thought about (Moxfield's maybeboard): not part of the 100 —
    # the count, validation, the .dck and the game never see them.
    considering: list[DeckCard] = field(default_factory=list)
    deck_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    user_id: str | None = None  # owner account; None = the implicit owner (legacy decks)
    # This deck's token-art overrides, by signature (`token_art.signature`):
    # tokens this deck makes aren't mainboard lines, so they get their own map
    # rather than riding on DeckCard (`docs/decks.md "Token art"`). Wins over the
    # player's own standing default (`auth.UserStore.set_token_art`).
    token_art: dict[str, dict] = field(default_factory=dict)
    # Where this list is maintained, when it isn't here: `{"moxfield":
    # public_id}`, a link to follow (`docs/decks.md "The Moxfield link"`).
    source: dict[str, str] = field(default_factory=dict)
    # The gameplan an AI pilot follows when it plays this deck (`docs/decks.md`
    # "Gameplan"): generated into the builder or written by the player, and
    # theirs either way. It travels with the deck into a game, where it wins
    # over the cache the way a golden deck's reviewed plan does; empty = none,
    # and the seat generates one as before. `gameplan_hash` is the list
    # (`gameplan.decklist_hash`) the plan was written or generated for, so a
    # plan for an earlier version of the list is visible — never fatal.
    gameplan: str = ""
    gameplan_hash: str = ""

    @property
    def commander_names(self) -> list[str]:
        return [c.name for c in self.commanders]

    def card_count(self) -> int:
        return sum(c.count for c in self.mainboard) + len(self.commanders)

    def to_dict(self) -> dict:
        return {
            "deck_id": self.deck_id,
            "name": self.name,
            "commanders": [c.to_dict() for c in self.commanders],
            "mainboard": [c.to_dict() for c in self.mainboard],
            "considering": [c.to_dict() for c in self.considering],
            "card_count": self.card_count(),
            "user_id": self.user_id,
            "token_art": self.token_art,
            "source": self.source,
            "gameplan": self.gameplan,
            "gameplan_hash": self.gameplan_hash,
        }

    @staticmethod
    def from_dict(data: dict) -> Deck:
        return Deck(
            name=data["name"],
            deck_id=data.get("deck_id", uuid.uuid4().hex[:12]),
            commanders=[DeckCard.from_dict(c) for c in data.get("commanders", [])],
            mainboard=[DeckCard.from_dict(c) for c in data.get("mainboard", [])],
            considering=[DeckCard.from_dict(c) for c in data.get("considering") or []],
            user_id=data.get("user_id"),
            token_art=dict(data.get("token_art") or {}),
            source=dict(data.get("source") or {}),
            gameplan=str(data.get("gameplan") or ""),
            gameplan_hash=str(data.get("gameplan_hash") or ""),
        )


def parse_decklist(text: str, name: str = "Imported deck", index: CardIndex | None = None) -> Deck:
    """Parse a pasted/plain decklist into a Deck.

    Sections split by blank lines: first block = mainboard, a trailing 1-2 line
    block (or `SB:`/`Commander` marked lines) = commander(s). A `Considering`
    (or Moxfield's `Maybeboard`) header, with or without a `#`, starts the
    considering board — cards being thought about, outside the 100. Lines
    under any other `#` header (`# Proxies`) or `Sideboard` are ignored.
    A line's trailing `#tag`s are the card's tags.

    With an `index`, Moxfield's rule for a list that marks no commander: the
    final entry, when it is one copy of a card that could be a commander
    (`can_command`), is the commander (owner decision, 2026-10-14).
    """
    blocks: list[list[str]] = [[]]
    ignore = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            if blocks[-1]:
                blocks.append([])
            ignore = False
            continue
        low = line.lower()
        header = low.lstrip("#").strip() if line.startswith("#") else low
        if line.startswith("#") or low in ("sideboard", "maybeboard", "considering", "deck", "commander"):
            # Section header: "Commander" starts a commander block and
            # "Considering" / "Maybeboard" the considering board; the rest is ignored.
            ignore = header not in ("commander", "deck", "considering", "maybeboard")
            if header in ("commander", "considering", "maybeboard"):
                blocks.append([])
                blocks[-1].append("__COMMANDER__" if header == "commander" else "__CONSIDERING__")
            continue
        if not ignore:
            blocks[-1].append(line)
    blocks = [b for b in blocks if b]

    commanders: list[DeckCard] = []
    mainboard: list[DeckCard] = []
    considering: list[DeckCard] = []

    def add_line(line: str, into: list[DeckCard]) -> None:
        m = _LINE.match(line)
        if not m:
            return
        card_name = m.group("name").strip()
        count = int(m.group("count"))
        set_code = (m.group("set") or m.group("xset") or "").upper() or None
        num = (m.group("num") or m.group("xnum") or "") or None
        tags = clean_tags((m.group("tags") or "").split())
        card = DeckCard(card_name, count, set_code=set_code, collector_number=num if set_code else None, tags=tags)
        if into is not considering and (m.group("sb") or into is commanders):
            # One commander per line, whatever the count says ("2 Derevi" is a
            # typo, not two commanders); partners are two lines.
            card.count = 1
            commanders.append(card)
        else:
            into.append(card)

    # The considering board is its own thing; the deck is the other blocks.
    for b in blocks:
        if b[0] == "__CONSIDERING__":
            for line in b[1:]:
                add_line(line, considering)
    deck_blocks = [b for b in blocks if b[0] != "__CONSIDERING__"]

    # An explicit "Commander" block (marked) wins; otherwise a short trailing
    # block after the big mainboard block is treated as the commander(s).
    marked = [b for b in deck_blocks if b[0] == "__COMMANDER__"]
    if marked:
        for b in deck_blocks:
            if b[0] == "__COMMANDER__":
                for line in b[1:]:
                    add_line(line, commanders)
            else:
                for line in b:
                    add_line(line, mainboard)
    elif deck_blocks:
        main_block = max(deck_blocks, key=len)
        for b in deck_blocks:
            is_commander = b is not main_block and len(b) <= 2
            for line in b:
                add_line(line, commanders if is_commander else mainboard)

    deck = Deck(name=name, mainboard=mainboard, commanders=commanders, considering=considering)
    if index is not None:
        adopt_trailing_commander(deck, index)
    return deck


def can_command(card: dict) -> bool:
    """Whether a card could be a commander: a legendary creature, or a card
    whose text says it can be ("… can be your commander": planeswalkers like
    Teferi, Temporal Archmage, the Vehicle Shorikai). The front face decides
    a two-faced card; the ban list is `validate`'s business, not this."""
    front = (card.get("type_line") or "").split("//")[0]
    text = card.get("oracle_text") or ""
    return ("Legendary" in front and "Creature" in front) or "can be your commander" in text


def adopt_trailing_commander(deck: Deck, index: CardIndex) -> None:
    """Moxfield's rule for a pasted list that marks no commander (no blank
    line before it, no `SB:`, no `Commander` header): the final entry, when it
    is one copy of a card that could be a commander, is the commander. The
    line moves out of the mainboard with its printing and tags — it is one
    of the 100, not one more. A list that already says which is the
    commander, or ends on a land or a four-of, is left as it reads."""
    if deck.commanders or not deck.mainboard:
        return
    last = deck.mainboard[-1]
    card = index.get(last.name)
    if last.count == 1 and card is not None and can_command(card):
        deck.commanders.append(deck.mainboard.pop())


@dataclass
class Resolution:
    resolved: int
    unresolved: list[str]


_ANY_NUMBER = re.compile(r"A deck can have any number of cards named", re.IGNORECASE)
_UP_TO_N = re.compile(r"A deck can have up to (\w+) cards named", re.IGNORECASE)
_WORDS = {"seven": 7, "nine": 9, "ten": 10, "twelve": 12}


def _copies_allowed(card: dict) -> int:
    """Singleton limit for a card: 1, N ("up to seven cards named"), or a big
    number for basics and "any number of" cards."""
    if "Basic" in (card.get("type_line") or ""):
        return 10**6
    text = card.get("oracle_text") or ""
    if _ANY_NUMBER.search(text):
        return 10**6
    m = _UP_TO_N.search(text)
    if m:
        return _WORDS.get(m.group(1).lower(), 1)
    return 1


def validate(deck: Deck, index: CardIndex) -> dict:
    """Commander validation: resolvable names, colour identity, size, the ban
    list (Scryfall legality), singleton (with the 'any number' exceptions)."""
    unresolved: list[str] = []
    identity: set[str] = set()
    commander_identity: set[str] = set()
    banned: list[str] = []
    unsupported: list[str] = []
    from fullpod_server.xmage_cards import implemented_cards, is_implemented

    engine = implemented_cards()
    for cmd in deck.commander_names:
        card = index.get(cmd)
        if card is None:
            unresolved.append(cmd)
        else:
            commander_identity.update(card["color_identity"])
            if card.get("commander_legal") == "banned":
                banned.append(cmd)
            # The engine knows real names only, never flavor names.
            if not is_implemented(card["name"], engine):
                unsupported.append(cmd)
    off_identity: list[str] = []
    duplicates: list[str] = []
    for dc in deck.mainboard:
        card = index.get(dc.name)
        if card is None:
            unresolved.append(dc.name)
            continue
        ci = set(card["color_identity"])
        identity.update(ci)
        if deck.commanders and not ci.issubset(commander_identity):
            off_identity.append(dc.name)
        if card.get("commander_legal") == "banned":
            banned.append(dc.name)
        if dc.count > _copies_allowed(card) or dc.name in deck.commander_names:
            duplicates.append(dc.name)
        if not is_implemented(card["name"], engine):
            unsupported.append(dc.name)
    from fullpod_server.brackets import estimate_bracket

    warnings: list[str] = []
    total = deck.card_count()
    entries = [(dc.count, dc.name) for dc in deck.mainboard] + [(1, c) for c in deck.commander_names]
    bracket = estimate_bracket(entries, index.get)
    if deck.commanders and total != 100:
        warnings.append(f"Commander decks are 100 cards; this has {total}.")
    if off_identity:
        warnings.append(f"{len(off_identity)} card(s) outside commander color identity.")
    if unresolved:
        warnings.append(f"Unknown card name(s) — check the spelling: {', '.join(unresolved)}.")
    if banned:
        warnings.append(f"Banned in Commander: {', '.join(banned)}.")
    if duplicates:
        warnings.append(f"Not singleton: {', '.join(duplicates)}.")
    if unsupported:
        warnings.append(f"Not in the game engine yet (the deck won't load): {', '.join(unsupported)}.")
    if not deck.commanders:
        warnings.append("This deck has no commander — a Commander game needs one.")
    return {
        "ok": not unresolved,
        "card_count": total,
        "unresolved": unresolved,
        "off_identity": off_identity,
        "banned": banned,
        "duplicates": duplicates,
        "unsupported": unsupported,
        "color_identity": sorted(commander_identity or identity),
        "warnings": warnings,
        "bracket": bracket,
    }


def commander_error(deck: Deck) -> str | None:
    """Why this deck can't sit at a Commander table, or None. Every game is
    Commander (`xmage_game.py`), so a seat's deck needs a commander — a deck
    without one starts with an empty command zone and the commander buried in
    the library (the report behind `docs/decks.md`)."""
    if not deck.commanders:
        return "This deck has no commander — open it and mark one to play."
    return None


def canonicalize(deck: Deck, index: CardIndex) -> Deck:
    """Rewrite flavor names in place to the names XMage has ("Widow-Making
    Infiltrator" -> "Dauthi Voidwalker"), adopting the printing the flavor
    name belongs to when the deck didn't choose one (so the board shows the
    art that was pasted, not the card's default printing). Commanders too.
    Unknown names stay as typed — `validate` reports those. The considering
    board too: it is shown with the same art."""
    for dc in [*deck.mainboard, *deck.commanders, *deck.considering]:
        card = index.get(dc.name)
        if not card or not card.get("flavor_name"):
            continue
        dc.name = card["name"]
        if not dc.set_code:
            dc.set_code, dc.collector_number = card["set_code"], card["collector_number"]
    return deck


def to_dck(deck: Deck, index: CardIndex) -> str:
    """Render an XMage .dck. Uses set/collector from the index when available."""
    lines: list[str] = [f"NAME:{deck.name}"]

    def dck_line(name: str, count: int, prefix: str = "", chosen: DeckCard | None = None) -> str:
        # XMage's .dck parser REQUIRES the "COUNT [SET:NUM] Name" bracket form
        # (plain "COUNT Name" is rejected). Use the chosen printing when there
        # is one (the engine falls back by name if it lacks the printing), else
        # the index's default printing. The name is always the index's — a deck
        # saved before canonicalization can still hold a flavor name, which the
        # engine would reject — without diacritics: the importer drops a
        # printing whose name doesn't match its own (`Lorien Revealed`) and
        # then can't find the card by the accented name either.
        card = index.get(name)
        engine_name = fold_name((card or {}).get("name") or name)
        if chosen is not None and chosen.set_code and chosen.collector_number:
            return f"{prefix}{count} [{chosen.set_code}:{chosen.collector_number}] {engine_name}"
        # An unknown name still renders (callers validate first): a placeholder
        # printing the engine rejects by name, which is the honest outcome.
        set_code = (card or {}).get("set_code") or "PLST"
        num = (card or {}).get("collector_number") or "1"
        return f"{prefix}{count} [{set_code}:{num}] {engine_name}"

    for dc in deck.mainboard:
        lines.append(dck_line(dc.name, dc.count, chosen=dc))
    for cmd in deck.commanders:
        lines.append(dck_line(cmd.name, 1, prefix="SB: ", chosen=cmd))
    return "\n".join(lines) + "\n"


class DeckStore:
    """User decks in the document store (collection `decks`)."""

    def __init__(self, store: DocumentStore | None = None):
        self.store = store or default_store()
        self._analysis: dict[str, tuple[float, dict]] = {}

    def save(self, deck: Deck) -> Deck:
        doc = {**deck.to_dict(), "updated": time.time()}
        self.store.put(COLLECTION, deck.deck_id, doc)
        return deck

    def get(self, deck_id: str) -> Deck | None:
        data = self.store.get(COLLECTION, deck_id)
        return Deck.from_dict(data) if data else None

    def list(self, index: CardIndex | None = None, user_id: str | None = None) -> list[dict]:
        """Lobby summaries, optionally only one account's decks (decks with no
        user_id belong to the implicit owner). With a card index, adds colour
        identity and the bracket estimate (cached per `updated` stamp)."""
        out = []
        # Anyone but the owner is a filtered read; the owner's decks include
        # the ones with no user_id, which equality cannot ask for.
        where = {"user_id": user_id} if user_id not in (None, "owner") else None
        for data in self.store.list(COLLECTION, where=where):
            if user_id is not None and (data.get("user_id") or "owner") != user_id:
                continue
            row = {
                "deck_id": data["deck_id"],
                "name": data["name"],
                "card_count": data.get("card_count", 0),
                # Names only, whichever shape the record has (bare names
                # until commanders carried a printing).
                "commanders": [c if isinstance(c, str) else c["name"] for c in data.get("commanders", [])],
                # The Moxfield link, so a lobby row can link out to it.
                "source": dict(data.get("source") or {}),
            }
            if index is not None:
                stamp = float(data.get("updated") or 0)
                cached = self._analysis.get(data["deck_id"])
                if cached is None or cached[0] != stamp:
                    v = validate(Deck.from_dict(data), index)
                    cached = (
                        stamp,
                        {
                            "colors": "".join(c for c in "WUBRG" if c in v["color_identity"]),
                            "bracket": v["bracket"]["bracket"],
                        },
                    )
                    self._analysis[data["deck_id"]] = cached
                row.update(cached[1])
            out.append(row)
        return out

    def count_for(self, user_id: str) -> int:
        """How many decks this account holds (one filtered read)."""
        return len(self.store.list(COLLECTION, where={"user_id": user_id}))

    def delete(self, deck_id: str) -> bool:
        self._analysis.pop(deck_id, None)
        return self.store.delete(COLLECTION, deck_id)

    def set_token_art(self, deck_id: str, signature: str, choice: dict | None) -> Deck | None:
        """This deck's override for a token signature; `choice=None` clears
        it back to the player's default (`docs/decks.md "Token art"`)."""
        deck = self.get(deck_id)
        if deck is None:
            return None
        deck.token_art = set_override(deck.token_art, signature, choice)
        return self.save(deck)

    def import_legacy_files(self, decks_dir: Path = DECKS_DIR) -> int:
        """One-time import of the pre-storage-layer `decks/*.json` files (kept on disk)."""
        if not decks_dir.exists() or self.store.count(COLLECTION):
            return 0
        n = 0
        for path in sorted(decks_dir.glob("*.json")):
            data = json.loads(path.read_text())
            if data.get("deck_id"):
                self.store.put(COLLECTION, data["deck_id"], {**data, "updated": path.stat().st_mtime})
                n += 1
        return n

    def import_user_mtg_decks(self) -> int:
        """One-time import of ~/workspace/mtg/decks/*.txt (idempotent by name)."""
        if not USER_DECK_IMPORT_DIR.exists():
            return 0
        existing = {d["name"] for d in self.list()}
        imported = 0
        for path in sorted(USER_DECK_IMPORT_DIR.glob("*.txt")):
            name = path.stem.capitalize()
            if name in existing:
                continue
            deck = parse_decklist(path.read_text(), name=name)
            if deck.mainboard:
                self.save(deck)
                imported += 1
        return imported
