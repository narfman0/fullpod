"""Tests for the pure ActionResult ⇄ decision translation."""

import json

import basalt_loop as basalt
import guardian_loop as guardian
import pytest

from fullpod_server import goldens
from fullpod_server.bridge_protocol import (
    REPEAT_MAX,
    LoopHit,
    LoopWatch,
    accepts_answer,
    action_args_for,
    attackers_on_you,
    decision_kind,
    decision_meta,
    is_empty_priority_window,
    is_game_over,
    label_for_choice,
    loop_key,
    loop_step,
    make_pass_until,
    mana_prompt_parts,
    options_for,
    parse_context,
    pay_label,
    picked_name,
    replay_choice,
    should_auto_pass,
    summarize_decision,
)


def test_boolean_decision():
    result = {"response_type": "boolean", "message": "Mulligan hand?", "context": "T0 PREGAME"}
    opts = options_for(result)
    assert [(o.id, o.label) for o in opts] == [("yes", "Yes"), ("no", "No")]
    assert "Mulligan hand?" in summarize_decision(result)
    assert "[T0 PREGAME]" in summarize_decision(result)


def test_select_with_choices_gets_pass_option():
    result = {
        "response_type": "select",
        "message": "Select card to play or pass priority",
        "choices": [
            {"index": 0, "name": "Lightning Bolt", "action": "cast", "mana_cost": "{R}"},
            {"index": 1, "name": "Mountain", "action": "land"},
        ],
    }
    opts = options_for(result)
    assert [o.id for o in opts] == ["idx:0", "idx:1", "no"]
    assert opts[0].label == "Lightning Bolt (cast · {R})"
    assert opts[1].label == "Mountain (land)"
    assert opts[2].label == "Pass / decline"


def test_required_target_omits_pass():
    result = {
        "response_type": "select",
        "required": True,
        "choices": [{"index": 0, "name": "Grizzly Bears", "action": "target"}],
    }
    assert [o.id for o in options_for(result)] == ["idx:0"]


def test_several_targets_second_round_is_done_not_cancel():
    """Frost Breath's second round: one Bear chosen, the other offered, and
    the engine's right button ("Done") is the label of the `no` that keeps
    the pick — its id unchanged for pilots and replays. A re-offered pick (a
    card search does that) says it will be removed."""
    result = {
        "action_type": "GAME_TARGET",
        "response_type": "index",
        "required": False,
        "can_cancel": True,
        "message": "Select creatures (selected 1 of 2)",
        "chosen": ["p122"],
        "done_text": "Done",
        "choices": [
            {"index": 0, "id": "p123", "name": "Grizzly Bears", "target_type": "permanent"},
            {"index": 1, "id": "p122", "name": "Grizzly Bears", "target_type": "permanent", "chosen": True},
        ],
    }
    opts = options_for(result)
    assert [(o.id, o.label) for o in opts] == [
        ("idx:0", "Grizzly Bears"),
        ("idx:1", "Grizzly Bears (chosen — pick again to remove)"),
        ("no", "Done"),
    ]
    meta = decision_meta(result)
    assert meta["chosen"] == ["p122"] and meta["done_text"] == "Done"
    # Which card is asking rides along, with its id when the seat resolved it.
    asked = {**result, "source": {"name": "Frost Breath", "id": "p130"}}
    assert decision_meta(asked)["source"] == {"name": "Frost Breath", "id": "p130"}
    assert decision_meta({**result, "source": {"name": "Frost Breath"}})["source"] == {"name": "Frost Breath"}
    assert "source" not in meta
    # The first round: nothing chosen, the "no" is a plain decline.
    first = {**result, "chosen": None, "choices": result["choices"][:1]}
    assert [o.label for o in options_for(first)][-1] == "Pass / decline"
    assert "chosen" not in decision_meta(first)


TITAN_TEXT = "Whenever Inferno Titan enters or attacks, it deals 3 damage divided as you choose among one, two, or three targets."


def divide_round(chosen: list[tuple[str, str]], selected: int | None = None) -> dict:
    """Inferno Titan's divide-3 prompt as the seat sends it (report 1b5b03b189,
    game c1198c87af91 turn 28): `chosen` are (id, stack target name) pairs."""
    n = len(chosen) if selected is None else selected
    result = {
        "action_type": "GAME_TARGET",
        "response_type": "index",
        "required": not chosen,
        "can_cancel": bool(chosen),
        "message": f"Select targets (selected {n} of 3, min 1) to divide 3 damage",
        "stack": [
            {
                "name": "Inferno Titan",
                "id": "p503",
                "ability_text": TITAN_TEXT,
                **({"targets": [{"id": i, "name": name} for i, name in chosen]} if chosen else {}),
            }
        ],
        "choices": [
            {"index": 0, "id": "p103", "name": "Hammerhead Tyrant", "target_type": "permanent"},
            {"index": 1, "id": "p25", "name": "Elvish Mystic", "target_type": "permanent"},
        ],
    }
    if chosen:
        result["chosen"] = [i for i, _ in chosen]
        result["done_text"] = "Done"
    return result


GADRAK = ("p116", "Gadrak, the Crown-Scourge (5/4) (Eshki, Temur's Roar (CPU)'s)")
TYRANT = ("p103", "Hammerhead Tyrant (6/6) (Eshki, Temur's Roar (CPU)'s)")


def test_divided_damage_says_what_each_target_takes():
    """The engine's "selected 1 of 3, min 1" never says that one target takes
    the whole 3 (rule 601.2d: targets differ, each gets at least 1); the
    decision does, round by round, and Done stays the `no` it always was."""
    first = decision_meta(divide_round([]))["divide"]
    assert first["total"] == 3 and first["max_targets"] == 3 and first["chosen"] == []
    assert first["text"] == (
        "Divide 3 damage among up to three different targets: pick one and it takes all 3, or pick more to split it."
    )
    one = decision_meta(divide_round([GADRAK]))
    assert one["divide"]["chosen"] == [{"id": "p116", "name": "Gadrak, the Crown-Scourge"}]
    assert one["divide"]["text"] == "Gadrak, the Crown-Scourge takes all 3 — Done, or pick another target to split it."
    assert [o.label for o in options_for(divide_round([GADRAK]))][-1] == "Done"
    two = decision_meta(divide_round([GADRAK, TYRANT]))["divide"]["text"]
    assert two == (
        "Gadrak, the Crown-Scourge and Hammerhead Tyrant split 3 damage — Done, then choose how much each takes;"
        " or pick another target."
    )
    # A chosen id the stack doesn't name still reads as a sentence.
    anon = divide_round([GADRAK])
    anon["stack"][0].pop("targets")
    assert decision_meta(anon)["divide"]["text"].startswith("that target takes all 3")
    # Counters (Ajani's "distribute three +1/+1 counters") read the same way.
    counters = {**divide_round([]), "message": "Select targets (selected 0 of 3, min 1) to distribute 3 counters"}
    assert decision_meta(counters)["divide"]["text"].startswith("Distribute 3 counters among up to three")
    # Any other target prompt carries nothing.
    plain = {**divide_round([]), "message": "Select creatures (selected 1 of 2)"}
    assert "divide" not in decision_meta(plain)


def test_list_question_items_link_cards_sort_and_search():
    """A CHOOSE_CHOICE item with a card behind it (the engine's hintData) gets a
    ref like any option; the engine's sort order wins; a long list is
    searchable and answerable by text."""
    result = {
        "action_type": "GAME_CHOOSE_CHOICE",
        "response_type": "index",
        "required": True,
        "message": "Choose replacement effect to resolve first",
        "sub_message": "two apply",
        "choices": [
            {"index": 0, "description": "Rest in Peace: exile it instead", "card": "Rest in Peace", "sort": 2},
            {
                "index": 1,
                "description": "Leyline of the Void: exile it instead",
                "id": "p7",
                "card": "Leyline of the Void",
                "sort": 1,
            },
        ],
    }
    opts = options_for(result)
    assert [o.id for o in opts] == ["idx:1", "idx:0"]  # the engine's order
    assert opts[0].ref == {"kind": "choice", "name": "Leyline of the Void", "card": "p7"}
    assert opts[1].ref == {"kind": "choice", "name": "Rest in Peace"}
    assert decision_meta(result)["sub_message"] == "two apply" and "searchable" not in decision_meta(result)
    types = {
        "action_type": "GAME_CHOOSE_CHOICE",
        "response_type": "index",
        "required": True,
        "searchable": True,
        "choices": [{"index": i, "description": t} for i, t in enumerate(["Advisor", "Elf", "Goblin"])],
    }
    assert decision_meta(types)["searchable"] is True
    assert action_args_for("txt:Elf") == {"text": "Elf"}
    assert options_for(types)[1].ref is None


def test_declare_attackers_offers_all_and_none():
    result = {"response_type": "select", "combat_phase": "declare_attackers", "choices": []}
    opts = options_for(result)
    assert opts[0].id == "atk:all"
    assert opts[-1] == type(opts[-1])("no", "No attacks")


def test_declare_blockers_pass_label():
    result = {"response_type": "select", "combat_phase": "declare_blockers", "choices": []}
    assert options_for(result)[-1].label == "No blocks"


def test_amount_range():
    result = {"response_type": "amount", "min": 1, "max": 5}
    assert [o.id for o in options_for(result)] == ["amt:1", "amt:3", "amt:5"]
    result = {"response_type": "amount", "min": 2, "max": 2}
    assert [o.id for o in options_for(result)] == ["amt:2"]


def test_action_args_round_trip():
    assert action_args_for("idx:3") == {"choice": "3"}
    assert action_args_for("no") == {"choice": "no"}
    assert action_args_for("yes") == {"choice": "yes"}
    assert action_args_for("atk:all") == {"attackers": "all"}
    assert action_args_for("amt:4") == {"amount": 4}
    assert action_args_for("p7") == {"choice": "p7"}
    assert action_args_for("auto:2") == {"choice": "2", "remember": "rest"}


def test_game_over_flags():
    assert is_game_over({"game_over": True})
    assert is_game_over({"player_dead": True})
    assert not is_game_over({"action_pending": True})


def test_incoming_attackers_in_summary():
    result = {
        "message": "Assign blockers",
        "combat_phase": "declare_blockers",
        "incoming_attackers": [{"name": "Serra Angel"}, {"name": "Goblin Guide"}],
    }
    text = summarize_decision(result)
    assert "Serra Angel" in text and "Goblin Guide" in text


# ---- on-board interaction: refs, kinds, auto-pass ----


