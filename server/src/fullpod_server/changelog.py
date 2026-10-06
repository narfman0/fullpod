"""`CHANGELOG.md` at the repo root: one entry per promotion, prose written by
the `changelog` tier (Haiku), never by hand and never by the app at
runtime. A local authoring CLI, same shape as `deck_gen.py` / `gameplan.py`:
run once per promotion, output reviewed and committed *before* the push
that actually ships it (`docs/deploy-fly.md` §7).

The caller (a promotion skill, or the owner) curates the raw material —
notable commits, closed report-queue items — into two plain-text files, one
line each. This module never trims that input: the cap is enforced by
refusing over 30 lines combined, not by dropping any of them, and the model
is the one deciding what is worth a bullet from what it is given.

    uv run python -m fullpod_server.changelog draft --fixes f.txt --notes n.txt

Entry format:

    ## 2026-09-18 — a1b2c3d
    One or two sentences a player would care about.

    **Fixes**
    - card hover preview no longer stretches

    **Changes**
    - hold an arrow key, or hover/touch-hold a seat's head, to peek their board
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import TypedDict

from fullpod_server import llm
from fullpod_server.llm import Tool
from fullpod_server.paths import repo_root

CHANGELOG_PATH = repo_root() / "CHANGELOG.md"
DEFAULT_PREAMBLE = "# Changelog\n\nWhat changed for players, one promotion at a time.\n"
MAX_INPUT_LINES = 30  # combined --fixes + --notes; refused over, never truncated
MAX_BULLETS_PER_SECTION = 8  # the model's budget, not a slice of what it returns

_HEADER_RE = re.compile(r"^##\s+(\S+)\s+—\s+(\S+)\s*$")


class Entry(TypedDict):
    date: str
    sha: str
    summary: str
    fixes: list[str]
    changes: list[str]


def read_lines(path: Path) -> list[str]:
    """Non-blank lines, in file order, whitespace-trimmed."""
    if not path.exists():
        return []
    return [line.strip() for line in path.read_text().splitlines() if line.strip()]


def render_entry(entry: Entry) -> str:
    lines = [f"## {entry['date']} — {entry['sha']}", "", entry["summary"].strip()]
    if entry["fixes"]:
        lines += ["", "**Fixes**", *[f"- {f}" for f in entry["fixes"]]]
    if entry["changes"]:
        lines += ["", "**Changes**", *[f"- {c}" for c in entry["changes"]]]
    return "\n".join(lines) + "\n"


def _parse_block(lines: list[str]) -> Entry:
    m = _HEADER_RE.match(lines[0])
    assert m, f"not a changelog entry header: {lines[0]!r}"
    summary: list[str] = []
    fixes: list[str] = []
    changes: list[str] = []
    section = "summary"
    for raw in lines[1:]:
        s = raw.strip()
        if s == "**Fixes**":
            section = "fixes"
        elif s == "**Changes**":
            section = "changes"
        elif s.startswith("- ") and section in ("fixes", "changes"):
            (fixes if section == "fixes" else changes).append(s[2:].strip())
        elif s and section == "summary":
            summary.append(s)
    return Entry(date=m.group(1), sha=m.group(2), summary=" ".join(summary), fixes=fixes, changes=changes)


def parse_text(text: str) -> tuple[str, list[Entry]]:
    """(preamble, entries) — entries newest-first, as the file has them."""
    lines = text.splitlines()
    starts = [i for i, ln in enumerate(lines) if _HEADER_RE.match(ln)]
    if not starts:
        return text.rstrip("\n") + ("\n" if text.strip() else ""), []
    preamble = "\n".join(lines[: starts[0]]).rstrip("\n")
    preamble = preamble + "\n" if preamble else ""
    bounds = [*starts, len(lines)]
    entries = [_parse_block(lines[bounds[i] : bounds[i + 1]]) for i in range(len(starts))]
    return preamble, entries


def parse(path: Path = CHANGELOG_PATH, limit: int | None = None) -> list[Entry]:
    """Entries newest-first, or [] when the file doesn't exist yet."""
    if not path.exists():
        return []
    _, entries = parse_text(path.read_text())
    return entries[:limit] if limit is not None else entries


def prepend_entry(entry: Entry, path: Path = CHANGELOG_PATH) -> None:
    preamble, entries = parse_text(path.read_text()) if path.exists() else (DEFAULT_PREAMBLE, [])
    body = "\n".join(render_entry(e) for e in [entry, *entries])
    path.write_text(preamble.rstrip("\n") + "\n\n" + body)


class ChangelogStore:
    """Parsed once and cached (`docs/derived-data.md`'s pattern) — the file
    only changes on a redeploy, never at runtime."""

    def __init__(self, path: Path = CHANGELOG_PATH):
        self.path = path
        self._cache: list[Entry] | None = None

    def list(self, limit: int = 10) -> list[Entry]:
        if self._cache is None:
            self._cache = parse(self.path)
        return self._cache[:limit]


TOOL = Tool(
    name="changelog_entry",
    description="Write one changelog entry for players from the given fixes and other changes.",
    input_schema={
        "type": "object",
        "properties": {
            "summary": {"type": "string", "description": "one or two sentences, in plain player-facing language"},
            "fixes": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": MAX_BULLETS_PER_SECTION,
                "description": "bullets drawn from the fix lines given, most important first",
            },
            "changes": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": MAX_BULLETS_PER_SECTION,
                "description": "bullets drawn from the notes given, most important first",
            },
        },
        "required": ["summary", "fixes", "changes"],
    },
)

