"""Tests for the card index — built from a tiny synthetic oracle JSONL."""

import json

import pytest

from fullpod_server.card_data import CardIndex

CARDS = [
    {
        "oracle_id": "o-sol-ring",
        "name": "Sol Ring",
        "layout": "normal",
        "mana_cost": "{1}",
        "cmc": 1,
        "type_line": "Artifact",
        "oracle_text": "{T}: Add {C}{C}.",
        "color_identity": [],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": "https://img/solring.jpg", "small": "https://img/solring_s.jpg"},
    },
    {
        "oracle_id": "o-bolt",
        "name": "Lightning Bolt",
        "layout": "normal",
        "mana_cost": "{R}",
        "cmc": 1,
        "type_line": "Instant",
        "oracle_text": "Lightning Bolt deals 3 damage to any target.",
        "color_identity": ["R"],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": "https://img/bolt.jpg", "small": "https://img/bolt_s.jpg"},
    },
    {
        "oracle_id": "o-derevi",
        "name": "Derevi, Empyrial Tactician",
        "layout": "normal",
        "mana_cost": "{1}{G}{W}{U}",
        "cmc": 4,
        "type_line": "Legendary Creature — Bird Wizard",
        "oracle_text": "Flying.",
        "color_identity": ["G", "U", "W"],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": "https://img/derevi.jpg", "small": "https://img/derevi_s.jpg"},
    },
    {
        "oracle_id": "o-dauthi",
        "name": "Dauthi Voidwalker",
        "layout": "normal",
        "mana_cost": "{B}{B}",
        "cmc": 2,
        "type_line": "Creature — Dauthi Rogue",
        "oracle_text": "Shadow.",
        "color_identity": ["B"],
        "legalities": {"commander": "legal"},
        "set": "mh2",
        "collector_number": "86",
        "image_uris": {"normal": "https://img/dauthi.jpg", "small": "https://img/dauthi_s.jpg"},
    },
    {  # a name with diacritics: the engine and most decklist sites drop them
        "oracle_id": "o-lorien",
        "name": "Lórien Revealed",
        "layout": "normal",
        "mana_cost": "{3}{U}{U}",
        "cmc": 5,
        "type_line": "Sorcery",
        "oracle_text": "Draw three cards, then discard a card.",
        "color_identity": ["U"],
        "legalities": {"commander": "legal"},
        "set": "ltr",
        "collector_number": "60",
        "image_uris": {"normal": "https://img/lorien.jpg", "small": "https://img/lorien_s.jpg"},
    },
    {  # tokens must be skipped
        "oracle_id": "o-token",
        "name": "Goblin",
        "layout": "token",
        "type_line": "Token Creature — Goblin",
        "legalities": {"commander": "not_legal"},
    },
]


# "Widow-Making Infiltrator" is the Marvel Universe flavor name of Dauthi
# Voidwalker: a printing-level Scryfall field that never reaches oracle-cards.
FLAVOR_NAMES = {
    "version": 1,
    "aliases": {"Widow-Making Infiltrator": {"name": "Dauthi Voidwalker", "set": "MAR", "number": "63"}},
}


@pytest.fixture
def index(tmp_path):
    oracle = tmp_path / "oracle.jsonl"
    oracle.write_text("\n".join(json.dumps(c) for c in CARDS) + "\n")
    flavor = tmp_path / "flavor_names.json"
    flavor.write_text(json.dumps(FLAVOR_NAMES))
    idx = CardIndex(db_path=tmp_path / "cards.sqlite3", oracle_jsonl=oracle, flavor_names=flavor)
    idx.build()
    return idx


def test_build_skips_tokens(index):
    assert index.count() == 5
    assert index.get("Goblin") is None


def test_flavor_name_resolves_to_the_real_card_and_its_printing(index):
    card = index.get("widow-making infiltrator")
    assert card["name"] == "Dauthi Voidwalker"
    assert card["flavor_name"] == "Widow-Making Infiltrator"
    # The printing the flavor name belongs to, not the card's default (MH2 86).
    assert (card["set_code"], card["collector_number"]) == ("MAR", "63")


def test_real_names_are_not_shadowed_by_aliases(index):
    card = index.get("Dauthi Voidwalker")
    assert card["name"] == "Dauthi Voidwalker" and "flavor_name" not in card
    assert (card["set_code"], card["collector_number"]) == ("MH2", "86")


def test_unknown_name_is_still_unknown(index):
    assert index.get("Widow-Making Assassin") is None


def test_missing_flavor_file_is_not_fatal(tmp_path):
    oracle = tmp_path / "oracle.jsonl"
    oracle.write_text("\n".join(json.dumps(c) for c in CARDS) + "\n")
    idx = CardIndex(db_path=tmp_path / "cards.sqlite3", oracle_jsonl=oracle, flavor_names=tmp_path / "nope.json")
    idx.build()
    assert idx.get("Sol Ring")["name"] == "Sol Ring"
    assert idx.get("Widow-Making Infiltrator") is None


