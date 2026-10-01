"""The driver's first step, `_assemble_seats`, on its own: who sits where,
with which deck file, which per-game engine username and which label, and
the hashes a resume checks — with a fake precon directory instead of the
bundled one and no engine. The scripted stub the API tests use skips all of
this, and the smoke game only sees a seating regression at the table."""

import json
import random

from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.precons import PreconStore
from fullpod_server.xmage_game import XMageGame

PRECONS = {
    "evasive": ("Evasive Maneuvers", ["36 [C13:1] Island", "SB: 1 [C13:186] Derevi, Empyrial Tactician"]),
    "army": ("Animated Army", ["59 [X:2] Mountain", "SB: 1 [X:1] Krenko, Mob Boss"]),
    "value": ("Value Town", ["59 [X:3] Forest", "SB: 1 [X:4] Yarok, the Desecrated"]),
}
COMMANDERS = {"Derevi, Empyrial Tactician", "Krenko, Mob Boss", "Yarok, the Desecrated"}


def _precons(tmp_path):
    d = tmp_path / "precons"
    d.mkdir(exist_ok=True)
    for stem, (name, cards) in PRECONS.items():
        (d / f"{stem}.json").write_text(json.dumps({"name": name, "strategy": "go wide", "cards": cards}))
    return PreconStore(d)


def _game(tmp_path, game="g-abc123def", **kw):
    game_dir = tmp_path / game
    game_dir.mkdir()
    stream = EventStream(jsonl_path=game_dir / "events.jsonl")
    return XMageGame(stream, DecisionRouter(stream=stream), game_dir, precons=_precons(tmp_path), **kw)


