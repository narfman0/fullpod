# AI opponents: small follow-ups (`docs/ai-opponents.md`)

- Take generated decks off the user path entirely
  (`golden-decks-authoring-pipeline.md`) — this replaces the old "make
  generation a job with progress" item, which engineered around the
  timeout instead of removing the request.
- Bracket 3 "feel": down-weight the top-200 EDHREC staples in the draft
  pool for more synergy, less staple soup (golden decks reduce the urgency).
- Bracket 5 is "bracket 4 + more game changers"; real cEDH needs combo
  knowledge (Commander Spellbook data) — out of scope until asked.
- Precon face commander: curate DSC/WOC/CMM (the fallback picks the backup
  commander there).
- Gameplan effect measurement: same precon matchup with/without the plan —
  turns to first engine piece, tutor hit rate, game length.
- Bracket estimates are recomputed only by hand; add a version and
  recompute on load when the rules change.
- "Coach" panel reusing the gameplan generator for the human's own deck.
- Found by the golden games (2026-09-17): a spell the engine lists as
  castable whose auto-pay can't pay (the mana would come from a costed
  ability — a Signet, Tribute to the Wild's `{G}` in the precon pod) puts
  a "Pay {W}" prompt to the seat; the pilot's `routine()` answers no, the
  cast is cancelled, and the same cast heads the next window's options.
  The goldens' scripted seat needed a re-ask guard; check what a Haiku
  pilot does with it — each round is a paid call.
