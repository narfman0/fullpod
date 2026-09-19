"""Bracket estimate + AI deck generation (fake LLM, tiny card index, no network)."""

import json
import random

import pytest

from fullpod_server.brackets import RULES_VERSION, allowed_in_bracket, estimate_bracket, is_stale, is_tutor
from fullpod_server.card_data import CardIndex
from fullpod_server.deck_gen import (
    AI_COLLECTION,
    LAND_TARGET,
    NONLAND_TARGET,
    AIDeckStore,
    as_engine_deck,
    assemble,
    candidate_pool,
    generate_ai_deck,
    parse_draft,
    pick_commander,
)
from fullpod_server.gameplan import SECTIONS


def _card(name, type_line, ci, rank, *, cost="{1}", text="", gc=False, legal="legal"):
    return {
        "oracle_id": f"o-{name}",
        "name": name,
        "layout": "normal",
        "cmc": 1,
        "type_line": type_line,
        "oracle_text": text,
        "mana_cost": cost,
        "color_identity": ci,
        "edhrec_rank": rank,
        "game_changer": gc,
        "legalities": {"commander": legal},
        "image_uris": {"normal": "img"},
        "set": "tst",
        "collector_number": str(rank),
    }


def _cards():
    cards = [
        _card("Meren of Clan Nel Toth", "Legendary Creature — Human Shaman", ["B", "G"], 50, cost="{2}{B}{G}"),
        _card("Krenko, Mob Boss", "Legendary Creature — Goblin Warrior", ["R"], 60, cost="{2}{R}{R}"),
        _card("Sol Ring", "Artifact", [], 1, text="{T}: Add {C}{C}."),
        _card(
            "Demonic Tutor",
            "Sorcery",
            ["B"],
            5,
            cost="{1}{B}",
            text="Search your library for a card, put it into your hand, then shuffle.",
            gc=True,
        ),
        _card("Rhystic Study", "Enchantment", ["U"], 6, cost="{2}{U}", gc=True),
        _card("Armageddon", "Sorcery", ["W"], 400, cost="{3}{W}", text="Destroy all lands."),
        _card(
            "Time Warp",
            "Sorcery",
            ["U"],
            300,
            cost="{3}{U}{U}",
            text="Target player takes an extra turn after this one.",
        ),
        _card(
            "Command Tower",
            "Land",
            [],
            2,
            cost="",
            text="{T}: Add one mana of any color in your commander's color identity.",
        ),
        _card("Swamp", "Basic Land — Swamp", ["B"], 9999, cost=""),
        _card("Forest", "Basic Land — Forest", ["G"], 9999, cost=""),
        _card(
            "Rampant Growth",
            "Sorcery",
            ["G"],
            30,
            cost="{1}{G}",
            text="Search your library for a basic land card, put it onto the battlefield tapped, then shuffle.",
        ),
        _card("Illegal Card", "Sorcery", ["B"], 3, legal="not_legal"),
    ]
    # Bulk filler in B/G so a 63-card nonland pool exists.
    for i in range(90):
        col = ["B", "G", "B", "G"][i % 4]
        cards.append(
            _card(
                f"Filler {i}",
                "Creature — Beast",
                [col],
                100 + i,
                cost=f"{{{col}}}{{{col}}}" if i % 3 else f"{{2}}{{{col}}}",
            )
        )
    for i in range(6):
        cards.append(_card(f"Utility Land {i}", "Land", [], 200 + i, cost=""))
    return cards


@pytest.fixture
def index(tmp_path):
    oracle = tmp_path / "oracle.jsonl"
    oracle.write_text("\n".join(json.dumps(c) for c in _cards()) + "\n")
    idx = CardIndex(db_path=tmp_path / "cards.sqlite3", bulk=oracle)
    idx.build()
    return idx


# ---- brackets ----


def test_index_exposes_game_changer_and_rank(index):
    assert index.get("Demonic Tutor")["game_changer"] is True
    assert index.get("Sol Ring")["game_changer"] is False
    assert index.get("Sol Ring")["edhrec_rank"] == 1
    assert [c["name"] for c in index.game_changers()] == ["Demonic Tutor", "Rhystic Study"]
    assert index.legendary_creatures_by_rank(10)[0]["name"] == "Meren of Clan Nel Toth"
    assert "Illegal Card" not in {c["name"] for c in index.commander_legal_by_rank(1000)}


def test_tutor_detection_ignores_basic_land_search(index):
    assert is_tutor(index.get("Demonic Tutor"))
    assert not is_tutor(index.get("Rampant Growth"))
    assert not is_tutor(None)


