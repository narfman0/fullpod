# The client's tests

The client has a test runner: vitest with jsdom and
`@testing-library/react` (owner decision, 2026-09-29). Before it, every
client guarantee was structural — the read-only deck view stayed read-only
because the code said so, and an edit that put a control outside its gate
kept CI green. A guarantee the client makes now has a test that fails when
it stops holding.

## How it runs

- `cd web && npm run test` is `vitest run`. The runner reuses
  `web/vite.config.ts` (its `test` block): the same plugins and module
  graph as the build, so it is a devDependency and a script, not a second
  build.
- A test sits next to what it tests: `src/Deckbuilder.test.tsx` beside
  `src/Deckbuilder.tsx`. The include pattern is `src/**/*.test.{ts,tsx}`.
- `src/test/setup.ts` is the one setup file: the jest-dom matchers, the
  two browser APIs jsdom leaves out that components call (`matchMedia`,
  which matches nothing — a narrow screen with no hover — and an element's
  `scrollTo`), and a clean document, `localStorage` and URL after each test.
- Test files are TypeScript under `src/`, so `tsc -b` (the first half of
  `npm run build`) type-checks them with everything else; the bundle never
  includes them, because nothing the app imports reaches them.
- `make check` runs `make web-check` after the server's lint and tests:
  `npm ci` when `node_modules` is missing, then `npm run build`, then
  `npm run test`. CI's `web` job (`.github/workflows/ci.yml`) runs the test
  step after the build. The build is ~3 s and the run under 2 s.

## Mock only `./api`

A component test asks what the component renders, never what the network
does, so `./api` is the one module a test replaces. The file says
`vi.mock("./api")` and calls `quietApi(api)` (`src/test/api.ts`) before each
test: every function the module exports, and every method of its namespaces,
then answers with a promise that never settles, the way a slow server would.
The test gives the calls it is about an answer
(`vi.mocked(api.getPrecon).mockResolvedValue(…)`). Everything else — the
board, the seats helpers, settings — is the real module.

A guarantee that lives in a pure function is tested as one, with no render
(`withArtFrom`, the printing picker's merge). Logic that sits inside a
component's `useMemo` and has a rule worth stating moves out into a named,
exported function so the rule can be asserted: `continuingFor`
(`src/game/continuing.ts`), when a zone sheet stays open across a
several-targets prompt, came out of `GameView` that way, and its first
test run found a one-card "up to one" target holding the sheet open.

## What belongs here, and what in the browser checks

- **Here**: a component honouring its own gate or contract, given props and
  `./api` answers — the read-only deck view has no editor controls; the
  lobby's tab mapping lands an old `#ai` on Decks; a several-targets
  prompt keeps its zone sheet open and a one-card one doesn't; two seats
  sharing a label are two seats on the board. Fast, no server, no
  engine, run on every push.
- **The browser checks** (`.github/workflows/browser-checks.yml`,
  `server/tests/e2e/`): the real app, a spawned server and the engine at
  the pin, in Playwright's Firefox — whether the pieces work together
  (the host's Skip reaching another seat, a smoke game to turn 3). They run
  when the engine or the e2e scripts move and once a night; a client
  guarantee that needs no server does not go there.
- **Neither**: how it looks. Layout and visual checks stay by eye, in the
  dev box or a headless browser.

## Known limits

- jsdom has no layout: nothing measured (a row's width, a sheet's height)
  is asserted, and a component that needs `ResizeObserver` falls back to
  its no-observer path. A stylesheet is an empty module in a test, except
  one imported `?raw` (`vite.config.ts` `test.css`): its text, for a test
  that pins a rule a layout bug turned on (the phone toolbar's `top: auto`
  in `Deckbuilder.test.tsx`), never for how the page looks.
- `matchMedia` matching nothing means tests see the narrow-screen, no-hover
  client; a desktop-only branch needs its own stub in that test.
