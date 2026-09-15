"""Precon listing/lookup for the lobby."""

import json

from fullpod_server.precons import PreconStore


def _write(d, stem, name, cards, strategy="s"):
    (d / f"{stem}.json").write_text(json.dumps({"name": name, "strategy": strategy, "cards": cards}))


def test_list_and_get(tmp_path):
    _write(tmp_path, "evasive", "Evasive Maneuvers", ["1 [C13:67] Wonder", "36 [C13:1] Island", "SB: 1 [C13:186] Derevi, Empyrial Tactician"])
    _write(tmp_path, "army-rg", "Animated Army (RG)", ["1 [X:1] Goblin Guide", "59 [X:2] Mountain"])
    lookup = {"Derevi, Empyrial Tactician": {"color_identity": ["G", "W", "U"]}}.get
    store = PreconStore(tmp_path)
    rows = {r["precon_id"]: r for r in store.list(lookup)}
    assert rows["evasive"]["commander"] == "Derevi, Empyrial Tactician"
    assert rows["evasive"]["colors"] == "WUG" and rows["evasive"]["card_count"] == 38
    assert rows["army-rg"]["commander"] is None and rows["army-rg"]["colors"] == "RG" and rows["army-rg"]["card_count"] == 60
    rec = store.get("evasive")
    assert rec["name"] == "Evasive Maneuvers" and rec["cards"][0] == "1 [C13:67] Wonder" and rec["precon_id"] == "evasive"
    assert store.get("../../etc/passwd") is None and store.get("nope") is None


def test_missing_dir_lists_nothing(tmp_path):
    assert PreconStore(tmp_path / "none").list() == []
