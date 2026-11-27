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


# The card whose cut text cost a plan its engine (#98), as Scryfall has it:
# the −3 starts at character 232 of 533, so the 260-character cut left
# "−3: Exile another target …" and the model wrote the deck's whole line off.
JACE = {
    "mana_cost": "{1}{W}{U}{B}{R}",
    "type_line": "Legendary Planeswalker — Jace",
    "loyalty": "4",
    "oracle_text": (
        "At the beginning of combat on each opponent's turn, they may pay {2}. If they don't, creatures "
        "they control can't attack Jaces you control this turn.\n+1: Draw two cards, then put a card from "
        "your hand on the bottom of your library.\n−3: Exile another target planeswalker or creature you "
        "control. Reveal cards from the top of your library until you reveal a creature or planeswalker "
        "card. Put that card onto the battlefield and the rest on the bottom of your library in a random "
        "order.\nJace, Multiverse Architect can be your commander."
    ),
}


def test_the_prompt_carries_every_card_s_whole_text():
    """#98: the text was cut at 260 characters, and what the cut hid the plan
    got wrong. The pilot acts on every claim, so the model reads all of it."""
    assert len(JACE["oracle_text"]) == 533 and JACE["oracle_text"].index("−3") == 232
    _, user = build_prompt("Reforged", [(1, "Jace, Multiverse Architect")], {"Jace, Multiverse Architect": JACE}.get)
    assert "Put that card onto the battlefield" in user and "can be your commander." in user
    assert "…" not in user


def test_the_prompt_gives_a_creature_s_size_and_a_planeswalker_s_loyalty():
    cards = {
        "Jace, Multiverse Architect": JACE,
        "Grizzly Bears": {
            "mana_cost": "{1}{G}",
            "type_line": "Creature — Bear",
            "oracle_text": "",
            "power": "2",
            "toughness": "2",
            "loyalty": "",
        },
        "Tarmogoyf": {
            "mana_cost": "{1}{G}",
            "type_line": "Creature — Lhurgoyf",
            "oracle_text": "Tarmogoyf's power is equal to the number of card types among cards in all graveyards.",
            "power": "*",
            "toughness": "1+*",
            "loyalty": "",
        },
    }
    _, user = build_prompt("D", [(1, n) for n in cards] + [(1, "Sol Ring")], {**CARDS, **cards}.get)
    assert "- 1x Grizzly Bears {1}{G} — Creature — Bear (2/2)\n" in user
    assert "- 1x Tarmogoyf {1}{G} — Creature — Lhurgoyf (*/1+*): Tarmogoyf's power" in user
    assert "— Legendary Planeswalker — Jace (loyalty 4): At the beginning" in user
    assert "- 1x Sol Ring {1} — Artifact: {T}" in user  # nothing to say: nothing added


def test_the_prompt_shows_every_face_of_a_card_that_has_more_than_one():
    """An adventure's spell, a split card's other half, a back face: `get`
    answers with one face's text, and the half it leaves out is as hidden from
    the model as the text past character 260 was."""
    giant = {
        "name": "Bonecrusher Giant",
        "mana_cost": "{2}{R}",
        "type_line": "Creature — Giant",
        "oracle_text": "Whenever this creature becomes the target of a spell, it deals 2 damage to that spell's controller.",
        "faces": [
            {
                "name": "Bonecrusher Giant",
                "mana_cost": "{2}{R}",
                "type_line": "Creature — Giant",
                "oracle_text": "Whenever this creature becomes the target of a spell, it deals 2 damage to that spell's controller.",
                "power": "4",
                "toughness": "3",
                "loyalty": "",
            },
            {
                "name": "Stomp",
                "mana_cost": "{1}{R}",
                "type_line": "Instant — Adventure",
                "oracle_text": "Damage can't be prevented this turn. Stomp deals 2 damage to any target.",
                "power": "",
                "toughness": "",
                "loyalty": "",
            },
        ],
    }
    _, user = build_prompt("D", [(1, "Bonecrusher Giant")], {"Bonecrusher Giant": giant}.get)
    assert (
        "- 1x Bonecrusher Giant — 2 faces: "
        "Bonecrusher Giant {2}{R} — Creature — Giant (4/3): Whenever this creature becomes the target of a spell, "
        "it deals 2 damage to that spell's controller. "
        "// Stomp {1}{R} — Instant — Adventure: Damage can't be prevented this turn. Stomp deals 2 damage to any target."
    ) in user


