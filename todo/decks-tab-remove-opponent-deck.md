# Removing a non-golden opponent deck: owner-only, confirmed, and an error that is not swallowed

From a four-lens UX review of the Decks tab (2026-09-20). Siblings:
`decks-tab-keyboard-and-screen-reader.md`, `decks-tab-hierarchy-and-copy.md`,
`decks-tab-visual-consistency.md`, `decks-tab-import-and-load-errors.md`.

The × on a non-golden AI deck in the Decks tab deletes a shared registry
entry on one tap from a browse list. All four reviewers raised it. Today
no box has a non-golden deck (generation left the product, owner decision
2026-09-16), so nobody has hit it, which is why it survived.

- **No confirm**, while the builder's Delete deck is behind one and golden
  decks are (rightly) not deletable at all. It is the only destructive
  control on the page, in a list whose rows otherwise open on tap, 8px from
  a full-width tap surface.
- **No role or ownership check** on the route (`routes/decks.py`, the AI
  deck delete): any signed-in player removes the deck for everyone.
- **A failure is swallowed**: `deleteAIDeck` in `web/src/api.ts` is a bare
  fetch that does not throw on a non-2xx response.
- **The noun is wrong**: tooltip "Delete this AI deck" under a section
  titled "Opponent decks".

Decide first whether the button should exist at all: registry decks are
authored offline and land in commits, so the simplest change is to drop it
(and the route). If it stays: render only for `me.role === "owner"`, gate
the route to the owner, `confirm("Remove <name> from the opponent decks for
everyone?")`, `aria-label` and tooltip "Remove this opponent deck", a
40×40 target, and throw on a non-2xx. Small on the client; the server gate
is its own small change.
