"""Moxfield sync: a deck's list re-read from the site it really lives on.

The owner's decks are maintained on Moxfield; Full Pod's copy goes stale the
moment a card is swapped there. A deck can carry a link (`Deck.source =
{"moxfield": public_id}`) and be re-imported from it on demand
(`docs/decks.md` "Moxfield sync").

Read-only, public decks only, no login: Moxfield's API is not public, but
`api2.moxfield.com/v3/decks/all/{public_id}` — what their own site calls —
answers a plain request carrying a User-Agent (confirmed 2026-09-19 against a
public deck). An earlier note recorded a Cloudflare 403, so every failure here
is a `MoxfieldError` the caller turns into a message: a sync that can't happen
leaves the stored list exactly as it was. The fetch is the server's because
the browser can't make it (no CORS), and it is rate-limited per account —
their API is not ours to hammer.
"""

from __future__ import annotations

import logging
import re
import threading
import time

import httpx

from fullpod_server.decks import Deck

logger = logging.getLogger(__name__)

API = "https://api2.moxfield.com/v3/decks/all/{public_id}"
DECK_URL = "https://moxfield.com/decks/{public_id}"
USER_AGENT = "fullpod/0.1 (+https://github.com/narfman0/fullpod)"
TIMEOUT = 30.0

# The boards that make up the 100, plus the maybeboard, which is the deck's
# considering board here (`docs/decks.md` "Considering"); everything else
# Moxfield keeps (sideboard, tokens, attractions…) is not part of the deck.
BOARDS = ("mainboard", "commanders", "maybeboard")

# Per account: a sync is one upstream request, and "Sync all" is one per deck.
RATE_LIMIT = 20
RATE_WINDOW = 60.0


# A 200 whose body isn't the deck we know how to read: still a sentence, never
# a traceback and never a half-read list.
NOT_A_DECK = "Moxfield's answer wasn't a deck — the deck is unchanged."


