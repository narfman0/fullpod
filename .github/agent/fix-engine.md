
This issue is in the engine lane (label `engine`). Our XMage fork is cloned
and built at `engine/mage`, on a branch `agent/issue-{{N}}` cut from the pin
(`engine/mage.pin`), with no push credentials. `docs/engine-fork.md` is the
fork's record and `docs/engine.md` the seat protocol's.

- Make the engine change in `engine/mage` as one commit, in the voice of
  `git -C engine/mage log --oneline -15`, with a test in the fork: the seat
  harness (`Mage.Player.Seat`) for a prompt or seat bug, `Mage.Tests`
  (`CardTestPlayerBase`) for a rules or CPU-choice bug. Prove it fails
  without the fix.
- Maven: `export MAVEN_OPTS=-Xmx8g`, always pass
  `-Dmaven.repo.local=$HOME/.m2-fullpod-engine/repository -Dmaven.build.cache.enabled=false`,
  build only the modules you need (`-pl <module>`, `-o` once built), and
  never build `Mage.Sets` with `-T`.
- Then write `git -C engine/mage rev-parse HEAD` into `engine/mage.pin`,
  run `engine/setup-engine.sh` (rebuilds the seat modules at the new pin),
  the seat harness (`cd engine/mage && mvn -B -Dmaven.repo.local=$HOME/.m2-fullpod-engine/repository -Dmaven.build.cache.enabled=false test -pl Mage.Player.Seat`)
  and `make goldens`.
- A golden that changes: re-record it only when every difference is the
  change this issue asks for (`docs/engine.md` "Golden games"), and say in
  the commit message and the report which goldens you re-recorded and what
  changed in each. A difference you cannot explain is a reason to stop and
  report, not to re-record.
- In this repository, one commit carries the pin, any `server/` or `web/`
  half of the fix, and the docs (add a section to `docs/engine-fork.md` for
  the fork change). Its message ends `Closes #{{N}}`.
