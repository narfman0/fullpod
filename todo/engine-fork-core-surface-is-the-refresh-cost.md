# Owner decision: shrink the fork's core surface by upstreaming what can go, since every fork commit in core is a conflict on every refresh

Measured 2026-09-24: 70 fork commits above `xmage_1.4.61V1`, of which 68
files and ~4,300 lines are outside `Mage.Player.Seat` (`GameImpl`,
`PlayerImpl`, `RandomUtil`, `TargetOptimization`, the collectors,
`GameOptions`, five card fixes, `pom.xml`). The seat module cannot
conflict; those files are the whole surface a refresh rebases across,
and `docs/engine-refresh.md` now rehearses that rebase weekly and hands
conflicts to an agent — which makes each refresh better handled, not
cheaper. Only fewer commits in core make it cheaper.

`docs/engine-fork.md` "What could go upstream" has the sorted list and
the order: the `LinkedHashMap` swaps (six one-liners, PR-ready) → the
response window with a Java 8 test → the four card fixes (their
upstream-ready branches `upstream/*` already exist on the fork; Ashling
and Wheel of Misfortune are upstream already and drop out on the next
refresh) → then ask about the per-game seed. Every merged one is one
fewer commit to rebase.

Not planned (owner, 2026-09-20: no engine work for its own sake). This
file is the standing question, not work: say yes to a rung of that
ladder and it becomes its own todo file (open the PR upstream, follow
it, drop the commit from `fullpod` when it lands); say no and delete
this file.
