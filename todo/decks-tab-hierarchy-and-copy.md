# Decks tab: what "Sync all" reports when it finishes, and one filter over the whole tab

What is left of the 2026-09-20 four-lens UX review of the Decks tab once the
information-architecture and copy findings landed (`docs/board-ui.md` "Lobby",
Decks). Both items below were deliberately not done: the first is the owner's
call, the second is its own task when someone picks it up.

## Owner's call

**"Sync all" scatters its results across the grid** with nothing near the
button summarising the run, and stale per-card diffs look like fresh ones.
Two reviewers split on this: one wants a one-line roll-up ("Synced 4 · 2
changed · 1 failed") and clearing stale results at the start of a run; the
other would leave it until linked-deck counts grow. Small.

## Bigger option, not yet scoped

One filter under the toolbar that narrows all three sections, with Curated
decks and Preconstructed decks collapsed by default (count in the title,
expanding when the filter is non-empty). The wizard's `DeckList` already runs
"one filter over all of it". The tab is otherwise 150-odd rows on a phone,
with a filter that reaches only a third of it. Medium; own file when picked
up.
