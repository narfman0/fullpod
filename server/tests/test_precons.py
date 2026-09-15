"""Precon listing/lookup for the lobby."""

import json

from fullpod_server.precons import PreconStore


def _write(d, stem, name, cards, strategy="s"):
    (d / f"{stem}.json").write_text(json.dumps({"name": name, "strategy": strategy, "cards": cards}))


def test_list_and_get(tmp_path):
    _write(
        tmp_path,
        "evasive",
        "Evasive Maneuvers",
        ["1 [C13:67] Wonder", "36 [C13:1] Island", "SB: 1 [C13:186] Derevi, Empyrial Tactician"],
    )
    _write(tmp_path, "army-rg", "Animated Army (RG)", ["1 [X:1] Goblin Guide", "59 [X:2] Mountain"])
    lookup = {"Derevi, Empyrial Tactician": {"color_identity": ["G", "W", "U"]}}.get
    store = PreconStore(tmp_path)
    rows = {r["precon_id"]: r for r in store.list(lookup)}
    assert rows["evasive"]["commander"] == "Derevi, Empyrial Tactician"
    assert rows["evasive"]["colors"] == "WUG" and rows["evasive"]["card_count"] == 38
    assert (
        rows["army-rg"]["commander"] is None
        and rows["army-rg"]["colors"] == "RG"
        and rows["army-rg"]["card_count"] == 60
    )
    rec = store.get("evasive")
    assert (
        rec["name"] == "Evasive Maneuvers" and rec["cards"][0] == "1 [C13:67] Wonder" and rec["precon_id"] == "evasive"
    )
    assert store.get("../../etc/passwd") is None and store.get("nope") is None


def test_missing_dir_lists_nothing(tmp_path):
    assert PreconStore(tmp_path / "none").list() == []


def test_known_and_inferred_commanders_end_up_in_the_sideboard(tmp_path):
    from fullpod_server.precons import infer_commander, with_commander_in_sideboard

    lookup = {
        "Sliver Gravemother": {"type_line": "Legendary Creature — Sliver", "color_identity": ["W", "U", "B", "R", "G"]},
        "Sliver Hivelord": {"type_line": "Legendary Creature — Sliver", "color_identity": ["W", "U", "B", "R", "G"]},
        "Plains": {"type_line": "Basic Land — Plains", "color_identity": ["W"]},
        "Kozilek, the Great Distortion": {"type_line": "Legendary Creature — Eldrazi", "color_identity": []},
    }.get
    # curated name wins
    _write(
        tmp_path,
        "sliver-swarm-wubrg",
        "Sliver Swarm (WUBRG)",
        ["1 [CMM:937] Sliver Hivelord", "1 [CMM:707] Sliver Gravemother", "30 [X:1] Plains"],
    )
    # unknown list: inference = lowest collector number in a commander-product set (CMM:2 here)
    _write(
        tmp_path,
        "mystery",
        "Mystery Deck",
        ["1 [CMM:937] Sliver Hivelord", "1 [CMM:2] Kozilek, the Great Distortion", "1 [XYZ:1] Plains"],
    )
    store = PreconStore(tmp_path)
    rows = {r["precon_id"]: r for r in store.list(lookup)}
    assert (
        rows["sliver-swarm-wubrg"]["commander"] == "Sliver Gravemother"
        and rows["sliver-swarm-wubrg"]["commander_inferred"] is True
    )
    assert rows["mystery"]["commander"] == "Kozilek, the Great Distortion"
    rec = store.get("sliver-swarm-wubrg", lookup)
    assert rec["commander"] == "Sliver Gravemother"
    assert "SB: 1 [CMM:707] Sliver Gravemother" in rec["cards"] and sum(c.startswith("SB:") for c in rec["cards"]) == 1
    assert "1 [CMM:937] Sliver Hivelord" in rec["cards"]  # the rest untouched
    # a list that already has an SB: line is left alone
    assert with_commander_in_sideboard(["SB: 1 [A:1] X", "1 [A:2] Y"], "Y") == ["SB: 1 [A:1] X", "1 [A:2] Y"]
    assert infer_commander(["1 [A:1] Plains"], lookup) is None
