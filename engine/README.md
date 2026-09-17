# Engine: our XMage fork, hosted in-process

`mage/` is a checkout (gitignored) of **github.com/narfman0/mage**, branch
`fullpod`, pinned by `mage.pin`. The branch is an upstream XMage release tag
plus our engine commits (seeded games, stable ids, the event-log and
replay-feeder collectors, views a headless seat needs, the HumanPlayer
response window, H2 2.4) plus `Mage.Player.Seat`: the engine as a local
service — one JVM hosting games, seats answered over a loopback socket in
newline-delimited JSON. Design and measurements: `docs/rearch.md`; how the
fork is managed (rebase onto the next upstream tag, tag every pin):
`docs/engine-fork.md`, `docs/engine-refresh.md`.

```bash
make engine            # clone @ mage.pin + build (engine/setup-engine.sh)
make server            # the app starts the engine JVM itself
cd engine/mage/Mage.Player.Seat && mvn -Dmaven.repo.local=$HOME/.m2-fullpod-engine/repository test   # the harness
```

`configs/` holds the XMage server config the previous (mage-bench) engine
used; kept for reference until the docs that cite it are gone.
