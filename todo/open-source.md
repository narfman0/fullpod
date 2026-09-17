# Open source: how much of this can go public

Investigate, then decide — nothing here is committed to. The repo is
private today (`gh repo view`: PRIVATE, no license) and the engine half is
already public and MIT (`narfman0/mage-bench`, forked from XMage, both MIT),
so the question is only about `server/`, `web/`, `docs/` and the checked-in
data.

What a scrub would have to cover, in rising order of difficulty:

- **Mechanical**: 27 tracked lines carry personal or deployment identifiers
  (`narfman0@gmail`, `/home/narfman0`, `~/workspace/mtg` paths baked into
  `card_data.py`, `fullpod-dev`, the private `claude.ai/code/artifact` plan
  link in `AGENTS.md`). 85 commits, and a scan for `sk-ant-`, `re_`,
  `FlyV1` and PEM headers across every blob in `--all` is clean, so no
  history rewrite is needed — but re-scan before flipping the switch, and
  rotate the cookie/magic-link secrets regardless.
- **Third-party IP in checked-in data** — the real question, and the reason
  to be careful rather than fast. `data/flavor_names.json` is 554 Universes
  Beyond flavor names: 342 Secret Lair, plus Final Fantasy, Lord of the
  Rings, Avatar, Marvel, Fallout, Warhammer. Card *names* are the "card data
  free" side of the bright lines (`AGENTS.md` §legal), but this file is a
  curated compilation of other companies' trademarks — Disney, Paramount,
  Games Workshop, Square Enix, Sega — which is a different posture from
  shipping a script that fetches them. Same class, smaller: the curated
  tables in `brackets.py` (mass land denial, extra turns), `deck_gen.py`
  (`FAST_MANA`), `precons.py` (`KNOWN_COMMANDERS`, 22 WotC product names).
  Safest shape: ship the *generators*, not the *generated* — a public repo
  whose build step fetches from Scryfall, and a `.gitignore`d data dir. That
  also fixes the provenance gap above, so the two tasks want doing together.
- **Branding**: the bright lines forbid "MTG"/"Magic" in branding, and the
  GitHub description today is "Rules-enforced MTG Commander vs AI
  opponents". A public repo is branding. Decide the public name first.

Pushback, because the case against is stronger than it looks:

- **Timing is wrong.** "No prod deploy yet" is a decision in force; the
  product has never been launched. Publishing first fixes the legal surface
  and the name before either is decided, and invites a fork of something
  that doesn't work end to end yet. Nothing about being public helps the
  testing days.
- **Splitting costs more than it returns.** One pinned external checkout
  (`engine/mage-bench.pin`) already needs a documented refresh recipe
  (`docs/engine-refresh.md`) and a per-change push-to-fork ritual. Two or
  three repos means two or three pins, cross-repo CI, and a version matrix
  for a one-person project. If anything goes public it should be one repo,
  not a split — and the natural split (engine vs product) already exists.
- **The prompts are the asset.** The gameplan and draft prompts are where
  the Opus/Sonnet money goes. Publishing them is the one irreversible give.
- **Deploy config should stay private either way**: `fly.toml`,
  `fly.dev.toml`, `docs/deploy-fly.md` name the machine, volumes and sizing.

Most defensible outcome, if the answer is yes: one public repo (server +
web + docs, MIT), generated data excluded and fetched at build, deploy
config and the plan link kept out, decided *after* launch and after the
name. Cheapest useful step meanwhile: keep upstreaming the bridge fixes to
mage-bench, which is already public and is where the reusable work is.
