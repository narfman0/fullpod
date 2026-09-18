# Ask and target prompts say which card is asking

Found by the engine-UI sweep (`docs/engine-ui-surface.md`, 2026-09-18).
`HumanPlayer` sends every ask and target prompt as a `MessageToClient`
whose `secondMessage` is the *source's* log name
(`getRelatedObjectName(source, game)`: "Lightning Bolt [a3f]"), and
`GameImpl.addMessageToOptions` puts it in `options["secondMessage"]`; the
Swing feedback panel shows it in a smaller line under the question.
`DecisionRenderer` reads neither `secondMessage` for asks nor for targets,
and `Target.getMessage` never names its source ("Select a creature to
destroy"). So when two triggers are on the stack and one asks "Select
target creature", nothing on the board says which; when a "Use this
ability?" question doesn't name the card in its text (many do; not all),
the person guesses from the log.

## What to build

Seat: `source: {id, name}` on `GAME_ASK` and `GAME_TARGET` from
`secondMessage` — resolve the `[a3f]` ref to the object's short id through
the registry (the name alone is ambiguous with two copies), strip the
ref from the name. Bridge: `decision_meta` carries `source`. Client: the
action bar and the confirm panel show "— <name>" as a `NameLink` that
opens the card (the live permanent when it is on the board, printed data
otherwise — `cardForOption` already does this for options); the stack
item that is the source glows while the prompt is open (the "stack items
glow their targets" known gap in `board-ui.md` is the same mechanism in
the other direction). Pilot: `render_question` prefixes "<name> asks:".

Small: one field through three layers, no engine logic.