def test_priority_choices_carry_card_refs():
    result = {
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "choices": [
            {"index": 0, "id": "p3", "name": "Lightning Bolt", "action": "cast", "mana_cost": "{R}"},
            {"index": 1, "id": "p7", "name": "Mountain", "action": "land"},
            {
                "index": 2,
                "id": "p2",
                "name": "Sol Ring",
                "action": "activate",
                "playable_abilities": ["{T}: Add {C}{C}"],
            },
        ],
    }
    opts = options_for(result)
    assert decision_kind(result) == "priority"
    assert opts[0].ref == {"card": "p3", "kind": "cast", "name": "Lightning Bolt"}
    assert opts[1].ref == {"card": "p7", "kind": "land", "name": "Mountain"}
    assert opts[2].ref == {"card": "p2", "kind": "activate", "name": "Sol Ring"}
    assert opts[-1].id == "no" and opts[-1].ref is None
    assert opts[0].to_dict()["ref"] == {"card": "p3", "kind": "cast", "name": "Lightning Bolt"}


def test_attackers_meta_and_special_all_dedup():
    result = {
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "combat_phase": "declare_attackers",
        "context": "T4 COMBAT (You)",
        "already_attacking": [{"id": "p9", "name": "Bear"}],
        "choices": [
            {"index": 0, "id": "p1", "name": "Grizzly Bears", "choice_type": "attacker"},
            {"index": 1, "id": "all", "name": "All attack", "choice_type": "special"},
        ],
    }
    opts = options_for(result)
    assert [o.id for o in opts] == ["atk:all", "idx:0", "no"]
    assert opts[1].ref == {"card": "p1", "kind": "attacker", "name": "Grizzly Bears"}
    meta = decision_meta(result)
    assert meta["kind"] == "attackers" and meta["multi"] is True
    assert meta["already_attacking"] == ["p9"]
    assert meta["context"] == "T4 COMBAT (You)"


def test_plays_from_closed_zones_say_where_and_how():
    # A flashback from the graveyard: the way it is cast in the cost's place;
    # an adventure's creature from exile: its own cost.
    result = {
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "choices": [
            {
                "index": 0,
                "id": "p7",
                "name": "Think Twice",
                "action": "cast",
                "from": "graveyard",
                "ability": "Flashback {2}{U}",
            },
            {
                "index": 1,
                "id": "p9",
                "name": "Bonecrusher Giant",
                "action": "cast",
                "from": "exile",
                "mana_cost": "{2}{R}",
            },
        ],
    }
    opts = options_for(result)
    assert opts[0].label == "Think Twice (cast · Flashback {2}{U} · from graveyard)"
    assert opts[0].ref == {"card": "p7", "kind": "cast", "name": "Think Twice"}
    assert opts[1].label == "Bonecrusher Giant (cast · {2}{R} · from exile)"


def test_play_from_a_public_library_top_says_so_and_names_the_card():
    # Oracle of Mul Daya: the land on top of the library is a play from there.
    # The card is not on the board, so the ref carries its name for the sheet
    # (docs/board-ui.md "Revealed and looked-at cards, and a public library top").
    result = {
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "choices": [{"index": 0, "id": "p12", "name": "Forest", "action": "land", "from": "library"}],
    }
    opts = options_for(result)
    assert decision_kind(result) == "priority"
    assert opts[0].label == "Forest (land · from library)"
    assert opts[0].ref == {"card": "p12", "kind": "land", "name": "Forest"}


def test_pod_attackers_carry_defenders_and_name_them_in_answers():
    # A pod: the engine lists who can be attacked; an attacker restricted to
    # some of them (goaded) carries its subset; the label names the defender.
    result = {
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "combat_phase": "declare_attackers",
        "context": "T4 COMBAT (You)",
        "defenders": [
            {"id": "p241", "name": "AI1-x", "kind": "player"},
            {"id": "p242", "name": "AI2-x", "kind": "player"},
            {"id": "p77", "name": "Jace", "kind": "planeswalker", "controller": "AI2-x"},
        ],
        "choices": [
            {"index": 0, "id": "p1", "name": "Grizzly Bears", "choice_type": "attacker"},
            {"index": 1, "id": "p2", "name": "Goaded Ogre", "choice_type": "attacker", "defenders": ["p242", "p77"]},
            {"index": 2, "id": "all", "name": "All attack", "choice_type": "special"},
        ],
    }
    meta = decision_meta(result)
    assert meta["defenders"] == result["defenders"]
    assert "confirm" not in meta
    opts = options_for(result)
    assert opts[1].ref == {"card": "p1", "kind": "attacker", "name": "Grizzly Bears"}
    assert opts[2].ref == {"card": "p2", "kind": "attacker", "name": "Goaded Ogre", "defenders": ["p242", "p77"]}
    assert action_args_for("atk:p1>p241,p2>p242") == {"attackers": "p1>p241,p2>p242"}
    assert action_args_for("atk:all>p241") == {"attackers": "all>p241"}
    names = {"p241": "AI1-x", "p242": "AI2-x", "p77": "Jace"}
    assert label_for_choice("atk:p1>p241,p2>p242,p3>p241", names) == "Attack AI1-x with p1, p3, AI2-x with p2"
    assert label_for_choice("atk:all>p77", names) == "Attack Jace with everything"
    assert label_for_choice("atk:p1,p2") == "Attack with p1, p2"


def test_attackers_confirm_reask_is_one_done_button():
    # Everything is attacking and the engine re-asks: no "Everything", and
    # the "no" that keeps the declaration reads Done.
    result = {
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "combat_phase": "declare_attackers",
        "confirm": True,
        "already_attacking": [{"id": "p9", "name": "Bear"}],
        "defenders": [{"id": "p241", "name": "AI1-x", "kind": "player"}],
        "choices": [],
    }
    opts = options_for(result)
    assert [(o.id, o.label) for o in opts] == [("no", "Done")]
    assert decision_meta(result)["confirm"] is True


def test_blockers_meta_lists_incoming_attackers():
    result = {
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "combat_phase": "declare_blockers",
        "incoming_attackers": [{"id": "p4", "name": "Dragon", "power": "5", "toughness": "5"}],
        "choices": [{"index": 0, "id": "p6", "name": "Wall", "choice_type": "blocker"}],
    }
    meta = decision_meta(result)
    assert meta["kind"] == "blockers"
    assert meta["incoming_attackers"] == [{"id": "p4", "name": "Dragon"}]
    assert options_for(result)[0].ref == {"card": "p6", "kind": "blocker", "name": "Wall"}


def test_blockers_carry_their_legal_attackers():
    """The seat's `can_block` per blocker, and why when it's empty; menace's
    `min_blockers` on the attacker (docs/board-ui.md "Blocking")."""
    result = {
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "combat_phase": "declare_blockers",
        "incoming_attackers": [
            {"id": "p4", "name": "Wind Drake", "power": "2", "toughness": "2"},
            {"id": "p5", "name": "Boggart Brute", "power": "3", "toughness": "2", "min_blockers": 2},
        ],
        "choices": [
            {"index": 0, "id": "p6", "name": "Giant Spider", "choice_type": "blocker", "can_block": ["p4", "p5"]},
            {
                "index": 1,
                "id": "p7",
                "name": "Runeclaw Bear",
                "choice_type": "blocker",
                "can_block": [],
                "block_reason": "can't block Wind Drake (flying)",
            },
        ],
    }
    meta = decision_meta(result)
    assert meta["incoming_attackers"] == [
        {"id": "p4", "name": "Wind Drake"},
        {"id": "p5", "name": "Boggart Brute", "min_blockers": 2},
    ]
    refs = [o.ref for o in options_for(result) if o.ref]
    assert refs == [
        {"card": "p6", "kind": "blocker", "name": "Giant Spider", "can_block": ["p4", "p5"]},
        {
            "card": "p7",
            "kind": "blocker",
            "name": "Runeclaw Bear",
            "can_block": [],
            "block_reason": "can't block Wind Drake (flying)",
        },
    ]


def test_target_refs_for_permanents_and_players():
    result = {
        "action_type": "GAME_TARGET",
        "response_type": "index",
        "required": True,
        "choices": [
            {"index": 0, "id": "p4", "name": "Dragon", "target_type": "permanent"},
            {"index": 1, "id": "pl2", "name": "AI-1", "target_type": "player"},
        ],
    }
    opts = options_for(result)
    assert decision_kind(result) == "target"
    assert opts[0].ref == {"card": "p4", "kind": "permanent", "name": "Dragon"}
    assert opts[1].ref == {"player": "AI-1", "kind": "target"}
    assert [o.id for o in opts] == ["idx:0", "idx:1"]  # required: no decline


def test_mana_refs_skip_pool_mana():
    result = {
        "action_type": "GAME_PLAY_MANA",
        "response_type": "select",
        "choices": [
            {"index": 0, "id": "p7", "name": "Mountain", "choice_type": "tap_source", "ability": "{T}: Add {R}"},
            {"index": 1, "name": "Red", "choice_type": "pool_mana", "count": 1},
        ],
    }
    opts = options_for(result)
    assert decision_kind(result) == "mana"
    assert opts[0].ref == {"card": "p7", "kind": "tap_source", "name": "Mountain"}
    assert opts[0].label == "Mountain — {T}: Add {R}"
    assert opts[0].detail == "{T}: Add {R}"  # the running total's input
    assert opts[1].ref is None


def test_mana_source_carries_what_it_really_makes():
    """A doubler is nowhere in the rules text: the engine says what tapping
    the source adds, and the option carries it for the client's running
    total (report 3b9a9dfa92). An engine that doesn't send one leaves the
    field off, and the client reads the ability instead."""
    result = {
        "action_type": "GAME_PLAY_MANA",
        "response_type": "select",
        "message": "Pay {2}{G}{G}Momentous Fall",
        "choices": [
            {
                "index": 0,
                "id": "p7",
                "name": "Forest",
                "choice_type": "tap_source",
                "ability": "{T}: Add {G}.",
                "produces": "{G}{G}",
            },
            {"index": 1, "id": "p8", "name": "Sol Ring", "choice_type": "tap_source", "ability": "{T}: Add {C}{C}."},
        ],
    }
    opts = options_for(result)
    assert opts[0].detail == "{T}: Add {G}."  # what it reads
    assert opts[0].produces == "{G}{G}"  # what it makes
    assert opts[0].label == "Forest — {T}: Add {G}. · makes {G}{G}"
    # A source that makes what it says gains nothing: the note is the doubler.
    assert opts[1].label == "Sol Ring — {T}: Add {C}{C}."
    assert opts[0].to_dict()["produces"] == "{G}{G}"
    assert opts[1].produces == ""
    assert "produces" not in opts[1].to_dict()


