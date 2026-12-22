"""API tests for card search + deck CRUD over the HTTP layer."""

import json
import threading
import time
from functools import partial

import pytest
from helpers import boards, index_games, make_app, recv_until, sign_in
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from fullpod_server.auth import OWNER_ID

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
        "oracle_id": "o3",
        "name": "Dauthi Voidwalker",
        "layout": "normal",
        "cmc": 2,
        "type_line": "Creature — Dauthi Rogue",
        "color_identity": ["B"],
        "legalities": {"commander": "legal"},
        "set": "mh2",
        "collector_number": "86",
        "image_uris": {"normal": "img/dauthi"},
    },
    {
        "oracle_id": "o2",
        "name": "Lightning Bolt",
        "layout": "normal",
        "cmc": 1,
        "type_line": "Instant",
        "oracle_text": "deal 3 damage",
        "color_identity": ["R"],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": "img/bolt"},
    },
]


@pytest.fixture
def client(tmp_path, monkeypatch):
    oracle = tmp_path / "oracle.jsonl"
    oracle.write_text("\n".join(json.dumps(c) for c in CARDS) + "\n")
    monkeypatch.setenv("FULLPOD_CARDS_BULK", str(oracle))
    monkeypatch.setenv("FULLPOD_CARD_DB", str(tmp_path / "cards.sqlite3"))
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'home' / 'fullpod.sqlite3'}")
    monkeypatch.setenv("FULLPOD_IMPORT_DECKS", str(tmp_path / "none"))
    flavor = tmp_path / "flavor-names.json"
    flavor.write_text(
        json.dumps(
            {
                "version": 1,
                "aliases": {"Widow-Making Infiltrator": {"name": "Dauthi Voidwalker", "set": "MAR", "number": "63"}},
            }
        )
    )
    monkeypatch.setenv("FULLPOD_FLAVOR_NAMES", str(flavor))
    token_art = tmp_path / "token-art.json"
    token_art.write_text(
        json.dumps(
            {
                "version": 1,
                "signatures": {
                    "elemental|1/1": [
                        {
                            "set": "AAA",
                            "set_name": "Old Set",
                            "collector_number": "1",
                            "released_at": "2015-01-01",
                            "image": "old-n",
                            "image_small": "old-s",
                        },
                        {
                            "set": "BBB",
                            "set_name": "New Set",
                            "collector_number": "1",
                            "released_at": "2020-01-01",
                            "image": "new-n",
                            "image_small": "new-s",
                        },
                    ]
                },
            }
        )
    )
    monkeypatch.setenv("FULLPOD_TOKEN_ART", str(token_art))
    # Reimport module-level singletons under the patched env.
    import importlib

    import fullpod_server.card_data as cd
    import fullpod_server.decks as dk
    import fullpod_server.token_art as ta

    importlib.reload(cd)
    importlib.reload(dk)
    importlib.reload(ta)
    import fullpod_server.app as appmod

    importlib.reload(appmod)
    with TestClient(make_app()) as c:
        sign_in(c)
        yield c


def test_card_search(client):
    r = client.get("/api/cards/search", params={"q": "sol"})
    names = [c["name"] for c in r.json()["cards"]]
    assert "Sol Ring" in names


def test_card_by_name_and_404(client):
    assert client.get("/api/cards/by-name/Lightning Bolt").json()["image"] == "img/bolt"
    assert client.get("/api/cards/by-name/Nonexistent").status_code == 404


def test_token_art_default_and_overrides(client):
    """`docs/decks.md "Token art"`: the system default (oldest print) is public and
    needs no name match against the card index; a player default and a
    deck override layer on top of it, deck winning."""
    r = client.get("/api/tokens/art", params={"name": "Elemental Token", "power": "1", "toughness": "1"})
    body = r.json()
    assert body["signature"] == "elemental|1/1"
    assert body["default"]["set"] == "AAA"  # oldest print
    assert [p["set"] for p in body["prints"]] == ["AAA", "BBB"]

    # unmatched signature: empty, not a 404 (the text-only fallback still works)
    empty = client.get("/api/tokens/art", params={"name": "Nonexistent Token"}).json()
    assert empty["default"] is None and empty["prints"] == []

    # player-level default
    choice = {"set": "BBB", "collector_number": "1", "image": "new-n", "image_small": "new-s"}
    r = client.post("/api/me/token-art", json={"signature": "elemental|1/1", "choice": choice})
    assert r.json()["token_art"] == {"elemental|1/1": choice}
    assert client.get("/api/me").json()["token_art"] == {"elemental|1/1": choice}

    # deck-level override wins over the player default
    deck_id = client.post("/api/decks", json={"paste": "1 Sol Ring", "name": "Token deck"}).json()["deck_id"]
    deck_choice = {"set": "AAA", "collector_number": "1", "image": "old-n", "image_small": "old-s"}
    r = client.post(f"/api/decks/{deck_id}/token-art", json={"signature": "elemental|1/1", "choice": deck_choice})
    assert r.json()["token_art"] == {"elemental|1/1": deck_choice}
    assert client.get(f"/api/decks/{deck_id}").json()["token_art"] == {"elemental|1/1": deck_choice}

    # clearing (choice omitted) removes the override
    r = client.post(f"/api/decks/{deck_id}/token-art", json={"signature": "elemental|1/1"})
    assert r.json()["token_art"] == {}
    assert client.post("/api/decks/does-not-exist/token-art", json={"signature": "x"}).status_code == 404


def test_deck_crud_and_validation(client):
    # create via paste
    r = client.post("/api/decks", json={"paste": "1 Sol Ring\n1 Lightning Bolt", "name": "Paste Deck"})
    body = r.json()
    deck_id = body["deck_id"]
    assert body["card_count"] == 2
    assert body["validation"]["ok"]

    # list
    listing = client.get("/api/decks").json()["decks"]
    assert any(d["deck_id"] == deck_id for d in listing)

    # get with validation
    got = client.get(f"/api/decks/{deck_id}").json()
    assert got["name"] == "Paste Deck"

    # delete
    assert client.delete(f"/api/decks/{deck_id}").json()["deleted"]
    assert client.get(f"/api/decks/{deck_id}").status_code == 404


def test_paste_with_deck_id_updates_in_place(client):
    # Re-importing a paste with deck_id must update that deck, not mint a new
    # one (found 2026-09-15: parse_decklist's fresh id silently won).
    deck_id = client.post("/api/decks", json={"paste": "1 Sol Ring", "name": "Old name"}).json()["deck_id"]
    body = client.post("/api/decks", json={"deck_id": deck_id, "paste": "1 Lightning Bolt", "name": "New name"}).json()
    assert body["deck_id"] == deck_id
    listing = client.get("/api/decks").json()["decks"]
    assert [d["name"] for d in listing if d["deck_id"] == deck_id] == ["New name"]
    assert sum(1 for d in listing if d["name"] in ("Old name", "New name")) == 1


def test_paste_without_a_name_is_named_after_its_commander(client):
    # The paste box's name field may be left blank — a deck is its commander's,
    # the way players name them. Only a list with no commander falls back.
    named = client.post("/api/decks", json={"paste": "1 Sol Ring\n1 Lightning Bolt\n\n1 Dauthi Voidwalker"}).json()
    assert named["name"] == "Dauthi Voidwalker"
    assert client.post("/api/decks", json={"paste": "1 Sol Ring"}).json()["name"] == "Imported deck"
    # A name that was typed still wins.
    typed = client.post("/api/decks", json={"paste": "1 Sol Ring\n\n1 Dauthi Voidwalker", "name": "Mine"}).json()
    assert typed["name"] == "Mine"


def test_deck_save_structured(client):
    r = client.post(
        "/api/decks",
        json={"name": "Built", "commanders": [], "mainboard": [{"name": "Sol Ring", "count": 3}]},
    )
    assert r.json()["card_count"] == 3


def test_an_account_holds_a_bounded_number_of_decks(client, monkeypatch):
    """#130: every new deck is a stored document, so an account's count is
    capped (409 past it); saving one it holds still works, and the owner is
    not capped."""
    from fullpod_server.routes import decks as deck_routes

    monkeypatch.setattr(deck_routes, "MAX_DECKS_PER_ACCOUNT", 3)
    body = {"name": "Built", "commanders": [], "mainboard": [{"name": "Sol Ring", "count": 1}]}
    sign_in(client, "tester@example.com")
    ids = [client.post("/api/decks", json=body).json()["deck_id"] for _ in range(3)]
    over = client.post("/api/decks", json=body)
    assert over.status_code == 409 and "at most 3" in over.json()["detail"]
    assert client.post("/api/decks", json={"paste": "1 Sol Ring"}).status_code == 409
    assert client.post("/api/decks", json={**body, "deck_id": ids[0], "name": "Renamed"}).status_code == 200
    assert client.delete(f"/api/decks/{ids[1]}").status_code == 200
    assert client.post("/api/decks", json=body).status_code == 200
    sign_in(client)
    assert all(client.post("/api/decks", json=body).status_code == 200 for _ in range(4))


def test_recent_games_and_deck_summary_fields(client):
    assert client.get("/api/games").json()["games"] == [] or isinstance(client.get("/api/games").json()["games"], list)
    r = client.post("/api/decks", json={"paste": "1 Sol Ring\n1 Lightning Bolt", "name": "Summary Deck"})
    assert r.status_code == 200
    row = next(d for d in client.get("/api/decks").json()["decks"] if d["name"] == "Summary Deck")
    assert row["colors"] == "R" and row["bracket"] in range(1, 6)


def test_public_game_is_readable_private_is_not(client):
    """A solo game is public: any signed-in account may read it (info,
    events, the socket as a spectator) but not act on it. The host makes
    it private and it vanishes for everyone else — live, and on disk."""
    gid = client.post("/api/games", json={}).json()["game_id"]
    info = client.get(f"/api/games/{gid}").json()
    assert info["visibility"] == "public" and info["can_host"] and info["my_seat"] == "You"
    owner_cookies = dict(client.cookies)
    client.cookies.clear()
    sign_in(client, "friend@example.com")
    info = client.get(f"/api/games/{gid}").json()
    assert info["visibility"] == "public" and not info["can_host"] and info["my_seat"] is None
    assert client.get(f"/api/games/{gid}/events").status_code == 200
    with client.websocket_connect(f"/ws/games/{gid}") as ws:
        assert ws.receive_json()["seat"] is None
    # Reading is not touching: no pause, leave, or changing who may watch.
    assert client.post(f"/api/games/{gid}/pause").status_code == 404
    assert client.delete(f"/api/games/{gid}").status_code == 404
    assert client.post(f"/api/games/{gid}/visibility", json={"visibility": "private"}).status_code == 403
    # Not in the friend's History either: that list is the games you were at.
    assert gid not in {g["game_id"] for g in client.get("/api/games").json()["games"]}
    friend_cookies = dict(client.cookies)

    client.cookies.clear()
    client.cookies.update(owner_cookies)
    assert client.post(f"/api/games/{gid}/visibility", json={"visibility": "hidden"}).status_code == 400
    r = client.post(f"/api/games/{gid}/visibility", json={"visibility": "private"})
    assert r.status_code == 200 and r.json()["visibility"] == "private"
    ev = client.get(f"/api/games/{gid}/events").json()["events"]
    assert ev[-1]["type"] == "game.visibility" and ev[-1]["data"]["visibility"] == "private"
    client.cookies.clear()
    client.cookies.update(friend_cookies)
    assert client.get(f"/api/games/{gid}").status_code == 404
    assert client.get(f"/api/games/{gid}/events").status_code == 404
    with pytest.raises(WebSocketDisconnect) as info, client.websocket_connect(f"/ws/games/{gid}") as ws:
        ws.receive_json()
    assert info.value.code == 4403  # not your game

    # Over and on disk: the record carries the answer, and the host can still change it there.
    client.cookies.clear()
    client.cookies.update(owner_cookies)
    client.delete(f"/api/games/{gid}")
    assert client.get(f"/api/games/{gid}").json()["visibility"] == "private"
    assert client.get("/api/games").json()["games"][0]["visibility"] == "private"
    client.cookies.clear()
    client.cookies.update(friend_cookies)
    assert client.get(f"/api/games/{gid}").status_code == 404
    client.cookies.clear()
    client.cookies.update(owner_cookies)
    assert client.post(f"/api/games/{gid}/visibility", json={"visibility": "public"}).json()["visibility"] == "public"
    client.cookies.clear()
    client.cookies.update(friend_cookies)
    assert client.get(f"/api/games/{gid}").json()["visibility"] == "public"
    assert client.get(f"/api/games/{gid}/events").status_code == 200


def test_share_link_reads_a_public_game_live_and_over(client):
    """`/api/share/*` (docs/share-replays.md "Share links"): a public game
    reads with no account while it runs and after it's over; a private one
    is 404 both times."""
    pub = client.post("/api/games", json={}).json()["game_id"]
    priv = client.post("/api/games", json={"visibility": "private"}).json()["game_id"]
    owner_cookies = dict(client.cookies)
    client.cookies.clear()
    live = client.get(f"/api/share/games/{pub}").json()
    assert live["live"] and live["visibility"] == "public" and live["my_seat"] is None and not live["can_host"]
    assert client.get(f"/api/share/games/{pub}/events?since=0").status_code == 200
    assert client.get(f"/api/share/games/{priv}").status_code == 404
    client.cookies.update(owner_cookies)
    client.delete(f"/api/games/{pub}")
    client.delete(f"/api/games/{priv}")
    client.cookies.clear()
    assert client.get(f"/api/share/games/{pub}").json()["visibility"] == "public"
    assert client.get(f"/api/share/games/{pub}/events").status_code == 200
    assert client.get(f"/api/share/games/{priv}").status_code == 404


