"""Changelog: parse/render round-trip, the input cap, and `draft` against a
fake provider. No network."""

import pytest
from helpers import FakeProvider

from fullpod_server.changelog import (
    MAX_INPUT_LINES,
    ChangelogStore,
    DraftRejected,
    Entry,
    build_prompt,
    draft_entry,
    parse,
    parse_text,
    prepend_entry,
    read_lines,
    render_entry,
)

ENTRY = Entry(
    date="2026-09-18",
    sha="a1b2c3d",
    summary="Two sentences a player would care about.",
    fixes=["card hover preview no longer stretches"],
    changes=["hold an arrow key to peek a seat's board"],
)


def test_render_then_parse_round_trips():
    text = "# Changelog\n\nintro\n\n" + render_entry(ENTRY)
    preamble, entries = parse_text(text)
    assert preamble == "# Changelog\n\nintro\n"
    assert entries == [ENTRY]


def test_render_omits_empty_sections():
    entry = Entry(date="2026-09-18", sha="abc", summary="Just a sentence.", fixes=[], changes=[])
    rendered = render_entry(entry)
    assert "**Fixes**" not in rendered and "**Changes**" not in rendered
    _, [back] = parse_text("# Changelog\n\n" + rendered)
    assert back == entry


def test_prepend_entry_puts_newest_first(tmp_path):
    path = tmp_path / "CHANGELOG.md"
    older = Entry(date="2026-09-17", sha="0000001", summary="Older.", fixes=[], changes=["a"])
    newer = Entry(date="2026-09-18", sha="0000002", summary="Newer.", fixes=[], changes=["b"])
    prepend_entry(older, path)
    prepend_entry(newer, path)
    assert [e["sha"] for e in parse(path)] == ["0000002", "0000001"]
    assert path.read_text().startswith("# Changelog")


def test_parse_missing_file_is_empty(tmp_path):
    assert parse(tmp_path / "nope.md") == []


def test_read_lines_strips_blanks(tmp_path):
    f = tmp_path / "notes.txt"
    f.write_text("one\n\n  two  \n\n")
    assert read_lines(f) == ["one", "two"]
    assert read_lines(tmp_path / "missing.txt") == []


def test_build_prompt_marks_empty_lists():
    _, user = build_prompt([], ["a note"])
    assert "FIXES:\n(none)" in user
    assert "NOTES:\n- a note" in user


def test_draft_entry_uses_the_model_and_records_usage(tmp_path):
    fake = FakeProvider([{"summary": "Fixed a thing, added another.", "fixes": ["x fixed"], "changes": ["y added"]}])
    entry = draft_entry(["x fixed"], ["y added"], sha="deadbee", date="2026-09-18", provider=fake)
    assert entry == Entry(
        date="2026-09-18",
        sha="deadbee",
        summary="Fixed a thing, added another.",
        fixes=["x fixed"],
        changes=["y added"],
    )
    assert fake.calls[0]["tier"] == "changelog"
    assert "x fixed" in fake.calls[0]["user"]


def test_a_malformed_answer_is_asked_for_again_never_written_a_letter_a_bullet():
    """2026-10-06: `fixes` came back as a string holding the model's own tool
    call, and every character became a bullet."""
    garbled = {
        "summary": "A quick fix.",
        "fixes": '["Foretold cards show their text"]}\n<parameter name="changes">[]',
        "changes": [],
    }
    good = {"summary": "A quick fix.", "fixes": ["Foretold cards show their text"], "changes": []}
    fake = FakeProvider([garbled, good])
    entry = draft_entry(["foretold text"], [], sha="s", date="2026-10-06", provider=fake)
    assert entry["fixes"] == ["Foretold cards show their text"] and len(fake.calls) == 2


def test_draft_entry_gives_up_after_three_malformed_answers():
    bad = {"summary": "s", "fixes": "x", "changes": []}
    fake = FakeProvider([bad, bad, bad])
    with pytest.raises(DraftRejected, match="malformed 3 times"):
        draft_entry(["x"], [], sha="s", provider=fake)
    assert len(fake.calls) == 3


def test_draft_entry_never_trims_the_model_gets_everything():
    lines = [f"item {i}" for i in range(20)]
    fake = FakeProvider([{"summary": "s", "fixes": [], "changes": []}])
    draft_entry(lines, [], sha="s", provider=fake)
    user = fake.calls[0]["user"]
    assert all(f"- {line}" in user for line in lines)


def test_draft_entry_refuses_over_the_cap():
    fixes = [f"f{i}" for i in range(MAX_INPUT_LINES)]
    notes = ["one more"]
    with pytest.raises(AssertionError, match="30-line cap|over the"):
        draft_entry(fixes, notes, sha="s", provider=FakeProvider([{"summary": "s", "fixes": [], "changes": []}]))


def test_changelog_store_caches_until_reconstructed(tmp_path):
    path = tmp_path / "CHANGELOG.md"
    prepend_entry(ENTRY, path)
    store = ChangelogStore(path)
    assert store.list() == [ENTRY]
    prepend_entry(Entry(date="2026-09-19", sha="zzz", summary="s", fixes=[], changes=[]), path)
    assert store.list() == [ENTRY]  # cached: doesn't see the file change
    assert ChangelogStore(path).list() == [
        Entry(date="2026-09-19", sha="zzz", summary="s", fixes=[], changes=[]),
        ENTRY,
    ]


def test_changelog_store_list_respects_limit(tmp_path):
    path = tmp_path / "CHANGELOG.md"
    for i in range(3):
        prepend_entry(Entry(date=f"2026-09-1{i}", sha=str(i), summary="s", fixes=[], changes=[]), path)
    assert len(ChangelogStore(path).list(limit=2)) == 2
