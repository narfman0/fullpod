"""The Moxfield link: where a deck's list is maintained, as a link and nothing
more.

A deck can carry `Deck.source = {"moxfield": public_id}` so the deck's edit
page can link out to it. Nothing here reaches Moxfield — there is no sync, no
fetch and no scrape (owner decision, 2026-09-29; `docs/decks.md` "The Moxfield
link"). A list gets onto a box the one way that does not need their site to
answer us: export it there and paste it here.

So this module is two string functions. `public_id` reads the id out of a URL
someone pasted; `deck_url` builds the href to send them back. The decklist
*format* Moxfield writes — `(SET) NUM` printings, `#tag` suffixes, a
`Maybeboard` section — is read by `decks.parse_decklist`, which is where that
belongs and is unaffected by any of this.
"""

from __future__ import annotations

import re

DECK_URL = "https://moxfield.com/decks/{public_id}"

# `https://www.moxfield.com/decks/<id>` (with or without scheme, trailing path
# or query), or the bare public id someone copied out of it.
_URL = re.compile(r"^(?:https?://)?(?:www\.)?moxfield\.com/decks/(?P<id>[A-Za-z0-9_-]+)", re.IGNORECASE)
_BARE = re.compile(r"^[A-Za-z0-9_-]{16,}$")


def public_id(text: str) -> str | None:
    """The public id in a Moxfield deck URL (or a bare id), else None — which
    is how the link field tells a link from anything else, and how the paste
    box recognises a link pasted where a decklist belongs."""
    text = (text or "").strip()
    if "\n" in text:
        return None
    m = _URL.match(text)
    if m:
        return m.group("id")
    return text if _BARE.match(text) else None


def deck_url(public_id: str) -> str:
    return DECK_URL.format(public_id=public_id)
