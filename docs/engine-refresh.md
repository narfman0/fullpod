# Refreshing the engine: rebase the fork onto the next XMage release

The fork (`engine-fork.md`) is upstream's release tag plus a short series of
commits. Moving to a newer XMage is a rebase, not a re-vendor — and in the
good case nobody does it: two workflows carry a release from upstream to a
merged pin on `main`.

## The automated path (as built, 2026-09-17)

**Stage one — `engine-upstream.yml`** (Mondays, or Run workflow with a
tag). Finds upstream's newest stable release (`gh release list
--exclude-pre-releases`; betas are pre-releases, `master` is daily card
churn), and the release the fork's `fullpod` sits on (`git describe --match
'xmage_*'` — the fork carries upstream's release tags, so no state file
records the base). Same tag: done. Otherwise it rebases `fullpod` onto the
new tag, pushes it (`--force-with-lease`, so a push that landed since the
clone is never overwritten), pushes the release tag and a
`pre-refresh/<tag>` tag at the old head, and dispatches stage two. A
conflict pushes nothing: the run fails with the stopping commit and the
conflicting files in its summary — GitHub mails a failed run — and the
by-hand recipe below takes over from step 3.

**Stage two — `engine-pin.yml`** (dispatched by stage one; Run workflow
with a sha, or with nothing for the head of `fullpod`, for any other
engine bump; `land` off = build and test only, nothing pushed). The only
CI that builds the engine: `engine/setup-engine.sh`
at that sha (the script a dev box runs), the seat harness, `make goldens`;
then a one-file commit bumping `engine/mage.pin` on `engine-pin/<pin>`, a
PR, and — when harness and goldens both passed — the `pin/<date>` tag
pushed to the fork and the PR rebase-merged. The same `ci.yml` checks run
first in the workflow, since a branch pushed with the repository token
gets no PR checks of its own. When something failed, the PR stays open
saying what, no tag is pushed, and the run fails: a golden that no longer
replays is the review step, not a nuisance — an upstream rules or card
change is exactly what the goldens exist to catch.

Known limits: no smoke game in stage two (it needs the Scryfall oracle
bulk for the card index; the goldens boot a seat JVM the server's way, and
`deploy-dev.yml` plays the real smoke against the box). `main` never
deploys itself, so a landed pin reaches `fullpod-dev` with the owner's
push to `deploy/dev`, as everything does.

**Setup, once.** A fine-grained personal access token for `narfman0/mage`
alone (Contents: read and write), stored here as the repository secret
`ENGINE_FORK_TOKEN`. Everything in this repository — the dispatch, the
branch, the PR, the merge — uses the repository token. Failed-run mail is
GitHub's default notification for the owner (Settings → Notifications →
Actions, if it ever goes quiet).

**Working on the engine while a refresh lands.** Stage one rewrites
`fullpod` (rebase); a clone with unpushed engine commits rebases onto the
new head (`git rebase origin/fullpod`). The old head is `pre-refresh/<tag>`
and every pin is a `pin/*` tag, so nothing is lost. Engine changes stay one
at a time (`AGENTS.md`); the Monday schedule is the slot to avoid.

## By hand

What the workflows do, for a conflict or a box with no Actions:

1. **Pick the tag.** Upstream tags every release (`xmage_1.4.61V1` is
   current; `master` gets daily card churn — pin tags, not `master`).
2. **Tag the current pin** so old product commits still build after the
   force-push: `git -C engine/mage tag pin/<date>` (already the convention:
   every bump is a `pin/<date>` tag).
3. **Rebase.** `git -C engine/mage fetch upstream --tags` then
   `git rebase --onto xmage_1.4.62V1 xmage_1.4.61V1 fullpod`. Only the
   engine commits can conflict (the module directory is ours alone);
   resolve, keep them one commit each.
4. **Build and test.** `engine/setup-engine.sh` builds; `mvn test -pl
   Mage.Player.Seat` (against `FULLPOD_SEAT_M2`) runs the harness; the
   classpath cache in `~/.fullpod/classpath/seat-<pin>.deps.txt` is keyed by
   pin, and the card DB is rebuilt by `prewarm` (`--scan-only`).
5. **Push and pin.** `git push -f origin fullpod`, tag the new head
   `pin/<date>` and push the tag, write the sha to `engine/mage.pin`, run
   `make check`, `make goldens` and `make smoke`, commit. CI checks the pin
   is a commit of the fork's `fullpod` before a deploy. (Or, after the
   push: Run workflow on `engine-pin.yml`, which is steps 4–5.)
6. **Data.** `make data FORCE=--force` regenerates the implemented-card list
   from the new `Mage.Sets` sources (the image derives it at build time).
