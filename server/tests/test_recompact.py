"""#80: `dbtool recompact` rewrites a finished game's recorded stream into
the current board format — printed text stripped under the rule its engine
pin supports, boards as verified changesets — and replaces it only once
the rewrite is proved the same game (recompact.py)."""

import asyncio
import gzip
import io
import json
import os
from pathlib import Path

import pytest

from fullpod_server import board_delta, dbtool, recompact
from fullpod_server.board_text import strip_printed
from fullpod_server.card_data import CardIndex
from fullpod_server.events import EventStream
from fullpod_server.history import summarize_game
from fullpod_server.storage import SqliteStore

# The head of fullpod-dev `5760aacd02d6` (seq 0-260, the player's name and
# id replaced) and its game.finished: a record from before #78 and #76 on
# pin a0f96ab, before #79, with the Gitrog player's Urborg turning every
# opponent's land into a Swamp too — which no opponent's permanent says
# but by its rules text.
FIXTURE = Path(__file__).parent / "data" / "recompact" / "5760-head.events.jsonl.gz"
OLD_PIN = "a0f96ab0d1b8131579cd73f2452ae6e0dc9698ff"
NEW_PIN = "86f5db1659c2a61f5567dbcdd5404b21eb5e11fe"
FOREST = ["{T}: Add {G}.", "{T}: Add {B}."]


def _names(lines: list[str]) -> set[str]:
    out: set[str] = set()
    for line in lines:
        ev = json.loads(line)
        for p in (ev.get("data") or {}).get("board") or []:
            for zone in ("hand", "battlefield", "graveyard", "exile", "commanders"):
                out |= {c["name"] for c in p.get(zone) or [] if isinstance(c, dict) and c.get("name")}
    return out


def _index(tmp: Path, names) -> CardIndex:
    bulk = tmp / "bulk.jsonl"
    cards = [
        {
            "oracle_id": f"o-{i}",
            "name": n,
            "layout": "normal",
            "cmc": 1,
            "type_line": "Card",
            "oracle_text": "",
            "color_identity": [],
            "legalities": {"commander": "legal"},
        }
        for i, n in enumerate(sorted(names))
    ]
    bulk.write_text("".join(json.dumps(c) + "\n" for c in cards))
    idx = CardIndex(db_path=tmp / "cards.sqlite3", bulk=bulk, flavor_names=tmp / "none.json")
    idx.build()
    return idx


@pytest.fixture(scope="module")
def recorded() -> list[str]:
    with gzip.open(FIXTURE, "rt", encoding="utf-8") as f:
        return f.readlines()


@pytest.fixture(scope="module")
def index(tmp_path_factory, recorded) -> CardIndex:
    return _index(tmp_path_factory.mktemp("cards"), _names(recorded) | {"Sol Ring", "Forest"})


@pytest.fixture
def home(tmp_path, monkeypatch, index) -> Path:
    monkeypatch.setenv("FULLPOD_CARD_DB", str(index.db_path))
    monkeypatch.delenv("FULLPOD_DB_URL", raising=False)
    (tmp_path / "games").mkdir()
    return tmp_path


def _game(home: Path, game_id: str, lines: list[str]) -> Path:
    d = home / "games" / game_id
    d.mkdir()
    (d / "events.jsonl").write_text("".join(lines), encoding="utf-8")
    os.utime(d, (1_700_000_000, 1_700_000_000))
    return d


def _run(home: Path, *args: str) -> tuple[int, str]:
    out = io.StringIO()
    url = f"sqlite:///{home / 'fullpod.sqlite3'}"
    games, cards = home / "games", dbtool.cards_db(home)
    if "--drop-originals" in args:
        return dbtool.drop_originals(games, url, out=out), out.getvalue()
    ids = [args[i + 1] for i, a in enumerate(args) if a == "--game"] or None
    return dbtool.recompact(games, url, cards, ids, "--dry-run" in args, out=out), out.getvalue()


def _line(text: str, game_id: str) -> str:
    return next(line for line in text.splitlines() if line.startswith(game_id))


