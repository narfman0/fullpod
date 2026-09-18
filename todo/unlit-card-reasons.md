# Say why an unlit card is unlit: the seat derives the obvious reasons the engine never states

The Survival of the Fittest case (game `614abc8c5690` T10, owner ask
2026-09-18): `{G}, Discard a creature card: …` with mana up and no
creature card in hand. The engine left it out of `getPlayableObjects`,
correctly, and the person had no way to learn why. XMage's own client
doesn't say either — `ActivatedAbilityImpl.canActivate` returns an
`ActivationStatus` (yes/no plus the permitting object), never a reason
(`docs/engine-ui-surface.md`). So the reason has to be derived, in the
seat, from the checks `canActivate` and `getPlayable` make.

## What to build

`Views` adds `not_playable: {reason, ability?}` to a hand card, and to a
battlefield permanent with at least one non-mana activated ability, when
the object is not in `canPlayObjects` at a priority window. One reason,
the first that fails, in the order the engine checks — cheap ones first:

1. **Timing** — a sorcery-speed spell or ability (`TimingRule.SORCERY`)
   outside your own main phase with an empty stack: "sorcery speed".
   `Game.canPlaySorcery(playerId)`.
2. **`{T}` cost on a tapped or summoning-sick source** — "tapped" /
   "summoning sick" (`TapSourceCost`, `Permanent.isTapped`,
   `hasSummoningSickness` for creatures without haste).
3. **A non-mana cost that can't be paid** — `ability.getCosts().canPay(…)`
   false: name the cost from its own text, "can't pay: Discard a creature
   card". This is the Survival answer. `Costs.canPay` is per-cost, so the
   first unpayable one is the message.
4. **Mana** — `ManaOptions` from `getManaAvailable` vs the ability's
   `getManaCostsToPay` (with cost reductions applied the way `getPlayable`
   applies them — reuse its affordability path rather than reimplement):
   "needs {2}{G}{G}, you can make {1}{G}".
5. **A restriction** — `canActivate` false with everything above passing:
   "can't activate now" (an effect forbids it; the per-turn limit in
   `LimitedTimesPerTurn…`; a condition). Name the condition when the
   ability has `AbilityImpl.getCondition`-style hints; else the generic.

A land: "land already played this turn" from `landsPlayed >= landsPerTurn`
(`PlayerView`). A commander in the command zone: the tax folded into (4).

Surface: the card sheet and the hover peek show "Can't activate now:
…" under the rules, never as a control; the pilots' `_card_line` gets the
same text so a model stops proposing it (they aren't options anyway, but
the reason keeps the prompt honest). The XMage rules hints
(`todo/rules-hints-as-their-own-field.md`) are the engine's own partial
version of this and should render beside it, not be duplicated by it.

Cost: `canPay`/`ManaOptions` per unlit object per window. Compute it once
per `render`, only for the seat's own objects, only at `SELECT` priority
windows; measure on `precon-pod` (four 99-card seats) before shipping.
An engine change, so `docs/engine-fork.md` rules: its own commit on
`fullpod`, a pin, `AutoPayGameTest`-style coverage (Survival with and
without a creature in hand, a tapped `{T}` source, a sorcery at instant
speed), and `docs/engine.md` gets the field.