def test_estimate_bracket_rules(index):
    base = [(1, "Sol Ring"), (1, "Filler 1"), (1, "Meren of Clan Nel Toth")]
    assert estimate_bracket(base, index.get)["bracket"] == 1
    assert estimate_bracket(base + [(1, "Demonic Tutor")], index.get)["bracket"] == 3
    e = estimate_bracket(base + [(1, "Demonic Tutor"), (1, "Rhystic Study")], index.get)
    assert e["bracket"] == 3 and e["game_changers"] == ["Demonic Tutor", "Rhystic Study"]
    assert estimate_bracket(base + [(1, "Armageddon")], index.get)["bracket"] == 4
    assert estimate_bracket(base + [(1, "Time Warp")], index.get)["bracket"] == 3
    assert estimate_bracket(base + [(1, "Time Warp"), (1, "Time Warp")], index.get)["bracket"] == 4


def test_an_estimate_carries_the_rules_that_made_it(index):
    base = [(1, "Sol Ring"), (1, "Meren of Clan Nel Toth")]
    assert estimate_bracket(base, index.get)["version"] == RULES_VERSION
    assert not is_stale(estimate_bracket(base, index.get))
    assert is_stale({"bracket": 1, "version": RULES_VERSION - 1}) and is_stale(None) and is_stale({})


def _stored(tmp_path, estimate):
    """A registry record with this stored estimate, and the store it lives in."""
    from fullpod_server.storage import SqliteStore

    store = AIDeckStore(SqliteStore(tmp_path / "db.sqlite3"))
    record = {
        "deck_id": "gen1",
        "name": "Old News",
        "commander": "Meren of Clan Nel Toth",
        "bracket": 1,
        "created": 0.0,
        "cards": [{"name": "Meren of Clan Nel Toth", "count": 1}, {"name": "Demonic Tutor", "count": 1}],
    }
    store.save({**record, "estimate": estimate} if estimate is not None else record)
    return store


def test_a_stale_bracket_estimate_recomputes_on_load(index, tmp_path):
    """The estimate is stored with the deck and shown ever after, so a rules
    change has to reach the decks already in the registry: reading one whose
    estimate predates `RULES_VERSION` re-estimates it and writes it back."""
    old = {"version": RULES_VERSION - 1, "bracket": 1, "label": "Exhibition", "reasons": ["old rules"]}
    store = _stored(tmp_path, old)
    fresh = store.get("gen1", index.get)
    # Demonic Tutor is a game changer: bracket 3 under today's rules.
    assert (fresh["estimate"]["bracket"], fresh["estimate"]["version"]) == (3, RULES_VERSION)
    assert store.store.get(AI_COLLECTION, "gen1")["estimate"]["bracket"] == 3
    assert store.list(index.get)[0]["estimate"]["bracket"] == 3
    # A record from before estimates existed gets one the same way.
    assert AIDeckStore(store.store).get("gen1", index.get)["estimate"]["bracket"] == 3
    none_yet = _stored(tmp_path / "b", None)
    assert none_yet.get("gen1", index.get)["estimate"]["bracket"] == 3


def test_a_current_estimate_is_left_alone(index, tmp_path):
    """No lookup, no card data, or an estimate already this version: the
    stored reading stands — a box with an empty index must not overwrite
    every estimate with "nothing found"."""
    current = {"version": RULES_VERSION, "bracket": 1, "label": "Exhibition", "reasons": ["as stored"]}
    store = _stored(tmp_path, current)
    assert store.get("gen1", index.get)["estimate"] == current
    assert store.list(index.get)[0]["estimate"] == current
    stale = _stored(tmp_path / "b", {"version": RULES_VERSION - 1, "bracket": 1, "reasons": []})
    assert stale.get("gen1")["estimate"]["bracket"] == 1  # no lookup at all
    assert stale.get("gen1", lambda name: None)["estimate"]["bracket"] == 1  # no card data on this box
    assert stale.store.get(AI_COLLECTION, "gen1")["estimate"]["version"] == RULES_VERSION - 1


def test_allowed_in_bracket(index):
    gc = index.get("Demonic Tutor")
    assert not allowed_in_bracket(gc, 2) and allowed_in_bracket(gc, 3)
    mld = index.get("Armageddon")
    assert not allowed_in_bracket(mld, 3) and allowed_in_bracket(mld, 4)
    et = index.get("Time Warp")
    assert not allowed_in_bracket(et, 2) and allowed_in_bracket(et, 3)