def test_mana_prompt_special_action_is_a_button_with_its_reminder():
    """Convoke on the mana prompt: the engine's special action is a loose
    button (no card to tap) whose title is the keyword's reminder text; the
    empty-window rule doesn't mistake it for a mana source."""
    result = {
        "action_type": "GAME_PLAY_MANA",
        "response_type": "select",
        "message": "Pay {5}{G}{G}Siege Wurm",
        "note": "Once Convoke is used, only sources that just tap can pay the rest (no Signets or sacrifices).",
        "choices": [
            {"index": 0, "id": "p7", "name": "Forest", "choice_type": "tap_source", "ability": "{T}: Add {G}"},
            {
                "index": 1,
                "id": "special",
                "name": "Convoke",
                "choice_type": "special",
                "ability": "Convoke (Your creatures can help cast this spell.)",
            },
        ],
    }
    opts = options_for(result)
    assert [(o.id, o.label, o.ref) for o in opts][1] == ("idx:1", "Convoke", None)
    assert opts[1].detail.startswith("Convoke (")
    assert decision_meta(result)["note"].startswith("Once Convoke is used")
    assert action_args_for("idx:1") == {"choice": "1"}
    assert not is_empty_priority_window(
        {"action_type": "GAME_SELECT", "response_type": "select", "choices": [result["choices"][1]]}
    )


def test_mana_prompt_carries_the_cost_and_what_it_is_for():
    result = {
        "action_type": "GAME_PLAY_MANA",
        "response_type": "select",
        "message": "Pay {1}{G}Tribute to the Wild",
        "choices": [
            {"index": 0, "id": "p7", "name": "Forest", "choice_type": "tap_source", "ability": "{T}: Add {G}."}
        ],
    }
    meta = decision_meta(result)
    assert meta["kind"] == "mana"
    assert meta["cost"] == "{1}{G}"
    assert meta["paying_for"] == "Tribute to the Wild"
    assert mana_prompt_parts("Pay {X}{R}Fireball") == ("{X}{R}", "Fireball")
    assert mana_prompt_parts("Choose a colour") == ("", "")
    assert "cost" not in decision_meta({**result, "message": "Pay"})


def test_kinds_for_button_decisions():
    assert decision_kind({"action_type": "GAME_ASK", "response_type": "boolean"}) == "confirm"
    assert decision_kind({"action_type": "GAME_GET_AMOUNT", "response_type": "amount"}) == "amount"
    assert decision_kind({"action_type": "GAME_CHOOSE_ABILITY", "response_type": "index"}) == "choice"
    assert decision_kind({"action_type": "GAME_CHOOSE_PILE", "response_type": "pile"}) == "pile"


def test_empty_priority_window_is_auto_passable():
    empty = {
        "action_type": "GAME_SELECT",
        "response_type": "boolean",
        "message": "Play instants and activated abilities?",
    }
    assert is_empty_priority_window(empty)
    # Anything with a real choice, a combat step, or a question is NOT auto-passed.
    assert not is_empty_priority_window({**empty, "choices": [{"index": 0, "id": "p1", "name": "Bolt"}]})
    assert not is_empty_priority_window({**empty, "response_type": "select"})
    assert not is_empty_priority_window({**empty, "combat_phase": "declare_attackers"})
    assert not is_empty_priority_window({"action_type": "GAME_ASK", "response_type": "boolean", "message": "Mulligan?"})
    # offer_mana_sources: lands alone are not a reason to stop; lands plus a spell are.
    vein = {"index": 0, "id": "p1", "name": "Crystal Vein", "action": "mana", "mana_abilities": ["{T}: Add {C}."]}
    assert is_empty_priority_window({**empty, "response_type": "select", "choices": [vein]})
    assert not is_empty_priority_window(
        {
            **empty,
            "response_type": "select",
            "choices": [vein, {"index": 1, "id": "c2", "name": "Bolt", "action": "cast"}],
        }
    )


def test_multi_amount_decision():
    # Selvala, Heart of the Wilds: "Distribute mana among colors" — X mana in any combination.
    result = {
        "action_type": "GAME_GET_MULTI_AMOUNT",
        "response_type": "multi_amount",
        "message": "Distribute mana among colors",
        "items": [
            {"description": "White", "min": 0, "max": 3, "default": 0},
            {"description": "Green", "min": 0, "max": 3, "default": 3},
        ],
        "total_min": 3,
        "total_max": 3,
    }
    assert decision_kind(result) == "multi_amount"
    meta = decision_meta(result)
    assert meta["items"][1] == {"description": "Green", "min": 0, "max": 3, "default": 3} and meta["total_max"] == 3
    opts = options_for(result)
    assert [(o.id, o.label) for o in opts] == [
        ("amts:3,0", "All 3 → White"),
        ("amts:0,3", "All 3 → Green"),
        ("amts:0,3", "Use the defaults"),
    ]
    assert action_args_for("amts:1,2") == {"amounts": [1, 2]}
    # No "Pass / decline": the engine has no cancel for this question.
    assert not any(o.id == "no" for o in opts)


def test_pile_choice_is_answerable():
    # Fact or Fiction: the engine lists two piles and takes pile=1|2 — no
    # choices, so this used to come out as a lone "Pass / decline" the engine rejected.
    result = {
        "action_type": "GAME_CHOOSE_PILE",
        "response_type": "pile",
        "message": "Choose a pile",
        "pile1": [{"name": "Counterspell"}, {"name": "Island"}],
        "pile2": [{"name": "Force of Will"}],
    }
    assert decision_kind(result) == "pile"
    assert [(o.id, o.label) for o in options_for(result)] == [
        ("pile:1", "Pile 1: Counterspell, Island"),
        ("pile:2", "Pile 2: Force of Will"),
    ]
    assert decision_meta(result)["pile2"] == ["Force of Will"]
    assert action_args_for("pile:2") == {"pile": 2}


def test_choice_and_boolean_windows_offer_only_what_the_engine_takes():
    # Modes / colours / types: the engine's own Cancel is a listed choice when allowed; "no" is rejected.
    mode = {
        "action_type": "GAME_CHOOSE_CHOICE",
        "response_type": "index",
        "message": "Choose mode",
        "choices": [{"index": 0, "description": "Draw cards"}, {"index": 1, "description": "Cancel"}],
    }
    assert [o.id for o in options_for(mode)] == ["idx:0", "idx:1"]
    # An empty priority window and a mana prompt with no source only take "no".
    assert [(o.id, o.label) for o in options_for({"action_type": "GAME_SELECT", "response_type": "boolean"})] == [
        ("no", "Pass")
    ]
    assert [(o.id, o.label) for o in options_for({"action_type": "GAME_PLAY_MANA", "response_type": "boolean"})] == [
        ("no", "Cancel")
    ]
    # An amount carries its bounds for the client's number input.
    assert decision_meta({"action_type": "GAME_GET_AMOUNT", "response_type": "amount", "min": 1, "max": 7}) == {
        "kind": "amount",
        "multi": False,
        "min": 1,
        "max": 7,
    }


def test_ability_picker_offers_cancel_not_pass():
    result = {
        "action_type": "GAME_CHOOSE_ABILITY",
        "response_type": "index",
        "message": "Choose spell or ability to play: Terramorphic Expanse",
        "choices": [
            {"index": 0, "description": "{T}: Add {C}."},
            {"index": 1, "description": "{T}, Sacrifice: search"},
        ],
    }
    assert [o.label for o in options_for(result)][-1] == "Cancel"
    assert action_args_for("no") == {"choice": "no"}


def test_boolean_decision_uses_the_engines_labels():
    # Tireless Provisioner: chooseUse("Food", "Treasure") — Yes/No would hide which is which.
    result = {
        "response_type": "boolean",
        "message": "Create a Food or a Treasure?",
        "yes_text": "Food",
        "no_text": "Treasure",
    }
    assert [(o.id, o.label) for o in options_for(result)] == [("yes", "Food"), ("no", "Treasure")]
    # One label alone is not a pair; keep the plain answers.
    assert [o.label for o in options_for({"response_type": "boolean", "yes_text": "Food"})] == ["Yes", "No"]
    assert [o.detail for o in options_for(result)] == ["", ""]


def test_dungeon_room_choice_says_what_each_room_does():
    # Venture's fork (issue #101): the seat puts each room's text beside its name.
    result = {
        "response_type": "boolean",
        "message": "Choose which room of Undercity to go to",
        "yes_text": "Forge",
        "no_text": "Lost Well",
        "yes_detail": "Forge — When you enter this room, put two +1/+1 counters on target creature.",
        "no_detail": "Lost Well — When you enter this room, scry 2.",
    }
    assert [o.to_dict() for o in options_for(result)] == [
        {"id": "yes", "label": "Forge", "detail": result["yes_detail"]},
        {"id": "no", "label": "Lost Well", "detail": result["no_detail"]},
    ]


def test_mana_source_choice_is_a_tappable_permanent():
    result = {
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "choices": [
            {
                "index": 0,
                "id": "p1",
                "name": "Crystal Vein",
                "action": "mana",
                "mana_abilities": ["{T}, Sacrifice Crystal Vein: Add {C}{C}.", "{T}: Add {C}."],
            },
            {"index": 1, "id": "c2", "name": "Fellwar Stone", "action": "cast", "mana_cost": "{2}"},
        ],
    }
    opts = options_for(result)
    assert opts[0].label == "Crystal Vein (tap for mana)"
    assert opts[0].ref == {"card": "p1", "kind": "mana", "name": "Crystal Vein"}
    assert opts[0].detail.splitlines() == ["{T}, Sacrifice Crystal Vein: Add {C}{C}.", "{T}: Add {C}."]
    assert opts[1].label == "Fellwar Stone (cast · {2})"
    assert decision_kind(result) == "priority"


def test_blockers_round_trip_and_labels():
    assert action_args_for("blk:p5:p1,p6:p2") == {"blockers": "p5:p1,p6:p2"}
    assert action_args_for("atk:p1,p2") == {"attackers": "p1,p2"}
    assert label_for_choice("atk:p1,p2") == "Attack with p1, p2"
    assert label_for_choice("atk:all") == "Attack with everything"
    assert label_for_choice("blk:p5:p1,p6:p2") == "Block: p5 blocks p1, p6 blocks p2"
    assert label_for_choice("idx:0") is None


# ---- stops: routine priority windows are auto-passed ----


def test_parse_context_shapes():
    assert parse_context("T3 Precombat Main/Precombat Main (You-1a2b) YOUR_MAIN") == {
        "turn": 3,
        "phase": "Precombat Main",
        "step": "Precombat Main",
        "active": "You-1a2b",
    }
    assert parse_context("T4 Combat/Declare Attackers (AI-1a2b)")["step"] == "Declare Attackers"
    assert parse_context("T1 ()") == {"turn": 1, "phase": "", "step": "", "active": ""}
    assert parse_context(None)["step"] == ""


