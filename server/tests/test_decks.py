"""Tests for deck parsing, validation, .dck export, and storage."""

import json

import pytest

from fullpod_server.card_data import CardIndex
from fullpod_server.decks import (
    Deck,
    DeckCard,
    DeckStore,
    can_command,
    canonicalize,
    commander_error,
    parse_decklist,
    to_dck,
    validate,
)
from fullpod_server.storage import SqliteStore

CARDS = [
    {
        "oracle_id": "o1",
        "name": "Sol Ring",
        "layout": "normal",
        "cmc": 1,
        "type_line": "Artifact",
        "color_identity": [],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": "x"},
    },
    {
        "oracle_id": "o2",
        "name": "Island",
        "layout": "normal",
        "cmc": 0,
        "type_line": "Basic Land — Island",
        "color_identity": [],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": "x"},
    },
    {
        "oracle_id": "o3",
        "name": "Derevi, Empyrial Tactician",
        "layout": "normal",
        "cmc": 4,
        "type_line": "Legendary Creature",
        "color_identity": ["G", "U", "W"],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": "x"},
    },
    {
        "oracle_id": "o5",
        "name": "Dauthi Voidwalker",
        "layout": "normal",
        "cmc": 2,
        "type_line": "Creature — Dauthi Rogue",
        "color_identity": ["B"],
        "legalities": {"commander": "legal"},
        "set": "mh2",
        "collector_number": "86",
        "image_uris": {"normal": "x"},
    },
    {
        "oracle_id": "o6",
        "name": "Lórien Revealed",
        "layout": "normal",
        "cmc": 5,
        "type_line": "Sorcery",
        "color_identity": ["U"],
        "legalities": {"commander": "legal"},
        "set": "ltr",
        "collector_number": "60",
        "image_uris": {"normal": "x"},
    },
    {
        "oracle_id": "o4",
        "name": "Lightning Bolt",
        "layout": "normal",
        "cmc": 1,
        "type_line": "Instant",
        "color_identity": ["R"],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": "x"},
    },
]


@pytest.fixture
def index(tmp_path):
    oracle = tmp_path / "oracle.jsonl"
    oracle.write_text("\n".join(json.dumps(c) for c in CARDS) + "\n")
    flavor = tmp_path / "flavor_names.json"
    flavor.write_text(
        json.dumps(
            {
                "version": 1,
                "aliases": {"Widow-Making Infiltrator": {"name": "Dauthi Voidwalker", "set": "MAR", "number": "63"}},
            }
        )
    )
    idx = CardIndex(db_path=tmp_path / "c.sqlite3", bulk=oracle, flavor_names=flavor)
    idx.build()
    return idx


def test_parse_plain_with_trailing_commander():
    deck = parse_decklist("2 Sol Ring\n10 Island\n\n1 Derevi, Empyrial Tactician", name="D")
    assert deck.card_count() == 13
    assert deck.commander_names == ["Derevi, Empyrial Tactician"]
    counts = {c.name: c.count for c in deck.mainboard}
    assert counts == {"Sol Ring": 2, "Island": 10}


def test_parse_arena_and_mtgo_formats():
    deck = parse_decklist("4x Lightning Bolt\n1 Sol Ring (CMM) 391\n2 Island")
    counts = {c.name: c.count for c in deck.mainboard}
    assert counts == {"Lightning Bolt": 4, "Sol Ring": 1, "Island": 2}


def test_parse_reads_a_collector_number_that_carries_a_mark():
    """A special or foil-only printing's number is not a word ("184★", "12†",
    "5φ"). A number the pattern can't match takes the whole printing with it and
    the line reads as a card named "Ajani, the Greathearted (WAR) 184★" — which no
    card index knows, so a real deck lost a card on sync (2026-09-28)."""
    text = "1 Ajani, the Greathearted (WAR) 184★\n1 Cruel Reality (MAR) 12†\n1 Lim-Dûl's Vault (ICE) 63a"
    printings = [(c.name, c.set_code, c.collector_number) for c in parse_decklist(text).mainboard]
    assert printings == [
        ("Ajani, the Greathearted", "WAR", "184★"),
        ("Cruel Reality", "MAR", "12†"),
        ("Lim-Dûl's Vault", "ICE", "63a"),
    ]


