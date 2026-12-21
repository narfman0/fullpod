"""The one gate in front of every read that costs a whole game record (#130,
docs/share-replays.md "What a read costs").

A read costs a whole record when it redacts, folds or encodes more of a
game's stream than a live viewer's tail (`LIVE_TAIL_EVENTS`): a first load,
a long `?since=` slice, anything read from disk, a board folded from the
start, a game socket's backlog. Each is pure Python over megabytes, so it
holds the GIL wherever it runs. Every such read — `/events`, `/board`, the
share routes and the socket's join — is admitted here first, and nowhere
else:

- **Charged, every reader.** Signed out, per address (`client_ip`);
  signed in, per account, with a limit by whether the reader has a seat in
  the game: a seated player reloads and reconnects (`SEATED_READS_PER_HOUR`,
  generous but a limit), a reader with no seat opens replays
  (`STRANGER_READS_PER_HOUR`). The store-backed limiter the sign-in routes
  use counts them; a refused read writes no counter. The owner is never
  charged.
- **One at a time per reader.** A reader holds at most one costly read in
  flight or waiting; a second is refused (429, the socket's 4429) instead
  of queued, before it is charged. So no reader holds more than one place
  in the encode queue below, which makes that queue fair per reader.
- **Off the loop, one encode at a time box-wide** (`encode_slot`,
  `ENCODES_AT_ONCE`): the work runs in a thread, and threads take turns.

What is never admitted here, because it is cheap: a live tail, a finished
game's first load served from `replay_cache`, a board from a fold already
cached, and the info read (kept summaries, `routes.games.game_info_data`).
"""

from __future__ import annotations

import asyncio
import weakref
from dataclasses import dataclass

from fastapi import HTTPException

from fullpod_server.auth import Identity

# A live game's `?since=` tail (or socket backlog) at most this long is free
# (#128): a viewer's 2 s poll and a reconnect read a handful of events; a
# longer slice — `since=1` is the whole record — costs what a first load does.
LIVE_TAIL_EVENTS = 200

# Costly reads an hour (#126, #128, #130). Far over real use: a replay's
# first load is one read, a player's page load or reload of their own game
# is one, a reconnect is a free tail.
SHARE_READS_PER_HOUR = 120  # per address, signed out
STRANGER_READS_PER_HOUR = 120  # per account, a game it has no seat in
SEATED_READS_PER_HOUR = 300  # per account, a game it sits at

# Whole-record encodes at once, box-wide (#128). 32 at once (a 20 MB record)
# left the event loop seconds behind and a running game's `stream.append`
# waiting as long; two at once still left it about half a second behind.
ENCODES_AT_ONCE = 1

TOO_MANY = "Too many replays opened from {where} — try again in a while"
ONE_AT_A_TIME = "A replay is still loading for {where} — one at a time"


@dataclass(frozen=True)
class Reader:
    """Who a read is charged to: `account` (signed in) or `address`."""

    key: str
    owner: bool = False

    @classmethod
    def account(cls, ident: Identity) -> Reader:
        return cls(f"acct:{ident.user_id}", owner=ident.is_owner)

    @classmethod
    def address(cls, ip: str) -> Reader:
        return cls(f"addr:{ip}")

    @property
    def signed_in(self) -> bool:
        return self.key.startswith("acct:")

    def limit(self, seated: bool) -> tuple[str, int]:
        """The limiter key and the hourly limit of this reader's costly reads."""
        who = self.key.split(":", 1)[1]
        if not self.signed_in:
            return f"share:{who}", SHARE_READS_PER_HOUR
        if seated:
            return f"seated-reads:{who}", SEATED_READS_PER_HOUR
        return f"reads:{who}", STRANGER_READS_PER_HOUR

    def where(self) -> str:
        return "this account" if self.signed_in else "here"


class Ticket:
    """An admitted costly read; `release` (idempotent) lets the reader's
    next one in."""

    def __init__(self, flights: set[str] | None, key: str):
        self._flights, self._key = flights, key

    def release(self) -> None:
        if self._flights is not None:
            self._flights.discard(self._key)
            self._flights = None

    async def __aenter__(self) -> Ticket:
        return self

    async def __aexit__(self, *exc) -> None:
        self.release()


_flights: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_slots: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _per_loop(table: weakref.WeakKeyDictionary, make):
    # One per event loop: the tests run an app per loop.
    loop = asyncio.get_running_loop()
    got = table.get(loop)
    if got is None:
        got = table[loop] = make()
    return got


async def admit(svc, reader: Reader, *, seated: bool) -> Ticket:
    """Let a costly read in, or refuse it with 429: one in flight per
    reader, then the charge. The caller releases the ticket when the read
    is done (`async with await admit(...)`)."""
    if reader.owner:
        return Ticket(None, reader.key)
    flights: set[str] = _per_loop(_flights, set)
    if reader.key in flights:
        raise HTTPException(429, ONE_AT_A_TIME.format(where=reader.where()))
    flights.add(reader.key)
    ticket = Ticket(flights, reader.key)
    try:
        key, limit = reader.limit(seated)
        if await asyncio.to_thread(svc.links.limited, key, limit, 3600):
            raise HTTPException(429, TOO_MANY.format(where=reader.where()))
    except BaseException:
        ticket.release()
        raise
    return ticket


def in_flight() -> int:
    """Costly reads admitted and not yet released, on every loop (tests)."""
    return sum(len(f) for f in list(_flights.values()))


def encode_slot() -> asyncio.Semaphore:
    """This event loop's `ENCODES_AT_ONCE` semaphore: hold it while a costly
    read's thread works."""
    return _per_loop(_slots, lambda: asyncio.Semaphore(ENCODES_AT_ONCE))