# ---- generation ----


def test_candidate_pool_respects_identity_and_bracket(index):
    nonland, lands = candidate_pool(index, {"B", "G"}, 2)
    names = {c["name"] for c in nonland}
    assert "Sol Ring" in names and "Filler 0" in names
    assert "Rhystic Study" not in names  # blue
    assert "Demonic Tutor" not in names  # game changer, bracket 2
    assert "Illegal Card" not in names
    assert "Swamp" not in {c["name"] for c in lands} and "Command Tower" in {c["name"] for c in lands}
    nonland3, _ = candidate_pool(index, {"B", "G"}, 3)
    assert "Demonic Tutor" in {c["name"] for c in nonland3}


def test_pick_commander_explicit_and_random(index):
    rng = random.Random(1)
    assert pick_commander(index, rng, "Krenko, Mob Boss")["name"] == "Krenko, Mob Boss"
    assert pick_commander(index, rng)["type_line"].startswith("Legendary")
    with pytest.raises(AssertionError):
        pick_commander(index, rng, "Nope")


def test_parse_draft_tolerates_fences():
    text = 'Here you go:\n```json\n{"name": "X", "nonland": ["A"], "lands": []}\n```'
    assert parse_draft(text)["nonland"] == ["A"]
    with pytest.raises(AssertionError):
        parse_draft("no json here")


def test_assemble_drops_hallucinations_fills_and_builds_mana_base(index):
    cmd = index.get("Meren of Clan Nel Toth")
    nonland, lands = candidate_pool(index, {"B", "G"}, 3)
    draft = {
        "name": "D",
        "nonland": ["Sol Ring", "Made Up Card", "Sol Ring", "Filler 3"],
        "lands": ["Utility Land 0", "Nonexistent Land"],
    }
    entries, info = assemble(cmd, draft, nonland, lands, 3, random.Random(0))
    assert "Made Up Card" in info["dropped"] and "Sol Ring" in info["dropped"]  # the duplicate
    total = sum(c for c, _ in entries)
    assert total == 100
    names = [n for _, n in entries]
    assert names.count("Meren of Clan Nel Toth") == 1
    assert "Utility Land 0" in names and "Command Tower" in names
    basics = {n: c for c, n in entries if n in ("Swamp", "Forest")}
    assert sum(basics.values()) == LAND_TARGET - len(info["utility_lands"])
    assert set(basics) == {"Swamp", "Forest"}
    nonland_count = sum(
        c for c, n in entries if n not in basics and n not in info["utility_lands"] and n != cmd["name"]
    )
    assert nonland_count == NONLAND_TARGET
    # bracket 3 tops up to its game-changer target (pool has one in B/G)
    assert info["game_changers"] == ["Demonic Tutor"]


def test_command_tower_skipped_in_mono_colour(index):
    cmd = index.get("Krenko, Mob Boss")
    nonland, lands = candidate_pool(index, {"R"}, 2)
    entries, info = assemble(
        cmd, {"name": "D", "nonland": ["Sol Ring"], "lands": ["Command Tower"]}, nonland, lands, 2, random.Random(0)
    )
    assert "Command Tower" in info["dropped"] and "Command Tower" not in [n for _, n in entries]
    assert sum(c for c, n in entries if n == "Mountain") == LAND_TARGET


def test_assemble_trims_game_changers_over_budget(index):
    cmd = index.get("Meren of Clan Nel Toth")
    nonland, lands = candidate_pool(index, {"B", "G"}, 2)
    draft = {"name": "D", "nonland": ["Demonic Tutor", "Filler 1"], "lands": []}
    entries, info = assemble(cmd, draft, nonland, lands, 2, random.Random(0))
    assert "Demonic Tutor" in info["dropped"] or "Demonic Tutor" not in [n for _, n in entries]
    assert info["game_changers"] == []


GOOD_PLAN = "\n".join(f"## {s}\ntext" for s in SECTIONS)


