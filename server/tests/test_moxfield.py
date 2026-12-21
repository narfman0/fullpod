"""The Moxfield link (`docs/decks.md` "The Moxfield link"): reading a link out
of what someone pasted, the route that stores it, and what a deck URL pasted
where a decklist belongs does instead of being fetched.

There is nothing to mock here, because nothing reaches Moxfield: the sync was
removed on 2026-09-29 (owner decision — no scrape, no fetch, no web request),
so a link is a string the deck carries and the decklist arrives as a list.
"""

import importlib
import json

import pytest
from helpers import make_app, sign_in
from starlette.testclient import TestClient

from fullpod_server import moxfield

CARDS = [
    {
        "oracle_id": "o1",
        "name": "Sol Ring",
        "layout": "normal",
        "cmc": 1,
        "type_line": "Artifact",
        "color_identity": [],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": "img/sol"},
    },
    {
        "oracle_id": "o2",
        "name": "Island",
        "layout": "normal",
        "cmc": 0,
        "type_line": "Basic Land — Island",
        "color_identity": ["U"],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": "img/island"},
    },
    {
        "oracle_id": "o3",
        "name": "Satoru Umezawa",
        "layout": "normal",
        "cmc": 3,
        "type_line": "Legendary Creature — Human Ninja",
        "color_identity": ["B", "U"],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": "img/satoru"},
    },
]


# ---- reading a link ----


@pytest.mark.parametrize(
    "text",
    [
        "https://www.moxfield.com/decks/y-k2M1abFEmeATCYD04W1A",
        "https://moxfield.com/decks/y-k2M1abFEmeATCYD04W1A/primer",
        "moxfield.com/decks/y-k2M1abFEmeATCYD04W1A",
        "  https://www.moxfield.com/decks/y-k2M1abFEmeATCYD04W1A  ",
        "y-k2M1abFEmeATCYD04W1A",
    ],
)
def test_public_id_reads_a_link_or_a_bare_id(text):
    assert moxfield.public_id(text) == "y-k2M1abFEmeATCYD04W1A"


@pytest.mark.parametrize(
    "text", ["", "1 Sol Ring\n1 Island", "Sol Ring", "https://archidekt.com/decks/123", "1 Sol Ring"]
)
def test_public_id_says_no_to_anything_else(text):
    """This is how the paste box tells a link from a decklist — a list must
    never be mistaken for one, in either direction."""
    assert moxfield.public_id(text) is None


def test_deck_url_sends_you_back_to_the_deck():
    assert moxfield.deck_url("y-k2M1abFEmeATCYD04W1A") == "https://moxfield.com/decks/y-k2M1abFEmeATCYD04W1A"


# ---- the routes ----


@pytest.fixture
def client(tmp_path, monkeypatch):
    oracle = tmp_path / "oracle.jsonl"
    oracle.write_text("\n".join(json.dumps(c) for c in CARDS) + "\n")
    monkeypatch.setenv("FULLPOD_CARDS_BULK", str(oracle))
    monkeypatch.setenv("FULLPOD_CARD_DB", str(tmp_path / "cards.sqlite3"))
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'home' / 'fullpod.sqlite3'}")
    monkeypatch.setenv("FULLPOD_IMPORT_DECKS", str(tmp_path / "none"))
    import fullpod_server.app as appmod
    import fullpod_server.card_data as cd
    import fullpod_server.decks as dk

    importlib.reload(cd)
    importlib.reload(dk)
    importlib.reload(appmod)
    with TestClient(make_app()) as c:
        sign_in(c)
        yield c


def test_pasting_a_moxfield_link_is_refused_with_what_to_do_instead(client):
    """The one thing the box must not do is fetch it. It must also not parse it
    as a one-card list, which is what a link looks like to `parse_decklist` —
    so the route refuses and the message carries the whole answer."""
    r = client.post("/api/decks", json={"paste": "https://www.moxfield.com/decks/y-k2M1abFEmeATCYD04W1A"})
    assert r.status_code == 400
    detail = r.json()["detail"]
    assert "not a decklist" in detail and "Export" in detail
    assert client.get("/api/decks").json()["decks"] == []  # nothing half-saved


def test_a_bare_public_id_pasted_alone_is_refused_too(client):
    """`public_id` accepts a bare id, so someone who copied just the id out of
    the URL gets the same sentence rather than a deck named after it."""
    assert client.post("/api/decks", json={"paste": "y-k2M1abFEmeATCYD04W1A"}).status_code == 400


def test_a_decklist_that_merely_mentions_moxfield_still_imports(client):
    """The guard is `public_id`, which says no to anything with a newline — a
    real list is never mistaken for a link."""
    body = client.post("/api/decks", json={"paste": "30 Island\n1 Sol Ring\n\n1 Satoru Umezawa"}).json()
    assert body["card_count"] == 32 and body["name"] == "Satoru Umezawa"


def test_link_an_existing_deck_then_unlink_it(client):
    deck_id = client.post("/api/decks", json={"paste": "1 Sol Ring", "name": "Mine"}).json()["deck_id"]
    r = client.post(f"/api/decks/{deck_id}/moxfield", json={"url": "https://moxfield.com/decks/abcdefgh12345678"})
    assert r.json()["source"] == {"moxfield": "abcdefgh12345678"}
    # the lobby row carries it too, which is what makes the link visible
    row = next(d for d in client.get("/api/decks").json()["decks"] if d["deck_id"] == deck_id)
    assert row["source"] == {"moxfield": "abcdefgh12345678"}
    assert client.post(f"/api/decks/{deck_id}/moxfield", json={"url": ""}).json()["source"] == {}
    assert client.post(f"/api/decks/{deck_id}/moxfield", json={"url": "not a link"}).status_code == 400