def test_parse_reads_considering_and_ignores_proxies():
    """`# Considering` (Moxfield's maybeboard) is the considering board, outside
    the 100; `# Proxies` and `Sideboard` are still nothing."""
    text = (
        "1 Sol Ring\n\n1 Derevi, Empyrial Tactician\n\n# Considering\n1 Lightning Bolt\n"
        "# Proxies\n1 Island\n\nSideboard\n1 Wonder\n\nMaybeboard\n2 Arcane Signet (CMM) 385"
    )
    deck = parse_decklist(text)
    assert {c.name for c in deck.mainboard} == {"Sol Ring"}
    assert deck.commander_names == ["Derevi, Empyrial Tactician"]
    assert [(c.name, c.count, c.set_code) for c in deck.considering] == [
        ("Lightning Bolt", 1, None),
        ("Arcane Signet", 2, "CMM"),
    ]
    assert deck.card_count() == 2  # considering is not part of the deck


def test_parse_tags_and_the_record_round_trip():
    """Trailing `#tag`s are the line's tags, after a printing and a foil mark
    too; a commander keeps its tags; the record carries tags and the
    considering board and reads back the same, with no `tags` key on a line
    that has none."""
    text = (
        "1 Sol Ring (CMM) 391 *F* #ramp #cut?\n1 Island #land #Land #ramp\n1 Wonder\n\n"
        "1 Derevi, Empyrial Tactician #cmd\n\nConsidering\n1 Lightning Bolt #burn"
    )
    deck = parse_decklist(text, name="T")
    by_name = {c.name: c for c in deck.mainboard}
    assert (by_name["Sol Ring"].set_code, by_name["Sol Ring"].collector_number) == ("CMM", "391")
    assert by_name["Sol Ring"].tags == ["ramp", "cut?"]
    assert by_name["Island"].tags == ["land", "Land", "ramp"]  # as typed, repeats dropped
    assert by_name["Wonder"].tags == []
    assert deck.commanders[0].tags == ["cmd"]
    assert deck.considering[0].tags == ["burn"]
    data = deck.to_dict()
    assert data["mainboard"][0]["tags"] == ["ramp", "cut?"] and "tags" not in data["mainboard"][2]
    assert data["considering"] == [{"name": "Lightning Bolt", "count": 1, "tags": ["burn"]}]
    again = Deck.from_dict(data)
    assert again.to_dict() == data
    # A stored deck from before the board and the tags existed reads as empty ones.
    old = Deck.from_dict({"name": "old", "mainboard": [{"name": "Sol Ring", "count": 1}], "commanders": ["Wonder"]})
    assert old.considering == [] and old.mainboard[0].tags == [] and old.commanders[0].tags == []
    # Tags from a body are cleaned the same way the text is.
    assert DeckCard.from_dict({"name": "Sol Ring", "count": 1, "tags": [" #ramp ", "", "ramp", 7]}).tags == [
        "ramp",
        "7",
    ]
    assert DeckCard.from_dict({"name": "Sol Ring", "count": 1, "tags": "ramp"}).tags == []


def test_parse_marks_a_trailing_legend_as_the_commander_moxfield_style(index):
    """Moxfield's rule for a list with no blank line before the commander: the
    final entry, when it could be a commander, is the commander — out of the
    mainboard with its printing and tags, so the deck stays 100 (owner
    decision, 2026-10-14). The rule needs the card index; the plain parser
    reads the same text as a commanderless list."""
    text = "1 Sol Ring\n10 Island\n1 Derevi, Empyrial Tactician (C13) 186 #cmd"
    deck = parse_decklist(text, index=index)
    assert deck.commander_names == ["Derevi, Empyrial Tactician"]
    assert (deck.commanders[0].set_code, deck.commanders[0].collector_number, deck.commanders[0].tags) == (
        "C13",
        "186",
        ["cmd"],
    )
    assert {c.name: c.count for c in deck.mainboard} == {"Sol Ring": 1, "Island": 10}
    assert deck.card_count() == 12
    assert parse_decklist(text).commander_names == []


@pytest.mark.parametrize(
    "text",
    [
        "1 Derevi, Empyrial Tactician\n1 Sol Ring\n10 Island",  # a legend that isn't last
        "1 Sol Ring\n2 Derevi, Empyrial Tactician",  # not one copy
        "1 Derevi, Empyrial Tactician\n1 Sol Ring\n1 Not A Card",  # the last entry is unknown
    ],
)
def test_parse_leaves_a_list_whose_last_entry_is_no_commander(index, text):
    deck = parse_decklist(text, index=index)
    assert deck.commander_names == []
    assert deck.card_count() == sum(int(ln.split()[0]) for ln in text.splitlines())