def _boards(path: Path) -> dict[int, tuple[dict, list]]:
    """seq -> (the event's data without its board, the board it folds to)."""
    fold = board_delta.Fold()
    out = {}
    for line in path.read_text().splitlines():
        ev = json.loads(line)
        board = fold.event(ev)
        if board is not None:
            out[ev["seq"]] = ({k: v for k, v in ev["data"].items() if k not in ("board", "board_delta")}, board)
    return out


def test_a_recorded_stream_converts_and_reads_as_the_stripped_original(home, index, recorded):
    d = _game(home, "5760aacd02d6", recorded)
    before = (d / "events.jsonl").read_bytes()
    dir_mtime = d.stat().st_mtime_ns
    summary = summarize_game(d)
    code, text = _run(home)
    assert code == 0, text
    cols = _line(text, "5760aacd02d6").split()
    assert cols[-1] == "ok" and int(cols[1]) == len(before) and int(cols[2]) < len(before) // 2

    assert (d / "events.jsonl.orig").read_bytes() == before
    assert not (d / "events.jsonl.new").exists()
    assert d.stat().st_mtime_ns == dir_mtime  # a scan's order and a backfill's `touched`
    assert summarize_game(d) == summary

    # Every other event is the same bytes; every board folds to the original
    # stripped under #78's rule (the pin is a0f96ab), with nothing whole left.
    new = (d / "events.jsonl").read_text().splitlines()
    old = before.decode().splitlines()
    assert len(new) == len(old)
    for a, b in zip(old, new, strict=True):
        if json.loads(a)["type"] != "board.state":
            assert a == b
        else:
            assert "board" not in json.loads(b)["data"]
    want, got = _boards(d / "events.jsonl.orig"), _boards(d / "events.jsonl")
    assert want.keys() == got.keys() and len(got) > 40
    for seq, (rest, board) in want.items():
        stripped = strip_printed({**rest, "board": board}, index, opponents_flagged=False)
        assert {**got[seq][0], "board": got[seq][1]} == stripped, seq

    # The opponents' lands under Urborg read {B} only in their rules: kept.
    _, board = got[226]
    hazel = next(p for p in board if p["name"].startswith("Hazel"))
    forest = next(c for c in hazel["battlefield"] if c["name"] == "Forest")
    assert forest["rules"] == FOREST and "modified" not in forest
    # ...which #79's rule, wrong for this pin, would have dropped.
    rest, original = want[226]
    loose = strip_printed({**rest, "board": original}, index)["board"]
    hazel = next(p for p in loose if p["name"].startswith("Hazel"))
    assert "rules" not in next(c for c in hazel["battlefield"] if c["name"] == "Forest")
    # The viewer's own plain permanents lost theirs.
    you = next(p for p in board if p.get("is_you"))
    assert any("rules" not in c for c in you["battlefield"])

    # A second run leaves it alone; so does every reader that folds.
    code, text = _run(home)
    assert code == 0 and "skipped: events.jsonl.orig is there" in _line(text, "5760aacd02d6")
    stream = EventStream.load(d / "events.jsonl")
    assert stream.board("You") == got[max(got)][1]


def test_dry_run_verifies_and_replaces_nothing(home, recorded):
    d = _game(home, "g1", recorded)
    before = (d / "events.jsonl").read_bytes()
    code, text = _run(home, "--dry-run")
    assert code == 0 and _line(text, "g1").endswith("ok") and "would convert  1" in text
    assert (d / "events.jsonl").read_bytes() == before
    assert sorted(p.name for p in d.iterdir()) == ["events.jsonl"]


def test_a_mismatch_leaves_the_stream_untouched(home, recorded, monkeypatch):
    """A rewrite that would show one board wrong is not used: the game is
    listed as failed, its stream stays the bytes it was, nothing is kept."""
    real = board_delta.encode
    calls = []

    def wrong(prev, data):
        enc = real(prev, data)
        calls.append(1)
        if len(calls) == 20:  # one board's delta drops every player
            bad = {k: v for k, v in enc.data.items() if k != "board"}
            return board_delta.Encoded({**bad, "board_delta": {"seats": []}}, enc.board)
        return enc

    monkeypatch.setattr(recompact, "_encode", wrong)
    d = _game(home, "g1", recorded)
    before = (d / "events.jsonl").read_bytes()
    code, text = _run(home)
    assert code == 1
    assert "failed: seq " in _line(text, "g1") and "failed     1: g1" in text
    assert (d / "events.jsonl").read_bytes() == before
    assert sorted(p.name for p in d.iterdir()) == ["events.jsonl"]


