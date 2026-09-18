"""Printings come from the card index (`card_data.printings`, `printing_images`),
never from Scryfall at runtime; the routes in `routes/cards.py` and
`routes/decks.py` read it. The decklist side — a chosen printing surviving a
paste and a save — lives here too."""

import json

from fullpod_server.card_data import CardIndex
from fullpod_server.decks import Deck, DeckCard, parse_decklist, to_dck


def test_parse_keeps_moxfield_printing():
    deck = parse_decklist(
        "1 Sol Ring (CMM) 391\n1 Command Tower (lcc) 275 *F*\n1 Plains\n\n1 Derevi, Empyrial Tactician (C13) 186"
    )
    by = {c.name: c for c in deck.mainboard}
    assert by["Sol Ring"].set_code == "CMM" and by["Sol Ring"].collector_number == "391"
    assert by["Command Tower"].set_code == "LCC" and by["Command Tower"].collector_number == "275"
    assert by["Plains"].set_code is None
    assert deck.commander_names == ["Derevi, Empyrial Tactician"]
    assert (deck.commanders[0].set_code, deck.commanders[0].collector_number) == ("C13", "186")


def test_deck_round_trip_and_dck_uses_chosen_printing():
    class Index:
        def get(self, name):
            return {"set_code": "PLST", "collector_number": "1"}

    deck = Deck(
        name="d",
        commanders=[DeckCard("Derevi, Empyrial Tactician", 1)],
        mainboard=[
            DeckCard("Sol Ring", 1, set_code="CMM", collector_number="391", image="img-n", image_small="img-s"),
            DeckCard("Plains", 2),
        ],
    )
    data = deck.to_dict()
    assert data["mainboard"][0] == {
        "name": "Sol Ring",
        "count": 1,
        "set_code": "CMM",
        "collector_number": "391",
        "image": "img-n",
        "image_small": "img-s",
    }
    assert data["mainboard"][1] == {"name": "Plains", "count": 2}
    back = Deck.from_dict(data)
    assert back.mainboard[0].image == "img-n" and back.mainboard[1].set_code is None
    dck = to_dck(back, Index())
    assert (
        "1 [CMM:391] Sol Ring" in dck
        and "2 [PLST:1] Plains" in dck
        and "SB: 1 [PLST:1] Derevi, Empyrial Tactician" in dck
    )


def test_a_commander_carries_its_chosen_printing_like_any_line():
    """A commander is a DeckCard (count 1): the picker's choice survives the
    record and reaches the .dck's SB: line. Records from before commanders
    carried a printing hold bare names and upgrade on read."""

    class Index:
        def get(self, name):
            return {"set_code": "PLST", "collector_number": "1"}

    deck = Deck(
        name="d",
        commanders=[DeckCard("Derevi, Empyrial Tactician", 1, set_code="C13", collector_number="186", image="i")],
        mainboard=[DeckCard("Plains", 1)],
    )
    data = deck.to_dict()
    assert data["commanders"] == [
        {"name": "Derevi, Empyrial Tactician", "count": 1, "set_code": "C13", "collector_number": "186", "image": "i"}
    ]
    assert data["card_count"] == 2
    back = Deck.from_dict(data)
    assert back.commanders[0].image == "i"
    assert "SB: 1 [C13:186] Derevi, Empyrial Tactician" in to_dck(back, Index())

    old = Deck.from_dict({"name": "old", "commanders": ["Derevi, Empyrial Tactician"], "mainboard": []})
    assert [c.to_dict() for c in old.commanders] == [{"name": "Derevi, Empyrial Tactician", "count": 1}]
    assert old.commander_names == ["Derevi, Empyrial Tactician"]


def _card(set_, num, released, img):
    return {
        "oracle_id": "o-sol",
        "name": "Sol Ring",
        "layout": "normal",
        "lang": "en",
        "games": ["paper"],
        "set": set_,
        "set_name": set_.upper(),
        "collector_number": num,
        "released_at": released,
        "cmc": 1,
        "type_line": "Artifact",
        "oracle_text": "{T}: Add {C}{C}.",
        "color_identity": [],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": f"{img}-n", "small": f"{img}-s"},
    }


def test_a_pasted_printing_gets_its_art_from_the_index(tmp_path):
    """`routes/decks._fill_printing_images`: "(SET) NUM" with no art yet →
    the index's image for that printing; a printing it doesn't carry keeps
    the card's default art (filled by `canonicalize` before)."""
    from fullpod_server.routes.decks import _fill_printing_images

    cards = [_card("cmm", "391", "2023-08-04", "x"), _card("lea", "233", "1993-08-05", "old")]
    bulk = tmp_path / "default-cards.jsonl"
    bulk.write_text("\n".join(json.dumps(c) for c in cards) + "\n")
    index = CardIndex(db_path=tmp_path / "c.sqlite3", bulk=bulk, flavor_names=tmp_path / "nope.json")
    index.build()
    deck = Deck(
        name="d",
        commanders=[],
        mainboard=[
            DeckCard("Sol Ring", 1, set_code="lea", collector_number="233"),
            DeckCard("Sol Ring", 1, set_code="CMM", collector_number="391", image="kept-n", image_small="kept-s"),
            DeckCard("Sol Ring", 1, set_code="JPN", collector_number="1"),
        ],
    )
    _fill_printing_images(deck, index)
    assert (deck.mainboard[0].image, deck.mainboard[0].image_small) == ("old-n", "old-s")
    assert deck.mainboard[1].image == "kept-n"  # already had art: untouched
    assert deck.mainboard[2].image is None  # unknown printing: nothing invented