def test_generate_ai_deck_persists_record_with_plan(index, tmp_path):
    def fake_draft(system, user):
        assert "Meren of Clan Nel Toth" in user and "bracket 2" in system
        return json.dumps(
            {
                "name": "Graveyard Grinders",
                "archetype": "aristocrats",
                "nonland": ["Sol Ring", "Filler 2"],
                "lands": ["Utility Land 1"],
            }
        )

    def fake_plan(system, user):
        return GOOD_PLAN

    from fullpod_server.storage import SqliteStore

    db = SqliteStore(tmp_path / "db.sqlite3")
    store = AIDeckStore(db)
    rec = generate_ai_deck(
        index,
        2,
        commander="Meren of Clan Nel Toth",
        rng=random.Random(0),
        generate=fake_draft,
        plan_generate=fake_plan,
        store=store,
        engine_cards=False,
        plan_store=db,
    )
    assert rec["name"] == "Graveyard Grinders" and rec["bracket"] == 2 and rec["colors"] == "BG"
    assert sum(c["count"] for c in rec["cards"]) == 100
    assert rec["estimate"]["bracket"] <= 2 and rec["gameplan_hash"]
    assert "SB: 1 [TST:50] Meren of Clan Nel Toth" in rec["dck"]
    # persisted + listable + usable by the engine driver
    assert store.get(rec["deck_id"])["name"] == "Graveyard Grinders"
    assert store.list()[0]["deck_id"] == rec["deck_id"]
    assert store.random_for_bracket(2, random.Random(0))["deck_id"] == rec["deck_id"]
    assert store.random_for_bracket(4, random.Random(0)) is None
    eng = as_engine_deck(rec)
    assert eng["name"] == "Graveyard Grinders" and eng["ai_deck_id"] == rec["deck_id"]
    assert all(not ln.startswith("NAME:") for ln in eng["cards"]) and len(eng["cards"]) == len(rec["cards"])


def test_pool_and_commander_filtered_by_engine_support(index):
    impl = frozenset(
        {"Meren of Clan Nel Toth", "Sol Ring", "Command Tower", "Swamp", "Forest"} | {f"Filler {i}" for i in range(80)}
    )
    nonland, lands = candidate_pool(index, {"B", "G"}, 3, implemented=impl)
    names = {c["name"] for c in nonland}
    assert "Filler 85" not in names and "Demonic Tutor" not in names and "Sol Ring" in names
    assert {c["name"] for c in lands} == {"Command Tower"}
    assert pick_commander(index, random.Random(0), implemented=impl)["name"] == "Meren of Clan Nel Toth"
    with pytest.raises(AssertionError):
        pick_commander(index, random.Random(0), "Krenko, Mob Boss", implemented=impl)
    # None = no engine sources known (tests/demo): no filtering
    assert "Filler 85" in {c["name"] for c in candidate_pool(index, {"B", "G"}, 3, implemented=None)[0]}


def test_game_changer_lands_count_against_the_budget(index, tmp_path):
    # Make a game-changer land visible to the pool.
    import json as _json

    cards = _cards() + [
        _card(
            "Ancient Tomb", "Land", [], 4, cost="", text="{T}: Add {C}{C}. Ancient Tomb deals 2 damage to you.", gc=True
        )
    ]
    oracle = tmp_path / "o2.jsonl"
    oracle.write_text("\n".join(_json.dumps(c) for c in cards) + "\n")
    idx = CardIndex(db_path=tmp_path / "c2.sqlite3", bulk=oracle)
    idx.build()
    cmd = idx.get("Meren of Clan Nel Toth")
    nonland, lands = candidate_pool(idx, {"B", "G"}, 3)
    assert "Ancient Tomb" in {c["name"] for c in lands}
    # Bracket 3 allows 3: Demonic Tutor (topped up) + Ancient Tomb fit.
    entries, info = assemble(
        cmd, {"name": "D", "nonland": ["Sol Ring"], "lands": ["Ancient Tomb"]}, nonland, lands, 3, random.Random(0)
    )
    assert set(info["game_changers"]) == {"Demonic Tutor", "Ancient Tomb"}
    assert estimate_bracket(entries, idx.get)["bracket"] == 3
    # With the budget already spent, a GC land is dropped rather than pushing the deck up a bracket.
    from fullpod_server import brackets

    orig = brackets.BRACKET_RULES[3]["max_game_changers"]
    brackets.BRACKET_RULES[3]["max_game_changers"] = 1
    try:
        entries, info = assemble(
            cmd,
            {"name": "D", "nonland": ["Demonic Tutor"], "lands": ["Ancient Tomb"]},
            nonland,
            lands,
            3,
            random.Random(0),
        )
    finally:
        brackets.BRACKET_RULES[3]["max_game_changers"] = orig
    assert "Ancient Tomb" in info["dropped"] and info["game_changers"] == ["Demonic Tutor"]


