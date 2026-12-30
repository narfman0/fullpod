r"""Tests for the derived-data build (`preprocess.py`).

The regression that motivates this file: the image used to re-derive the
engine-card list with a shell grep, and it drifted from `xmage_cards.py`. Java
escapes quotes inside string literals, so `SetCardInfo("Henzie \"Toolbox\"
Torre", …)` came out of the grep as `Henzie \` — six real cards went missing
from the deployed card list, and a deployed box refused decks containing them.
"""

import json
import re
import subprocess
from datetime import date

import pytest

from fullpod_server import preprocess
from fullpod_server.card_data import CardIndex
from fullpod_server.xmage_cards import implemented_cards

# One set file, with the three shapes that broke the shell derivation: a plain
# name, escaped quotes inside a name, and a name that starts with a quote.
SET_JAVA = """package mage.sets;

public class TestSet extends ExpansionSet {
    private TestSet() {
        cards.add(new SetCardInfo("Sol Ring", 1, Rarity.UNCOMMON, mage.cards.s.SolRing.class));
        cards.add(new SetCardInfo("Henzie \\"Toolbox\\" Torre", 2, Rarity.MYTHIC, mage.cards.h.Henzie.class));
        cards.add(new SetCardInfo("\\"Ach! Hans, Run!\\"", 3, Rarity.RARE, mage.cards.a.AchHansRun.class));
    }
}
"""

# What Dockerfile:41 used to run, verbatim.
SHELL_DERIVATION = r"""grep -rhoP 'SetCardInfo\("\K[^"]+' "$1" | sort -u"""


def _mage_root(tmp_path):
    sets = tmp_path / "Mage.Sets" / "src" / "mage" / "sets"
    sets.mkdir(parents=True)
    (sets / "TestSet.java").write_text(SET_JAVA)
    return tmp_path


def test_escaped_quotes_survive_the_derivation(tmp_path, monkeypatch):
    monkeypatch.setenv("FULLPOD_MAGE_ROOT", str(_mage_root(tmp_path)))
    names = implemented_cards(cache=tmp_path / "xmage-cards.txt", force=True)
    assert names == frozenset({"Sol Ring", 'Henzie "Toolbox" Torre', '"Ach! Hans, Run!"'})


def test_shelved_and_unfinished_cards_are_not_implemented():
    """A commented-out `SetCardInfo` line and a name on the set's `unfinished`
    list never reach the card DB; the engine answers "can't find card" for
    both (10 precons found out, 2026-09-17)."""
    from fullpod_server.xmage_cards import set_cards

    java = r"""
    private static final List<String> unfinished = Arrays.asList("Stensian Sanguinist", "Kongming, \"Sleeping Dragon\"");
    private Foo() {
        cards.add(new SetCardInfo("Abrade", 234, Rarity.UNCOMMON, mage.cards.a.Abrade.class));
        //cards.add(new SetCardInfo("Psychic Paper", 181, Rarity.UNCOMMON, mage.cards.p.PsychicPaper.class));
        /* cards.add(new SetCardInfo("Susan Foreman", 110, Rarity.RARE, mage.cards.s.SusanForeman.class)); */
        cards.add(new SetCardInfo("Stensian Sanguinist", 29, Rarity.RARE, mage.cards.s.StensianSanguinist.class));
        cards.add(new SetCardInfo("Kongming, \"Sleeping Dragon\"", 30, Rarity.RARE, mage.cards.k.Kongming.class));
        cards.removeIf(setCardInfo -> unfinished.contains(setCardInfo.getName()));
    }
    """
    assert set_cards(java) == {"Abrade"}
    # an `unfinished` list the file declares but never applies changes nothing
    assert "Stensian Sanguinist" in set_cards(java.replace("cards.removeIf", "// cards.removeIf"))