def test_a_stream_that_grows_meanwhile_is_left_alone(home, recorded, monkeypatch):
    real = recompact.summarize_game
    d = _game(home, "g1", recorded)

    def appended(game_dir, stream="events.jsonl"):
        summary = real(game_dir, stream)
        if stream == recompact.NEW:
            # The owner hides the game after it was verified, before the rename.
            with open(d / "events.jsonl", "a") as f:
                f.write('{"seq":262,"ts":0,"type":"game.visibility","data":{"visibility":"private"}}\n')
        return summary

    monkeypatch.setattr(recompact, "summarize_game", appended)
    code, text = _run(home)
    assert code == 1 and "the stream changed while it was converted" in _line(text, "g1")
    assert not (d / "events.jsonl.orig").exists()


def _ev(seq: int, type: str, data: dict, seat: str | None = None) -> str:
    e = {"seq": seq, "ts": 1.0 + seq, "type": type, "data": data}
    if seat is not None:
        e["seat"] = seat
    return json.dumps(e, separators=(",", ":")) + "\n"


def _board(seq: int, life: int) -> dict:
    """A viewer with no Sol Ring or Forest of their own, and an opponent
    with a plain Sol Ring and a Forest under the viewer's Urborg, neither
    flagged."""
    return {
        "game_seq": seq,
        "board": [
            {"name": "Player", "seat": "You", "is_you": True, "life": life, "hand": [], "battlefield": []},
            {
                "name": "CPU",
                "seat": "AI-1",
                "is_you": False,
                "life": 40,
                "battlefield": [
                    {"id": "p50", "name": "Sol Ring", "rules": ["{T}: Add {C}{C}."]},
                    {"id": "p51", "name": "Forest", "rules": FOREST},
                ],
            },
        ],
    }


def _session_game(home: Path, game_id: str, created_pin: str | None, resumed_pin: str | None = None) -> Path:
    lines = [_ev(0, "game.created", {"players": ["You", "AI-1"], "engine": {"pin": created_pin}})]
    lines.append(_ev(1, "board.state", _board(1, 40), "You"))
    if resumed_pin is not None:
        lines.append(_ev(2, "game.resumed", {"engine": {"pin": resumed_pin}}))
    lines.append(_ev(len(lines), "board.state", _board(3, 39), "You"))
    lines.append(_ev(len(lines), "game.finished", {"result": "You won"}))
    return _game(home, game_id, lines)


def _opponent(path: Path) -> list[dict]:
    """The opponent's battlefield on each board, in order."""
    return [b[1][1]["battlefield"] for _, b in sorted(_boards(path).items())]


def test_a_board_from_before_79_keeps_an_opponents_unflagged_text(home):
    """On a0f96ab nothing compared an opponent's permanent with its card,
    so neither its Forest under Urborg nor its plain Sol Ring is known to
    be printed: both keep their rules. On 86f5db1 an unflagged one is its
    printed self, and the same board drops both. A resume onto the new pin
    changes the rule from its first board on."""
    _session_game(home, "old", OLD_PIN)
    _session_game(home, "new", NEW_PIN)
    _session_game(home, "nopin", None)
    _session_game(home, "crossed", OLD_PIN, resumed_pin=NEW_PIN)
    code, text = _run(home)
    assert code == 0, text
    games = home / "games"
    for gid in ("old", "nopin"):
        assert [[c.get("rules") for c in bf] for bf in _opponent(games / gid / "events.jsonl")] == [
            [["{T}: Add {C}{C}."], FOREST]
        ] * 2
    assert all("rules" not in c for bf in _opponent(games / "new" / "events.jsonl") for c in bf)
    first, second = _opponent(games / "crossed" / "events.jsonl")
    assert all("rules" in c for c in first) and all("rules" not in c for c in second)


