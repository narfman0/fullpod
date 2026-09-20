"""Moxfield sync (`docs/decks.md` "Moxfield sync"): reading a link, rendering
their deck as a paste, what changed, and the routes that link and sync — with
the one upstream request mocked, always."""

import importlib
import json

import httpx
import pytest
from helpers import make_app, sign_in
from starlette.testclient import TestClient

from fullpod_server import moxfield
from fullpod_server.decks import Deck, DeckCard, parse_decklist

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


# The fields `moxfield.py` reads, in the shape api2.moxfield.com/v3 answers with
# (confirmed against a public deck, 2026-09-19): boards keyed by name, each
# card entry `{quantity, card: {name, set, cn}}`.
def moxfield_json(mainboard, commanders=(("Satoru Umezawa", 1, "neo", "234"),), maybeboard=(), **extra):
    def board(entries):
        return {
            "count": sum(qty for _, qty, _, _ in entries),
            "cards": {
                f"c{i}": {"quantity": qty, "card": {"name": n, "set": s, "cn": cn}}
                for i, (n, qty, s, cn) in enumerate(entries)
            },
        }

    return {
        "name": "Satoru, kami of ninjutserooni",
        "publicId": "y-k2M1abFEmeATCYD04W1A",
        "visibility": "public",
        "boards": {
            "mainboard": board(mainboard),
            "commanders": board(list(commanders)),
            "maybeboard": board(list(maybeboard)),
        },
        **extra,
    }