def test_the_shell_derivation_the_image_used_would_not(tmp_path, monkeypatch):
    """Pin the bug itself: if someone reintroduces the grep, this says why not."""
    root = _mage_root(tmp_path)
    out = subprocess.run(
        ["sh", "-c", SHELL_DERIVATION, "sh", str(root / "Mage.Sets" / "src" / "mage" / "sets")],
        capture_output=True,
        text=True,
    )
    shell_names = set(out.stdout.splitlines())
    monkeypatch.setenv("FULLPOD_MAGE_ROOT", str(root))
    real_names = implemented_cards(cache=tmp_path / "xmage-cards.txt", force=True)
    assert 'Henzie "Toolbox" Torre' in real_names and 'Henzie "Toolbox" Torre' not in shell_names
    assert real_names - shell_names  # the grep loses names; the Python does not


def test_engine_cards_writes_the_artifact_and_its_provenance(tmp_path, monkeypatch):
    monkeypatch.setenv("FULLPOD_MAGE_ROOT", str(_mage_root(tmp_path)))
    out = tmp_path / "seed" / "xmage-cards.txt"
    assert preprocess.engine_cards(out, force=True) == 0
    assert 'Henzie "Toolbox" Torre' in out.read_text().splitlines()
    meta = json.loads((tmp_path / "seed" / "xmage-cards.meta.json").read_text())
    assert meta["rows"] == 3 and meta["source"] == str(tmp_path)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", meta["built_at"])


def test_engine_cards_without_sources_is_an_error_not_an_empty_list(tmp_path, monkeypatch):
    """Silently seeding an empty list would refuse every deck in the image."""
    monkeypatch.setenv("FULLPOD_MAGE_ROOT", str(tmp_path / "nothing"))
    assert preprocess.engine_cards(tmp_path / "xmage-cards.txt", force=True) == 1


# ---- flavor names ----

PRINTINGS = [
    {
        "name": "Dauthi Voidwalker",
        "flavor_name": "Widow-Making Infiltrator",
        "set": "mar",
        "collector_number": "63",
        "released_at": "2026-06-26",
    },
    # An older printing of the same flavor name: the newest one must win.
    {
        "name": "Dauthi Voidwalker",
        "flavor_name": "Widow-Making Infiltrator",
        "set": "old",
        "collector_number": "1",
        "released_at": "2020-01-01",
    },
    # A card with no flavor name, and one whose flavor name IS a real card's
    # name — indexing that would shadow the real card.
    {"name": "Sol Ring", "set": "ltr", "collector_number": "1", "released_at": "2023-06-23"},
    {
        "name": "Lightning Bolt",
        "flavor_name": "Sol Ring",
        "set": "sld",
        "collector_number": "2",
        "released_at": "2024-01-01",
    },
]


def _bulk(tmp_path, cards, *, updated_at=None):
    """A default_cards JSONL fixture, with the manifest `preprocess.bulk`
    writes beside a real download when `updated_at` is given."""
    path = tmp_path / "default-cards.jsonl"
    path.write_text("\n".join(json.dumps(c) for c in cards) + "\n")
    if updated_at:
        preprocess._stamp(path, source="stub", source_modified=updated_at, rows=len(cards), generator="test")
    return path


def test_build_flavor_aliases_prefers_the_newest_printing_and_never_shadows():
    aliases = preprocess.build_flavor_aliases(PRINTINGS)["aliases"]
    assert aliases["Widow-Making Infiltrator"] == {"name": "Dauthi Voidwalker", "set": "MAR", "number": "63"}
    assert "Sol Ring" not in aliases


def test_flavor_names_from_the_bulk_writes_the_artifact_and_its_snapshot(tmp_path):
    bulk = _bulk(tmp_path, PRINTINGS, updated_at="2026-09-18T09:05:32Z")
    out = tmp_path / "seed" / "flavor-names.json"
    assert preprocess.flavor_names(out, bulk=bulk, force=True) == 0
    assert json.loads(out.read_text())["aliases"]["Widow-Making Infiltrator"]["name"] == "Dauthi Voidwalker"
    meta = json.loads((tmp_path / "seed" / "flavor-names.meta.json").read_text())
    assert meta["rows"] == 1 and meta["source"] == str(bulk)
    assert meta["source_modified"] == "2026-09-18T09:05:32Z"  # the Scryfall snapshot, not the file's mtime


