# The engine's rules hints reach the board as literal `<hintstart/>` text and a false "modified"

Found by the engine-UI sweep (`docs/engine-ui-surface.md`, 2026-09-18);
seen in a local game record (`~/.fullpod/games/7e7719ad3457`): a
battlefield permanent's `rules` were `["This spell costs {1} less …",
"{this} deals 13 damage to each creature.", "<br/><hintstart/>",
"Creatures on the battlefield: 0"]`.

`CardUtil.getCardRulesWithAdditionalInfo` appends to a card's rules, in a
started game: `CardState.info` lines, then `HintUtils.HINT_START_MARK`
(`<br/><hintstart/>`) and one line per ability hint — the engine's
dynamic "why" text: "Creatures on the battlefield: 0", "Cards in your
graveyard: 3" (Tarmogoyf), condition hints ("Metalcraft: no"), and
restriction lines prefixed `ICON_RESTRICT` / `ICON_REQUIRE`, some wrapped
in `<font color=#…>` (`HintUtils.prepareText`). The Swing client splits
on the marker and renders the hints in a smaller font below the card.

Ours passes `rules` through as written (`Fmt.rules`), so:

- `RulesText` renders only `<i>`, `<b>`, `<br>` and the entities; the
  marker's `<hintstart/>` and any `<font …>` show as literal text in the
  card sheet and hover peek.
- `Views.permanentInfo` sets `modified` when the permanent's rules differ
  from `original`'s — and `PermanentView.original` is built with
  `game == null`, i.e. without hints — so every permanent with a hint
  reads "Current rules (modified)" and feeds `grantedKeywords` a delta
  that is a hint line.
- The pilots' prompts carry the marker verbatim.

## What to build

Seat (`Views`): split at the marker — everything before is `rules`,
everything after is `hints: [{text, kind}]` with `kind` from the prefix
(`restrict`, `require`, `good`, `bad`, or none) and the `<font>` wrapper
stripped (`Fmt`); `modified` compares the rules part only. Cards in hand
and closed zones get the same split (their hints are the printed-card
kind: "Cards in your graveyard: 3" on a delve card in hand is exactly the
information a person wants).

Client: `CardSheet` and the peek show hints as a muted block under the
rules, restriction hints with the ⛔ tone the badges already use
(`board-ui.md` "Board legibility"). `BoardCard.hints` in `types/board.ts`.
Pilot: `_card_line` appends hints in brackets — they are the engine
telling the model the count it would otherwise have to work out.

This is the engine's own partial answer to "why won't it light"
(`todo/unlit-card-reasons.md`); land it first, it is a `Views` change
and a client block, no engine logic.
