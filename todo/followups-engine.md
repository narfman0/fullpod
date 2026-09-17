# Engine: small follow-ups (`docs/engine-fork.md`)

- mage-bench upstream PRs (#1544 engine bump, #1545 mana chooser, #1546
  rollback) predate the move to a plain fork of magefree/mage
  (2026-09-16); what is worth upstreaming now goes to magefree directly
  (`upstream-prs-magefree.md`). Close or withdraw the mage-bench ones.
- "XMage as a pinned upstream tag + patch series instead of a vendored
  copy" — done by the fork itself (`docs/engine-fork.md`); refresh on each
  XMage release (~monthly) per `docs/engine-refresh.md`.
- Game-scoped RNG: `game-scoped-rng.md`.
- Found by the golden games' first run (2026-09-17, `docs/engine.md`
  "Golden games"):
  - `DecisionRenderer.targetChoices` walks the query's target set (a
    hash set of UUIDs) and the playable list in hash order, so a choice's
    `index` differs between two runs of the same game — the goldens
    compare choices as sets by id and answer by short id to get around
    it. Sorting by the short-id registry's sequence would make index
    answers (what the browser sends) reproducible too.
  - A library search ("Select basic land cards") offers every card in the
    library and the engine re-asks, silently, on a pick that doesn't
    match the filter. Offer only what the target accepts, or say why the
    pick was refused.
  - A card in hand whose only play is a granted ability renders as a
    `cast` with the card's own mana cost: in `satoru-ninjutsu` the
    declare-blockers window offers "Blightsteel Colossus, cast, {12}"
    when what is playable is Satoru's ninjutsu {2}{U}{B}
    (`DecisionRenderer`: a hand card is a cast unless it is nowhere in the
    view). A pilot reads that as a twelve-mana cast and the client labels
    it so. When the object's playable abilities hold no spell ability, the
    choice should be `activate` with `playable_abilities` ("Ninjutsu
    {2}{U}{B}"), as the same card would be from any other zone.
  - Announcing {X} (Blaze, in `charms-duel`) arrives with `max` =
    `Integer.MAX_VALUE`: the engine puts no bound on X, so the client's
    stepper runs to two billion and a pilot's quick answers
    (`options_for`: min, mid, max) are 0, a billion and two billion. Bound
    it by the mana the seat can pay, or at least by the untapped sources.
  - **A game with a modal spell does not resume** (`charms-duel`, marked
    `known_failures.resume`): the recorder writes a `CHOOSE_MODE` answer as
    a bare short id (`{"id": "p66", "type": "uuid"}`, no name), the mode's
    id is new each run, and the feeder stops with "recorded choice p66
    (null) does not exist in this game". Record the mode's index and
    description and resolve it the way abilities are resolved (text, then
    index) — the same fix as the 2026-09-16 ability one, one query type
    further.
  - The log line of an empty Fact or Fiction pile is normalised
    differently by the recorder and the feeder ("Pile 1, going to HAND:
    (none)" vs "…HAND:  (none)", two spaces), so a resume through it
    diverges. Collapse runs of whitespace on both sides
    (`ReplayScript.normalizeLog`).
  - Triggered abilities get their short ids when first rendered, in the
    order the engine lists the triggers — and a `PICK_ABILITY` response's
    `ability_index` follows that order, so two identical Soul Warden
    triggers swap ids and index between runs (`wardens-triggers`). The
    goldens ignore ability ids and indexes in the compare; a stable order
    (by source short id) would let index answers replay too.
