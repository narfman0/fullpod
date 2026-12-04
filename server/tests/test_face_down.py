"""#83: a face-down card its controller can see says what it is
(`face_down.annotate`, at `emit_board`), and nobody else ever gets its name
(`face_down.hide`, through `games.redact`) — at any seq, on the socket and
over `/events`."""

from __future__ import annotations

import copy
import json
import random
import time
from functools import partial

import pytest
from helpers import boards, make_app, sign_in
from starlette.testclient import TestClient

from fullpod_server import board_delta as bd
from fullpod_server.card_data import CardIndex
from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.face_down import annotate, hide, split
from fullpod_server.routes.games import redact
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
    _card("o-dbf", "Delayed Blast Fireball", "Instant", "Delayed Blast Fireball deals 2 damage to each opponent ..."),
    _card("o-cop", "Circle of Protection: Red", "Enchantment", "{1}: The next time a red source ..."),
    _card("o-akroma", "Akroma, Angel of Fury", "Legendary Creature — Angel", "Flying, trample, protection ..."),
    _card("o-sol", "Sol Ring", "Artifact", "{T}: Add {C}{C}."),
    {
        **_card("o-fire-ice", "Fire // Ice", "Instant // Instant", ""),
        "layout": "split",
        "card_faces": [
            {"name": "Fire", "mana_cost": "{1}{R}", "type_line": "Instant", "oracle_text": "Fire deals 2 damage."},
            {"name": "Ice", "mana_cost": "{1}{U}", "type_line": "Instant", "oracle_text": "Tap target permanent."},
        ],
    },
]


