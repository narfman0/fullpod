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
    idx = CardIndex(db_path=tmp_path / "cards.sqlite3", bulk=oracle, flavor_names=flavor)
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
    idx = CardIndex(db_path=tmp_path / "cards.sqlite3", bulk=oracle, flavor_names=tmp_path / "nope.json")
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


def test_the_marks_xmage_drops_fold_away_too(tmp_path):
    """Scryfall prints a spaced ellipsis and a modifier-letter colon where the
    engine writes "..." and nothing at all. Found by the coverage check
    (`preprocess.py coverage`): without this the engine card list and the card
    index disagree about three real cards, and a deck holding one is refused
    as unimplemented."""
    from fullpod_server.card_data import fold_name

    cards = [
        {
            "oracle_id": "o-power",
            "name": "With Great Power . . .",
            "layout": "normal",
            "type_line": "Enchantment",
            "color_identity": ["W"],
            "legalities": {"commander": "legal"},
        },
        {
            "oracle_id": "o-rato",
            "name": "Ratonhnhaké\ua789ton",
            "layout": "normal",
            "type_line": "Legendary Creature — Human Assassin",
            "color_identity": ["G"],
            "legalities": {"commander": "legal"},
        },
    ]
    bulk = tmp_path / "bulk.jsonl"
    bulk.write_text("\n".join(json.dumps(c) for c in cards) + "\n")
    idx = CardIndex(db_path=tmp_path / "cards.sqlite3", bulk=bulk, flavor_names=tmp_path / "nope.json")
    idx.build()
    assert fold_name("With Great Power . . .") == "With Great Power..."
    # the engine sometimes spaces its own ellipsis (Scryfall "I'm a Doctor, Not a . . .")
    assert fold_name("I'm a Doctor, Not a ...") == fold_name("I'm a Doctor, Not a . . .")
    assert fold_name("Ratonhnhaké\ua789ton") == "Ratonhnhaketon"
    # the engine's spelling, which is what a board event and the card list carry
    assert idx.get("With Great Power...")["name"] == "With Great Power . . ."
    assert idx.get("Ratonhnhaketon")["name"] == "Ratonhnhaké\ua789ton"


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
    index = CardIndex(db_path=tmp_path / "c.sqlite3", bulk=oracle)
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
    index = CardIndex(db_path=tmp_path / "c.sqlite3", bulk=oracle)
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
    # One face is not the whole card (board_text, #78).
    assert not any(index.one_faced(n) for n in ("Murkwater Pathway", "Fire // Ice", "ice", "Nope"))


def test_power_toughness_and_loyalty_are_on_the_row_and_on_each_face(tmp_path):
    """What a plan's author needs to judge a body or a planeswalker's
    ultimate (#98): the strings Scryfall prints ("*", "1+*", "X"), "" when
    the card has none."""
    cards = [
        {**CARDS[2], "power": "2", "toughness": "3"},
        {**CARDS[0]},
        {
            "oracle_id": "o-goyf",
            "name": "Tarmogoyf",
            "layout": "normal",
            "type_line": "Creature — Lhurgoyf",
            "oracle_text": "",
            "power": "*",
            "toughness": "1+*",
            "legalities": {"commander": "legal"},
        },
        {
            "oracle_id": "o-jace",
            "name": "Jace Beleren",
            "layout": "normal",
            "type_line": "Legendary Planeswalker — Jace",
            "oracle_text": "+2: Each player draws a card.",
            "loyalty": "3",
            "legalities": {"commander": "legal"},
        },
        {
            "oracle_id": "o-giant",
            "name": "Bonecrusher Giant // Stomp",
            "layout": "adventure",
            "type_line": "Creature — Giant // Instant — Adventure",
            "legalities": {"commander": "legal"},
            "card_faces": [
                {
                    "name": "Bonecrusher Giant",
                    "mana_cost": "{2}{R}",
                    "type_line": "Creature — Giant",
                    "oracle_text": "Whenever this creature becomes the target of a spell, it deals 2 damage.",
                    "power": "4",
                    "toughness": "3",
                },
                {
                    "name": "Stomp",
                    "mana_cost": "{1}{R}",
                    "type_line": "Instant — Adventure",
                    "oracle_text": "Stomp deals 2 damage to any target.",
                },
            ],
        },
    ]
    oracle = tmp_path / "o.jsonl"
    oracle.write_text("\n".join(json.dumps(c) for c in cards) + "\n")
    index = CardIndex(db_path=tmp_path / "c.sqlite3", bulk=oracle)
    index.build()

    def stats(name):
        card = index.get(name)
        return card["power"], card["toughness"], card["loyalty"]

    assert stats("Derevi, Empyrial Tactician") == ("2", "3", "")
    assert stats("Sol Ring") == ("", "", "")
    assert stats("Tarmogoyf") == ("*", "1+*", "")
    assert stats("Jace Beleren") == ("", "", "3")
    # A card of several faces: the row is its first face, a face name its own.
    assert stats("Bonecrusher Giant // Stomp") == ("4", "3", "")
    assert stats("Bonecrusher Giant") == ("4", "3", "")
    assert stats("Stomp") == ("", "", "")