def test_flavor_names_does_not_rebuild_an_existing_file(tmp_path):
    out = tmp_path / "flavor-names.json"
    out.write_text('{"version": 1, "aliases": {}}')
    assert preprocess.flavor_names(out, bulk=tmp_path / "missing.jsonl") == 0


# ---- token art ----

# Raw Scryfall printings as the bulk carries them; `token_prints_from_bulk`
# keeps the token layouts and compacts them.
TOKEN_PRINTS = [
    {
        "name": "Elemental",
        "layout": "token",
        "power": "1",
        "toughness": "1",
        "set": "bbb",
        "set_name": "New Set",
        "collector_number": "1",
        "released_at": "2020-01-01",
        "image_uris": {"normal": "new-n", "small": "new-s"},
    },
    {
        "name": "Elemental",
        "layout": "token",
        "power": "1",
        "toughness": "1",
        "set": "aaa",
        "set_name": "Old Set",
        "collector_number": "1",
        "released_at": "2015-01-01",
        "image_uris": {"normal": "old-n", "small": "old-s"},
    },
    {  # a real card that makes tokens: not a token print
        "name": "Young Pyromancer",
        "layout": "normal",
        "oracle_text": "Whenever you cast an instant or sorcery spell, create a 1/1 red Elemental creature token.",
        "set": "m14",
        "collector_number": "163",
        "released_at": "2013-07-19",
    },
]


def test_token_art_from_the_bulk_writes_the_artifact_oldest_first(tmp_path):
    bulk = _bulk(tmp_path, TOKEN_PRINTS, updated_at="2026-09-18T09:05:32Z")
    out = tmp_path / "token-art.json"
    assert preprocess.token_art(out, bulk=bulk, force=True) == 0
    sigs = json.loads(out.read_text())["signatures"]
    assert [p["set"] for p in sigs["elemental|1/1"]] == ["AAA", "BBB"]
    assert list(sigs) == ["elemental|1/1"]
    meta = json.loads((tmp_path / "token-art.meta.json").read_text())
    assert meta["rows"] == 2 and meta["source_modified"] == "2026-09-18T09:05:32Z"


def test_token_art_does_not_rebuild_an_existing_file(tmp_path):
    out = tmp_path / "token-art.json"
    out.write_text('{"version": 1, "signatures": {}}')
    assert preprocess.token_art(out, bulk=tmp_path / "missing.jsonl") == 0


# ---- the bulk itself ----


def test_bulk_downloads_the_listed_dataset_and_records_the_snapshot(tmp_path):
    entry = {
        "type": "default_cards",
        "updated_at": "2026-09-18T09:05:32.127+00:00",
        "jsonl_download_uri": "https://data/x.jsonl",
    }
    fetched = []

    def fetch(url, dest):
        fetched.append(url)
        dest.write_text("\n".join(json.dumps({"n": i}) for i in range(60000)) + "\n")

    out = tmp_path / "default-cards.jsonl"
    assert preprocess.bulk(out, force=True, listing=lambda: entry, fetch=fetch) == 0
    assert fetched == ["https://data/x.jsonl"]
    meta = json.loads((tmp_path / "default-cards.meta.json").read_text())
    assert meta["rows"] == 60000 and meta["source"] == "https://data/x.jsonl"
    assert meta["source_modified"] == "2026-09-18T09:05:32.127+00:00"
    assert preprocess._snapshot(out) == "2026-09-18T09:05:32.127+00:00"
    # present: no second download without --force
    assert preprocess.bulk(out, listing=lambda: 1 / 0, fetch=lambda u, d: 1 / 0) == 0


def test_bulk_refuses_a_truncated_download(tmp_path):
    entry = {"jsonl_download_uri": "u", "updated_at": "t"}
    out = tmp_path / "default-cards.jsonl"
    with pytest.raises(AssertionError, match="truncated"):
        preprocess.bulk(out, force=True, listing=lambda: entry, fetch=lambda u, d: d.write_text('{"n": 1}\n'))


