# Library search: show the whole library, but highlight which cards are legal to pick

Playtester feedback (Matt, 2026-09-18, chat): "I like the idea of
showing all of the contents of your library when you are tutoring for
something, but the game should automatically highlight in some way the
valid targets of your tutor. So if you're tutoring for a forest, it
should highlight all the forests while also still allowing you to see
the contents of your library."

This is the same seam as report `7b2f2ef77e` (state `new`, filed by
matt on `fullpod-dev`): "I cast Worldly Tutor and the game presented me
with options of all the creatures in my deck and all the lands in my
deck" / expected "It should only present creature options, not lands."
Same underlying gap — a library-search decision's option list isn't
distinguishing legal from illegal targets for the player — so do these
together and close both from the one fix; `reports done --sha … --what
…` / `reports close` still need the CLI from
`todo/report-queue-cli-and-skill.md` (or a hand-rolled call against
`/api/reports/7b2f2ef77e`, per `AGENTS.md`, if that CLI isn't landed
yet).

## Current shape

`docs/board-ui.md` "Decision options link to cards" / "Long lists
scroll": a library search already offers *every* card in the library as
a tappable option (60+ buttons, `.decision-options` scrolling), each
backed by `_choice_ref` (`bridge_protocol.py`) so it opens the real card
sheet. Nothing in that path marks which of those options the engine
would actually accept — Worldly Tutor's "search for a creature card"
comes back from the engine as choices, and by report `7b2f2ef77e`
those choices include lands too, which reads as the search not being
type-filtered at all, not just unhighlighted.

Check first, before styling anything: is the engine's own choice list
for a typed tutor (`Mage.Player.Seat`'s handling of that query) already
scoped to legal cards and the bridge/client is what's flattening it to
"the whole library," or does the engine really hand back untyped
options for a typed search? That decides whether this is a bridge/client
bug (engine sends the right subset, something upstream widens it) or an
engine-side one (the query itself isn't filtering) before any UI work —
the non-negotiable rule is the engine owns legality, the client never
invents or narrows it.

## What to build

Once the option set itself is confirmed correct (creatures only, for
Worldly Tutor): the client already knows, per option, whether the
engine considers it a legal choice (that's the entire option list on a
targeted search) — so for a search decision specifically, render the
*rest* of the library (data the client already has from earlier reveals
or the deck list, if it has it at all — check whether an unsearched
library's contents are visible to the client before promising "show
everything") alongside the legal options, visually distinguished (dimmed
/ non-interactive rest-of-library vs normal tappable legal options),
rather than either hiding the illegal cards (current implicit design) or
letting them be tapped (report `7b2f2ef77e`'s bug, if the option list
really is unfiltered).
