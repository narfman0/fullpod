"""#78: a board in the stream carries a card's `rules` only where the card
index can't stand in for them (`board_text`), and `hints` always."""

import copy
import json

import pytest

from fullpod_server.board_text import flags_opponents, strip_printed
from fullpod_server.card_data import CardIndex
from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.seat_loop import emit_board
from fullpod_server.xmage_game import HumanSeat, XMageGame


def _card(oracle_id, name, type_line, text, **extra):
    return {
        "oracle_id": oracle_id,
        "name": name,
        "layout": "normal",
        "cmc": 1,
        "type_line": type_line,
        "oracle_text": text,
        "color_identity": [],
        "legalities": {"commander": "legal"},
        **extra,
    }


CARDS = [
    _card("o-sol", "Sol Ring", "Artifact", "{T}: Add {C}{C}."),
    _card("o-forest", "Forest", "Basic Land — Forest", "({T}: Add {G}.)"),
    _card("o-bolt", "Lightning Bolt", "Instant", "Lightning Bolt deals 3 damage to any target."),
    _card("o-scute", "Scute Swarm", "Creature — Insect", "Landfall — Whenever a land you control enters, ..."),
    _card("o-gitrog", "The Gitrog Monster", "Legendary Creature — Frog Horror", "Deathtouch ..."),
    _card("o-lost-mine", "Lost Mine of Phandelver", "Dungeon", "Cave Entrance — Scry 1."),
    # A Jumpstart theme card: a token named Treasure resolves to it by coincidence.
    _card("o-treasure", "Treasure", "Card", "(Theme color: {R})"),
    {
        **_card("o-fire-ice", "Fire // Ice", "Instant // Instant", ""),
        "layout": "split",
        "card_faces": [
            {
                "name": "Fire",
                "mana_cost": "{1}{R}",
                "type_line": "Instant",
                "oracle_text": "Fire deals 2 damage divided.",
            },
            {"name": "Ice", "mana_cost": "{1}{U}", "type_line": "Instant", "oracle_text": "Tap target permanent."},
        ],
    },
]

SCUTE = ["<i>Landfall</i> &mdash; Whenever a land you control enters, create a 1/1 green Insect creature token."]
SOL = ["{T}: Add {C}{C}."]
BOLT = ["{this} deals 3 damage to any target."]
FIRE_ICE = ["Fire deals 2 damage divided as you choose.", "Tap target permanent. Draw a card."]