def test_parse_keeps_a_marked_commander_over_the_trailing_rule(index):
    """A blank line, `SB:` or a `Commander` header already said which card
    commands; the final entry then stays a mainboard card whatever it is."""
    deck = parse_decklist("1 Sol Ring\nSB: 1 Dauthi Voidwalker\n1 Derevi, Empyrial Tactician", index=index)
    assert deck.commander_names == ["Dauthi Voidwalker"]
    assert {c.name for c in deck.mainboard} == {"Sol Ring", "Derevi, Empyrial Tactician"}


def test_can_command_reads_the_type_line_or_the_text():
    assert can_command({"type_line": "Legendary Creature — Bird Wizard", "oracle_text": "Flying"})
    assert can_command(
        {
            "type_line": "Legendary Planeswalker — Teferi",
            "oracle_text": "Teferi, Temporal Archmage can be your commander.",
        }
    )
    assert can_command({"type_line": "Legendary Creature — Human // Legendary Creature — Werewolf", "oracle_text": ""})
    assert not can_command({"type_line": "Creature — Dauthi Rogue", "oracle_text": ""})
    assert not can_command({"type_line": "Legendary Artifact", "oracle_text": ""})
    assert not can_command({"type_line": "Basic Land — Island"})


def test_parse_sb_marked_commander_and_bracket_set():
    deck = parse_decklist("1 [C13:67] Wonder\n1 Sol Ring\nSB: 1 [C13:186] Derevi, Empyrial Tactician")
    assert deck.commander_names == ["Derevi, Empyrial Tactician"]
    assert (deck.commanders[0].set_code, deck.commanders[0].collector_number, deck.commanders[0].count) == (
        "C13",
        "186",
        1,
    )
    assert {c.name for c in deck.mainboard} == {"Wonder", "Sol Ring"}


def test_validate_flags_unresolved_and_off_identity(index):
    deck = Deck(
        name="D",
        commanders=[DeckCard("Derevi, Empyrial Tactician", 1)],
        mainboard=[DeckCard("Sol Ring", 1), DeckCard("Lightning Bolt", 1), DeckCard("Not A Card", 1)],
    )
    result = validate(deck, index)
    assert result["unresolved"] == ["Not A Card"]
    # Lightning Bolt (R) is outside Derevi's GUW identity
    assert "Lightning Bolt" in result["off_identity"]
    assert set(result["color_identity"]) == {"G", "U", "W"}
    assert not result["ok"]


def test_validate_ok_for_mono_identity(index):
    deck = Deck(
        name="D",
        commanders=[DeckCard("Derevi, Empyrial Tactician", 1)],
        mainboard=[DeckCard("Sol Ring", 1), DeckCard("Island", 1)],
    )
    result = validate(deck, index)
    assert result["ok"]
    assert result["off_identity"] == []


def test_considering_is_outside_the_deck(index):
    """Validation, the count and the .dck never see the considering board."""
    deck = parse_decklist("1 Sol Ring\n\n1 Derevi, Empyrial Tactician\n\nConsidering\n1 Lightning Bolt\n1 Nope")
    v = validate(deck, index)
    assert v["card_count"] == 2 and "Nope" not in v["unresolved"] and "Lightning Bolt" not in v["off_identity"]
    assert "Lightning Bolt" not in to_dck(deck, index) and "Nope" not in to_dck(deck, index)


def test_to_dck_format(index):
    deck = Deck(
        name="My Deck", commanders=[DeckCard("Derevi, Empyrial Tactician", 1)], mainboard=[DeckCard("Sol Ring", 2)]
    )
    dck = to_dck(deck, index)
    assert dck.startswith("NAME:My Deck\n")
    # XMage requires the [SET:NUM] bracket form; synthetic cards have no printing
    # so the fallback PLST:1 is used.
    assert "2 [PLST:1] Sol Ring" in dck
    assert "SB: 1 [PLST:1] Derevi, Empyrial Tactician" in dck