def _priority(step: str, active: str, **extra) -> dict:
    phase = "Combat" if "Combat" in step or step in ("Declare Attackers", "Declare Blockers") else step
    return {
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "context": f"T3 {phase}/{step} ({active})",
        "choices": [{"index": 0, "id": "p1", "name": "Lightning Bolt", "action": "cast"}],
        **extra,
    }


STEPS = ("Upkeep", "Draw", "Precombat Main", "Begin Combat", "Declare Attackers", "Declare Blockers",
         "Combat Damage", "End Combat", "Postcombat Main", "End Turn", "Cleanup")  # fmt: skip


def test_your_turn_stops_at_mains_blocks_and_begin_combat():
    me = "You-1"
    asks = {s for s in STEPS if not should_auto_pass(_priority(s, me), me)}
    assert asks == {"Precombat Main", "Begin Combat", "Postcombat Main", "Declare Blockers"}


def test_their_turn_stops_at_begin_combat_attackers_and_end():
    me = "You-1"
    asks = {s for s in STEPS if not should_auto_pass(_priority(s, "AI-1"), me)}
    assert asks == {"Begin Combat", "Declare Attackers", "End Turn"}


def test_pilots_keep_begin_combat_off():
    me = "AI1-1"
    asks = {s for s in STEPS if not should_auto_pass(_priority(s, "You-1"), me, begin_combat=False)}
    assert asks == {"Declare Attackers", "End Turn"}
    asks = {s for s in STEPS if not should_auto_pass(_priority(s, me), me, begin_combat=False)}
    assert asks == {"Precombat Main", "Postcombat Main", "Declare Blockers"}


def _blocked(active: str, mine: bool) -> dict:
    """Their Declare Blockers window with a blocker in combat: ours, or another seat's."""
    board = [
        {"name": "You-1", "is_you": True, "battlefield": [{"id": "p5", "name": "Bears"}]},
        {"name": active, "battlefield": [{"id": "p9", "name": "Elves"}]},
        {"name": "P3", "battlefield": [{"id": "p7", "name": "Wall"}]},
    ]
    combat = [
        {"attackers": [{"id": "p9", "name": "Elves"}], "blockers": [{"id": "p5" if mine else "p7"}], "blocked": True}
    ]
    return {**_priority("Declare Blockers", active), "board": board, "combat": combat}


def test_their_declare_blockers_stops_once_you_have_blocked():
    me = "You-1"
    assert not should_auto_pass(_blocked("AI-1", mine=True), me)
    # Another seat's block, or no block at all: passed as before.
    assert should_auto_pass(_blocked("AI-1", mine=False), me)
    assert should_auto_pass(_priority("Declare Blockers", "AI-1"), me)
    # The pilots get this stop too.
    assert not should_auto_pass(_blocked("AI-1", mine=True), me, begin_combat=False)


def test_never_auto_pass_with_stack_full_control_or_non_priority():
    me = "You-1"
    assert not should_auto_pass(_priority("Upkeep", "AI-1", stack=[{"name": "Wrath of God"}]), me)
    assert not should_auto_pass(_priority("Upkeep", "AI-1"), me, full_control=True)
    assert not should_auto_pass({**_priority("Upkeep", "AI-1"), "combat_phase": "declare_blockers"}, me)
    assert not should_auto_pass(
        {**_priority("Upkeep", "AI-1"), "action_type": "GAME_TARGET", "response_type": "index"}, me
    )
    assert not should_auto_pass({**_priority("Upkeep", "AI-1"), "context": None}, me)


def test_pass_until_my_turn_covers_their_stops_and_stops_on_your_turn():
    me = "You-1"
    hold = make_pass_until("my_turn", _priority("End Turn", "AI-1"), me, None)
    assert hold is not None and hold.label == "holding for your turn"
    # Their stop windows, an empty stack: held through.
    for step in ("Declare Attackers", "End Turn"):
        r = _priority(step, "AI-1")
        assert hold.covers(r) and not hold.reached(r)
    # Their spells on the way are what the hold is for: passed, not asked
    # (each one is a priority window the fixed stops would have shown).
    cast = _priority("Precombat Main", "AI-1", stack=[{"id": "s7", "name": "Cultivate"}])
    assert hold.covers(cast) and not hold.reached(cast)
    # Anything that isn't plain priority is a real decision: never covered.
    assert not hold.covers({**cast, "combat_phase": "declare_blockers"})
    assert not hold.covers({**cast, "action_type": "GAME_TARGET", "response_type": "index"})
    assert not hold.covers({**_priority("End Turn", "AI-1"), "response_type": "boolean", "choices": []})
    # The first window of your own turn ends the hold, whatever the step.
    assert hold.reached(_priority("Upkeep", me))
    assert hold.reached(_priority("Precombat Main", me))


def _attacked(defending: str, active: str = "AI-1", step: str = "Declare Attackers") -> dict:
    """Their combat with two attackers on `defending`: this seat (You-1), its
    planeswalker (Oko) or battle (Invasion of Ergamon), or another seat (P3)."""
    board = [
        {
            "name": "You-1",
            "is_you": True,
            "battlefield": [
                {"id": "p60", "name": "Oko, Thief of Crowns", "types": ["Planeswalker"]},
                {"id": "p61", "name": "Invasion of Ergamon", "types": ["Battle"]},
                {"id": "p62", "name": "Bears", "types": ["Creature"]},
            ],
        },
        {"name": active, "battlefield": [{"id": "p295", "name": "Thunderwolf Cavalry"}]},
        {"name": "P3", "battlefield": [{"id": "p70", "name": "Tamiyo", "types": ["Planeswalker"]}]},
    ]
    combat = [
        {
            "attackers": [{"id": "p295", "name": "Thunderwolf Cavalry"}, {"id": "p264", "name": "Saint"}],
            "blocked": False,
            "defending": defending,
        }
    ]
    return {**_priority(step, active), "board": board, "combat": combat}


def test_attackers_on_you_reads_the_defender_by_name():
    for defending in ("You-1", "Oko, Thief of Crowns", "Invasion of Ergamon"):
        assert attackers_on_you(_attacked(defending)) == {"p295", "p264"}
    # Another seat, another seat's planeswalker, or a name that isn't a defender type.
    for defending in ("P3", "Tamiyo", "Bears"):
        assert attackers_on_you(_attacked(defending)) == frozenset()
    assert attackers_on_you(_priority("Declare Attackers", "AI-1")) == frozenset()


def test_pass_until_ends_when_you_are_attacked():
    """Report faa6e83d5c: "Pass until my turn" passed their Declare Attackers
    window with Oko attacked, and the next question was blocks — too late to
    use Sensei's Top and cast something first."""
    me = "You-1"
    for kind, prev in (("my_turn", None), ("prev_end_step", "AI-2")):
        hold = make_pass_until(kind, _priority("Precombat Main", "AI-1"), me, prev)
        assert hold is not None
        for defending in ("You-1", "Oko, Thief of Crowns", "Invasion of Ergamon"):
            assert hold.reached(_attacked(defending))
        # An attack on someone else stays passed: that is what the hold is for.
        for defending in ("P3", "Tamiyo"):
            r = _attacked(defending)
            assert hold.covers(r) and not hold.reached(r)
    # Armed after seeing the attack (at their Declare Attackers or blocks):
    # the attack it was armed against doesn't end it; a new one would.
    hold = make_pass_until("my_turn", _attacked("You-1"), me, None)
    assert hold is not None
    assert not hold.reached(_attacked("You-1")) and hold.covers(_attacked("You-1"))
    assert not hold.reached(_attacked("You-1", step="Combat Damage"))
    extra = _attacked("Oko, Thief of Crowns")
    extra["combat"] = [*extra["combat"], {"attackers": [{"id": "p300", "name": "Ogre"}], "defending": "You-1"}]
    assert hold.reached(extra)


def test_pass_until_prev_end_step_wants_that_seat_and_that_step():
    me = "You-1"
    hold = make_pass_until("prev_end_step", _priority("Upkeep", "AI-1"), me, "AI-2")
    assert hold is not None
    assert not hold.reached(_priority("End Turn", "AI-1"))  # the wrong seat's end step
    assert not hold.reached(_priority("Postcombat Main", "AI-2"))
    assert hold.reached(_priority("End Turn", "AI-2"))
    # Their end step went by empty (passed before the hold saw it): the hold
    # is over when my own turn comes, not armed through my main phase.
    assert hold.reached(_priority("Precombat Main", me))
    assert not hold.reached(_priority("Precombat Main", "AI-1"))
    # No previous seat to name (should never happen at a real table): no hold.
    assert make_pass_until("prev_end_step", _priority("Upkeep", "AI-1"), me, None) is None
    assert make_pass_until("bogus", _priority("Upkeep", "AI-1"), me, None) is None


def test_pass_until_stack_resolves_ends_at_a_response_not_a_trigger():
    me = "You-1"
    armed = _priority(
        "Upkeep",
        "AI-1",
        stack=[
            {"id": "s1", "name": "Wrath of God", "kind": "spell"},
            {"id": "s2", "name": "Ping", "kind": "triggered"},
        ],
    )
    hold = make_pass_until("stack_resolves", armed, me, None)
    assert hold is not None
    # The same stack, or a smaller one: still covered, not yet reached.
    assert hold.covers(armed) and not hold.reached(armed)
    smaller = _priority("Upkeep", "AI-1", stack=[{"id": "s1", "name": "Wrath of God", "kind": "spell"}])
    assert hold.covers(smaller) and not hold.reached(smaller)
    # A trigger the resolution added (a creature died, Meren triggers): the
    # stack resolving, passed on through — however many join, whoever's.
    wrath_and_meren = _priority(
        "Upkeep",
        "AI-1",
        stack=[
            {"id": "s3", "name": "Ability", "source_card": "Meren of Clan Nel Toth", "kind": "triggered"},
            {"id": "s4", "name": "Ability", "source_card": "Soul Warden", "kind": "triggered", "owner": "You"},
            {"id": "s1", "name": "Wrath of God", "kind": "spell"},
        ],
    )
    assert hold.covers(wrath_and_meren) and not hold.responded(wrath_and_meren)
    # Someone responded: a spell or an activation that wasn't there when
    # armed is a real decision, never passed for the player.
    for kind in ("spell", "activated"):
        grown = _priority(
            "Upkeep",
            "AI-1",
            stack=[
                {"id": "s5", "name": "Counterspell", "kind": kind},
                {"id": "s3", "name": "Ability", "source_card": "Meren of Clan Nel Toth", "kind": "triggered"},
                {"id": "s1", "name": "Wrath of God", "kind": "spell"},
            ],
        )
        assert not hold.covers(grown) and hold.responded(grown)
    # An engine that doesn't say what an item is (recorded before
    # pin/2026-09-28b): a new item is a response, as it always was.
    unknown = _priority(
        "Upkeep", "AI-1", stack=[{"id": "s6", "name": "Counterspell"}, {"id": "s1", "name": "Wrath of God"}]
    )
    assert not hold.covers(unknown)
    # Empty: reached (and an empty stack is a subset — reached wins in the loop).
    assert hold.reached(_priority("Upkeep", "AI-1"))
    # Only a stack-shaped hold has a stack to be responded to.
    turn = make_pass_until("my_turn", armed, me, None)
    assert turn is not None and turn.covers(grown) and not turn.responded(grown)
    # Anything that isn't plain priority is never covered.
    assert not hold.covers({**smaller, "combat_phase": "declare_blockers"})
    assert not hold.covers({**smaller, "action_type": "GAME_TARGET", "response_type": "index"})
    # Items without an engine id are keyed by source + rule text.
    named = _priority(
        "Upkeep", "AI-1", stack=[{"name": "Ping", "source_card": "Soul Warden", "ability_text": "gain 1 life"}]
    )
    same_named = make_pass_until("stack_resolves", named, me, None)
    assert same_named is not None and same_named.covers(named)
    assert not same_named.covers(
        _priority(
            "Upkeep", "AI-1", stack=[{"name": "Ping", "source_card": "Soul Warden", "ability_text": "lose 1 life"}]
        )
    )


