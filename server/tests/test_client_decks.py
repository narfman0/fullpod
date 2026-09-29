"""`client.py decks …` — the deck shelf on a box (`docs/decks.md` "The shelf as
a CLI"): the row template, and the four verbs against a real uvicorn like
test_client.py, as the owner. Nothing here reaches Moxfield: a list arrives as
a file, and `link` only stores the URL a deck's page links out to."""

from __future__ import annotations

import pytest
from test_client import server  # noqa: F401 — the uvicorn fixture

from fullpod_server import client as c

LINK = "https://www.moxfield.com/decks/y-k2M1abFEmeATCYD04W1A"
PUBLIC_ID = "y-k2M1abFEmeATCYD04W1A"
# A Moxfield "Export → .txt" of a small deck: printings kept, commander last
# after a blank line (`decks.parse_decklist`).
LIST = "30 Island (NEO) 300\n1 Sol Ring (CMM) 391\n\n1 Satoru Umezawa (NEO) 234\n"


def run(base: str, cookie: str, capsys, *argv: str) -> tuple[int, str]:
    rc = c.main(["--base", base, "--cookie", cookie, "decks", *argv])
    return rc, capsys.readouterr().out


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


@pytest.fixture
def decklist(tmp_path):
    p = tmp_path / "satoru.txt"
    p.write_text(LIST)
    return str(p)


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


def test_add_puts_a_decklist_file_on_the_box(server, capsys, decklist):  # noqa: F811
    """The operator's way in now that nothing fetches: export the list where it
    is kept, add the file. The printings come with it."""
    cookie = c.local_owner_cookie()
    rc, out = run(server, cookie, capsys, "add", decklist)
    assert rc == 0 and "added from satoru.txt, 32 cards" in out
    deck_id = out.split()[0]

    rc, out = run(server, cookie, capsys, "list")
    row = next(line for line in out.splitlines() if line.startswith(deck_id))
    # a name of its own is the commander's, and every line carried a printing
    assert "Satoru Umezawa" in row and "3/3 art" in row

    rc, out = run(server, cookie, capsys, "add", decklist, "--name", "Ninjas")
    assert rc == 0 and "Ninjas: added from satoru.txt" in out


def test_add_with_a_deck_id_replaces_that_deck_and_keeps_its_name(server, capsys, decklist, tmp_path):  # noqa: F811
    """The old sync's job, done from a file: the deck keeps its id, its name and
    its link, and only the list moves."""
    cookie = c.local_owner_cookie()
    _, out = run(server, cookie, capsys, "add", decklist, "--name", "Mine")
    deck_id = out.split()[0]
    run(server, cookie, capsys, "link", deck_id, LINK)

    swapped = tmp_path / "satoru-v2.txt"
    swapped.write_text("29 Island (NEO) 300\n1 Sol Ring (CMM) 391\n\n1 Satoru Umezawa (NEO) 234\n")
    rc, out = run(server, cookie, capsys, "add", str(swapped), "--deck-id", deck_id)
    assert rc == 0 and f"{deck_id}  Mine: list replaced from satoru-v2.txt, 31 cards" in out

    rc, out = run(server, cookie, capsys, "list")
    row = next(line for line in out.splitlines() if line.startswith(deck_id))
    assert "31 cards" in row and row.endswith(PUBLIC_ID)  # the link survived the replace


def test_add_says_why_it_cannot_read_the_file(server, capsys, tmp_path):  # noqa: F811
    cookie = c.local_owner_cookie()
    with pytest.raises(SystemExit, match="can't read"):
        run(server, cookie, capsys, "add", str(tmp_path / "nope.txt"))
    empty = tmp_path / "empty.txt"
    empty.write_text("\n")
    with pytest.raises(SystemExit, match="is empty"):
        run(server, cookie, capsys, "add", str(empty))


def test_link_then_unlink_and_rm(server, capsys, decklist):  # noqa: F811
    cookie = c.local_owner_cookie()
    _, out = run(server, cookie, capsys, "add", decklist)
    deck_id = out.split()[0]

    rc, out = run(server, cookie, capsys, "link", deck_id, LINK)
    assert rc == 0 and out.strip().endswith(f"linked to {PUBLIC_ID}")
    rc, out = run(server, cookie, capsys, "link", deck_id)
    assert rc == 0 and out.strip().endswith("unlinked")

    rc, out = run(server, cookie, capsys, "rm", deck_id)
    assert rc == 0 and out.strip().endswith("deleted")
    rc, out = run(server, cookie, capsys, "list")
    assert deck_id not in out
