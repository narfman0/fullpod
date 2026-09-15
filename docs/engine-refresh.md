# Refreshing the vendored XMage engine (done 2026-09-15: → 1.4.61V1)

mage-bench vendors a snapshot of XMage (no git history) plus its own engine
delta (~80 modified files + ~15 new: `game_seq`, `WatchResult`,
`ShortIdRegistry`, `BridgeLogEntry`, `ServerGameEventLogCollector`,
observer hooks in `Mage.Client`, Java 21 poms). To move the engine forward
without losing that delta, do a three-way merge in a scratch repo:

1. **Find the vendored snapshot commit**: blobless-clone `magefree/mage`
   and bisect `rev-list tagA..tagB` by comparing `git ls-tree` blob hashes
   of `Mage.Sets/src/mage/sets/*.java` with `git hash-object` of
   mage-bench's copies (all 570 matched at `4f88642753`, 2026-02-03).
2. Scratch repo: commit `base` = snapshot engine dirs; branch `mb` =
   mage-bench's engine dirs; branch `up` = the new tag's engine dirs
   (`Mage Mage.Common Mage.Server Mage.Sets Mage.Server.Plugins Mage.Plugins
   Mage.Client Mage.Tests Mage.Verify Mage.Server.Console Utils pom.xml`,
   excluding `target/ db/ plugins/ saved/`). `git merge up` on `mb`.
3. Conflicts seen for 1.4.61: poms (keep mage-bench's Java 21 / pinned
   plugins), `MageServer.gameWatchStart` (keep `WatchResult`; upstream
   dropped `gameGetView`), `AuthorizedUserRepository` (take upstream's
   shutdown), `Mage.Tests` log4j (keep mage-bench's layout).
4. rsync the merged dirs over `engine/mage-bench` (`--delete`, same
   excludes); bump `Mage.Client.Bridge/Observer/Reports` poms to the new
   version; upstream renamed `Mage.Player.AI.MA` → `AI.MAD` (jar name in
   `config.xml` is irrelevant: plugins load from the classpath).
5. `mvn -q -DskipTests install`; the classpath cache is keyed by engine
   version (`~/.fullpod/classpath/<module>-<ver>.deps.txt`); XMage rebuilds
   its H2 card DBs on a new build. Smoke test: `make test`, then `make smoke`
   (a CPU game to turn 3 through the headless client, `docs/api.md`).
6. Commit on `fullpod`, push to the fork, update `engine/mage-bench.pin`.
