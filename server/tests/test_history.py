import json
from pathlib import Path

from fullpod_server.history import (
    delete_game_dir,
    list_games,
    spend_by_game,
    summarize_game,
)


def _write(d: Path, events: list[dict]) -> None:
    d.mkdir(parents=True)
    (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))


def test_summarize_and_list(tmp_path: Path):
    _write(
        tmp_path / "aaa",
        [
            {
                "seq": 0,
                "ts": 100.0,
                "type": "game.created",
                "data": {
                    "players": ["You", "AI-1"],
                    "format": "Commander (1v1)",
                    "seat_labels": {"You": "Jon", "AI-1": "Prossh (CPU)"},
                },
            },
            {"seq": 1, "ts": 100.1, "type": "seat.joined", "seat": "You", "data": {"deck": "Arcane Maelstrom"}},
            {"seq": 2, "ts": 100.2, "type": "seat.joined", "seat": "AI-1", "data": {"deck": "Power Hungry"}},
            {"seq": 3, "ts": 101.0, "type": "engine.message", "data": {"text": "— Turn 1 (Jon) —"}},
            {"seq": 4, "ts": 102.0, "type": "engine.message", "data": {"text": "— Turn 7 (Prossh) —"}},
            {"seq": 5, "ts": 103.0, "type": "game.finished", "data": {"result": "Winner: Jon", "winner": "Jon"}},
        ],
    )
    _write(
        tmp_path / "bbb",
        [
            {
                "seq": 0,
                "ts": 200.0,
                "type": "game.created",
                "data": {"players": ["You"], "seat_labels": {"You": "You"}},
            },
        ],
    )
    (tmp_path / "junk").mkdir()  # no events file: skipped

    s = summarize_game(tmp_path / "aaa")
    assert s["turns"] == 7 and s["finished"] and s["winner"] == "Jon" and not s["aborted"]
    assert s["seats"] == [
        {"seat": "You", "label": "Jon", "deck": "Arcane Maelstrom"},
        {"seat": "AI-1", "label": "Prossh (CPU)", "deck": "Power Hungry"},
    ]
    assert s["started"] == 100.0 and s["ended"] == 103.0

    rows = list_games(tmp_path, limit=10, live_ids={"bbb"})
    assert [r["game_id"] for r in rows] == ["bbb", "aaa"]  # newest mtime first
    assert rows[0]["live"] and not rows[0]["finished"] and rows[0]["result"] is None
    # An unfinished game the server no longer holds died with a restart.
    dead = list_games(tmp_path, limit=10, live_ids=set())
    assert not dead[0]["live"] and dead[0]["result"] == "Lost with a server restart"
    assert list_games(tmp_path, limit=1)[0]["game_id"] == "bbb"
    assert list_games(tmp_path / "missing") == []


def test_summary_cache_tracks_file_changes(tmp_path: Path):
    d = tmp_path / "ccc"
    _write(d, [{"seq": 0, "ts": 1.0, "type": "game.created", "data": {"players": ["You"]}}])
    assert summarize_game(d)["finished"] is False
    with (d / "events.jsonl").open("a") as fh:
        fh.write(
            json.dumps(
                {"seq": 1, "ts": 2.0, "type": "game.finished", "data": {"result": "Aborted by player", "aborted": True}}
            )
            + "\n"
        )
    s = summarize_game(d)
    assert s["finished"] and s["aborted"] and s["result"] == "Aborted by player"


def test_spend_and_delete(tmp_path: Path):
    _write(
        tmp_path / "ddd",
        [
            {"seq": 0, "ts": 100.0, "type": "game.created", "data": {"players": ["You"]}},
            {"seq": 1, "ts": 160.0, "type": "game.finished", "data": {"result": "Winner: You", "winner": "You"}},
        ],
    )
    rows = list_games(tmp_path, spend={"ddd": 0.1234})
    assert rows[0]["usd"] == 0.1234 and rows[0]["duration"] == 60
    assert spend_by_game([{"game_id": "a", "usd": 0.5}, {"game_id": "a", "usd": 0.25}, {"usd": 9}]) == {"a": 0.75}
    assert delete_game_dir(tmp_path, "ddd") and not (tmp_path / "ddd").exists()
    assert delete_game_dir(tmp_path, "ddd") is False
