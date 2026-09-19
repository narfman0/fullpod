# Implement the few engine cards that hold back whole precons (upstream, or on the fork)

`make precons` (`docs/decks.md` "Precons") holds back 23 published Commander
precons because the engine lacks a card; the leverage is uneven. As of pin
`096ba16` (2026-09-19), by what one card or one set unlocks:

- **The five MOC decks** (Call for Backup, Cavalry Charge, Divine
  Convocation, Growing Threat, Tinker Time) are one card each, and the five
  cards — Path of the Animist / Enigma / Ghosthunter / Pyromancer / Schemer
  — are already written in `Mage.Sets`, commented out of
  `MarchOfTheMachineCommander` because their second ability,
  `WillOfThePlaneswalkersEffect`, is a stub: the vote runs and neither
  planeswalk nor chaos happens ("TODO: Implement when planes have been
  refactored"). Uncommenting them would ship five half-working cards. The
  work is the effect: planeswalk is `PlaneswalkEffect`; chaos needs the
  current plane's chaos effects, which today only `RollPlanarDieEffect`
  can reach, so that block wants extracting. Five decks for one effect —
  the best leverage left, and a real engine change, so it is its own task.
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

Do them as upstream PRs (`docs/engine-fork.md` "What could go upstream",
`todo/upstream-prs-magefree.md` for the order and the state of the others);
a fork-only card is a maintenance cost on every refresh, so only carry one
on `fullpod` while its PR is open. Each card lands with the engine's usual
card test. After a pin bump: `make precons CHECK=--check`, then `make
precons`, then a strategy line for each new file (the sync prints which),
then the engine importer pass the docs describe.

Done (pin `096ba16`, 2026-09-19): Ichor Elixir, and the four commanders
that were each the only gap in their deck — Zinnia, Valley's Voice; Winter,
Cynical Opportunist; Aminatou, Veil Piercer; Ashling, the Limitless. Ichor
Elixir turned out not to unlock the MOC decks on its own: each of those
five also wants its own Path card, above.