def test_whole_is_the_card_with_every_face_it_has(tmp_path):
    """`get` answers a multi-face card with one face's text; `whole` adds the
    rest, by any of its names, for a reader that needs all of the card."""
    cards = [
        CARDS[0],
        {
            "oracle_id": "split",
            "name": "Fire // Ice",
            "layout": "split",
            "type_line": "Instant // Instant",
            "legalities": {"commander": "legal"},
            "card_faces": [
                {"name": "Fire", "mana_cost": "{1}{R}", "type_line": "Instant", "oracle_text": "Fire deals 2 damage."},
                {"name": "Ice", "mana_cost": "{1}{U}", "type_line": "Instant", "oracle_text": "Tap target permanent."},
            ],
        },
        {
            "oracle_id": "tdfc",
            "name": "Delver of Secrets // Insectile Aberration",
            "layout": "transform",
            "type_line": "Creature — Human Wizard // Creature — Human Insect",
            "legalities": {"commander": "legal"},
            "card_faces": [
                {
                    "name": "Delver of Secrets",
                    "mana_cost": "{U}",
                    "type_line": "Creature — Human Wizard",
                    "oracle_text": "At the beginning of your upkeep, look at the top card of your library.",
                    "power": "1",
                    "toughness": "1",
                },
                {
                    "name": "Insectile Aberration",
                    "mana_cost": "",
                    "type_line": "Creature — Human Insect",
                    "oracle_text": "Flying",
                    "power": "3",
                    "toughness": "2",
                },
            ],
        },
    ]
    oracle = tmp_path / "o.jsonl"
    oracle.write_text("\n".join(json.dumps(c) for c in cards) + "\n")
    index = CardIndex(db_path=tmp_path / "c.sqlite3", bulk=oracle)
    index.build()
    assert "faces" not in index.whole("Sol Ring") and index.whole("Sol Ring") == index.get("Sol Ring")
    assert index.whole("Nope") is None
    for name in ("Fire // Ice", "Ice", "fire"):
        card = index.whole(name)
        assert card["name"] == index.get(name)["name"]
        assert [(f["name"], f["mana_cost"], f["oracle_text"]) for f in card["faces"]] == [
            ("Fire", "{1}{R}", "Fire deals 2 damage."),
            ("Ice", "{1}{U}", "Tap target permanent."),
        ]
    back = index.whole("Delver of Secrets")["faces"][1]
    assert (back["name"], back["type_line"], back["power"], back["toughness"], back["loyalty"]) == (
        "Insectile Aberration",
        "Creature — Human Insect",
        "3",
        "2",
        "",
    )


def test_one_faced_is_a_name_whose_text_is_the_whole_card(index):
    assert index.one_faced("Sol Ring") and index.one_faced("sol ring")
    assert index.one_faced("Lorien Revealed")  # the engine's spelling, without the mark


# ---- printings: every English paper printing, one ordering rule ----


def _printing(oracle_id, name, set_, num, released, *, lang="en", games=("paper",), **extra):
    return {
        "oracle_id": oracle_id,
        "name": name,
        "layout": "normal",
        "lang": lang,
        "games": list(games),
        "set": set_,
        "set_name": set_.upper(),
        "collector_number": num,
        "released_at": released,
        "cmc": 1,
        "type_line": "Artifact",
        "oracle_text": "{T}: Add {C}{C}.",
        "color_identity": [],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": f"{set_}-{num}-n", "small": f"{set_}-{num}-s"},
        "artist": "A",
        "finishes": ["nonfoil"],
        **extra,
    }


