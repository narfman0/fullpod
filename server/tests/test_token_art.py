"""Tests for token art (`docs/decks.md "Token art"`): the signature, the Scryfall
fetch/build, and the in-memory index that resolves it."""

import json

import pytest

from fullpod_server import token_art
from fullpod_server.token_art import TokenArtIndex, build_token_art, fetch_token_prints, signature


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
    assert signature("Elemental Token", "1", "1") == "elemental token|1/1"
    assert signature("Elemental Token", "3", "3") == "elemental token|3/3"
    assert signature("Clue") == "clue"
    # diacritics fold like card names do (fold_name), and casing doesn't matter
    assert signature("ÉLEMENTAL Token", "1", "1") == signature("elemental token", "1", "1")


def test_build_token_art_groups_by_signature_and_drops_unillustrated():
    prints = [
        _print("Elemental Token", "1", "1", set_="aaa", released="2015-01-01", img="old"),
        _print("Elemental Token", "1", "1", set_="bbb", released="2020-01-01", img="new"),
        _print("Elemental Token", "3", "3", set_="ccc", released="2018-01-01", img="big"),
        {**_print("Clue"), "image": ""},  # no art: dropped
    ]
    data = build_token_art(prints)
    sigs = data["signatures"]
    assert [p["set"] for p in sigs["elemental token|1/1"]] == ["AAA", "BBB"]
    assert [p["set"] for p in sigs["elemental token|3/3"]] == ["CCC"]
    assert "clue" not in sigs


def test_fetch_token_prints_follows_pagination_and_queries_both_layouts():
    calls = []

    def fetch(url):
        calls.append(url)
        if "page=2" in url:
            return {"data": [_print("Clue")], "has_more": False}
        return {"data": [_print("Elemental Token", "1", "1")], "has_more": True, "next_page": "https://x?page=2"}

    rows = fetch_token_prints(fetch)
    assert [r["name"] for r in rows] == ["Elemental Token", "Clue"]
    assert "layout%3Atoken" in calls[0] and "double_faced_token" in calls[0] and "order=released" in calls[0]


def test_fetch_json_paces_requests_and_waits_out_a_429(monkeypatch):
    """Scryfall's rules: ≥ 50 ms between requests, 429 on a burst. Two back-
    to-back fetches sleep between them; a 429 is retried after Retry-After."""
    import io
    import urllib.error

    answers = [
        urllib.error.HTTPError("u", 429, "Too Many Requests", {"Retry-After": "3"}, io.BytesIO(b"")),
        io.BytesIO(b'{"ok": 1}'),
        io.BytesIO(b'{"ok": 2}'),
    ]

    def urlopen(req, timeout):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    slept = []
    monkeypatch.setattr(token_art.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(token_art, "_last_request", 0.0)
    assert token_art.fetch_json("https://x/1", sleep=slept.append) == {"ok": 1}
    # the 429's Retry-After, then the pace before the retry (the clock was set
    # by the first attempt; nothing before it, the clock was cold)
    assert slept[0] == 3.0 and len(slept) == 2 and 0 < slept[1] <= token_art.PACE_S
    assert token_art.fetch_json("https://x/2", sleep=slept.append) == {"ok": 2}
    assert len(slept) == 3 and 0 < slept[2] <= token_art.PACE_S  # the pace between two requests
    assert answers == []


def test_fetch_json_gives_up_after_repeated_429s(monkeypatch):
    import io
    import urllib.error

    def urlopen(req, timeout):
        raise urllib.error.HTTPError("u", 429, "Too Many Requests", {}, io.BytesIO(b""))

    monkeypatch.setattr(token_art.urllib.request, "urlopen", urlopen)
    slept = []
    with pytest.raises(urllib.error.HTTPError):
        token_art.fetch_json("https://x", sleep=slept.append)
    assert slept.count(2.0) == 1 and slept.count(4.0) == 1  # growing pause, no Retry-After


def test_index_resolves_oldest_print_by_default_and_lists_every_print(tmp_path):
    path = tmp_path / "token-art.json"
    path.write_text(
        json.dumps(
            build_token_art(
                [
                    _print("Elemental Token", "1", "1", set_="old", released="2015-01-01", img="a"),
                    _print("Elemental Token", "1", "1", set_="new", released="2020-01-01", img="b"),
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
