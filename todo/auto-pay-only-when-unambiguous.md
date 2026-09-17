# Auto-pay only when the choice is forced or indistinguishable; otherwise ask

Owner decision (2026-09-17): the engine must not make a mana choice for a
human that changes what they have left. Not "always ask" — that is XMage's
click-per-source model the browser client exists to escape — but auto-pay
only when nothing is at stake, and the prompt otherwise.

Where it stands (`docs/board-ui.md` "Tap your own mana first"; fork
`SeatPlayer.pickSource`, pin 2026-09-17b): the auto-payer scores each
mana ability, uses only tap-only abilities, prefers a fixed-colour source
for an owed colour pip over an any-colour one, never spends a real cost
(sacrifice, life, mana, counters) for you, and ties fall to battlefield
order. Pilots use the same path and are unaffected by this task.

Footguns in the current code (verified on the fork):

- Side effects are not costs: Ancient Tomb is a tap-only ability whose
  effect deals 2; City of Brass is a tapped trigger. Both rank as clean.
- Restricted mana (a Powerstone token, "spend only on creature spells")
  is picked on colour and count alone — verify the engine's useable list
  filters it for the spell being paid, and test either way.
- A two-mana rock pays a {1} cost and the extra floats away; a mana
  creature is tapped before a basic on a tie; a generic pip is paid from
  a Forest when an Island would have left the right colour up.

The rule:

1. **Clean sources** are tap-only abilities with no effect beyond adding
   mana, on a permanent with no becomes-tapped trigger, no attachment, no
   restriction on the mana, and no creature type.
2. **Auto-pay** when the clean sources can pay the cost and every valid
   way of paying them leaves the same mana available afterwards (same
   colour multiset). Which of three Forests pays {G}, tapping out, a
   mono-colour board: automatic, which is most casts in most games. Pool
   first, as now (what the player tapped by hand is honoured).
3. **Ask** (fall through to `HumanPlayer`'s mana prompt) when the choice
   is not indistinguishable: Forest-or-Island for a generic pip, a dual
   that could be saved, a rock that would overpay, or when only an
   unclean source (pain land, dork, attached land) can cover a pip.
   Taking damage silently is the one outcome a player would not forgive.
4. A scripted seat test (`ScriptedSeat`, a hand-built board) covering:
   three Forests and {G} (auto); Forest + Island and {1} (ask); tapping
   out (auto); Ancient Tomb beside a Forest and {1} (auto, the Forest);
   Ancient Tomb alone (ask); a two-mana rock and {1} with a basic (auto,
   the basic) and without (ask); a dork beside a basic (auto, the basic);
   a Powerstone and a creature spell; Crystal Vein + Forest and {2}
   (auto, both plain abilities — the sacrifice is never used).

Engine change: one commit on `fullpod`, pushed, tagged, pin bumped
(AGENTS.md); its own `engine/mage` clone. The client side of the same
decision is `todo/mana-pay-prompt-multi-select.md`.
