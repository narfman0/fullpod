import pytest

from fullpod_server.game_config import normalize_game_config


def test_new_shape_passthrough():
    cfg = normalize_game_config({"seat": {"deck_id": "d1"}, "opponents": [{"bracket": "3"}, {}, {"precon_id": "p"}], "player_name": " Bob "})
    assert cfg["seat"] == {"deck_id": "d1"}
    assert cfg["opponents"] == [{"bracket": 3, "cpu": False}, {"cpu": False}, {"precon_id": "p", "cpu": False}]
    assert cfg["player_name"] == "Bob"


def test_flat_aliases_map_to_one_opponent():
    assert normalize_game_config({"deck_id": "d"})["opponents"] == [{"cpu": False}]
    assert normalize_game_config({"human_precon_id": "hp", "precon_id": "op"}) == {
        "mode": None, "seat": {"precon_id": "hp"}, "opponents": [{"precon_id": "op", "cpu": False}], "player_name": None,
    }
    assert normalize_game_config({"ai_deck_id": "x"})["opponents"] == [{"ai_deck_id": "x", "cpu": False}]
    assert normalize_game_config({"ai_bracket": 4})["opponents"] == [{"bracket": 4, "cpu": False}]
    assert normalize_game_config(None) == {"mode": None, "seat": {}, "opponents": [{"cpu": False}], "player_name": None}


def test_limits():
    with pytest.raises(AssertionError):
        normalize_game_config({"opponents": []})
    with pytest.raises(AssertionError):
        normalize_game_config({"opponents": [{}, {}, {}, {}]})
    with pytest.raises(AssertionError):
        normalize_game_config({"opponents": [{"bracket": 9}]})


def test_cpu_flag_per_opponent(monkeypatch):
    cfg = normalize_game_config({"opponents": [{"cpu": True}, {"precon_id": "p", "cpu": "1"}, {"bracket": 2}]})
    assert [o["cpu"] for o in cfg["opponents"]] == [True, True, False]
    import fullpod_server.game_config as gc

    monkeypatch.setattr(gc, "DEFAULT_CPU", True)
    assert normalize_game_config({"deck_id": "d"})["opponents"] == [{"cpu": True}]
    assert normalize_game_config({"opponents": [{"cpu": False}]})["opponents"][0]["cpu"] is False


def test_llm_off_forces_cpu_seats(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    cfg = normalize_game_config({"opponents": [{"ai_deck_id": "x", "cpu": False}, {"bracket": 3}]})
    assert [o["cpu"] for o in cfg["opponents"]] == [True, True]
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    cfg = normalize_game_config({"opponents": [{"ai_deck_id": "x", "cpu": False}]})
    assert cfg["opponents"][0]["cpu"] is False
