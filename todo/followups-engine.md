# Engine: small follow-ups (`docs/engine-fork.md`)

- mage-bench upstream PRs (#1544 engine bump, #1545 mana chooser, #1546
  rollback) predate the move to a plain fork of magefree/mage
  (2026-09-16); what is worth upstreaming now goes to magefree directly
  (`upstream-prs-magefree.md`). Close or withdraw the mage-bench ones.
- "XMage as a pinned upstream tag + patch series instead of a vendored
  copy" — done by the fork itself (`docs/engine-fork.md`); refresh on each
  XMage release (~monthly) per `docs/engine-refresh.md`.
- Pilots never use a mana ability with a mana cost — a Signet ({1}, {T}:
  add two), a filter land — so a precon pilot with Signets and two basics
  can't cast its four-drop (seen re-recording `precon-pod`, 2026-09-17:
  Kaalia of the Vast prompted with Boros Signet, Plains, Swamp, Swamp up,
  and the pilot's driver cancels every prompt). `AutoPay` could plan a
  Signet as "tap a basic into it": the {1} is itself a payment to plan.
  Not a person's problem (they tap the Signet themselves).
- `GameHost.concede` doesn't clear the seat's pending `Decision`: a
  concede mid-question leaves the stale question in the seat, and
  `next_decision` hands it out again (with `player_dead`, so the app
  drops it — `docs/game-runtime.md` "Leaving and conceding"). Clear it
  in `concede` (and consider a `conceded` flag on the result) so the
  protocol doesn't rely on the client to notice. Also: a concede while
  the game is still choosing its starting player (no priority player
  yet) ends the game as a draw rather than a loss (`setConcedingPlayer`'s
  no-player branch); a second later it's a loss. Seen on the concede
  smoke, 2026-09-17.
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
  - (Fixed 2026-09-17, `pin/2026-09-17j`: a hand card playable only
    through a granted ability — Satoru's ninjutsu on a Blightsteel
    Colossus — renders as an activation with the ability's text, and an
    {X} announcement's `max` is the most mana the seat could make instead
    of `Integer.MAX_VALUE`; the two goldens re-recorded.)
  - (Fixed 2026-09-17, `pin/2026-09-17h`: a modal spell's choice is
    recorded by position and text and replayed by content, and the log
    normaliser collapses whitespace — a game with a charm in it resumes
    again, and an empty Fact or Fiction pile no longer diverges one.)
  - Triggered abilities get their short ids when first rendered, in the
    order the engine lists the triggers — and a `PICK_ABILITY` response's
    `ability_index` follows that order, so two identical Soul Warden
    triggers swap ids and index between runs (`wardens-triggers`). The
    goldens ignore ability ids and indexes in the compare; a stable order
    (by source short id) would let index answers replay too.
