"""Card data service: a local SQLite index of Scryfall's `default_cards` bulk
with fast search. One row per card (oracle id) for search and lookup, every
English paper printing of it for the art picker and for resolving a pasted
`(SET) NUM`, and the card's default art — the first printing in
`printing_order` — so the board, the picker and a Moxfield import all agree.
Serves the deckbuilder and card images (hotlinked Scryfall image_uris).

Built ahead of time (`preprocess.py card-index`, `make data`, the image) and
read-only at runtime; the bulk itself is gone from a deployed box. Nothing
here calls Scryfall.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import unicodedata
from pathlib import Path

from fullpod_server.paths import under

logger = logging.getLogger(__name__)

# Scryfall's default_cards bulk (every printing, English or the printed
# language when a card exists in only one): `preprocess.py bulk` downloads it
# here; the image bind-mounts the data image's copy (Dockerfile).
CARDS_BULK = under("FULLPOD_CARDS_BULK", "default-cards.jsonl")
DB_PATH = under("FULLPOD_CARD_DB", "cards.sqlite3")

# Bump when the table layout changes; a mismatched DB is rebuilt on startup.
# v6: power, toughness and loyalty on cards and faces, for a gameplan's author
#     (#98). v5: built from default_cards — a printings table, and the default
#     art is the first printing in `printing_order` (v4: flavor-name aliases;
#     v3: face names for split/MDFC/adventure cards)
SCHEMA_VERSION = 6

# Flavor names ("Widow-Making Infiltrator" = Dauthi Voidwalker in Marvel
# Universe) are a *printing* field, and decklist sites export them, so a pasted
# list can carry names no card row has. Derived from the same bulk by
# `python -m fullpod_server.preprocess flavor-names` (`make data`) into a file
# of its own — generated data, not source (`docs/derived-data.md`); the index
# simply has no aliases until it exists.
FLAVOR_NAMES_JSON = under("FULLPOD_FLAVOR_NAMES", "flavor-names.json")


def _flavor_aliases(path: Path = FLAVOR_NAMES_JSON) -> dict[str, dict]:
    """{flavor name: {"name", "set", "number"}}; empty if the file is missing."""
    if not path.exists():
        logger.warning("flavor-name aliases not found: %s", path)
        return {}
    return json.loads(path.read_text()).get("aliases") or {}


# Two marks Scryfall prints that XMage's own card names don't, found by the
# coverage check (`preprocess.py coverage`): the spaced ellipsis ("With Great
# Power . . ." and "Set Phasers to . . ." are "..." in the engine) and the
# modifier-letter colon of "Ratonhnhaké꞉ton", which the engine drops with the
# accent. Neither survives NFKD, so they are folded by hand — without this a
# deck holding one of those three cards is refused as unimplemented.
# Scryfall's spaced ellipsis, then the engine's own spacing of the plain one
# ("Not a ..." for Scryfall's "Not a . . ."), then the modifier-letter colon.
_FOLD_LITERALS = ((" . . .", "..."), (" ...", "..."), ("\ua789", ""))


def fold_name(name: str) -> str:
    """The name without diacritics: `Lórien Revealed` → `Lorien Revealed`.
    XMage names every card this way and most decklist sites export this way;
    Scryfall (the index) keeps the marks. Matching across the two happens on
    the folded form, in `CardIndex.get` and `xmage_cards.is_implemented`."""
    for mark, plain in _FOLD_LITERALS:
        name = name.replace(mark, plain)
    return "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c))


# Layout types we skip (tokens, art cards, etc. aren't deckbuildable).
_SKIP_LAYOUTS = {"token", "double_faced_token", "emblem", "art_series", "vanguard", "scheme", "planar"}
# Set types that are cards but nobody's default art: oversized memorabilia,
# minigame inserts. They stay in the picker, sorted last.
_ODDBALL_SET_TYPES = {"memorabilia", "minigame"}
# Sets whose every printing is a special treatment: Secret Lair drops (`box`),
# Un-sets, Masterpieces, From the Vault, Spellbooks… Real cards, in the picker,
# but a plain printing from a real set beats them as the default.
_FANCY_SET_TYPES = {
    "box",
    "funny",
    "masterpiece",
    "from_the_vault",
    "premium_deck",
    "spellbook",
    "arsenal",
    "treasure_chest",
    "promo",
}


def _keep_printing(card: dict) -> bool:
    """English, and printed for paper or MTGO (owner, 2026-09-18: no other
    languages for now). Drops Arena-only Alchemy rebalances (own oracle ids,
    never Commander cards) and the odd single-language non-English promo; an
    MTGO-only print stays because a few cards XMage implements exist nowhere
    else in Scryfall's data ("Name Sticker" Goblin). A row without
    `lang`/`games` (hand-written fixtures) is kept."""
    if card.get("layout") in _SKIP_LAYOUTS:
        return False
    if card.get("lang", "en") != "en":
        return False
    games = card.get("games")
    return games is None or "paper" in games or "mtgo" in games


def _is_plain(card: dict) -> bool:
    """A printing that looks like the card as most people know it: a real
    set, black border, normal frame, no showcase/extended/inverted treatment,
    no promo stamp or crossover marking, not full-art or textless."""
    return not (
        card.get("set_type") in _FANCY_SET_TYPES
        or card.get("border_color", "black") != "black"
        or card.get("full_art")
        or card.get("textless")
        or card.get("frame_effects")
        or card.get("promo_types")
    )


def printing_order(card: dict) -> tuple:
    """The one ordering rule. Tiers: a plain printing (`_is_plain`), then a
    special treatment (Secret Lair, borderless, showcase, crossover…), then
    promos, then digital-only prints, then oversized/minigame memorabilia; a
    print Scryfall has no real image for yet (a preview placeholder) sinks
    below all of those. Within a tier newest first, ties on set then
    collector number. The picker lists printings in this order and the
    card's default art is the first — one rule, and the default is always
    the top option in the picker. When it disagrees with Scryfall's own
    representative print, this is the place to tune."""
    released = (card.get("released_at") or "").replace("-", "")
    if card.get("set_type") in _ODDBALL_SET_TYPES:
        tier = 4
    elif card.get("digital"):
        tier = 3
    elif card.get("promo"):
        tier = 2
    elif not _is_plain(card):
        tier = 1
    else:
        tier = 0
    if card.get("image_status") in {"missing", "placeholder"}:
        tier += 5
    return (
        tier,
        -int(released) if released.isdigit() else 0,
        (card.get("set") or "").upper(),
        card.get("collector_number") or "",
    )


def _printing_row(card: dict) -> tuple:
    """The columns the picker shows (`shapes.Printing`, minus rank), from a raw
    Scryfall printing."""
    faces = card.get("card_faces") or []
    img = card.get("image_uris") or (faces[0].get("image_uris") if faces else None) or {}
    return (
        card["oracle_id"],
        (card.get("set") or "").upper(),
        card.get("collector_number") or "",
        card.get("set_name") or "",
        card.get("released_at") or "",
        img.get("normal") or img.get("large") or "",
        img.get("small") or img.get("normal") or "",
        1 if card.get("promo") else 0,
        1 if card.get("digital") else 0,
        1 if card.get("full_art") else 0,
        json.dumps(card.get("frame_effects") or []),
        card.get("border_color") or "",
        json.dumps(card.get("finishes") or []),
        card.get("artist") or "",
    )


def _printing_dict(row: sqlite3.Row) -> dict:
    return {
        "set": row["set_code"],
        "collector_number": row["collector_number"],
        "set_name": row["set_name"],
        "released_at": row["released_at"],
        "image": row["image"],
        "image_small": row["image_small"],
        "promo": bool(row["promo"]),
        "digital": bool(row["digital"]),
        "full_art": bool(row["full_art"]),
        "frame_effects": json.loads(row["frame_effects"] or "[]"),
        "border_color": row["border_color"],
        "finishes": json.loads(row["finishes"] or "[]"),
        "artist": row["artist"],
    }


def _face_rows(card: dict) -> list[tuple]:
    """(face_name, oracle_id, face_idx, mana_cost, type_line, oracle_text, image, image_small,
    power, toughness, loyalty) for every face whose name differs from the card's full name — the engine
    reports halves/back faces by their own name ("Murkwater Pathway")."""
    faces = card.get("card_faces") or []
    if len(faces) < 2 or card.get("layout") in _SKIP_LAYOUTS or not card.get("oracle_id"):
        return []
    top = card.get("image_uris") or {}
    rows = []
    for idx, face in enumerate(faces):
        name = face.get("name")
        if not name or name == card.get("name"):
            continue
        img = face.get("image_uris") or top
        rows.append(
            (
                name,
                card["oracle_id"],
                idx,
                face.get("mana_cost") or "",
                face.get("type_line") or "",
                face.get("oracle_text") or "",
                img.get("normal") or img.get("large") or "",
                img.get("small") or img.get("normal") or "",
                *_stats(face),
            )
        )
    return rows


def _stats(card: dict) -> tuple[str, str, str]:
    """(power, toughness, loyalty) as Scryfall prints them: strings, because
    "*", "1+*" and "X" are values; "" when the card or face has none."""
    return (str(card.get("power") or ""), str(card.get("toughness") or ""), str(card.get("loyalty") or ""))


def _card_row(card: dict) -> tuple | None:
    """The card row from its default printing: the oracle-level columns are
    the same on every printing; image, set and number are this printing's."""
    if card.get("layout") in _SKIP_LAYOUTS:
        return None
    name = card.get("name")
    oracle_id = card.get("oracle_id")
    if not name or not oracle_id:
        return None
    faces = card.get("card_faces") or []
    image = card.get("image_uris") or (faces[0].get("image_uris") if faces else None) or {}
    return (
        oracle_id,
        name,
        card.get("mana_cost") or (faces[0].get("mana_cost", "") if faces else ""),
        float(card.get("cmc") or 0),
        card.get("type_line") or "",
        card.get("oracle_text") or (faces[0].get("oracle_text", "") if faces else ""),
        json.dumps(card.get("color_identity") or []),
        (card.get("legalities") or {}).get("commander", "not_legal"),
        image.get("normal") or image.get("large") or image.get("small") or "",
        image.get("small") or image.get("normal") or "",
        (card.get("set") or "").upper(),
        card.get("collector_number") or "",
        1 if card.get("game_changer") else 0,
        int(card["edhrec_rank"]) if card.get("edhrec_rank") is not None else None,
        json.dumps(card.get("keywords") or []),
        # A card of several faces has these on each face only; the row is its
        # first face, as its cost and text are.
        *(_stats(card) if any(_stats(card)) or not faces else _stats(faces[0])),
    )


