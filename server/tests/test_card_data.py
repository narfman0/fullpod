"""Tests for the card index — built from a tiny synthetic oracle JSONL."""

import json

import pytest

from fullpod_server.card_data import CardIndex

CARDS = [
    {
        "oracle_id": "o-sol-ring", "name": "Sol Ring", "layout": "normal",
        "mana_cost": "{1}", "cmc": 1, "type_line": "Artifact",
        "oracle_text": "{T}: Add {C}{C}.", "color_identity": [],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": "https://img/solring.jpg", "small": "https://img/solring_s.jpg"},
    },
    {
        "oracle_id": "o-bolt", "name": "Lightning Bolt", "layout": "normal",
        "mana_cost": "{R}", "cmc": 1, "type_line": "Instant",
        "oracle_text": "Lightning Bolt deals 3 damage to any target.",
        "color_identity": ["R"], "legalities": {"commander": "legal"},
        "image_uris": {"normal": "https://img/bolt.jpg", "small": "https://img/bolt_s.jpg"},
    },
    {
        "oracle_id": "o-derevi", "name": "Derevi, Empyrial Tactician", "layout": "normal",
        "mana_cost": "{1}{G}{W}{U}", "cmc": 4, "type_line": "Legendary Creature — Bird Wizard",
        "oracle_text": "Flying.", "color_identity": ["G", "U", "W"],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": "https://img/derevi.jpg", "small": "https://img/derevi_s.jpg"},
    },
    {  # tokens must be skipped
        "oracle_id": "o-token", "name": "Goblin", "layout": "token",
        "type_line": "Token Creature — Goblin", "legalities": {"commander": "not_legal"},
    },
]


@pytest.fixture
def index(tmp_path):
    oracle = tmp_path / "oracle.jsonl"
    oracle.write_text("\n".join(json.dumps(c) for c in CARDS) + "\n")
    idx = CardIndex(db_path=tmp_path / "cards.sqlite3", oracle_jsonl=oracle)
    idx.build()
    return idx


def test_build_skips_tokens(index):
    assert index.count() == 3
    assert index.get("Goblin") is None


def test_get_is_case_insensitive(index):
    card = index.get("sol ring")
    assert card["name"] == "Sol Ring"
    assert card["image"] == "https://img/solring.jpg"
    assert card["color_identity"] == []


def test_search_prefix_and_relevance(index):
    names = [c["name"] for c in index.search("light")]
    assert "Lightning Bolt" in names
    names = [c["name"] for c in index.search("derevi")]
    assert names and names[0] == "Derevi, Empyrial Tactician"


def test_search_matches_oracle_text(index):
    names = [c["name"] for c in index.search("damage")]
    assert "Lightning Bolt" in names


def test_search_empty_returns_nothing(index):
    assert index.search("   ") == []


def test_rebuild_only_when_stale(index, tmp_path):
    # A second build without touching the source is a no-op (no exception, same count).
    index.build()
    assert index.count() == 3


def test_color_identity_and_legality_preserved(index):
    derevi = index.get("Derevi, Empyrial Tactician")
    assert set(derevi["color_identity"]) == {"G", "U", "W"}
    assert derevi["commander_legal"] == "legal"