def test_provenance_reads_each_manifest_or_none(tmp_path):
    from fullpod_server.preprocess import _stamp, provenance

    stamped = tmp_path / "cards.sqlite3"
    stamped.write_bytes(b"")
    oracle = tmp_path / "oracle.jsonl"
    oracle.write_text("{}\n")
    _stamp(stamped, source=str(oracle), source_path=oracle, rows=31000, generator="card_index")
    out = provenance({"cards": stamped, "engine_cards": tmp_path / "xmage-cards.txt"})
    assert (
        out["cards"]["rows"] == 31000 and out["cards"]["source"].endswith("oracle.jsonl") and out["cards"]["built_at"]
    )
    assert out["cards"]["source_modified"]  # the bulk's own age, not the build's
    assert out["engine_cards"] is None  # no manifest: built by hand, or before manifests existed


# ---- coverage: the engine list and the card index describe the same world ----

# Three sets, the way XMage declares them: a real one, its own unofficial set
# (the fan-made Star Wars set is one), and an Arena-only set. Sol Ring is in
# both the real set and the Arena one — a name a real set implements has to
# resolve like any other.
COVERAGE_SETS = {
    "RealSet.java": """package mage.sets;
    public final class RealSet extends ExpansionSet {
        private RealSet() {
            super("Real Set", "RLS", ExpansionSet.buildDate(2026, 1, 1), SetType.EXPANSION);
            cards.add(new SetCardInfo("Sol Ring", 1, Rarity.UNCOMMON, mage.cards.s.SolRing.class));
            cards.add(new SetCardInfo("Lorien Revealed", 2, Rarity.COMMON, mage.cards.l.LorienRevealed.class));
        }
    }
    """,
    "UnofficialSet.java": """package mage.sets;
    public final class UnofficialSet extends ExpansionSet {
        private UnofficialSet() {
            super("Star Wars", "SWS", ExpansionSet.buildDate(2016, 12, 12), SetType.CUSTOM_SET);
            cards.add(new SetCardInfo("Boba Fett", 1, Rarity.RARE, mage.cards.b.BobaFett.class));
        }
    }
    """,
    "ArenaSet.java": """package mage.sets;
    public final class ArenaSet extends ExpansionSet {
        private ArenaSet() {
            super("Alchemy: Innistrad", "YMID", ExpansionSet.buildDate(2021, 12, 9), SetType.MAGIC_ARENA);
            cards.add(new SetCardInfo("Tin Street Cadet", 1, Rarity.RARE, mage.cards.t.TinStreetCadet.class));
            cards.add(new SetCardInfo("Sol Ring", 2, Rarity.UNCOMMON, mage.cards.s.SolRing.class));
        }
    }
    """,
}

# What the card index carries: Scryfall has neither the unofficial set's cards
# nor (in a form the index keeps) the Arena-only ones.
COVERAGE_CARDS = [
    {
        "oracle_id": "o-sol-ring",
        "name": "Sol Ring",
        "layout": "normal",
        "type_line": "Artifact",
        "color_identity": [],
        "legalities": {"commander": "legal"},
    },
    {
        "oracle_id": "o-lorien",
        "name": "Lórien Revealed",
        "layout": "normal",
        "type_line": "Sorcery",
        "color_identity": ["U"],
        "legalities": {"commander": "legal"},
    },
]


def _coverage_tree(tmp_path, *, listed, sets=COVERAGE_SETS, cards=COVERAGE_CARDS):
    """An engine checkout, a card index and an engine card list artifact."""
    sets_dir = tmp_path / "Mage.Sets" / "src" / "mage" / "sets"
    sets_dir.mkdir(parents=True)
    for name, java in sets.items():
        (sets_dir / name).write_text(java)
    bulk = tmp_path / "bulk.jsonl"
    bulk.write_text("\n".join(json.dumps(c) for c in cards) + "\n")
    db = tmp_path / "cards.sqlite3"
    CardIndex(db_path=db, bulk=bulk, flavor_names=tmp_path / "nope.json").build()
    listing = tmp_path / "xmage-cards.txt"
    listing.write_text("# fullpod xmage-cards\n" + "\n".join(listed) + "\n")
    return listing, db


