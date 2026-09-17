# Game-scoped RNG so concurrent games are resumable

The one open phase of pause/resume (`docs/save-resume.md`; phases 1–6
landed 2026-09-16): one RNG per JVM means two tables at once run but
neither is resumable. Give each game its own seeded RNG in the fork.
Games with an XMage CPU seat are never resumable by that route (its
choices aren't query events) — say so in the resume reason.
