# Changelog — patch notes per promotion (2026-09-18)

The owner batches promotions to `fullpod-dev` (1–2×/day, `deploy-fly.md`
§7) and wants patch notes: `CHANGELOG.md` at the repo root, one entry per
promotion, and a small "what's new" pip in the lobby for a client that
hasn't seen the latest one.

## Authoring: `fullpod_server/changelog.py`

A local CLI, the same shape as `deck_gen.py` / `gameplan.py`: run once per
promotion, its output reviewed and committed — never invoked by CI, never
player-facing at generation time.

```
uv run python -m fullpod_server.changelog draft --fixes fixes.txt --notes notes.txt
```

`--fixes` and `--notes` are newline-delimited files curated by whoever is
promoting: `--fixes` is user-reported problems that got fixed this batch
(higher priority, shown first); `--notes` is other user-facing changes.
**30 lines combined, refused over** — the cap is enforced on the input,
never by truncating what comes back. Every line is passed to the model
unmodified; nothing is pre-filtered in Python. The `changelog` tier
(Haiku — `docs/llm-providers.md`) gets a forced tool call
(`{summary, fixes[], changes[]}`, `maxItems` ~8 per array) and a system
prompt that says: at most ~8 bullets per section, use judgment on what a
player actually cares about when there's more input than that, merge or
drop the rest, and never invent an item that isn't in the input. Python
never slices or reorders whatever the model returns.

The entry is prepended to `CHANGELOG.md` and printed to stdout; the CLI
does **not** commit. `git add CHANGELOG.md && git commit`, *then* promote
(`docs/deploy-fly.md` §7) — on the owner's word "promote", the agent
running the `promote` skill does both (owner decision, 2026-10-01).

Entry format:

```
## 2026-09-18 — a1b2c3d
One or two sentences a player would care about.

**Fixes**
- card hover preview no longer stretches

**Changes**
- hold an arrow key, or hover/touch-hold a seat's head, to peek their board
```

`fullpod_server.changelog.parse()` is the shared reader (used by the CLI's
`prepend_entry` and by the server route below); `ChangelogStore` parses
once and caches, like the other derived data
(`docs/derived-data.md`) — the file only changes on a redeploy.

## Serving: `GET /api/changelog`

Public, no session needed (`app.py`'s `PUBLIC_API`, like `/api/status`):
`{entries: [{date, sha, summary, fixes, changes}]}`, newest first, capped
to 10. The file ships in the image (`Dockerfile`: `COPY CHANGELOG.md
/opt/fullpod/CHANGELOG.md`, after the client bundle — it's tiny, so it
doesn't need the cache-order care `deploy-fly.md` §5c gives the expensive
layers); `paths.repo_root()` resolves to `/opt/fullpod` there the same way
it resolves to the checkout root in dev, so no new env var.

## Client: a dismissible pip, not a modal

The lobby fetches `/api/changelog` once on mount (not on the 30 s status
poll — it only changes on a redeploy). `localStorage['fullpod.changelogSeenSha']`
remembers the newest entry a visitor has dismissed:

- no stored value at all (first-ever visit) → recorded silently, nothing
  shown. A brand-new player has no reason to see history.
- stored value ≠ the newest entry's sha → a small pill next to the
  engine/usage pills in the play row, "What's new"; clicking it opens a
  panel with that entry's summary and bullets; the ✕ (or picking a new
  game) dismisses it and writes the sha to `localStorage`.

Visible to every visitor, not gated to the owner — unlike the health
pills (`app-health.md`), this is release notes for whoever is playing.

## Known limits

- The sha stamped on an entry is `HEAD` at draft time — normally the
  commit *before* the one that adds the entry, since the CLI writes the
  file and the entry is committed afterward. It's only ever compared against
  itself (the previous entry's sha, for "is this newer than what I've
  seen"), so the off-by-one doesn't matter in practice.
- Nothing enforces that a promotion actually ran `changelog draft` first;
  a promotion with no new entry just means the pip doesn't fire.
- The gathering step — which commits and which fixed reports are worth a
  line — is judgment, not code. The `promote` skill
  (`.agents/skills/promote`, `deploy-fly.md` §7) says where to look:
  `git log origin/deploy/dev..origin/main` and `client.py reports list`
  for the reports this batch fixes. Nothing checks that the lines handed
  to `draft` are the right ones.
