# Plans, and the ad slot — design (as built, 2026-10-03)

Three plans — `free`, `supporter`, `pro` — that differ in two things only:
whether the account sees the ad slot, and how much credit it is granted each
month. The game is the same on all of them. Code: `auth.py`
(`PLANS`, `effective_plan`), the gates in `deps.py`, the grants in
`credits.py`, the sheet's data in `plans.py`, `routes/plans.py`; the client's
`Plans.tsx`. Where a paid plan comes from is `patreon.md`; what credit is and
how it is charged is `credits.md`.

## What is never sold

Gameplay and card data stay free (AGENTS.md "Legal bright lines"; the Fan
Content Policy and Scryfall's terms both require it): every plan plays
unlimited games against XMage's AI with every card, imports decks, reads the
log, undoes and replays. A plan buys the absence of ads and a monthly
allowance for the LLM features — the "AI thinking budget" the product plan
names as the thing to charge for. `plans.py` holds the copy the sheet shows,
and takes its numbers from where they are enforced, so the sheet cannot
promise what the gates do not do.

## The plan an account has

`effective_plan(user)` is the one rule, used by the identity, the grants and
the owner's views: the **higher** of the plan the owner set by hand
(`POST /api/admin/users/{id}/plan`, the Admin page's select) and the plan the
account's linked Patreon pledge is worth. So a lapsed pledge never takes away
a plan the owner gave, and the owner cannot hold an account below what it
pledges. The owner is pro; a new account is free.

## Credit, not the plan, unlocks LLM features

Before this, the free plan was refused LLM features outright. Now the plan
decides the *allowance* and the balance decides the *access*
(`deps._has_llm_access`): a paid plan has LLM features and 402s when its
balance cannot cover the next thing; a free account has them for as long as
it holds any credit — a signup grant, a top-up from the owner — and is
refused (403, "need credit or a paid plan") at zero. That is what lets a
credit pack, when there is a checkout, work for any account without a
subscription. `/api/me`'s `llm_allowed` is this rule plus the server switch
and the `llm_owner_only` flag. Without credit the client shows the LLM
option locked (the upsell); with `llm_owner_only` on, an account that isn't
the owner or a tester is shown nothing at all (`llm_visible`, below the
flag in `soft-launch-auth.md`).

## The monthly grant

`monthly_credit_usd(plan)`: pro `FULLPOD_MONTHLY_CREDIT_USD` (5), supporter
`FULLPOD_SUPPORTER_MONTHLY_CREDIT_USD` (1), free nothing. Both are sized at
about half of what the plan costs on Patreon after its fees — the grant was
20 while the owner handed out pro by hand, which no price would have covered.
Posted lazily, once (`credits.md` "Granting"). A plan that rises mid-month is
granted the difference under `monthly:<YYYY-MM>:<plan>`; one that falls keeps
what it was granted. The month's total is therefore the highest plan's
allowance however the account moved, so flipping between plans farms nothing.

The part a Patreon pledge pays for — the grant above what the plan the owner
set by hand is worth — belongs to the Patreon account, not to the account
that holds the link: it is posted under `monthly:<YYYY-MM>:patreon:<id>`
(the Patreon user id) and paid at most once a month in all, however many
accounts link that Patreon account in turn. Linking a pledge, collecting,
unlinking and linking it from the next account therefore pays the next
account nothing that month; the account paid keeps its credit after an
unlink. A grant posted before the pledge was the key (under
`monthly:<YYYY-MM>`) stands as it is: the account is owed nothing more that
month, and nothing is taken back.

## A game is priced per LLM seat

`estimate_usd("game", units)` — the measured $0.06 is a Haiku 1v1, and a pod
with three pilots makes about three times the calls, so the affordability
check (`check_budget(..., units=)`), the reservation
(`credits().reserve(..., units)`) and the wizard's "Start game · ~$0.18" all
multiply by the number of LLM seats. `estimates_usd.game` on `/api/me` and
`/api/plans` is the per-seat number.

## Ads

`/api/me` carries `ads`: true when the `ads` feature flag is on and the
account is on the free plan (never the owner). The client renders `AdSlot`
where it is true — one slot, in the lobby under the account row, never on
the board. No ad network is connected: the slot carries the house ad ("Full
Pod is free to play…", which opens Plans), so the layout, the flag and the
"no ads" perk can all be tried on a dev box. The flag is off by default.

What has to exist before a network's script goes in the slot — none of it
built, each its own issue when a public host exists:

- a public host with traffic (networks other than AdSense want ~100k monthly
  visitors) and an `ads.txt` at the site root;
- a privacy policy and a consent prompt where the law asks for one, since a
  network sets cookies and the app today sets one session cookie;
- sign-in no longer walling the game (the Fan Content Policy forbids an
  email wall, and an ad a signed-out visitor never reaches earns nothing);
- a look at whether the network accepts pages that show card images.

## The sheet

`GET /api/plans` (public, like the changelog): each plan's name, blurb,
perks, `ads`, `monthly_credit_usd` and `price_usd` (the Patreon pledge worth
it; `null` for free), `estimates_usd`, and `patreon: {enabled, url}`. The
Account sheet's **Plan** section renders it: the three plans with the
account's own marked, and under them the Patreon controls where Patreon is
set up, or "the host sets plans by hand for now" where it is not.

## Known limits

- The per-seat price is linear from one 1v1 measurement; a four-player game
  is also longer, so three pilots likely cost more than three times a 1v1.
  Measure full pods before the pro price and grant are final.
- Supporter's "convenience" perks (more deck slots, longer history) are not
  built — nothing is limited on the free plan today, so there is nothing to
  lift.
- No checkout: credit beyond the monthly grant is the owner's
  `credits grant` (`credits.md` "Payments").

## Tests

`tests/test_plans.py`: the effective plan; the monthly grant per plan and the
mid-month top-up; the pledge's part keyed by the Patreon account, and a grant
posted under the old key neither paid again nor taken; per-seat pricing in the estimate, the reservation and the
402; a free account gaining and using LLM access by holding credit; the
owner setting supporter; `ads` following the flag and the plan; the public
sheet. `web/src/Plans.test.tsx`: the section marks the account's plan, shows
the Patreon controls only where Patreon is set up, says what the callback
said; the ad slot is labelled and opens Plans.
