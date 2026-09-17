# Refreshing the engine: rebase the fork onto the next XMage release

The fork (`engine-fork.md`) is upstream's release tag plus a short series of
commits. Moving to a newer XMage is a rebase, not a re-vendor.

1. **Pick the tag.** Upstream tags every release (`xmage_1.4.61V1` is
   current; `master` gets daily card churn — pin tags, not `master`).
2. **Tag the current pin** so old product commits still build after the
   force-push: `git -C engine/mage tag pin/<date>` (already the convention:
   every bump is a `pin/<date>` tag).
3. **Rebase.** `git -C engine/mage fetch upstream --tags` then
   `git rebase --onto xmage_1.4.62V1 xmage_1.4.61V1 fullpod`. Only the five
   engine commits can conflict (the module directory is ours alone); resolve,
   keep them one commit each.
4. **Build and test.** `engine/setup-engine.sh` builds; `mvn test -pl
   Mage.Player.Seat` (against `FULLPOD_SEAT_M2`) runs the harness; the
   classpath cache in `~/.fullpod/classpath/seat-<pin>.deps.txt` is keyed by
   pin, and the card DB is rebuilt by `prewarm` (`--scan-only`).
5. **Push and pin.** `git push -f origin fullpod`, tag the new head
   `pin/<date>` and push the tag, write the sha to `engine/mage.pin`, run
   `make check` and `make smoke`, commit. CI checks the pin is a commit of
   the fork's `fullpod` before a deploy.
6. **Data.** `make data FORCE=--force` regenerates the implemented-card list
   from the new `Mage.Sets` sources (the image derives it at build time).
