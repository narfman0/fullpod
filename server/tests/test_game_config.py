import pytest

from fullpod_server.game_config import normalize_game_config


def test_new_shape_passthrough():
    cfg = normalize_game_config(
        {"seat": {"deck_id": "d1"}, "opponents": [{"bracket": "3"}, {}, {"precon_id": "p"}], "player_name": " Bob "}
    )
    assert cfg["seat"] == {"deck_id": "d1"}
    assert cfg["opponents"] == [{"bracket": 3, "cpu": True}, {"cpu": True}, {"precon_id": "p", "cpu": True}]
    assert cfg["player_name"] == "Bob"


def test_flat_aliases_map_to_one_opponent():
    assert normalize_game_config({"deck_id": "d"})["opponents"] == [{"cpu": True}]  # unspecified seat = XMage AI
    assert normalize_game_config({"human_precon_id": "hp", "precon_id": "op"}) == {
        "seat": {"precon_id": "hp"},
        "opponents": [{"precon_id": "op", "cpu": True}],
        "player_name": None,
        "visibility": "public",
    }
    assert normalize_game_config({"ai_deck_id": "x"})["opponents"] == [{"ai_deck_id": "x", "cpu": True}]
    assert normalize_game_config({"ai_bracket": 4})["opponents"] == [{"bracket": 4, "cpu": True}]
    assert normalize_game_config(None) == {
        "seat": {},
        "opponents": [{"cpu": True}],
        "player_name": None,
        "visibility": "public",
    }


def test_visibility_is_public_unless_asked():
    """A solo game is public by default; anything but "private" is public."""
    assert normalize_game_config({"visibility": "private"})["visibility"] == "private"
    assert normalize_game_config({"visibility": " Private "})["visibility"] == "private"
    assert normalize_game_config({"visibility": "secret"})["visibility"] == "public"
    assert normalize_game_config({"visibility": None})["visibility"] == "public"


def test_limits():
    with pytest.raises(AssertionError):
        normalize_game_config({"opponents": []})
    with pytest.raises(AssertionError):
        normalize_game_config({"opponents": [{}, {}, {}, {}]})
    with pytest.raises(AssertionError):
        normalize_game_config({"opponents": [{"bracket": 9}]})


def test_cpu_flag_per_opponent(monkeypatch):
    cfg = normalize_game_config({"opponents": [{"cpu": True}, {"precon_id": "p", "cpu": "1"}, {"bracket": 2}]})
    assert [o["cpu"] for o in cfg["opponents"]] == [True, True, True]
    assert normalize_game_config({"opponents": [{"cpu": False}]})["opponents"][0]["cpu"] is False


def test_llm_off_forces_cpu_seats(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    cfg = normalize_game_config({"opponents": [{"ai_deck_id": "x", "cpu": False}, {"bracket": 3}]})
    assert [o["cpu"] for o in cfg["opponents"]] == [True, True]
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    cfg = normalize_game_config({"opponents": [{"ai_deck_id": "x", "cpu": False}]})
    assert cfg["opponents"][0]["cpu"] is False
