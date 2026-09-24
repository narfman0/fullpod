# Golden opponents: 10–20 curated decks, brackets 2–4

Goal: a full table at any of brackets 2, 3 or 4 that looks like what
people actually bring to commander night — several playstyles per
bracket, modelled on published / community archetypes — instead of
random precons or one-off LLM drafts.

- **The registry, the authoring CLI and the checks are built**
  (`docs/golden-decks.md`): `server/data/golden/<slug>.json` is decklist +
  hand-reviewed gameplan + bracket, archetype, notes and provenance;
  `deck_gen` writes candidates, CI validates every committed file, and a
  golden deck is served wherever a generated one is. What is left here is
  the decks themselves and the product around them.
- **Coverage matrix** (target 4–6 per bracket, 12–18 total):
  - Bracket 2: precon-strength — precon + modest upgrades; e.g. tokens
    go-wide, tribal/typal, lifegain, +1/+1 counters, simple voltron,
    group hug.
  - Bracket 3: upgraded — aristocrats, spellslinger, reanimator, lands,
    artifacts/treasure, enchantress, midrange value, light stax-ish
    control; ≤3 game changers, no 2-card infinite combos.
  - Bracket 4: optimised — fast mana + tutors + a real win line: storm,
    combo-control, turbo reanimator, Thoracle-free combo, stax.
  - Across each bracket cover mono / two / three colours and at least one
    each of aggro, value, interaction-heavy, synergy/combo, political.
- **Constraints per deck** beyond what `deck_gen --check` already
  enforces: a sane mana base (lands, colour sources by pip weight), no
  cards with known engine misbehaviour, and a commander + plan that play
  well under Haiku (the plan tells it the line; the deck shouldn't hinge
  on tricky sequencing the pilot can't do).
- **Process**: pick commanders by popularity and archetype clarity →
  start from a published list or a `deck_gen` draft → one CPU game and one
  Haiku game each (plays lands, casts commander, does its thing, wins
  sometimes) → edit the gameplan → record its golden game → commit. Track
  each golden deck's record from History to spot duds.
- **Product**: the Decks tab's "Curated decks" section lists the
  registry by bracket, golden decks first (`golden: true`), with nothing
  yet marking which rows are golden; the wizard's "Match my bracket"
  default and random-by-bracket preferring golden over generated are
  built (`docs/golden-decks.md` "How a golden deck reaches a game"). Left:
  wizard **"Fill the table at bracket N"** picks distinct archetypes with
  colour variety (no duplicates at one table). Precons stay as the
  bracket 1–2 default.
- A golden deck's gameplan ships in its file and is never regenerated
  (`docs/golden-decks.md`); `make gameplans` pre-warms the precons' plans only.
