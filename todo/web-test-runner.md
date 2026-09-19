# A test runner for web/, so client guarantees can be asserted

The client has no test runner: `web/package.json` has `dev`, `build` and
`preview`, and CI runs `npm ci && npm run build`. Every client guarantee is
therefore structural — you read the component and trust the gates. The
read-only deck view is the current example: `Deckbuilder` renders no search
panel, no steppers, no bulk edit and no Save when `source.kind !== "deck"`
(`docs/decks.md` "Opening a deck read-only"), and nothing but the code says
so. A future edit that adds a control outside a `!readOnly` gate would hand
a precon an editor, and `make check` would stay green.

Adding a runner is a project decision, not a detail of one task — it is a
dependency, a CI step and a convention for where tests live. The owner
decides whether it is worth it.

- **The choice**: vitest + jsdom + @testing-library/react is the default for
  a Vite app (vitest reuses `vite.config.ts`); the alternative is to keep
  asserting client behaviour only through the Playwright work
  (`todo/playwright-in-ci-seat-engine.md`), which tests the real app but
  needs a server and an engine.
- **If vitest**: `npm run test` in `web/`, tests next to the component
  (`web/src/Deckbuilder.test.tsx`), `make check` runs it, CI runs it after
  the build. Mock only `./api` — the point is what the component renders.
- **First tests, the ones that already have no coverage**: the read-only
  view (a precon source renders no search panel and no Save; Clone and Play
  are there), the tab mapping in `Lobby` (`#ai` and a stale saved `ai`
  both land on Decks), and the printing-picker merge in `withArtFrom`.
- **If the answer is no**: say so in `docs/` — "the client is tested through
  the app, not in isolation" is a decision worth recording once, so the
  question stops coming back in review.
