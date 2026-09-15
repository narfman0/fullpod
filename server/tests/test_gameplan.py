"""Gameplan generation: parsing, hashing, caching, prompt composition. No network."""

from fullpod_server.gameplan import (
    GAMEPLAN_VERSION,
    SECTIONS,
    build_prompt,
    compose_system_prompt,
    deck_hash,
    entries_from_dck,
    get_or_generate,
    validate_plan,
)
from fullpod_server.storage import SqliteStore

CARDS = {
    "Sol Ring": {"mana_cost": "{1}", "type_line": "Artifact", "oracle_text": "{T}: Add {C}{C}."},
    "Demonic Tutor": {
        "mana_cost": "{1}{B}",
        "type_line": "Sorcery",
        "oracle_text": "Search your library for a card, put it into your hand, then shuffle.",
    },
}
lookup = CARDS.get

GOOD_PLAN = "\n".join(f"## {s}\ntext" for s in SECTIONS)


def test_entries_from_dck_lines():
    lines = [
        "NAME: X",
        "1 [C13:67] Wonder",
        "2 [M20:1] Plains",
        "SB: 1 [C13:100] Derevi, Empyrial Tactician",
        "",
        "# c",
    ]
    assert entries_from_dck(lines) == [(1, "Wonder"), (2, "Plains"), (1, "Derevi, Empyrial Tactician")]
    assert entries_from_dck(["1 Sol Ring"]) == [(1, "Sol Ring")]


def test_deck_hash_is_order_independent_and_version_scoped():
    a = deck_hash([(1, "Sol Ring"), (1, "Demonic Tutor")])
    b = deck_hash([(1, "demonic tutor"), (1, "Sol Ring")])
    assert a == b
    assert a != deck_hash([(2, "Sol Ring"), (1, "Demonic Tutor")])
    assert len(a) == 16 and GAMEPLAN_VERSION >= 1


def test_prompt_includes_oracle_text_and_all_sections():
    system, user = build_prompt("Test Deck", [(1, "Sol Ring"), (1, "Demonic Tutor"), (1, "Unknown Card")], lookup)
    for s in SECTIONS:
        assert f"## {s}" in system
    assert "Demonic Tutor {1}{B} — Sorcery: Search your library" in user
    assert "- 1x Unknown Card" in user  # unknown cards still listed
    assert "# Deck: Test Deck" in user


def test_validate_plan_reports_missing_sections():
    assert validate_plan(GOOD_PLAN) == []
    assert validate_plan("## Deck identity\nonly") == SECTIONS[1:]


def test_get_or_generate_caches_by_hash(tmp_path):
    calls = []

    def fake_generate(system, user, api_key):
        calls.append(user)
        return GOOD_PLAN

    entries = [(1, "Sol Ring"), (1, "Demonic Tutor")]
    first = get_or_generate(
        "D", entries, lookup, "key", store=SqliteStore(tmp_path / "db.sqlite3"), generate=fake_generate
    )
    assert first["cached"] is False and first["plan"] == GOOD_PLAN
    second = get_or_generate(
        "D", list(reversed(entries)), lookup, "key", store=SqliteStore(tmp_path / "db.sqlite3"), generate=fake_generate
    )
    assert second["cached"] is True and second["hash"] == first["hash"]
    assert len(calls) == 1
    stored = SqliteStore(tmp_path / "db.sqlite3").get("gameplans", first["hash"])
    assert stored["version"] == GAMEPLAN_VERSION and stored["deck_name"] == "D"


def test_get_or_generate_retries_once_when_sections_missing(tmp_path):
    answers = iter(["## Deck identity\nhalf", GOOD_PLAN])
    prompts = []

    def fake_generate(system, user, api_key):
        prompts.append(user)
        return next(answers)

    result = get_or_generate(
        "D", [(1, "Sol Ring")], lookup, "key", store=SqliteStore(tmp_path / "db.sqlite3"), generate=fake_generate
    )
    assert result["plan"] == GOOD_PLAN
    assert len(prompts) == 2 and "omitted these headings" in prompts[1]


def test_compose_system_prompt_appends_plan_to_default():
    out = compose_system_prompt("DEFAULT RULES\n", "Meren", GOOD_PLAN)
    assert out.startswith("DEFAULT RULES\n\n# Your deck: Meren")
    assert out.rstrip().endswith("## Don'ts\ntext")
