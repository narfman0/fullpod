# Patreon as the subscription — design (as built, 2026-10-03)

A paid plan is a Patreon pledge. An account links its Patreon identity, and
what it pledges to our campaign is its plan here (`plans.md`). Patreon does
the billing, the failed cards, the cancellations and the sales tax; this
server reads a membership and never sees a card. Code: `patreon.py`,
`routes/plans.py`, the link on the user record (`UserStore.set_patreon`).

## Why Patreon (owner decision, 2026-10-03)

It is the "support with perks" shape the Fan Content Policy allows
(donations and sponsorship, never a paywall on the game), it is what the
deck sites in this space use, and it needs no checkout, no payment provider
and no tax handling from us. The cost is a higher fee (10% plus processing)
and no one-time purchases — credit packs still want a real checkout one day
(`credits.md` "Payments"). The plan field does not care who sets it, so a
checkout later replaces nothing here.

## A pledge is worth a plan by its amount

`plan_for(status, cents)`: an `active_patron` entitled to at least
`FULLPOD_PATREON_PRO_CENTS` (1000) is pro, at least
`FULLPOD_PATREON_SUPPORTER_CENTS` (400) is supporter, anything else — a
declined or former patron, a smaller pledge — is free. Amounts, not tier
ids: the two thresholds are the whole configuration, and a tier renamed or
re-made on Patreon changes nothing here. The same thresholds are the prices
the plans sheet shows.

## Linking

1. `POST /api/patreon/link` answers `{url}`: Patreon's consent page with
   scope `identity` (which returns the user's membership to *our* campaign
   only) and a `state` signed with the server secret, bound to the account
   and good for 15 minutes.
2. Patreon sends the browser to `GET /auth/patreon/callback?code&state`. The
   state must be the signed-in account's own. The code is exchanged, the
   identity read (`membership`), and the link stored on the user record:
   `patreon: {id, name, status, cents, plan, linked, checked, refresh_token}`.
3. Every outcome redirects to `/#account?patreon=linked|taken|error`; the
   lobby opens the Account sheet on that hash and the Plan section says what
   happened.

One Patreon account links to one account here (`taken` otherwise): a pledge
is not shared by linking it twice. `POST /api/patreon/unlink` forgets the
link and with it the pledge's plan; cancelling the pledge is done on Patreon.
The link can then move to another account, but the pledge's monthly credit
does not move with it: that is keyed by the Patreon account and paid once a
month in all (`plans.md` "The monthly grant").

The refresh token is the only secret kept, and it never leaves the server:
`/api/me` and the owner's People table carry `public_link` (name, status,
cents, plan, the two timestamps).

## Staying true

Nothing is scheduled, as with the standing grants:

- **The webhook** — `POST /api/patreon/webhook`, public, authenticated by
  `X-Patreon-Signature` (hex HMAC-MD5 of the body under
  `FULLPOD_PATREON_WEBHOOK_SECRET`; Patreon's digest, not our choice). Any
  `members:*` event writes the member's `patron_status` and entitled cents
  onto the linked account; a `…:delete` is a former patron. An event for a
  patron who has not linked is acknowledged and dropped — linking later
  reads the pledge itself.
- **The re-check** — a link last read more than a day ago is read again the
  next time its account asks for `/api/me` (`recheck`), with the stored
  refresh token. Patreon down: the plan as last read is kept and the next
  request tries again. Patreon refusing the grant (revoked there): the
  pledge's plan goes, the link stays with `status: unlinked`, and the sheet
  says to link again.

A plan that changes moves the monthly grant the way any plan change does
(`plans.md` "The monthly grant").

## Setting it up

On Patreon: a creator page with a tier at each threshold; at
patreon.com/portal a client (API v2) whose redirect URI is
`<FULLPOD_PUBLIC_URL>/auth/patreon/callback`, and a webhook to
`<FULLPOD_PUBLIC_URL>/api/patreon/webhook` for the `members:*` triggers. On
the box: `FULLPOD_PATREON_CLIENT_ID`, `FULLPOD_PATREON_CLIENT_SECRET`,
`FULLPOD_PATREON_WEBHOOK_SECRET` as secrets, `FULLPOD_PATREON_URL` (the
campaign page the sheet links to). Without the client id and secret the
feature is off: the sheet says plans are set by hand, and the link route is
a 503.

## Known limits

- Not exercised against Patreon itself: the tests fake the two HTTP calls and
  sign their own webhooks. The first real link on `fullpod-dev` is the test
  of the request shapes.
- An account that never returns is never re-checked; with a missed webhook
  its plan stays as last read. It costs nothing while absent — grants are
  lazy too — and is corrected on its next `/api/me`.
- Pledges in another currency are compared in that currency's minor units.
- Unlinking does not revoke the grant on Patreon's side.

## Tests

`tests/test_patreon.py`: the thresholds; the identity document; the state's
signature, binding and expiry; a refused token as `Unlinked`; the round trip
over HTTP (the plan moving, the token staying private from `/api/me` and the
People table, the second account refused, unlink); one pledge linked,
collected and unlinked account after account paying its month's credit
once; the webhook's signature
and each event; the re-check on a stale link — a lapse found, Patreon down,
the grant revoked.
