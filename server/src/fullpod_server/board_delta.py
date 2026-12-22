"""Boards in the stream as verified changesets (#76, docs/replay-notation.md
"Boards are changesets").

A `board.state` stores its board as `board_delta`: what changed since the
same seat's previous board. The first board of a seat is the delta from an
empty board, and there are no periodic full copies — the writer proves each
delta right instead (`encode`). A full `board` on an event means "replace":
every stream written before #76, and the one-event reset the writer falls
back to when a delta fails its check.

The delta (every part present only when it says something):

    {"seats":   [key, ...],          # player order, when it changed
     "add":     {key: player},       # a player new on this board, whole
     "players": {key: {"set": {field: value}, "unset": [field],
                       "zones": {zone: {"add": [card], "at": [index],
                                        "change": {id: {"set": {...}, "unset": [...]}},
                                        "remove": [id],
                                        "order": [id]}}}},
     "digest":  "sha256 of the board it makes, 16 hex"}

A player's key is its `seat` (the stream seat id, `seat_loop._seated`),
else its `name`, else `#<index>`. A zone is any field whose value is a list
of cards with distinct string ids on both boards — hand, battlefield,
graveyard, exile, commanders; anything else (a zone appearing or going
away, `top_card`, `land_drops`) is a field, set whole. A card's changed
fields are set whole too. A zone's order is written only when it is not
the order the reader gets without it. The cards that stay keep their
order (the engine has never been seen to reorder them; when it does,
`order` lists the zone's ids), and an added card goes at the end unless
`at` says where — the engine keeps a battlefield grouped, so a new token
lands beside its kind.

The digest is over the canonical JSON of the board (sorted keys, no
spaces, UTF-8): what the writer compared, and what a reader that folds a
board can check it against. A redacted delta carries none (`redact_delta`).
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from collections import OrderedDict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullpod_server import face_down

logger = logging.getLogger(__name__)

DIGEST_HEX = 16
# What a spectator's copy of another seat's board never has (`redact_board`).
PRIVATE = ("hand", "is_you")

Board = list[Any]


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def digest(board: object) -> str:
    return hashlib.sha256(canonical(board)).hexdigest()[:DIGEST_HEX]


def chain_of(seat: str | None) -> str:
    """Whose run of boards an event belongs to: its seat, "You" for a record
    older than seats on events (the client's rule, `Board.latestBoard`)."""
    return "You" if seat is None else seat


def player_key(player: dict, i: int) -> str:
    return str(player.get("seat") or player.get("name") or f"#{i}")


def _keys(board: object) -> list[str] | None:
    if not isinstance(board, list) or not all(isinstance(p, dict) for p in board):
        return None
    keys = [player_key(p, i) for i, p in enumerate(board)]
    return keys if len(set(keys)) == len(keys) else None


def _cards(value: object) -> dict[str, dict] | None:
    """A zone as id -> card, or None when the value isn't a list of cards
    with distinct string ids (then it is a field like any other)."""
    if not isinstance(value, list):
        return None
    out: dict[str, dict] = {}
    for c in value:
        if not isinstance(c, dict):
            return None
        cid = c.get("id")
        if not isinstance(cid, str) or cid in out:
            return None
        out[cid] = c
    return out


def _fields(prev: dict, new: dict, skip: set[str] | frozenset[str] = frozenset()) -> dict:
    out: dict = {}
    changed = {k: v for k, v in new.items() if k not in skip and (k not in prev or prev[k] != v)}
    gone = [k for k in prev if k not in skip and k not in new]
    if changed:
        out["set"] = changed
    if gone:
        out["unset"] = gone
    return out


def _zone(prev: dict[str, dict], new_list: list, new: dict[str, dict]) -> dict:
    out: dict = {}
    removed = [i for i in prev if i not in new]
    added = [c for c in new_list if c["id"] not in prev]
    changed = {i: _fields(prev[i], c) for i, c in new.items() if i in prev and prev[i] != c}
    kept = [i for i in prev if i in new]
    actual = [c["id"] for c in new_list]
    if added:
        out["add"] = added
    if changed:
        out["change"] = changed
    if removed:
        out["remove"] = removed
    if [i for i in actual if i in prev] != kept:
        out["order"] = actual  # the cards that stayed moved among themselves
    elif added:
        # The engine sorts a battlefield (a new token goes beside its kind,
        # not at the end): where each added card lands, unless at the end.
        at = [n for n, c in enumerate(new_list) if c["id"] not in prev]
        if at != list(range(len(kept), len(actual))):
            out["at"] = at
    return out


def _player(prev: dict, new: dict) -> dict:
    zones: dict = {}
    zone_keys: set[str] = set()
    for k, v in new.items():
        if k not in prev:
            continue
        old = prev[k]
        if old == v:
            continue
        before, after = _cards(old), _cards(v)
        if before is not None and after is not None:
            zone_keys.add(k)
            if z := _zone(before, v, after):
                zones[k] = z
    out = _fields(prev, new, zone_keys)
    if zones:
        out["zones"] = zones
    return out


def diff(prev: Board, new: Board) -> dict | None:
    """The delta from `prev` to `new`, without its digest; None when a board
    can't be keyed (players that aren't dicts, two players with one key)."""
    prev_keys, new_keys = _keys(prev), _keys(new)
    if prev_keys is None or new_keys is None:
        return None
    before = dict(zip(prev_keys, prev, strict=True))
    out: dict = {}
    if prev_keys != new_keys:
        out["seats"] = new_keys
    added: dict = {}
    changed: dict = {}
    for k, p in zip(new_keys, new, strict=True):
        q = before.get(k)
        if q is None:
            added[k] = p
        elif q != p and (d := _player(q, p)):
            changed[k] = d
    if added:
        out["add"] = added
    if changed:
        out["players"] = changed
    return out


def _apply_fields(obj: dict, d: dict) -> dict:
    gone = d.get("unset") or ()
    out = {k: v for k, v in obj.items() if k not in gone}
    out.update(d.get("set") or {})
    return out


def _apply_zone(cards: object, z: dict) -> list:
    removed = set(z.get("remove") or ())
    change = z.get("change") or {}
    out: list = []
    for c in cards if isinstance(cards, list) else []:
        cid = c.get("id") if isinstance(c, dict) else None
        if cid in removed:
            continue
        ch = change.get(cid) if cid is not None else None
        out.append(_apply_fields(c, ch) if ch else c)
    added = z.get("add") or []
    at = z.get("at")
    if isinstance(at, list) and len(at) == len(added):
        for n, c in zip(at, added, strict=True):  # ascending: each lands where the board has it
            out.insert(n, c)
    else:
        out.extend(added)
    order = z.get("order")
    if order is not None:
        by_id = {c.get("id"): c for c in out if isinstance(c, dict)}
        out = [by_id[i] for i in order if i in by_id]
    return out


def apply(prev: Board, delta: dict) -> Board:
    """The board `delta` makes from `prev`. Never changes either: what is
    unchanged is shared with `prev`. Lenient — a delta naming a player or
    card its base lacks skips it — so a wrong base shows as a wrong digest,
    not an exception."""
    keys = _keys(prev) or []
    before = dict(zip(keys, prev if keys else [], strict=False))
    added = delta.get("add") or {}
    changed = delta.get("players") or {}
    out: Board = []
    for k in delta.get("seats", keys):
        if k in added:
            out.append(added[k])
            continue
        p = before.get(k)
        if p is None:
            continue
        d = changed.get(k)
        if d:
            p = _apply_fields(p, d)
            for zone, z in (d.get("zones") or {}).items():
                p[zone] = _apply_zone(p.get(zone), z)
        out.append(p)
    return out


def diff_paths(a: object, b: object, path: str = "board", limit: int = 20) -> list[str]:
    """Where two boards differ, for the mismatch log line."""
    out: list[str] = []

    def walk(x: object, y: object, at: str) -> None:
        if len(out) >= limit:
            return
        if isinstance(x, dict) and isinstance(y, dict):
            for k in sorted(set(x) | set(y), key=str):
                walk(x.get(k, _MISSING), y.get(k, _MISSING), f"{at}.{k}")
        elif isinstance(x, list) and isinstance(y, list) and len(x) == len(y):
            for i, (u, v) in enumerate(zip(x, y, strict=True)):
                walk(u, v, f"{at}[{i}]")
        elif type(x) is not type(y) or x != y:
            out.append(at)

    walk(a, b, path)
    return out


_MISSING = object()


@dataclass
class Encoded:
    """What `encode` decided for one board.state."""

    data: dict  # the event's data as the stream stores it
    board: Board  # the board it makes (what a reader folds to)
    empty: bool = False  # nothing changed on the board
    mismatch: list[str] | None = None  # the delta failed its check: where it was wrong


def encode(prev: Board | None, data: dict) -> Encoded:
    """`data` (a board.state with a full `board`) as the stream stores it:
    `board_delta` against `prev` (None = the seat's first board), checked by
    applying it to `prev` and comparing the result with the real board, byte
    for byte in canonical JSON. A delta that fails is not written: the event
    carries the full board instead, a reset, and `mismatch` says where."""
    new = data["board"]
    rest = {k: v for k, v in data.items() if k != "board"}
    base = prev if prev is not None else []
    delta = diff(base, new)
    if delta is None:
        return Encoded({**data}, new)
    want = canonical(new)
    got = apply(base, delta)
    if canonical(got) != want:
        return Encoded({**data}, new, mismatch=diff_paths(got, new) or ["board (json types)"])
    empty = not delta
    delta["digest"] = hashlib.sha256(want).hexdigest()[:DIGEST_HEX]
    return Encoded({**rest, "board_delta": delta}, got, empty=empty)


def board_of(data: dict, prev: Board | None) -> Board | None:
    """The board one board.state's data makes, given the seat's previous
    board; None when it carries none (a `board_ref`, a stripped read)."""
    if isinstance(data.get("board"), list):
        return data["board"]
    delta = data.get("board_delta")
    if isinstance(delta, dict):
        return apply(prev or [], delta)
    return None


@dataclass
class Fold:
    """Materialises boards from board.state events in stream order, one run
    per seat (`chain_of`)."""

    boards: dict[str, Board] = field(default_factory=dict)

    def feed(self, seat: str | None, data: dict) -> Board | None:
        chain = chain_of(seat)
        board = board_of(data, self.boards.get(chain))
        if board is not None:
            self.boards[chain] = board
        return board

    def event(self, e: dict) -> Board | None:
        if e.get("type") != "board.state":
            return None
        return self.feed(e.get("seat"), e.get("data") or {})


# ---- reads -------------------------------------------------------------


def redact_board(board: Board) -> Board:
    """Another seat's board as a spectator gets it: the table, no hands, and
    every face-down card as the engine shows it to anyone but its controller
    (`face_down.hide`: the bare kind, no printed name, #83)."""
    out: Board = []
    for p in board:
        if isinstance(p, dict):
            p = {**face_down.map_player(p, face_down.hide), "hand": [], "is_you": False}
        out.append(p)
    return out


def _redact_field(name: str, value: object) -> object:
    """A player field set whole (a zone appearing, `top_card`), its cards hidden."""
    if name in face_down.ZONES and isinstance(value, list):
        return [face_down.hide(c) for c in value]
    if name == "top_card":
        return face_down.hide(value)
    return value


def _redact_zone(z: object) -> object:
    if not isinstance(z, dict):
        return z
    out = dict(z)
    if isinstance(z.get("add"), list):
        out["add"] = [face_down.hide(c) for c in z["add"]]
    if isinstance(z.get("change"), dict):
        out["change"] = {i: face_down.hide_change(c) if isinstance(c, dict) else c for i, c in z["change"].items()}
    return out


def redact_delta(delta: dict) -> dict:
    """A delta as a spectator gets it: nothing about any hand — no hand card
    added, changed or removed, no hand order, no `is_you` — every face-down
    card added or renamed hidden (`face_down.hide` / `hide_change`, #83), and
    no digest (it is the whole board's, and with the hand gone it would only
    be a test a hand could be guessed against). Folded from a redacted base
    it makes exactly `redact_board` of the real board."""
    out = {k: v for k, v in delta.items() if k in ("seats",)}
    if delta.get("add"):
        out["add"] = {k: redact_board([p])[0] for k, p in delta["add"].items()}
    players: dict = {}
    for k, d in (delta.get("players") or {}).items():
        r: dict = {}
        if s := {f: _redact_field(f, v) for f, v in (d.get("set") or {}).items() if f not in PRIVATE}:
            r["set"] = s
        if u := [f for f in d.get("unset") or () if f not in PRIVATE]:
            r["unset"] = u
        if z := {f: _redact_zone(v) for f, v in (d.get("zones") or {}).items() if f not in PRIVATE}:
            r["zones"] = z
        if r:
            players[k] = r
    if players:
        out["players"] = players
    return out


def as_deltas(events: list[dict], since: int = 0) -> list[dict]:
    """A read of the stream with every board as a delta where one can be:
    a record from before #76 stores full boards, and the replay downloads
    the stream once and folds it (`Replay.tsx`), so a full board after the
    first of its seat in this read is re-encoded against the one before it
    — checked like a write; one that fails stays whole. With `since` > 0
    the read starts mid-stream: a seat whose base is before it keeps its
    full boards until one arrives."""
    current: dict[str, Board] = {}
    out: list[dict] = []
    for e in events:
        if e.get("type") != "board.state":
            out.append(e)
            continue
        data = e.get("data") or {}
        chain = chain_of(e.get("seat"))
        if isinstance(data.get("board"), list):
            if chain in current:
                enc = encode(current[chain], data)
                if "board_delta" in enc.data:
                    e = {**e, "data": enc.data}
                current[chain] = enc.board
            else:
                current[chain] = data["board"]
        elif isinstance(data.get("board_delta"), dict) and (chain in current or since == 0):
            current[chain] = apply(current.get(chain, []), data["board_delta"])
        out.append(e)
    return out


def whole_first(all_events: list[dict], window: list[dict]) -> list[dict]:
    """`window` (a slice of `all_events`) readable on its own: the first
    board.state of each seat in it carries its whole board, folded from the
    stream, and the rest stay deltas against it (a problem report's capture,
    `routes/reports.py`)."""
    first: set[int] = set()
    seen: set[str] = set()
    for e in window:
        if e.get("type") == "board.state" and (chain := chain_of(e.get("seat"))) not in seen:
            seen.add(chain)
            first.add(int(e.get("seq", -1)))
    if not first:
        return window
    fold = Fold()
    boards: dict[int, Board] = {}
    for e in all_events:
        board = fold.event(e)
        if board is not None and int(e.get("seq", -1)) in first:
            boards[int(e["seq"])] = board
    out = []
    for e in window:
        seq = int(e.get("seq", -1))
        if seq in boards:
            data = {k: v for k, v in (e.get("data") or {}).items() if k != "board_delta"}
            e = {**e, "data": {**data, "board": boards[seq]}}
        out.append(e)
    return out


# ---- the server's fold, cached ------------------------------------------


@dataclass
class BoardIndex:
    """Every board a stream's board.state events make, by seq — derived,
    evictable, never persisted. Unchanged parts are shared between boards
    (`apply`), so it costs about what the deltas do."""

    fold: Fold = field(default_factory=Fold)
    at: dict[int, tuple[str | None, Board, str | None]] = field(default_factory=dict)
    by_chain: dict[str, list[int]] = field(default_factory=dict)
    seen: int = 0  # events consumed (a live stream's seq is its index)

    def extend(self, events: Iterable[dict]) -> None:
        for e in events:
            self.seen += 1
            board = self.fold.event(e)
            if board is None:
                continue
            seq, seat = int(e.get("seq", -1)), e.get("seat")
            delta = (e.get("data") or {}).get("board_delta")
            self.at[seq] = (seat, board, delta.get("digest") if isinstance(delta, dict) else None)
            self.by_chain.setdefault(chain_of(seat), []).append(seq)

    def board_at(self, seq: int) -> tuple[str | None, Board] | None:
        """The board of the board.state at `seq`, checked against its digest."""
        hit = self.at.get(seq)
        if hit is None:
            return None
        seat, board, want = hit
        if want is not None and digest(board) != want:
            logger.warning("board.fold_mismatch seq=%s seat=%s: the folded board is not the one written", seq, seat)
        return seat, board

    def latest_before(self, seq: int) -> list[tuple[int, str | None, Board]]:
        """Each seat's newest board from before `seq`, oldest first (a
        `board.sync` for a socket that starts at `seq`)."""
        out = []
        for seqs in self.by_chain.values():
            older = [s for s in seqs if s < seq]
            if older:
                s = older[-1]
                out.append((s, self.at[s][0], self.at[s][1]))
        return sorted(out, key=lambda t: t[0])


_CACHE_GAMES = 6
_cache: OrderedDict[str, tuple[object, BoardIndex]] = OrderedDict()
_cache_lock = threading.Lock()


def _cached(game_id: str, key: object) -> BoardIndex | None:
    with _cache_lock:
        hit = _cache.get(game_id)
        if hit is None or hit[0] != key:
            return None
        _cache.move_to_end(game_id)
        return hit[1]


def _keep(game_id: str, key: object, index: BoardIndex) -> None:
    with _cache_lock:
        _cache[game_id] = (key, index)
        _cache.move_to_end(game_id)
        while len(_cache) > _CACHE_GAMES:
            _cache.popitem(last=False)


def index_for_stream(game_id: str, stream: Any, base: BoardIndex | None = None) -> BoardIndex:
    """A live game's boards: folded once, then extended as the stream grows.
    On the event loop this folds `unfolded` events: a reader that would fold
    more than a live tail folds in a thread first (`refold_stream`, #130)
    and passes that fold as `base`, which stands in for the cached one when
    the cache has meanwhile dropped it."""
    key = ("live", id(stream))
    index = _cached(game_id, key)
    if index is None or (base is not None and base.seen > index.seen):
        index = base or BoardIndex()
    index.extend(e.to_dict() for e in stream.snapshot(index.seen))
    _keep(game_id, key, index)
    return index


def cached_stream_index(game_id: str, stream: Any) -> BoardIndex | None:
    """The cached fold of a live stream, if the cache holds one (a reader
    keeps it to pass back to `index_for_stream` as `base`)."""
    return _cached(game_id, ("live", id(stream)))


def unfolded(game_id: str, stream: Any) -> int:
    """How many of a live stream's events `index_for_stream` would fold now."""
    index = _cached(game_id, ("live", id(stream)))
    return stream.last_seq + 1 - (index.seen if index is not None else 0)


def refold_stream(game_id: str, stream: Any, events: list) -> BoardIndex:
    """Fold a live stream's `events` (its snapshot, taken on the loop) into a
    new index, in a thread, and keep it unless the cache already holds one
    as far along (returned instead): the cached index is extended only on
    the loop, so this never touches it."""
    index = BoardIndex()
    index.extend(e.to_dict() for e in events)
    key = ("live", id(stream))
    with _cache_lock:
        hit = _cache.get(game_id)
        if hit is not None and hit[0] == key and hit[1].seen >= index.seen:
            return hit[1]
    _keep(game_id, key, index)
    return index


def _lines(path: Path) -> Iterator[dict]:
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                yield json.loads(line)
            except ValueError:
                continue


def cached_file_index(game_id: str, path: Path) -> BoardIndex | None:
    """`index_for_file`'s fold when it is cached and the file unchanged —
    a read that folds nothing."""
    st = path.stat()
    return _cached(game_id, ("file", st.st_size, st.st_mtime_ns))


def index_for_file(game_id: str, path: Path) -> BoardIndex:
    """A recorded game's boards, folded from its file; refolded when the
    file changes (a resume appends to it)."""
    st = path.stat()
    key = ("file", st.st_size, st.st_mtime_ns)
    index = _cached(game_id, key)
    if index is None:
        index = BoardIndex()
        index.extend(_lines(path))
        _keep(game_id, key, index)
    return index


def forget(game_id: str | None = None) -> None:
    """Drop the cached fold of a game (all of them with None)."""
    with _cache_lock:
        if game_id is None:
            _cache.clear()
        else:
            _cache.pop(game_id, None)
