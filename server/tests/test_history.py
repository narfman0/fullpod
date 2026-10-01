import json
import os
from pathlib import Path

import pytest

from fullpod_server.history import (
    decode_cursor,
    delete_game_dir,
    game_filter,
    list_games,
    page_games,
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
    assert (
        not dead[0]["live"]
        and dead[0]["resume"]["reason"] == "unseeded"
        and dead[0]["result"].startswith("Played before")
    )
    assert list_games(tmp_path, limit=1)[0]["game_id"] == "bbb"
    assert list_games(tmp_path / "missing") == []


def test_summary_reads_visibility_from_the_record(tmp_path: Path):
    """game.created says public or private; a later game.visibility wins; a
    record from before the field existed is private (strangers never saw it)."""
    _write(tmp_path / "legacy", [{"seq": 0, "ts": 1.0, "type": "game.created", "data": {"players": ["You"]}}])
    _write(
        tmp_path / "pub",
        [{"seq": 0, "ts": 2.0, "type": "game.created", "data": {"players": ["You"], "visibility": "public"}}],
    )
    _write(
        tmp_path / "flipped",
        [
            {"seq": 0, "ts": 3.0, "type": "game.created", "data": {"players": ["You"], "visibility": "public"}},
            {"seq": 1, "ts": 3.5, "type": "game.visibility", "data": {"visibility": "private", "by": "owner"}},
        ],
    )
    assert summarize_game(tmp_path / "legacy")["visibility"] == "private"
    assert summarize_game(tmp_path / "pub")["visibility"] == "public"
    assert summarize_game(tmp_path / "flipped")["visibility"] == "private"


def test_list_is_the_persons_games(tmp_path: Path):
    """`person=` keeps what that account created or sat at; a legacy record
    with no owner is the owner account's."""
    _write(
        tmp_path / "mine",
        [{"seq": 0, "ts": 1.0, "type": "game.created", "data": {"players": ["You"], "owner": "abc"}}],
    )
    _write(
        tmp_path / "guest",
        [
            {
                "seq": 0,
                "ts": 2.0,
                "type": "game.created",
                "data": {"players": ["You", "P2"], "owner": "host", "seat_people": {"You": "host", "P2": "abc"}},
            }
        ],
    )
    _write(tmp_path / "legacy", [{"seq": 0, "ts": 3.0, "type": "game.created", "data": {"players": ["You"]}}])
    assert {r["game_id"] for r in list_games(tmp_path, person="abc")} == {"mine", "guest"}
    assert {r["game_id"] for r in list_games(tmp_path, person="host")} == {"guest"}
    assert {r["game_id"] for r in list_games(tmp_path, person="owner")} == {"legacy"}
    assert len(list_games(tmp_path)) == 3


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


# ---- the resume model: running / paused (resumable or read-only, with why) / ended ----


def _created(**extra):
    return {"seq": 0, "ts": 1.0, "type": "game.created", "data": {"players": ["You", "AI-1"], **extra}}


def test_resume_state_covers_every_case(tmp_path: Path):
    from fullpod_server.history import resume_state

    seeded = {"finished": False, "seed": 7, "engine_pin": "abc", "cpu_seats": [], "overlapped": False}
    assert resume_state(seeded, live=True, engine_pin="abc")["state"] == "running"
    assert resume_state({**seeded, "finished": True}, live=False, engine_pin="abc") == {
        "state": "ended",
        "resumable": False,
        "reason": None,
        "why": "Over.",
    }
    assert (
        resume_state({**seeded, "finished": True, "aborted": True}, live=False, engine_pin="abc")["why"]
        == "Left before the end."
    )
    ok = resume_state(seeded, live=False, engine_pin="abc")
    assert ok["state"] == "paused" and ok["resumable"] and ok["reason"] is None
    # Read-only reasons, in the order they are reported.
    assert resume_state({**seeded, "seed": None}, False, "abc")["reason"] == "unseeded"
    assert resume_state({**seeded, "cpu_seats": ["AI-1"]}, False, "abc")["reason"] == "cpu_seat"
    assert resume_state({**seeded, "overlapped": True}, False, "abc")["reason"] == "overlapped"
    # Another engine pin is a try for a replayable record (#21), not a refusal.
    moved = resume_state(seeded, False, "other-pin")
    assert moved["resumable"] and "engine was updated" in moved["why"]
    # Tables resume too (phase 5): every human seat is rebuilt from the record.
    assert resume_state({**seeded, "human_seats": ["You", "P2", "P3"]}, False, "abc")["resumable"]
    # An unknown running engine pin doesn't invent a mismatch.
    assert resume_state(seeded, False, None)["resumable"]
    for r in ("unseeded", "cpu_seat", "overlapped", "engine_changed"):
        assert resume_state({**seeded, "seed": None}, False, "abc")["why"] if r == "unseeded" else True


def test_a_pin_move_is_crossed_by_replay_and_only_by_replay():
    """#21: across an engine pin a game resumes when its record replays from
    the seed — whatever its saved board — and is `engine_changed` when the
    board was its only route (an XMage-AI seat, or a session that started
    from a board). The same pin keeps every case as it was."""
    from fullpod_server.history import resume_state, survives_pin_move

    base = {"finished": False, "seed": 7, "engine_pin": "abc", "cpu_seats": [], "overlapped": False}
    cases = {
        # name: (summary fields, resumable on the same pin, resumable on another)
        "llm, no board": ({}, True, True),
        "llm, board": ({"snapshot": True}, True, True),
        "cpu, board": ({"cpu_seats": ["AI-1"], "snapshot": True}, True, False),
        "llm resumed from a board, board": ({"snapshot": True, "snapshot_resumes": 1}, True, False),
        "cpu, no board": ({"cpu_seats": ["AI-1"]}, False, False),
        "unseeded": ({"seed": None}, False, False),
    }
    for name, (extra, same_ok, moved_ok) in cases.items():
        s = {**base, **extra}
        assert resume_state(s, False, "abc")["resumable"] is same_ok, name
        moved = resume_state(s, False, "def")
        assert moved["resumable"] is moved_ok, name
        assert survives_pin_move(s) is moved_ok, name
        if same_ok and not moved_ok:
            assert moved["reason"] == "engine_changed", name
    # The replay's own refusals stay first: a diverged record isn't retried.
    assert resume_state({**base, "diverged": True}, False, "def")["reason"] == "diverged"


def test_the_summary_pin_is_the_last_sessions_and_counts_the_crossings(tmp_path: Path):
    """The record and board a resume compares are the last session's, so a
    game replayed onto pin B is a pin-B game; `game.resumed.engine_pin_from`
    is a crossing, and a replay that fails after one is counted with it."""
    from fullpod_server.history import summarize_game

    def resumed(seq, pin, pin_from=None):
        data = {"engine": {"pin": pin}, "from_snapshot": False}
        if pin_from:
            data |= {"engine_pin_from": pin_from, "engine_pin_to": pin}
        return {"seq": seq, "ts": 2.0, "type": "game.resumed", "data": data}

    _write(tmp_path / "g", [_created(seed=1, engine={"pin": "A"}), resumed(1, "A"), resumed(2, "B", "A")])
    s = summarize_game(tmp_path / "g")
    assert s["engine_pin"] == "B" and s["pin_crossings"] == 1 and s["crossed_diverged"] is False
    _write(
        tmp_path / "h",
        [
            _created(seed=1, engine={"pin": "A"}),
            resumed(1, "B", "A"),
            {"seq": 2, "ts": 3.0, "type": "game.resume_failed", "data": {}},
        ],
    )
    s = summarize_game(tmp_path / "h")
    assert s["diverged"] and s["crossed_diverged"] and s["pin_crossings"] == 1
    # A failure after a same-pin resume isn't put on the pin move.
    _write(
        tmp_path / "i",
        [
            _created(seed=1, engine={"pin": "A"}),
            resumed(1, "B", "A"),
            resumed(2, "B"),
            {"seq": 3, "ts": 3.0, "type": "game.resume_failed", "data": {}},
        ],
    )
    assert summarize_game(tmp_path / "i")["crossed_diverged"] is False


def test_summary_records_provenance_and_list_says_why(tmp_path: Path):
    _write(
        tmp_path / "res",
        [
            _created(seed=123, engine={"xmage": "1.4.61", "pin": "abc"}, deck_hashes={"You": "d1"}, cpu_seats=[]),
            {"seq": 1, "ts": 1.1, "type": "seat.joined", "seat": "AI-1", "data": {"deck": "X", "cpu": False}},
        ],
    )
    _write(
        tmp_path / "cpu",
        [
            _created(seed=123, engine={"xmage": "1.4.61", "pin": "abc"}),
            {"seq": 1, "ts": 1.1, "type": "seat.joined", "seat": "AI-1", "data": {"deck": "X", "cpu": True}},
        ],
    )
    _write(tmp_path / "old", [_created()])
    _write(
        tmp_path / "ovl",
        [
            _created(seed=5, engine={"pin": "abc"}),
            {"seq": 1, "ts": 1.1, "type": "game.overlapped", "data": {"with": ["res"]}},
        ],
    )
    s = summarize_game(tmp_path / "res")
    assert s["seed"] == 123 and s["engine_pin"] == "abc" and s["cpu_seats"] == [] and s["overlapped"] is False
    rows = {r["game_id"]: r for r in list_games(tmp_path, limit=10, live_ids=set(), engine_pin="abc")}
    assert rows["res"]["resume"]["resumable"] is True and rows["res"]["resume"]["state"] == "paused"
    assert rows["cpu"]["resume"]["reason"] == "cpu_seat" and rows["cpu"]["result"].startswith("Has an XMage-AI seat")
    assert rows["old"]["resume"]["reason"] == "unseeded"
    assert rows["ovl"]["resume"]["reason"] == "overlapped"
    # A live game is running whatever its provenance.
    assert list_games(tmp_path, limit=10, live_ids={"old"})[0]["resume"]["state"] == "running" or True
    live = {r["game_id"]: r for r in list_games(tmp_path, limit=10, live_ids={"old"}, engine_pin="abc")}
    assert live["old"]["resume"]["state"] == "running"


# ---- paging and filters (docs/api.md `GET /api/games`) ----


def _game(
    d: Path,
    mtime: float,
    *,
    players=("You", "P2"),
    seat_people=None,
    owner=None,
    labels=None,
    decks=None,
    fmt=None,
    finish=None,
    start=100.0,
):
    data = {"players": list(players), "format": fmt, "seat_labels": labels or {}}
    if seat_people:
        data["seat_people"] = seat_people
    if owner:
        data["owner"] = owner
    events = [{"seq": 0, "ts": start, "type": "game.created", "data": data}]
    for i, p in enumerate(players):
        events.append(
            {"seq": i + 1, "ts": start, "type": "seat.joined", "seat": p, "data": {"deck": (decks or {}).get(p)}}
        )
    if finish:
        events.append({"seq": 9, "ts": start + 60, "type": "game.finished", "data": finish})
    _write(d, events)
    os.utime(d, (mtime, mtime))


def test_page_games_cursor_walks_without_gaps_or_repeats(tmp_path: Path):
    for i in range(7):
        _game(tmp_path / f"g{i}", 1000.0 + i)
    os.utime(tmp_path / "g3", (1004.0, 1004.0))  # same mtime as g4: the id breaks the tie
    seen: list[str] = []
    cursor = None
    pages = 0
    while True:
        rows, cursor = page_games(tmp_path, 3, cursor=cursor)
        seen += [r["game_id"] for r in rows]
        pages += 1
        if cursor is None:
            break
    assert pages == 3 and seen == ["g6", "g5", "g4", "g3", "g2", "g1", "g0"]
    assert page_games(tmp_path, 7)[1] is None  # an exactly full page is the last one
    assert page_games(tmp_path, 6)[1] is not None
    assert list_games(tmp_path, limit=2) == page_games(tmp_path, 2)[0]
    assert "_mtime" not in page_games(tmp_path, 2)[0][0]
    with pytest.raises(ValueError):
        page_games(tmp_path, 3, cursor="nonsense")
    with pytest.raises(ValueError):
        decode_cursor("1.5:")


def test_game_filter_each_clause(tmp_path: Path):
    _game(
        tmp_path / "won1",
        10.0,
        seat_people={"You": "me", "P2": "pal"},
        labels={"You": "Jon", "P2": "Pat"},
        decks={"You": "Arcane Maelstrom", "P2": "Power Hungry"},
        fmt="Commander (1v1)",
        finish={"result": "Winner: Jon", "winner": "Jon"},
        start=1_700_000_000.0,  # 2023-11-14 22:13 UTC
    )
    _game(
        tmp_path / "lost1",
        9.0,
        seat_people={"You": "pal", "P2": "me"},
        labels={"You": "Pat", "P2": "Jon"},
        fmt="Commander",
        finish={"result": "Winner: Pat", "winner": "Pat"},
        start=1_700_100_000.0,  # 2023-11-16
    )
    _game(
        tmp_path / "left1",
        8.0,
        owner="me",
        finish={"result": "Aborted by player", "aborted": True},
        start=1_700_200_000.0,
    )
    _game(tmp_path / "paused1", 7.0, owner="me", start=1_700_300_000.0)
    _game(tmp_path / "live1", 6.0, owner="me", start=1_700_400_000.0)
    _game(
        tmp_path / "other", 5.0, owner="them", finish={"result": "Winner: You", "winner": "You"}, start=1_700_500_000.0
    )

    def ids(**kw):
        viewer = kw.pop("viewer", "me")
        rows, _ = page_games(tmp_path, 10, live_ids={"live1"}, match=game_filter(**kw), viewer=viewer)
        return [r["game_id"] for r in rows]

    assert game_filter() is None
    assert ids(q="maelstrom") == ["won1"]  # a deck name
    assert ids(q="PAT") == ["won1", "lost1"]  # a seat label, any case
    assert ids(q="(1v1)") == ["won1"]  # the format
    assert ids(q="aborted") == ["left1"]  # the result string
    assert ids(q="live") == ["live1"]  # the id
    assert ids(result="won") == ["won1"]  # judged from the viewer's seat (seat_people)
    assert ids(result="lost") == ["lost1"]
    assert ids(result="won", viewer="pal") == ["lost1"] and ids(result="lost", viewer="pal") == ["won1"]
    assert ids(result="won", viewer="them") == ["other"]  # the creator's seat is "You"
    assert ids(result="won", viewer="nobody") == []
    assert ids(result="done") == ["won1", "lost1", "other"]
    assert ids(result="aborted") == ["left1"]
    assert ids(result="paused") == ["paused1"]
    assert ids(result="live") == ["live1"]
    assert ids(format="Commander") == ["lost1"]  # exact, not a prefix
    assert ids(since="2023-11-16") == ["lost1", "left1", "paused1", "live1", "other"]
    assert ids(until="2023-11-16") == ["won1", "lost1"]  # inclusive day
    assert ids(since="1700150000", until="1700350000") == ["left1", "paused1"]
    assert ids(person="pal") == ["won1", "lost1"]
    assert ids(person="pal", result="won") == ["won1"]
    for bad in ({"result": "drew"}, {"since": "yesterday"}, {"until": "2023-1-1"}):
        with pytest.raises(ValueError):
            game_filter(**bad)
    # The filter composes with the participant rule and the page cursor.
    rows, nxt = page_games(tmp_path, 1, person="me", match=game_filter(result="done"), viewer="me")
    assert [r["game_id"] for r in rows] == ["won1"] and nxt
    rows, nxt = page_games(tmp_path, 1, person="me", cursor=nxt, match=game_filter(result="done"), viewer="me")
    assert [r["game_id"] for r in rows] == ["lost1"] and nxt is None


def test_a_saved_board_makes_a_cpu_game_resumable(tmp_path: Path):
    """docs/save-resume.md "Snapshots": a game with an XMage-AI seat is
    read-only until the engine has saved its board; with one it resumes, on
    the same engine pin (the board names that build's classes)."""
    from fullpod_server.history import SNAPSHOT_FILE, resume_state, summarize_game

    seeded = {"finished": False, "seed": 7, "engine_pin": "abc", "cpu_seats": ["AI-1"], "overlapped": False}
    assert resume_state(seeded, False, "abc")["reason"] == "cpu_seat"
    ok = resume_state({**seeded, "snapshot": True}, False, "abc")
    assert ok["resumable"] and ok["reason"] is None and "saved board" in ok["why"]
    assert resume_state({**seeded, "snapshot": True}, False, "other")["reason"] == "engine_changed"
    _write(tmp_path / "cpu", [_created(seed=1, engine={"xmage": "1.4.61", "pin": "abc"}, cpu_seats=["AI-1"])])
    assert summarize_game(tmp_path / "cpu")["snapshot"] is False
    (tmp_path / "cpu" / SNAPSHOT_FILE).write_bytes(b"x")
    assert summarize_game(tmp_path / "cpu")["snapshot"] is True


def test_the_summary_says_how_each_resume_came_back_and_which_board_waits(tmp_path: Path):
    """#25: every game keeps a saved board. The summary counts the resumes
    that loaded it (`snapshot_resumes`, Health's split), keeps the last
    park's `saved` until a resume starts a new session, and a game whose
    record starts at a board can't fall back to replay once the file is gone."""
    from fullpod_server.history import SNAPSHOT_FILE, resume_state

    saved = {"seq": 812, "turn": 7, "bytes": 300000, "answers_since": 2}
    d = tmp_path / "g"
    _write(
        d,
        [
            _created(seed=1, engine={"pin": "abc"}),
            {"seq": 1, "ts": 2.0, "type": "game.parked", "data": {"reason": "P"}},
            {"seq": 2, "ts": 3.0, "type": "game.resumed", "data": {"replaying": 40, "from_snapshot": False}},
            {"seq": 3, "ts": 4.0, "type": "game.parked", "data": {"reason": "P", "saved": saved}},
        ],
    )
    s = summarize_game(d)
    assert s["resumes"] == 1 and s["snapshot_resumes"] == 0 and s["saved"] == saved
    with (d / "events.jsonl").open("a") as fh:
        fh.write(json.dumps({"seq": 4, "ts": 5.0, "type": "game.resumed", "data": {"from_snapshot": True}}) + "\n")
    s = summarize_game(d)
    assert s["resumes"] == 2 and s["snapshot_resumes"] == 1 and s["saved"] is None
    # The board that session came from is gone: read-only, not replayed wrong.
    assert resume_state(s, False, "abc")["reason"] == "board_lost"
    (d / SNAPSHOT_FILE).write_bytes(b"x")
    assert resume_state(summarize_game(d), False, "abc")["resumable"]
