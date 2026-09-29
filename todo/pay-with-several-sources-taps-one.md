# "Pay with N" taps one source and hands the rest of the payment back, so a several-source payment is N clicks, each reselecting what was already picked

Report `b3319c8e77` (matt, 2026-09-28, game `659e507263eb`, turn 25,
paying `{4}{R}{R}` for Arcane Bombardment from a board of 23 Treasures and
one untapped Fiery Islet): "The UI allows me to select multiple sources
while a spell appears to be on the stack. … I have to pay 4 more. I select
four lands and click 'Pay with 4'. Then the UI updates and I have to pay
for 3, with only one of the previously-selected 4 lands tapped. I can again
select multiple, so I select 3 and click 'Pay with 3' and the same thing
happens." Expected: "If the game allows me to tap multiple sources in one
go it should accept them as payment for a spell on the stack." (The "lands"
were Treasure tokens — every land but the Islet was already tapped, and the
Islet's two abilities make it a pair of buttons, not a tappable card.)

Lane: **product** (web client; nothing in the engine or the server is wrong
in the capture).

## What the stream shows

Each `mana` prompt for the Bombardment was answered with exactly one
Treasure, and the next prompt waited on the person, not on the client:

| seq | at (UTC) | prompt | answered with | gap |
|---|---|---|---|---|
| 1593 | 16:42:27 | Pay `{4}{R}{R}` · 23 Treasures + Islet | `idx:2` Treasure p489 | — |
| 1597 | 16:42:32 | Pay `{4}{R}` · 22 Treasures + Islet | `idx:2` Treasure p490 | 7.5 s |
| 1600 | 16:42:40 | Pay `{4}` | `idx:2` Treasure p491 | 10.9 s |
| 1604 | 16:42:51 | Pay `{3}` | `idx:2` Treasure p492 | (report filed) |

The engine did its part (`docs/board-ui.md` "Paying with several sources":
one source per prompt, the next prompt offers the untapped rest under the
same ids — p490…p521 are in every option list). The design is that the
client sends the first pick and answers the follow-up prompts from a queue
of the rest, so the person clicks once. Here the follow-ups arrived 50–70 ms
after each answer and nobody answered them for 7–11 s: the queue was
dropped, the selection was gone (the reporter reselected rather than
finding "the rest still selected"), and Pay meant one source.

## Where to look

`web/src/game/useDecision.ts`: `payMana` sends `manaSelected[0]` and puts
the rest in `manaQueue`; the effect keyed on `pending?.request_id` answers
the next `mana` prompt from `manaQueue.current[0]` **when `refMap` still
has it**, and otherwise empties the queue and re-selects what `refMap`
still knows. Both were on the box the reporter used (promotion `aa70d20`,
2026-09-26; the queue landed in `2c075b2` on 2026-09-23 and is unchanged on
`main`), so this is live today.

Read cold, the queue survives the null render between one prompt's
`decision.taken` and the next's `decision.requested` (it returns early on
`!pending`; that render is what broke Auto-order and Pass all in
`6d0a2c7`), and every queued Treasure is in the next prompt's options under
its id. So the drop is somewhere the code's assumptions and the live client
part ways. Candidates, in the order to test:

1. **`refMap` at the moment the effect runs.** `refMap` only holds options
   whose `ref.card` is on the *current* `board` (`visible.ids`), and a
   `mana` prompt drops any card with more than one option. If the render
   that first sees the new prompt has a `board` the effect's `refMap` was
   not built from, or a Treasure appears twice in `cardOptions` for a
   render, `refMap.get(queued[0])` is undefined, the queue is cleared and
   `queueAnswered` is pinned to that request — the later render with the
   right `refMap` is then skipped by the de-dupe. This is the branch whose
   symptoms match: one source, queue gone.
2. **The selection after the drop.** The fallback keeps "what is left of the
   selection" selected, yet the reporter reselected. Either `refMap` was
   empty for that filter (same cause as 1), or `clearSelection` — wired to
   Esc in `GameView` — or the per-request reset ran after it. Whatever the
   cause, the fallback should leave the picks in place; that is the
   documented promise.
3. **A refused answer.** `game_socket.py` answers a stale or duplicate
   `decision` with `{"type":"error"}`, which lands in `sendError` on the
   panel. If the queue did send and the server refused, the panel said so
   in small red text; the reporter didn't mention one, and the timestamps
   argue against a send at all, but confirm it from the box's log before
   ruling it out.

## The fix

Make the queue independent of a per-render `refMap`: answer from the
prompt's own `options` (find the option whose `ref.card` is the queued id,
which is what the engine promises stays stable) and only fall back to the
person when that search fails. Keep the selection when falling back. The
mana queue then has the same shape as the Auto-order and Pass all runs
after `6d0a2c7`: a mode that ends only on a prompt that isn't part of the
payment.

## Verify

- The hook driven with `react-test-renderer`, the way `6d0a2c7` was
  verified: a `mana` prompt with four single-option sources, pick all four,
  `payMana`, then feed `decision.taken` → (null render) → the next `mana`
  prompt minus the paid source, three times. Every follow-up must be
  answered from the queue with the next picked id and the selection must be
  empty at the end; a follow-up prompt that no longer offers the queued
  source must leave the remaining picks selected. This is also the first
  test `todo/web-test-runner.md` would give a home to.
- On the box: any spell costing three or more with three untapped basics,
  pick all, Pay — one click, no further prompt.
- `reports done b3319c8e77 --sha <sha> --what "Pay with several sources now
  pays with all of them in one click; before, only the first was used and
  the rest of the payment came back to you a source at a time."`