def test_tutor_cap_enforced_for_low_brackets(index, tmp_path):
    import json as _json

    cards = (
        _cards()
        + [
            _card(
                f"Tutor {i}",
                "Sorcery",
                ["B"],
                20 + i,
                cost="{B}",
                text="Search your library for a card, put it into your hand, then shuffle.",
            )
            for i in range(5)
        ]
        + [_card("Mana Vault", "Artifact", [], 3, cost="{1}", text="{T}: Add {C}{C}{C}.")]
    )
    oracle = tmp_path / "o3.jsonl"
    oracle.write_text("\n".join(_json.dumps(c) for c in cards) + "\n")
    idx = CardIndex(db_path=tmp_path / "c3.sqlite3", bulk=oracle)
    idx.build()
    cmd = idx.get("Meren of Clan Nel Toth")
    nonland, lands = candidate_pool(idx, {"B", "G"}, 2)
    assert "Mana Vault" not in {c["name"] for c in nonland}  # fast mana kept out below bracket 4
    assert "Mana Vault" in {c["name"] for c in candidate_pool(idx, {"B", "G"}, 4)[0]}
    draft = {"name": "D", "nonland": [f"Tutor {i}" for i in range(5)] + ["Sol Ring"], "lands": []}
    entries, info = assemble(cmd, draft, nonland, lands, 2, random.Random(0))
    assert len(info["tutors"]) == 3 and sum(c for c, _ in entries) == 100
    _, info1 = assemble(cmd, draft, *candidate_pool(idx, {"B", "G"}, 1), 1, random.Random(0))
    assert len(info1["tutors"]) == 1
    # the fill pass never sneaks tutors back in past the cap
    assert all(len(info["tutors"]) <= 3 for _ in [0])


def test_staple_cap_prefers_synergy_at_low_brackets(index):
    from fullpod_server.deck_gen import MAX_STAPLES, is_staple

    nonland, lands = candidate_pool(index, {"B", "G"}, 3, None)
    staples = [c["name"] for c in nonland if is_staple(c)]
    # Draft nothing but staples: assembly trims to the cap and fills with non-staples when it can.
    draft = {"name": "Staple Pile", "archetype": "x", "nonland": staples[:40], "lands": []}
    entries, info = assemble(index.get("Meren of Clan Nel Toth"), draft, nonland, lands, 3, random.Random(0))
    names = {n for _, n in entries}
    kept_staples = [n for n in names if n in set(staples)]
    non_staples_available = [c for c in nonland if not is_staple(c)]
    if len(non_staples_available) >= 63 - MAX_STAPLES[3]:
        assert len(kept_staples) <= MAX_STAPLES[3]
    assert sum(c for c, _ in entries) == 100


def test_hidden_mutate_cards_are_not_implemented(tmp_path, monkeypatch):
    """XMage lists mutate cards in the set files but drops them before building
    its card DB (ExpansionSet.HIDE_MUTATE_CARDS): they must not count as playable."""
    from fullpod_server import xmage_cards as xc

    root = tmp_path / "mage"
    (root / "Mage.Sets/src/mage/sets").mkdir(parents=True)
    (root / "Mage/src/main/java/mage/cards").mkdir(parents=True)
    (root / "Mage.Sets/src/mage/sets/Iko.java").write_text(
        'cards.add(new SetCardInfo("Cubwarden", 7, Rarity.RARE, mage.cards.c.Cubwarden.class));\n'
        'cards.add(new SetCardInfo("Sol Ring", 1, Rarity.RARE, mage.cards.s.SolRing.class));\n'
        'cards.add(new SetCardInfo("Kongming, \\"Sleeping Dragon\\"", 16, Rarity.RARE, mage.cards.k.Kongming.class));\n'
    )
    (root / "Mage/src/main/java/mage/cards/ExpansionSet.java").write_text(
        "public static final boolean HIDE_MUTATE_CARDS = true;\n"
        'public static final Set<String> MUTATE_CARD_NAMES = new HashSet<>(Arrays.asList(\n"Cubwarden",\n"Gemrazer"\n));\n'
    )
    monkeypatch.setenv("FULLPOD_MAGE_ROOT", str(root))
    cache = tmp_path / "cards.txt"
    got = xc.implemented_cards(cache)
    assert got == frozenset({"Sol Ring", 'Kongming, "Sleeping Dragon"'})
    assert cache.read_text().startswith("# fullpod xmage-cards v4")
    # a stale v1 cache (no header) is rebuilt even when newer than the sources
    cache.write_text("Cubwarden\nSol Ring\n")
    assert xc.implemented_cards(cache) == frozenset({"Sol Ring", 'Kongming, "Sleeping Dragon"'})