def test_decision_meta_says_when_a_hold_is_still_armed_behind_the_question():
    """A hold survives a forced decision, so the request it is asked behind
    carries its label — the client cannot read "armed" off the stream once
    held passes stop being the last decision event."""
    blocks = {**_priority("Declare Blockers", "AI-1"), "combat_phase": "declare_blockers"}
    assert "holding" not in decision_meta(blocks)
    assert decision_meta(blocks, holding="holding for your turn")["holding"] == "holding for your turn"


def test_unassigned_blocks_diffs_requested_pairs_against_combat():
    from fullpod_server.bridge_protocol import unassigned_blocks

    result = {
        "combat": [
            {"attackers": [{"id": "p1", "name": "Bird"}], "blockers": [{"id": "p5", "name": "Elf"}]},
            {"attackers": [{"id": "p2", "name": "Bear"}]},
        ]
    }
    # p5 blocks p1 (kept); p6 wanted to block p2 but the engine dropped it
    assert unassigned_blocks("blk:p5:p1,p6:p2", result) == [("p6", "p2")]
    assert unassigned_blocks("blk:p5:p1", result) == []
    assert unassigned_blocks("no", result) == [] and unassigned_blocks("blk:p6:p2", {}) == []


def test_stack_items_pass_through_structured():
    result = {
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "stack": [
            {
                "id": "p12",
                "name": "Sheoldred's Edict",
                "owner": "AI-1",
                "rules": ["should not leak"],
                "targets": [{"id": "p3", "name": "You (you)"}, {"name": "no id, dropped"}],
            },
            {
                "name": "Moon-Circuit Hacker",
                "source_card": "Moon-Circuit Hacker",
                "ability_text": "Whenever this creature deals combat damage...",
            },
            "not-a-dict-is-skipped",
        ],
    }
    meta = decision_meta(result)
    assert meta["stack"] == [
        {
            "id": "p12",
            "name": "Sheoldred's Edict",
            "owner": "AI-1",
            "targets": [{"id": "p3", "name": "You (you)"}],
        },
        {
            "name": "Moon-Circuit Hacker",
            "source_card": "Moon-Circuit Hacker",
            "ability_text": "Whenever this creature deals combat damage...",
        },
    ]


def test_triggered_ability_choices_carry_rule_text():
    """'Pick triggered ability' names every option after its source card, so two
    triggers off the same permanent need their rule text to be tellable apart.
    (Identical triggers never reach here — the engine auto-orders those.)"""
    result = {
        "action_type": "GAME_TARGET",
        "response_type": "index",
        "required": True,
        "message": "Pick triggered ability (goes to the stack first)",
        "choices": [
            {
                "index": 0,
                "id": "a1",
                "name": "Meren of Clan Nel Toth",
                "target_type": "ability",
                "text": "Whenever another creature you control dies, you get an experience counter.",
            },
            {
                "index": 1,
                "id": "a2",
                "name": "Meren of Clan Nel Toth",
                "target_type": "ability",
                "text": "At the beginning of your end step, return target creature card from your graveyard to your hand.",
            },
        ],
    }
    labels = [o.label for o in options_for(result)]
    assert labels[0].startswith("Meren of Clan Nel Toth — Whenever another creature")
    assert labels[1].startswith("Meren of Clan Nel Toth — At the beginning of your end step")
    assert labels[0] != labels[1]


def test_triggered_ability_label_truncates_and_tolerates_missing_text():
    long_text = "Draw a card. " * 40
    opts = options_for(
        {
            "action_type": "GAME_TARGET",
            "response_type": "index",
            "required": True,
            "choices": [
                {"index": 0, "id": "a1", "name": "Sphinx", "target_type": "ability", "text": long_text},
                {"index": 1, "id": "a2", "name": "Bare Ability", "target_type": "ability"},
            ],
        }
    )
    assert len(opts[0].label) < 200 and opts[0].label.endswith("…")
    assert opts[1].label == "Bare Ability"  # no text: name alone, never "Ability"


def test_hidden_zone_choice_carries_its_card_name():
    # Library search: the card isn't on any board, so the name is the only
    # way the client can show what the option is before committing.
    result = {
        "action_type": "GAME_TARGET",
        "response_type": "index",
        "required": True,
        "choices": [{"index": 0, "id": "c12", "name": "Cultivate", "target_type": "card"}],
    }
    assert options_for(result)[0].ref == {"card": "c12", "kind": "card", "name": "Cultivate", "zone": "hidden"}


def _search(choices: list[dict], board: list[dict]) -> dict:
    return {
        "action_type": "GAME_TARGET",
        "response_type": "index",
        "required": True,
        "board": board,
        "choices": choices,
    }


def test_library_search_says_the_cards_are_in_no_zone_the_board_shows():
    # Worldly Tutor: the legal creatures are in the library, so they are on no
    # board — `hidden`, which is what lets the client draw the rest of the deck
    # around them (docs/board-ui.md "The rest of your deck, dimmed").
    result = _search(
        [
            {"index": 0, "id": "c12", "name": "Llanowar Elves", "target_type": "card"},
            {"index": 1, "id": "c13", "name": "Eternal Witness", "target_type": "card"},
        ],
        [
            {
                "name": "You",
                "is_you": True,
                "hand": [{"id": "h1", "name": "Forest"}],
                "graveyard": [{"id": "g1", "name": "Worldly Tutor"}],
            },
            {"name": "AI-1", "battlefield": [{"id": "p9", "name": "Grizzly Bears"}]},
        ],
    )
    assert [o.ref["zone"] for o in options_for(result)[:2]] == ["hidden", "hidden"]
    assert decision_meta(result)["search_zone"] == "hidden"


def test_graveyard_search_says_graveyard():
    # Eternal Witness: the cards are in a graveyard, a zone the board already
    # shows in full — nothing to draw around them.
    result = _search(
        [{"index": 0, "id": "g1", "name": "Cultivate", "target_type": "card"}],
        [{"name": "You", "is_you": True, "graveyard": [{"id": "g1", "name": "Cultivate"}]}],
    )
    assert options_for(result)[0].ref["zone"] == "graveyard"
    assert decision_meta(result)["search_zone"] == "graveyard"


def test_hand_discard_says_hand():
    result = _search(
        [{"index": 0, "id": "h1", "name": "Forest", "target_type": "card"}],
        [{"name": "You", "is_you": True, "hand": [{"id": "h1", "name": "Forest"}, {"id": "h2", "name": "Island"}]}],
    )
    assert options_for(result)[0].ref["zone"] == "hand"
    assert decision_meta(result)["search_zone"] == "hand"


def test_search_zone_is_silent_when_the_cards_are_in_several_zones():
    # "target card in a graveyard or in exile": no one zone to name, so the
    # client is told nothing rather than something wrong.
    result = _search(
        [
            {"index": 0, "id": "g1", "name": "Cultivate", "target_type": "card"},
            {"index": 1, "id": "x1", "name": "Krosan Grip", "target_type": "card"},
        ],
        [
            {
                "name": "You",
                "is_you": True,
                "graveyard": [{"id": "g1", "name": "Cultivate"}],
                "exile": [{"id": "x1", "name": "Krosan Grip"}],
            }
        ],
    )
    assert "search_zone" not in decision_meta(result)


def test_permanent_and_player_targets_carry_no_zone():
    # A permanent is on the battlefield by definition; a player has no zone.
    result = _search(
        [
            {"index": 0, "id": "p4", "name": "Dragon", "target_type": "permanent"},
            {"index": 1, "id": "pl2", "name": "AI-1", "target_type": "player"},
        ],
        [{"name": "You", "is_you": True, "battlefield": [{"id": "p4", "name": "Dragon"}]}],
    )
    assert all("zone" not in (o.ref or {}) for o in options_for(result))
    assert "search_zone" not in decision_meta(result)


def test_a_spell_being_countered_says_stack_not_hidden():
    # Counterspell: the engine types a spell on the stack as a card target, so
    # without the stack in the index it would read as a search of a zone
    # nobody can see. The stack is in the same result.
    result = {
        "action_type": "GAME_TARGET",
        "response_type": "index",
        "required": True,
        "board": [{"name": "You", "is_you": True, "hand": [{"id": "h1", "name": "Counterspell"}]}],
        "stack": [{"id": "s1", "name": "Cultivate", "owner": "AI-1"}],
        "choices": [{"index": 0, "id": "s1", "name": "Cultivate", "target_type": "card"}],
    }
    assert options_for(result)[0].ref["zone"] == "stack"
    assert decision_meta(result)["search_zone"] == "stack"


# --- The loop detector (docs/game-runtime.md "Decisions in play") ---


