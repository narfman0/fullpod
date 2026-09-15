import pytest

from fullpod_server.game_config import normalize_game_config


def test_new_shape_passthrough():
    cfg = normalize_game_config({"seat": {"deck_id": "d1"}, "opponents": [{"bracket": "3"}, {}, {"precon_id": "p"}], "player_name": " Bob "})
    assert cfg["seat"] == {"deck_id": "d1"}
    assert cfg["opponents"] == [{"bracket": 3}, {}, {"precon_id": "p"}]
    assert cfg["player_name"] == "Bob"


def test_flat_aliases_map_to_one_opponent():
    assert normalize_game_config({"deck_id": "d"})["opponents"] == [{}]
    assert normalize_game_config({"human_precon_id": "hp", "precon_id": "op"}) == {
        "mode": None, "seat": {"precon_id": "hp"}, "opponents": [{"precon_id": "op"}], "player_name": None,
    }
    assert normalize_game_config({"ai_deck_id": "x"})["opponents"] == [{"ai_deck_id": "x"}]
    assert normalize_game_config({"ai_bracket": 4})["opponents"] == [{"bracket": 4}]
    assert normalize_game_config(None) == {"mode": None, "seat": {}, "opponents": [{}], "player_name": None}


def test_limits():
    with pytest.raises(AssertionError):
        normalize_game_config({"opponents": []})
    with pytest.raises(AssertionError):
        normalize_game_config({"opponents": [{}, {}, {}, {}]})
    with pytest.raises(AssertionError):
        normalize_game_config({"opponents": [{"bracket": 9}]})