@pytest.fixture(autouse=True)
def _fresh_rate_limit():
    moxfield._hits.clear()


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
    never be mistaken for one."""
    assert moxfield.public_id(text) is None


# ---- their deck as our paste ----


def test_deck_paste_is_the_layout_parse_decklist_reads():
    name, paste = moxfield.deck_paste(moxfield_json([("Island", 30, "neo", "300"), ("Sol Ring", 1, "cmm", "391")]))
    assert name == "Satoru, kami of ninjutserooni"
    # mainboard by name, blank line, commanders — printings kept
    assert paste == "30 Island (NEO) 300\n1 Sol Ring (CMM) 391\n\n1 Satoru Umezawa (NEO) 234\n"
    deck = parse_decklist(paste)
    assert [(c.name, c.count, c.set_code, c.collector_number) for c in deck.mainboard] == [
        ("Island", 30, "NEO", "300"),
        ("Sol Ring", 1, "CMM", "391"),
    ]
    assert [(c.name, c.set_code) for c in deck.commanders] == [("Satoru Umezawa", "NEO")]


def test_deck_paste_without_a_printing_or_a_commander():
    data = moxfield_json([("Sol Ring", 1, None, None)], commanders=())
    assert moxfield.deck_paste(data)[1] == "1 Sol Ring\n"


def test_deck_paste_writes_the_maybeboard_as_considering():
    """Their maybeboard is the considering board here — outside the 100, and
    read by `parse_decklist` as such, with or without a commander block."""
    data = moxfield_json([("Island", 30, "neo", "300")], maybeboard=[("Sol Ring", 1, "cmm", "391")])
    paste = moxfield.deck_paste(data)[1]
    assert paste == "30 Island (NEO) 300\n\n1 Satoru Umezawa (NEO) 234\n\nConsidering\n1 Sol Ring (CMM) 391\n"
    deck = parse_decklist(paste)
    assert [c.name for c in deck.mainboard] == ["Island"] and deck.commander_names == ["Satoru Umezawa"]
    assert [(c.name, c.set_code) for c in deck.considering] == [("Sol Ring", "CMM")]
    assert deck.card_count() == 31
    no_cmd = moxfield.deck_paste(
        moxfield_json([("Island", 30, None, None)], commanders=(), maybeboard=[("Sol Ring", 1, None, None)])
    )[1]
    assert no_cmd == "30 Island\n\nConsidering\n1 Sol Ring\n"
    deck = parse_decklist(no_cmd)
    assert deck.commanders == [] and [c.name for c in deck.considering] == ["Sol Ring"]


# ---- the one upstream request ----


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_fetch_deck_asks_for_the_public_deck():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["ua"] = request.headers["user-agent"]
        return httpx.Response(200, json=moxfield_json([("Sol Ring", 1, "cmm", "391")]))

    data = await moxfield.fetch_deck("abc123", client=_client(handler))
    assert seen["url"] == "https://api2.moxfield.com/v3/decks/all/abc123"
    assert seen["ua"] == moxfield.USER_AGENT
    assert data["publicId"] == "y-k2M1abFEmeATCYD04W1A"


@pytest.mark.parametrize(
    ("status", "expect_status", "expect_text"),
    [(403, 502, "turned the request away"), (404, 404, "No such deck"), (500, 502, "answered 500")],
)
async def test_fetch_deck_degrades_with_a_line_to_show(status, expect_status, expect_text):
    """Moxfield's API isn't public and a Cloudflare 403 has happened before:
    every failure is a message, never a half-read deck."""
    with pytest.raises(moxfield.MoxfieldError) as exc:
        await moxfield.fetch_deck("abc", client=_client(lambda req: httpx.Response(status, text="nope")))
    assert exc.value.status == expect_status and expect_text in str(exc.value)


async def test_fetch_deck_refuses_a_deck_that_is_not_public():
    data = moxfield_json([("Sol Ring", 1, "cmm", "391")])
    data["visibility"] = "private"
    with pytest.raises(moxfield.MoxfieldError, match="isn't public"):
        await moxfield.fetch_deck("abc", client=_client(lambda req: httpx.Response(200, json=data)))


async def test_fetch_deck_survives_a_network_error():
    def handler(request):
        raise httpx.ConnectError("no route")

    with pytest.raises(moxfield.MoxfieldError, match="Couldn't reach Moxfield"):
        await moxfield.fetch_deck("abc", client=_client(handler))


def test_rate_limit_is_per_account():
    for _ in range(3):
        moxfield.check_rate("u1", limit=3, window=60)
    with pytest.raises(moxfield.MoxfieldError) as exc:
        moxfield.check_rate("u1", limit=3, window=60)
    assert exc.value.status == 429
    moxfield.check_rate("u2", limit=3, window=60)  # someone else's syncs are their own


# ---- what changed ----


def test_diff_reports_cards_in_and_out_by_copies():
    before = Deck(
        name="d",
        mainboard=[DeckCard("Island", 30), DeckCard("Sol Ring", 1)],
        commanders=[DeckCard("Satoru Umezawa", 1)],
    )
    after = Deck(
        name="d", mainboard=[DeckCard("Island", 29), DeckCard("Arcane Signet", 1)], commanders=[DeckCard("Yuriko", 1)]
    )
    assert moxfield.diff(before, after) == {
        "added": [{"name": "Arcane Signet", "count": 1}, {"name": "Yuriko", "count": 1}],
        "removed": [
            {"name": "Island", "count": 1},
            {"name": "Satoru Umezawa", "count": 1},
            {"name": "Sol Ring", "count": 1},
        ],
    }
    assert moxfield.diff(before, before) == {"added": [], "removed": []}
    # The considering board is not the deck: a card moving on or off it is no change.
    thinking = Deck(
        name="d", mainboard=before.mainboard, commanders=before.commanders, considering=[DeckCard("Yuriko", 1)]
    )
    assert moxfield.diff(before, thinking) == {"added": [], "removed": []}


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


def fake_fetch(data, calls=None):
    async def fetch(public_id, *, client=None):
        if calls is not None:
            calls.append(public_id)
        if isinstance(data, Exception):
            raise data
        return data

    return fetch


def test_pasting_a_moxfield_link_imports_the_deck_and_keeps_the_link(client, monkeypatch):
    """The paste box takes a Moxfield URL: the server fetches it (the browser
    can't), and the deck remembers where it came from."""
    calls = []
    monkeypatch.setattr(
        moxfield,
        "fetch_deck",
        fake_fetch(moxfield_json([("Island", 30, "neo", "300"), ("Sol Ring", 1, "cmm", "391")]), calls),
    )
    body = client.post("/api/decks", json={"paste": "https://www.moxfield.com/decks/y-k2M1abFEmeATCYD04W1A"}).json()
    assert calls == ["y-k2M1abFEmeATCYD04W1A"]
    assert body["name"] == "Satoru, kami of ninjutserooni"
    assert body["card_count"] == 32
    assert body["source"] == {"moxfield": "y-k2M1abFEmeATCYD04W1A"}
    # the chosen printing survives, and the lobby row carries the link
    assert body["mainboard"][0]["set_code"] == "NEO"
    row = next(d for d in client.get("/api/decks").json()["decks"] if d["deck_id"] == body["deck_id"])
    assert row["source"] == {"moxfield": "y-k2M1abFEmeATCYD04W1A"}


def test_link_an_existing_deck_then_unlink_it(client):
    deck_id = client.post("/api/decks", json={"paste": "1 Sol Ring", "name": "Mine"}).json()["deck_id"]
    r = client.post(f"/api/decks/{deck_id}/moxfield", json={"url": "https://moxfield.com/decks/abcdefgh12345678"})
    assert r.json()["source"] == {"moxfield": "abcdefgh12345678"}
    assert client.post(f"/api/decks/{deck_id}/moxfield", json={"url": ""}).json()["source"] == {}
    assert client.post(f"/api/decks/{deck_id}/moxfield", json={"url": "not a link"}).status_code == 400


def test_sync_saves_over_the_same_deck_and_reports_the_diff(client, monkeypatch):
    monkeypatch.setattr(
        moxfield, "fetch_deck", fake_fetch(moxfield_json([("Island", 30, "neo", "300"), ("Sol Ring", 1, "cmm", "391")]))
    )
    deck_id = client.post("/api/decks", json={"paste": "https://moxfield.com/decks/y-k2M1abFEmeATCYD04W1A"}).json()[
        "deck_id"
    ]

    # a card swapped on Moxfield: one Island out, nothing else moved
    monkeypatch.setattr(
        moxfield, "fetch_deck", fake_fetch(moxfield_json([("Island", 29, "neo", "300"), ("Sol Ring", 1, "cmm", "391")]))
    )
    body = client.post(f"/api/decks/{deck_id}/moxfield/sync").json()
    assert body["deck_id"] == deck_id and body["card_count"] == 31
    assert body["diff"] == {"added": [], "removed": [{"name": "Island", "count": 1}]}
    assert client.get(f"/api/decks/{deck_id}").json()["card_count"] == 31


def test_considering_and_tags_through_the_routes(client, monkeypatch):
    """A sync reads the maybeboard into the considering board; the builder's
    save keeps considering lines and tags; the parse route hands both back,
    unknown names on the considering board included."""
    monkeypatch.setattr(
        moxfield,
        "fetch_deck",
        fake_fetch(moxfield_json([("Island", 30, "neo", "300")], maybeboard=[("Sol Ring", 1, "cmm", "391")])),
    )
    deck = client.post("/api/decks", json={"paste": "https://moxfield.com/decks/y-k2M1abFEmeATCYD04W1A"}).json()
    assert deck["card_count"] == 31 and deck["validation"]["card_count"] == 31
    assert [(c["name"], c["set_code"]) for c in deck["considering"]] == [("Sol Ring", "CMM")]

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


def test_sync_of_an_unlinked_deck_is_refused(client):
    deck_id = client.post("/api/decks", json={"paste": "1 Sol Ring", "name": "Mine"}).json()["deck_id"]
    r = client.post(f"/api/decks/{deck_id}/moxfield/sync")
    assert r.status_code == 400 and "isn't linked" in r.json()["detail"]


def test_a_moxfield_that_wont_answer_leaves_the_stored_list_alone(client, monkeypatch):
    """Degrade cleanly: the old list stays, the error is what the player sees."""
    monkeypatch.setattr(moxfield, "fetch_deck", fake_fetch(moxfield_json([("Island", 30, "neo", "300")])))
    deck_id = client.post("/api/decks", json={"paste": "https://moxfield.com/decks/y-k2M1abFEmeATCYD04W1A"}).json()[
        "deck_id"
    ]

    monkeypatch.setattr(
        moxfield, "fetch_deck", fake_fetch(moxfield.MoxfieldError("Moxfield turned the request away (403)"))
    )
    r = client.post(f"/api/decks/{deck_id}/moxfield/sync")
    assert r.status_code == 502 and "403" in r.json()["detail"]
    assert client.get(f"/api/decks/{deck_id}").json()["card_count"] == 31


def test_sync_is_rate_limited_per_account(client, monkeypatch):
    monkeypatch.setattr(moxfield, "fetch_deck", fake_fetch(moxfield_json([("Sol Ring", 1, "cmm", "391")])))
    monkeypatch.setattr(moxfield, "RATE_LIMIT", 1)
    monkeypatch.setattr(moxfield, "RATE_WINDOW", 60.0)
    deck_id = client.post("/api/decks", json={"paste": "https://moxfield.com/decks/y-k2M1abFEmeATCYD04W1A"}).json()[
        "deck_id"
    ]
    assert client.post(f"/api/decks/{deck_id}/moxfield/sync").status_code == 429  # the import was the first


def test_editing_a_linked_deck_in_the_builder_keeps_the_link(client, monkeypatch):
    """The import opens the builder, and Play from there saves the structured
    deck back over the same id. That save must not unlink the deck (nor drop
    its token art): the next visit still offers Sync, not "Link Moxfield"."""
    monkeypatch.setattr(
        moxfield, "fetch_deck", fake_fetch(moxfield_json([("Island", 30, "neo", "300"), ("Sol Ring", 1, "cmm", "391")]))
    )
    deck = client.post("/api/decks", json={"paste": "https://moxfield.com/decks/y-k2M1abFEmeATCYD04W1A"}).json()
    client.post(
        f"/api/decks/{deck['deck_id']}/token-art",
        json={"signature": "1/1 c Spirit", "choice": {"set": "NEO", "collector_number": "1", "image": "img/spirit"}},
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
    assert body["source"] == {"moxfield": "y-k2M1abFEmeATCYD04W1A"}
    assert "1/1 c Spirit" in body["token_art"]
    stored = client.get(f"/api/decks/{deck['deck_id']}").json()
    assert stored["source"] == {"moxfield": "y-k2M1abFEmeATCYD04W1A"} and stored["card_count"] == 31
    # and unlinking still wins over what was stored
    client.post(f"/api/decks/{deck['deck_id']}/moxfield", json={"url": ""})
    resaved = client.post(
        "/api/decks",
        json={"deck_id": deck["deck_id"], "name": deck["name"], "commanders": [], "mainboard": deck["mainboard"]},
    ).json()
    assert resaved["source"] == {}


async def test_fetch_deck_names_the_status_it_was_turned_away_with():
    """401 and 403 read the same to a player, but the line shouldn't claim a
    status Moxfield didn't answer with."""
    with pytest.raises(moxfield.MoxfieldError, match=r"\(401\)"):
        await moxfield.fetch_deck("abc", client=_client(lambda req: httpx.Response(401, text="nope")))


@pytest.mark.parametrize(
    "body",
    [
        [{"name": "not a deck"}],  # a list, not a deck document
        {"name": "d", "visibility": "public", "boards": "mainboard"},
        {"name": "d", "visibility": "public", "boards": {"mainboard": {"cards": {"c0": {"quantity": 1}}}}},
    ],
)
async def test_a_200_that_isnt_a_deck_is_a_sentence_too(body):
    """Their API is not ours and can change shape under us: a body we can't
    read is the same failure as a 403 — a line to show, and the stored list
    untouched. Never a traceback, never half a list."""
    with pytest.raises(moxfield.MoxfieldError, match="wasn't a deck"):
        data = await moxfield.fetch_deck("abc", client=_client(lambda req: httpx.Response(200, json=body)))
        moxfield.deck_paste(data)