def test_the_prompt_names_the_commander_above_the_list_and_marks_its_line():
    """#98: the commander was one more line of a hundred, and a draft timed
    another legendary creature of the list as if it were the commander."""
    entries = [(1, "Sol Ring"), (1, "Demonic Tutor"), (1, "Unknown Card")]
    system, user = build_prompt("D", entries, lookup, commanders=["Unknown Card"])
    assert "\nCommander: Unknown Card\n" in user and user.index("Commander:") < user.index("Decklist")
    assert "- 1x Unknown Card [COMMANDER]" in user and user.count("[COMMANDER]") == 1
    assert "[COMMANDER]" in system  # the model is told what the mark means
    _, pair = build_prompt("D", entries, lookup, commanders=["sol ring", "Demonic Tutor"])
    assert "\nCommanders: Sol Ring and Demonic Tutor\n" in pair  # the list's spelling, either case
    assert "- 1x Sol Ring {1} — Artifact [COMMANDER]: {T}" in pair and pair.count("[COMMANDER]") == 2
    _, none = build_prompt("D", entries, lookup)
    assert "Commander" not in none


def test_the_same_hundred_cards_under_another_commander_are_another_plan(tmp_path):
    """The plan is written for the commander it is told of, so the cache key
    carries it: swapping the commander with a legend of the ninety-nine
    leaves the list's cards the same and must not serve the old plan."""
    entries = [(1, "Sol Ring"), (1, "Demonic Tutor")]
    assert deck_hash(entries, ["Sol Ring"]) != deck_hash(entries, ["Demonic Tutor"]) != deck_hash(entries)
    assert deck_hash(entries, ["sol ring", "Demonic Tutor"]) == deck_hash(entries, ["Demonic Tutor", "Sol Ring"])
    store = SqliteStore(tmp_path / "db.sqlite3")
    prompts = []

    def fake_generate(system, user):
        prompts.append(user)
        return GOOD_PLAN

    a = get_or_generate("D", entries, lookup, store=store, generate=fake_generate, commanders=["Sol Ring"])
    b = get_or_generate("D", entries, lookup, store=store, generate=fake_generate, commanders=["Demonic Tutor"])
    again = get_or_generate("D", entries, lookup, store=store, generate=fake_generate, commanders=["Sol Ring"])
    assert a["hash"] != b["hash"] and not b["cached"] and again["cached"] and len(prompts) == 2
    assert "Commander: Sol Ring" in prompts[0] and "Commander: Demonic Tutor" in prompts[1]
    assert a["commanders"] == ["Sol Ring"]


def test_validate_plan_reports_missing_sections():
    assert validate_plan(GOOD_PLAN) == []
    assert validate_plan("## Deck identity\nonly") == SECTIONS[1:]


def test_get_or_generate_caches_by_hash(tmp_path):
    calls = []

    def fake_generate(system, user):
        calls.append(user)
        return GOOD_PLAN

    entries = [(1, "Sol Ring"), (1, "Demonic Tutor")]
    first = get_or_generate("D", entries, lookup, store=SqliteStore(tmp_path / "db.sqlite3"), generate=fake_generate)
    assert first["cached"] is False and first["plan"] == GOOD_PLAN
    second = get_or_generate(
        "D", list(reversed(entries)), lookup, store=SqliteStore(tmp_path / "db.sqlite3"), generate=fake_generate
    )
    assert second["cached"] is True and second["hash"] == first["hash"]
    assert len(calls) == 1
    stored = SqliteStore(tmp_path / "db.sqlite3").get("gameplans", first["hash"])
    assert stored["version"] == GAMEPLAN_VERSION and stored["deck_name"] == "D"


def test_get_or_generate_retries_once_when_sections_missing(tmp_path):
    answers = iter(["## Deck identity\nhalf", GOOD_PLAN])
    prompts = []

    def fake_generate(system, user):
        prompts.append(user)
        return next(answers)

    result = get_or_generate(
        "D", [(1, "Sol Ring")], lookup, store=SqliteStore(tmp_path / "db.sqlite3"), generate=fake_generate
    )
    assert result["plan"] == GOOD_PLAN
    assert len(prompts) == 2 and "omitted these headings" in prompts[1]


def test_compose_system_prompt_appends_plan_to_default():
    out = compose_system_prompt("DEFAULT RULES\n", "Meren", GOOD_PLAN)
    assert out.startswith("DEFAULT RULES\n\n# Your deck: Meren")
    assert out.rstrip().endswith("## Don'ts\ntext")
