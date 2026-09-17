# Drop the mage-bench venv now the pilot loop is in-house

The rearch checklist (`docs/rearch.md`) had "move the pilot loop
(`magebench.pilot`) into `fullpod_server`; drop the second venv". LLM
seats were proven on the seat engine with the in-house `pilot.py`
(2026-09-16), so check what still imports or shells out to `magebench`
(the Dockerfile, `engine/setup-engine.sh`, `Makefile` `gameplans`), remove
it, and delete the second `uv sync`.
