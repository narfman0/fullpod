"""The in-house pilot: routine answers without a model, legality of what the
model says, the reprompt, and the safe default."""

import json

from helpers import FakeProvider

from fullpod_server.bridge_protocol import action_args_for
from fullpod_server.decisions import DecisionRouter
from fullpod_server.events import EventStream
from fullpod_server.pilot import LLMPilot, legal, render_question, render_situation, routine, safe_default
from fullpod_server.xmage_game import AISeat, XMageGame

PRIORITY = {
    "action_pending": True,
    "action_type": "GAME_SELECT",
    "response_type": "select",
    "message": "Play spells and abilities",
    "context": "T3 Precombat Main/Precombat Main (AI1-x) YOUR_MAIN",
    "board": [
        {
            "name": "AI1-x",
            "is_you": True,
            "life": 40,
            "hand_size": 2,
            "library_size": 90,
            "hand": [
                {"name": "Sol Ring", "mana_cost": "{1}", "id": "p3", "playable": True, "rules": ["{T}: Add {C}{C}."]}
            ],
            "battlefield": [{"name": "Forest", "id": "p1", "tapped": False, "types": ["Land"]}],
        },
        {"name": "You-x", "is_you": False, "life": 40, "hand_size": 7, "library_size": 92},
    ],
    "choices": [{"index": 0, "id": "p3", "name": "Sol Ring", "action": "cast", "mana_cost": "{1}"}],
    "game_seq": 12,
}


def test_routine_answers_need_no_model():
    assert routine({"action_type": "GAME_SELECT", "response_type": "boolean", "choices": []}, "AI1-x") == "no"
    keep = {
        "action_type": "GAME_ASK",
        "response_type": "boolean",
        "message": "Mulligan down to 6 cards?",
        "your_hand": [{"is_land": True}] * 3 + [{"name": "x"}] * 4,
    }
    assert routine(keep, "AI1-x") == "no"
    flood = dict(keep, your_hand=[{"is_land": True}] * 7)
    assert routine(flood, "AI1-x") == "yes"
    start = {
        "action_type": "GAME_TARGET",
        "response_type": "index",
        "message": "Select a starting player",
        "choices": [{"index": 0, "name": "You-x"}, {"index": 1, "name": "AI1-x", "is_you": True}],
    }
    assert routine(start, "AI1-x") == "idx:1"
    assert routine({"action_type": "GAME_PLAY_MANA", "response_type": "boolean"}, "AI1-x") == "no"
    # Trigger order is never the model's: the engine's own order, the whole
    # run at once (one round trip, one recorded decision).
    order = {
        "action_type": "GAME_TARGET",
        "response_type": "index",
        "message": "Pick triggered ability (goes to the stack first)",
        "choices": [
            {"index": 0, "name": "Soul Warden", "target_type": "ability"},
            {"index": 1, "name": "Soul Warden", "target_type": "ability"},
        ],
    }
    assert routine(order, "AI1-x") == "auto:0"
    assert action_args_for("auto:0") == {"choice": "0", "remember": "rest"}
    # A mana prompt offering the engine's special payment (convoke) is the model's call.
    convoke = {
        "action_type": "GAME_PLAY_MANA",
        "response_type": "select",
        "message": "Pay {5}{G}{G}Siege Wurm",
        "note": "Once Convoke is used, only sources that just tap can pay the rest (no Signets or sacrifices).",
        "choices": [
            {"index": 0, "id": "special", "choice_type": "special", "name": "Convoke", "ability": "Convoke (…)"}
        ],
    }
    assert routine(convoke, "AI1-x") is None
    text, ids = render_question(convoke)
    assert ids == ["idx:0", "no"] and "(Once Convoke is used" in text and "idx:0: Convoke — Convoke (…)" in text
    # A target the engine refused and asked again (#94): the pilot is told it was refused, and why.
    refused = {
        "action_type": "GAME_TARGET",
        "response_type": "index",
        "message": "Select up to one instant or sorcery card from your graveyard",
        "note": "Ground Seal: Cards in graveyards can't be the targets of spells or abilities.",
        "choices": [{"index": 0, "id": "p41", "name": "Lidless Gaze", "target_type": "card"}],
    }
    assert routine(refused, "AI1-x") is None
    text, _ = render_question(refused)
    assert "(your last pick was refused — Ground Seal: Cards in graveyards can't be the targets" in text
    assert "refused" not in render_question({k: v for k, v in refused.items() if k != "note"})[0]
    assert routine(PRIORITY, "AI1-x") is None  # a real choice on our own main phase
    # A searchable list: the first few as options, the rest by name, txt:<name> legal for any.
    types = {
        "action_type": "GAME_CHOOSE_CHOICE",
        "response_type": "index",
        "required": True,
        "searchable": True,
        "message": "Choose a creature type",
        "choices": [{"index": i, "description": f"Type{i}"} for i in range(30)],
    }
    text, ids = render_question(types)
    assert "idx:11: Type11" in text and "idx:12:" not in text and "txt:<exact name>" in text and "Type29" in text
    assert legal("txt:Type29", ids, types) and not legal("txt:Dragon", ids, types)