SOL_RING_PRINTINGS = [
    _printing("o-sol", "Sol Ring", "lea", "233", "1993-08-05"),
    _printing("o-sol", "Sol Ring", "cmm", "391", "2023-08-04"),  # newest regular: the default
    _printing("o-sol", "Sol Ring", "sld", "1", "2024-06-01", promo=True),  # a promo sorts after regulars
    _printing("o-sol", "Sol Ring", "pmei", "7", "2025-01-01", set_type="memorabilia"),  # oversized: last
    _printing("o-sol", "Sol Ring", "cmm", "391", "2023-08-04", lang="ja"),  # not English: dropped
    _printing("o-sol", "Sol Ring", "y24", "9", "2024-01-01", games=("arena",)),  # Arena only: dropped
    _printing("o-sol", "Sol Ring", "vma", "5", "2014-06-16", games=("mtgo",), digital=True),  # MTGO: kept, sorted late
]


@pytest.fixture
def printings_index(tmp_path):
    bulk = tmp_path / "default-cards.jsonl"
    bulk.write_text("\n".join(json.dumps(c) for c in SOL_RING_PRINTINGS) + "\n")
    idx = CardIndex(db_path=tmp_path / "cards.sqlite3", bulk=bulk, flavor_names=tmp_path / "nope.json")
    idx.build()
    return idx


def test_one_card_row_from_many_printings_and_the_default_is_the_pickers_first(printings_index):
    idx = printings_index
    assert idx.count() == 1
    card = idx.get("Sol Ring")
    prints = idx.printings("o-sol")
    assert [(p["set"], p["collector_number"]) for p in prints] == [
        ("CMM", "391"),
        ("LEA", "233"),
        ("SLD", "1"),
        ("VMA", "5"),
        ("PMEI", "7"),
    ]
    assert (card["set_code"], card["collector_number"], card["image"]) == ("CMM", "391", "cmm-391-n")
    assert (card["set_code"], card["collector_number"]) == (prints[0]["set"], prints[0]["collector_number"])
    assert prints[2]["promo"] is True and prints[0]["artist"] == "A" and prints[0]["finishes"] == ["nonfoil"]


def test_non_english_and_arena_only_printings_are_not_in_the_index(printings_index):
    assert {p["set"] for p in printings_index.printings("o-sol")} == {"CMM", "LEA", "SLD", "VMA", "PMEI"}
    assert printings_index.printings("o-unknown") == []


def test_printing_images_resolves_many_pasted_references_in_one_query(printings_index):
    out = printings_index.printing_images([("cmm", "391"), ("LEA", "233"), ("Y24", "9"), ("", "1"), ("XXX", "")])
    assert out == {("CMM", "391"): ("cmm-391-n", "cmm-391-s"), ("LEA", "233"): ("lea-233-n", "lea-233-s")}
    # more pairs than one statement's variables: still one answer
    many = [("X", str(i)) for i in range(900)] + [("CMM", "391")]
    assert printings_index.printing_images(many) == {("CMM", "391"): ("cmm-391-n", "cmm-391-s")}


def test_printing_order_is_the_documented_rule():
    from fullpod_server.card_data import printing_order

    regular_new = _printing("o", "X", "aaa", "1", "2024-01-01", set_type="commander")
    regular_old = _printing("o", "X", "bbb", "1", "2020-01-01", set_type="expansion")
    secret_lair = _printing("o", "X", "sld", "1", "2026-01-01", set_type="box")
    borderless = _printing("o", "X", "bbb", "300", "2020-01-01", border_color="borderless", frame_effects=["showcase"])
    crossover = _printing("o", "X", "fic", "1", "2025-06-13", set_type="commander", promo_types=["universesbeyond"])
    promo = _printing("o", "X", "ccc", "1", "2025-01-01", promo=True)
    digital = _printing("o", "X", "ddd", "1", "2025-01-01", digital=True)
    oversized = _printing("o", "X", "eee", "1", "2025-01-01", set_type="memorabilia")
    preview = _printing("o", "X", "fut", "1", "2027-01-01", set_type="expansion", image_status="placeholder")
    ordered = sorted(
        [preview, oversized, digital, promo, crossover, borderless, secret_lair, regular_old, regular_new],
        key=printing_order,
    )
    assert [c["set"] for c in ordered] == ["aaa", "bbb", "sld", "fic", "bbb", "ccc", "ddd", "eee", "fut"]
    assert ordered[4]["collector_number"] == "300"
