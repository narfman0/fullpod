# An "auto" option to order a batch of your own simultaneous triggers

Playtester feedback (Matt, 2026-09-18, not filed as a report — a chat
suggestion): "when presented with a list of multiple triggers that you
can order on the stack there should be an 'auto' option to just
automatically order them all."

No existing report on this (checked `GET /api/reports` on `fullpod-dev`:
new/in_progress/closed, nothing matching). No open `todo/` item covers
it either — `todo/followups-engine.md` only tracks that trigger *ids*
are unstable across runs, not the ordering UX.

## Current shape

The engine's `PICK_ABILITY` query (`PlayerQueryEvent.QueryType.PICK_ABILITY`,
`DecisionRenderer.pickAbility`) asks, one prompt per trigger, which
already-triggered ability goes on the stack next — `bridge_protocol.py`'s
`_choice_label` renders each option as the source's name plus its rule
text since two triggers off the same permanent are otherwise identical
(`docs/engine.md` "wardens-triggers": Soul Warden and Soul's Attendant
both seeing bears enter is exactly this). The client (`decision_kind` →
`"choice"`, rendered by `web/src/game/DecisionPanel.tsx`'s generic
`OptionButton` list) shows one button per remaining trigger and answers
them one at a time, same as any other choice prompt.

For a stack of your own triggers where the order plainly doesn't matter
to you (most of the time — a handful of ETB triggers off separately
owned permanents), that's several taps for a decision nobody is making.

## What "auto" means here

Only for a run of consecutive `PICK_ABILITY` prompts that are all the
*same player's* (the human's) — never volunteer to reorder anything an
opponent's trigger interacts with, and never silently pick when the
engine-listed options aren't just "which fires first" (an ability with
its own choice embedded would need its own text). "Auto" answers every
remaining prompt in the batch in engine-listed order (`idx:0`, `idx:0`,
… — the same order `pilot.py` already uses for CPU/LLM seats, see
`pilot.py:232`) without a round trip per one.

Two ways to place it, pick whichever is smaller once the code is in
front of you:
- Server-side: the seat driver/bridge collapses a same-player
  `PICK_ABILITY` run into one answer set when the client opts in (a flag
  on the first response, or a distinct verb), so it's one WS round trip.
- Client-only: `DecisionPanel` recognizes an unbroken run of `"choice"`
  decisions whose `target_type === "ability"` and same active seat, and
  an "Auto-order" button just fires the answers in sequence client-side.
  Simpler, no protocol change, but N round trips instead of one — fine
  unless it visibly stutters.

Either way: only offer the button when there's more than one
`PICK_ABILITY` prompt queued for the same decision (a single trigger has
nothing to order), and it should feel like the existing "Auto-order"
default some paper play uses, not a fire-and-forget that could hide a
trigger the player actually wanted to sequence around a response
window — so keep it a tap, not a setting.