@pytest.fixture(scope="module")
def index(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("cards")
    bulk = tmp / "bulk.jsonl"
    bulk.write_text("\n".join(json.dumps(c) for c in CARDS) + "\n")
    idx = CardIndex(db_path=tmp / "cards.sqlite3", bulk=bulk, flavor_names=tmp / "none.json")
    idx.build()
    return idx


def _board() -> dict:
    """The reported board's shape (fullpod-dev `d32c9f2f077c`, turn 25, report
    `9b8ac7e537`, cut down): the foretold card in the seat's exile as the
    engine named it, an opponent's foretold card as the seat sees it, and a
    real card whose name has a colon in it."""
    you = {
        "name": "You-1",
        "is_you": True,
        "life": 31,
        "hand": [{"id": "p10", "name": "Sol Ring", "types": ["Artifact"]}],
        "battlefield": [
            {"id": "p20", "name": "Circle of Protection: Red", "types": ["Enchantment"]},
            # The bridge flags a face-down permanent itself (`Views.permanentInfo`).
            {
                "id": "p21",
                "name": "Morph: Akroma, Angel of Fury",
                "types": ["Creature"],
                "face_down": True,
                "face_down_kind": "morph",
                "original_card": "Akroma, Angel of Fury",
                "power": "2",
                "toughness": "2",
            },
        ],
        "graveyard": [{"id": "p30", "name": "Circle of Protection: Red"}],
        "exile": [
            {"id": "p17", "name": "Foretell: Delayed Blast Fireball"},
            {"id": "p18", "name": "Foretell: Fire // Ice"},
            {"id": "p19", "name": "Foretell: Card Nobody Printed"},
        ],
    }
    rival = {
        "name": "AI-1",
        "is_you": False,
        "life": 40,
        "hand_size": 6,
        "battlefield": [
            {"id": "q20", "name": "Morph", "types": ["Creature"], "face_down": True, "face_down_kind": "morph"}
        ],
        "exile": [{"id": "q17", "name": "Foretell"}, {"id": "q18", "name": "Face Down"}],
    }
    return {
        "board": [you, rival],
        "game_seq": 25,
        "revealed": [{"name": "Hideaway", "cards": [{"id": "p60", "name": "Face Down: Sol Ring"}]}],
    }


def test_split_reads_only_the_engines_kinds():
    assert split("Foretell: Delayed Blast Fireball") == ("Foretell", "Delayed Blast Fireball")
    assert split("Face Down: Fire // Ice") == ("Face Down", "Fire // Ice")
    assert split("Cloak") == ("Cloak", None)
    for name in ("Circle of Protection: Red", "Sol Ring", "Foretell:", "Morphling", "", None):
        assert split(name) is None


def test_a_foretold_card_says_what_it_is_and_nothing_else_changes(index):
    data = _board()
    engine = copy.deepcopy(data)
    out = annotate(data, index)
    assert data == engine  # the engine's result is never changed
    you, rival = out["board"]
    assert you["exile"][0] == {
        "id": "p17",
        "name": "Foretell: Delayed Blast Fireball",  # as the engine sent it
        "face_down": True,
        "face_down_kind": "foretell",
        "printed_name": "Delayed Blast Fireball",
    }
    # A split card's full name resolves too; a name the index doesn't know is left alone.
    assert you["exile"][1]["printed_name"] == "Fire // Ice"
    assert you["exile"][2] == {"id": "p19", "name": "Foretell: Card Nobody Printed"}
    # A real card with a colon in its name is never touched, wherever it sits.
    assert you["battlefield"][0] == engine["board"][0]["battlefield"][0]
    assert you["graveyard"] == engine["board"][0]["graveyard"]
    assert you["hand"] == engine["board"][0]["hand"]
    # The bridge's own kind stays on a permanent; it only gains the printed name.
    assert you["battlefield"][1] == {
        **engine["board"][0]["battlefield"][1],
        "printed_name": "Akroma, Angel of Fury",
    }
    # Someone else's: flagged, with the bare name the engine gave and no printed one.
    assert rival["exile"] == [
        {"id": "q17", "name": "Foretell", "face_down": True, "face_down_kind": "foretell"},
        {"id": "q18", "name": "Face Down", "face_down": True, "face_down_kind": "face down"},
    ]
    assert rival["battlefield"] == engine["board"][1]["battlefield"]
    assert out["revealed"][0]["cards"][0]["printed_name"] == "Sol Ring"
    assert out["game_seq"] == 25


def test_without_a_card_index_the_board_is_the_engines():
    data = _board()
    assert annotate(data, None) is data


def test_hiding_gives_anyone_else_the_engines_bare_kind(index):
    you, rival = annotate(_board(), index)["board"]
    assert hide(you["exile"][0]) == {"id": "p17", "name": "Foretell", "face_down": True, "face_down_kind": "foretell"}
    # The original name the bridge sends a controller goes too.
    assert "Akroma" not in json.dumps(hide(you["battlefield"][1]))
    # An unannotated face-down name (no index, an unknown card) is hidden all the same.
    assert hide(you["exile"][2]) == {"id": "p19", "name": "Foretell"}
    circle = you["battlefield"][0]
    assert hide(circle) is circle
    assert hide(rival["exile"][0]) == rival["exile"][0]


async def test_emit_board_streams_the_annotation_and_a_spectator_reads_the_kind(tmp_path, index):
    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    game = XMageGame(stream, DecisionRouter(stream=stream), tmp_path)
    game.card_index = index
    game.seat_of_user = {"You-1": "You"}
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    result = _board()
    engine = copy.deepcopy(result)
    await emit_board(game, h, result)
    assert result == engine  # the pilots read the engine's result
    board = stream.board("You")
    assert board is not None
    assert board[0]["exile"][0]["printed_name"] == "Delayed Blast Fireball"
    (event,) = [e.to_dict() for e in stream.snapshot(0) if e.type == "board.state"]
    for viewer in (None, "P2"):
        shown = redact(event, viewer, ["You", "P2"])
        assert shown is not None
        text = json.dumps(shown)
        assert "Delayed Blast Fireball" not in text and "Akroma" not in text and "Fire // Ice" not in text
        assert "Sol Ring" not in text  # the hand gone, the revealed Hideaway card its bare kind
        assert "Circle of Protection: Red" in text  # the table kept
    assert "Delayed Blast Fireball" in json.dumps(redact(event, "You", ["You", "P2"]))


async def test_a_card_in_someone_elses_exile_you_may_look_at_is_named_for_you_alone(tmp_path, index):
    """#102: Arvinox exiles the bottom of each opponent's library face down,
    and its controller may look at and cast them. The engine names such a
    card on the looking seat's board (`DecisionRenderer.showLooks`), in its
    owner's exile: it reads as the card there, lit, and every other viewer
    gets the bare kind."""
    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    game = XMageGame(stream, DecisionRouter(stream=stream), tmp_path)
    game.card_index = index
    game.seat_of_user = {"You-1": "You"}
    h = HumanSeat(seat="You", user="You-1", dck=tmp_path / "x.dck", label="You")
    result = _board()
    result["board"][1]["exile"].append({"id": "q19", "name": "Face Down: Sol Ring", "playable": True})
    await emit_board(game, h, result)
    board = stream.board("You")
    assert board is not None
    assert board[1]["exile"][2] == {
        "id": "q19",
        "name": "Face Down: Sol Ring",
        "playable": True,
        "face_down": True,
        "face_down_kind": "face down",
        "printed_name": "Sol Ring",
    }
    (event,) = [e.to_dict() for e in stream.snapshot(0) if e.type == "board.state"]
    for viewer in (None, "P2"):
        shown = redact(event, viewer, ["You", "P2"])
        assert shown is not None
        text = json.dumps(shown)
        assert "Sol Ring" not in text and '"q19"' in text
    assert "Face Down: Sol Ring" in json.dumps(redact(event, "You", ["You", "P2"]))


# ---- every seq --------------------------------------------------------------

HIDDEN = ("Delayed Blast Fireball", "Akroma, Angel of Fury")  # only ever face down in these runs


class _Index:
    """What `annotate` asks of the card index: does a name resolve."""

    def get(self, name: str) -> dict | None:
        return {"name": name} if name in (*HIDDEN, "Exalted Angel", "Public Bear") else None


INDEX = _Index()


def _game_boards(rng: random.Random, steps: int) -> list[list]:
    """A run of seat P2's boards: cards foretold into exile, morphs cast and
    turned face up, a face-up permanent turned face down, face-down cards
    tapped and leaving — everything a face-down card's delta can say."""
    next_id = [0]

    def nid() -> str:
        next_id[0] += 1
        return f"c{next_id[0]}"

    def player(seat, you):
        return {"name": seat.lower(), "seat": seat, "is_you": you, "life": 40, "battlefield": [], "exile": []}

    board = [player("P2", True), player("You", False)]
    out = []
    for _ in range(steps):
        board = copy.deepcopy(board)
        me, other = board
        r = rng.random()
        if r < 0.15:
            me.setdefault("exile", []).append({"id": nid(), "name": "Foretell: Delayed Blast Fireball"})
        elif r < 0.25:
            other["exile"].append({"id": nid(), "name": "Foretell"})
        elif r < 0.35:
            name = rng.choice(("Akroma, Angel of Fury", "Exalted Angel"))
            me["battlefield"].append(
                {
                    "id": nid(),
                    "name": f"Morph: {name}",
                    "face_down": True,
                    "face_down_kind": "morph",
                    "original_card": name,
                    "tapped": False,
                }
            )
        elif r < 0.45:
            me["battlefield"].append({"id": nid(), "name": "Public Bear", "tapped": False})
        elif r < 0.55:
            # Exalted Angel unmorphs: its name is public from here on.
            for i, c in enumerate(me["battlefield"]):
                if c["name"] == "Morph: Exalted Angel":
                    me["battlefield"][i] = {"id": c["id"], "name": "Exalted Angel", "tapped": c["tapped"]}
                    break
        elif r < 0.6:
            # A face-up permanent turned face down (Cloak).
            for c in me["battlefield"]:
                if c["name"] == "Public Bear":
                    c.update(
                        {
                            "name": "Cloak: Public Bear",
                            "face_down": True,
                            "face_down_kind": "cloak",
                            "original_card": "Public Bear",
                        }
                    )
                    break
        elif r < 0.7 and me.get("exile"):
            me["exile"].pop(rng.randrange(len(me["exile"])))
        elif r < 0.75 and me["battlefield"]:
            me["battlefield"].pop(rng.randrange(len(me["battlefield"])))
        elif r < 0.85:
            # The zone going away and coming back is a field set whole, not a zone delta.
            if "exile" not in me:
                me["exile"] = [{"id": nid(), "name": "Foretell: Delayed Blast Fireball"}]
            elif not me["exile"]:
                del me["exile"]
        for c in me["battlefield"]:
            if rng.random() < 0.2:
                c["tapped"] = not c["tapped"]
        me["life"] -= rng.randint(0, 1)
        out.append(annotate({"board": board}, INDEX)["board"])
    return out


def _encoded(seq_boards: list[list], seat: str) -> list[dict]:
    events, prev = [], None
    for i, b in enumerate(seq_boards):
        enc = bd.encode(prev, {"board": b, "game_seq": i})
        assert enc.mismatch is None
        prev = enc.board
        events.append({"seq": i, "ts": 0.0, "type": "board.state", "seat": seat, "data": enc.data})
    return events


@pytest.mark.parametrize("seed", range(12))
def test_a_spectators_fold_never_names_a_face_down_card(seed):
    rng = random.Random(seed)
    seq_boards = _game_boards(rng, 60)
    assert any("Foretell: Delayed Blast Fireball" in json.dumps(b) for b in seq_boards)
    events = _encoded(seq_boards, "P2")
    if seed % 3 == 0:  # a reset mid-run: a full board among the deltas
        events[30]["data"] = {"board": seq_boards[30], "game_seq": 30}
    for viewer in (None, "You"):
        shown = [redact(e, viewer, ["You", "P2"]) for e in events]
        assert all(e is not None for e in shown)
        text = json.dumps(shown)
        for name in HIDDEN:
            assert name not in text, f"{name!r} reached someone it isn't theirs"
        assert "printed_name" not in text
        for (_, got), want in zip(boards(shown), seq_boards, strict=True):
            assert bd.canonical(got) == bd.canonical(bd.redact_board(want))
    # The seat's own view is its board, printed names and all.
    own = [redact(e, "P2", ["You", "P2"]) for e in events]
    for (_, got), want in zip(boards(own), seq_boards, strict=True):
        assert got == want


def _recv_through(ws, seq):
    out = []
    for _ in range(300):
        msg = json.loads(ws.receive_text())
        out.append(msg)
        if msg["type"] == "event" and msg["event"]["seq"] >= seq:
            return out
    raise AssertionError(f"never reached seq {seq}")


def test_a_spectator_never_reads_a_foretold_card_on_the_socket_or_over_events(tmp_path, monkeypatch):
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'fd.sqlite3'}")
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path / "games")
    with TestClient(make_app()) as client:
        sign_in(client)
        gid = client.post("/api/games", json={}).json()["game_id"]
        deadline = time.time() + 3
        while not any(
            e["type"] == "decision.requested" for e in client.get(f"/api/games/{gid}/events").json()["events"]
        ):
            assert time.time() < deadline, "scripted driver never asked the human"
            time.sleep(0.02)
        game = client.app.state.registry.get(gid)
        # The host's seat is "You": its boards, with its own face-down cards.
        renamed = {"P2": "You", "You": "P9"}
        seq_boards = [
            [{**p, "seat": renamed[p["seat"]], "name": renamed[p["seat"]]} for p in b]
            for b in _game_boards(random.Random(5), 25)
        ]
        last = None
        for b in seq_boards:
            last = client.portal.call(partial(game.stream.append, "board.state", {"board": b}, seat="You"))
        assert last is not None
        expect = {
            e.seq: b
            for e, b in zip([e for e in game.stream.snapshot() if e.type == "board.state"], seq_boards, strict=True)
        }
        assert any("Delayed Blast Fireball" in json.dumps(b) for b in expect.values())
        mid = last.seq - 10

        # The host reads their own foretold card.
        mine = client.get(f"/api/games/{gid}/events").json()["events"]
        assert "Delayed Blast Fireball" in json.dumps(mine)

        sign_in(client, "erin@example.com")  # a spectator: the game is public
        for since in (0, mid):
            with client.websocket_connect(f"/ws/games/{gid}?since={since}") as ws:
                msgs = _recv_through(ws, last.seq)
            assert msgs[0]["seat"] is None
            text = json.dumps(msgs)
            for name in HIDDEN:
                assert name not in text
            events = [
                {"seq": m["seq"], "type": "board.state", "seat": m["seat"], "data": {"board": m["board"]}}
                for m in msgs
                if m["type"] == "board.sync"
            ]
            assert bool(events) == (since > 0)  # a mid-stream socket's base is a redacted sync
            events += [m["event"] for m in msgs if m["type"] == "event"]
            for e, b in boards(events):
                assert bd.canonical(b) == bd.canonical(bd.redact_board(expect[e["seq"]]))
        rest = client.get(f"/api/games/{gid}/events").json()["events"]
        assert not any(name in json.dumps(rest) for name in HIDDEN)
        for e, b in boards(rest):
            assert bd.canonical(b) == bd.canonical(bd.redact_board(expect[e["seq"]]))
        for seq in (mid, last.seq):
            at = client.get(f"/api/games/{gid}/board?at={seq}").json()
            assert not any(name in json.dumps(at) for name in HIDDEN)
