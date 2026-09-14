"""Tests for the pure ActionResult ⇄ decision translation."""

from fullpod_server.bridge_protocol import (
    action_args_for,
    is_game_over,
    options_for,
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
