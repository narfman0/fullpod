"""The two Scryfall requests (`scryfall.py`) and their rules: paced, a 429
waited out, the bulk listing read for the one dataset, a download landing
whole (and decompressed) or not at all."""

import gzip
import io
import json
import urllib.error

import pytest

from fullpod_server import scryfall


def test_open_url_paces_requests_and_waits_out_a_429(monkeypatch):
    """Scryfall's rules: ≥ 50 ms between requests, 429 on a burst. Two back-
    to-back requests sleep between them; a 429 is retried after Retry-After."""
    answers = [
        urllib.error.HTTPError("u", 429, "Too Many Requests", {"Retry-After": "3"}, io.BytesIO(b"")),
        io.BytesIO(b'{"ok": 1}'),
        io.BytesIO(b'{"ok": 2}'),
    ]

    def urlopen(req, timeout):
        assert req.get_header("User-agent") == scryfall.USER_AGENT and req.get_header("Accept")
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    slept = []
    monkeypatch.setattr(scryfall.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(scryfall, "_last_request", 0.0)
    assert scryfall.fetch_json("https://x/1", sleep=slept.append) == {"ok": 1}
    # the 429's Retry-After, then the pace before the retry (the clock was set
    # by the first attempt; nothing before it, the clock was cold)
    assert slept[0] == 3.0 and len(slept) == 2 and 0 < slept[1] <= scryfall.PACE_S
    assert scryfall.fetch_json("https://x/2", sleep=slept.append) == {"ok": 2}
    assert len(slept) == 3 and 0 < slept[2] <= scryfall.PACE_S  # the pace between two requests
    assert answers == []


def test_open_url_gives_up_after_repeated_429s(monkeypatch):
    def urlopen(req, timeout):
        raise urllib.error.HTTPError("u", 429, "Too Many Requests", {}, io.BytesIO(b""))

    monkeypatch.setattr(scryfall.urllib.request, "urlopen", urlopen)
    slept = []
    with pytest.raises(urllib.error.HTTPError):
        scryfall.fetch_json("https://x", sleep=slept.append)
    assert slept.count(2.0) == 1 and slept.count(4.0) == 1  # growing pause, no Retry-After


def test_other_errors_are_not_retried(monkeypatch):
    calls = []

    def urlopen(req, timeout):
        calls.append(1)
        raise urllib.error.HTTPError("u", 500, "boom", {}, io.BytesIO(b""))

    monkeypatch.setattr(scryfall.urllib.request, "urlopen", urlopen)
    with pytest.raises(urllib.error.HTTPError):
        scryfall.fetch_json("https://x", sleep=lambda s: None)
    assert calls == [1]


def test_bulk_listing_picks_the_one_dataset():
    listing = {
        "data": [
            {"type": "oracle_cards", "jsonl_download_uri": "o", "updated_at": "1"},
            {"type": "default_cards", "jsonl_download_uri": "d", "updated_at": "2"},
        ]
    }
    entry = scryfall.bulk_listing(fetch=lambda url: listing)
    assert (entry["jsonl_download_uri"], entry["updated_at"]) == ("d", "2")
    with pytest.raises(KeyError):
        scryfall.bulk_listing("all_cards", fetch=lambda url: listing)


@pytest.mark.parametrize("gzipped", [False, True])
def test_download_lands_whole_and_decompressed(tmp_path, gzipped):
    body = b'{"a": 1}\n{"b": 2}\n'
    payload = gzip.compress(body) if gzipped else body
    dest = tmp_path / "seed" / "default-cards.jsonl"
    assert scryfall.download("u", dest, opener=lambda url: io.BytesIO(payload)) == dest
    assert dest.read_bytes() == body
    assert [p.name for p in dest.parent.iterdir()] == ["default-cards.jsonl"]  # no leftovers
    assert json.loads(dest.read_text().splitlines()[1]) == {"b": 2}