def _kiki(i: int) -> tuple[dict, dict]:
    """One iteration's real action: tap Kiki-Jiki to copy a Zealous Conscripts,
    which mints a fresh permanent (`p20{i}`) and moves a life total every pass —
    which is what makes the raw `(question, choices, answer)` key and an exact
    state hash both useless here. The names on the menu don't move."""
    return (
        {
            "action_type": "GAME_SELECT",
            "response_type": "select",
            "context": "T7 Precombat Main (You-1a) YOUR_MAIN",
            "message": "Select card to play or pass priority",
            "board": [{"name": "You", "is_you": True, "life": 40 - i}],
            "choices": [
                {"index": 0, "id": "p9", "name": "Kiki-Jiki, Mirror Breaker", "action": "activate"},
                {"index": 1, "id": f"p20{i}", "name": "Zealous Conscripts", "action": "activate"},
            ],
        },
        {"choice": "p9"},
    )


def _respond_window(i: int) -> tuple[dict, dict]:
    """The copy's own priority window, passed — a loop is full of these, and
    counting them is what would make a quiet turn look like a loop."""
    return (
        {
            "action_type": "GAME_SELECT",
            "response_type": "boolean",
            "context": "T7 Precombat Main (You-1a) YOUR_MAIN",
            "message": "Play instants and activated abilities?",
            "choices": [],
        },
        {"choice": "no"},
    )


def _loop(iterations: int) -> list[tuple[dict, dict]]:
    return [q for i in range(iterations) for q in (_kiki(i), _respond_window(i))]


def test_loop_key_drops_engine_ids_where_the_raw_key_cannot():
    a, b = _kiki(1), _kiki(2)
    assert loop_key(*a) == loop_key(*b)
    # The key the goldens' own recorder uses to stop a scripted seat looping
    # (question + choices + answer) sees a different question every pass.
    assert json.dumps(a[0]["choices"], sort_keys=True) != json.dumps(b[0]["choices"], sort_keys=True)


def test_a_pass_is_never_counted():
    assert loop_key(*_respond_window(0)) is None


def test_a_hand_built_loop_fires_once_on_the_fourth_repeat():
    watch = LoopWatch()
    hits = [(i, h) for i, (r, a) in enumerate(_loop(30)) if (h := watch.saw("You", r, a))]
    assert len(hits) == 1
    at, hit = hits[0]
    assert hit == LoopHit("You", "Kiki-Jiki, Mirror Breaker", 4)
    assert at == 6  # the fourth iteration's activation, seven questions in


def test_a_full_control_turn_of_passes_is_not_a_loop():
    """Ten priority windows in one turn, all passed: the shape full control has
    on a turn where nothing is done."""
    watch = LoopWatch()
    assert not [h for r, a in [_respond_window(i) for i in range(10)] if (h := watch.saw("You", r, a))]


def test_an_opponents_answer_between_two_repeats_resets_it():
    watch = LoopWatch()
    other = (
        {
            "action_type": "GAME_SELECT",
            "response_type": "select",
            "context": "T7 Precombat Main (You-1a) YOUR_MAIN",
            "message": "Select card to play or pass priority",
            "choices": [{"index": 0, "id": "p50", "name": "Swords to Plowshares", "action": "cast"}],
        },
        {"choice": "p50"},
    )
    script = [_kiki(i) for i in range(3)] + [other] + [_kiki(i) for i in range(3, 6)]
    seats = ["You"] * 3 + ["P2"] + ["You"] * 3
    assert not [h for s, (r, a) in zip(seats, script, strict=True) if (h := watch.saw(s, r, a))]
    # The fourth in an unbroken run does fire.
    assert watch.saw("You", *_kiki(6)) == LoopHit("You", "Kiki-Jiki, Mirror Breaker", 4)


def test_any_seats_answer_resets_it_pilots_included():
    """The reset is `LoopWatch.answered`, and every answer the engine is given
    goes through it (`XMageGame.answer`) — an AI opponent's pass counts. Live,
    a person at a table of pilots is the case the watch exists for, and the
    pilots' answers are the only thing that breaks a run of theirs."""
    watch = LoopWatch()
    for i in range(3):
        assert watch.saw("You", *_kiki(i)) is None
    watch.answered("P2")  # a pilot passed priority: nothing was "with nothing between"
    for i in range(3, 6):
        assert watch.saw("You", *_kiki(i)) is None
    assert watch.saw("You", *_kiki(6)) == LoopHit("You", "Kiki-Jiki, Mirror Breaker", 4)


def test_yes_is_not_a_loop():
    """Paying an opponent's tax four times in a turn is ordinary play, and
    there is no card behind a bare `yes` to name in a banner."""
    watch = LoopWatch()
    ask = {
        "action_type": "GAME_ASK",
        "response_type": "boolean",
        "context": "T7 Precombat Main (You-1a) YOUR_MAIN",
        "message": "Pay {1} for Rhystic Study?",
    }
    assert picked_name(ask, {"choice": "yes"}) is None
    assert not [h for _ in range(4) if (h := watch.saw("You", ask, {"choice": "yes"}))]


def test_a_turn_boundary_resets_it():
    watch = LoopWatch()
    for i in range(3):
        assert watch.saw("You", *_kiki(i)) is None
    next_turn = _kiki(3)
    next_turn[0]["context"] = "T8 Precombat Main (You-1a) YOUR_MAIN"
    assert watch.saw("You", *next_turn) is None


def test_the_goldens_never_look_like_a_loop():
    """The regression that matters: nine recorded games, 1,691 seat decisions,
    2- and 4-seat tables, no combo in any of them. A new golden that trips the
    detector is a false positive to fix, not a golden to re-record.

    Replaying every seat's recorded row is the regime that ships and then
    some: live, every seat's answer resets the others (`XMageGame.answer`
    feeds `answered`, the pilots' answers included), and only a human seat's
    answers the engine *accepted* are counted — a strict subset of the rows
    below, which include the retries after a rejection. Fewer counted rows
    with the same resets can only mean fewer hits, so a zero here is a zero
    live."""
    seen = 0
    for golden in goldens.golden_dirs():
        if not goldens.has_decisions(golden):
            continue
        watch = LoopWatch()
        rows = goldens.read_jsonl(golden / goldens.DECISIONS)
        seen += len(rows)
        for d in rows:
            assert watch.saw(d["seat"], d["decision"], d["answer"]) is None, golden.name
            # And no round is ever read out of them, at any answer: the round
            # is offered without waiting for the count (#99), so this zero is
            # what keeps a "Repeat ×N" off an ordinary turn.
            assert watch.iteration(d["seat"]) is None, f"{golden.name} row {d.get('n')}"
    assert seen > 1000, "the goldens' recorded decisions are missing"


# --- "Repeat ×N": the round the watch reads, and giving it again ---


def _basalt(watch: LoopWatch, answers: int, start: int = 0, **kw) -> list:
    """Play `answers` of the Basalt Monolith loop by hand; every hit and offer."""
    said = []
    for n in range(start, start + answers):
        result = basalt.question(n, **kw)
        hit = watch.saw("You", result, action_args_for(basalt.by_hand(result)))
        said.append((n, hit, watch.offer("You")))
    return said


def test_the_round_is_read_off_the_answers_not_off_the_banners_count():
    """Report bbfbda853c: Basalt Monolith is picked twice a round, on a menu
    that reads the same tapped and untapped, so the banner's fourth pick is
    the seventh answer — the second round, half done. The round is offered
    one answer later, when the last four answers are the four before them:
    the four steps, in the order the next round starts."""
    watch = LoopWatch()
    said = _basalt(watch, 12)
    hits = [(n, hit) for n, hit, _ in said if hit]
    assert hits[0] == (6, LoopHit("You", "Basalt Monolith", 4))
    assert watch.iteration("You") is not None
    offers = [(n, [s.label for s in steps]) for n, _, steps in said if steps]
    assert offers == [(7, basalt.ROUND_LABELS)], "once, however many more rounds go by hand"
    # Mid-round the same round is there, turned to start at the next step.
    _basalt(watch, 1, start=12)
    assert [s.label for s in watch.iteration("You")] == basalt.ROUND_LABELS[1:] + basalt.ROUND_LABELS[:1]


def test_no_round_is_read_before_it_has_gone_round_twice():
    watch = LoopWatch()
    for n in range(6):
        result = basalt.question(n)
        assert watch.saw("You", result, action_args_for(basalt.by_hand(result))) is None
        assert watch.iteration("You") is None and watch.offer("You") is None


def test_the_round_that_explains_the_most_answers_wins():
    """Tap, tap, untap: the last two answers are the same answer twice, which
    is not a round of one — the three-step round explains every answer, the
    one-step "round" only two of them."""

    def pick(name: str) -> tuple[dict, dict]:
        return (
            {
                "action_type": "GAME_SELECT",
                "response_type": "select",
                "context": "T7 Precombat Main (You-1a) YOUR_MAIN",
                "message": "Select card to play or pass priority",
                "choices": [
                    {"index": 0, "id": "p1", "name": "Tap it", "action": "activate"},
                    {"index": 1, "id": "p2", "name": "Untap it", "action": "activate"},
                ],
            },
            {"choice": "0" if name == "tap" else "1"},
        )

    watch = LoopWatch()
    round_ = [pick("tap"), pick("tap"), pick("untap")]
    for _ in range(4):
        for result, args in round_:
            watch.saw("You", result, args)
    for result, args in round_[:2]:  # …tap, tap: the tail reads "tap" twice
        watch.saw("You", result, args)
    steps = watch.iteration("You")
    assert steps is not None and [s.label for s in steps] == [
        "Untap it (activate)",
        "Tap it (activate)",
        "Tap it (activate)",
    ]


def test_a_repeat_answers_by_name_whatever_the_indexes_and_ids_are_now():
    """The round is kept as the labels picked, never the indexes or engine
    ids: every activation is a fresh stack object, the pool is one deeper,
    and here the menus come back in another order — the same four answers
    still land on the same four things."""
    watch = LoopWatch()
    _basalt(watch, 8)
    rep = watch.repeat("You", 3, basalt.question(8, shuffle_from=8))
    assert rep is not None and (rep.times, rep.label, rep.turn) == (3, "Basalt Monolith", 17)
    given = []
    for n in range(8, 20):
        result = basalt.question(n, shuffle_from=8)
        choice, why = rep.choice(result, watch.interruptions("You"))
        assert choice is not None, why
        given.append(action_args_for(choice))
        watch.saw("You", result, action_args_for(choice))
        rep.done += 1
    assert given == basalt.ROUND_ARGS_SHUFFLED * 3
    assert rep.finished and rep.iterations == 3
    assert rep.ended()["text"] == "Repeated the Basalt Monolith loop 3 times"
    assert rep.armed() == {
        "text": "Repeating the Basalt Monolith loop ×3",
        "repeat": {"times": 3, "steps": basalt.ROUND_LABELS},
    }


