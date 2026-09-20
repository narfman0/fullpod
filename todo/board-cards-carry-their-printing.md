# Board cards carry their printing, so an opponent's card reads with the art its deck chose

Today "that card's printing" is only *your* choice: the reader and the
board show your deck's chosen printings (`docs/decks.md` "Printings"),
but an opponent's card always shows the default art, because the client
only reads your deck and a `BoardCard` carries no printing (limit noted
2026-09-17; the reader was brought in line with the board 2026-09-20).

The exact answer is for the seat to report each card's printing — XMage
keeps `expansionSetCode` / `cardNumber` on every card the `.dck` importer
built from a `[SET:NUM]` line — as `set` / `collector_number` on the
board card, and for the client to resolve the image from that (the
index's `printings` table already keys on it: `_fill_printing_images`).
Precons, golden decks and opponents' chosen printings then all read
right, with no deck lookup in the client at all (`chosenArt` in
`useCardReader` goes away; token art stays a client-side preference).

Engine-surface change (`docs/engine-ui-surface.md`): one at a time, in
its own `engine/mage` clone, pinned and tagged like any fork commit.
Not scheduled — the owner parked it on 2026-09-20 when the reader fix
landed without it.
