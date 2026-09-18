# Implement the few engine cards that hold back whole precons (upstream, or on the fork)

`make precons` (`docs/decks.md` "Precons") holds back 27 published Commander
precons because the engine lacks a card; the leverage is uneven. As of pin
`14afdd3` (2026-09-17), by what one card or one set unlocks:

- **Ichor Elixir** (MOC) — all five March of the Machine Commander decks:
  Call for Backup, Cavalry Charge, Divine Convocation, Growing Threat,
  Tinker Time. One card, five decks.
- **Four commanders**, each the only gap in its deck: Zinnia, Valley's
  Voice (Family Matters, BLC); Winter, Cynical Opportunist (Death Toll,
  DSC); Aminatou, Veil Piercer (Miracle Worker, DSC); Ashling, the
  Limitless (Dance of the Elements, ECC).
- **One card each**: Durnan of the Yawning Portal (Exit from Exile, CLB —
  a shelved, commented-out `SetCardInfo`); Eye of Duskmantle (Revenant
  Recon, MKC); Desert Warfare (Tricky Terrain, M3C).
- **Two or three**: Blame Game (MKC: Feather, Radiant Arbiter; Immortal
  Obligation; Otherworldly Escort); Turtle Power! (TMC: Dimension X
  Pizzasaur, Foot Chopper); Blast from the Past (WHO: Susan Foreman, The
  Five Doctors, The Eighth Doctor — shelved).
- **Sets the engine is still on**: the five SOC decks are 2–3 cards each
  off the set's own `unfinished` list (10 cards in all); Masters of Evil,
  Paradox Power and Timey-Wimey (WHO) 4–8 each; the four Marvel decks (MSC)
  11–18 each. Not worth chasing — they arrive with upstream's set work.

Do the first two bullets as upstream PRs (`docs/engine-fork.md` "What could
go upstream", `todo/upstream-prs-magefree.md` for the order and the state of
the others); a fork-only card is a maintenance cost on every refresh, so
only carry one on `fullpod` while its PR is open. Each card lands with the
engine's usual card test. After a pin bump: `make precons CHECK=--check`,
then `make precons`, then a strategy line for each new file (the sync
prints which), then the engine importer pass the docs describe.
