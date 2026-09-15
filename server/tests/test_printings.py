from fullpod_server.decks import Deck, DeckCard, parse_decklist, to_dck
from fullpod_server.printings import PrintingsCache, fetch_printings
from fullpod_server.storage import SqliteStore


def _page(cards, has_more=False, next_page=None):
    return {"data": cards, "has_more": has_more, "next_page": next_page}


def _card(set_, num, released, img="i"):
    return {
        "set": set_,
        "collector_number": num,
        "set_name": set_.upper(),
        "released_at": released,
        "image_uris": {"normal": f"{img}-n", "small": f"{img}-s"},
        "finishes": ["nonfoil"],
        "artist": "A",
    }


def test_fetch_follows_pagination_and_compacts():
    calls = []

    def fetch(url):
        calls.append(url)
        if "page=2" in url:
            return _page([_card("lea", "233", "1993-08-05")])
        return _page(
            [_card("cmm", "391", "2023-08-04", "x")], has_more=True, next_page="https://api.scryfall.com/x?page=2"
        )

    rows = fetch_printings("abc-123", fetch)
    assert [r["set"] for r in rows] == ["CMM", "LEA"]
    assert rows[0]["image"] == "x-n" and rows[0]["image_small"] == "x-s" and rows[0]["collector_number"] == "391"
    assert "oracleid%3Aabc-123" in calls[0] and "unique=prints" in calls[0] and len(calls) == 2


def test_cache_hits_disk_and_rejects_bad_ids(tmp_path):
    n = {"calls": 0}

    def fetch(url):
        n["calls"] += 1
        return _page([_card("cmm", "391", "2023-08-04")])

    db = SqliteStore(tmp_path / "db.sqlite3")
    cache = PrintingsCache(db, fetch)
    assert cache.get("o-1")[0]["set"] == "CMM"
    assert cache.get("o-1")[0]["set"] == "CMM" and n["calls"] == 1
    assert db.get("printings", "o-1")["rows"][0]["set"] == "CMM"
    import pytest

    with pytest.raises(AssertionError):
        cache.get("../etc")


def test_parse_keeps_moxfield_printing():
    deck = parse_decklist(
        "1 Sol Ring (CMM) 391\n1 Command Tower (lcc) 275 *F*\n1 Plains\n\n1 Derevi, Empyrial Tactician (C13) 186"
    )
    by = {c.name: c for c in deck.mainboard}
    assert by["Sol Ring"].set_code == "CMM" and by["Sol Ring"].collector_number == "391"
    assert by["Command Tower"].set_code == "LCC" and by["Command Tower"].collector_number == "275"
    assert by["Plains"].set_code is None
    assert deck.commanders == ["Derevi, Empyrial Tactician"]


def test_deck_round_trip_and_dck_uses_chosen_printing():
    class Index:
        def get(self, name):
            return {"set_code": "PLST", "collector_number": "1"}

    deck = Deck(
        name="d",
        commanders=["Derevi, Empyrial Tactician"],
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


def test_resolve_images_batches_and_maps():
    calls = []

    def fetch(url, body=None):
        calls.append(len(body["identifiers"]))
        return _page([{"set": "cmm", "collector_number": "391", "image_uris": {"normal": "n", "small": "s"}}])

    from fullpod_server.printings import resolve_printing_images

    wanted = [("CMM", "391"), ("cmm", "391"), ("SOC", "188")] + [("X", str(i)) for i in range(80)]
    out = resolve_printing_images(wanted, fetch)
    assert out[("CMM", "391")] == ("n", "s") and ("SOC", "188") not in out
    assert sorted(calls) == [7, 75]  # 82 unique identifiers in two chunks
