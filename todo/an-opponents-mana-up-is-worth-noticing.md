# An opponent holding mana is something you notice, not something you go looking for

Reported by matt on `fullpod-dev` (`cf5ce91fdf`): "It would be nice if I
knew how much mana my opponents have in their mana pool, perhaps by
highlighting the mana?" Game `789a0c98154f`, turn 25, on a
`mana` decision, with Yurlok of Scorch Thrash on the table.

## Half of this already shipped

The board has always sent every seat's pool, his opponents' included —
`board.state` in that game carries, at seq 676:

```
matt   {R:6,  B:4,  G:6}      (you)
Dihada {R:8,  B:8,  G:8}
Anowon {R:10, B:8,  G:9}
Riku   {R:10, B:10, G:10}
```

— and each seat head renders it. With 30 floating mana on one seat that
chip was 30 separate glyph images, which is not a thing anyone reads as
a quantity; `c294bf0` collapses it to `{R}×10{B}×10{G}×10`
(`docs/board-ui.md`, "A deep pool reads as a number"). Matt's report was
filed against the smear, so the number half of his ask is answered.

## What is left

The other half: **noticing**. The pool chip sits in the seat head among
the counter and monarch badges, styled like them, and an opponent's pool
only matters at the moments it is dangerous — you are about to cast into
open mana, or you are deciding whether to attack. Worth trying, in
rough order of cheapness:

- The chip earns emphasis only while the pool is non-empty *and* it is
  not that seat's turn — floating mana on your own main phase is
  bookkeeping; floating mana on somebody else's is a threat.
- A quieter version of the same idea: the chip is always there, but the
  accent ring only lights when the mana could be spent in response.
- Nothing that animates on every pool change: with Yurlok, or any ritual
  deck, that is a flicker on every tap.

Honest open question worth answering before building: pools empty at the
end of each step, so an opponent's non-empty pool is mostly visible only
while that opponent is acting. Check against a real game (the replay
above, `?at=729&pov=You`) how often a seat other than the active one
actually has mana up — if the answer is "almost never outside Yurlok
decks", the right change may be smaller than a highlight.

Close `cf5ce91fdf` with this, not with the legibility fix alone — and if
the owner would rather close it now on `c294bf0`, this file survives as
the highlight idea on its own.