def test_a_repeat_has_no_answer_for_anything_that_is_not_the_loop():
    """It ends at the first question that is not the one the person answered:
    the engine's own "draw the game?", an opponent's spell on the stack under
    the same menu, the next turn, another seat's answer. None of them is
    answered — `choice` says why and the seat's loop asks the person."""
    watch = LoopWatch()
    _basalt(watch, 8)

    def armed():
        rep = watch.repeat("You", 5, basalt.question(8))
        assert rep is not None
        return rep

    assert armed().choice(basalt.question(8), 0)[0] == "idx:0"
    draw = {
        "action_type": "GAME_ASK",
        "response_type": "boolean",
        "context": basalt.CONTEXT,
        "message": "Draw game because of infinite looping?",
    }
    assert armed().choice(draw, 0) == (None, "the game asked something the loop doesn't answer")
    countered = basalt.priority(8, stack=[{"id": "p77", "name": "Counterspell", "kind": "spell", "owner": "AI1-1"}])
    assert armed().choice(countered, 0) == (None, "the game asked something the loop doesn't answer")
    next_turn = basalt.priority(8, context="T18 Precombat Main/Precombat Main (You-1) YOUR_MAIN")
    assert armed().choice(next_turn, 0) == (None, "the turn moved on")
    rep = armed()
    watch.answered("P2")
    assert rep.choice(basalt.question(8), watch.interruptions("You")) == (None, "another seat acted")
    assert rep.ended("another seat acted")["text"] == (
        "Repeated the Basalt Monolith loop 0 of 5 times — another seat acted"
    )
    # And the other seat's answer took the round with it: nothing to arm.
    assert watch.repeat("You", 5, basalt.question(8)) is None


def test_a_repeat_is_armed_only_at_the_rounds_next_question_and_capped():
    watch = LoopWatch()
    _basalt(watch, 8)
    assert watch.repeat("You", 5, basalt.question(9)) is None, "the ability menu is not what comes next"
    assert watch.repeat("You", 10**6, basalt.question(8)).times == REPEAT_MAX
    watch.forget("You")  # a take-back, an undo, a hold: not one run any more
    assert watch.repeat("You", 5, basalt.question(8)) is None


def test_a_round_with_an_answer_that_cannot_be_given_again_is_not_offered():
    """Attackers and blockers are engine ids and nothing else: a turn that
    repeats one is not a round a repeat could give."""
    watch = LoopWatch()
    attack = (
        {
            "action_type": "GAME_SELECT",
            "response_type": "select",
            "context": basalt.CONTEXT,
            "message": "Select attackers",
            "combat_phase": "declare_attackers",
            "choices": [{"index": 0, "id": "p9", "name": "Kinnan, Bonder Prodigy"}],
        },
        {"attackers": "p9"},
    )
    for n in range(12):
        result = basalt.priority(n)
        watch.saw("You", result, action_args_for(basalt.by_hand(result)))
        watch.saw("You", *attack)
    assert watch.iteration("You") is None


def test_a_payment_naming_two_of_one_land_takes_two_of_them():
    forests = {
        "action_type": "GAME_PLAY_MANA",
        "response_type": "select",
        "context": basalt.CONTEXT,
        "message": "Pay {2}Sol Ring",
        "choices": [
            {"index": 0, "id": "p1", "name": "Forest", "choice_type": "tap_source", "ability": "{T}: Add {G}."},
            {"index": 1, "id": "p2", "name": "Forest", "choice_type": "tap_source", "ability": "{T}: Add {G}."},
            {"index": 2, "choice_type": "pool_mana", "name": "Green", "count": 2},
        ],
    }
    step = loop_step(forests, {"pay": [1, 0]})
    assert step.label == "Pay with Forest ×2"
    assert replay_choice(step, forests) == "pay:0,1"
    assert replay_choice(loop_step(forests, {"pay": [2, 2]}), forests) == "pay:2,2"
    one_left = {**forests, "choices": forests["choices"][1:]}
    assert replay_choice(step, one_left) is None, "a menu one Forest short is another question"


# --- The round without the count, through a stack of its own (#99) ---


def _guardian(watch: LoopWatch, answers: int, start: int = 0, **kw) -> list:
    """Play `answers` of the Great Oak Guardian loop by hand; every hit of the
    count, and every offer with the banner it brings."""
    said = []
    for n in range(start, start + answers):
        result = guardian.question(n, **kw)
        hit = watch.saw("You", result, action_args_for(guardian.by_hand(result)))
        steps = watch.offer("You")
        said.append((n, hit, steps, watch.banner("You", steps) if steps else None))
    return said


def test_a_round_is_offered_at_its_second_pass_whatever_the_count():
    """Report ffeb05e591: eight answers a round and none of them given twice
    in it, so the count reaches four on the fourth round — 23 rounds went by
    hand. The round is read the moment its eight answers are the eight before
    them, and brings the banner the count has not posted: one, naming the
    activation, not one for every name picked."""
    watch = LoopWatch()
    said = _guardian(watch, 5 * guardian.ROUND)
    assert [(n, [s.label for s in steps]) for n, _, steps, _ in said if steps] == [
        (2 * guardian.ROUND - 1, guardian.ROUND_LABELS)
    ]
    assert [(n, hit) for n, _, _, hit in said if hit] == [
        (2 * guardian.ROUND - 1, LoopHit("You", "Great Oak Guardian", 2))
    ]
    # The fourth round takes four keys to the count (the Birds, the
    # Guardian, the trigger put first…): the seat has been told.
    assert [hit for _, hit, _, _ in said if hit] == []


def test_the_count_tells_a_seat_once_a_turn():
    """Without a round to read — the person taps in another order each time —
    the count is all there is, and it speaks for the first action to reach
    four, not for each of the eleven the report's loop picked. The next turn
    starts again."""
    watch = LoopWatch()

    def pick(name: str, turn: int = 7) -> tuple[dict, dict]:
        return (
            {
                "action_type": "GAME_SELECT",
                "response_type": "select",
                "context": f"T{turn} Precombat Main (You-1a) YOUR_MAIN",
                "message": "Select card to play or pass priority",
                "choices": [
                    {"index": 0, "id": "p1", "name": "Birds of Paradise", "action": "mana"},
                    {"index": 1, "id": "p2", "name": "Elvish Mystic", "action": "mana"},
                    {"index": 2, "id": "p3", "name": "Great Oak Guardian", "action": "activate"},
                ],
            },
            {"choice": name},
        )

    # Five rounds, each of the three picked four times by the fourth.
    orders = ["012", "102", "021", "012", "102"]
    hits = [h for order in orders for i in order if (h := watch.saw("You", *pick(i)))]
    assert hits == [LoopHit("You", "Birds of Paradise", 4)]
    assert watch.iteration("You") is None, "no two rounds running alike"
    assert [h for i in "0000" if (h := watch.saw("You", *pick(i, turn=8)))] == [LoopHit("You", "Birds of Paradise", 4)]


def test_a_colour_and_a_player_are_never_what_is_looping():
    """Report ffeb05e591's first two banners: "Blue 4 times", "tester 4 times".
    Both are asked every time round and neither names a card."""
    assert picked_name(guardian.color(1), {"choice": "1"}) is None
    assert picked_name(guardian.player(5), {"choice": "0"}) is None
    # The answers are still steps of the round, given again like any other.
    step = loop_step(guardian.color(1), {"choice": "1"})
    assert (step.key, step.label) == (None, "Blue") and replay_choice(step, guardian.color(9)) == "idx:1"
    # A trigger picked to go first has its source behind it, and counts.
    assert picked_name(guardian.order(4), {"choice": "0", "remember": "rest"}) == "Deadeye Navigator"


def test_auto_order_is_given_again_by_the_triggers_own_text():
    """ "Auto-order" is `{"choice": N, "remember": "rest"}`, and the watch
    read every remembered answer as one that cannot be given again — so a
    permanent re-entering with two triggers, which asks their order every
    time round, made a round nothing could repeat. It is kept as the label
    of the trigger put first and given back as `auto:<its index now>`."""
    step = loop_step(guardian.order(4), action_args_for("auto:0"))
    assert step.answer is not None and step.label == guardian.ROUND_LABELS[4]
    assert replay_choice(step, guardian.order(12)) == "auto:0"
    assert replay_choice(step, guardian.order(12, shuffled=True)) == "auto:1"
    # Two triggers of one permanent have one name: the rule text in the label
    # is what finds the right one.
    twice = guardian.order(4)
    twice["choices"][1]["name"] = "Deadeye Navigator"
    first, second = (loop_step(twice, action_args_for(f"auto:{i}")) for i in (0, 1))
    swapped = {**twice, "choices": [{**c, "index": 1 - c["index"]} for c in twice["choices"]]}
    assert (replay_choice(first, swapped), replay_choice(second, swapped)) == ("auto:1", "auto:0")
    # An answer the engine was told to remember for good is still not one:
    # it is never asked again, so there is nothing to give it to.
    ask = {"action_type": "GAME_ASK", "response_type": "boolean", "message": "Pay {1}?"}
    assert loop_step(ask, action_args_for("always:yes")).answer is None


def test_a_repeat_goes_through_the_loops_own_triggers():
    """The whole round is its answers, the passes over its own stack among
    them: armed after two rounds, a repeat gives all eight again on menus
    that have moved, the order prompt and both passes included."""
    watch = LoopWatch()
    _guardian(watch, 2 * guardian.ROUND)
    at = 2 * guardian.ROUND
    rep = watch.repeat("You", 3, guardian.question(at, shuffle_from=at))
    assert rep is not None and rep.label == "Great Oak Guardian"
    given = []
    for n in range(at, at + 3 * guardian.ROUND):
        result = guardian.question(n, shuffle_from=at)
        choice, why = rep.choice(result, watch.interruptions("You"))
        assert choice is not None, (n, why)
        given.append(action_args_for(choice))
        watch.saw("You", result, action_args_for(choice))
        rep.done += 1
    assert given == guardian.ROUND_ARGS_SHUFFLED * 3 and rep.finished


def test_lands_tapped_in_turn_and_one_activation_twice_are_not_rounds():
    """What the count was there to keep out, kept out without it. Two lands
    tapped one after the other, twice over, are a payment being put together:
    no cast or activation among them. And one answer given twice is a round
    of one, which is only a round once the count says so — the fourth time."""
    lands = {
        "action_type": "GAME_SELECT",
        "response_type": "select",
        "context": "T7 Precombat Main (You-1a) YOUR_MAIN",
        "message": "Play spells and abilities",
        "choices": [
            {"index": 0, "id": "p1", "name": "Forest", "action": "mana"},
            {"index": 1, "id": "p2", "name": "Island", "action": "mana"},
            {"index": 2, "id": "p3", "name": "Shivan Dragon", "action": "activate"},
        ],
    }
    watch = LoopWatch()
    for choice in "0101":
        assert watch.saw("You", lands, {"choice": choice}) is None
        assert watch.iteration("You") is None
    watch = LoopWatch()
    for n in range(3):
        assert watch.saw("You", lands, {"choice": "2"}) is None
        assert watch.iteration("You") is None, f"firebreathing, {n + 1} times"
    assert watch.saw("You", lands, {"choice": "2"}) == LoopHit("You", "Shivan Dragon", 4)
    assert watch.iteration("You") is not None


