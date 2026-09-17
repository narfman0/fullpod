# Golden decks: the authoring pipeline (generation leaves the user path)

Decision (user, 2026-09-16): deck generation is **not** exposed to players.
The registry is the only way a deck reaches a game; `deck_gen` becomes a
local authoring tool whose output is reviewed and committed. This deletes
the "generation is a ~2 min synchronous request" problem (Fly's proxy would
time it out) rather than building a job queue around it, and takes an
unbounded Opus spend out of a user-triggered path.

- **Repo is the source of truth.** A golden deck is decklist **+**
  hand-reviewed gameplan keyed to the decklist hash, plus bracket,
  archetype, notes and provenance. Anything that carries only the decklist
  is an input, never the record.
- **Generate by CLI, not by panel**: `python -m fullpod_server.deck_gen
  --commander X --bracket N` writes a candidate into `server/data/golden/`;
  you review, edit the gameplan, commit. Same shape as `preprocess.py` /
  `make data`. One operator, rarely, and the output has to land in git — a
  panel on Fly would write to a volume and need hand-copying back.
- **Not a build/predeploy step.** Opus drafting is non-deterministic and
  costs money: generating at image build would produce different decks on
  every cold build. Committed artifacts, not build outputs — consistent
  with `derived-data.md`'s one-derivation-per-artifact rule.
- **CI validates instead** (cheap, deterministic, catches rot): every card
  XMage-implemented, bracket estimator still agrees with the target, GC
  count within bracket, gameplan present and its decklist hash current.
- **A golden game per golden deck** (`docs/engine.md` "Golden games"):
  `python -m fullpod_server.goldens record <slug> --deck <slug> --deck
  <opponent>` committed with the deck, replayed by `make goldens` on every
  engine pin bump — the deck's proof that it still runs, and that the seat
  still renders its cards the same, on the next engine. The pod-sized
  ones are the regression net for engine refreshes.
- **Moxfield as an optional authoring surface, not a sync.** Verified
  2026-09-16: `api2.moxfield.com` returns Cloudflare 403 — programmatic
  access needs a partner agreement and scraping is against ToS, so there is
  no automated sync to build. The half that already works is the export:
  `decks.py` parses Moxfield `.txt` including `(SET) NUM` printings, so the
  workflow is edit in a Moxfield folder → export `.txt` by hand into
  `server/data/golden/` → `make` validates and attaches the gameplan.
  One-way and manual on purpose: if a list drifts upstream without its
  gameplan being re-reviewed, the plan describes a deck that no longer
  exists, which is worse for a Haiku pilot than no plan at all.
- **Admin panel earns its place on the read side**: each golden deck's
  win/loss record from History, to spot duds (already wanted above).
  Generation stays a CLI.
