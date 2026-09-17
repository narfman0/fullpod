# Game log: an × on the log to close it and a small log icon on the board to open it, instead of a settings row, a header button and the L key

Today the log is a preference: `showLog` in `settings.ts`, a "Show the
game log" checkbox in `SettingsSheet` (`Settings.tsx`), a "Show log /
Hide log" header button that only exists on phones (`.log-toggle`,
`board.css`), and the `L` shortcut (`shortcuts.tsx` `toggle-log`). Three
controls for one panel, none of them on the panel. Owner (2026-09-17):
"instead of settings/show game log, and a shortcut, let's add an 'x' to
close the game log, and a small game log icon on the board to open it."

Wanted: the log panel (`.log` in `GameView.tsx`) gets an × in its
heading that closes it; while it is closed, a small log icon (📜-ish,
text or inline SVG — no icon font) sits on the board — the table's top
corner, or the game header's right end next to the connection pill, so
it is in the same place on a phone and a desktop — and opens it. The
settings row, the header "Show log" button and the `L` binding go
(`docs/board-ui.md` "Keyboard" and "Settings" lose their lines; the keys
sheet too). Whether the log is open still persists per browser the way it
does now (`showLog` stays in `settings.ts`; only the controls change), so
a desktop player who keeps it open keeps it open.

On a phone the log is a drawer under the board (`board.css` "Game: log
collapses to a drawer"); the × is at its heading there too. Check at 390
and 1440 px, log open and closed; the draggable stack panel
(`todo/stack-panel-draggable.md`) must not sit under the icon.
