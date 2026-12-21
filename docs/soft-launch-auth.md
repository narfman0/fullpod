# Accounts, magic links, open sign-up, per-user budgets (design, 2026-09-15)

## Anyone signs up with a confirmed email (owner decision, 2026-12-09)

Any address on the sign-in screen gets a magic link, and the account is
created when the link is clicked: every account is an address its owner
proved they read, and nobody is let in on the strength of typing one. This
replaces the invite-only soft launch below, whose allowlist
(`FULLPOD_ALLOWLIST` plus the owner's list on the Admin page, with access
requests for everyone else) and `open_signin` flag (an email alone signed
in as that address, no link) are removed: "I just want confirmed email
users for all." Nothing about an existing account changes: it keeps its
id, role, plan, password and tokens, and signs in exactly as before. What
the old mechanism left in a box's store (the `auth/allowlist` document,
the `access_requests` log, a stored `open_signin` value) is no longer read.
Asking for a link creates nothing, so a typo or a stranger's address costs
one email and no account; the limits are the link request's own (3 per
address per 15 minutes, 20 per IP per hour) and, for money, the per-account
budgets and plans. The sections below are the original design; where they
mention the allowlist or `open_signin`, this section wins.

## The original design

Goal: a hosted Full Pod that only invited people can use, with every game
and dollar attributed to a person. No OAuth, no new dependencies beyond
what is in the venv (stdlib `hmac`/`secrets` sign the cookies; `httpx`
sends email through Resend's HTTP API when enabled). Originally
magic-link-only; optional passwords were added 2026-09-15 (below) —
links remain the account-creation and reset path.

## Identity model

- `users`: `{user_id, email, name, role: owner|friend|tester, created, last_seen}`
  stored at `$FULLPOD_HOME/users/<user_id>.json` (same pattern as decks).
- `sessions`: cookie `fp_session = <user_id>.<expiry>.<hmac>` signed with
  `FULLPOD_SECRET`. On a SQLite store (the default, or an explicit
  `sqlite:///` `FULLPOD_DB_URL`) an unset secret is generated + persisted
  to `$FULLPOD_HOME/secret` on first boot, so a restart doesn't log
  everyone out — the key sits on the same disk as the accounts it signs
  for. With a network store (`FULLPOD_DB_URL` anything else, i.e.
  Postgres) the box refuses to start without `FULLPOD_SECRET`: the
  accounts outlive any one machine's disk, so a key generated onto it
  would sign everyone out and void every access token on a restore or on
  a second machine. There it is a provider secret. HttpOnly, SameSite=Lax, Secure when the request is HTTPS
  or `FULLPOD_PUBLIC_URL` is (behind Fly's proxy, which ends TLS, the
  request itself reads `http`),
  90-day expiry, refreshed on use. No server-side session table needed.
- Magic link tokens: `secrets.token_urlsafe(32)`, stored **hashed**
  (`sha256`) with `{email, expires (15 min), used}` in
  `$FULLPOD_HOME/auth/tokens.json`; single use.
- Allowlist: `FULLPOD_ALLOWLIST` (comma-separated emails) ∪
  `$FULLPOD_HOME/auth/allowlist.json` (owner-editable). Owner =
  `FULLPOD_OWNER_EMAIL`; the owner is always allowed and gets `role: owner`.
- Sign-in is always required (decision 2026-09-15: the original design had
  an auth-off LAN mode with an implicit owner and a per-browser anonymous
  cookie; both were removed — one identity model, and the `open_signin`
  flag covers the LAN convenience). `FULLPOD_OWNER_EMAIL` is required to
  start. Existing local data (decks, ledger rows with `user: anon` or the
  display name) migrated to the owner.

## Endpoints

- `POST /api/auth/request {email}` → always `200 {ok: true}` (no account
  enumeration). Mint a token and hand the link to the configured sender —
  for any address since 2026-12-09 (above); until then only allowlisted
  ones, the rest logged as access requests. Rate limit: 20 per IP per
  hour, then 3 per email per 15 min, and a daily cap on emailed links
  ("Sign-in under attack" below).
- `GET /auth/verify?token=…` → a page with one "Sign in" button (the token
  is not burned); expired/used → `302 /#login?error=expired`. The button
  `POST /auth/verify?token=…` validates + burns the token, upserts the
  user, sets the cookie, `303 /` (or the invite's table). Since 2026-12-21;
  before, the GET signed in.
- `GET /api/me` → `{user_id, email, name, role, budget: {today_usd, cap}}`
  or `401`. `POST /api/me {name}` renames (replaces the lobby name field).
- `POST /api/auth/logout` clears the cookie.
- Passwords (2026-09-15, owner request: "why am I checking email"):
  optional and additive — `POST /api/me/password {password, current?}`
  sets/changes/clears one (signed-in; `current` required when one exists;
  min 8 chars; 10 calls per account per 15 minutes, counted before any
  scrypt, then 429; every scrypt off the event loop), then `POST /api/auth/password {email, password}` signs in
  without touching the inbox (uniform 401 in uniform time, rate-limited
  30/IP/hr, then 10/email/15min). Stored as `scrypt$<salt>$<hash>` on the user row (stdlib
  scrypt, n=2^14 r=8 p=1; never serialized to any API response). Forgot it
  = the magic link, which still signs in; there is no separate reset flow.
  The login form's password field is optional — blank falls back to
  "email me a link".
- Personal access tokens (2026-09-16, for headless clients — scripts, CI,
  the feedback queue's consumer): `POST /api/auth/tokens {label}` mints
  `fp_` + 32 url-safe bytes, returned once and stored sha256-hashed beside
  the magic-link tokens (`auth` collection, `pat:<hash>`; the record keeps
  a 12-char id, label, created, last_used). `Authorization:
  Bearer fp_…` is the account wherever the cookie is (the dependency, the
  middleware, `/api/me` and the game/table websockets all read it); a
  bearer header wins over a cookie and a bad one is a plain 401, never a
  fallback. `GET /api/auth/tokens` lists, `DELETE /api/auth/tokens/{id}`
  revokes, which deletes the record (#130: a revoked one was kept and
  never read, so revoke-and-mint grew the store without end); the lobby's
  Account sheet does both. An account holds at most
  `MAX_TOKENS_PER_ACCOUNT` (20) live tokens; past it minting is `409`. `client.py --token` /
  `FULLPOD_TOKEN` uses one. Same stdlib-only posture as the rest of auth.
- Owner-only: `GET /api/admin/pending-links` (the paste-link sender lists
  unsent links), `GET /api/admin/users` (per-user spend table from the
  ledger, with each account's credit balance and a grant button —
  `credits.md`). The allowlist and access-request routes were removed
  2026-12-09.

Senders (Resend whenever `RESEND_API_KEY` is set, else paste):
- `paste`: the link is written to the server log and to the
  owner's pending-links page; the owner sends it by text/Discord. Without
  `FULLPOD_PUBLIC_URL` the link is the path alone and the Admin page makes
  it whole on its own address (local dev: put `http://localhost:8484` in
  front of the logged path). Zero
  external dependencies — this is how the first 3–5 friends get in.
- `resend`: `POST https://api.resend.com/emails` with `RESEND_API_KEY`,
  from `FULLPOD_MAIL_FROM` (needs a verified sending domain; free tier is
  100/day, 3 000/month — plenty). Swappable for Postmark/SES later.

## Enforcement

- Middleware: when auth is on, every `/api/*` route except `/api/auth/*`,
  `/api/status`, `/healthz` requires a valid cookie; the static client is
  served regardless (it shows the login screen). `/ws/games/{id}` reads the
  same cookie during the handshake; no cookie → close 4401. One deliberate
  exception (2026-09-18, `share-replays.md` "Share links"): `/api/share/*`
  (a public game's replay) and `/api/cards/by-name/*` (the card data it
  needs to render) are cookie-free — a share link works with no account.
  Every other route's requirement is unchanged.
- Ownership: decks get `user_id` (private per user); AI decks, precons and
  gameplans are shared (expensive, not personal) but record `created_by`;
  games record `owner` in `game.created` and only participants + the owner
  may connect. `GET /api/games` (recent games) filters to the caller's.
- Budgets: the ledger already stores `user`; make it the `user_id`. Add
  `FULLPOD_USER_DAILY_BUDGET_USD` (default 2.00) and
  `FULLPOD_USER_MONTHLY_BUDGET_USD` (default 20.00); `_check_budget()`
  checks the user's caps before the global cap; 80% → warning pill, 100% →
  `402` on `POST /api/games` (LLM seats). CPU-only
  games are free and always allowed. The owner has no cap by default.
- Games per person (2026-10-03, #60): a budget only prices LLM seats, and
  a CPU game costs the box heap all the same (`game-runtime.md` "A full
  box" — a handful of games fills it). So each person hosts at most
  `FULLPOD_USER_MAX_GAMES` (2) at once and starts at most
  `FULLPOD_USER_GAMES_PER_HOUR` (12) — `POST /api/games` and a table's
  start; a resume is held to the first and is not a start against the
  second. Past either: `429` with the sentence. `Services.require_room`
  asks, after the box's own cap. The owner is exempt from these two, never
  from the box's. Both are counts over the `games` index
  (`production.md` step 4): the games they created that a session holds,
  and the games they created in the last hour — so a restart forgets
  neither, and a start refused for either is not a game and does not
  count. Known limit: a guest's seat at someone else's table counts for
  the host only.
- Kill switch: the `maintenance` feature flag → lobby loads read-only with a
  banner; game creation returns `503`.

## Client

- `App` fetches `/api/me` first; `401` with auth on → `<Login>` screen
  (email field → "Check your email / ask Jon for your link"); the display
  name moves from localStorage to the account (kept as fallback when auth
  is off).
- Lobby footer: signed-in email, sign out, owner link to `/admin` (a small
  page: allowlist editor, pending links, per-user spend, access requests).

## Order

1. Users + cookie sessions + `FULLPOD_AUTH=off` implicit owner (no visible
   change; attribution switches to `user_id`). 2. Magic links with the
   `paste` sender + login screen + middleware + websocket check (test with
   auth on locally). 3. Allowlist + admin page + per-user budgets. 4.
   Resend sender behind the flag. 5. Deploy (see deploy-fly.md), invite.

## Sign-in under attack (2026-12-21, issue #115)

The sign-in routes are the ones anyone can call, so each is shaped so that
one caller cannot spend it for everyone, fill the machine, or turn it on
someone else.

- **Whose IP.** On Fly the socket peer is Fly's proxy, so the limits key on
  `Fly-Client-IP`, the client address the proxy hands on — read only when
  `FLY_APP_NAME` is set (Fly sets it in every Machine). Anywhere else (the
  LAN mirror, `make server`) the header would be the client's own word, so
  it is ignored and the socket peer is the client (`deps.client_ip`).
  Fly's docs describe the header as the client "from the perspective of
  Fly Proxy" without saying in so many words that a client-sent one is
  replaced; `X-Forwarded-For` is the one they warn is spoofable. An IPv6
  address is keyed as its /64 (an IPv4-mapped one as the IPv4): one line
  or VPS holds the whole prefix, so the full address would be 2**64
  buckets (issue #121).
- **Counters in the store.** Every limit (link requests, password tries,
  the mail cap) is a sliding window in the document store's `ratelimit`
  collection (`auth.RateLimiter`), one document per key under the key's
  sha256, so a restart or a second machine keeps the count and a 100 KB
  address costs 64 bytes. The IP's limit is checked before the address's
  and a refused request writes nothing, so one IP leaves at most its own
  limit's worth of counters. A check is one read and one write under a
  lock for its key's stripe only, so a slow round trip on one counter
  never queues sign-ins on another; nothing else happens in a request.
  The ops loop deletes every counter not written for a day (the longest
  window) once an hour, in one statement (`DocumentStore.delete_older`,
  no read; issue #121). Two machines checking the same key at once can
  each let one more through.
- **Bounded bodies.** An email is at most 254 characters and a password
  1 024 (`models.py`); longer is a 422 before anything is hashed or stored.
- **A daily cap on mail.** With Resend, at most `FULLPOD_MAIL_DAILY_CAP`
  (50) emails go out in any 24 hours, below Resend's free 100 a day (the
  key is shared). Every message counts — a sign-in link and a notice (a
  report's closing email) alike: the cap lives in the sender
  (`ResendSender.held`), so no caller can go round it. Past it a link
  request answers `{ok, limited: true}`, a notice is dropped, and the log
  says why. Mail to the owner — their own link, the digest, a triage
  notice — is outside the cap and never held, so a flood cannot lock the
  owner out. Nothing a reporter does on their own sends mail: the closing
  email goes out only when the owner closes a report, once per report
  (`app-health.md` "Reporter loop").
- **Emailed links name this box, not the request's host.** A box that
  emails links (`RESEND_API_KEY` set) refuses to start without
  `FULLPOD_PUBLIC_URL`, and builds every emailed link from it; the
  request's `Host` header, which anyone can set, never reaches an email.
  No link is ever built from the request's host (issue #121): a box that
  couriers links (paste) without the variable keeps the path alone
  (`/auth/verify?token=…`), which the Admin page copies against its own
  address and the log line marks as "on this server's own address" — so a
  forged request can't put another site's link on the pending list.
- **Uniform time.** A password sign-in runs one scrypt whether the account
  exists, has no password, or has the wrong one (against a throwaway hash
  for the first two), so the answer's timing says nothing about which
  addresses have accounts.
- **Login CSRF.** Opening a link only shows a button; the sign-in is the
  button's POST, and it is refused (403, token unburned) unless the browser
  says it came from this site (`Sec-Fetch-Site: same-origin`, or an
  `Origin` whose host is this box's). Another site can no longer sign a
  visitor into the attacker's account with an image or a redirect. The
  page is not cacheable, not frameable and sends no referrer. A link
  already in someone's inbox keeps working: it opens the page, one click.

## As built (2026-09-15)

`auth.py`. `/api/*` and the game websocket need an HMAC `fp_session`
cookie (`/api/auth/*`, `/api/status`, `/healthz` are public); there is no
auth-off mode. Magic links: `POST /api/auth/request` → `GET /auth/verify`
(a confirm page) → `POST /auth/verify`,
15-minute single-use hashed tokens, rate-limited; sender `paste` (link in
the log + owner admin page), or Resend whenever `RESEND_API_KEY` is set
(`FULLPOD_MAIL_FROM` for the from-address). Any address gets a link
(since 2026-12-09); `FULLPOD_OWNER_EMAIL` is the owner. Decks and games are per account (legacy data → owner). Budgets:
`FULLPOD_USER_DAILY_BUDGET_USD` (2) / `FULLPOD_USER_MONTHLY_BUDGET_USD`
(20) → 402 for LLM games and generation only; owner uncapped.
Client: Login screen, account
bar (sign out), owner Admin page (`#admin`: pending links, people +
spend, plan toggle), personal budget pill. Bootstrapping a fresh box
without Resend: the owner requests a link and copies it from the server
log. Plans
(free/pro) are in `game-runtime.md`.

## Feature flags (2026-09-15)

`flags.py`: booleans, or a choice among a few strings, with a code default,
persisted in the document store (collection `flags`), set by the owner on
the Admin page (`GET/POST /api/admin/flags[/{key}]` — `{enabled}` for a
boolean, `{value}` for a choice, 400 for a value the flag doesn't take; a
button or a select, whatever is registered), surfaced to the signed-out
client via `GET /api/status.features`. Rule: environment variables are for
what is fixed at deploy time (keys, paths, sizes); anything an operator
wants to flip while the server runs is a flag. Registered today:

- **`maintenance`** (default off) — new games refused with "back soon",
  running games finish, lobby banner. Replaces `FULLPOD_MAINTENANCE`.
- **`llm_provider`** (`none` / `anthropic` / `openrouter`, default
  `anthropic`; 2026-09-18) — which configured provider model calls go
  through (Anthropic: Haiku per turn, Sonnet for reviews; OpenRouter:
  DeepSeek Flash for both), or `none` for LLM features off with the keys
  in place. Read on every call: the next game or review uses it, a
  running game keeps its pilot. A provider without a key can't be chosen
  — with one key, that provider is used regardless (`llm-providers.md`
  "Selection").
- **`llm_owner_only`** (default off; 2026-09-18) — LLM opponents, deck
  generation and reviews are locked for every account but the owner's
  and the testers' (`/api/me.llm_allowed` false, 403 on the routes with
  the reason). For trying a model or a prompt before anyone else pays
  for it; the providers stay configured and warm underneath.

  Hidden, not locked (owner decision, 2026-12-10: "invisible so people
  don't even know it's there"): `/api/me.llm_visible` is false for those
  accounts and `credits` null, so the client draws no LLM pilot seat, no
  Gameplan tab or Strengthen, no review, no credit pill, balance or
  Plans section; the public `/api/status` reports `llm: false` while the
  flag is on. With the flag off, an account without credit still sees
  the locked options (the upsell, `plans.md`).

  A **tester** (2026-09-19) is a role the owner gives an account from
  the People table on the Admin page (the role cell toggles friend ↔
  tester; `POST /api/admin/users/{id}/role {role}`): someone helping
  test — reviewing their games, playing LLM pods — while the switch
  holds everyone else out. It is only that: the plan (free/pro) and the
  per-account budgets still apply, so a tester is normally also pro. The
  owner's row can't be re-roled (it is `FULLPOD_OWNER_EMAIL`'s).

Removed 2026-12-09 (top of this page): `open_signin`, which signed an
address in with no link and so let anyone be anyone, the owner included.
Sign-up is not a flag either: every box takes any confirmed address.