def test_off_scryfall_cards_are_xmages_own_and_arena_only_sets(tmp_path, monkeypatch):
    from fullpod_server.xmage_cards import off_scryfall_cards

    _coverage_tree(tmp_path, listed=[])
    monkeypatch.setenv("FULLPOD_MAGE_ROOT", str(tmp_path))
    assert off_scryfall_cards() == frozenset({"Boba Fett", "Tin Street Cadet"})  # Sol Ring is in a real set too


def test_a_set_scryfall_carries_as_arena_only_is_excused_by_its_code(tmp_path, monkeypatch):
    """XMage types Mystery Booster Commander Edition as a paper set; Scryfall's
    MBC is Arena-only, so a card printed only there and in Alchemy (Case of the
    Lost Witness, xmage_1.4.62V1) resolves nowhere and is not a gap."""
    from fullpod_server.xmage_cards import off_scryfall_cards

    sets = dict(COVERAGE_SETS)
    sets["MysteryBoosterCommanderEdition.java"] = """package mage.sets;
    public final class MysteryBoosterCommanderEdition extends ExpansionSet {
        private MysteryBoosterCommanderEdition() {
            super("Mystery Booster Commander Edition", "MBC", ExpansionSet.buildDate(2027, 10, 1), SetType.SUPPLEMENTAL);
            cards.add(new SetCardInfo("Case of the Lost Witness", 62, Rarity.UNCOMMON, mage.cards.c.CaseOfTheLostWitness.class));
            cards.add(new SetCardInfo("Sol Ring", 63, Rarity.UNCOMMON, mage.cards.s.SolRing.class));
        }
    }
    """
    _coverage_tree(tmp_path, listed=[], sets=sets)
    monkeypatch.setenv("FULLPOD_MAGE_ROOT", str(tmp_path))
    off = off_scryfall_cards()
    assert "Case of the Lost Witness" in off and "Sol Ring" not in off


def test_a_settype_in_a_comment_is_not_the_sets_type(tmp_path, monkeypatch):
    """Unfinity says `SetType.SUPPLEMENTAL` in the constructor and mentions
    `SetType.SUPPLEMENTAL` again in a comment; a set could as easily mention
    CUSTOM_SET and have its cards wrongly excused."""
    from fullpod_server.xmage_cards import off_scryfall_cards

    sets = dict(COVERAGE_SETS)
    sets["RealSet.java"] = sets["RealSet.java"].replace(
        "private RealSet() {", "// not a SetType.CUSTOM_SET, whatever this comment says\n        private RealSet() {"
    )
    _coverage_tree(tmp_path, listed=[], sets=sets)
    monkeypatch.setenv("FULLPOD_MAGE_ROOT", str(tmp_path))
    assert "Sol Ring" not in off_scryfall_cards()


def test_coverage_passes_when_every_name_resolves_or_is_xmages_own(tmp_path, monkeypatch, capsys):
    listing, db = _coverage_tree(tmp_path, listed=["Sol Ring", "Lorien Revealed", "Boba Fett", "Tin Street Cadet"])
    monkeypatch.setenv("FULLPOD_MAGE_ROOT", str(tmp_path))
    assert preprocess.coverage(listing, db=db, flavor=tmp_path / "nope.json", strict=True) == 0
    assert "2/4" in capsys.readouterr().out
    # the counts ride on the engine list's manifest, so /api/status can say so
    meta = json.loads((tmp_path / "xmage-cards.meta.json").read_text())
    assert meta["coverage"]["implemented"] == 4 and meta["coverage"]["resolved"] == 2
    assert meta["coverage"]["off_scryfall"] == 2
    assert preprocess.provenance({"engine_cards": listing})["engine_cards"]["coverage"]["resolved"] == 2


