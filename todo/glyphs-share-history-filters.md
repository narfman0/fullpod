# Glyphs for the word-buttons (share, settings, …), Share in the replay, History paginated with search and filters, and the prompt-cache hit rate dropped

Four pieces, one task; the last is a separate commit and splits off
cleanly if handed to someone else.

## 1. Where words could be glyphs — investigate first, then do it

Every screen carries text buttons where a well-known glyph would read
faster and take less room, especially in the History row's action strip
and the lobby footer. Inventory (text as it is today → candidate):

- History / People / Spectate rows (`web/src/Lobby.tsx` `GameList`,
  ~line 798–817): **Copy link** → the common share glyph (the box with
  the up-arrow; ⤴ / "share" icon, not a chain link), **Report** → ⚑ or
  the speech-bubble-with-! , **Hide/Unhide** → an eye / crossed eye,
  **Review**, **Replay**, **Watch** — these three are the row's verbs
  and may stay words (Watch/Rejoin/Resume are the primary action;
  keep the primary as a word). The delete **×** and **follow** link
  already exist; keep them consistent with whatever is chosen.
- Lobby footer (`Lobby.tsx` ~662–666): **Account** → 👤 / person glyph,
  **Settings** → ⚙, **Admin** stays a word (rare, owner-only),
  **Sign out** → ⏻ or door glyph, **Send an idea** → 💡 / ✎.
- Game header (`web/src/GameView.tsx` ~335): **Copy link** → share glyph
  (same one as History; this is the `#share/<id>` form,
  `docs/share-replays.md` "Share links"), **Back to lobby** → ← (the
  replay already uses "← Lobby" and "✕ Close", `web/src/Replay.tsx`
  ~367).
- Pod table (`web/src/PodTable.tsx` ~114, 149): **copy link** → share
  glyph, **Invite** may stay.
- Decks tab (`Lobby.tsx` ~489–527): **Edit** → ✎, **+ New deck** and
  **Import** stay words.
- Account sheet (`web/src/Account.tsx`): **×** revoke is fine; **Open**,
  **New token**, **Buy credits** stay words.

Rules for the swap, so it doesn't turn into a puzzle:

- A glyph button keeps its words as `title` and `aria-label` (screen
  readers, hover); the copied-state feedback ("copied ✓") stays visible
  text, so a share glyph flips to a ✓ for a second.
- One glyph per meaning everywhere: the share glyph is the same in
  History, People, Spectate, the game header, the replay and the pod
  table. Put the choices in one small map (`web/src/glyphs.ts` or
  similar) so the audit is one file; inline SVG (`currentColor`, ~1em)
  where no Unicode glyph renders reliably on Fedora/Android/iOS — the
  share glyph in particular has no good Unicode form; a 3-line SVG does.
- Primary actions (Watch, Rejoin, Resume, New game, Play/Pause) stay
  words; glyphs are for the secondary strip. Keyboard shortcuts
  (`web/src/shortcuts.tsx`) unaffected.