def test_divided_damage_reads_the_same_sentence_as_the_board():
    """A pilot on Inferno Titan's second round is told what Done does, in the
    words the board uses (bridge_protocol.divide_prompt)."""
    result = {
        "action_type": "GAME_TARGET",
        "response_type": "index",
        "required": False,
        "message": "Select targets (selected 1 of 3, min 1) to divide 3 damage",
        "chosen": ["p116"],
        "done_text": "Done",
        "stack": [{"name": "Inferno Titan", "targets": [{"id": "p116", "name": "Gadrak (5/4) (Eshki's)"}]}],
        "choices": [{"index": 0, "id": "p103", "name": "Hammerhead Tyrant", "target_type": "permanent"}],
    }
    text, ids = render_question(result)
    assert "(Gadrak takes all 3 — Done, or pick another target to split it.)" in text
    assert ids == ["idx:0", "no"]


def test_question_and_legality():
    question, ids = render_question(PRIORITY)
    assert "idx:0" in ids and "no" in ids and "Sol Ring" in question
    assert legal("idx:0", ids, PRIORITY) and legal("no", ids, PRIORITY) and not legal("idx:7", ids, PRIORITY)
    attack = {
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "combat_phase": "declare_attackers",
        "choices": [
            {"index": 0, "id": "p5", "name": "Bear", "choice_type": "attacker"},
            {"index": 1, "id": "all", "name": "All attack", "choice_type": "special"},
        ],
    }
    _, ids = render_question(attack)
    assert legal("atk:all", ids, attack) and legal("atk:p5", ids, attack) and not legal("atk:p9", ids, attack)
    # A pod: the question names the defenders, and an answer names one per attacker.
    pod = {
        **attack,
        "defenders": [
            {"id": "p241", "name": "AI2-x", "kind": "player"},
            {"id": "p242", "name": "You-x", "kind": "player"},
        ],
    }
    question, ids = render_question(pod)
    assert "AI2-x [p241]" in question and "atk:id>defender" in question
    assert legal("atk:p5>p241", ids, pod) and legal("atk:all>p242", ids, pod) and legal("atk:p5", ids, pod)
    assert not legal("atk:p5>p9", ids, pod) and not legal("atk:all>p241,p5>p241", ids, pod)
    block = {
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "combat_phase": "declare_blockers",
        "incoming_attackers": [{"id": "p2", "name": "Ogre", "power": "3", "toughness": "3"}],
        "choices": [{"index": 0, "id": "p5", "name": "Bear", "choice_type": "blocker"}],
    }
    _, ids = render_question(block)
    assert legal("blk:p5:p2", ids, block) and not legal("blk:p5:p9", ids, block)
    assert safe_default(ids, block) == "no"
    # The seat's legal pairs: a flyer only for the reach creature.
    flyer = {
        **block,
        "incoming_attackers": [{"id": "p2", "name": "Wind Drake", "power": "2", "toughness": "2", "min_blockers": 2}],
        "choices": [
            {
                "index": 0,
                "id": "p5",
                "name": "Bear",
                "choice_type": "blocker",
                "can_block": [],
                "block_reason": "can't block Wind Drake (flying)",
            },
            {"index": 1, "id": "p6", "name": "Spider", "choice_type": "blocker", "can_block": ["p2"]},
        ],
    }
    question, ids = render_question(flyer)
    assert "Bear [p5] can block: nothing (can't block Wind Drake (flying))" in question
    assert "Spider [p6] can block: p2" in question
    assert legal("blk:p6:p2", ids, flyer) and not legal("blk:p5:p2", ids, flyer)
    assert "needs 2 or more blockers" in render_situation(flyer, {})
    situation = render_situation(PRIORITY, {"You-x": "Jon"})
    assert "Jon: 40 life" in situation and "Sol Ring {1} [castable, p3]" in situation
    # The engine's hints ride in the card's flags (docs/board-ui.md "Hints").
    from fullpod_server.pilot import _card_line

    hinted = {
        "name": "Pacified Bear",
        "power": "2",
        "toughness": "2",
        "id": "p8",
        "hints": [{"text": "Can't attack (Pacifism)", "kind": "restrict"}],
    }
    assert _card_line(hinted) == "Pacified Bear 2/2 [p8, Can't attack (Pacifism)]"
    # And why an unlit card is unlit (the seat's `Unlit`, docs/engine.md).
    unlit = {
        "name": "Survival of the Fittest",
        "id": "p9",
        "not_playable": {"reason": "can't pay: discard a creature card"},
    }
    assert _card_line(unlit) == "Survival of the Fittest [p9, can't activate now: can't pay: discard a creature card]"
    # The commander is a card in the seat line, reason included — it is the one
    # every Commander player asks about, and the tax is inside the cost.
    waiting = render_situation(
        {
            **PRIORITY,
            "board": [
                {
                    **PRIORITY["board"][0],
                    "commanders": [
                        {
                            "name": "Marwyn, the Nurturer",
                            "mana_cost": "{2}{G}",
                            "id": "p7",
                            "zone": "command",
                            "not_playable": {"reason": "needs {2}{G}, you can make nothing"},
                        }
                    ],
                }
            ],
        }
    )
    assert (
        "commander Marwyn, the Nurturer {2}{G} [p7, can't activate now: needs {2}{G}, you can make nothing]" in waiting
    )