def test_coverage_fails_and_names_a_card_the_card_index_has_never_heard_of(tmp_path, monkeypatch, capsys):
    """The failure this check exists for: an engine that implements a set the
    card data snapshot predates. Every name in it resolves nowhere, and import,
    validate and the board would each find out in front of a player."""
    sets = dict(COVERAGE_SETS)
    sets["NewSet.java"] = """package mage.sets;
    public final class NewSet extends ExpansionSet {
        private NewSet() {
            super("Next Set", "NXT", ExpansionSet.buildDate(2026, 11, 1), SetType.EXPANSION);
            cards.add(new SetCardInfo("Unreleased Wonder", 1, Rarity.MYTHIC, mage.cards.u.UnreleasedWonder.class));
        }
    }
    """
    listing, db = _coverage_tree(tmp_path, listed=["Sol Ring", "Unreleased Wonder", "Boba Fett"], sets=sets)
    monkeypatch.setenv("FULLPOD_MAGE_ROOT", str(tmp_path))
    assert preprocess.coverage(listing, db=db, flavor=tmp_path / "nope.json", strict=True) == 1
    err = capsys.readouterr().err
    assert "Unreleased Wonder" in err and "Boba Fett" not in err


# A set XMage lists from previews, months before it is out: its one new card is
# on no Scryfall snapshot yet, and its reprint is (xmage_1.4.64V1: Turbulent
# Fields and Crucible of Worlds in a Commander set due five weeks later).
PREVIEW_SET = """package mage.sets;
    public final class PreviewSet extends ExpansionSet {
        private PreviewSet() {
            super("Sunken Realm Commander", "NAC", ExpansionSet.buildDate(2027, 2, 5), SetType.SUPPLEMENTAL);
            cards.add(new SetCardInfo("Turbulent Fields", 56, Rarity.RARE, mage.cards.t.TurbulentFields.class));
            cards.add(new SetCardInfo("Sol Ring", 345, Rarity.UNCOMMON, mage.cards.s.SolRing.class));
        }
    }
    """


def test_unreleased_cards_are_the_ones_only_a_set_not_yet_out_implements(tmp_path, monkeypatch):
    from fullpod_server.xmage_cards import off_scryfall_cards, unreleased_cards

    sets = {**COVERAGE_SETS, "PreviewSet.java": PREVIEW_SET}
    # An Arena set lists the new card too: no real, released set has it, so it still waits.
    sets["ArenaSet.java"] = sets["ArenaSet.java"].replace(
        'cards.add(new SetCardInfo("Sol Ring", 2,',
        'cards.add(new SetCardInfo("Turbulent Fields", 3, Rarity.RARE, mage.cards.t.TurbulentFields.class));\n'
        '            cards.add(new SetCardInfo("Sol Ring", 2,',
    )
    _coverage_tree(tmp_path, listed=[], sets=sets)
    monkeypatch.setenv("FULLPOD_MAGE_ROOT", str(tmp_path))
    # Sol Ring is in a released set too, so it is never excused.
    assert unreleased_cards(date(2026, 12, 30)) == {"Turbulent Fields": "NAC, 2027-02-05"}
    assert unreleased_cards(date(2027, 2, 4)) == {"Turbulent Fields": "NAC, 2027-02-05"}
    # From the day the set is out, nothing of it is excused.
    assert unreleased_cards(date(2027, 2, 5)) == {}
    # What is off Scryfall for good is unchanged by a set that is merely early.
    assert off_scryfall_cards() == frozenset({"Boba Fett", "Tin Street Cadet"})
    monkeypatch.setenv("FULLPOD_MAGE_ROOT", str(tmp_path / "nothing"))
    assert unreleased_cards(date(2026, 12, 30)) is None


def test_a_set_whose_date_cannot_be_read_is_out(tmp_path, monkeypatch):
    """No date, no excuse: a constructor this cannot parse must not turn the
    set's cards into ones nobody checks."""
    from fullpod_server.xmage_cards import unreleased_cards

    sets = {**COVERAGE_SETS, "PreviewSet.java": PREVIEW_SET.replace("ExpansionSet.buildDate(2027, 2, 5)", "SOME_DATE")}
    _coverage_tree(tmp_path, listed=[], sets=sets)
    monkeypatch.setenv("FULLPOD_MAGE_ROOT", str(tmp_path))
    assert unreleased_cards(date(2026, 12, 30)) == {}