- Legal bright line applies: no WotC-style marks. Generic UI glyphs only.
- Record the map and the rule in `docs/board-ui.md` (or a short
  `docs/glyphs.md` if it doesn't fit); a screenshot pass at phone width
  (headless Firefox against the dev build) before landing — the History
  row's action strip is the one that overflows on a phone today.

## 2. Share in the replay

`Replay.tsx` has Review and Close/Lobby in its header (~377–387) but no
way to share. Add the share glyph there: copies `${origin}/#share/<id>`
like `GameView.copyLink` (`GameView.tsx` ~127) and the History
`copyShareLink`; one shared helper (`web/src/api.ts` or `share.ts`)
replaces the three copies of the clipboard + `window.prompt` fallback.
Shown only when the game is public (`GameInfo.visibility !== "private"`,
same gate as the History row) and has a turn played; on a `share`
(no-account) view it is still shown — a viewer passing the link on is
the point. `docs/share-replays.md` "Share links" lists where the button
appears; add the replay.

## 3. History: paginated, searchable, filterable

Today `listGames(100)` (`Lobby.tsx` ~233) fetches the newest 100 and
the server caps at 100 (`routes/games.py` ~203–211); `history.list_games`
(`server/src/fullpod_server/history.py` ~187) walks every game directory
by mtime and stops at `limit`. Owners with `all=1` and anyone with a
long history hit the wall and nothing says so.

- **Server**: `GET /api/games` takes `limit` plus a cursor (`before=<started ts>`
  or `offset`; cursor is preferable — the list is mtime-ordered and
  games end out of order), and filters: `q` (substring on deck names,
  seat labels, commander, format, game id), `result`
  (`won|lost|done|aborted|paused|live`), `format`, `since`/`until`
  dates, `person` (owner `all=1` view). Response carries `next` (the
  cursor, absent on the last page). `list_games` already takes `keep`;
  filters compose onto it, but the walk must keep going past `limit`
  matches only as far as needed — don't summarize every directory for
  a page. `summarize_game` is cached per events file (`_CACHE`), so a
  text search over the box is cheap after the first pass; note the
  cost in the docs anyway. Shapes in `shapes.py` (`Games`,
  `GameSummary`), the OpenAPI types regenerate
  (`web/src/types/openapi.d.ts`).
- **Client**: History gets a search box and a filter row (result chips,
  format, "with <person>" from `seat_people`), a "More" button (or
  scroll sentinel) that appends the next page, and the count shown
  ("40 of 212"). Filters live in the hash (`#history?q=…&result=won`)
  so a filtered view is a link and Back works, like the tab hash
  (`Lobby.tsx` ~208). The Play tab's recent-8 slice and the People tab
  keep the simple call. Owner's "every game on the box" toggle
  becomes a filter chip in the same row.
- `docs/api.md` (the endpoint) and `docs/share-replays.md` /
  `docs/multiplayer-pods.md` where History is described; tests in
  `server/tests/test_history.py` (or where `list_games` is covered) for
  the cursor and each filter.

## 4. Remove the prompt-cache hit-rate measurements

Owner decision 2026-09-20: the models we run are too small for prompt
caching to matter (Haiku pilots; `docs/llm-providers.md` ~119 already
says the number is only meaningful for Anthropic models), so the metric
is noise and its regression alert is a false alarm. Remove the
**measurement and its displays**, not the ledger columns —
`cache_read`/`cache_write` stay in `UsageLedger.record` and
`estimate_usd` (`server/src/fullpod_server/usage.py` ~45–125) because
they price the calls correctly.

- `usage.py` ~177–184: `cache_hit_rate` and `cache_warning` out of
  `summary()`; `server/tests/test_usage.py::test_cache_hit_rate_and_warning`
  goes with it.
- `health.py` ~337–356 (`cached_tokens`, `cache_hit_rate` per day),
  ~396 (the "cache NN%" in the day line), ~466–472 (the `cache` alert);
  `test_health.py` ~128–141 and ~432.
- `shapes.py` ~420, ~438, ~767 (`cache_hit_rate` fields); OpenAPI types
  regenerate.
- Client: `web/src/Health.tsx` ~133, ~178, ~195 (the "cache" column),
  `Lobby.tsx` ~396–397 (the usage line and ⚠), `web/src/types/health.ts`.
- Docs: `docs/cost-and-usage.md` ~31, `docs/app-health.md` ~127–128 and
  ~163, `docs/llm-providers.md` ~112–119, `docs/deploy-fly.md` ~232;
  `docs/phase0-metrics.md` is a historical record and stays as is.
- `fullpod_server.client` prints nothing about it today (checked); keep
  it that way.

Done when: the glyph map exists and every listed button uses it or is
recorded as deliberately left a word; the replay shares; History pages,
searches and filters with the state in the hash; `cache_hit_rate` is
gone from the API and the UI; `make check` passes; this file is deleted.
