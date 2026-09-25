# A creature whose numbers differ from its printing says what changed them, so a −2/−0 from across the table is not a bug report

Proposal (triage, 2026-09-25) from three reports in two days, all from
matt, all rules questions the engine got right and the board could have
answered:

- `237c17a7e3` — "I have a Rhythm of the Wild on the battlefield and cast
  a 2/1 Seeker of Skybreak. Rhythm triggers and I give the seeker a +1/+1
  counter. My seeker is now a 1/2." Expected 3/2. It was 3/2, minus the
  −2/−0 of Isperia's **Gravitational Shift** ("creatures without flying
  get −2/−0"), sitting on an opponent's board. The capture shows every
  non-flyer at the table two power short (Oreskos Explorer 1/3 with a
  counter, the Elephant token 2/4) and the Seeker at `power 1, toughness
  2, counters {+1/+1: 1}` with nothing that names the cause.
- `1cb651fa62` — "I used Ajani's +2 loyalty ability but it reduced his
  loyalty by 2." The loyalty went 4 → 6 (+2, T25) → 2 (Oreskos Explorer
  dealt 4 to Ajani on Wyleth's T27; the log has the line) → 4 (+2, T29).
  What the reporter saw was 6 then 2, across two CPU turns.
- `d8e85f3b6f` (triage 2026-09-24) — a myriad copy of a creature whose
  base was set to 8/8 is a 2/2; copiable values (CR 707.2).

Each cost a report, a triage and a line back to the reporter. The first
is the one the board can fix: **a card sheet shows the current
power/toughness and nothing else**, so a creature that reads wrong gives
the person no way to check it short of re-reading every permanent at
the table.

## What the seat sends today

`Views.permanentInfo` (`Mage.Player.Seat`, pin `c3a822d2dbf3`) puts the
*current* `power`/`toughness` on every creature and the *printed* pair
(`base_power`/`base_toughness`, from `PermanentView.getOriginal()`) only
on a token, where token art is keyed by it (`pin/2026-09-19b`,
`useCardReader.artPT`). `modified` compares the rules text alone, so a
bare −2/−0 with no keyword change does not even set it. The card index
(`shapes.Card`) carries no printed power, so the client cannot work the
difference out on its own.

## The change

1. **Engine (one `Views` line, engine lane):** send `base_power` /
   `base_toughness` on every creature, not only tokens — the same
   `getOriginal()` read, which is the card face as printed and, for a
   copy, the copied values. `docs/engine-ui-surface.md` row for
   `original` gains the field.
2. **Client (`CardSheet.tsx`, the `sheet-pt` block):** when the current
   pair differs from the printed one, show the arithmetic under it:
   "printed 2/1 · +1/+1 counter · −2/−0 from effects". The counter term
   is the card's own `+1/+1` / `−1/−1` counters (already on the sheet as
   chips); the residual is whatever is left, labelled "from effects"
   without naming them. That alone would have answered `237c17a7e3`:
   "−2/−0 from effects" tells the person to look for one.
3. **Naming the effects (later, engine):** walk
   `game.getContinuousEffects().getLayeredEffects(game)` for
   `Layer.PTChangingEffects_7` effects that apply to the permanent and
   send `[{source: "Gravitational Shift", delta: "−2/−0"}]`. Exact only
   per effect class (a `BoostAllEffect` has a filter to evaluate, a
   `BoostSourceEffect` a duration), so it is its own step, after 1 and 2
   have shown the residual is what people ask about.

Not in scope: the loyalty case. The line is in the log ("Oreskos
Explorer deals 4 damage to Ajani Unyielding"); a "since your last turn"
digest is a different proposal, if the reports keep coming.

## Verify

- Seat harness: a bear under a −1/−1 anthem reports `base_power 2,
  power 1`; a token still reports the pair it was created with.
- Golden games re-record on the pin bump (every creature gains two
  fields).
- Client: open the sheet of a creature under Gravitational Shift with a
  counter and read the three terms; a plain creature shows no line.