def test_coverage_waits_for_a_card_only_a_set_not_yet_out_implements(tmp_path, monkeypatch, capsys):
    """The 1.4.64 refresh (2026-12-30) could not land for one card: upstream
    listed Turbulent Fields from a preview of a set due 2027-02-05, and
    Scryfall did not carry it yet. A card nobody can own is not the gap this
    check is for, so it is named and waited for (owner decision, 2026-12-30)."""
    sets = {**COVERAGE_SETS, "PreviewSet.java": PREVIEW_SET}
    listing, db = _coverage_tree(tmp_path, listed=["Sol Ring", "Turbulent Fields", "Boba Fett"], sets=sets)
    monkeypatch.setenv("FULLPOD_MAGE_ROOT", str(tmp_path))
    assert (
        preprocess.coverage(listing, db=db, flavor=tmp_path / "nope.json", strict=True, today=date(2026, 12, 30)) == 0
    )
    out = capsys.readouterr().out
    assert "1 in sets not yet released, 0 missing" in out
    assert "Turbulent Fields (NAC, 2027-02-05)" in out  # named, so it is seen every build until it resolves
    cov = json.loads((tmp_path / "xmage-cards.meta.json").read_text())["coverage"]
    assert (cov["resolved"], cov["off_scryfall"], cov["unreleased"]) == (1, 1, 1)


def test_coverage_fails_for_that_card_once_its_set_is_out(tmp_path, monkeypatch, capsys):
    """The clock is the day of the check, not the snapshot's date: a stale
    snapshot must not excuse a set that has since come out, which is the gap
    the check exists for."""
    sets = {**COVERAGE_SETS, "PreviewSet.java": PREVIEW_SET}
    listing, db = _coverage_tree(tmp_path, listed=["Sol Ring", "Turbulent Fields", "Boba Fett"], sets=sets)
    monkeypatch.setenv("FULLPOD_MAGE_ROOT", str(tmp_path))
    assert preprocess.coverage(listing, db=db, flavor=tmp_path / "nope.json", strict=True, today=date(2027, 2, 5)) == 1
    assert "Turbulent Fields" in capsys.readouterr().err


def test_coverage_never_waits_for_a_card_a_released_set_implements(tmp_path, monkeypatch, capsys):
    """A reprint in an early set is still a card people own today."""
    sets = {**COVERAGE_SETS, "PreviewSet.java": PREVIEW_SET.replace("Sol Ring", "Mana Vault")}
    sets["RealSet.java"] = sets["RealSet.java"].replace(
        'cards.add(new SetCardInfo("Sol Ring", 1,',
        'cards.add(new SetCardInfo("Mana Vault", 3, Rarity.RARE, mage.cards.m.ManaVault.class));\n'
        '            cards.add(new SetCardInfo("Sol Ring", 1,',
    )
    listing, db = _coverage_tree(tmp_path, listed=["Sol Ring", "Mana Vault", "Turbulent Fields"], sets=sets)
    monkeypatch.setenv("FULLPOD_MAGE_ROOT", str(tmp_path))
    assert (
        preprocess.coverage(listing, db=db, flavor=tmp_path / "nope.json", strict=True, today=date(2026, 12, 30)) == 1
    )
    err = capsys.readouterr().err
    assert "Mana Vault" in err and "Turbulent Fields" not in err


def test_coverage_without_engine_sources_cannot_classify_and_strict_says_so(tmp_path, monkeypatch):
    """`make data` on a box with no engine still counts; the image build passes
    --strict, because a run that cannot tell an unofficial set from a real gap
    would quietly stop being a gate."""
    listing, db = _coverage_tree(tmp_path, listed=["Sol Ring", "Boba Fett"])
    monkeypatch.setenv("FULLPOD_MAGE_ROOT", str(tmp_path / "nothing"))
    assert preprocess.coverage(listing, db=db, flavor=tmp_path / "nope.json", strict=True) == 1
    # without --strict the unclassifiable names are reported as missing, not excused
    assert preprocess.coverage(listing, db=db, flavor=tmp_path / "nope.json") == 1
    assert json.loads((tmp_path / "xmage-cards.meta.json").read_text())["coverage"]["resolved"] == 1


def test_coverage_needs_both_artifacts(tmp_path):
    listing, db = _coverage_tree(tmp_path, listed=["Sol Ring"])
    assert preprocess.coverage(listing, db=tmp_path / "missing.sqlite3") == 1