def test_to_dck_uses_the_engine_name_for_a_flavor_name(index):
    """A deck saved before canonicalization still holds the flavor name; the
    .dck must carry the name XMage knows or the engine refuses the whole deck."""
    deck = Deck(name="D", mainboard=[DeckCard("Widow-Making Infiltrator", 1)])
    assert "1 [MAR:63] Dauthi Voidwalker" in to_dck(deck, index)


def test_to_dck_keeps_a_chosen_printing_with_the_engine_name(index):
    deck = Deck(name="D", mainboard=[DeckCard("Widow-Making Infiltrator", 1, set_code="MH2", collector_number="86")])
    assert "1 [MH2:86] Dauthi Voidwalker" in to_dck(deck, index)


def test_to_dck_writes_the_engine_spelling_of_an_accented_name(index):
    """The importer drops a printing whose name isn't its own and then looks the
    card up by the name given — so `Lórien Revealed` fails to load twice."""
    deck = Deck(name="D", mainboard=[DeckCard("Lórien Revealed", 1)])
    assert "1 [LTR:60] Lorien Revealed" in to_dck(deck, index)


def test_an_accented_name_is_implemented_when_the_engine_lists_it_folded(index, monkeypatch):
    import fullpod_server.xmage_cards as xc

    monkeypatch.setattr(xc, "implemented_cards", lambda: frozenset({"Lorien Revealed"}))
    deck = Deck(name="D", mainboard=[DeckCard("Lórien Revealed", 1), DeckCard("Lorien Revealed", 1)])
    result = validate(deck, index)
    assert result["unresolved"] == []
    assert result["unsupported"] == []


def test_flavor_name_validates_as_the_real_card(index, monkeypatch):
    """The engine's card list has real names only, so validating the flavor name
    against it verbatim would report the card as missing from the engine."""
    import fullpod_server.xmage_cards as xc

    monkeypatch.setattr(xc, "implemented_cards", lambda: frozenset({"Dauthi Voidwalker", "Sol Ring"}))
    deck = Deck(name="D", mainboard=[DeckCard("Widow-Making Infiltrator", 1), DeckCard("Sol Ring", 1)])
    result = validate(deck, index)
    assert result["unresolved"] == []
    assert result["unsupported"] == []


def test_canonicalize_rewrites_flavor_names_and_adopts_their_printing(index):
    deck = Deck(
        name="D",
        commanders=[DeckCard("Widow-Making Infiltrator", 1)],
        mainboard=[DeckCard("Widow-Making Infiltrator", 1), DeckCard("Sol Ring", 1)],
    )
    canonicalize(deck, index)
    assert deck.commander_names == ["Dauthi Voidwalker"]
    assert (deck.commanders[0].set_code, deck.commanders[0].collector_number) == ("MAR", "63")
    assert deck.mainboard[0].name == "Dauthi Voidwalker"
    assert (deck.mainboard[0].set_code, deck.mainboard[0].collector_number) == ("MAR", "63")
    assert deck.mainboard[1].name == "Sol Ring" and deck.mainboard[1].set_code is None


def test_canonicalize_keeps_a_chosen_printing(index):
    deck = Deck(name="D", mainboard=[DeckCard("Widow-Making Infiltrator", 1, set_code="MH2", collector_number="86")])
    canonicalize(deck, index)
    assert deck.mainboard[0].name == "Dauthi Voidwalker"
    assert (deck.mainboard[0].set_code, deck.mainboard[0].collector_number) == ("MH2", "86")


def test_canonicalize_leaves_unknown_names_for_validate_to_report(index):
    deck = Deck(name="D", mainboard=[DeckCard("Not A Card", 1)])
    canonicalize(deck, index)
    assert deck.mainboard[0].name == "Not A Card"
    assert validate(deck, index)["unresolved"] == ["Not A Card"]


def test_validate_warns_about_unknown_names(index):
    deck = Deck(name="D", commanders=[DeckCard("Derevi, Empyrial Tactician", 1)], mainboard=[DeckCard("Not A Card", 1)])
    assert any("Not A Card" in w for w in validate(deck, index)["warnings"])


def test_store_round_trip_and_list_delete(tmp_path):
    store = DeckStore(SqliteStore(tmp_path / "db.sqlite3"))
    deck = store.save(Deck(name="Test", mainboard=[DeckCard("Sol Ring", 1)]))
    assert store.get(deck.deck_id).name == "Test"
    listing = store.list()
    assert listing[0]["name"] == "Test" and listing[0]["card_count"] == 1
    assert store.delete(deck.deck_id)
    assert store.get(deck.deck_id) is None


