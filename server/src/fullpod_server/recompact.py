"""A recorded game's stream rewritten into the current board format (#80;
`python -m fullpod_server.dbtool recompact`, docs/replay-notation.md
"Recorded games are re-encoded").

A stream written before #78 and #76 stores every board whole, with every
card's rules text. `compact` writes the same stream with each board
stripped of the printed text the card index supplies (`board_text`) and
stored as a changeset against the seat's previous board (`board_delta.
encode`, digests included) — what `EventStream.append` writes today. Every
other line is copied byte for byte.

- **The rule a board was recorded under.** A board is stripped with the
  rule its session's engine supports: the pin from `game.created`, then
  each `game.resumed` (`history.summarize_game` reads it the same way).
  `board_text.flags_opponents(pin)` gives #79's rule only to a pin known to
  flag opponents' permanents; any other pin gets #78's.
- **Verified before it replaces anything.** `verify` reads the original and
  the rewrite side by side: every line that is not a board is the same
  bytes; every board.state has the same envelope (seq, ts, type, seat),
  and its data with the board folded from the rewrite (`board_delta.Fold`)
  equals the original's data with the original board folded and stripped —
  canonical JSON, byte for byte — and each delta's digest is the board it
  makes. Then `history.summarize_game` of both must be equal, so the
  game's `games` index row, which is that summary, stays what it is.
- **Replaced atomically.** The rewrite is `events.jsonl.new`; the original
  is hard-linked to `events.jsonl.orig` and the rewrite renamed over
  `events.jsonl`, so the stream is never missing or half-written. The
  file's and the directory's mtimes are put back (a directory's mtime is a
  scan's order and a backfilled row's `touched`). The stream is stat'ed
  again just before the rename; one that grew meanwhile is left alone.
- **Streamed.** Both passes read a line at a time and hold only each seat's
  current board, so a 90 MB record costs what one board does.
"""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import zip_longest
from pathlib import Path

from fullpod_server import board_delta
from fullpod_server.board_text import flags_opponents, strip_printed
from fullpod_server.history import summarize_game

EVENTS = "events.jsonl"
NEW = "events.jsonl.new"
ORIG = "events.jsonl.orig"
_BOARD_KEYS = ("board", "board_delta")

# The writer's encoding, one name so a test can make it wrong.
_encode: Callable[[board_delta.Board | None, dict], board_delta.Encoded] = board_delta.encode


@dataclass
class Result:
    """What `recompact_game` did with one game."""

    game_id: str
    before: int
    after: int | None = None
    boards: int | None = None
    status: str = "ok"  # ok | skipped | failed
    reason: str | None = None
    problems: list[str] = field(default_factory=list)


def _parse(line: str) -> dict | None:
    try:
        ev = json.loads(line)
    except ValueError:
        return None
    return ev if isinstance(ev, dict) else None


def _session_pin(ev: dict | None, pin: str | None) -> str | None:
    """The engine pin the stream is being written on after `ev`."""
    if ev is None:
        return pin
    t = ev.get("type")
    if t == "game.created" or t == "game.resumed":
        engine = (ev.get("data") or {}).get("engine") or {}
        return engine.get("pin") or pin
    return pin


def _rest(data: dict) -> dict:
    return {k: v for k, v in data.items() if k not in _BOARD_KEYS}


def _stripped(ev: dict, fold: board_delta.Fold, pin: str | None, index: object) -> dict | None:
    """The board.state's data as the current writer would store it before
    encoding: the original board (folded from `fold`, which this feeds)
    stripped under the session's rule. None for a board.state with no board."""
    board = fold.event(ev)
    if board is None:
        return None
    data = {**_rest(ev.get("data") or {}), "board": board}
    return strip_printed(data, index, opponents_flagged=flags_opponents(pin))


def compact(src: Path, dst: Path, index: object) -> tuple[int, int]:
    """Write `src` re-encoded to `dst`. Returns (board.state events, how
    many of them carried a full board)."""
    fold = board_delta.Fold()
    current: dict[str, board_delta.Board] = {}
    pin: str | None = None
    boards = full = 0
    with open(src, encoding="utf-8") as fin, open(dst, "w", encoding="utf-8") as fout:
        for line in fin:
            ev = _parse(line)
            if ev is None or ev.get("type") != "board.state":
                pin = _session_pin(ev, pin)
                fout.write(line)
                continue
            boards += 1
            full += isinstance((ev.get("data") or {}).get("board"), list)
            want = _stripped(ev, fold, pin, index)
            if want is None:
                fout.write(line)
                continue
            chain = board_delta.chain_of(ev.get("seat"))
            enc = _encode(current.get(chain), want)
            current[chain] = enc.board
            out = json.dumps({**ev, "data": enc.data}, separators=(",", ":"))
            fout.write(out + ("\n" if line.endswith("\n") else ""))
        fout.flush()
        os.fsync(fout.fileno())
    return boards, full