class CardIndex:
    """SQLite-backed card index with FTS search. Thread-safe for reads."""

    def __init__(self, db_path: Path = DB_PATH, bulk: Path = CARDS_BULK, flavor_names: Path = FLAVOR_NAMES_JSON):
        self.db_path = db_path
        self.bulk = bulk
        self.flavor_names = flavor_names
        # One read-only connection per thread: a single sqlite3 connection shared
        # across threads (gameplan builds in to_thread + request handlers) garbles
        # rows under concurrency (seen: a NULL color_identity that doesn't exist).
        self._local = threading.local()
        self._folded: dict[str, str] | None = None
        self._folded_lock = threading.Lock()

    def _schema_version(self) -> int:
        with sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True) as conn:
            return conn.execute("PRAGMA user_version").fetchone()[0]

    def _needs_rebuild(self) -> bool:
        if not self.db_path.exists():
            return True
        if not self.bulk.exists():
            # Keep the existing DB if the source is gone (prod: the image drops
            # the bulk after seeding). Say so loudly if it predates this code —
            # queries against a missing table are a much worse way to find out.
            if self._schema_version() != SCHEMA_VERSION:
                logger.error(
                    "card index %s is schema v%d but this code expects v%d, and the cards bulk (%s) is gone: "
                    "rebuild the seed with `python -m fullpod_server.preprocess card-index`",
                    self.db_path,
                    self._schema_version(),
                    SCHEMA_VERSION,
                    self.bulk,
                )
            return False
        if self.bulk.stat().st_mtime > self.db_path.stat().st_mtime:
            return True
        return self._schema_version() != SCHEMA_VERSION

    def build(self, *, force: bool = False) -> None:
        """Build the SQLite index from the default_cards JSONL if stale. One
        pass over the file: every kept printing goes to `printings`; per card
        the best printing so far (`printing_order`) is remembered as the card
        row, so the raw card objects never sit in memory together."""
        if not force and not self._needs_rebuild():
            return
        assert self.bulk.exists(), f"cards bulk not found: {self.bulk}"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.db_path.with_suffix(".building")
        tmp.unlink(missing_ok=True)
        conn = sqlite3.connect(tmp)
        conn.executescript(
            """
            CREATE TABLE cards(
                oracle_id TEXT PRIMARY KEY, name TEXT NOT NULL, mana_cost TEXT,
                cmc REAL, type_line TEXT, oracle_text TEXT, color_identity TEXT,
                commander_legal TEXT, image TEXT, image_small TEXT,
                set_code TEXT, collector_number TEXT,
                game_changer INTEGER NOT NULL DEFAULT 0, edhrec_rank INTEGER, keywords TEXT,
                power TEXT, toughness TEXT, loyalty TEXT
            );
            CREATE VIRTUAL TABLE cards_fts USING fts5(name, type_line, oracle_text, content='');
            CREATE INDEX idx_name_nocase ON cards(name COLLATE NOCASE);
            CREATE INDEX idx_rank ON cards(edhrec_rank);
            CREATE TABLE faces(
                face_name TEXT NOT NULL, oracle_id TEXT NOT NULL, face_idx INTEGER,
                mana_cost TEXT, type_line TEXT, oracle_text TEXT, image TEXT, image_small TEXT,
                power TEXT, toughness TEXT, loyalty TEXT
            );
            CREATE INDEX idx_face_name ON faces(face_name COLLATE NOCASE);
            CREATE TABLE aliases(
                alias_name TEXT NOT NULL, oracle_id TEXT NOT NULL,
                set_code TEXT, collector_number TEXT
            );
            CREATE INDEX idx_alias_name ON aliases(alias_name COLLATE NOCASE);
            CREATE TABLE printings(
                oracle_id TEXT NOT NULL, rank INTEGER NOT NULL,
                set_code TEXT NOT NULL, collector_number TEXT NOT NULL, set_name TEXT, released_at TEXT,
                image TEXT, image_small TEXT, promo INTEGER, digital INTEGER, full_art INTEGER,
                frame_effects TEXT, border_color TEXT, finishes TEXT, artist TEXT
            );
            CREATE INDEX idx_printings_card ON printings(oracle_id, rank);
            CREATE INDEX idx_printings_number ON printings(set_code, collector_number);
            """
        )
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        # oracle_id -> (order key, card row, face rows) of the best printing so far
        best: dict[str, tuple[tuple, tuple, list[tuple]]] = {}
        # oracle_id -> [(order key, printing row)]; ranked once the file is read
        prints: dict[str, list[tuple[tuple, tuple]]] = {}
        with open(self.bulk, encoding="utf-8") as f:
            for line in f:
                line = line.strip().rstrip(",")
                if not line or line in "[]":
                    continue
                card = json.loads(line)
                if not _keep_printing(card) or not card.get("oracle_id") or not card.get("name"):
                    continue
                key = printing_order(card)
                prints.setdefault(card["oracle_id"], []).append((key, _printing_row(card)))
                if card["oracle_id"] not in best or key < best[card["oracle_id"]][0]:
                    best[card["oracle_id"]] = (key, _card_row(card), _face_rows(card))
        rows = [row for _, row, _ in best.values()]
        conn.executemany("INSERT INTO cards VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        conn.executemany(
            "INSERT INTO cards_fts(rowid, name, type_line, oracle_text) "
            "VALUES ((SELECT rowid FROM cards WHERE oracle_id=?), ?, ?, ?)",
            [(r[0], r[1], r[4], r[5]) for r in rows],
        )
        conn.executemany(
            "INSERT INTO faces VALUES (?,?,?,?,?,?,?,?,?,?,?)", [f for _, _, fs in best.values() for f in fs]
        )
        conn.executemany(
            "INSERT INTO printings VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (row[0], rank, *row[1:])
                for ranked in prints.values()
                for rank, (_, row) in enumerate(sorted(ranked, key=lambda kr: kr[0]))
            ],
        )
        # Alias rows join by card name; a flavor name whose card isn't in the
        # index (a card this bulk predates) simply inserts nothing.
        conn.executemany(
            "INSERT INTO aliases SELECT ?, oracle_id, ?, ? FROM cards WHERE name = ? COLLATE NOCASE",
            [
                (alias, a.get("set") or "", a.get("number") or "", a["name"])
                for alias, a in _flavor_aliases(self.flavor_names).items()
            ],
        )
        conn.commit()
        conn.close()
        tmp.replace(self.db_path)
        self._local = threading.local()
        self._folded = None
        logger.info("Built card index: %d cards from %s", len(rows), self.bulk)

    @property
    def conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            self._local.conn = conn
        return conn

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM cards").fetchone()[0]

    def printings(self, oracle_id: str) -> list[dict]:
        """Every English paper printing of a card in `printing_order` — the
        first is the card's default art. Empty for an unknown id."""
        rows = self.conn.execute("SELECT * FROM printings WHERE oracle_id = ? ORDER BY rank", (oracle_id,)).fetchall()
        return [_printing_dict(r) for r in rows]

    def printing_images(self, printings: list[tuple[str, str]]) -> dict[tuple[str, str], tuple[str, str]]:
        """(SET, number) -> (image, image_small) for many printings at once: a
        pasted Moxfield list gets its art in one query. A pair the index
        doesn't know (a non-English or digital-only print) is simply absent."""
        wanted = list({((s or "").upper(), n) for s, n in printings if s and n})
        out: dict[tuple[str, str], tuple[str, str]] = {}
        for i in range(0, len(wanted), 400):  # SQLite's default variable limit is 999
            chunk = wanted[i : i + 400]
            rows = self.conn.execute(
                "SELECT set_code, collector_number, image, image_small FROM printings WHERE "
                + " OR ".join("(set_code = ? AND collector_number = ?)" for _ in chunk),
                [v for pair in chunk for v in pair],
            ).fetchall()
            for r in rows:
                out[(r["set_code"], r["collector_number"])] = (r["image"], r["image_small"])
        return out

    @staticmethod
    def _to_dict(row: sqlite3.Row) -> dict:
        return {
            "oracle_id": row["oracle_id"],
            "name": row["name"],
            "mana_cost": row["mana_cost"],
            "cmc": row["cmc"],
            "type_line": row["type_line"],
            "oracle_text": row["oracle_text"],
            "color_identity": json.loads(row["color_identity"]),
            "commander_legal": row["commander_legal"],
            "image": row["image"],
            "image_small": row["image_small"],
            "set_code": row["set_code"],
            "collector_number": row["collector_number"],
            "game_changer": bool(row["game_changer"]),
            "edhrec_rank": row["edhrec_rank"],
            "keywords": json.loads(row["keywords"] or "[]"),
            "power": row["power"] or "",
            "toughness": row["toughness"] or "",
            "loyalty": row["loyalty"] or "",
        }

    def _alias(self, name: str) -> dict | None:
        """A flavor name resolves to its real card, keeping the printing the
        flavor name belongs to (the engine only knows the real name, so callers
        must use `card["name"]`, not what the user typed)."""
        row = self.conn.execute(
            "SELECT a.alias_name, a.set_code AS alias_set, a.collector_number AS alias_number, c.* "
            "FROM aliases a JOIN cards c ON c.oracle_id = a.oracle_id "
            "WHERE a.alias_name = ? COLLATE NOCASE LIMIT 1",
            (name,),
        ).fetchone()
        if not row:
            return None
        card = self._to_dict(row)
        card.update(
            {
                "flavor_name": row["alias_name"],
                "set_code": row["alias_set"] or card["set_code"],
                "collector_number": row["alias_number"] or card["collector_number"],
            }
        )
        return card

    def _unfold(self, name: str) -> str | None:
        """The index's spelling of a name given without its diacritics
        (`Lim-Dul's Vault` → `Lim-Dûl's Vault`), or None. The table of names
        that fold to something else is small (a few hundred) and built once."""
        if self._folded is None:
            with self._folded_lock:
                if self._folded is None:
                    table: dict[str, str] = {}
                    for sql in (
                        "SELECT name FROM cards",
                        "SELECT face_name FROM faces",
                        "SELECT alias_name FROM aliases",
                    ):
                        for (n,) in self.conn.execute(sql):
                            folded = fold_name(n)
                            if folded != n:
                                table.setdefault(folded.casefold(), n)
                    self._folded = table
        return self._folded.get(fold_name(name).casefold())

    def get(self, name: str) -> dict | None:
        """Card by exact name; a face name (split half, MDFC/transform back face,
        adventure) resolves to its card with that face's text and image, and a
        flavor name (`Widow-Making Infiltrator`) to the real card it prints.
        A name spelled without its diacritics (the engine's spelling, and most
        decklist exports') resolves too — the returned `name` is the index's."""
        row = self.conn.execute("SELECT * FROM cards WHERE name = ? COLLATE NOCASE LIMIT 1", (name,)).fetchone()
        if row:
            return self._to_dict(row)
        face = self.conn.execute(
            "SELECT f.power AS face_power, f.toughness AS face_toughness, f.loyalty AS face_loyalty, f.*, c.* "
            "FROM faces f JOIN cards c ON c.oracle_id = f.oracle_id "
            "WHERE f.face_name = ? COLLATE NOCASE LIMIT 1",
            (name,),
        ).fetchone()
        if not face:
            if alias := self._alias(name):
                return alias
            accented = self._unfold(name)
            return self.get(accented) if accented and accented.casefold() != name.casefold() else None
        card = self._to_dict(face)
        card.update(
            {
                "name": face["face_name"],
                "full_name": face["name"],
                "face": face["face_idx"],
                "mana_cost": face["mana_cost"],
                "type_line": face["type_line"],
                "oracle_text": face["oracle_text"],
                "power": face["face_power"] or "",
                "toughness": face["face_toughness"] or "",
                "loyalty": face["face_loyalty"] or "",
                "image": face["image"] or card["image"],
                "image_small": face["image_small"] or card["image_small"],
            }
        )
        return card

    def whole(self, name: str) -> dict | None:
        """`get(name)`, and for a card of more than one face a `faces` list of
        all of them in order (`name`, `mana_cost`, `type_line`, `oracle_text`,
        `power`, `toughness`, `loyalty`), whichever of its names was asked
        for. `get` answers such a card with one face's text: an adventure's
        creature without its spell, the first half of a split card, a front
        face without its back. A reader that plans around the card needs the
        rest (`gameplan.build_prompt`, #98)."""
        card = self.get(name)
        if card is None:
            return None
        faces = self.conn.execute(
            "SELECT face_name, mana_cost, type_line, oracle_text, power, toughness, loyalty "
            "FROM faces WHERE oracle_id = ? ORDER BY face_idx",
            (card["oracle_id"],),
        ).fetchall()
        if len(faces) < 2:
            return card
        return {
            **card,
            "faces": [
                {
                    "name": f["face_name"],
                    "mana_cost": f["mana_cost"] or "",
                    "type_line": f["type_line"] or "",
                    "oracle_text": f["oracle_text"] or "",
                    "power": f["power"] or "",
                    "toughness": f["toughness"] or "",
                    "loyalty": f["loyalty"] or "",
                }
                for f in faces
            ],
        }

    def one_faced(self, name: str) -> bool:
        """True when `get(name)` is the whole card: the name resolves, and to
        a card with a single face. A face name (`Murkwater Pathway`, `Ice`,
        an adventure's creature) and a multi-face card's full name (`Fire //
        Ice`, whose row carries the first face's text) are one face of
        something larger, so a reader of the card's text needs more than the
        index's answer (`board_text`, #78)."""
        card = self.get(name)
        if card is None or card.get("full_name"):
            return False
        row = self.conn.execute("SELECT 1 FROM faces WHERE oracle_id = ? LIMIT 1", (card["oracle_id"],)).fetchone()
        return row is None

    def search(self, query: str, limit: int = 30) -> list[dict]:
        query = query.strip()
        if not query:
            return []
        # Prefix-match each term against the FTS index; fall back to LIKE on name.
        fts_query = " ".join(f'"{t}"*' for t in query.split() if t)
        try:
            rows = self.conn.execute(
                "SELECT c.* FROM cards_fts f JOIN cards c ON c.rowid = f.rowid "
                "WHERE cards_fts MATCH ? ORDER BY rank LIMIT ?",
                (fts_query, limit),
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []
        if not rows:
            rows = self.conn.execute(
                "SELECT * FROM cards WHERE name LIKE ? COLLATE NOCASE ORDER BY name LIMIT ?",
                (f"%{query}%", limit),
            ).fetchall()
        return [self._to_dict(r) for r in rows]

    # ---- pools for deck generation ----

    def commander_legal_by_rank(self, limit: int = 4000) -> list[dict]:
        """Commander-legal cards by EDHREC popularity (most popular first)."""
        rows = self.conn.execute(
            "SELECT * FROM cards WHERE commander_legal = 'legal' AND edhrec_rank IS NOT NULL "
            "ORDER BY edhrec_rank LIMIT ?",
            (limit,),
        ).fetchall()
        return [self._to_dict(r) for r in rows]

    def legendary_creatures_by_rank(self, limit: int = 400) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM cards WHERE commander_legal = 'legal' AND edhrec_rank IS NOT NULL "
            "AND type_line LIKE 'Legendary%' AND type_line LIKE '%Creature%' ORDER BY edhrec_rank LIMIT ?",
            (limit,),
        ).fetchall()
        return [self._to_dict(r) for r in rows]

    def game_changers(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM cards WHERE game_changer = 1 ORDER BY edhrec_rank").fetchall()
        return [self._to_dict(r) for r in rows]
