"""Golden games (docs/engine.md "Golden games"): every record under
tests/goldens replays on the engine built at engine/mage — through the
engine's replay feeder (the resume path) and, for scripted goldens, through
the seats (every question must render as recorded) — and must produce the
same engine record. The engine tests skip when no engine is built (CI never
builds one); FULLPOD_GOLDENS=require makes that a failure (`make goldens`).
The diff and the policy are tested without an engine."""

import os
import shutil

import pytest

from fullpod_server import goldens
from fullpod_server.paths import data_path

GOLDENS = goldens.golden_dirs()
SCRIPTED = [g for g in GOLDENS if goldens.has_decisions(g)]


@pytest.fixture(scope="session")
def engine():
    root = goldens.engine_root()
    why = goldens.engine_missing(root)
    if why:
        if os.environ.get("FULLPOD_GOLDENS") == "require":
            pytest.fail(f"the golden games need an engine: {why}")
        pytest.skip(f"no engine for the golden games: {why}")
    proc = goldens.SeatProcess(data_path("goldens"), root)  # FULLPOD_HOME is the suite's temp dir
    proc.start()
    yield proc
    proc.stop()
    shutil.rmtree(proc.data_dir, ignore_errors=True)  # the card DB copy


@pytest.mark.parametrize("golden_dir", GOLDENS, ids=lambda p: p.name)
async def test_golden_resumes_through_the_feeder(engine, golden_dir, tmp_path):
    client = await engine.connect()
    try:
        result = await goldens.replay_resume(client, golden_dir, tmp_path / "resume", root=engine.root)
    finally:
        await client.close()
    assert result.ok, result.report()
    recorded = sum(1 for e in goldens.read_jsonl(golden_dir / goldens.RECORD) if e.get("type") == "decision")
    assert result.status.get("fed") == result.status.get("total") == recorded


@pytest.mark.parametrize("golden_dir", SCRIPTED, ids=lambda p: p.name)
async def test_golden_renders_the_same_through_the_seats(engine, golden_dir, tmp_path):
    client = await engine.connect()
    try:
        result = await goldens.replay_seats(client, golden_dir, tmp_path / "seats", root=engine.root)
    finally:
        await client.close()
    assert result.ok, result.report()
    assert result.answered == goldens.load_meta(golden_dir)["decisions"]


def test_compare_records_reports_the_first_differing_event():
    golden = [
        {"seq": 0, "type": "game_start"},
        {"seq": 5, "type": "decision", "player": "P1", "choices": {"targets": [{"id": "p2", "name": "Bear"}]}},
        {"seq": 6, "type": "game_action", "message": "P1 puts Forest [2ef] from hand onto the Battlefield"},
    ]
    assert goldens.compare_records(golden, golden) is None
    # The engine's per-run object refs in log lines don't count.
    reffed = [*golden[:2], {**golden[2], "message": "P1 puts Forest [81d] from hand onto the Battlefield"}]
    assert goldens.compare_records(golden, reffed) is None
    # A longer replay is fine: the golden stopped at a turn, the replay ended the game.
    assert goldens.compare_records(golden, [*golden, {"seq": 7, "type": "game_end"}]) is None
    renamed = [golden[0], {**golden[1], "choices": {"targets": [{"id": "p2", "name": "Unknown"}]}}, golden[2]]
    why = goldens.compare_records(golden, renamed)
    assert why and why.startswith("the engine record differs first at seq 5 (event 2 of 3, decision)")
    assert '-    "name": "Bear"' in why and '+    "name": "Unknown"' in why
    short = goldens.compare_records(golden, golden[:2])
    assert short and short.startswith("the replay stopped short: 2 events, the golden has 3")
    # Targets come from a hash set: their order is not a difference.
    two = {**golden[1], "choices": {"targets": [{"id": "p2", "name": "Bear"}, {"id": "p3", "name": "Elf"}]}}
    swapped = {**golden[1], "choices": {"targets": [{"id": "p3", "name": "Elf"}, {"id": "p2", "name": "Bear"}]}}
    assert goldens.compare_records([two], [swapped]) is None


def test_trim_ending_drops_what_end_game_writes():
    events = [
        {"seq": 1, "type": "game_action", "message": "P1 plays Forest"},
        {"seq": 2, "type": "game_action", "message": "P2 has lost the game."},
        {"seq": 3, "type": "game_action", "message": "P1 has won the game"},
        {"seq": 4, "type": "game_end", "winner": "P1"},
    ]
    assert goldens.trim_ending(events) == events[:1]
    assert goldens.trim_ending(events[:1]) == events[:1]