def test_linking_fetches_nothing(client, monkeypatch):
    """The whole point of the 2026-09-29 decision: storing a link makes no
    outbound request. Any HTTP client built while the route runs is a
    regression."""
    import httpx

    def no(*a, **kw):
        raise AssertionError("the link route made an HTTP client")

    monkeypatch.setattr(httpx, "AsyncClient", no)
    monkeypatch.setattr(httpx, "Client", no)
    deck_id = client.post("/api/decks", json={"paste": "1 Sol Ring", "name": "Mine"}).json()["deck_id"]
    r = client.post(f"/api/decks/{deck_id}/moxfield", json={"url": "https://moxfield.com/decks/abcdefgh12345678"})
    assert r.json()["source"] == {"moxfield": "abcdefgh12345678"}


def test_considering_and_tags_through_the_routes(client):
    """A pasted list's `Considering` section is the considering board (it is
    what Moxfield's export writes its maybeboard as); the builder's save keeps
    considering lines and tags; the parse route hands both back, unknown names
    on the considering board included."""
    deck = client.post(
        "/api/decks",
        json={"paste": "30 Island (NEO) 300\n\n1 Satoru Umezawa\n\nConsidering\n1 Sol Ring (CMM) 391"},
    ).json()
    assert deck["card_count"] == 31 and deck["validation"]["card_count"] == 31
    assert [(c["name"], c["set_code"]) for c in deck["considering"]] == [("Sol Ring", "CMM")]
    assert deck["mainboard"][0]["set_code"] == "NEO"  # the chosen printing survives the import

    saved = client.post(
        "/api/decks",
        json={
            "deck_id": deck["deck_id"],
            "name": deck["name"],
            "commanders": deck["commanders"],
            "mainboard": [{"name": "Island", "count": 30, "tags": ["#land", "land", " "]}],
            "considering": [{"name": "Sol Ring", "count": 1, "tags": ["ramp"]}, {"name": "Nope", "count": 1}],
        },
    ).json()
    assert saved["mainboard"][0]["tags"] == ["land"] and saved["card_count"] == 31
    assert [c["name"] for c in saved["considering"]] == ["Sol Ring", "Nope"] and saved["considering"][0]["tags"] == [
        "ramp"
    ]
    assert saved["validation"]["unresolved"] == []  # a typo on the considering board doesn't fail the deck
    stored = client.get(f"/api/decks/{deck['deck_id']}").json()
    assert stored["considering"] == saved["considering"] and stored["mainboard"][0]["tags"] == ["land"]

    parsed = client.post(
        "/api/decks/parse",
        json={"text": "30 Island (NEO) 300 #land\n\n1 Satoru Umezawa\n\nConsidering\n1 Sol Ring #ramp\n1 Nope"},
    ).json()
    assert parsed["mainboard"][0]["tags"] == ["land"] and "tags" not in parsed["commanders"][0]
    assert [c["name"] for c in parsed["considering"]] == ["Sol Ring", "Nope"] and parsed["considering"][0]["tags"] == [
        "ramp"
    ]
    assert parsed["unknown"] == ["Nope"]


def test_editing_a_linked_deck_in_the_builder_keeps_the_link(client):
    """A structured save carries neither the link nor the token art, so the
    save must keep both: editing a linked deck in the builder must not quietly
    drop the way back to where the list is maintained."""
    deck = client.post("/api/decks", json={"paste": "30 Island (NEO) 300\n1 Sol Ring\n\n1 Satoru Umezawa"}).json()
    client.post(f"/api/decks/{deck['deck_id']}/moxfield", json={"url": "https://moxfield.com/decks/abcdefgh12345678"})
    # Stored straight into the deck: the route only takes a print its token
    # index offers (#122), and this test is about the save keeping the map.
    client.app.state.services.decks.set_token_art(
        deck["deck_id"],
        "1/1 c Spirit",
        {"set": "NEO", "collector_number": "1", "image": "img/spirit", "image_small": ""},
    )

    body = client.post(
        "/api/decks",
        json={
            "deck_id": deck["deck_id"],
            "name": deck["name"],
            "commanders": deck["commanders"],
            "mainboard": [c for c in deck["mainboard"] if c["name"] != "Sol Ring"],
        },
    ).json()
    assert body["source"] == {"moxfield": "abcdefgh12345678"}
    assert "1/1 c Spirit" in body["token_art"]
    stored = client.get(f"/api/decks/{deck['deck_id']}").json()
    assert stored["source"] == {"moxfield": "abcdefgh12345678"} and stored["card_count"] == 31
    # and unlinking still wins over what was stored
    client.post(f"/api/decks/{deck['deck_id']}/moxfield", json={"url": ""})
    resaved = client.post(
        "/api/decks",
        json={"deck_id": deck["deck_id"], "name": deck["name"], "commanders": [], "mainboard": deck["mainboard"]},
    ).json()
    assert resaved["source"] == {}