def test_a_remembered_answer_carries_its_keys_and_maps_to_the_engines_remember():
    """ "Always answer this the same way" (docs/board-ui.md "Remembered
    answers"): the ask carries what the engine keys the memory by, the client
    answers `always:yes` (this ability) or `always:no:text` (any card asking
    this question), and the log says so once — every answer after that is the
    engine's own and never reaches the stream."""
    from fullpod_server.bridge_protocol import answer_key, remembered_label

    ask = {
        "action_type": "GAME_ASK",
        "response_type": "boolean",
        "message": "Whenever another creature enters, you may gain 1 life.",
        "auto_answer_text": "Whenever another creature enters, you may gain 1 life.",
        "original_id": "b1e0-4d2f",
        "source": {"name": "Soul's Attendant", "id": "p24"},
    }
    meta = decision_meta(ask)
    assert meta["auto_answer_text"].startswith("Whenever another") and meta["original_id"] == "b1e0-4d2f"
    assert answer_key(ask) == "b1e0-4d2f#Whenever another creature enters, you may gain 1 life."
    assert action_args_for("always:yes") == {"choice": "yes", "remember": "ability"}
    assert action_args_for("always:no:text") == {"choice": "no", "remember": "text"}
    assert remembered_label("always:yes", ask) == "Yes (remembered)"
    assert remembered_label("always:no:text", ask) == "No (remembered for this question)"
    # The engine's own labels when it gave them (Tireless Provisioner).
    two_way = {**ask, "yes_text": "Food", "no_text": "Treasure"}
    assert remembered_label("always:yes", two_way) == "Food (remembered)"
    # Nothing asked it (a mulligan): the question itself is the only key, and
    # a memory keyed by that alone is no gesture — the panel offers none.
    mulligan = {"action_type": "GAME_ASK", "response_type": "boolean", "auto_answer_text": "Mulligan down to 6 cards?"}
    assert answer_key(mulligan) == "Mulligan down to 6 cards?"
    assert "original_id" not in decision_meta(mulligan) and "auto_answer_text" not in decision_meta(mulligan)
    # A question the engine sent nothing to remember it by offers nothing.
    assert answer_key({"action_type": "GAME_ASK", "response_type": "boolean"}) is None
    assert "auto_answer_text" not in decision_meta({"action_type": "GAME_ASK", "response_type": "boolean"})


def test_auto_order_is_one_answer_labelled_once():
    """ "Auto-order" on a trigger-order prompt: `auto:N` answers with that
    trigger first and hands the rest of the run to the engine (`remember:
    "rest"`); the log names the trigger and says the rest was auto-ordered."""
    from fullpod_server.bridge_protocol import auto_order_label

    result = {
        "action_type": "GAME_TARGET",
        "response_type": "index",
        "required": True,
        "choices": [
            {
                "index": 0,
                "id": "p9",
                "name": "Soul Warden",
                "target_type": "ability",
                "text": "Whenever another creature enters, you gain 1 life.",
            },
            {
                "index": 1,
                "id": "p10",
                "name": "Soul's Attendant",
                "target_type": "ability",
                "text": "Whenever another creature enters, you may gain 1 life.",
            },
        ],
    }
    assert (
        auto_order_label("auto:0", result)
        == "Soul Warden — Whenever another creature enters, you gain 1 life. first, the rest auto-ordered"
    )
    assert auto_order_label("auto:7", result) == "idx:7 first, the rest auto-ordered"


def test_mana_prompt_carries_the_suggested_payment_and_pay_answers_with_it():
    # The seat's suggestion (#84): choice indices, a pool colour once per pip,
    # as option ids; `pay:` goes back as the indices.
    result = {
        "action_type": "GAME_PLAY_MANA",
        "response_type": "select",
        "message": "Pay {1}{G}{G}Grizzly Bears",
        "suggested": [2, 0, 0],
        "choices": [
            {"index": 0, "choice_type": "pool_mana", "name": "Green", "count": 3},
            {"index": 1, "id": "p7", "name": "Forest", "choice_type": "tap_source", "ability": "{T}: Add {G}."},
            {
                "index": 2,
                "id": "p8",
                "name": "Breeding Pool",
                "choice_type": "tap_source",
                "ability": "{T}: Add {G} or {U}.",
            },
        ],
    }
    meta = decision_meta(result)
    assert meta["suggested"] == ["idx:2", "idx:0", "idx:0"]
    assert "suggested" not in decision_meta({**result, "suggested": []})
    opts = options_for(result)
    assert opts[0].pool == {"count": 3} and opts[0].to_dict()["pool"] == {"count": 3}
    assert opts[1].pool is None and "pool" not in opts[1].to_dict()
    assert action_args_for("pay:2,0,0") == {"pay": [2, 0, 0]}
    assert pay_label("pay:2,0,0", result) == "Pay with Breeding Pool, Green ×2"


def test_a_refused_target_carries_the_engines_reason_as_its_note():
    """#94: Ground Seal makes a graveyard card untargetable, the engine
    refuses the pick and asks the same question again — with `note` on that
    one result. It rides to the request untouched; the question after it,
    which has none, says nothing."""
    asked = {
        "action_type": "GAME_TARGET",
        "response_type": "index",
        "message": "Select up to one instant or sorcery card from your graveyard",
        "choices": [{"index": 0, "id": "p41", "name": "Lidless Gaze", "target_type": "card", "zone": "graveyard"}],
    }
    reason = "Ground Seal: Cards in graveyards can't be the targets of spells or abilities."
    again = {**asked, "note": reason}
    assert decision_kind(again) == "target"
    assert decision_meta(again)["note"] == reason
    assert "note" not in decision_meta(asked)
    # The options are the same either way: the note is all that says the pick bounced.
    assert [o.id for o in options_for(again)] == [o.id for o in options_for(asked)]


_ATTACKERS = {
    "action_type": "GAME_SELECT",
    "response_type": "select",
    "combat_phase": "declare_attackers",
    "choices": [{"index": 0, "id": "p5", "name": "Grizzly Bears"}],
    "defenders": [{"id": "p241", "name": "AI1-1"}],
}
_BLOCKERS = {**_ATTACKERS, "combat_phase": "declare_blockers"}
_AMOUNT = {"action_type": "GAME_GET_AMOUNT", "response_type": "amount", "min": 0, "max": 7}
_MULTI = {
    "response_type": "multi_amount",
    "total_max": 3,
    "items": [{"description": "{G}", "max": 3}, {"description": "{U}", "max": 3}],
}
_MANA = {
    "action_type": "GAME_PLAY_MANA",
    "response_type": "select",
    "message": "Pay {1}{G}",
    "choices": [
        {"index": 0, "id": "p3", "name": "Forest", "choice_type": "tap_source"},
        {"index": 1, "id": "p4", "name": "Island", "choice_type": "tap_source"},
    ],
}
_TRIGGERS = {
    "action_type": "GAME_TARGET",
    "response_type": "select",
    "choices": [{"index": 0, "id": "a1", "name": "Meren"}, {"index": 1, "id": "a2", "name": "Ravos"}],
}
_CONFIRM = {"response_type": "boolean", "message": "Pay {1}?", "auto_answer_text": "Pay {1}?", "original_id": "x"}


@pytest.mark.parametrize(
    ("choice", "result"),
    [
        ("atk:all", _ATTACKERS),
        ("atk:p5", _ATTACKERS),
        ("atk:p5,p6", _ATTACKERS),
        ("atk:all>p241", _ATTACKERS),
        ("atk:p1>p241,p2>p242", _ATTACKERS),
        ("blk:p5:p1", _BLOCKERS),
        ("blk:p5:p1,p6:p2", _BLOCKERS),
        ("amt:0", _AMOUNT),
        ("amt:5", _AMOUNT),
        ("amt:7", _AMOUNT),
        ("amts:1,2", _MULTI),
        ("amts:,3", _MULTI),
        ("pay:0", _MANA),
        ("pay:0,1,1", _MANA),
        ("auto:1", _TRIGGERS),
        ("always:yes", _CONFIRM),
        ("always:no:text", _CONFIRM),
    ],
)
def test_accepts_answer_takes_every_answer_the_client_composes(choice, result):
    assert accepts_answer(choice, result)
    action_args_for(choice)  # and it parses


@pytest.mark.parametrize(
    ("choice", "result"),
    [
        # malformed — each of these raised out of the seat's loop (#114)
        ("amt:x", _AMOUNT),
        ("amt:", _AMOUNT),
        ("amt:²", _AMOUNT),
        ("amts:1,x", _MULTI),
        ("pay:a", _MANA),
        ("pay:", _MANA),
        ("pile:", {"response_type": "pile"}),
        ("pile:x", {"response_type": "pile"}),
        ("auto:x", _TRIGGERS),
        ("__undo__:x", _ATTACKERS),
        # well-formed, but not for this question
        ("amt:8", _AMOUNT),
        ("amt:-1", _AMOUNT),
        ("amt:3", _ATTACKERS),
        ("atk:p5", _BLOCKERS),
        ("blk:p5:p1", _ATTACKERS),
        ("amts:1,2,0", _MULTI),
        ("pay:2", _MANA),
        ("pay:0", _TRIGGERS),
        ("auto:2", _TRIGGERS),
        ("always:maybe", _CONFIRM),
        ("always:yes:ability", _CONFIRM),
        ("txt:Elf", _TRIGGERS),
        ("pile:1", _TRIGGERS),
        # the server's own markers have their own socket messages
        ("__undo__:1", _ATTACKERS),
        ("__take_back__", _MANA),
        ("__pass_until__:my_turn", _ATTACKERS),
        ("__repeat__:100000", _ATTACKERS),
        ("__concede__", _ATTACKERS),
        ("atk:p5;drop", _ATTACKERS),
        ("blk:p5", _BLOCKERS),
    ],
)
def test_accepts_answer_refuses_what_the_question_does_not_take(choice, result):
    assert not accepts_answer(choice, result)


def test_pay_label_names_an_unknown_source_by_its_number():
    assert pay_label("pay:0,9", _MANA).startswith("Pay with Forest")
    assert pay_label("pay:a", _MANA) == "Pay with a"
