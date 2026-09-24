# Engine: small follow-ups (`docs/engine-fork.md`)

- mage-bench upstream PRs (#1544 engine bump, #1545 mana chooser, #1546
  rollback) predate the move to a plain fork of magefree/mage
  (2026-09-16) and upstream PRs are not planned (owner, 2026-09-20;
  `docs/engine-fork.md` "What could go upstream"). Close or withdraw the
  mage-bench ones.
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
  - Triggered abilities get their short ids when first rendered, in the
    order the engine lists the triggers — and a `PICK_ABILITY` response's
    `ability_index` follows that order, so two identical Soul Warden
    triggers swap ids and index between runs (`wardens-triggers`). The
    goldens ignore ability ids and indexes in the compare; a stable order
    (by source short id) would let index answers replay too.
- Two Soul Warden triggers put on the stack together get their short ids
  (`p77`/`p78`) in an order that is stable within one engine build but
  can flip between builds: `wardens-remembered` / `wardens-triggers`
  re-recorded with the ids swapped at `pin/2026-09-22c`, and swapped back
  at `pin/2026-09-23a`, with no change near triggers either time. It's
  harmless to play but makes golden diffs noisy. Probably a hash-ordered
  collection over the triggers before `Views` registers their ids; find
  it and make the order stable (e.g. the order the triggers were added).

- Divided damage: a chosen target can't be taken back
  (`docs/board-ui.md` "Dividing damage"). `HumanPlayer.chooseTargetAmount`
  removes a re-picked target, but `possibleTargets` omits it and
  `GameHost.answerChoice` only accepts an id in the choices or the event's
  targets. Accept an id in `chosenTargets` on a divide prompt (or list the
  chosen as `chosen: true` choices, as a card search does); the board then
  offers the tap and the pilots the "(chosen — pick again to remove)" label.