def test_compare_decision_ignores_request_noise_and_card_text():
    stored = {
        "action_pending": True,
        "game_seq": 9,
        "action_type": "GAME_SELECT",
        "choices": [{"name": "Forest", "index": 0, "action": "land", "id": "p27"}],
        "board": [{"name": "P1", "hand": [{"name": "Bear", "rules": ["old wording"]}]}],
    }
    live = {
        **stored,
        "id": 42,
        "ok": True,
        "recent_chat": ["hi"],
        "board": [{"name": "P1", "hand": [{"name": "Bear", "rules": ["new wording"]}]}],
    }
    assert goldens.compare_decision(stored, live) is None
    # Permanents carry a per-run `uid`; choices are compared as a set by id, index aside.
    reordered = {
        **stored,
        "choices": [{"name": "Bear", "index": 0, "action": "cast", "id": "p9"}, {**stored["choices"][0], "index": 1}],
        "board": [{"name": "P1", "hand": [{"name": "Bear", "uid": "e3d"}]}],
    }
    two = {**stored, "choices": [*stored["choices"], {"name": "Bear", "index": 1, "action": "cast", "id": "p9"}]}
    assert goldens.compare_decision(two, reordered) is None
    missing = {**stored, "choices": []}
    diff = goldens.compare_decision(stored, missing)
    assert diff and '-   "name": "Forest"' in diff


def test_scripted_answer_is_the_harness_policy():
    priority = {
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "choices": [{"index": 0, "action": "cast", "name": "Bear"}, {"index": 1, "action": "land", "name": "Forest"}],
    }
    assert goldens.scripted_answer(priority) == {"choice": "1"}  # a land before a spell
    assert goldens.scripted_answer({**priority, "choices": priority["choices"][:1]}) == {"choice": "0"}
    assert goldens.scripted_answer({**priority, "choices": [{"index": 0, "action": "mana"}]}) == {"choice": "no"}
    attackers = {
        "action_type": "GAME_SELECT",
        "combat_phase": "declare_attackers",
        "choices": [{"choice_type": "attacker"}],
    }
    assert goldens.scripted_answer(attackers) == {"attackers": "all"}
    assert goldens.scripted_answer({**attackers, "choices": []}) == {"choice": "no"}
    blockers = {
        "action_type": "GAME_SELECT",
        "combat_phase": "declare_blockers",
        "choices": [{"choice_type": "blocker", "id": "p9"}],
        "incoming_attackers": [{"id": "p3"}],
    }
    assert goldens.scripted_answer(blockers) == {"blockers": "p9:p3"}
    assert goldens.scripted_answer({"action_type": "GAME_TARGET", "required": True, "choices": [{}]}) == {"choice": "0"}
    assert goldens.scripted_answer({"action_type": "GAME_TARGET", "choices": [{}]}) == {"choice": "0"}
    assert goldens.scripted_answer({"action_type": "GAME_TARGET", "choices": []}) == {"choice": "no"}
    assert goldens.scripted_answer({"action_type": "GAME_ASK", "response_type": "boolean"}) == {"choice": "no"}
    assert goldens.scripted_answer({"action_type": "GAME_GET_AMOUNT", "min": 2, "max": 5}) == {"amount": 2}
    assert goldens.scripted_answer({"action_type": "GAME_CHOOSE_PILE"}) == {"pile": 1}


def test_scripted_answer_prefers_named_cards_when_offered():
    window = {
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "choices": [
            {"index": 0, "action": "land", "name": "Island"},
            {"index": 1, "action": "cast", "name": "Blightsteel Colossus"},
            {"index": 2, "action": "mana", "name": "Blightsteel Colossus"},
        ],
    }
    assert goldens.scripted_answer(window, ("Blightsteel Colossus",)) == {"choice": "1"}  # never the mana tap
    assert goldens.scripted_answer(window, ("Ornithopter",)) == {"choice": "0"}  # not offered: the usual rule
    attackers = {
        "action_type": "GAME_SELECT",
        "combat_phase": "declare_attackers",
        "choices": [{"choice_type": "attacker", "name": "Ornithopter", "index": 0}],
    }
    assert goldens.scripted_answer(attackers, ("Ornithopter",)) == {"attackers": "all"}  # declarations stay batch
    target = {
        "action_type": "GAME_TARGET",
        "choices": [{"index": 0, "name": "Satoru Umezawa"}, {"index": 1, "name": "Ornithopter"}],
    }
    assert goldens.scripted_answer(target, ("Ornithopter",)) == {"choice": "1"}