async def test_solo_game_random_precons_usernames_and_labels(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    game = _game(
        tmp_path, ai_decks=[{"cpu": True}, None], player_name=" Jon Robison the Magnificent ", host_person="u1"
    )
    plan = await game._assemble_seats(random.Random(7))

    # Per-game engine usernames (the game id's first six chars), CPU vs AI by kind.
    assert game.human_user == "You-g-abc1"
    assert [a.user for a in game.ai_seats] == ["CPU1-g-abc1", "AI2-g-abc1"]
    # Every seat gets a distinct precon; an AI seat is named after its commander.
    names = {plan.human_name, *(a.deck["name"] for a in game.ai_seats)}
    assert len(names) == 3 and names <= {n for n, _ in PRECONS.values()}
    assert all(a.label in COMMANDERS for a in game.ai_seats)
    # The name people see is trimmed to 24 chars; usernames never reach the stream.
    assert plan.human_label == "Jon Robison the Magnific"
    assert game.display == {"You-g-abc1": plan.human_label, **{a.user: a.label for a in game.ai_seats}}
    assert plan.seat_labels == {"You": plan.human_label, "AI-1": game.ai_seats[0].label, "AI-2": game.ai_seats[1].label}
    assert plan.seat_people == {"You": "u1"}
    # The driver takes the specs as given: `None` is a random precon with an LLM
    # pilot (the no-key coercion to CPU is the request model's, before this).
    assert [a.cpu for a in game.ai_seats] == [True, False] and plan.llm_seats == [game.ai_seats[1]]
    # The decks are on disk with the commander on an SB: line, and hashed for a resume.
    assert plan.human_dck.exists() and any(ln.startswith("SB:") for ln in plan.human_dck.read_text().splitlines())
    assert set(plan.deck_hashes) == {"You", "AI-1", "AI-2"}
    assert all(len(h) == 16 and h != "unknown" for h in plan.deck_hashes.values())
    assert game.seed is not None and plan.suffix == "g-abc1"


async def test_own_deck_a_guest_and_a_registry_deck(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ai = {
        "name": "Yarok Value",
        "strategy": "etb",
        "cards": ["59 Forest", "SB: 1 Yarok, the Desecrated"],
        "ai_deck_id": "x1",
    }
    game = _game(
        tmp_path,
        human_deck_dck="1 Sol Ring\nSB: 1 Brago, King Eternal\n",
        human_deck_name="Brago Blink",
        ai_decks=[ai],
        guests=[{"person": "u2", "name": "Pat", "dck": "1 Island\n", "deck_name": "Pat's"}],
        host_person="u1",
    )
    plan = await game._assemble_seats(random.Random(1))

    assert plan.human_name == "Brago Blink" and plan.human_dck.read_text().startswith("1 Sol Ring")
    assert plan.human_strategy == ""  # your own deck has no gameplan text
    (guest,) = plan.guest_seats
    assert (guest.seat, guest.user, guest.label, guest.person) == ("P2", "P2-g-abc1", "Pat", "u2")
    assert guest.dck.read_text() == "1 Island\n"
    assert plan.seat_people == {"You": "u1", "P2": "u2"}
    (a,) = game.ai_seats
    assert (a.seat, a.user, a.label, a.cpu) == ("AI-1", "AI1-g-abc1", "Yarok, the Desecrated", False)
    assert plan.llm_seats == [a]
    assert set(plan.deck_hashes) == {"You", "P2", "AI-1"}
    # Every engine username names its seat id: what a board player and a
    # player option carry as `seat` (seat_loop.with_seats).
    assert game.seat_of_user == {"You-g-abc1": "You", "P2-g-abc1": "P2", "AI1-g-abc1": "AI-1"}


async def test_the_same_deck_in_two_seats_gets_two_names(tmp_path, monkeypatch):
    """Report fe89b4428f: the client keys a seat by its id, but two seats
    with one name still read as one person at the table, so a pod that picks
    one opponent deck twice names two seats."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    skrelv = {"name": "Mite of the Hammer", "cards": ["59 Plains", "SB: 1 Skrelv, Defector Mite"], "cpu": True}
    game = _game(
        tmp_path,
        ai_decks=[skrelv, skrelv, {"name": "Yarok Value", "cards": ["59 Forest", "SB: 1 Yarok, the Desecrated"]}],
        player_name="matt",
        host_person="u1",
    )
    plan = await game._assemble_seats(random.Random(7))

    # The number sits before " (CPU)", not after it: the client reads the turn
    # line only as far as the first ")" (`rounds.ts` TURN_LINE).
    assert [a.label for a in game.ai_seats] == [
        "Skrelv, Defector Mite (CPU)",
        "Skrelv, Defector Mite 2 (CPU)",
        "Yarok, the Desecrated",
    ]
    # The maps everything downstream reads are one-to-one, both ways.
    assert len(set(plan.seat_labels.values())) == len(plan.seat_labels) == 4
    assert len(set(game.display.values())) == len(game.display) == 4
    assert plan.human_label == "matt"  # the player keeps the name they typed


async def test_a_guest_who_types_an_opponents_name_is_numbered(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    ai = {"name": "Yarok Value", "cards": ["59 Forest", "SB: 1 Yarok, the Desecrated"]}
    game = _game(
        tmp_path,
        ai_decks=[ai],
        guests=[{"person": "u2", "name": "Yarok, the Desecrated", "dck": "1 Island\n"}],
        player_name="Yarok, the Desecrated",
        host_person="u1",
    )
    plan = await game._assemble_seats(random.Random(1))

    # Seat order decides: the host, then the guests, then the AI seats.
    assert plan.human_label == "Yarok, the Desecrated"
    assert [h.label for h in plan.guest_seats] == ["Yarok, the Desecrated 2"]
    assert [a.label for a in game.ai_seats] == ["Yarok, the Desecrated 3"]
    assert len(set(plan.seat_labels.values())) == 3


async def test_resume_keeps_the_recorded_seed_and_deck_hashes(tmp_path):
    ai = {"name": "Yarok Value", "strategy": "etb", "cards": ["59 Forest", "SB: 1 Yarok, the Desecrated"]}
    first = await _game(tmp_path, game="g-one", ai_decks=[ai])._assemble_seats(random.Random(1))
    again = _game(tmp_path, game="g-two", ai_decks=[ai], resume_from=tmp_path / "log", resume_seed=42)
    plan = await again._assemble_seats(random.Random(1))
    assert again.seed == 42
    # The same decklist hashes the same: what a resume checks against the record.
    assert plan.deck_hashes["AI-1"] == first.deck_hashes["AI-1"]


class _Index:
    """Just enough of a card index for the mat resolver: colour identity by name."""

    def get(self, name):
        return {
            "Krenko, Mob Boss": {"color_identity": ["R"]},
            "Yarok, the Desecrated": {"color_identity": ["U", "B", "G"]},
        }.get(name)


async def test_seat_joined_carries_each_seats_resolved_mat(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ai = {"name": "Yarok Value", "strategy": "etb", "cards": ["59 Forest", "SB: 1 Yarok, the Desecrated"]}
    game = _game(
        tmp_path,
        human_deck_dck="59 Mountain\nSB: 1 Krenko, Mob Boss\n",
        human_deck_name="Goblins",
        ai_decks=[ai],
        # The host wants their Krenko deck on walnut with the commander's art; a
        # slate default otherwise. The guest keeps their mat to themselves.
        host_mats={
            "default": {"style": "slate"},
            "by_commander": {"Krenko, Mob Boss": {"style": "walnut", "art": True}},
        },
        guests=[{"person": "u2", "name": "Pat", "dck": "1 Island\n", "deck_name": "Pat's", "mats": {"share": False}}],
        host_person="u1",
        card_index=_Index(),
    )
    plan = await game._assemble_seats(random.Random(1))
    await game._announce_seats(plan)
    joined = {e.seat: e.data for e in game.stream.snapshot() if e.type == "seat.joined"}
    assert joined["You"]["mat"] == {"style": "walnut", "art": True}
    assert "mat" not in joined["P2"]  # private: the plain felt for everyone
    # An AI seat's mat comes from its colour identity, never with art.
    assert joined["AI-1"]["mat"] == {"style": "gold", "art": False}
    # game.created joins each seat to its engine username without a label,
    # and the stream's rewrite leaves that map raw.
    (created,) = [e.data for e in game.stream.snapshot() if e.type == "game.created"]
    assert created["seat_users"] == {"You": "You-g-abc1", "P2": "P2-g-abc1", "AI-1": "AI1-g-abc1"}


async def test_seat_joined_says_which_deck_a_seat_got_and_whether_by_name(tmp_path, monkeypatch):
    """A rematch reads each seat's deck back from the record: a precon picked by
    name comes back as that precon, one the driver picked comes back random."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    store = _precons(tmp_path)
    named = store.get("army")
    game = _game(
        tmp_path,
        human_deck_dck="36 Island\nSB: 1 Derevi, Empyrial Tactician\n",
        human_deck_name="Evasive Maneuvers",
        human_deck_ref={"precon_id": "evasive"},
        ai_decks=[named, None],
    )
    plan = await game._assemble_seats(random.Random(3))
    await game._announce_seats(plan)
    joined = {e.seat: e.data for e in game.stream.snapshot() if e.type == "seat.joined"}
    assert joined["You"]["precon_id"] == "evasive" and "random" not in joined["You"]
    assert joined["AI-1"]["precon_id"] == "army" and "random" not in joined["AI-1"]
    assert joined["AI-2"]["random"] is True and joined["AI-2"]["precon_id"] in PRECONS

    # With no deck chosen the host's seat is a random precon, and says so.
    solo = _game(tmp_path, game="g-solo00000", ai_decks=[None])
    plan = await solo._assemble_seats(random.Random(3))
    await solo._announce_seats(plan)
    you = next(e.data for e in solo.stream.snapshot() if e.type == "seat.joined" and e.seat == "You")
    assert you["random"] is True and you["precon_id"] in PRECONS


async def test_a_seat_that_was_the_cpus_keeps_its_username_at_a_saved_board_resume(tmp_path, monkeypatch):
    """docs/save-resume.md "Snapshots": the saved board names the CPU's player
    (CPU1-…). Handed to an LLM pilot at the resume, the seat keeps that name —
    the engine seats it by name — loses the "(CPU)" label, and the swap is
    listed for game.resumed so the next resume keeps it."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    game = _game(
        tmp_path, ai_decks=[{"cpu": False, "was_cpu": True}, {"cpu": True}], snapshot_from=tmp_path / "snapshot.bin"
    )
    plan = await game._assemble_seats(random.Random(7))
    assert [a.user for a in game.ai_seats] == ["CPU1-g-abc1", "CPU2-g-abc1"]
    assert [a.cpu for a in game.ai_seats] == [False, True]
    assert game.cpu_to_llm == ["AI-1"] and plan.llm_seats == [game.ai_seats[0]]
    assert "(CPU)" not in game.ai_seats[0].label and game.ai_seats[1].label.endswith("(CPU)")
    # A saved board is kept for a game with a CPU seat or one resumed from a board; not otherwise.
    assert game.snapshots and game.resuming
    plain = _game(tmp_path, game="g-plain", ai_decks=[None])
    await plain._assemble_seats(random.Random(7))
    assert not plain.snapshots and not plain.resuming