async def test_illegal_answer_is_reprompted_then_defaulted(tmp_path):
    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    game = XMageGame(stream, DecisionRouter(stream=stream), tmp_path)
    game.display = {"You-x": "Jon"}
    seat = AISeat(seat="AI-1", user="AI1-x", deck={"name": "d", "cards": []}, dck=tmp_path / "d.dck", label="Rival")
    pilot = LLMPilot(game, seat, "rules", FakeProvider())
    answers = iter(["idx:9", "idx:0"])
    prompts = []

    async def fake_model(prompt):
        prompts.append(prompt)
        return next(answers)

    pilot._call_model = fake_model  # type: ignore[method-assign]
    question, ids = render_question(PRIORITY)
    assert await pilot.decide(PRIORITY, question, ids) == "idx:0"
    assert len(prompts) == 2 and "not a legal option" in prompts[1] and pilot.stats.invalid == 1

    answers = iter(["nope", "still nope"])
    prompts.clear()
    assert await pilot.decide(PRIORITY, question, ids) == "no"
    assert pilot.stats.invalid == 3

    async def broken(prompt):
        raise RuntimeError("api down: org org-secret over its limit")

    pilot._call_model = broken  # type: ignore[method-assign]
    assert await pilot.decide(PRIORITY, question, ids) == "no"
    assert pilot.stats.llm_errors == 1 and seat.llm_errors == 1
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert any(e["type"] == "error" and "LLM error #1" in e["data"]["message"] for e in events)
    # The provider's words stay in the pilot log: the stream is public (#125).
    assert "org-secret" not in (tmp_path / "events.jsonl").read_text()
    assert "org-secret" in (tmp_path / f"{seat.user}_llm.jsonl").read_text()