def test_a_name_without_its_diacritics_resolves_to_the_index_spelling(index):
    """XMage spells it `Lorien Revealed` (so does every board event and most
    pasted lists); the index keeps Scryfall's mark. The returned name is the
    index's — callers fold it again for the engine."""
    assert index.get("Lorien Revealed")["name"] == "Lórien Revealed"
    assert index.get("lorien revealed")["name"] == "Lórien Revealed"
    assert index.get("Lórien Revealed")["name"] == "Lórien Revealed"
    assert index.get("Lorien Concealed") is None


def test_get_is_case_insensitive(index):
    card = index.get("sol ring")
    assert card["name"] == "Sol Ring"
    assert card["image"] == "https://img/solring.jpg"
    assert card["color_identity"] == []


def test_search_prefix_and_relevance(index):
    names = [c["name"] for c in index.search("light")]
    assert "Lightning Bolt" in names
    names = [c["name"] for c in index.search("derevi")]
    assert names and names[0] == "Derevi, Empyrial Tactician"


def test_search_matches_oracle_text(index):
    names = [c["name"] for c in index.search("damage")]
    assert "Lightning Bolt" in names


def test_search_empty_returns_nothing(index):
    assert index.search("   ") == []


def test_rebuild_only_when_stale(index, tmp_path):
    # A second build without touching the source is a no-op (no exception, same count).
    index.build()
    assert index.count() == 5


def test_color_identity_and_legality_preserved(index):
    derevi = index.get("Derevi, Empyrial Tactician")
    assert set(derevi["color_identity"]) == {"G", "U", "W"}
    assert derevi["commander_legal"] == "legal"


def test_concurrent_lookups_from_many_threads_are_consistent(tmp_path):
    """Regression: a shared connection across threads returned garbled rows (NULL fields)."""
    import json as _json
    from concurrent.futures import ThreadPoolExecutor

    from fullpod_server.card_data import CardIndex

    cards = [
        {
            "oracle_id": f"o{i}",
            "name": f"Card {i}",
            "layout": "normal",
            "cmc": 1,
            "type_line": "Instant",
            "color_identity": ["R"],
            "legalities": {"commander": "legal"},
            "image_uris": {"normal": "x"},
        }
        for i in range(200)
    ]
    oracle = tmp_path / "o.jsonl"
    oracle.write_text("\n".join(_json.dumps(c) for c in cards) + "\n")
    index = CardIndex(db_path=tmp_path / "c.sqlite3", oracle_jsonl=oracle)
    index.build()

    def worker(seed: int) -> int:
        bad = 0
        for i in range(300):
            row = index.get(f"Card {(seed * 7 + i) % 200}")
            if row is None or row["color_identity"] != ["R"] or not row["name"].startswith("Card "):
                bad += 1
        return bad

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(worker, range(8))) == 0


def test_face_names_resolve_to_their_card(tmp_path):
    import json as _json

    from fullpod_server.card_data import CardIndex

    cards = [
        {
            "oracle_id": "mdfc",
            "name": "Clearwater Pathway // Murkwater Pathway",
            "layout": "modal_dfc",
            "cmc": 0,
            "type_line": "Land // Land",
            "color_identity": ["U", "B"],
            "legalities": {"commander": "legal"},
            "card_faces": [
                {
                    "name": "Clearwater Pathway",
                    "mana_cost": "",
                    "type_line": "Land",
                    "oracle_text": "{T}: Add {U}.",
                    "image_uris": {"normal": "front.jpg", "small": "front-s.jpg"},
                },
                {
                    "name": "Murkwater Pathway",
                    "mana_cost": "",
                    "type_line": "Land",
                    "oracle_text": "{T}: Add {B}.",
                    "image_uris": {"normal": "back.jpg", "small": "back-s.jpg"},
                },
            ],
        },
        {
            "oracle_id": "split",
            "name": "Fire // Ice",
            "layout": "split",
            "cmc": 4,
            "type_line": "Instant // Instant",
            "color_identity": ["U", "R"],
            "legalities": {"commander": "legal"},
            "image_uris": {"normal": "fireice.jpg", "small": "fireice-s.jpg"},
            "card_faces": [
                {
                    "name": "Fire",
                    "mana_cost": "{1}{R}",
                    "type_line": "Instant",
                    "oracle_text": "Fire deals 2 damage divided.",
                },
                {
                    "name": "Ice",
                    "mana_cost": "{1}{U}",
                    "type_line": "Instant",
                    "oracle_text": "Tap target permanent. Draw a card.",
                },
            ],
        },
    ]
    oracle = tmp_path / "o.jsonl"
    oracle.write_text("\n".join(_json.dumps(c) for c in cards) + "\n")
    index = CardIndex(db_path=tmp_path / "c.sqlite3", oracle_jsonl=oracle)
    index.build()
    back = index.get("Murkwater Pathway")
    assert back is not None
    assert back["name"] == "Murkwater Pathway" and back["full_name"] == "Clearwater Pathway // Murkwater Pathway"
    assert back["image"] == "back.jpg" and back["oracle_text"] == "{T}: Add {B}." and back["face"] == 1
    assert back["color_identity"] == ["U", "B"]  # card-level fields kept
    ice = index.get("ice")  # case-insensitive
    assert ice["image"] == "fireice.jpg" and ice["mana_cost"] == "{1}{U}"
    assert index.get("Fire // Ice")["name"] == "Fire // Ice"  # full name still exact
    assert index.get("Nope") is None