def test_a_private_game_is_private_from_creation(client):
    gid = client.post("/api/games", json={"visibility": "private"}).json()["game_id"]
    assert client.get(f"/api/games/{gid}").json()["visibility"] == "private"
    ev = client.get(f"/api/games/{gid}/events").json()["events"]
    assert ev[0]["data"]["visibility"] == "private"
    sign_in(client, "friend@example.com")
    assert client.get(f"/api/games/{gid}").status_code == 404
    assert client.get(f"/api/games/{gid}/events").status_code == 404
    assert client.get(f"/api/games/{gid}/board?at=0").status_code == 404


def test_create_game_with_unknown_deck_404(client):
    assert client.post("/api/games", json={"seat": {"deck_id": "nope"}}).status_code == 404


def test_create_game_rejects_a_deck_with_an_unknown_card_name(client):
    """Unknown names used to reach XMage as a placeholder printing and blow up
    mid-launch ("Card not found ... PLST ... in deck"). Fail at creation instead."""
    deck_id = client.post("/api/decks", json={"paste": "1 Sol Ring\n1 Widow-Making Assassin"}).json()["deck_id"]
    r = client.post("/api/games", json={"seat": {"deck_id": deck_id}})
    assert r.status_code == 422
    assert "Widow-Making Assassin" in r.json()["detail"]


def test_create_game_rejects_a_deck_with_no_commander(client):
    """A Commander game with a commanderless deck seats a player with an empty
    command zone and the commander buried in the library (reports f99f3bc05f
    and d85d02cf79). Refuse it at creation."""
    deck_id = client.post(
        "/api/decks", json={"name": "No commander", "commanders": [], "mainboard": [{"name": "Sol Ring", "count": 1}]}
    ).json()["deck_id"]
    r = client.post("/api/games", json={"seat": {"deck_id": deck_id}})
    assert r.status_code == 422
    assert "no commander" in r.json()["detail"].lower()


def test_clone_a_precon_into_your_decks(client):
    """`POST /api/decks {precon_id}` copies a bundled precon, commander and all,
    so it can be adapted without losing the original (docs/decks.md)."""
    r = client.post("/api/decks", json={"precon_id": "chaos-incarnate", "name": "My Chaos"})
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "My Chaos" and body["card_count"] == 100
    # The precon's own commander printing comes along (the SB: line's [SET:NUM]).
    assert [(c["name"], c["set_code"], c["collector_number"]) for c in body["commanders"]] == [
        ("Kardur, Doomscourge", "SCD", "5")
    ]
    assert any(d["deck_id"] == body["deck_id"] for d in client.get("/api/decks").json()["decks"])
    assert client.post("/api/decks", json={"precon_id": "no-such-precon"}).status_code == 404


def test_get_a_precon_as_a_deck_for_the_read_only_view(client):
    """`GET /api/precons/{id}` is what the deckbuilder opens a precon with: the
    clone's parse, validated, nothing stored — the id is the precon's own."""
    r = client.get("/api/precons/chaos-incarnate")
    assert r.status_code == 200
    body = r.json()
    assert body["deck_id"] == "chaos-incarnate" and body["card_count"] == 100
    assert body["commanders"][0]["name"] == "Kardur, Doomscourge"
    assert body["strategy"] and body["validation"]["card_count"] == 100
    assert body["user_id"] is None
    # Looking at a precon saves nothing: it is yours only once you clone it.
    assert client.get("/api/decks").json()["decks"] == []
    assert client.get("/api/precons/no-such-precon").status_code == 404


def _ai_deck(client, deck_id="gen1"):
    """A registry record the way `deck_gen.generate_ai_deck` writes one: the
    commander is in `cards` and in `commander`, and the `.dck` is what a seat plays."""
    record = {
        "deck_id": deck_id,
        "name": "Dauthi Delight",
        "commander": "Dauthi Voidwalker",
        "bracket": 3,
        "archetype": "aggro",
        "colors": "B",
        "created": 0.0,
        "cards": [
            {"name": "Dauthi Voidwalker", "count": 1},
            {"name": "Sol Ring", "count": 1},
            {"name": "Lightning Bolt", "count": 2},
        ],
        "dck": (
            "NAME:Dauthi Delight\n1 [PLST:1] Sol Ring\n2 [PLST:1] Lightning Bolt\nSB: 1 [mh2:86] Dauthi Voidwalker\n"
        ),
    }
    return client.app.state.services.ai_decks.save(record)


def test_clone_a_generated_deck_into_your_decks(client):
    """The deck view's Clone on a generated deck (`POST /api/decks {ai_deck_id}`):
    the record's own lines become your deck, the commander apart."""
    _ai_deck(client)
    r = client.post("/api/decks", json={"ai_deck_id": "gen1", "name": "Dauthi Delight (copy)"})
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "Dauthi Delight (copy)" and body["card_count"] == 4
    assert [c["name"] for c in body["commanders"]] == ["Dauthi Voidwalker"]
    assert [(c["name"], c["count"]) for c in body["mainboard"]] == [("Sol Ring", 1), ("Lightning Bolt", 2)]
    assert any(d["deck_id"] == body["deck_id"] for d in client.get("/api/decks").json()["decks"])
    assert client.post("/api/decks", json={"ai_deck_id": "no-such-deck"}).status_code == 404


def test_play_a_generated_deck_yourself(client):
    """The deck view's Play seats the generated deck as yours (`{seat: {ai_deck_id}}`);
    playing *against* it is the wizard's Opponents step, as it always was."""
    _ai_deck(client)
    assert client.post("/api/games", json={"seat": {"ai_deck_id": "gen1"}}).status_code == 200
    assert client.post("/api/games", json={"seat": {"ai_deck_id": "nope"}}).status_code == 404
    # A seat is one deck: a generated id and a precon id together is a bad request.
    bad = client.post("/api/games", json={"seat": {"ai_deck_id": "gen1", "precon_id": "chaos-incarnate"}})
    assert bad.status_code == 422


def _golden_deck(client, tmp_path, slug="dauthi-dash", bracket=3):
    """A committed golden deck, as `deck_gen` writes one and a person reviews
    it (docs/golden-decks.md): the list, and the plan keyed to that list."""
    from fullpod_server.gameplan import SECTIONS, decklist_hash, entries_from_dck

    cards = ["1 [PLST:1] Sol Ring", "98 [PLST:1] Lightning Bolt", "SB: 1 [mh2:86] Dauthi Voidwalker"]
    d = tmp_path / "golden"
    d.mkdir(exist_ok=True)
    (d / f"{slug}.json").write_text(
        json.dumps(
            {
                "name": "Dauthi Dash",
                "bracket": bracket,
                "archetype": "aggro",
                "notes": "Fast, low interaction.",
                "provenance": "hand-built for the test",
                "cards": cards,
                "gameplan": "\n".join(f"## {s}\ntext" for s in SECTIONS),
                "gameplan_hash": decklist_hash(entries_from_dck(cards)),
            }
        )
    )
    client.app.state.services.golden.golden_dir = d
    return slug


def test_golden_decks_are_served_where_generated_decks_are(client, tmp_path):
    """The registry in the repo is how a deck reaches a game: a golden deck
    lists, reads, clones and seats exactly where a generated one does, and its
    hand-reviewed plan comes with it."""
    _ai_deck(client)
    slug = _golden_deck(client, tmp_path)
    rows = client.get("/api/ai-decks").json()["decks"]
    assert [r["deck_id"] for r in rows] == [slug, "gen1"]  # golden first
    assert rows[0]["golden"] is True and rows[0]["commander"] == "Dauthi Voidwalker"
    assert "golden" not in rows[1]

    rec = client.get(f"/api/ai-decks/{slug}").json()
    assert rec["gameplan"].startswith("## Deck identity") and sum(c["count"] for c in rec["cards"]) == 100

    clone = client.post("/api/decks", json={"ai_deck_id": slug, "name": "Dauthi Dash (copy)"}).json()
    assert [c["name"] for c in clone["commanders"]] == ["Dauthi Voidwalker"]

    # A bracket seats the golden deck; nothing is drafted on the spot.
    assert client.post("/api/games", json={"opponents": [{"bracket": 3, "cpu": True}]}).status_code == 200
    assert client.post("/api/games", json={"opponents": [{"ai_deck_id": slug, "cpu": True}]}).status_code == 200

    # The registry is the repo: there is no route that deletes an opponent deck.
    assert client.delete(f"/api/ai-decks/{slug}").status_code == 405
    assert client.delete("/api/ai-decks/gen1").status_code == 405


def test_no_route_drafts_or_deletes_a_deck(client, monkeypatch):
    """Deck generation is not a player-facing feature (owner decision,
    2026-09-16): nothing served can draft one, for a player or for the owner.
    A deck reaches the pool by being committed to `server/data/golden`, and the
    thing that writes one is the CLI (docs/golden-decks.md). It leaves the same
    way: an opponent deck is a shared entry, so no signed-in player — the owner
    included — can remove one for everybody over HTTP."""
    from helpers import sign_in

    _ai_deck(client)
    sign_in(client, "friend@example.com")
    assert client.post("/api/ai-decks", json={"bracket": 2}).status_code == 405
    assert client.delete("/api/ai-decks/gen1").status_code == 405
    sign_in(client)  # the owner too: gating a draft would not make it reviewed
    assert client.post("/api/ai-decks", json={"bracket": 2}).status_code == 405
    assert client.delete("/api/ai-decks/gen1").status_code == 405
    assert client.get("/api/ai-decks/gen1").status_code == 200  # still there