class MoxfieldError(Exception):
    """A sync that couldn't happen, with the line to show the player and the
    status to answer with. The caller keeps the old list."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


# `https://www.moxfield.com/decks/<id>` (with or without scheme, trailing path
# or query), or the bare public id someone copied out of it.
_URL = re.compile(r"^(?:https?://)?(?:www\.)?moxfield\.com/decks/(?P<id>[A-Za-z0-9_-]+)", re.IGNORECASE)
_BARE = re.compile(r"^[A-Za-z0-9_-]{16,}$")


def public_id(text: str) -> str | None:
    """The public id in a Moxfield deck URL (or a bare id), else None — which
    is how the paste box tells a link from a decklist."""
    text = (text or "").strip()
    if "\n" in text:
        return None
    m = _URL.match(text)
    if m:
        return m.group("id")
    return text if _BARE.match(text) else None


def deck_url(public_id: str) -> str:
    return DECK_URL.format(public_id=public_id)


# ---- rate limit ----

_hits: dict[str, list[float]] = {}
_lock = threading.Lock()


def check_rate(user_id: str, *, limit: int | None = None, window: float | None = None) -> None:
    """Raise when this account has synced `limit` times inside `window`. Never
    on page load: only a button press gets here (`docs/decks.md`)."""
    limit = RATE_LIMIT if limit is None else limit
    window = RATE_WINDOW if window is None else window
    now = time.monotonic()
    with _lock:
        hits = [t for t in _hits.get(user_id, []) if now - t < window]
        _hits[user_id] = hits
        if len(hits) >= limit:
            raise MoxfieldError("Too many Moxfield syncs in a row — give it a minute.", status=429)
        hits.append(now)


# ---- fetch ----


async def fetch_deck(deck_public_id: str, *, client: httpx.AsyncClient | None = None) -> dict:
    """One public deck as Moxfield's JSON, or `MoxfieldError`."""
    url = API.format(public_id=deck_public_id)
    own = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT)
    try:
        resp = await client.get(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    except httpx.HTTPError as exc:
        logger.warning("moxfield fetch failed for %s: %s", deck_public_id, exc)
        raise MoxfieldError("Couldn't reach Moxfield — the deck is unchanged.") from exc
    finally:
        if own:
            await client.aclose()
    if resp.status_code == 404:
        raise MoxfieldError("No such deck on Moxfield — check the link, and that the deck is public.", status=404)
    if resp.status_code in (401, 403):
        # The Cloudflare case: nothing we can do from here, and nothing to fix
        # in the deck either. Say so rather than showing an empty list.
        logger.warning("moxfield %s for %s", resp.status_code, deck_public_id)
        raise MoxfieldError(
            f"Moxfield turned the request away ({resp.status_code}) — the deck is unchanged; try again later."
        )
    if resp.status_code != 200:
        logger.warning("moxfield %s for %s", resp.status_code, deck_public_id)
        raise MoxfieldError(f"Moxfield answered {resp.status_code} — the deck is unchanged.")
    try:
        data = resp.json()
    except ValueError as exc:
        raise MoxfieldError(NOT_A_DECK) from exc
    if not isinstance(data, dict):
        raise MoxfieldError(NOT_A_DECK)
    if (data.get("visibility") or "public") != "public":
        raise MoxfieldError("That Moxfield deck isn't public.", status=403)
    return data


# ---- the paste ----


def _board_lines(board: object) -> list[str]:
    """One `N Name (SET) NUM` line per entry, by name — the printing kept so a
    chosen art survives the round trip (`decks.parse_decklist` reads it). An
    entry that isn't shaped like a card stops the whole read (`NOT_A_DECK`):
    a deck we half understand is worse than one we didn't sync."""
    cards = board.get("cards") if isinstance(board, dict) else None
    entries = []
    for entry in cards.values() if isinstance(cards, dict) else []:
        card = entry.get("card") if isinstance(entry, dict) else None
        name = card.get("name") if isinstance(card, dict) else None
        if not isinstance(name, str) or not name:
            raise MoxfieldError(NOT_A_DECK)
        entries.append((name, entry, card))
    lines = []
    for name, entry, card in sorted(entries, key=lambda t: t[0]):
        line = f"{entry.get('quantity', 1)} {name}"
        if card.get("set") and card.get("cn"):
            line += f" ({str(card['set']).upper()}) {card['cn']}"
        lines.append(line)
    return lines


def deck_paste(data: dict) -> tuple[str, str]:
    """`(name, paste)` for one Moxfield deck: mainboard, blank line,
    commander(s), and their maybeboard as a `Considering` section — the
    layout `decks.parse_decklist` already reads."""
    boards = data.get("boards")
    if not isinstance(boards, dict):
        raise MoxfieldError(NOT_A_DECK)
    lines = _board_lines(boards.get("mainboard"))
    commanders = _board_lines(boards.get("commanders"))
    if commanders:
        lines += ["", *commanders]
    maybe = _board_lines(boards.get("maybeboard"))
    if maybe:
        lines += ["", "Considering", *maybe]
    name = data.get("name")
    title = name if isinstance(name, str) and name else "Moxfield deck"
    return title, "\n".join(lines) + "\n"


# ---- what changed ----


def _counts(deck: Deck) -> dict[str, int]:
    counts: dict[str, int] = {}
    for dc in [*deck.mainboard, *deck.commanders]:
        counts[dc.name] = counts.get(dc.name, 0) + dc.count
    return counts


def diff(before: Deck, after: Deck) -> dict:
    """Cards in and out between two versions of a deck, copies counted — what
    a sync reports instead of "synced"."""
    old, new = _counts(before), _counts(after)
    added = [{"name": n, "count": c - old.get(n, 0)} for n, c in sorted(new.items()) if c > old.get(n, 0)]
    removed = [{"name": n, "count": c - new.get(n, 0)} for n, c in sorted(old.items()) if c > new.get(n, 0)]
    return {"added": added, "removed": removed}