def test_unfinished_and_compact_games_are_skipped(home, recorded):
    unfinished = [line for line in recorded if json.loads(line)["type"] != "game.finished"]
    _game(home, "parked", unfinished)
    _game(home, "running", recorded)  # finished in its stream, but a session holds it
    SqliteStore(home / "fullpod.sqlite3").put("games", "running", {"game_id": "running", "state": "running"})
    # A game written since #76: its boards are deltas already.
    d = home / "games" / "compact"
    d.mkdir()
    stream = EventStream(jsonl_path=d / "events.jsonl")

    async def write():
        await stream.append("game.created", {"players": ["You"], "engine": {"pin": NEW_PIN}})
        await stream.append("board.state", _board(1, 40), seat="You")
        await stream.append("game.finished", {"result": "You won"})

    asyncio.run(write())
    before = {gid: (home / "games" / gid / "events.jsonl").read_bytes() for gid in ("parked", "running", "compact")}
    code, text = _run(home)
    assert code == 0, text
    assert _line(text, "parked").endswith("skipped: parked")
    assert _line(text, "running").endswith("skipped: running")
    assert _line(text, "compact").endswith("skipped: no full boards")
    assert "skipped    3, 1 no full boards, 1 parked, 1 running" in text
    for gid, b in before.items():
        assert (home / "games" / gid / "events.jsonl").read_bytes() == b
        assert not (home / "games" / gid / "events.jsonl.orig").exists()


def test_one_game_by_id_and_an_unknown_one_refused(home, recorded):
    _game(home, "a", recorded)
    _game(home, "b", recorded)
    code, text = _run(home, "--game", "b", "--dry-run")
    assert code == 0 and "\nb " in text and "\na " not in text
    code, text = _run(home, "--game", "zzz")
    assert code == 2 and "no game zzz" in text


def test_without_a_card_index_nothing_is_converted(home, recorded, monkeypatch, tmp_path):
    monkeypatch.setenv("FULLPOD_CARD_DB", str(tmp_path / "missing.sqlite3"))
    d = _game(home, "g1", recorded)
    code, text = _run(home)
    assert code == 2 and "no card index" in text
    assert sorted(p.name for p in d.iterdir()) == ["events.jsonl"]


def test_an_original_is_dropped_only_once_the_bucket_holds_the_converted_game(home, recorded):
    """`--drop-originals` asks the archive, per game, whether the bucket's
    copy is exactly the directory here (`GameArchive.stored_is_current`):
    nothing stored keeps the original, a stored copy of the converted
    stream lets it go, and a copy older than the stream here keeps it."""
    from fullpod_server import backup
    from fullpod_server.blobs import from_env
    from fullpod_server.games_index import GamesIndex

    url = f"sqlite:///{home / 'fullpod.sqlite3'}"
    a, b = _game(home, "g1", recorded), _game(home, "g2", recorded)
    GamesIndex(home / "games", SqliteStore(home / "fullpod.sqlite3")).backfill()
    assert _run(home)[0] == 0
    code, text = _run(home, "--drop-originals")
    assert code == 1 and "originals  2" in text and "kept       2" in text, text
    assert (a / "events.jsonl.orig").exists() and (b / "events.jsonl.orig").exists()
    # The bucket gets both converted games, never their originals.
    assert backup.now(home, url, out=io.StringIO()) == 0
    assert not [k for k in from_env().list("games/") if ".orig" in k]
    # g2 changes after its upload (the owner hid it): its copy is older now.
    with (b / "events.jsonl").open("a") as f:
        f.write(json.dumps({"seq": 10**6, "ts": 1.0, "type": "engine.message", "data": {"text": "late"}}) + "\n")
    code, text = _run(home, "--drop-originals")
    assert code == 1 and "g1  dropped" in text and "g2  kept" in text, text
    assert not (a / "events.jsonl.orig").exists() and (b / "events.jsonl.orig").exists()


def test_the_cli_parses_its_verb(home, recorded):
    d = _game(home, "g1", recorded)
    assert dbtool.main(["recompact", "--home", str(home), "--dry-run"]) == 0
    assert not (d / "events.jsonl.orig").exists()
    assert dbtool.main(["recompact", "--home", str(home), "--game", "g1"]) == 0
    assert (d / "events.jsonl.orig").exists()
    assert dbtool.main(["recompact", "--home", str(home), "--drop-originals"]) == 1