SYSTEM_PROMPT = f"""You write one changelog entry for Full Pod, a Commander (EDH) web app, after a batch of \
changes is about to reach players. Your audience is someone who plays the app, not a developer — write for them.

You are given two lists: FIXES (bugs that got fixed — higher priority) and NOTES (other user-facing changes). \
Each line was picked by a person as worth mentioning; some may still be too technical or minor for a player \
to care about — use your judgment. Never invent an item that isn't represented in the input.

- summary: one or two sentences, the headline of this batch, in plain language.
- fixes / changes: at most {MAX_BULLETS_PER_SECTION} bullets each, one line, player-facing wording (not the raw \
commit message). When there are more input lines than that, decide what actually matters to a player and \
merge or drop the rest — don't just take the first N.
- If a list (FIXES or NOTES) is empty, return an empty array for it — don't pad it with unrelated items from \
the other list.
"""


def build_prompt(fixes: list[str], notes: list[str]) -> tuple[str, str]:
    user = "FIXES:\n" + ("\n".join(f"- {f}" for f in fixes) if fixes else "(none)")
    user += "\n\nNOTES:\n" + ("\n".join(f"- {n}" for n in notes) if notes else "(none)")
    return SYSTEM_PROMPT, user


def _git_sha(short: int = 8) -> str:
    out = subprocess.run(
        ["git", "rev-parse", f"--short={short}", "HEAD"], cwd=repo_root(), capture_output=True, text=True, check=True
    )
    return out.stdout.strip()


def draft_entry(
    fixes: list[str],
    notes: list[str],
    *,
    sha: str | None = None,
    date: str | None = None,
    provider: llm.Provider | None = None,
) -> Entry:
    total = len(fixes) + len(notes)
    assert total <= MAX_INPUT_LINES, (
        f"{total} lines (fixes + notes) is over the {MAX_INPUT_LINES}-line cap — trim the input, "
        "the model doesn't do it for you"
    )
    system, user = build_prompt(fixes, notes)
    p = provider or llm.require()
    from fullpod_server.usage import ledger

    problem = ""
    for _ in range(DRAFT_ATTEMPTS):
        completion = p.complete("changelog", system, user, tool=TOOL, max_tokens=800, timeout=60)
        ledger().record_completion("changelog", completion)
        data = completion.tool_input or {}
        problem = malformed(data)
        if not problem:
            return Entry(
                date=date or time.strftime("%Y-%m-%d", time.gmtime()),
                sha=sha or _git_sha(),
                summary=data["summary"].strip(),
                fixes=[x.strip() for x in data["fixes"]],
                changes=[x.strip() for x in data["changes"]],
            )
    raise DraftRejected(
        f"the model's entry was malformed {DRAFT_ATTEMPTS} times ({problem}); nothing was written — run draft again"
    )


# The model has sent a list field as a string — `fixes` once came back as
# '["…"]}\n<parameter name="changes">[]', its own tool call folded into the
# value — and iterating that string wrote one bullet per character
# (2026-10-06). Parsing it back would be a guess (that same answer had lost
# `changes`), so a malformed answer is asked for again, never repaired.
DRAFT_ATTEMPTS = 3


class DraftRejected(RuntimeError):
    """The model never returned a well-formed entry; nothing was prepended."""


def malformed(data: object) -> str:
    """Why a tool answer is not an entry, or "" when it is one."""
    if not isinstance(data, dict):
        return "not an object"
    if not isinstance(data.get("summary"), str) or not data["summary"].strip():
        return "summary is not a sentence"
    for key in ("fixes", "changes"):
        value = data.get(key)
        if not isinstance(value, list):
            return f"{key} is a {type(value).__name__}, not a list"
        if len(value) > MAX_BULLETS_PER_SECTION:
            return f"{key} has {len(value)} bullets"
        if any(not isinstance(x, str) or len(x.strip()) < 3 or "<parameter" in x for x in value):
            return f"{key} has a bullet that isn't a line of text"
    return ""


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="fullpod-changelog")
    sub = p.add_subparsers(dest="cmd", required=True)
    dr = sub.add_parser("draft", help="write one entry from curated fix/note lines and prepend it")
    dr.add_argument("--fixes", type=Path, help="newline-delimited file: user-reported problems fixed this batch")
    dr.add_argument("--notes", type=Path, help="newline-delimited file: other user-facing changes")
    dr.add_argument("--sha", help="defaults to the current HEAD, short")
    dr.add_argument("--changelog", type=Path, default=CHANGELOG_PATH)
    args = p.parse_args(argv)

    if args.cmd == "draft":
        fixes = read_lines(args.fixes) if args.fixes else []
        notes = read_lines(args.notes) if args.notes else []
        if not fixes and not notes:
            print("nothing to draft: pass --fixes and/or --notes", file=sys.stderr)
            return 1
        llm.require()
        try:
            entry = draft_entry(fixes, notes, sha=args.sha)
        except DraftRejected as exc:
            print(f"draft refused: {exc}", file=sys.stderr)
            return 1
        prepend_entry(entry, args.changelog)
        print(render_entry(entry))
        print(f"-- prepended to {args.changelog}; review and commit before promoting", file=sys.stderr)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