async def test_the_pilot_log_carries_both_clocks(tmp_path):
    """Every seat writes `<user>_llm.jsonl` as it plays (docs/app-health.md):
    a line per model call and a line per answered question, the latter with
    `decision_ms` — what the engine waited for, model call or not — beside the
    round trip. `health.pilot_stats` reads it back."""
    from fullpod_server import health

    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    game = XMageGame(stream, DecisionRouter(stream=stream), tmp_path)
    seat = AISeat(seat="AI-1", user="AI1-x", deck={"name": "d", "cards": []}, dck=tmp_path / "d.dck", label="Rival")
    pilot = LLMPilot(game, seat, "rules", FakeProvider())
    # A real question, then a routine window (no model call), then game over.
    empty = {"action_pending": True, "action_type": "GAME_SELECT", "response_type": "boolean", "choices": []}
    results = [PRIORITY, empty, {"game_over": True}]

    async def next_decision(h):
        return results.pop(0)

    async def answer(h, args):
        return {"success": True}

    async def fake_model(prompt):
        return "idx:0"

    game.next_decision = next_decision  # type: ignore[method-assign]
    game.answer = answer  # type: ignore[method-assign]
    pilot._call_model = fake_model  # type: ignore[method-assign]
    await pilot.run()

    rows = [json.loads(line) for line in (tmp_path / "AI1-x_llm.jsonl").read_text().splitlines()]
    assert [r["type"] for r in rows] == ["game_start", "llm_response", "tool_call", "tool_call"]
    assert rows[0]["model"] == "fake-pilot" and rows[0]["seat"] == "AI-1"
    assert rows[1]["llm_ms"] >= 0 and rows[2]["option"] == "idx:0" and rows[2]["result"] == {"ok": True}
    assert rows[2]["decision_ms"] >= rows[2]["llm_ms"]
    # The routine pass is a decision the engine waited for with no model in it.
    assert rows[3]["option"] == "no" and rows[3]["llm_ms"] is None and rows[3]["decision_ms"] >= 0

    stats = health.pilot_stats(tmp_path)["models"]["fake-pilot"]
    assert stats["calls"] == 1 and stats["actions"] == 2 and stats["invalid"] == 0
    assert len(stats["latency_ms"]) == 1 and len(stats["decision_ms"]) == 2


async def test_a_rejected_answer_is_in_the_pilot_log(tmp_path):
    """The engine refusing an answer is the invalid-action rate (AGENTS.md's
    tracked metric): the `tool_call` line carries the error the engine gave."""
    from fullpod_server import health

    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    game = XMageGame(stream, DecisionRouter(stream=stream), tmp_path)
    seat = AISeat(seat="AI-1", user="AI1-x", deck={"name": "d", "cards": []}, dck=tmp_path / "d.dck", label="Rival")
    pilot = LLMPilot(game, seat, "rules", FakeProvider())
    results = [PRIORITY, {"game_over": True}]
    answers: list[dict] = []

    async def next_decision(h):
        return results.pop(0)

    async def answer(h, args):
        answers.append(args)
        return {"success": False, "error": "index out of range"} if len(answers) == 1 else {"success": True}

    async def fake_model(prompt):
        return "idx:0"

    game.next_decision = next_decision  # type: ignore[method-assign]
    game.answer = answer  # type: ignore[method-assign]
    pilot._call_model = fake_model  # type: ignore[method-assign]
    await pilot.run()

    rows = [json.loads(line) for line in (tmp_path / "AI1-x_llm.jsonl").read_text().splitlines()]
    rejected = next(r for r in rows if r["type"] == "tool_call")
    assert rejected["result"] == {"error": "index out of range"} and len(answers) == 2  # then the safe default
    assert health.pilot_stats(tmp_path)["models"]["fake-pilot"]["invalid"] == 1