def test_replay_stream_folds_boards_and_reads_one_whole(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    with TestClient(make_app()) as client:
        sign_in(client)
        gid = client.post("/api/games", json={}).json()["game_id"]
        # The driver runs on after POST returns; wait until it is parked on the
        # human's first decision, or its events race the two reads below.
        deadline = time.time() + 3
        while time.time() < deadline:
            if any(e["type"] == "decision.requested" for e in client.get(f"/api/games/{gid}/events").json()["events"]):
                break
            time.sleep(0.02)
        else:
            raise AssertionError("scripted driver never asked the human")
        # The scripted driver plays no boards; append two the way the driver would.
        game = client.app.state.registry.get(gid)
        board = [{"name": "You", "life": 40, "is_you": True, "hand": [{"name": "Sol Ring"}], "battlefield": []}]
        for i in range(2):
            client.portal.call(
                partial(
                    game.stream.append, "board.state", {"board": board, "moves": [], "game_seq": 10 + i}, seat="You"
                )
            )
        full = client.get(f"/api/games/{gid}/events").json()["events"]
        # Stored as deltas (#76): the first from an empty board, the second empty.
        folded = boards(full)
        assert [b for _, b in folded] == [board, board]
        first, second = (e for e, _ in folded)
        assert first["data"]["board_delta"]["add"]["You"] == board[0]
        assert set(second["data"]["board_delta"]) == {"digest"} and second["data"]["moves"] == []
        # Without boards: same events, each board.state carries a board_ref instead of the board.
        lean = client.get(f"/api/games/{gid}/events?boards=0").json()["events"]
        assert [e["seq"] for e in lean] == [e["seq"] for e in full]
        lb = [e for e in lean if e["type"] == "board.state"]
        assert all(
            "board" not in e["data"] and "board_delta" not in e["data"] and e["data"]["board_ref"] == e["seq"]
            for e in lb
        )
        assert len(json.dumps(lean)) < len(json.dumps(full))
        # One whole board by seq, folded live and — after the game ends — from disk.
        k = client.get(f"/api/games/{gid}/board?at={second['seq']}").json()
        assert k["board"] == board and k["seat"] == second.get("seat")
        assert client.get(f"/api/games/{gid}/board?at=0").status_code == 404  # game.created isn't a board
        client.delete(f"/api/games/{gid}")
        k = client.get(f"/api/games/{gid}/board?at={second['seq']}").json()
        assert k["board"] == board


def test_pasted_flavor_name_is_saved_as_the_real_card(client):
    """End-to-end over the HTTP layer: decklist sites export flavor names,
    which no card row has (the fixture's alias file stands in for the one
    `preprocess.py` generates)."""
    body = client.post("/api/decks", json={"paste": "1 Widow-Making Infiltrator", "name": "Flavor"}).json()
    card = body["mainboard"][0]
    assert card["name"] == "Dauthi Voidwalker"
    # The printing the flavor name belongs to, so the board shows that art.
    assert (card["set_code"], card["collector_number"]) == ("MAR", "63")
    assert body["validation"]["unresolved"] == []


def test_healthz_is_liveness_not_engine_readiness(tmp_path, monkeypatch):
    """Warming must not fail the platform check; only a dead engine may."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app(engine=True)
    client = TestClient(app)  # no lifespan → no JVM; the fake server below stands in
    reg = app.state.registry

    class _Server:
        # `ready=False` is a boot still in progress (the engine's `starting`).
        def __init__(self, running, ready):
            self.running, self.starting = running, not ready

    try:
        reg.xmage_server = _Server(running=True, ready=False)
        r = client.get("/healthz")
        assert r.status_code == 200 and r.json()["engine"] == "warming"

        reg.xmage_server = _Server(running=True, ready=True)
        assert client.get("/healthz").status_code == 200

        reg.xmage_server = None  # engine gone: a restart might fix it
        r = client.get("/healthz")
        assert r.status_code == 503 and r.json()["engine"] == "down"
    finally:
        reg.xmage_server = None


def test_a_full_box_refuses_the_next_game(client):
    """Every game shares one JVM's heap, so the box says no rather than take
    one too many — to a start, a resume and a table alike, the owner included
    (docs/game-runtime.md "A full box")."""
    svc = client.app.state.services
    svc.max_games = 2
    svc.data_dir.mkdir(parents=True, exist_ok=True)
    _paused_game(svc.data_dir, "waiting", decisions=2)
    first = client.post("/api/games", json={}).json()["game_id"]
    assert client.get("/api/status").json() | {"features": 0, "version": 0} == {
        "features": 0,
        "version": 0,
        "engine": "off",
        "games_running": 1,
        "max_games": 2,
        "games_pin_bound": 1,
        "games_on_engine": None,
    }
    assert client.post("/api/games", json={}).status_code == 200
    for r in (
        client.post("/api/games", json={}),
        client.post("/api/games/waiting/resume"),
    ):
        assert r.status_code == 503 and "Every table is taken" in r.json()["detail"]
    code = client.post("/api/tables", json={"name": "Late"}).json()["code"]
    client.post(f"/api/tables/{code}/ai", json={"cpu": True})
    client.post(f"/api/tables/{code}/ready", json={"ready": True})
    r = client.post(f"/api/tables/{code}/start")
    assert r.status_code == 503
    # The table is still open: a place frees up and the same click works.
    assert client.delete(f"/api/games/{first}").status_code == 200
    assert client.post(f"/api/tables/{code}/start").status_code == 200


def test_one_person_takes_only_their_share_of_the_box(client):
    """Games at once and games an hour, per person (docs/soft-launch-auth.md
    "Games per person"); the owner is exempt, a resume is not a new start."""
    svc = client.app.state.services
    svc.user_max_games, svc.user_games_per_hour = 2, 3
    for _ in range(4):  # the owner, signed in by the fixture
        assert client.post("/api/games", json={}).status_code == 200
    client.cookies.clear()
    bob = sign_in(client, "bob@example.com")
    first = client.post("/api/games", json={}).json()["game_id"]
    second = client.post("/api/games", json={}).json()["game_id"]
    r = client.post("/api/games", json={})
    assert r.status_code == 429 and "already have 2 games running" in r.json()["detail"]
    # A refusal for the share is not a start: the hour still has one left.
    assert client.delete(f"/api/games/{first}").status_code == 200
    assert client.post("/api/games", json={}).status_code == 200
    assert client.delete(f"/api/games/{second}").status_code == 200
    r = client.post("/api/games", json={})
    assert r.status_code == 429 and "in an hour" in r.json()["detail"]
    # A parked game coming back is not a new one. (Its AI seat is an LLM
    # pilot, gated on bob's credit like a new LLM game, #109.)
    from fullpod_server.credits import credits

    credits().grant(bob, 1.0, by="test")
    svc.data_dir.mkdir(parents=True, exist_ok=True)
    _paused_game(svc.data_dir, "bobs", decisions=2, owner=bob)
    assert client.post("/api/games/bobs/resume").status_code == 200


def test_status_and_llm_off_gating(client, monkeypatch):
    s = client.get("/api/status").json()
    assert s["features"]["llm"] is True and s["engine"] == "off" and s["games_running"] == 0
    assert client.get("/healthz").status_code == 200  # engine intentionally off → healthy
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    assert client.get("/api/status").json()["features"]["llm"] is False
    # Asking for an LLM seat outright says why it can't have one.
    code = client.post("/api/tables", json={"name": "Off"}).json()["code"]
    r = client.post(f"/api/tables/{code}/ai", json={"cpu": False})
    assert r.status_code == 503 and "disabled" in r.json()["detail"]
    # An empty bracket is an error, never a deck drafted on the spot: deck
    # generation is not a player-facing feature (docs/golden-decks.md).
    r = client.post("/api/games", json={"opponents": [{"bracket": 5}]})
    assert r.status_code == 409 and "golden registry" in r.json()["detail"]


def test_changelog_is_public_and_served_from_the_store(client, tmp_path):
    from fullpod_server.changelog import ChangelogStore, Entry, prepend_entry

    path = tmp_path / "CHANGELOG.md"
    prepend_entry(Entry(date="2026-09-18", sha="abc1234", summary="s", fixes=["f"], changes=["c"]), path)
    client.app.state.services.changelog = ChangelogStore(path)
    client.cookies.clear()  # no session: /api/changelog is public like /api/status
    r = client.get("/api/changelog")
    assert r.status_code == 200
    assert r.json() == {
        "entries": [{"date": "2026-09-18", "sha": "abc1234", "summary": "s", "fixes": ["f"], "changes": ["c"]}]
    }


def test_history_prices_its_page_without_reading_the_whole_usage_ledger(client, monkeypatch):
    """#132: with a provider configured, every History load (`/api/games`,
    and your own `/api/users/<you>/games`) read every usage row ever
    recorded, on the event loop, to price its rows. It reads the page's games'
    rollups now, and the prices are the same."""
    from helpers import FakeProvider

    from fullpod_server import llm
    from fullpod_server.storage import default_store
    from fullpod_server.usage import ledger

    monkeypatch.setattr("fullpod_server.credits._CREDITS", None)
    monkeypatch.setattr("fullpod_server.usage._LEDGER", None)
    monkeypatch.setattr(llm, "_all", lambda: [FakeProvider()])
    me = sign_in(client, "bob@example.com")
    gid = client.post("/api/games", json={}).json()["game_id"]
    client.delete(f"/api/games/{gid}")
    ledger().record("pilot", "x", usd=0.25, user=me, game_id=gid)
    ledger().record("pilot", "x", usd=0.5, user=me, game_id=gid)
    for i in range(50):  # everyone else's spend, which no page of bob's needs
        ledger().record("pilot", "x", usd=0.01, user="someone", game_id=f"other{i}")
    store = default_store()
    whole = {"n": 0}
    real = store.rows

    def rows(log, where=None):
        whole["n"] += log == "usage" and where is None
        return real(log, where)

    monkeypatch.setattr(store, "rows", rows)
    for _ in range(5):
        assert client.get("/api/games").json()["games"][0]["usd"] == 0.75
        assert client.get(f"/api/users/{me}/games").json()["games"][0]["usd"] == 0.75
    assert whole["n"] == 0


def test_game_events_and_history_delete(client):
    gid = client.post("/api/games", json={}).json()["game_id"]
    ev = client.get(f"/api/games/{gid}/events").json()["events"]
    assert ev and ev[0]["type"] == "game.created"
    assert client.delete(f"/api/games/{gid}/history").status_code == 409  # still running
    client.delete(f"/api/games/{gid}")
    ev = client.get(f"/api/games/{gid}/events").json()["events"]  # now served from disk
    assert any(e["type"] == "game.finished" for e in ev)
    assert client.get("/api/games").json()["games"][0]["usd"] == 0.0
    assert client.delete(f"/api/games/{gid}/history").json()["deleted"] is True
    assert client.get(f"/api/games/{gid}/events").status_code == 404


def test_only_the_host_or_the_owner_deletes_a_games_history(tmp_path, monkeypatch):
    """#110: deleting is everywhere and for good, so reading a game is not
    enough. A stranger at a public game and a table's guest get the 404 a
    game they can't see gives — the guest hides it from their own history
    instead — while the host and the owner delete."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        host = sign_in(client, "delete-host@example.com")
        guest = sign_in(client, "delete-guest@example.com")
        dirs = {}
        for gid, public in (("del-pub", True), ("del-priv", False), ("del-owner", True)):
            d = dirs[gid] = _paused_game(tmp_path, gid, owner=host, guests={"P2": guest})
            with (d / "events.jsonl").open("a") as fh:
                fh.write(json.dumps({"seq": 30, "ts": 5.0, "type": "game.finished", "data": {"result": "won"}}) + "\n")
            if public:
                _make_public(d)
        sign_in(client, "delete-stranger@example.com")
        r = client.delete("/api/games/del-pub/history")
        assert r.status_code == 404 and r.json()["detail"] == "unknown game"
        sign_in(client, "delete-guest@example.com")
        for gid in ("del-pub", "del-priv"):
            assert client.delete(f"/api/games/{gid}/history").status_code == 404
            assert (dirs[gid] / "events.jsonl").exists()
        assert client.post("/api/games/del-priv/hide", json={"hidden": True}).json()["hidden"] is True
        sign_in(client, "delete-host@example.com")
        assert client.delete("/api/games/del-pub/history").json()["deleted"] is True
        assert client.delete("/api/games/del-priv/history").json()["deleted"] is True
        sign_in(client)  # the owner
        assert client.delete("/api/games/del-owner/history").json()["deleted"] is True
        assert not any((d / "events.jsonl").exists() for d in dirs.values())


def test_parse_deck_text_round_trip(client):
    r = client.post(
        "/api/decks/parse", json={"text": "2 Sol Ring (CMM) 391\n1 Lightning Bolt\n1 Nope Card\n\n1 Sol Ring"}
    ).json()
    assert [(c["name"], c["count"]) for c in r["mainboard"]] == [
        ("Sol Ring", 2),
        ("Lightning Bolt", 1),
        ("Nope Card", 1),
    ]
    assert r["mainboard"][0]["set_code"] == "CMM" and r["mainboard"][0]["collector_number"] == "391"
    assert [c["name"] for c in r["commanders"]] == ["Sol Ring"] and r["unknown"] == ["Nope Card"]


def test_game_start_waits_for_a_warming_engine(tmp_path, monkeypatch):
    """A cold box holds the start request until the engine is ready instead of 503ing."""

    class FakeServer:
        running = True
        starting = True
        pool = None

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app(engine=True)  # "has an engine" — but no lifespan-booted JVM: we inject a fake
    client = TestClient(app)  # no `with`: skipping the lifespan skips the real engine boot
    sign_in(client)
    registry = app.state.registry
    registry.xmage_server = FakeServer()
    assert client.get("/api/status").json()["engine"] == "warming"
    import threading
    import time

    def flip():
        time.sleep(0.5)
        FakeServer.starting = False

    threading.Thread(target=flip).start()
    t0 = time.time()
    # The registry can't create a real xmage game here; the waiting happens before that.
    try:
        r = client.post("/api/games", json={})
        assert r.status_code != 503 or "warming" not in r.json().get("detail", "")
    except AttributeError:
        pass  # FakeServer isn't a real engine; creation failed after the wait, which is what we measure
    assert time.time() - t0 >= 0.4
    registry.xmage_server = None


def test_concurrent_games_are_not_marked_overlapped(tmp_path, monkeypatch):
    # Every seeded game has its own generator on the engine (docs/save-resume.md
    # phase 7): two games at once leave no `game.overlapped` on either stream,
    # and a record from before that still reads as overlapped (test_history).
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        a = client.post("/api/games", json={}).json()["game_id"]
        b = client.post("/api/games", json={}).json()["game_id"]
        for gid in (a, b):
            ev = client.get(f"/api/games/{gid}/events").json()["events"]
            assert not [e for e in ev if e["type"] == "game.overlapped"]


# ---- resume (docs/save-resume.md): the model gates it, the registry rebuilds it ----


