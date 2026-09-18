"""Tests for token art (`docs/decks.md "Token art"`): the signature, the build
from the bulk, and the in-memory index that resolves it."""

import json

from fullpod_server.token_art import TokenArtIndex, build_token_art, signature, token_prints_from_bulk


def _print(name, power="", toughness="", set_="tst", num="1", released="2020-01-01", img="i"):
    """A print already shaped like `_compact`'s output (uppercase set) — the
    input `build_token_art` and `TokenArtIndex` consume; `_compact` itself is
    exercised via `fetch_token_prints` below."""
    return {
        "name": name,
        "power": power,
        "toughness": toughness,
        "set": set_.upper(),
        "set_name": set_.upper(),
        "collector_number": num,
        "released_at": released,
        "image": f"{img}-n" if img else "",
        "image_small": f"{img}-s" if img else "",
    }


def test_signature_uses_power_toughness_only_for_creature_tokens():
    assert signature("Elemental Token", "1", "1") == "elemental|1/1"
    assert signature("Elemental Token", "3", "3") == "elemental|3/3"
    assert signature("Clue") == "clue"
    # diacritics fold like card names do (fold_name), and casing doesn't matter
    assert signature("ÉLEMENTAL Token", "1", "1") == signature("elemental token", "1", "1")


def test_signature_drops_xmages_token_suffix_to_meet_scryfalls_name():
    # XMage's "Beast Token" and Scryfall's "Beast" are the same token; the
    # index is built from Scryfall's name, the lookup asks with XMage's.
    assert signature("Beast Token", "3", "3") == "beast|3/3"
    assert signature("Beast", "3", "3") == "beast|3/3"
    assert signature("Treasure Token") == signature("Treasure") == "treasure"
    # only a trailing word: a token whose name merely contains it keeps it
    assert signature("Token of Faith") == "token of faith"
    assert signature("Token") == "token"


def test_index_answers_the_boards_name_for_a_scryfall_named_print(tmp_path):
    path = tmp_path / "token-art.json"
    path.write_text(
        json.dumps(build_token_art([_print("Beast", "3", "3", set_="p04", released="2004-01-01", img="b")]))
    )
    index = TokenArtIndex(path)
    assert index.default("Beast Token", "3", "3")["set"] == "P04"
    assert index.default("Beast Token", "4", "4") is None


def test_build_token_art_groups_by_signature_and_drops_unillustrated():
    prints = [
        _print("Elemental", "1", "1", set_="aaa", released="2015-01-01", img="old"),
        _print("Elemental", "1", "1", set_="bbb", released="2020-01-01", img="new"),
        _print("Elemental", "3", "3", set_="ccc", released="2018-01-01", img="big"),
        {**_print("Clue"), "image": ""},  # no art: dropped
    ]
    data = build_token_art(prints)
    sigs = data["signatures"]
    assert [p["set"] for p in sigs["elemental|1/1"]] == ["AAA", "BBB"]
    assert [p["set"] for p in sigs["elemental|3/3"]] == ["CCC"]
    assert "clue" not in sigs


def test_token_prints_from_bulk_keeps_both_token_layouts_oldest_first(tmp_path):
    raw = [
        {
            "name": "Elemental",
            "layout": "token",
            "power": "1",
            "toughness": "1",
            "set": "bbb",
            "collector_number": "1",
            "released_at": "2020-01-01",
            "image_uris": {"normal": "n", "small": "s"},
        },
        {
            "name": "Elemental",
            "layout": "token",
            "power": "1",
            "toughness": "1",
            "set": "aaa",
            "collector_number": "2",
            "released_at": "2015-01-01",
            "image_uris": {"normal": "n", "small": "s"},
        },
        {
            "name": "Day // Night",
            "layout": "double_faced_token",
            "set": "ccc",
            "collector_number": "3",
            "released_at": "2018-01-01",
            "card_faces": [
                {"name": "Day", "power": "2", "toughness": "2", "image_uris": {"normal": "dn", "small": "ds"}},
                {"name": "Night"},
            ],
        },
        {
            "name": "Young Pyromancer",
            "layout": "normal",
            "oracle_text": "create a 1/1 Elemental token",
            "set": "m14",
            "collector_number": "163",
            "released_at": "2013-07-19",
        },
        {
            "name": "Elemental",
            "layout": "art_series",
            "set": "ddd",
            "collector_number": "4",
            "released_at": "2019-01-01",
        },
    ]
    path = tmp_path / "default-cards.jsonl"
    path.write_text("\n".join(json.dumps(c) for c in raw) + "\n")
    rows = token_prints_from_bulk(path)
    assert [(r["name"], r["set"]) for r in rows] == [
        ("Elemental", "AAA"),
        ("Day // Night", "CCC"),
        ("Elemental", "BBB"),
    ]
    assert rows[1]["power"] == "2" and rows[1]["image"] == "dn"  # a double-faced token: its front face


def test_index_resolves_oldest_print_by_default_and_lists_every_print(tmp_path):
    path = tmp_path / "token-art.json"
    path.write_text(
        json.dumps(
            build_token_art(
                [
                    _print("Elemental", "1", "1", set_="old", released="2015-01-01", img="a"),
                    _print("Elemental", "1", "1", set_="new", released="2020-01-01", img="b"),
                ]
            )
        )
    )
    index = TokenArtIndex(path)
    assert index.default("Elemental Token", "1", "1")["set"] == "OLD"
    assert [p["set"] for p in index.prints("Elemental Token", "1", "1")] == ["OLD", "NEW"]
    assert index.default("Elemental Token", "9", "9") is None  # no matching signature
    assert index.count() == 2


def test_index_reloads_when_the_file_on_disk_changes(tmp_path):
    path = tmp_path / "token-art.json"
    path.write_text(json.dumps(build_token_art([_print("Clue")])))
    index = TokenArtIndex(path)
    assert index.default("Clue") is not None
    assert index.default("Treasure") is None
    path.write_text(json.dumps(build_token_art([_print("Clue"), _print("Treasure")])))
    import os
    import time

    os.utime(path, (time.time() + 1, time.time() + 1))  # force a distinct mtime
    assert index.default("Treasure") is not None


def test_index_missing_file_is_empty_not_an_error(tmp_path):
    index = TokenArtIndex(tmp_path / "nope.json")
    assert index.default("Clue") is None
    assert index.count() == 0
