# Three tiers: free with discreet ads, an ad-free tier (~$2/month via Patreon), and LLM use pay-as-you-go on credits at cost plus a system fee — investigate the alternatives and the costing before building

Owner (2026-09-19): "we should support a free version with some discrete
ads, a paid version should be maybe roughly 2$ through a patreon
subscription that makes ads not show up, and llm should be pay as you go,
probably credit based (so we can pass through the llm charges and add on
our value-added system fee, i dunno, 20%? investigate alternatives and
costing structure when we get to the task."

Parked behind "No prod deploy yet" (`AGENTS.md`): nothing here is worth
building until there is a public host and a first stranger. It is written
now so the seams the credits work left open (`docs/credits.md` "Payments")
are filled in a shape that fits this, not an earlier guess.

## What exists

- Plans `free` (CPU only) and `pro` (LLM within caps), owner-flipped
  (`docs/game-runtime.md` "Plans").
- Credits (`docs/credits.md`, landed 2026-09-19): a USD balance, an
  append-only credits ledger, charge-at-cost times `FULLPOD_CREDIT_MARKUP`
  (default 1.0), reserve-then-settle for games, standing signup and monthly
  grants, owner CLI and Admin buttons, a "Buy credits" button that says
  "not yet". A `purchase` row keyed by the provider's payment id is the
  whole payment surface.
- The usage ledger with per-call USD estimates and the global daily cap
  that stays first no matter what (`docs/cost-and-usage.md`).

## The shape the owner sketched

1. **Free**: everything that costs us nothing — CPU games, decks, tables,
   history, chat — with a few discreet ads. No LLM.
2. **Ad-free** (~$2/month through Patreon): the same product, no ads.
   Patreon because it exists, handles cards and tax, and its API can tell
   us who is a patron; the app never takes a card number.
3. **LLM use is pay-as-you-go** on the credit balance, for either tier:
   the ledger's cost plus a system fee — the owner's opening number is
   20%, which is the markup knob at 1.2 — bought as credit packs. The free
   tier is not "no LLM", it is "no LLM you haven't paid for".

Whether the ad-free tier also carries a small monthly credit grant (the
current `FULLPOD_MONTHLY_CREDIT_USD` for pro) is the first thing to
decide: it makes the $2 feel like something, and it is the one way a
subscription can lose money.

## Investigate before building (the task, when it is picked up)

- **Ad networks that will take a card-game site** and what "discreet"
  can mean on a board that is already busy: one slot in the lobby and
  the history page, none on the board during a game, none in a spectator
  view someone shared. Read the network's rules on placement and on
  sites with user chat. Check the legal bright lines (plan §07): an ad
  sitting next to card art from Scryfall must not read as a WotC page,
  and Scryfall's image terms need a re-read for commercial use once
  there is revenue.
- **Patreon vs alternatives** for the subscription: Patreon (API,
  webhooks for pledge changes, their fee ~8–12% on $2), Ko-fi, GitHub
  Sponsors (no webhook for tiers?), Stripe direct (we hold the customer
  relationship and the tax problem). The question to answer: what is the
  cheapest way to learn "is this account a patron right now" that never
  puts a card number through our box.
- **Credit packs and the fee**: the model's own numbers — a Haiku game
  ≈ $0.06, a review ≈ $0.10, a strengthen ≈ $0.30 — against what people
  will buy in one go ($5? $10?), the processor's per-transaction minimum
  (a $2 pack on Stripe loses ~15% to the fixed fee), and whether the
  fee is a flat multiplier (the knob, simplest to explain) or a
  per-feature price list (`docs/credits.md` argues against). Compare
  with what the comparable products charge for AI features so the
  number is not invented in a vacuum.
- **Linking accounts**: how a Patreon identity maps onto our email
  sign-in (OAuth link on the account page; a manual "I'm patron X" is a
  support queue). What happens on lapse — ads come back, the balance
  stays.
- **Costing structure**: a one-page model with three columns (free user,
  ad-free user, ad-free + $10 of credits a month): our cost per user
  (hosting share, LLM at cost, processor fees), revenue, margin. The
  point is to know which tier subsidises which before any number is
  fixed, not to be right.

## Done looks like

A `docs/` record of the decisions (tiers, the fee, the provider, ad
placement rules, what a lapse does) and the follow-on `todo/` files it
splits into — the ad slot, the Patreon link and webhook, credit packs on
the payment seam — each landable alone. This file deleted when the record
exists.
