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

import pytest

from fullpod_server import preprocess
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
        "name": "Elemental Token",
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
        "name": "Elemental Token",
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
    assert [p["set"] for p in sigs["elemental token|1/1"]] == ["AAA", "BBB"]
    assert list(sigs) == ["elemental token|1/1"]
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
