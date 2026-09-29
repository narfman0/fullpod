"""`client.py decks …` — the deck shelf on a box, and Moxfield from this side
of the 403 (`docs/decks.md` "Moxfield sync"): the row and change templates, and
the five verbs against a real uvicorn like test_client.py, as the owner. The
one upstream request is mocked, always."""

from __future__ import annotations

import pytest
from test_client import server  # noqa: F401 — the uvicorn fixture
from test_moxfield import fake_fetch, moxfield_json

from fullpod_server import client as c
from fullpod_server import moxfield

LINK = "https://www.moxfield.com/decks/y-k2M1abFEmeATCYD04W1A"
PUBLIC_ID = "y-k2M1abFEmeATCYD04W1A"


def run(base: str, cookie: str, capsys, *argv: str) -> tuple[int, str]:
    rc = c.main(["--base", base, "--cookie", cookie, "decks", *argv])
    return rc, capsys.readouterr().out


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    """The beat between upstream fetches is politeness, not behaviour."""
    monkeypatch.setattr(c, "FETCH_PAUSE_S", 0)


def view(**kw) -> dict:
    return {
        "deck_id": "b2fcbb65d2c6",
        "name": "Satoru Umezawa, kami of ninjutserooni",
        "commanders": [{"name": "Satoru Umezawa", "count": 1, "set_code": "NEO"}],
        "mainboard": [{"name": "Sol Ring", "count": 1, "set_code": "CMM"}, {"name": "Island", "count": 30}],
        "source": {"moxfield": PUBLIC_ID},
        "gameplan": "",
        "validation": {"card_count": 32, "warnings": []},
        **kw,
    }


def test_deck_row_says_what_is_stale_about_a_deck():
    """An import from a printing-less paste reads with default art and a deck
    with no plan can't be an AI pilot's — both are in the row, because both are
    what an operator is looking for."""
    assert c.deck_row(view()) == (
        "b2fcbb65d2c6  Satoru Umezawa, kami of ninjutse   Satoru Umezawa          32 cards     2/3 art  -    "
        + PUBLIC_ID
    )
    row = c.deck_row(view(gameplan="## Deck identity\n…", source={}, mainboard=[{"name": "Island", "count": 30}]))
    assert " 1/2 art  plan -" in row


def test_deck_row_on_a_deck_with_no_commander():
    assert "(no commander)" in c.deck_row(view(commanders=[]))


def test_deck_change_counts_copies_the_way_the_lobby_does():
    before = view()
    assert c.deck_change(before, before) == c.UNCHANGED
    # a land swapped for a land: one in, one out, printings ignored
    swapped = [{"name": "Sol Ring", "count": 1}, {"name": "Island", "count": 29}, {"name": "Wastes", "count": 1}]
    assert c.deck_change(before, view(mainboard=swapped)) == "1 in, 1 out"


def test_add_links_the_new_deck_so_it_can_be_synced_after(server, capsys, monkeypatch):  # noqa: F811
    """`POST /api/decks {paste}` can't carry the link — a paste that is a URL
    would make the box fetch, which is the 403 — so `add` links as a second
    step and the new deck is as syncable as one added through the lobby."""
    calls: list[str] = []
    monkeypatch.setattr(
        moxfield,
        "fetch_deck",
        fake_fetch(moxfield_json([("Island", 30, "neo", "300"), ("Sol Ring", 1, "cmm", "391")]), calls),
    )
    cookie = c.local_owner_cookie()
    rc, out = run(server, cookie, capsys, "add", LINK)
    assert rc == 0 and calls == [PUBLIC_ID]
    assert f"Satoru, kami of ninjutserooni: added from {PUBLIC_ID}, 32 cards" in out

    rc, out = run(server, cookie, capsys, "list")
    row = next(line for line in out.splitlines() if "Satoru" in line)
    # the printings came with it, and the link is on the row
    assert "3/3 art" in row and row.endswith(PUBLIC_ID)

    # a name of one's own instead of Moxfield's title
    rc, out = run(server, cookie, capsys, "add", LINK, "--name", "Ninjas")
    assert rc == 0 and "Ninjas: added from" in out


def test_sync_re_imports_over_the_same_deck_and_reports_what_changed(server, capsys, monkeypatch):  # noqa: F811
    cookie = c.local_owner_cookie()
    monkeypatch.setattr(moxfield, "fetch_deck", fake_fetch(moxfield_json([("Island", 30, "neo", "300")])))
    rc, out = run(server, cookie, capsys, "add", LINK)
    deck_id = out.split()[0]

    # the same list again: nothing changed, and the deck keeps its id
    rc, out = run(server, cookie, capsys, "sync", deck_id)
    assert rc == 0 and out.splitlines()[0] == f"{deck_id}  Satoru, kami of ninjutserooni: {c.UNCHANGED}"

    swapped = moxfield_json([("Island", 29, "neo", "300"), ("Sol Ring", 1, "cmm", "391")])
    monkeypatch.setattr(moxfield, "fetch_deck", fake_fetch(swapped))
    rc, out = run(server, cookie, capsys, "sync", deck_id, "--dry-run")
    assert rc == 0 and "1 in, 1 out" in out
    # a dry run saves nothing: the next real sync reports the same change
    rc, out = run(server, cookie, capsys, "sync", deck_id)
    assert rc == 0 and "1 in, 1 out" in out
    rc, out = run(server, cookie, capsys, "sync", deck_id)
    assert rc == 0 and c.UNCHANGED in out