def _paused_game(
    tmp_path, game_id="paused1", *, seed=77, cpu=False, pin="abc", decisions=3, guests=None, gameplan=None, owner=None
):
    """A parked game's directory. `guests`: {"P2": person_id, ...} adds table
    seats; `gameplan`: (deck_id, plan, hash) makes AI-1 a registry deck that had
    a plan on the stream when the game was parked."""
    d = tmp_path / game_id
    d.mkdir()
    guests = guests or {}
    created = {
        "players": ["You", *guests, "AI-1"],
        "seat_labels": {"You": "Jon", **{g: f"Guest {g}" for g in guests}, "AI-1": "Rival"},
        "display": {"You-x": "Jon", "AI1-x": "Rival"},
        "owner": owner,
        "seat_people": {"You": owner, **guests},
        "human_seats": ["You", *guests],
        "seed": seed,
        "engine": {"xmage": "1.4.61", "pin": pin},
        "deck_hashes": {"You": "h1", "AI-1": "h2"},
        "cpu_seats": ["AI-1"] if cpu else [],
    }
    events = [
        {"seq": 0, "ts": 1.0, "type": "game.created", "data": created},
        {"seq": 1, "ts": 1.1, "type": "seat.joined", "seat": "You", "data": {"deck": "My Deck"}},
        {
            "seq": 2,
            "ts": 1.2,
            "type": "seat.joined",
            "seat": "AI-1",
            "data": {"deck": "Their Deck", "cpu": cpu, **({"ai_deck_id": gameplan[0]} if gameplan else {})},
        },
        {"seq": 3, "ts": 2.0, "type": "engine.message", "data": {"text": "— Turn 1 (Jon) —"}},
    ]
    if gameplan:
        _, plan, plan_hash = gameplan
        events.append(
            {
                "seq": 4,
                "ts": 1.3,
                "type": "ai.gameplan",
                "seat": "AI-1",
                "data": {"deck": "Their Deck", "hash": plan_hash, "cached": True, "plan": plan},
            }
        )
    (d / "My-Deck.dck").write_text("1 Island\n")
    (d / "ai1-Their-Deck.dck").write_text("1 Swamp\n")
    for g in guests:
        events.append({"seq": 9, "ts": 1.3, "type": "seat.joined", "seat": g, "data": {"deck": f"{g}'s Deck"}})
        (d / f"guest{g[1:]}.dck").write_text(f"1 Plains of {g}\n")
    record = [{"seq": 0, "type": "game_start", "players": [{"name": "AI1-x"}, {"name": "You-x"}]}]
    for i in range(decisions):
        record.append(
            {
                "seq": 5 + 4 * i,
                "type": "decision",
                "player": "You-x",
                "query_type": "ASK",
                "response": {"type": "boolean", "value": False},
            }
        )
    (d / "server_game_events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in record))
    (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    return d


def test_resume_is_refused_with_the_models_reason(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    _paused_game(tmp_path, "cpu1", cpu=True)
    _paused_game(tmp_path, "old1", seed=None)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        r = client.post("/api/games/cpu1/resume")
        assert r.status_code == 409 and "XMage-AI seat" in r.json()["detail"]
        r = client.post("/api/games/old1/resume")
        assert r.status_code == 409 and "before games were seeded" in r.json()["detail"]
        # The listing says the same thing, so the lobby never offers a button that fails.
        rows = {g["game_id"]: g for g in client.get("/api/games").json()["games"]}
        assert rows["cpu1"]["resume"] == {
            "state": "paused",
            "resumable": False,
            "reason": "cpu_seat",
            "why": rows["cpu1"]["resume"]["why"],
        }
        assert rows["old1"]["resume"]["reason"] == "unseeded"


def test_resume_rebuilds_the_game_on_its_own_stream(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    d = _paused_game(tmp_path, "ok1", decisions=3)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        assert client.get("/api/games/ok1").json()["resume"]["resumable"] is True
        r = client.post("/api/games/ok1/resume")
        assert r.status_code == 200, r.text
        assert r.json() == {"game_id": "ok1", "replaying": 3, "from_snapshot": False}
        # Same id, now running; the record was rotated aside for the feeder.
        assert client.get("/api/games/ok1").json()["status"] == "running"
        assert (d / "server_game_events.1.jsonl").exists() and not (d / "server_game_events.jsonl").exists()
        kw = app.state.registry.get("ok1").driver.kw
        assert kw["resume_hold_seq"] == 13 and kw["resume_total"] == 3 and kw["resume_seed"] == 77
        assert kw["resume_from"] == d / "server_game_events.1.jsonl"
        # A second resume while it runs is refused; another game resumes alongside
        # it (each seeded game has its own generator on the engine).
        assert client.post("/api/games/ok1/resume").status_code == 409
        _paused_game(tmp_path, "ok2")
        r = client.post("/api/games/ok2/resume")
        assert r.status_code == 200, r.text
        assert {g.game_id for g in app.state.registry.running()} == {"ok1", "ok2"}


def test_a_resume_reads_its_record_off_the_loop_and_an_account_resumes_a_few_an_hour(tmp_path, monkeypatch):
    """#132: a resume loaded the whole record (`EventStream.load`, its board
    fold and the engine log's span) on the event loop, and pausing and
    resuming in a loop was free. The record is read in a thread now, and an
    account resumes at most `RESUMES_PER_HOUR` an hour (the owner is not
    limited). Two resumes of one game at once start it once."""
    import asyncio

    from fullpod_server.events import EventStream

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    monkeypatch.setattr("fullpod_server.routes.games.RESUMES_PER_HOUR", 2, raising=False)
    monkeypatch.setattr("fullpod_server.routes.games.llm_seats_on_resume", lambda *a: 0)  # no credit to gate
    on_loop = []
    real_load = EventStream.load

    def load(path):
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        return real_load(path)

    monkeypatch.setattr(EventStream, "load", staticmethod(load))
    app = make_app()
    with TestClient(app) as client:
        bob = sign_in(client, "bob@example.com")
        for gid in ("r1", "r2", "r3", "r4"):
            _paused_game(tmp_path, gid, owner=bob)
        assert client.post("/api/games/r1/resume").status_code == 200
        assert client.post("/api/games/r2/resume").status_code == 200
        r = client.post("/api/games/r3/resume")
        assert r.status_code == 429 and "2 resumes this hour" in r.json()["detail"]
        assert on_loop == [False, False]
        reg = app.state.registry

        async def both():
            return await asyncio.gather(
                reg.resume_off_loop("r4", engine_pin="abc"),
                reg.resume_off_loop("r4", engine_pin="abc"),
                return_exceptions=True,
            )

        first, second = client.portal.call(both)
        assert first.game_id == "r4" and isinstance(second, ValueError) and "rejoin" in str(second)
        assert on_loop == [False, False, False]
        sign_in(client)  # the owner
        _paused_game(tmp_path, "r5")
        assert client.post("/api/games/r5/resume").status_code == 200


def test_a_resumed_ai_seat_keeps_the_plan_it_was_playing(tmp_path, monkeypatch):
    """A golden opponent's gameplan is reviewed by a person against its exact
    list and never generated (docs/golden-decks.md). A park/resume must not be
    the hole in that: the plan on the stream comes back with the seat, so the
    pilot plays the same one and nothing calls a model to make another."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    plan = "## Deck identity\nGrind the graveyard."
    _paused_game(tmp_path, "gold1", gameplan=("graveyard-grinders", plan, "h-golden"))
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        assert client.post("/api/games/gold1/resume").status_code == 200
        spec = app.state.registry.get("gold1").driver.kw["ai_decks"][0]
        assert spec["ai_deck_id"] == "graveyard-grinders"
        assert spec["gameplan"] == plan and spec["gameplan_hash"] == "h-golden"
        # A seat that never had one asks for one as before.
        _paused_game(tmp_path, "gen1")
        assert client.post("/api/games/gen1/resume").status_code == 200
        assert "gameplan" not in app.state.registry.get("gen1").driver.kw["ai_decks"][0]


def test_an_ownerless_record_resumes_as_the_box_owners_and_seats_no_stranger(tmp_path, monkeypatch):
    """#123: a record from before owners were stamped (no owner, no seat
    people) comes back as the box owner's, with them in the host's seat — a
    game with no owner treated any signed-in account as its host: seat
    "You", their hand in its questions, their answers taken."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    _paused_game(tmp_path, "legacy1", decisions=3)  # owner None, seat_people {"You": None}
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)  # the box owner resumes it
        assert client.post("/api/games/legacy1/resume").status_code == 200
        game = app.state.registry.get("legacy1")
        assert game.owner == OWNER_ID and game.seat_people() == {"You": OWNER_ID}
        assert client.get("/api/games/legacy1").json()["my_seat"] == "You"
        client.cookies.clear()
        sign_in(client, "mallory@example.com")  # a stranger who has the id
        assert client.get("/api/games/legacy1").status_code == 404
        assert client.get("/api/games/legacy1/events").status_code == 404
        assert client.post("/api/games/legacy1/pause").status_code == 404
        with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws/games/legacy1") as ws:
            ws.receive_json()  # closed: not their game
        client.cookies.clear()
        sign_in(client)
        client.delete("/api/games/legacy1")


def test_resume_rebuilds_every_human_seat_of_a_table(tmp_path, monkeypatch):
    """Phase 5 (docs/save-resume.md): a table's guests come back on resume —
    their decks from the game dir, their names and people from game.created —
    and a guest can see and resume the paused game too."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    app = make_app()
    with TestClient(app) as client:
        guest = sign_in(client, "bob@example.com")
        d = _paused_game(tmp_path, "pod1", guests={"P2": guest, "P3": "someone-else"})
        # The guest sees their paused pod (not the owner, not the creator: a participant).
        info = client.get("/api/games/pod1").json()
        assert info["status"] == "paused" and info["my_seat"] == "P2"
        assert info["resume"] == {"state": "paused", "resumable": True, "reason": None, "why": info["resume"]["why"]}
        assert client.get("/api/games/pod1/events").status_code == 200
        # A stranger (not owner, creator or participant) sees nothing.
        sign_in(client, "eve@example.com")
        assert client.get("/api/games/pod1").status_code == 404
        assert client.post("/api/games/pod1/resume").status_code == 404
        sign_in(client, "bob@example.com")
        r = client.post("/api/games/pod1/resume")
        assert r.status_code == 200, r.text
        game = app.state.registry.get("pod1")
        assert game.human_seats == ["You", "P2", "P3"]
        # An owner-less record (from before owners were stamped) is the box owner's (#123).
        assert game.owner == OWNER_ID
        assert game.seat_people() == {"You": OWNER_ID, "P2": guest, "P3": "someone-else"}
        assert game.abandon_after == app.state.registry.abandon_after  # a table, not a solo game
        kw = game.driver.kw
        assert kw["guests"] == [
            {"person": guest, "name": "Guest P2", "dck": "1 Plains of P2\n", "deck_name": "P2's Deck"},
            {"person": "someone-else", "name": "Guest P3", "dck": "1 Plains of P3\n", "deck_name": "P3's Deck"},
        ]
        assert kw["resume_from"] == d / "server_game_events.1.jsonl"


def test_resume_waits_for_a_warming_engine_and_503s_for_a_dead_one(tmp_path, monkeypatch):
    """A board that picks itself up after a promotion (docs/game-runtime.md "A
    promotion parks live games") polls while the new box's engine boots: the
    resume holds for it like a game start, and only a box whose engine is
    genuinely down answers — with the reason, never a 500."""

    class FakeServer:
        running = True
        starting = True
        pool = None

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    _paused_game(tmp_path, "warm1")
    _paused_game(tmp_path, "warm2")
    _paused_game(tmp_path, "warm3")
    app = make_app(engine=True)  # "has an engine" — no lifespan, so a fake stands in for the JVM
    client = TestClient(app)
    sign_in(client)
    registry = app.state.registry

    def booted():
        time.sleep(0.5)
        FakeServer.starting = False

    try:
        registry.xmage_server = FakeServer()
        assert client.get("/api/status").json()["engine"] == "warming"
        threading.Thread(target=booted).start()
        t0 = time.time()
        r = client.post("/api/games/warm1/resume")
        assert r.status_code == 200, r.text
        assert time.time() - t0 >= 0.4  # it waited for the boot instead of bouncing

        # Two boards of one game recover through the same boot (each human
        # seat recovers on its own): one resumes, the one that wakes second
        # is told to rejoin — it does not start a second game over the first,
        # and the engine record is rotated aside once.
        FakeServer.starting = True
        codes: list[int] = []
        lock = threading.Lock()

        def seat():
            status = client.post("/api/games/warm3/resume").status_code
            with lock:
                codes.append(status)

        seats = [threading.Thread(target=seat) for _ in range(2)]
        for t in seats:
            t.start()
            time.sleep(0.1)
        threading.Thread(target=booted).start()
        for t in seats:
            t.join()
        assert sorted(codes) == [200, 409], codes
        assert [p.name for p in sorted((tmp_path / "warm3").glob("server_game_events*.jsonl"))] == [
            "server_game_events.1.jsonl"
        ]

        # No engine at all: the reason, not the registry's assertion as a 500.
        registry.xmage_server = None
        assert client.get("/api/status").json()["engine"] == "down"
        r = client.post("/api/games/warm2/resume")
        assert r.status_code == 503 and "engine is down" in r.json()["detail"]
    finally:
        registry.xmage_server = None


def test_resume_refuses_a_table_whose_guest_deck_is_gone(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    d = _paused_game(tmp_path, "pod2", guests={"P2": "g"})
    (d / "guest2.dck").unlink()
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        r = client.post("/api/games/pod2/resume")
        assert r.status_code == 500 and "guest deck for seat P2 is missing" in r.json()["detail"]


def _stream(game_dir):
    return [json.loads(line) for line in (game_dir / "events.jsonl").read_text().splitlines()]


def _parked(game_dir):
    """The last `game.parked`: a replay resume's own messages can still land
    after it (a flake on CI's runner read an `engine.message` as the park)."""
    return [e for e in _stream(game_dir) if e["type"] == "game.parked"][-1]


def test_shutdown_parks_the_games_it_can_and_says_so_first(tmp_path, monkeypatch):
    """A promotion replaces the machine (docs/game-runtime.md "A promotion
    parks live games"): on the way down every live game hears why on its own
    stream, then the resumable one is parked (no game.finished, the board
    picks it up again) and the one that could never be resumed ends with the
    reason. A game that already finished is still in the registry and is left
    exactly as it ended — nothing is appended after its game.finished."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    monkeypatch.setattr("fullpod_server.seat_engine.engine_pin", lambda: "abc")
    _paused_game(tmp_path, "park2", decisions=2)
    # A CPU game on its saved board: it parks, but only this engine pin can
    # resume it, and the line says so (#21).
    cpu = _paused_game(tmp_path, "cpu3", cpu=True, decisions=2)
    (cpu / "snapshot.bin").write_bytes(b"board")
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        assert client.post("/api/games/park2/resume").status_code == 200
        assert client.post("/api/games/cpu3/resume").status_code == 200
        # The scripted driver's game.created carries no seed, so this one can
        # never be resumed — the shutdown ends it instead of lying about it.
        unseeded = client.post("/api/games", json={}).json()["game_id"]
        # A third game played to the end: the registry keeps it (only abort
        # and pause drop a game), so the shutdown walks over it too.
        over_id = client.post("/api/games", json={}).json()["game_id"]
        with client.websocket_connect(f"/ws/games/{over_id}") as ws:
            for choice in ("yes", "p1"):
                req = recv_until(ws, "decision.requested")
                ws.send_text(
                    json.dumps({"type": "decision", "request_id": req["data"]["request_id"], "choice": choice})
                )
            recv_until(ws, "game.finished")
        for _ in range(200):
            if not app.state.registry.games[over_id].running:
                break
            time.sleep(0.02)
        assert not app.state.registry.games[over_id].running
        assert {g.game_id for g in app.state.registry.running()} == {"park2", "cpu3", unseeded}
        # What a promotion that moves the pin reads (#21): the replayable game
        # crosses it; the CPU's board and the unseeded game don't.
        status = client.get("/api/status").json()
        assert status["games_running"] == 3 and status["games_pin_bound"] == 2
        finished_before = _stream(tmp_path / over_id)
    # Leaving the block runs the lifespan's shutdown_all.
    parked = _stream(tmp_path / "park2")
    said = next(
        i for i, e in enumerate(parked) if e["type"] == "engine.message" and "Server update" in e["data"]["text"]
    )
    assert parked[said]["data"]["text"] == "Server update in progress — the game picks up where it left off."
    assert parked[said + 1]["type"] == "game.parked" and parked[said + 1]["data"]["reason"] == "Server restarting"
    on_board = _stream(tmp_path / "cpu3")
    said = next(
        i for i, e in enumerate(on_board) if e["type"] == "engine.message" and "Server update" in e["data"]["text"]
    )
    assert "unless the update changes the game engine" in on_board[said]["data"]["text"]
    assert on_board[said + 1]["type"] == "game.parked"
    assert not any(e["type"] == "game.finished" for e in parked)
    ended = _stream(tmp_path / unseeded)
    said = next(
        i for i, e in enumerate(ended) if e["type"] == "engine.message" and "Server update" in e["data"]["text"]
    )
    assert "ends here" in ended[said]["data"]["text"] and "seeded" in ended[said]["data"]["text"]
    over = next(e for e in ended[said:] if e["type"] == "game.finished")
    assert over["data"]["aborted"] and "couldn't be parked" in over["data"]["result"]
    assert not any(e["type"] == "game.parked" for e in ended)
    # The game that was already over hears nothing: no second ending, no
    # "picks up where it left off" after its own game.finished.
    assert _stream(tmp_path / over_id) == finished_before
    assert finished_before[-1]["type"] == "game.finished"


def test_pause_parks_a_resumable_game_and_leaves_one_that_is_not(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.game.engine_pin", lambda: "abc", raising=False)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        # The scripted driver's game.created has no seed → never resumable → pause = leave.
        gid = client.post("/api/games", json={}).json()["game_id"]
        r = client.post(f"/api/games/{gid}/pause").json()
        assert r["parked"] is False and "seeded" in r["why"]
        ev = client.get(f"/api/games/{gid}/events").json()["events"]
        assert any(e["type"] == "game.finished" and e["data"].get("aborted") for e in ev)
        assert client.get("/api/games").json()["games"][0]["resume"]["state"] == "ended"


def test_pause_parks_when_the_record_is_resumable(tmp_path, monkeypatch):
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    monkeypatch.setattr("fullpod_server.seat_engine.engine_pin", lambda: "abc")
    d = _paused_game(tmp_path, "park1", decisions=2)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        assert client.post("/api/games/park1/resume").status_code == 200
        r = client.post("/api/games/park1/pause").json()
        assert r == {"game_id": "park1", "parked": True, "why": r["why"]} and "Paused" in r["why"]
        ev = client.get("/api/games/park1/events").json()["events"]
        # Not `ev[-1]`: the resume's own engine.message can land after the park (#65).
        assert [e["type"] for e in ev if e["type"] in ("game.parked", "game.finished")] == ["game.parked"]
        row = {g["game_id"]: g for g in client.get("/api/games").json()["games"]}["park1"]
        assert row["resume"] == {"state": "paused", "resumable": True, "reason": None, "why": row["resume"]["why"]}
        assert (d / "events.jsonl").exists()


def test_a_resume_across_an_engine_pin_replays_and_drops_the_old_board(tmp_path, monkeypatch):
    """#21: a game saved on pin A resumes on pin B by replaying its record —
    the board names A's classes, so it is skipped and removed (the next
    resume would load it otherwise), and the driver is told the pin it comes
    from for `game.resumed`. A game whose board was its only route is refused
    with `engine_changed`."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "pin-B")
    d = _paused_game(tmp_path, "llm1", pin="pin-A", decisions=3)
    (d / "snapshot.bin").write_bytes(b"written on pin A")
    cpu = _paused_game(tmp_path, "cpu1", cpu=True, pin="pin-A", decisions=3)
    (cpu / "snapshot.bin").write_bytes(b"written on pin A")
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        row = client.get("/api/games/llm1").json()
        assert row["resume"]["resumable"] and "engine was updated" in row["resume"]["why"]
        r = client.post("/api/games/llm1/resume")
        assert r.status_code == 200, r.text
        assert r.json() == {"game_id": "llm1", "replaying": 3, "from_snapshot": False}
        kw = app.state.registry.get("llm1").driver.kw
        assert kw["resume_pin_from"] == "pin-A" and "snapshot_from" not in kw
        assert kw["resume_from"] == d / "server_game_events.1.jsonl"
        assert not (d / "snapshot.bin").exists()

        row = client.get("/api/games/cpu1").json()
        assert row["resume"]["reason"] == "engine_changed"
        r = client.post("/api/games/cpu1/resume")
        assert r.status_code == 409 and "engine that wrote it" in r.json()["detail"]
        assert (cpu / "snapshot.bin").exists()  # a refusal touches nothing


def test_a_cpu_game_resumes_from_its_saved_board(tmp_path, monkeypatch):
    """docs/save-resume.md "Snapshots": the engine's snapshot.bin makes a game
    with an XMage-AI seat resumable — the board is loaded, nothing is replayed."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    d = _paused_game(tmp_path, "cpu1", cpu=True, decisions=3)
    (d / "snapshot.bin").write_bytes(b"read by the engine, not here")
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        row = client.get("/api/games/cpu1").json()
        assert row["resume"]["resumable"] is True and "saved board" in row["resume"]["why"]
        r = client.post("/api/games/cpu1/resume")
        assert r.status_code == 200, r.text
        assert r.json() == {"game_id": "cpu1", "replaying": 0, "from_snapshot": True}
        kw = app.state.registry.get("cpu1").driver.kw
        assert kw["snapshot_from"] == d / "snapshot.bin" and "resume_from" not in kw
        assert kw["resume_total"] == 0 and kw["resume_seed"] == 77
        spec = kw["ai_decks"][0]
        assert spec["cpu"] is True and spec["was_cpu"] is True
        # The session before's record is rotated aside as for a replay: the
        # resumed game writes its own from the board on.
        assert (d / "server_game_events.1.jsonl").exists() and not (d / "server_game_events.jsonl").exists()


def test_the_cpus_seat_can_go_to_a_pilot_at_a_saved_board_resume(tmp_path, monkeypatch):
    """`?opponent=llm`: the CPU's seat is handed to an LLM pilot (the engine
    seats the pilot over the CPU's player, same id). Only for a game with an
    XMage-AI seat resumed from its board, and only with a provider."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    d = _paused_game(tmp_path, "cpu2", cpu=True)
    (d / "snapshot.bin").write_bytes(b"x")
    _paused_game(tmp_path, "ok3")
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        assert client.post("/api/games/cpu2/resume?opponent=cat").status_code == 422
        r = client.post("/api/games/ok3/resume?opponent=llm")
        assert r.status_code == 409 and "saved board" in r.json()["detail"]
        with monkeypatch.context() as m:
            m.setattr("fullpod_server.routes.games.llm_enabled", lambda: False)
            r = client.post("/api/games/cpu2/resume?opponent=llm")
            assert r.status_code == 409 and "no LLM provider" in r.json()["detail"]
        r = client.post("/api/games/cpu2/resume?opponent=llm")
        assert r.status_code == 200, r.text
        spec = app.state.registry.get("cpu2").driver.kw["ai_decks"][0]
        assert spec["cpu"] is False and spec["was_cpu"] is True


def test_a_swap_is_remembered_by_the_next_resume(tmp_path, monkeypatch):
    """The swap rides on game.resumed (`cpu_to_llm`), so the seat stays a
    pilot's when the game is parked and resumed again without the flag."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    d = _paused_game(tmp_path, "cpu3", cpu=True)
    (d / "snapshot.bin").write_bytes(b"x")
    with (d / "events.jsonl").open("a") as fh:
        resumed = {
            "seq": 20,
            "ts": 3.0,
            "type": "game.resumed",
            "data": {"from_snapshot": True, "cpu_to_llm": ["AI-1"]},
        }
        fh.write(json.dumps(resumed) + "\n")
        fh.write(json.dumps({"seq": 21, "ts": 3.1, "type": "game.parked", "data": {"reason": "Paused"}}) + "\n")
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        assert client.post("/api/games/cpu3/resume").status_code == 200
        spec = app.state.registry.get("cpu3").driver.kw["ai_decks"][0]
        assert spec["cpu"] is False and spec["was_cpu"] is True


def _make_public(d):
    """A parked game's record, made public (as a solo game is by default)."""
    events = [json.loads(line) for line in (d / "events.jsonl").read_text().splitlines()]
    events[0]["data"]["visibility"] = "public"
    (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))


def test_only_a_games_own_people_resume_it(tmp_path, monkeypatch):
    """#109: a public game is there to be watched, not restarted. A stranger
    who can read it gets the 404 a private game gives them — so they can't
    take a box's slots on someone else's account either — while the owner,
    the creator and a seated guest resume as before."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    app = make_app()
    with TestClient(app) as client:
        app.state.services.user_max_games = 1
        creator = sign_in(client, "resume-creator@example.com")
        guest = sign_in(client, "resume-guest@example.com")
        for gid in ("pub-a", "pub-b", "pub-c", "pub-d"):
            d = _paused_game(tmp_path, gid, cpu=True, owner=creator, guests={"P2": guest})
            (d / "snapshot.bin").write_bytes(b"x")
            _make_public(d)
        index_games(client)
        sign_in(client, "resume-stranger@example.com")
        assert client.get("/api/games/pub-a").status_code == 200  # readable: it's public
        for gid in ("pub-a", "pub-b"):
            r = client.post(f"/api/games/{gid}/resume")
            assert r.status_code == 404 and r.json()["detail"] == "unknown game"
            assert client.post(f"/api/games/{gid}/resume?opponent=llm").status_code == 404
        assert app.state.registry.running() == []
        sign_in(client, "resume-creator@example.com")
        assert client.post("/api/games/pub-a/resume").status_code == 200
        sign_in(client, "resume-guest@example.com")
        assert client.post("/api/games/pub-b/resume").status_code == 200
        sign_in(client)  # the owner
        assert client.post("/api/games/pub-c/resume").status_code == 200
        assert {g.game_id: g.owner for g in app.state.registry.running()} == {
            "pub-a": creator,
            "pub-b": creator,
            "pub-c": creator,
        }


def test_a_resumed_games_llm_seats_are_gated_on_the_creators_account(tmp_path, monkeypatch):
    """#109: a resume that seats an LLM pilot — `?opponent=llm`, or a record
    whose AI seat already was one — passes the gates a new game does
    (`require_llm`, `check_budget` per LLM seat), on the account that pays:
    the creator's. Only the creator may hand the CPU's seat to a pilot, and
    `llm_owner_only` holds for a resume as for a new game."""
    from fullpod_server.credits import credits
    from fullpod_server.flags import FlagStore

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    monkeypatch.setenv("FULLPOD_SIGNUP_CREDIT_USD", "0")
    monkeypatch.setenv("FULLPOD_MONTHLY_CREDIT_USD", "0")
    app = make_app()
    with TestClient(app) as client:
        creator = sign_in(client, "llm-resume-creator@example.com")
        guest = sign_in(client, "llm-resume-guest@example.com")
        for gid in ("cpu-pod", "cpu-pod2"):
            d = _paused_game(tmp_path, gid, cpu=True, owner=creator, guests={"P2": guest})
            (d / "snapshot.bin").write_bytes(b"x")
        _paused_game(tmp_path, "llm-pod", owner=creator, guests={"P2": guest})  # AI-1 is an LLM seat

        # No credit on the creator's account: neither the creator nor a guest
        # can start the LLM seat; the CPU-only resume needs none.
        sign_in(client, "llm-resume-creator@example.com")
        r = client.post("/api/games/cpu-pod/resume?opponent=llm")
        assert r.status_code == 403 and "credit or a paid plan" in r.json()["detail"]
        sign_in(client, "llm-resume-guest@example.com")
        r = client.post("/api/games/llm-pod/resume")
        assert r.status_code == 403 and "credit or a paid plan" in r.json()["detail"]
        assert app.state.registry.running() == []

        # A guest may not hand the creator's CPU seat to a pilot, credit or not.
        credits().grant(creator, 1.0, by="test")
        credits().grant(guest, 1.0, by="test")
        r = client.post("/api/games/cpu-pod/resume?opponent=llm")
        assert r.status_code == 403 and "only the player who started" in r.json()["detail"]
        # With credit on the creator's account, the guest picks the pod back up
        # (after a promotion, say); the game, and its spend, stay the creator's.
        assert client.post("/api/games/llm-pod/resume").status_code == 200
        live = app.state.registry.get("llm-pod")
        assert live.owner == creator and live.driver.kw["ai_decks"][0]["cpu"] is False

        # The owner-only switch: a friend's resume seats no pilot, their own
        # game or not; the CPU-only resume still works.
        FlagStore().set("llm_owner_only", True, by="test")
        try:
            sign_in(client, "llm-resume-creator@example.com")
            r = client.post("/api/games/cpu-pod2/resume?opponent=llm")
            assert r.status_code == 403 and "switched off" in r.json()["detail"]
            assert client.post("/api/games/cpu-pod2/resume").status_code == 200
            assert app.state.registry.get("cpu-pod2").driver.kw["ai_decks"][0]["cpu"] is True
        finally:
            FlagStore().set("llm_owner_only", False, by="test")


def test_a_resume_is_priced_per_llm_seat_on_the_creators_balance(tmp_path, monkeypatch):
    """#109: what an empty balance can't start as a new game it can't restart
    by resuming a parked one either — 402 before anything runs, the same
    `check_budget` a new game takes."""
    from fullpod_server.auth import UserStore
    from fullpod_server.credits import credits

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    monkeypatch.setenv("FULLPOD_SIGNUP_CREDIT_USD", "0")
    monkeypatch.setenv("FULLPOD_MONTHLY_CREDIT_USD", "0")
    app = make_app()
    with TestClient(app) as client:
        payer = sign_in(client, "llm-resume-pro@example.com")
        UserStore().set_plan(payer, "pro")  # LLM features by plan, and no credit behind them
        _paused_game(tmp_path, "pro-llm", owner=payer)
        r = client.post("/api/games/pro-llm/resume")
        assert r.status_code == 402 and "Not enough credit" in r.json()["detail"]
        assert app.state.registry.running() == []
        credits().grant(payer, 1.0, by="test")
        assert client.post("/api/games/pro-llm/resume").status_code == 200


def test_a_resume_that_hands_a_seat_to_a_pilot_pays_for_and_counts_its_plan(tmp_path, monkeypatch):
    """#125: the CPU's seat handed to an LLM pilot at a resume has no plan on
    the record, so the driver writes one for its list: priced on top of the
    seat (402) and counted as one of the creator's hourly generations (429),
    as a new game's is. A seat whose plan is on the record is neither."""
    from fullpod_server.auth import UserStore
    from fullpod_server.credits import credits

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    monkeypatch.setenv("FULLPOD_SIGNUP_CREDIT_USD", "0")
    monkeypatch.setenv("FULLPOD_MONTHLY_CREDIT_USD", "0")
    app = make_app()
    with TestClient(app) as client:
        creator = sign_in(client, "plan-resume@example.com")
        UserStore().set_plan(creator, "pro")
        app.state.services.user_generations_per_hour = 1
        for gid in ("cpu-a", "cpu-b"):
            d = _paused_game(tmp_path, gid, cpu=True, owner=creator)
            (d / "snapshot.bin").write_bytes(b"x")
        d = _paused_game(tmp_path, "cpu-planned", cpu=True, owner=creator, gameplan=("reg1", "## Plan", "h"))
        (d / "snapshot.bin").write_bytes(b"x")

        credits().grant(creator, 0.06, by="owner")  # the seat, not its plan
        r = client.post("/api/games/cpu-a/resume?opponent=llm")
        assert r.status_code == 402 and "Not enough credit" in r.json()["detail"]
        assert client.post("/api/games/cpu-planned/resume?opponent=llm").status_code == 200

        credits().grant(creator, 1.0, by="owner")
        assert client.post("/api/games/cpu-a/resume?opponent=llm").status_code == 200
        r = client.post("/api/games/cpu-b/resume?opponent=llm")
        assert r.status_code == 429 and "gameplans in an hour" in r.json()["detail"]
        # The CPU keeps its seat for free.
        assert client.post("/api/games/cpu-b/resume").status_code == 200


def test_a_refused_llm_resume_reads_no_record(tmp_path, monkeypatch):
    """#134: counting the gameplans a resume would generate reads the whole
    record (`plans_on_resume`), and it ran before every refusal: one account
    asking `?opponent=llm` of its own large paused game over and over made
    each 409 a whole-record read. Every refusal that needs no record now
    comes first — no provider, not the creator, no LLM access, no credit,
    no room, the hourly resume limit — and only a resume that will go ahead
    counts its plans."""
    from fullpod_server.auth import UserStore
    from fullpod_server.credits import credits

    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    monkeypatch.setattr("fullpod_server.routes.games.RESUMES_PER_HOUR", 1)
    monkeypatch.setenv("FULLPOD_SIGNUP_CREDIT_USD", "0")
    monkeypatch.setenv("FULLPOD_MONTHLY_CREDIT_USD", "0")
    app = make_app()
    reads = []
    real = app.state.registry.plans_on_resume
    monkeypatch.setattr(app.state.registry, "plans_on_resume", lambda *a, **k: reads.append(a) or real(*a, **k))
    with TestClient(app) as client:
        creator = sign_in(client, "refused-resume-creator@example.com")
        guest = sign_in(client, "refused-resume-guest@example.com")
        for gid in ("cpu-big", "cpu-two"):
            d = _paused_game(tmp_path, gid, cpu=True, owner=creator, guests={"P2": guest})
            (d / "snapshot.bin").write_bytes(b"x")

        sign_in(client, "refused-resume-creator@example.com")
        with monkeypatch.context() as m:
            m.setattr("fullpod_server.routes.games.llm_enabled", lambda: False)
            r = client.post("/api/games/cpu-big/resume?opponent=llm")
            assert r.status_code == 409 and "no LLM provider" in r.json()["detail"]
        r = client.post("/api/games/cpu-big/resume?opponent=llm")  # a free account, no credit
        assert r.status_code == 403 and "credit or a paid plan" in r.json()["detail"]
        UserStore().set_plan(creator, "pro")
        r = client.post("/api/games/cpu-big/resume?opponent=llm")  # the plan, but no balance
        assert r.status_code == 402 and "Not enough credit" in r.json()["detail"]
        sign_in(client, "refused-resume-guest@example.com")
        r = client.post("/api/games/cpu-big/resume?opponent=llm")
        assert r.status_code == 403 and "only the player who started" in r.json()["detail"]
        sign_in(client, "refused-resume-creator@example.com")
        credits().grant(creator, 5.0, by="owner")
        app.state.services.user_max_games = 1
        assert client.post("/api/games/cpu-two/resume").status_code == 200  # the hour's one resume
        r = client.post("/api/games/cpu-big/resume?opponent=llm")
        assert r.status_code == 429 and "games running" in r.json()["detail"]
        app.state.services.user_max_games = 0
        r = client.post("/api/games/cpu-big/resume?opponent=llm")
        assert r.status_code == 429 and "resumes this hour" in r.json()["detail"]
        assert reads == []
        # One that goes ahead counts its plans, once.
        monkeypatch.setattr("fullpod_server.routes.games.RESUMES_PER_HOUR", 5)
        assert client.post("/api/games/cpu-big/resume?opponent=llm").status_code == 200
        assert reads == [("cpu-big", "llm")]


# ---- every game keeps a saved board (#25, docs/save-resume.md "Snapshots") ----


def _saying(saved):
    """A driver's `saved_board`: what the engine's `snapshot` status said."""

    async def saved_board():
        return saved

    return saved_board


def test_a_park_says_which_board_it_left(tmp_path, monkeypatch):
    """`game.parked.saved` is the engine's word on the board a resume will
    load ({seq, turn, bytes, answers_since}); History reads the turn off it
    ("Resume · turn 7"), and a resume clears it."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    monkeypatch.setattr("fullpod_server.seat_engine.engine_pin", lambda: "abc")
    d = _paused_game(tmp_path, "llm1", decisions=2)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        assert client.post("/api/games/llm1/resume").json()["from_snapshot"] is False  # no board yet: replayed
        saved = {"seq": 812, "turn": 7, "bytes": 300_000, "answers_since": 2}
        app.state.registry.get("llm1").driver.saved_board = _saying(saved)
        (d / "snapshot.bin").write_bytes(b"the engine wrote it")
        assert client.post("/api/games/llm1/pause").json()["parked"] is True
        parked = _parked(d)
        assert parked["data"]["saved"] == saved
        row = {g["game_id"]: g for g in client.get("/api/games").json()["games"]}["llm1"]
        assert row["saved"] == saved and row["snapshot"] is True and row["snapshot_resumes"] == 0
        assert row["resume"]["resumable"] and "saved board" in row["resume"]["why"]


def test_a_board_that_wrote_nothing_since_its_resume_keeps_what_the_last_park_said(tmp_path, monkeypatch):
    """Resumed from the board and parked again before the engine wrote a new
    one: the engine has no status this session, the file is the same one, so
    the park repeats the turn and size the park before gave (not its
    `answers_since`, which counted another record)."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    monkeypatch.setattr("fullpod_server.seat_engine.engine_pin", lambda: "abc")
    d = _paused_game(tmp_path, "llm2", decisions=2)
    (d / "snapshot.bin").write_bytes(b"x")
    with (d / "events.jsonl").open("a") as fh:
        before = {"seq": 30, "turn": 4, "bytes": 1234, "answers_since": 5}
        fh.write(json.dumps({"seq": 21, "ts": 3.1, "type": "game.parked", "data": {"reason": "P", "saved": before}}))
        fh.write("\n")
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        assert client.post("/api/games/llm2/resume").json()["from_snapshot"] is True
        app.state.registry.get("llm2").driver.saved_board = _saying(None)
        assert client.post("/api/games/llm2/pause").json()["parked"] is True
        assert _parked(d)["data"]["saved"] == {"seq": 30, "turn": 4, "bytes": 1234}


def test_a_park_with_no_board_on_disk_says_nothing_about_one(tmp_path, monkeypatch):
    """No snapshot.bin (the engine never held a question long enough to write
    one): no `saved`, and the resume replays the record."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    monkeypatch.setattr("fullpod_server.seat_engine.engine_pin", lambda: "abc")
    d = _paused_game(tmp_path, "llm3", decisions=2)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        client.post("/api/games/llm3/resume")
        app.state.registry.get("llm3").driver.saved_board = _saying({"seq": 9, "turn": 1, "bytes": 5})
        assert client.post("/api/games/llm3/pause").json()["parked"] is True
        assert "saved" not in _parked(d)["data"]
        assert {g["game_id"]: g for g in client.get("/api/games").json()["games"]}["llm3"]["saved"] is None


def test_the_shutdown_park_says_which_board_it_left(tmp_path, monkeypatch):
    """A promotion parks through the same `pause`, so its `game.parked` carries
    `saved` too: the status is asked before the driver's `end_game`."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    monkeypatch.setattr("fullpod_server.seat_engine.engine_pin", lambda: "abc")
    d = _paused_game(tmp_path, "llm4", decisions=2)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        client.post("/api/games/llm4/resume")
        (d / "snapshot.bin").write_bytes(b"x")
        app.state.registry.get("llm4").driver.saved_board = _saying({"seq": 50, "turn": 5, "bytes": 77})
    parked = _parked(d)
    assert parked["data"]["reason"] == "Server restarting"
    assert parked["data"]["saved"] == {"seq": 50, "turn": 5, "bytes": 77}


def test_a_game_resumed_from_a_board_that_is_gone_is_not_replayed(tmp_path, monkeypatch):
    """A saved-board session's record starts at the board, so replaying it
    from the seed would be a different game: once the file is gone the game
    is read-only (`board_lost`) rather than resumed wrong."""
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    d = _paused_game(tmp_path, "llm5", decisions=2)
    with (d / "events.jsonl").open("a") as fh:
        fh.write(json.dumps({"seq": 20, "ts": 3.0, "type": "game.resumed", "data": {"from_snapshot": True}}) + "\n")
        fh.write(json.dumps({"seq": 21, "ts": 3.1, "type": "game.parked", "data": {"reason": "Paused"}}) + "\n")
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        row = client.get("/api/games/llm5").json()
        assert row["resume"]["resumable"] is False and row["resume"]["reason"] == "board_lost"
        r = client.post("/api/games/llm5/resume")
        assert r.status_code == 409 and "saved board" in r.json()["detail"]


def test_a_solo_game_parks_ten_minutes_after_its_last_socket_closes(tmp_path, monkeypatch):
    """Owner decision 2026-10-01 (#25): the solo window is 10 minutes, down
    from an hour, and it runs from the moment the last socket closed — a
    game with its person connected never parks, however long it sits."""
    import time

    from fullpod_server.game import GameRegistry

    monkeypatch.delenv("FULLPOD_ABANDON_SOLO_S", raising=False)
    assert GameRegistry.__dataclass_fields__["abandon_after_solo"].default == 600.0
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path)
    monkeypatch.setattr("fullpod_server.app.engine_pin", lambda: "abc")
    monkeypatch.setattr("fullpod_server.seat_engine.engine_pin", lambda: "abc")
    d = _paused_game(tmp_path, "solo1", decisions=2)
    app = make_app()
    with TestClient(app) as client:
        sign_in(client)
        assert app.state.registry.abandon_after_solo == 600.0
        app.state.registry.abandon_after_solo = 0.5  # the same rule, at test speed
        client.post("/api/games/solo1/resume")
        game = app.state.registry.get("solo1")
        assert game.solo and game.abandon_after == 0.5
        with client.websocket_connect("/ws/games/solo1") as ws:
            recv_until(ws, "decision.requested")
            time.sleep(1.2)  # past the window, but connected: nothing happens
            assert app.state.registry.get("solo1") is game
        # `pause` lets go of the game before the driver's cleanup and the
        # game.parked line, so wait for the line, not for the registry.
        for _ in range(100):
            if any(e["type"] == "game.parked" for e in _stream(d)):
                break
            time.sleep(0.05)
        assert app.state.registry.get("solo1") is None
        assert _parked(d)["data"]["reason"] == "Paused — nobody came back"


# ---- an AI opponent plays one of your own decks (docs/ai-opponents.md) ----

MY_LIST = "1 Sol Ring\n1 Lightning Bolt\n\n1 Dauthi Voidwalker"


def _spec_of(client, game_id: str) -> dict:
    """The first AI seat's deck as the driver was handed it."""
    return client.app.state.registry.get(game_id).driver.kw["ai_decks"][0]


def test_an_ai_opponent_can_play_one_of_your_decks(client):
    """`opponents[].deck_id` seats an AI on one of the caller's decks: the same
    checks as your own seat, the list as the engine takes it, the deck's id as
    provenance — and the plan the deck carries, which wins over the cache the
    way a golden deck's does."""
    mine = client.post("/api/decks", json={"paste": MY_LIST, "name": "Mine"}).json()["deck_id"]
    r = client.post("/api/games", json={"opponents": [{"deck_id": mine, "cpu": True}]})
    assert r.status_code == 200, r.text
    assert r.json()["ai_decks"] == ["Mine"]
    spec = _spec_of(client, r.json()["game_id"])
    assert spec["deck_id"] == mine and spec["name"] == "Mine" and spec["cpu"] is True
    assert any(ln.startswith("SB: 1 ") and ln.endswith("Dauthi Voidwalker") for ln in spec["cards"])
    assert not any(ln.startswith("NAME:") for ln in spec["cards"])
    assert "gameplan" not in spec  # none written: the seat generates one as before

    # The mirror: your deck in both seats.
    mirror = client.post("/api/games", json={"seat": {"deck_id": mine}, "opponents": [{"deck_id": mine, "cpu": True}]})
    assert mirror.status_code == 200, mirror.text

    # A written plan travels with the deck into the seat.
    plan = "## Deck identity\nPlay Dauthi on two and never block."
    client.post("/api/decks", json={"deck_id": mine, "paste": MY_LIST, "name": "Mine", "gameplan": plan})
    r = client.post("/api/games", json={"opponents": [{"deck_id": mine, "cpu": True}]})
    spec = _spec_of(client, r.json()["game_id"])
    assert spec["gameplan"] == plan and spec["gameplan_hash"]

    # One deck per opponent, and only yours.
    assert client.post("/api/games", json={"opponents": [{"deck_id": mine, "precon_id": "x"}]}).status_code == 422
    sign_in(client, "friend@example.com")
    assert client.post("/api/games", json={"opponents": [{"deck_id": mine, "cpu": True}]}).status_code == 404


def test_an_opponents_deck_is_refused_the_way_your_own_seat_is(client):
    """The opponent's deck goes through the seat's checks: no commander, an
    unknown name — a 422 with the same words, not an engine crash mid-launch."""
    none = client.post(
        "/api/decks", json={"name": "No commander", "commanders": [], "mainboard": [{"name": "Sol Ring", "count": 1}]}
    ).json()["deck_id"]
    r = client.post("/api/games", json={"opponents": [{"deck_id": none, "cpu": True}]})
    assert r.status_code == 422 and "no commander" in r.json()["detail"].lower()
    typo = client.post(
        "/api/decks", json={"paste": "1 Sol Ring\n1 Widow-Making Assassin\n\n1 Dauthi Voidwalker"}
    ).json()
    r = client.post("/api/games", json={"opponents": [{"deck_id": typo["deck_id"], "cpu": True}]})
    assert r.status_code == 422 and "Widow-Making Assassin" in r.json()["detail"]
    theirs = client.post("/api/games", json={"seat": {"deck_id": typo["deck_id"]}})
    assert theirs.json()["detail"] == r.json()["detail"]


def test_a_gameplan_is_a_field_on_your_deck(client):
    """`POST /api/decks {gameplan}` (docs/decks.md "Gameplan"): saved with the
    deck and keyed to the list it was written for; a save that doesn't carry
    it keeps it; the same text over a changed list keeps its key, so the
    builder can say the plan is for an earlier version; "" clears; a novel is
    refused."""
    plan = "## Deck identity\nAggro.\n## Don'ts\nDon't block."
    d = client.post("/api/decks", json={"paste": MY_LIST, "name": "Mine", "gameplan": plan}).json()
    assert d["gameplan"] == plan and d["gameplan_hash"] == d["list_hash"] and d["list_hash"]
    deck_id = d["deck_id"]

    # A re-import without the field keeps the plan and its key.
    kept = client.post("/api/decks", json={"deck_id": deck_id, "paste": MY_LIST, "name": "Mine"}).json()
    assert kept["gameplan"] == plan and kept["gameplan_hash"] == d["gameplan_hash"]

    # The list changes, the words don't: the plan is now for an earlier list.
    stale = client.post(
        "/api/decks",
        json={"deck_id": deck_id, "paste": "1 Sol Ring\n\n1 Dauthi Voidwalker", "name": "Mine", "gameplan": plan},
    ).json()
    assert stale["gameplan_hash"] == d["gameplan_hash"] != stale["list_hash"]
    assert client.get(f"/api/decks/{deck_id}").json()["gameplan_hash"] == d["gameplan_hash"]

    # New words are for the list as it stands.
    rekeyed = client.post(
        "/api/decks",
        json={
            "deck_id": deck_id,
            "paste": "1 Sol Ring\n\n1 Dauthi Voidwalker",
            "name": "Mine",
            "gameplan": plan + "\nHold Sol Ring.",
        },
    ).json()
    assert rekeyed["gameplan_hash"] == rekeyed["list_hash"] != d["gameplan_hash"]

    cleared = client.post(
        "/api/decks", json={"deck_id": deck_id, "paste": MY_LIST, "name": "Mine", "gameplan": ""}
    ).json()
    assert cleared["gameplan"] == "" and cleared["gameplan_hash"] == ""

    from fullpod_server.gameplan import MAX_PLAN_CHARS

    too_long = client.post("/api/decks", json={"paste": MY_LIST, "gameplan": "x" * (MAX_PLAN_CHARS + 1)})
    assert too_long.status_code == 422


def test_generate_writes_the_models_plan_onto_your_deck(client, monkeypatch):
    """`POST /api/decks/{id}/gameplan`: the same call and cache a seat uses —
    one `gameplan`-tier call for a new list, none for a list that has one —
    written onto the deck, keyed to the list, the player's to edit from there."""
    from helpers import FakeProvider

    from fullpod_server import llm
    from fullpod_server.gameplan import SECTIONS

    full_plan = "\n".join(f"## {s}\ntext" for s in SECTIONS)
    fake = FakeProvider([full_plan, full_plan])
    monkeypatch.setattr(llm, "_all", lambda: [fake])

    deck_id = client.post("/api/decks", json={"paste": MY_LIST, "name": "Mine"}).json()["deck_id"]
    r = client.post(f"/api/decks/{deck_id}/gameplan")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["cached"] is False and d["gameplan"] == full_plan and d["gameplan_hash"] == d["list_hash"]
    assert len(fake.calls) == 1 and fake.calls[0]["tier"] == "gameplan"
    # The model is told which card leads the deck (#98), not left to guess it
    # from a hundred lines.
    assert "\nCommander: Dauthi Voidwalker\n" in fake.calls[0]["user"]
    assert "- 1x Dauthi Voidwalker — Creature — Dauthi Rogue [COMMANDER]" in fake.calls[0]["user"]
    assert client.get(f"/api/decks/{deck_id}").json()["gameplan"] == full_plan  # persisted

    # The same list again is the cache: no call, and the plan replaces an edit.
    client.post("/api/decks", json={"deck_id": deck_id, "paste": MY_LIST, "name": "Mine", "gameplan": "my words"})
    again = client.post(f"/api/decks/{deck_id}/gameplan").json()
    assert again["cached"] is True and again["gameplan"] == full_plan and len(fake.calls) == 1

    # A seat given this deck plays the written plan and generates nothing.
    r = client.post("/api/games", json={"opponents": [{"deck_id": deck_id, "cpu": True}]})
    assert _spec_of(client, r.json()["game_id"])["gameplan"] == full_plan

    # No commander: nothing to plan for. Someone else's deck: not yours.
    none = client.post(
        "/api/decks", json={"name": "No commander", "commanders": [], "mainboard": [{"name": "Sol Ring", "count": 1}]}
    ).json()["deck_id"]
    assert client.post(f"/api/decks/{none}/gameplan").status_code == 422
    sign_in(client, "friend@example.com")
    assert client.post(f"/api/decks/{deck_id}/gameplan").status_code == 404
    assert len(fake.calls) == 1


def test_a_persons_own_model_calls_are_counted_by_the_hour(client, monkeypatch):
    """docs/credits.md "How often": a person's own gameplan calls past the
    hourly count are a 429 with the sentence; a list already planned is free
    and doesn't count; each kind is its own count; the owner is exempt."""
    from helpers import FakeProvider

    from fullpod_server import llm
    from fullpod_server.auth import Identity, UserStore
    from fullpod_server.gameplan import SECTIONS

    full_plan = "\n".join(f"## {s}\ntext" for s in SECTIONS)
    fake = FakeProvider([full_plan] * 4)
    monkeypatch.setattr(llm, "_all", lambda: [fake])
    svc = client.app.state.services
    svc.user_generations_per_hour = 2
    lists = [f"1 Sol Ring\n1 {c}\n\n1 Dauthi Voidwalker" for c in ("Lightning Bolt", "Shock", "Duress")]

    bob = sign_in(client, "bob@example.com")
    UserStore().set_plan(bob, "pro")
    ids = [client.post("/api/decks", json={"paste": p, "name": "Mine"}).json()["deck_id"] for p in lists]
    assert client.post(f"/api/decks/{ids[0]}/gameplan").status_code == 200
    assert client.post(f"/api/decks/{ids[1]}/gameplan").status_code == 200
    r = client.post(f"/api/decks/{ids[2]}/gameplan")
    assert r.status_code == 429 and "gameplans in an hour" in r.json()["detail"]
    assert len(fake.calls) == 2
    # A list already planned is the cache: no call, not counted, not refused.
    assert client.post(f"/api/decks/{ids[0]}/gameplan").json()["cached"] is True
    # Another kind has its own count: a review or a strengthen pass still has room.
    bob_ident = Identity(user_id=bob, name="", role="friend")
    svc.require_generation_room(bob_ident, "review")
    svc.require_generation_room(bob_ident, "strengthen")

    # The owner is exempt.
    sign_in(client)
    mine = client.post("/api/decks", json={"paste": lists[2], "name": "Mine"}).json()["deck_id"]
    assert client.post(f"/api/decks/{mine}/gameplan").status_code == 200
    assert len(fake.calls) == 3


def test_an_llm_seat_on_your_own_deck_pays_for_and_counts_its_plan(client, monkeypatch, tmp_path):
    """#125: an LLM opponent on one of your own decks with no plan written or
    cached makes the driver generate one. That call is the game's: the route
    prices it on top of the seat (402) and counts it as one of your hourly
    generations (429), as the deckbuilder's gameplan button does, and the
    driver charges it to you under the game's reservation. A seat whose plan
    comes with it — a precon's reviewed plan, one you wrote — is neither
    priced nor counted, and the owner is capped by neither."""
    import asyncio

    from helpers import FakeProvider

    from fullpod_server import llm
    from fullpod_server import xmage_game as xg
    from fullpod_server.auth import UserStore
    from fullpod_server.credits import credits
    from fullpod_server.decisions import DecisionRouter
    from fullpod_server.events import EventStream
    from fullpod_server.gameplan import SECTIONS
    from fullpod_server.seats import AISeat
    from fullpod_server.usage import ledger

    # The ledgers on this test's database (the fixture's), not an earlier test's.
    monkeypatch.setattr("fullpod_server.credits._CREDITS", None)
    monkeypatch.setattr("fullpod_server.usage._LEDGER", None)
    monkeypatch.setenv("FULLPOD_SIGNUP_CREDIT_USD", "0")
    monkeypatch.setenv("FULLPOD_MONTHLY_CREDIT_USD", "0")
    full_plan = "\n".join(f"## {s}\ntext" for s in SECTIONS)
    fake = FakeProvider([full_plan] * 4, usd=0.04)
    monkeypatch.setattr(llm, "_all", lambda: [fake])
    svc = client.app.state.services
    svc.user_generations_per_hour = 1

    def game(opponent: dict):
        return client.post("/api/games", json={"opponents": [{**opponent, "cpu": False}]})

    bob = sign_in(client, "bob@example.com")
    UserStore().set_plan(bob, "pro")
    other_list = "2 Sol Ring\n1 Lightning Bolt\n\n1 Dauthi Voidwalker"
    mine = client.post("/api/decks", json={"paste": MY_LIST, "name": "Mine"}).json()["deck_id"]
    other = client.post("/api/decks", json={"paste": other_list, "name": "Other"}).json()["deck_id"]
    # One seat's hold ($0.06) is not enough for the seat and its plan.
    credits().grant(bob, 0.06, by="owner")
    r = game({"deck_id": mine})
    assert r.status_code == 402 and "Not enough credit" in r.json()["detail"]
    # A precon carries its reviewed plan: the seat alone, no count.
    precon = next(p for p in svc.precons.ids() if svc.precons.get(p, svc.cards.get).get("gameplan"))
    assert game({"precon_id": precon}).status_code == 200

    credits().grant(bob, 1.0, by="owner")
    r = game({"deck_id": mine})
    assert r.status_code == 200, r.text
    # The hour's one generation is spent: another new plan is refused.
    r = game({"deck_id": other})
    assert r.status_code == 429 and "gameplans in an hour" in r.json()["detail"]
    # A plan written onto the deck travels with the seat: nothing to generate.
    client.post("/api/decks", json={"deck_id": other, "paste": other_list, "name": "Other", "gameplan": full_plan})
    assert game({"deck_id": other}).status_code == 200

    # The driver's miss is bob's: charged, under the game's id, on his caps.
    gid = client.post("/api/games", json={"opponents": [{"deck_id": mine, "cpu": True}]}).json()["game_id"]
    spec = {**_spec_of(client, gid), "cpu": False}
    gdir = tmp_path / gid
    gdir.mkdir()
    stream = EventStream(jsonl_path=gdir / "events.jsonl")
    driver = xg.XMageGame(stream, DecisionRouter(stream=stream), gdir, card_index=svc.cards, owner=bob)
    (gdir / "ai1.dck").write_text("\n".join(spec["cards"]) + "\n")
    before = credits().balance_usd(bob)
    seat = AISeat(seat="AI-1", user="AI1-x", deck=spec, dck=gdir / "ai1.dck", label="Mine")
    asyncio.run(driver._prepare_gameplan(seat))
    rows = [x for x in ledger().rows() if x.get("kind") == "gameplan" and x.get("game_id") == gid]
    assert [x["user"] for x in rows] == [bob]
    assert credits().balance_usd(bob) < before
    assert ledger().user_summary(bob)["today_usd"] > 0
    # Now cached: the same list is free and uncounted.
    assert game({"deck_id": mine}).status_code == 200

    # The owner: no balance to cover, no hourly count.
    sign_in(client)
    theirs_list = "3 Sol Ring\n1 Lightning Bolt\n\n1 Dauthi Voidwalker"
    theirs = client.post("/api/decks", json={"paste": theirs_list, "name": "T"}).json()["deck_id"]
    assert game({"deck_id": theirs}).status_code == 200
    assert game({"deck_id": theirs}).status_code == 200


def test_cloning_a_golden_deck_brings_its_reviewed_plan(client, tmp_path):
    """The copy of a golden deck carries the plan a person reviewed, keyed to
    that list, so it plays as the opponent's with the plan until rewritten."""
    slug = _golden_deck(client, tmp_path)
    rec = client.get(f"/api/ai-decks/{slug}").json()
    clone = client.post("/api/decks", json={"ai_deck_id": slug, "name": "Dauthi Dash (copy)"}).json()
    assert clone["gameplan"] == rec["gameplan"] and clone["gameplan_hash"] == rec["gameplan_hash"]


def test_usage_summary_is_the_owners_alone(client):
    """The box's LLM ledger (everyone's spend, providers, the credit
    liability, the budget) is not any signed-in account's to read; an account
    reads its own balance from `/api/me/credits`."""
    from fullpod_server.usage import ledger

    c = client
    ledger().record("pilot", "claude-haiku-4-5", input_tokens=10, output_tokens=10, user="owner")
    sign_in(c, "carol@example.com")
    r = c.get("/api/usage")
    assert r.status_code == 403 and "by_user" not in r.text
    assert c.get("/api/me/credits").status_code == 200
    sign_in(c)  # the owner
    assert "by_user" in c.get("/api/usage").json()


# ---- request size (#118) ----

SCRYFALL = "https://cards.scryfall.io/normal/front/6/a/6ad8011d-3471-4369-9d68-b264cc027487.jpg?1562550085"


def _full_line(i: int) -> dict:
    return {
        "name": f"A Card With A Long Enough Name Number {i:03d}",
        "count": 1,
        "set_code": "cmm",
        "collector_number": f"{i}★",
        "image": SCRYFALL,
        "image_small": SCRYFALL.replace("normal", "small"),
        "tags": ["ramp", "card draw", "removal", "cut?", "win condition"],
    }


def test_the_largest_real_bodies_still_save(client):
    """What the product really sends at its largest goes through: a builder
    save of a full deck with a full considering list, every line with its
    printing and tags, and a gameplan at its cap; a 100-card Moxfield export
    with set codes and categories, pasted; a problem report with a full
    console tail."""
    from fullpod_server.body_limit import MAX_BODY_BYTES
    from fullpod_server.gameplan import MAX_PLAN_CHARS

    built = {
        "name": "A deck name that is long enough to be annoying, as some are",
        "commanders": [_full_line(900), _full_line(901)],
        "mainboard": [_full_line(i) for i in range(98)],
        "considering": [_full_line(i) for i in range(100, 200)],
        "gameplan": "Ramp early, then win. " * (MAX_PLAN_CHARS // 22),
    }
    size = len(json.dumps(built).encode())
    assert size > 100_000 and size < MAX_BODY_BYTES // 2  # well under the cap, with room to grow
    r = client.post("/api/decks", json=built)
    assert r.status_code == 200, r.text[:300]
    assert len(r.json()["mainboard"]) == 98

    paste = (
        "\n".join(f"1 Sol Ring (CMM) {i} *F* #Ramp #!Mana Rocks #Card Advantage" for i in range(99))
        + "\n\nSIDEBOARD:\n"
        + "\n".join(f"1 Lightning Bolt (2X2) {i} #Maybe" for i in range(150))
    )
    assert client.post("/api/decks/parse", json={"text": paste}).status_code == 200
    assert client.post("/api/decks", json={"paste": paste, "name": "Moxfield export"}).status_code == 200

    report = {"note": "the board froze " * 100, "category": "stuck", "console": ["warn: " + "x" * 494] * 30}
    assert client.post("/api/reports", json=report).status_code == 200


def test_an_oversized_body_is_refused_before_anything_reads_it(client):
    """The probe's 5 MB playmat record and 60,000-line paste are refused
    whole, and so is a body over the cap that never says how long it is."""
    from fullpod_server.auth import UserStore
    from fullpod_server.body_limit import MAX_BODY_BYTES

    me = client.get("/api/me").json()["user_id"]
    big = {f"Commander {i:07d} " + "x" * 200: {"style": "felt", "art": True} for i in range(20000)}
    r = client.post("/api/me/mats", json={"by_commander": big})
    assert r.status_code == 413
    assert len(json.dumps(UserStore().get(me))) < 10_000  # nothing was stored
    paste = "\n".join(f"1 Sol Ring #{'t' * 50}" for _ in range(60000))
    assert client.post("/api/decks", json={"paste": paste, "name": "big"}).status_code == 413
    assert all(d["name"] != "big" for d in client.get("/api/decks").json()["decks"])

    # chunked: no Content-Length to check up front
    def chunks():
        yield b'{"paste": "'
        for _ in range(MAX_BODY_BYTES // 1000 + 2):
            yield b"1 Sol Ring\\n" * 90
        yield b'"}'

    r = client.post("/api/decks", content=chunks(), headers={"content-type": "application/json"})
    assert r.status_code == 413
    # public routes too
    assert client.post("/api/auth/request", content=b"x" * (MAX_BODY_BYTES + 1)).status_code == 413


def test_fields_that_are_stored_have_caps(client):
    """Under the body cap, the stored fields have their own: a playmat per
    commander up to 200, a paste of 50,000 characters, 250 lines and ten
    tags a line."""
    MAX_MATS, MAX_PASTE, MAX_LIST, MAX_TAGS = 200, 50_000, 250, 10  # noqa: N806 — models.py's, as documented

    mats = {f"Commander {i}": {"style": "auto", "art": False} for i in range(MAX_MATS + 1)}
    assert client.post("/api/me/mats", json={"by_commander": mats}).status_code == 422
    mats.popitem()
    assert client.post("/api/me/mats", json={"by_commander": mats}).status_code == 200
    long_paste = "1 Sol Ring\n" * (MAX_PASTE // 11 + 1)
    assert client.post("/api/decks", json={"paste": long_paste}).status_code == 422
    assert client.post("/api/decks/parse", json={"text": long_paste}).status_code == 422
    line = {"name": "Sol Ring", "count": 1}
    assert client.post("/api/decks", json={"name": "x", "mainboard": [line] * (MAX_LIST + 1)}).status_code == 422
    tagged = {**line, "tags": [f"t{i}" for i in range(MAX_TAGS + 1)]}
    assert client.post("/api/decks", json={"name": "x", "mainboard": [tagged]}).status_code == 422
    sig = client.post("/api/me/token-art", json={"signature": "x" * 1000, "choice": {"image": "i"}})
    assert sig.status_code == 422


def test_token_art_overrides_stay_bounded(client):
    """Each pick is one small request, so the cap is on how many are kept:
    past it the oldest goes."""
    from fullpod_server.token_art import MAX_OVERRIDES, set_override

    art: dict = {}
    for i in range(MAX_OVERRIDES + 5):
        art = set_override(art, f"tok{i}", {"image": f"i{i}"})
    assert len(art) == MAX_OVERRIDES and "tok0" not in art and f"tok{MAX_OVERRIDES + 4}" in art
    art = set_override(art, "tok10", {"image": "again"})  # a re-pick is the newest
    assert list(art)[-1] == "tok10" and len(art) == MAX_OVERRIDES
    assert "tok10" not in set_override(art, "tok10", None)
    for i in range(MAX_OVERRIDES + 2):
        client.post("/api/me/token-art", json={"signature": f"beast|{i}/{i}", "choice": {"image": "i"}})
    assert len(client.get("/api/me").json().get("token_art") or {}) <= MAX_OVERRIDES


def test_a_token_art_pick_stores_the_print_the_picker_offered_and_nothing_else(client):
    """#122: a pick names a print (set and collector number) of a real token
    signature; what is stored is that print as the index has it, so the
    request's own image URLs and an invented signature never reach the user
    row or the deck."""
    huge = {"set": "BBB", "collector_number": "1", "image": "h" * 1000, "image_small": "i" * 1000}
    r = client.post("/api/me/token-art", json={"signature": "elemental|1/1", "choice": huge})
    stored = {"set": "BBB", "collector_number": "1", "image": "new-n", "image_small": "new-s"}
    assert r.status_code == 200 and r.json()["token_art"] == {"elemental|1/1": stored}

    deck_id = client.post("/api/decks", json={"paste": "1 Sol Ring", "name": "Token deck"}).json()["deck_id"]
    for url in ("/api/me/token-art", f"/api/decks/{deck_id}/token-art"):
        not_a_print = {"set": "ZZZ", "collector_number": "9", "image": "x", "image_small": "x"}
        assert client.post(url, json={"signature": "elemental|1/1", "choice": not_a_print}).status_code == 422
        invented = {"signature": "s" * 200, "choice": {"set": "BBB", "collector_number": "1"}}
        assert client.post(url, json=invented).status_code == 422
    assert client.get("/api/me").json()["token_art"] == {"elemental|1/1": stored}
    assert client.get(f"/api/decks/{deck_id}").json()["token_art"] == {}


def test_a_stored_token_art_row_over_the_cap_still_loads_and_its_next_pick_trims_it(client):
    """#122 lowered `MAX_OVERRIDES`; a row saved under the old cap is read as
    it is (no read-side trim to lose a player's picks unasked), and the next
    pick brings it under the cap, oldest first."""
    from fullpod_server.auth import UserStore
    from fullpod_server.token_art import MAX_OVERRIDES

    assert MAX_OVERRIDES <= 50
    users = UserStore()
    owner = users.ensure_owner()
    old = {
        f"tok{i}": {"set": "AAA", "collector_number": "1", "image": "old-n", "image_small": "old-s"} for i in range(300)
    }
    users.store.put("users", owner["user_id"], {**owner, "token_art": old})
    assert len(client.get("/api/me").json()["token_art"]) == 300

    pick = {"set": "AAA", "collector_number": "1"}
    art = client.post("/api/me/token-art", json={"signature": "elemental|1/1", "choice": pick}).json()["token_art"]
    assert len(art) == MAX_OVERRIDES and "tok0" not in art and "tok299" in art
    assert list(art)[-1] == "elemental|1/1"


def test_a_report_on_a_live_game_captures_it_off_the_loop(client, monkeypatch):
    """#132: a report on a live game turned the whole stream into dicts, cut
    its window and read its provenance on the event loop. All of it runs in
    a thread now, and the capture is the same."""
    import asyncio

    from fullpod_server import reports as rp

    on_loop = []
    real = rp.report_provenance

    def provenance(events, game_dir):
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        assert events and isinstance(events[0], dict)
        return real(events, game_dir)

    monkeypatch.setattr(rp, "report_provenance", provenance)
    gid = client.post("/api/games", json={}).json()["game_id"]
    r = client.post("/api/reports", json={"game_id": gid, "note": "stuck here", "category": "stuck"})
    assert r.status_code == 200, r.text
    assert on_loop == [False] and r.json()["events"] > 0