def test_deck_token_art_round_trips_and_clears(tmp_path):
    store = DeckStore(SqliteStore(tmp_path / "db.sqlite3"))
    deck = store.save(Deck(name="Test", mainboard=[DeckCard("Sol Ring", 1)]))
    assert deck.token_art == {}
    choice = {"set": "MH3", "collector_number": "17", "image": "i-n", "image_small": "i-s"}
    updated = store.set_token_art(deck.deck_id, "elemental token|1/1", choice)
    assert updated.token_art == {"elemental token|1/1": choice}
    assert store.get(deck.deck_id).token_art == {"elemental token|1/1": choice}  # persisted
    cleared = store.set_token_art(deck.deck_id, "elemental token|1/1", None)
    assert cleared.token_art == {}
    assert store.set_token_art("nope", "x", choice) is None


def test_import_user_mtg_decks(tmp_path, monkeypatch):
    src = tmp_path / "mtg-decks"
    src.mkdir()
    (src / "krenko.txt").write_text("1 Sol Ring\n1 Lightning Bolt\n\n1 Krenko, Mob Boss")
    monkeypatch.setattr("fullpod_server.decks.USER_DECK_IMPORT_DIR", src)
    store = DeckStore(SqliteStore(tmp_path / "db.sqlite3"))
    assert store.import_user_mtg_decks() == 1
    assert store.import_user_mtg_decks() == 0  # idempotent
    names = [d["name"] for d in store.list()]
    assert "Krenko" in names


def test_legacy_files_import_once(tmp_path):
    legacy = tmp_path / "decks"
    legacy.mkdir()
    (legacy / "abc.json").write_text(
        json.dumps(
            {
                "deck_id": "abc",
                "name": "Old",
                "mainboard": [{"name": "Sol Ring", "count": 1}],
                "commanders": [],
                "card_count": 1,
            }
        )
    )
    store = DeckStore(SqliteStore(tmp_path / "db.sqlite3"))
    assert store.import_legacy_files(legacy) == 1
    assert store.get("abc").name == "Old"
    assert store.import_legacy_files(legacy) == 0  # collection populated → no re-import


def test_validate_flags_banned_and_non_singleton(index):
    from fullpod_server.decks import DeckCard, validate

    deck = Deck(name="T", mainboard=[DeckCard("Sol Ring", 2), DeckCard("Lightning Bolt", 1)], commanders=[])
    v = validate(deck, index)
    assert v["duplicates"] == ["Sol Ring"] and any("singleton" in w for w in v["warnings"])
    assert v["banned"] == []


def test_a_deck_with_no_commander_is_flagged(index):
    """Every game is Commander, so a seat's deck needs a commander; validate
    warns and the game/table paths refuse it (report f99f3bc05f / d85d02cf79)."""
    bare = Deck(name="D", mainboard=[DeckCard("Sol Ring", 1)], commanders=[])
    assert any("no commander" in w.lower() for w in validate(bare, index)["warnings"])
    assert commander_error(bare)
    has = Deck(name="D", commanders=[DeckCard("Derevi, Empyrial Tactician", 1)], mainboard=[DeckCard("Island", 1)])
    assert not any("no commander" in w.lower() for w in validate(has, index)["warnings"])
    assert commander_error(has) is None


def test_a_deck_carries_its_gameplan_and_an_old_record_reads_as_none(tmp_path):
    """`Deck.gameplan` / `gameplan_hash` (docs/decks.md "Gameplan") round-trip
    through the store; a record from before the field is a deck with no plan."""
    store = DeckStore(SqliteStore(tmp_path / "db.sqlite3"))
    deck = store.save(
        Deck(name="Planned", mainboard=[DeckCard("Sol Ring", 1)], gameplan="## Don'ts\nNone.", gameplan_hash="abc")
    )
    back = store.get(deck.deck_id)
    assert back.gameplan == "## Don'ts\nNone." and back.gameplan_hash == "abc"
    old = Deck.from_dict({"name": "Old", "mainboard": [{"name": "Sol Ring", "count": 1}]})
    assert old.gameplan == "" and old.gameplan_hash == ""