def verify(src: Path, dst: Path, index: object, limit: int = 5) -> list[str]:
    """Where `dst` is not `src` re-encoded (module docstring); empty when it is."""
    problems: list[str] = []
    fold_src, fold_dst = board_delta.Fold(), board_delta.Fold()
    pin: str | None = None
    with open(src, encoding="utf-8") as a, open(dst, encoding="utf-8") as b:
        for n, (la, lb) in enumerate(zip_longest(a, b)):
            if len(problems) >= limit:
                problems.append("…")
                break
            if la is None or lb is None:
                problems.append(f"line {n}: the rewrite has {'more' if la is None else 'fewer'} lines")
                break
            ea = _parse(la)
            if ea is None or ea.get("type") != "board.state":
                pin = _session_pin(ea, pin)
                if la != lb:
                    problems.append(f"line {n}: not the original event")
                continue
            eb = _parse(lb)
            seq = ea.get("seq")
            if eb is None or {k: v for k, v in ea.items() if k != "data"} != {
                k: v for k, v in eb.items() if k != "data"
            }:
                problems.append(f"seq {seq}: not the original board.state")
                continue
            want = _stripped(ea, fold_src, pin, index)
            got_board = fold_dst.event(eb)
            if want is None:
                if la != lb:
                    problems.append(f"seq {seq}: a board.state without a board changed")
                continue
            if got_board is None:
                problems.append(f"seq {seq}: the rewrite makes no board")
                continue
            got = {**_rest(eb.get("data") or {}), "board": got_board}
            if board_delta.canonical(got) != board_delta.canonical(want):
                where = board_delta.diff_paths(got, want, path="data", limit=3)
                problems.append(f"seq {seq}: the board differs at {', '.join(where) or 'json types'}")
                continue
            delta = (eb.get("data") or {}).get("board_delta")
            if isinstance(delta, dict) and delta.get("digest") != board_delta.digest(got_board):
                problems.append(f"seq {seq}: the digest is not the board's")
    return problems


def recompact_game(game_dir: Path, index: object, *, dry_run: bool = False) -> Result:
    """Rewrite one finished game's stream (module docstring). The caller
    decides the game is finished; this decides whether it needs it."""
    path, new, orig = game_dir / EVENTS, game_dir / NEW, game_dir / ORIG
    st = path.stat()
    res = Result(game_dir.name, before=st.st_size)
    if orig.exists():
        res.status, res.reason = "skipped", f"{ORIG} is there (converted before)"
        return res
    dir_st = game_dir.stat()
    try:
        res.boards, full = compact(path, new, index)
        if not full:
            res.status, res.reason = "skipped", "no full boards"
            return res
        res.after = new.stat().st_size
        if res.after >= res.before:
            res.status, res.reason = "skipped", "no smaller"
            return res
        res.problems = verify(path, new, index)
        if res.problems:
            res.status, res.reason = "failed", res.problems[0]
            return res
        was, now = summarize_game(game_dir), summarize_game(game_dir, NEW)
        if was != now:
            differ = sorted(k for k in set(was or {}) | set(now or {}) if (was or {}).get(k) != (now or {}).get(k))
            res.status, res.reason = "failed", f"the summary differs: {', '.join(differ)}"
            return res
        if dry_run:
            return res
        again = path.stat()
        if (again.st_size, again.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
            res.status, res.reason = "failed", "the stream changed while it was converted"
            return res
        try:
            os.link(path, orig)
        except OSError:
            res.status, res.reason = "failed", f"could not keep the original as {ORIG}"
            return res
        os.replace(new, path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
        _fsync_dir(game_dir)
        return res
    finally:
        new.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            os.utime(game_dir, ns=(dir_st.st_atime_ns, dir_st.st_mtime_ns))


def _fsync_dir(d: Path) -> None:
    with contextlib.suppress(OSError):
        fd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