def test_sync_with_no_deck_named_visits_every_linked_deck(server, capsys, monkeypatch):  # noqa: F811
    cookie = c.local_owner_cookie()
    monkeypatch.setattr(moxfield, "fetch_deck", fake_fetch(moxfield_json([("Island", 30, "neo", "300")])))
    _, out = run(server, cookie, capsys, "add", LINK)
    linked = out.split()[0]
    _, out = run(server, cookie, capsys, "add", LINK, "--name", "Another")
    another = out.split()[0]
    # an unlinked deck is not part of a sync run
    _, out = run(server, cookie, capsys, "add", LINK, "--name", "Unlinked")
    unlinked = out.split()[0]
    run(server, cookie, capsys, "link", unlinked)

    # the store outlives one test, so this is about the three decks just made
    rc, out = run(server, cookie, capsys, "sync")
    assert rc == 0
    assert f"{linked}  Satoru, kami of ninjutserooni: {c.UNCHANGED}" in out.splitlines()
    assert f"{another}  Another: {c.UNCHANGED}" in out.splitlines()
    assert unlinked not in out


def test_a_fetch_that_fails_leaves_the_deck_alone_and_the_run_carries_on(server, capsys, monkeypatch):  # noqa: F811
    """The route's promise — a sync that can't happen leaves the stored list
    exactly as it was — kept here by posting nothing at all."""
    cookie = c.local_owner_cookie()
    monkeypatch.setattr(moxfield, "fetch_deck", fake_fetch(moxfield_json([("Island", 30, "neo", "300")])))
    rc, out = run(server, cookie, capsys, "add", LINK)
    deck_id = out.split()[0]

    monkeypatch.setattr(moxfield, "fetch_deck", fake_fetch(moxfield.MoxfieldError("Moxfield turned it away (403)")))
    rc, out = run(server, cookie, capsys, "sync", deck_id)
    assert rc == 1 and "403" in out
    monkeypatch.undo()
    rc, out = run(server, cookie, capsys, "list")
    row = next(line for line in out.splitlines() if line.startswith(deck_id))
    assert "31 cards" in row  # the 30 Island and the commander it had before the failure


def test_sync_says_which_deck_has_no_link_rather_than_skipping_it(server, capsys, monkeypatch):  # noqa: F811
    """A deck named on the command line and a deck a bare `sync` picked up are
    not the same ask: the first is about that deck, so its missing link is the
    answer rather than a silent skip."""
    cookie = c.local_owner_cookie()
    monkeypatch.setattr(moxfield, "fetch_deck", fake_fetch(moxfield_json([("Island", 30, "neo", "300")])))
    rc, out = run(server, cookie, capsys, "add", LINK, "--name", "Mine")
    deck_id = out.split()[0]
    run(server, cookie, capsys, "link", deck_id)
    rc, out = run(server, cookie, capsys, "sync", deck_id)
    assert rc == 1 and f"no Moxfield link (decks link {deck_id} <url>)" in out


def test_link_then_unlink_and_rm(server, capsys, monkeypatch):  # noqa: F811
    cookie = c.local_owner_cookie()
    monkeypatch.setattr(moxfield, "fetch_deck", fake_fetch(moxfield_json([("Island", 30, "neo", "300")])))
    rc, out = run(server, cookie, capsys, "add", LINK)
    deck_id = out.split()[0]

    rc, out = run(server, cookie, capsys, "link", deck_id)
    assert rc == 0 and out.strip().endswith("unlinked")
    rc, out = run(server, cookie, capsys, "link", deck_id, LINK)
    assert rc == 0 and out.strip().endswith(f"linked to {PUBLIC_ID}")

    rc, out = run(server, cookie, capsys, "rm", deck_id)
    assert rc == 0 and out.strip().endswith("deleted")
    rc, out = run(server, cookie, capsys, "list")
    assert deck_id not in out


def test_a_deck_id_that_is_not_on_the_box_stops_the_run(server, capsys):  # noqa: F811
    cookie = c.local_owner_cookie()
    with pytest.raises(SystemExit, match="no such deck on this box: nope"):
        run(server, cookie, capsys, "sync", "nope")


def test_add_refuses_anything_that_is_not_a_moxfield_link(server, capsys):  # noqa: F811
    cookie = c.local_owner_cookie()
    with pytest.raises(SystemExit, match="not a Moxfield deck link"):
        run(server, cookie, capsys, "add", "1 Sol Ring")