def test_a_pilot_remembers_an_always_answer_and_stops_asking_the_model():
    """A may-trigger on every creature is a model call per creature. The model
    can say `always:yes` once; after that `routine` answers it from the pilot's
    own map, keyed the way the engine keys it (docs/board-ui.md "Remembered
    answers")."""
    from fullpod_server.bridge_protocol import answer_key

    ask = {
        "action_type": "GAME_ASK",
        "response_type": "boolean",
        "message": "Whenever another creature enters, you may gain 1 life.",
        "auto_answer_text": "Whenever another creature enters, you may gain 1 life.",
        "original_id": "b1e0-4d2f",
    }
    question, ids = render_question(ask)
    assert "always:yes" in ids and "always:no" in ids and "always:yes or always:no" in question
    assert legal("always:yes", ids, ask)
    assert routine(ask, "AI1-x", {}) is None  # nothing remembered yet: the model decides
    remembered = {answer_key(ask): "yes"}
    assert routine(ask, "AI1-x", remembered) == "yes"
    # Another card asking another question is still the model's call.
    other = dict(ask, auto_answer_text="Sacrifice a creature?", original_id="c2f1-9a70")
    assert routine(other, "AI1-x", remembered) is None
    # A question with nothing to key on is never remembered.
    bare = {"action_type": "GAME_ASK", "response_type": "boolean", "message": "Pass anyway?"}
    _, bare_ids = render_question(bare)
    assert "always:yes" not in bare_ids


def test_pilot_pays_a_suggested_payment_without_a_model_call():
    # The prompt reached the pilot with the seat's suggestion on it (#84):
    # take it whole. Without one, cancel as before; with delve on offer the
    # model decides.
    prompt = {
        "action_type": "GAME_PLAY_MANA",
        "response_type": "select",
        "message": "Pay {1}{G}Grizzly Bears",
        "suggested": [1, 0],
        "choices": [
            {"index": 0, "id": "p7", "name": "Forest", "choice_type": "tap_source", "ability": "{T}: Add {G}."},
            {"index": 1, "id": "p8", "name": "Island", "choice_type": "tap_source", "ability": "{T}: Add {U}."},
        ],
    }
    assert routine(prompt, "AI1-x") == "pay:1,0"
    assert action_args_for("pay:1,0") == {"pay": [1, 0]}
    assert routine({**prompt, "suggested": []}, "AI1-x") == "no"


async def test_a_decision_never_reads_the_whole_usage_ledger_and_stops_at_the_budget(tmp_path, monkeypatch):
    """#132: every LLM decision asked `ledger().over_budget()`, which read
    every usage row the box ever recorded, on the event loop. It reads the
    day's rollup now (in a thread), and the box's budget still stops it."""
    import fullpod_server.usage as usage_mod
    from fullpod_server.credits import CreditLedger
    from fullpod_server.storage import SqliteStore

    store = SqliteStore(tmp_path / "l.sqlite3")
    led = usage_mod.UsageLedger(store, daily_budget_usd=1.0, credits=CreditLedger(store))
    monkeypatch.setattr(usage_mod, "_LEDGER", led)
    for i in range(30):
        led.record("pilot", "x", usd=0.01, user="someone", game_id=f"g{i}")
    whole = {"n": 0}
    real = store.rows

    def rows(log, where=None):
        whole["n"] += log == "usage" and where is None
        return real(log, where)

    monkeypatch.setattr(store, "rows", rows)
    stream = EventStream(jsonl_path=tmp_path / "events.jsonl")
    game = XMageGame(stream, DecisionRouter(stream=stream), tmp_path)
    seat = AISeat(seat="AI-1", user="AI1-x", deck={"name": "d", "cards": []}, dck=tmp_path / "d.dck", label="Rival")
    fake = FakeProvider([{"option": "idx:0", "reason": "r"}] * 3, usd=0.5)
    pilot = LLMPilot(game, seat, "rules", fake)
    question, ids = render_question(PRIORITY)
    assert await pilot.decide(PRIORITY, question, ids) == "idx:0"
    assert whole["n"] == 0 and len(fake.calls) == 1
    assert led.game_spend([tmp_path.name]) == {tmp_path.name: 0.5}
    # $0.30 + $0.50, then one more call crosses $1: the next decision is the safe default
    assert await pilot.decide(PRIORITY, question, ids) == "idx:0"
    assert await pilot.decide(PRIORITY, question, ids) == "no" and len(fake.calls) == 2
    assert pilot.stats.gave_up and whole["n"] == 0
