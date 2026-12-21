"""The encoded body of a finished game's events read, kept in memory (#126,
docs/share-replays.md "Share links").

A public game's `/events` reads with no account, and on a large record each
read parses, folds and delta-encodes the whole stream (0.7 s of CPU and
4 MB out for a 20 MB record). A finished game's record is read whole by
everyone (`routes.games.whole_record`), so its body is the same bytes for
every reader: it is encoded once and served from here.

- **Finished games only.** An unfinished game's body is redacted for the
  reader's seat, so it is never put here; nothing redacted for one reader
  can reach another.
- **Keyed by the record's generation.** A key is the game id, the read's
  `since` and `boards`, and what the record is right now: a game in the
  registry by its last seq and that event's time, one on disk by its `events.jsonl`'s
  inode, size and mtime — anything that writes to the record (a visibility
  change appends, `dbtool recompact` renames a rewrite over it keeping the
  mtime, a re-fetch from the bucket is a new file) is a new key, and the
  old entry ages out.
- **Bounded.** At most `MAX_BYTES` in all, least recently used first out;
  a body over `MAX_ENTRY_BYTES` is not kept.
"""

from __future__ import annotations

import threading
from collections import OrderedDict

MAX_BYTES = 32 * 1024 * 1024
MAX_ENTRY_BYTES = 8 * 1024 * 1024

_bodies: OrderedDict[tuple, bytes] = OrderedDict()
_size = 0
_lock = threading.Lock()


def get(key: tuple) -> bytes | None:
    with _lock:
        body = _bodies.get(key)
        if body is not None:
            _bodies.move_to_end(key)
        return body


def put(key: tuple, body: bytes) -> None:
    global _size
    if len(body) > MAX_ENTRY_BYTES:
        return
    with _lock:
        old = _bodies.pop(key, None)
        if old is not None:
            _size -= len(old)
        _bodies[key] = body
        _size += len(body)
        while _size > MAX_BYTES:
            _, dropped = _bodies.popitem(last=False)
            _size -= len(dropped)


def clear() -> None:
    global _size
    with _lock:
        _bodies.clear()
        _size = 0


def size() -> int:
    with _lock:
        return _size