@pytest.fixture(scope="module")
def index(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("cards")
    bulk = tmp / "bulk.jsonl"
    bulk.write_text("\n".join(json.dumps(c) for c in CARDS) + "\n")
    idx = CardIndex(db_path=tmp / "cards.sqlite3", bulk=bulk, flavor_names=tmp / "none.json")
    idx.build()
    return idx


def _board() -> dict:
    """A recorded board's shape (fullpod-dev `5760aacd02d6`, cut down): the
    viewer and one opponent, a revealed and a looked-at pile."""
    hint = [{"text": "Lands you control: 8"}]
    you = {
        "name": "You-1",
        "is_you": True,
        "life": 40,
        "hand": [
            {"id": "p10", "name": "Lightning Bolt", "types": ["Instant"], "rules": BOLT, "hints": [{"text": "X: 3"}]},
            {"id": "p11", "name": "Fire // Ice", "types": ["Instant"], "rules": FIRE_ICE},
            {"id": "p12", "name": "Card Nobody Printed", "types": ["Sorcery"], "rules": ["Win."]},
        ],
        "battlefield": [
            {"id": "p20", "name": "Sol Ring", "types": ["Artifact"], "rules": SOL, "hints": [{"text": "Untapped"}]},
            # Urborg in play: the viewer's own Forest is flagged.
            {
                "id": "p21",
                "name": "Forest",
                "types": ["Land"],
                "modified": True,
                "rules": ["{T}: Add {G}.", "{T}: Add {B}."],
            },
            {"id": "p22", "name": "Scute Swarm", "types": ["Creature"], "rules": SCUTE, "hints": hint},
            {
                "id": "p23",
                "name": "Scute Swarm",
                "types": ["Creature"],
                "token": True,
                "copy": True,
                "rules": SCUTE,
                "hints": hint,
            },
            # A copy token made with an exception (Helm of the Host): not the card's text.
            {
                "id": "p24",
                "name": "Scute Swarm",
                "types": ["Creature"],
                "token": True,
                "copy": True,
                "rules": ["Haste", *SCUTE],
            },
            {
                "id": "p25",
                "name": "Treasure",
                "types": ["Artifact"],
                "token": True,
                "rules": ["{T}, Sacrifice {this}: Add one mana of any color."],
            },
            {
                "id": "p26",
                "name": "Morph: Akroma",
                "types": ["Creature"],
                "face_down": True,
                "rules": ["Morph {3}{W}{W}{W}"],
            },
            # An opponent's permanent shown on the viewer's side (an aura on its
            # host): compared with its card like any face-up permanent (#79).
            {
                "id": "p27",
                "name": "The Gitrog Monster",
                "types": ["Creature"],
                "controller": "AI-1",
                "rules": ["Deathtouch"],
            },
        ],
        "graveyard": [{"id": "p30", "name": "Lightning Bolt", "types": ["Instant"], "rules": BOLT}],
        "commanders": [
            {"id": "p40", "name": "The Gitrog Monster", "zone": "command", "rules": ["Deathtouch"], "tax": 0}
        ],
        "command_zone": [
            {"kind": "dungeon", "id": "p41", "name": "Lost Mine of Phandelver", "rules": ["Cave Entrance — Scry 1."]}
        ],
        "top_card": {"id": "p42", "name": "Sol Ring", "rules": SOL},
    }
    opponent = {
        "name": "AI-1",
        "is_you": False,
        "life": 40,
        "battlefield": [
            {"id": "p50", "name": "Sol Ring", "types": ["Artifact"], "rules": SOL},
            # The viewer's Urborg makes it tap for {B}: flagged since #79.
            {
                "id": "p51",
                "name": "Forest",
                "types": ["Land"],
                "modified": True,
                "rules": ["{T}: Add {G}.", "{T}: Add {B}."],
            },
            {"id": "p52", "name": "Scute Swarm", "types": ["Creature"], "token": True, "copy": True, "rules": SCUTE},
        ],
        "commanders": ["Old Record Commander"],
    }
    return {
        "board": [you, opponent],
        "game_seq": 7,
        "revealed": [
            {
                "name": "Worldly Tutor",
                "cards": [{"id": "p60", "name": "Lightning Bolt", "rules": BOLT, "hints": [{"text": "x"}]}],
            }
        ],
        "looked_at": [{"name": "Top", "cards": [{"id": "p61", "name": "Fire // Ice", "rules": FIRE_ICE}]}],
    }


def _ids_with_rules(data: dict) -> set[str]:
    out = set()
    for p in data["board"]:
        for zone in ("hand", "battlefield", "graveyard", "commanders", "command_zone"):
            out |= {c["id"] for c in p.get(zone) or [] if isinstance(c, dict) and "rules" in c}
        if p.get("top_card") and "rules" in p["top_card"]:
            out.add(p["top_card"]["id"])
    for key in ("revealed", "looked_at"):
        out |= {c["id"] for pile in data.get(key) or [] for c in pile["cards"] if "rules" in c}
    return out


def test_printed_text_leaves_the_board_and_everything_else_stays(index):
    data = _board()
    engine = copy.deepcopy(data)
    out = strip_printed(data, index)
    assert data == engine  # the engine's result is never changed
    assert _ids_with_rules(out) == {
        "p11",  # split card: the index gives one face
        "p12",  # the index doesn't know the name
        "p21",  # modified
        "p24",  # a copy token reading differently from the card
        "p25",  # a token's own text (Treasure resolves to a theme card)
        "p26",  # face down
        "p41",  # command-zone objects are never touched
        "p51",  # an opponent's modified permanent
        "p61",  # split card in a looked-at pile
    }
    # Dropped: every plain face-up permanent (whoever controls it), the copies
    # that read the same as one of them, and every resolvable card elsewhere.
    dropped = _ids_with_rules(data) - _ids_with_rules(out)
    assert dropped == {"p10", "p20", "p22", "p23", "p27", "p30", "p40", "p42", "p50", "p52", "p60"}
    # Hints stay everywhere, the rest of each card untouched.
    you = out["board"][0]
    assert you["hand"][0] == {"id": "p10", "name": "Lightning Bolt", "types": ["Instant"], "hints": [{"text": "X: 3"}]}
    assert you["battlefield"][0]["hints"] == [{"text": "Untapped"}]
    assert (
        you["battlefield"][3]["hints"] == [{"text": "Lands you control: 8"}] and you["battlefield"][3]["copy"] is True
    )
    assert out["revealed"][0]["cards"][0]["hints"] == [{"text": "x"}] and out["revealed"][0]["name"] == "Worldly Tutor"
    assert out["board"][1]["commanders"] == ["Old Record Commander"]
    assert out["game_seq"] == 7


def test_without_a_card_index_the_board_is_the_engines(index):
    data = _board()
    assert strip_printed(data, None) is data


def test_an_opponents_plain_permanent_is_vouched_for_on_its_own(index):
    """With no Sol Ring of the viewer's on the board, the opponent's still
    drops its text: the bridge compares every face-up permanent with its
    card (#79), so an unflagged one is its printed self."""
    data = _board()
    data["board"][0]["battlefield"] = [c for c in data["board"][0]["battlefield"] if c["name"] != "Sol Ring"]
    data["board"][0].pop("top_card")
    out = strip_printed(data, index)
    assert "rules" not in out["board"][1]["battlefield"][0]


def test_a_copy_counts_only_while_a_plain_one_is_vouched_for(index):
    """With the viewer's Scute Swarm gone, the copy tokens on both sides keep
    their text: a copy is never compared with what it copies."""
    data = _board()
    data["board"][0]["battlefield"] = [c for c in data["board"][0]["battlefield"] if c["id"] != "p22"]
    out = strip_printed(data, index)
    assert "rules" in next(c for c in out["board"][0]["battlefield"] if c["id"] == "p23")
    assert "rules" in out["board"][1]["battlefield"][2]


def test_a_board_from_before_79_vouches_only_for_the_viewers_own(index):
    """#78's rule, for a board the engine wrote before it flagged opponents'
    permanents (`dbtool recompact`, #80): the aura someone else controls on
    the viewer's side keeps its text, and an opponent's Sol Ring drops its
    only by equalling the viewer's."""
    out = strip_printed(_board(), index, opponents_flagged=False)
    assert _ids_with_rules(out) == {"p11", "p12", "p21", "p24", "p25", "p26", "p27", "p41", "p51", "p61"}
    alone = _board()
    alone["board"][0]["battlefield"] = [c for c in alone["board"][0]["battlefield"] if c["name"] != "Sol Ring"]
    assert "rules" in strip_printed(alone, index, opponents_flagged=False)["board"][1]["battlefield"][0]
    # An opponent's Forest under Urborg, unflagged as that engine left it, keeps {B}.
    del alone["board"][1]["battlefield"][1]["modified"]
    assert "rules" in strip_printed(alone, index, opponents_flagged=False)["board"][1]["battlefield"][1]


def test_only_a_pin_known_to_flag_opponents_gets_the_current_rule():
    assert flags_opponents("86f5db1659c2a61f5567dbcdd5404b21eb5e11fe")
    for pin in ("a0f96ab0d1b8131579cd73f2452ae6e0dc9698ff", "3dc54df3dfc1c9398815f9a27944a67f076d2d27", "", None, 7):
        assert not flags_opponents(pin)


async def test_emit_board_streams_the_stripped_board_and_leaves_the_result(tmp_path, index):
    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    game = XMageGame(stream, DecisionRouter(stream=stream), tmp_path)
    game.card_index = index
    game.seat_of_user = {"You-1": "You"}
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    result = _board()
    engine = copy.deepcopy(result)
    await emit_board(game, h, result)
    assert result == engine
    (event,) = [e for e in stream.snapshot(0) if e.type == "board.state"]
    board = stream.board("You")  # the board its delta makes (#76)
    assert board is not None and "board" not in event.data
    assert "rules" not in board[0]["battlefield"][0]
    assert "rules" in board[0]["battlefield"][1]
    assert board[0]["seat"] == "You"  # still seated
    # The delta's added cards are the stripped ones: printed text never reaches the stream.
    assert "rules" not in json.dumps(event.data["board_delta"]["add"]["You"]["battlefield"][0])
