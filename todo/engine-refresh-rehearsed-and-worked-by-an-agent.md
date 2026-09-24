# An engine refresh is rehearsed against upstream master every week, and an agent works the conflicts and the changed goldens, so the next XMage release lands without waiting on the owner

The two-stage refresh (`docs/engine-refresh.md`: `engine-upstream.yml`
finds the release and rebases, `engine-pin.yml` builds, tests, pins and
merges) has run three times and never past its first step: the fork was
cut on `xmage_1.4.61V1` (2026-08-12) and upstream has not released since.
The rebase, the force-push and the handoff are untested. Measured
2026-09-24: 70 fork commits above the release, of which 68 files and
~4,300 lines are outside `Mage.Player.Seat` (`GameImpl`, `PlayerImpl`,
`RandomUtil`, `TargetOptimization`, the collectors, `GameOptions`, five
card fixes, `pom.xml`); upstream `master` is 440 commits ahead. The seat
module cannot conflict; those 68 files are the whole surface, and the
next release will stop stage one on some of them. Stage one's failure
mail is then the owner's Monday.

Parts, in order; cut a part into its own file when it is handed out.

## 1. Rehearse (first)

`engine-upstream.yml` gets a `rehearse` input (and a second weekly
schedule with it on): resolve the target to `master`'s head instead of
the newest release, do the rebase in the runner, push nothing. Success
means "would rebase clean"; a conflict fails the run the way the real
one does, with the stopping fork commit and the conflicting files in the
summary. `master` moves daily, so this is not the release, but a
rehearsal a week tells us weeks ahead which of the 70 commits will
fight, and which resolutions to have ready. Nothing else changes: the
Monday release check stays as it is.

## 2. An agent works the conflict

When a refresh (real or rehearsed) fails, a job in the same workflow
runs the Claude Code GitHub Action (`anthropics/claude-code-action`,
`ANTHROPIC_API_KEY` or a subscription token as a repository secret) —
here rather than a cloud routine because this is where
`ENGINE_FORK_TOKEN` already lives, the JDK build is heavy for a sandbox,
and a routine pushes only to `claude/*` of the repo it is attached to.
The job: clone the fork with the token, redo `git rebase --onto <tag>
<base> fullpod`, resolve each conflict from the fork commit's message and
`docs/engine-fork.md` (one commit per fix stays one commit; a fork commit
that upstream now carries is dropped, the way `da7b87c` will be), run the
harness (`mvn test -pl Mage.Player.Seat`), push `refresh/<tag>` to the
fork, dispatch `engine-pin.yml` on that sha with `land` off, and open a
PR on the fork (`refresh/<tag>` → `fullpod`) whose body names each
resolution and links the pin run. Nothing force-pushes `fullpod`; the
owner merges the PR (or the pin workflow does, once a resolver PR that
touched only the seat module has proved itself a few times).
`engine-pin.yml`'s "the sha is on `fullpod`" check must accept a
`refresh/*` branch when `land` is off.

## 3. An agent reads a changed golden

When stage two's goldens fail, the same action reads the golden diff and
the surefire report and posts one verdict on the open pin PR: an
upstream rules or card change the golden should now record (say which
upstream commit), or a regression in one of ours (say which). It changes
nothing; the PR still waits for eyes, but it arrives with the reading
done. `docs/engine.md` "Golden games" says what a changed golden means.

## 4. Owner decision: shrink the surface

Every fork commit in core is a future conflict. Wheel of Misfortune is
upstream already (#16355); the four card fixes (Aminatou, Winter, Zinnia,
Ichor Elixir) and the Ashling backport are the same shape, and the
`GameOptions`/`GameImpl` hooks are the hard ones. Upstream PRs are not
planned (owner, 2026-09-20; `todo/followups-engine.md`); this is the one
lever that makes each refresh cheaper rather than just better handled.
Not work until the owner says so.

Done when: a rehearsal has run green or red on the schedule, a red one
has produced a resolver PR with a green harness, and
`docs/engine-refresh.md` records the three paths (clean, rehearsed,
resolved) in place of "the by-hand recipe takes over".
