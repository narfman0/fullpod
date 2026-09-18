"""Card data service: local Scryfall oracle index with fast search.

Reads the user's existing `~/workspace/mtg/oracle-cards.jsonl` (managed by their
sync_cards.py — we never rewrite it) into a SQLite DB with an FTS index, rebuilt
only when the source file is newer than the DB. Serves card search + lookup for
the deckbuilder and card images (hotlinked Scryfall image_uris) for the board.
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


def _default_oracle() -> Path:
    # Scryfall's oracle-cards bulk file: under FULLPOD_HOME in prod images; the
    # dev box keeps a copy in ~/workspace/mtg.
    candidate = under("FULLPOD_ORACLE_JSONL", "oracle-cards.jsonl")
    legacy = Path.home() / "workspace/mtg/oracle-cards.jsonl"
    return candidate if candidate.exists() or not legacy.exists() else legacy


ORACLE_JSONL = _default_oracle()
DB_PATH = under("FULLPOD_CARD_DB", "cards.sqlite3")

# Bump when the table layout changes; a mismatched DB is rebuilt on startup.
SCHEMA_VERSION = 4  # v4: flavor-name aliases (v3: face names for split/MDFC/adventure cards)

# Flavor names ("Widow-Making Infiltrator" = Dauthi Voidwalker in Marvel
# Universe) are a *printing* field: Scryfall puts them in default-cards, never
# in the oracle-cards bulk this index is built from. Decklist sites export
# them, so a pasted list can carry names no oracle row has. Generated data, not
# source — `python -m fullpod_server.preprocess flavor-names` (`make data`)
# writes it; the index simply has no aliases until it does.
FLAVOR_NAMES_JSON = under("FULLPOD_FLAVOR_NAMES", "flavor-names.json")


def _flavor_aliases(path: Path = FLAVOR_NAMES_JSON) -> dict[str, dict]:
    """{flavor name: {"name", "set", "number"}}; empty if the file is missing."""
    if not path.exists():
        logger.warning("flavor-name aliases not found: %s", path)
        return {}
    return json.loads(path.read_text()).get("aliases") or {}


def fold_name(name: str) -> str:
    """The name without diacritics: `Lórien Revealed` → `Lorien Revealed`.
    XMage names every card this way and most decklist sites export this way;
    Scryfall (the index) keeps the marks. Matching across the two happens on
    the folded form, in `CardIndex.get` and `xmage_cards.is_implemented`."""
    return "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c))


# Layout types we skip (tokens, art cards, etc. aren't deckbuildable).
_SKIP_LAYOUTS = {"token", "double_faced_token", "emblem", "art_series", "vanguard", "scheme", "planar"}


def _face_rows(card: dict) -> list[tuple]:
    """(face_name, oracle_id, face_idx, mana_cost, type_line, oracle_text, image, image_small)
    for every face whose name differs from the card's full name — the engine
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
            )
        )
    return rows


def _card_row(card: dict) -> tuple | None:
    """Extract the columns we store from a raw Scryfall oracle card."""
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
    )


class CardIndex:
    """SQLite-backed card index with FTS search. Thread-safe for reads."""

    def __init__(
        self, db_path: Path = DB_PATH, oracle_jsonl: Path = ORACLE_JSONL, flavor_names: Path = FLAVOR_NAMES_JSON
    ):
        self.db_path = db_path
        self.oracle_jsonl = oracle_jsonl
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
        if not self.oracle_jsonl.exists():
            # Keep the existing DB if the source is gone (prod: the image drops
            # the bulk after seeding). Say so loudly if it predates this code —
            # queries against a missing table are a much worse way to find out.
            if self._schema_version() != SCHEMA_VERSION:
                logger.error(
                    "card index %s is schema v%d but this code expects v%d, and the oracle bulk (%s) is gone: "
                    "rebuild the seed with `python -m fullpod_server.preprocess card-index`",
                    self.db_path,
                    self._schema_version(),
                    SCHEMA_VERSION,
                    self.oracle_jsonl,
                )
            return False
        if self.oracle_jsonl.stat().st_mtime > self.db_path.stat().st_mtime:
            return True
        return self._schema_version() != SCHEMA_VERSION

    def build(self, *, force: bool = False) -> None:
        """Build the SQLite index from the oracle JSONL if stale."""
        if not force and not self._needs_rebuild():
            return
        assert self.oracle_jsonl.exists(), f"oracle file not found: {self.oracle_jsonl}"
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
                game_changer INTEGER NOT NULL DEFAULT 0, edhrec_rank INTEGER, keywords TEXT
            );
            CREATE VIRTUAL TABLE cards_fts USING fts5(name, type_line, oracle_text, content='');
            CREATE INDEX idx_name_nocase ON cards(name COLLATE NOCASE);
            CREATE INDEX idx_rank ON cards(edhrec_rank);
            CREATE TABLE faces(
                face_name TEXT NOT NULL, oracle_id TEXT NOT NULL, face_idx INTEGER,
                mana_cost TEXT, type_line TEXT, oracle_text TEXT, image TEXT, image_small TEXT
            );
            CREATE INDEX idx_face_name ON faces(face_name COLLATE NOCASE);
            CREATE TABLE aliases(
                alias_name TEXT NOT NULL, oracle_id TEXT NOT NULL,
                set_code TEXT, collector_number TEXT
            );
            CREATE INDEX idx_alias_name ON aliases(alias_name COLLATE NOCASE);
            """
        )
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        rows, faces, count = [], [], 0
        with open(self.oracle_jsonl) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                card = json.loads(line)
                row = _card_row(card)
                if row is None:
                    continue
                rows.append(row)
                faces.extend(_face_rows(card))
                if len(rows) >= 2000:
                    count += self._flush(conn, rows)
                    rows = []
        count += self._flush(conn, rows)
        conn.executemany("INSERT INTO faces VALUES (?,?,?,?,?,?,?,?)", faces)
        # Alias rows join by oracle name; a flavor name whose card isn't in the
        # index (a card this oracle file predates) simply inserts nothing.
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
        logger.info("Built card index: %d cards from %s", count, self.oracle_jsonl)

    @staticmethod
    def _flush(conn: sqlite3.Connection, rows: list[tuple]) -> int:
        conn.executemany("INSERT OR IGNORE INTO cards VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        # FTS rowid tracks cards.rowid via name; keep it simple: reinsert names.
        conn.executemany(
            "INSERT INTO cards_fts(rowid, name, type_line, oracle_text) "
            "VALUES ((SELECT rowid FROM cards WHERE oracle_id=?), ?, ?, ?)",
            [(r[0], r[1], r[4], r[5]) for r in rows],
        )
        return len(rows)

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
            "SELECT f.*, c.* FROM faces f JOIN cards c ON c.oracle_id = f.oracle_id "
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
                "image": face["image"] or card["image"],
                "image_small": face["image_small"] or card["image_small"],
            }
        )
        return card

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
