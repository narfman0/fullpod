# Hold/long-press Pass to jump to a chosen stop, instead of tapping through ~10 windows

Playtester feedback (a friend of Matt's, relayed 2026-09-18, not filed as a
report — a chat suggestion, refined in conversation): floating mana for an
instant during an opponent's turn, deciding nothing on the stack is worth
responding to, then wanting to hold that same mana specifically until just
before your own turn (or a different plan for a different window) — right
now that means tapping Pass at every window that isn't already one of the
fixed "smart stops."

## Current shape

Smart stops (`docs/game-runtime.md:118-122`, `bridge_protocol.py:248-266`)
already auto-pass everything except main phases, declare attackers/blockers,
end of turn, and any window where the stack is non-empty — a static per-seat
default (`should_auto_pass`, `game.stops_for`, `xmage_game.py:165-173`). It
already collapses most empty windows; the gap is that it can't know the
player's actual plan for held mana, so it can't jump straight to the one
window they're waiting for. "Full control" (the `F` key / the "Smart
stops" ↔ "Full control" button, `GameView.tsx:270-274`) is the opposite
lever — ask at *every* window — and is unrelated to this: it already has its
own toggle, stays as-is, and this task doesn't touch it.

Related but distinct: `pass-all-triggers-on-stack.md` is about draining
*your own* multiple triggers within one stack, not skipping across steps or
turns to a chosen point.

This folds in and replaces a line that was in `followups-client.md`
proposing a held-Ctrl temporary full control and an Arena-style Enter /
Shift+Enter "pass until opponent acts / pass the turn" stop rule — both were
partial, scattered versions of the same underlying need; full control
already has its own button (above), so only the "jump to a chosen stop"
half is still open, covered here.

## What to build

Holding Pass (desktop: press-and-hold, the same "arm a timer only when
there's something to hold for" pattern already used elsewhere,
`docs/board-ui.md` "Keyboard"/hold sections; mobile: long-press) reveals a
small menu of stop points instead of firing a plain pass:

- Pass until my turn
- Pass until [previous seat in turn order]'s end step — one window before
  your own untap; the "just before my turn" case
- Pass until the stack resolves

Server-side: `seat_loop.py`'s `human_loop` already runs a silent auto-pass
loop (`should_auto_pass`/`is_empty_priority_window`) against the seat's
fixed default. Chosing a menu option sets a temporary per-seat override
predicate for that loop instead of the fixed default, cleared the moment the
chosen condition is met, or the instant anything shows up that isn't a
plain "priority" decision with an unchanged stack — same rule
`pass-all-triggers-on-stack.md` already spells out: never eat a real
decision (a trigger with a target, an opponent casting something new, a
may-ability). Log the run as a batch of explicit passes the player asked
for, not a silent auto-pass, so a replay doesn't look like the turn played
itself.

Client: the held/long-pressed Pass button shows the 3 options; picking one
sends it and the UI should read as "waiting until X" (so it doesn't look
frozen) until the loop's stop condition fires and a real decision comes
back.

No engine change needed — this is a variant of the existing Python
auto-pass loop, not new rules logic. (XMage's own engine has native
pass-until-stop flags — F9/F10/F11 — with roughly this same shape, but
they're unwired from our JSON API and reaching them would be an
`engine/mage`-clone-scale change; not needed here.)
