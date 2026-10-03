"""`client.py credits …` — balances and grants as a CLI (docs/credits.md
"Granting"): the row templates and the three verbs, against a real uvicorn
like test_client.py, as the owner."""

from __future__ import annotations

import json

from test_client import server  # noqa: F401 — the uvicorn fixture

from fullpod_server import client as c
from fullpod_server.auth import UserStore


def run(base: str, cookie: str, capsys, *argv: str) -> tuple[int, str]:
    rc = c.main(["--base", base, "--cookie", cookie, "credits", *argv])
    return rc, capsys.readouterr().out


def test_row_templates():
    account = {"user_id": "ab12cd34", "name": "Pat", "plan": "pro", "balance_usd": 4.5, "month_charged_usd": 0.5}
    assert c.account_row(account) == "ab12cd34       Pat                pro       $    4.50  $   0.50/mo"
    entry = {"ts": 0.0, "reason": "grant", "delta_usd": 5.0, "ref": "trying it", "by": "owner@example.com"}
    assert c.entry_row(entry) == "1970-01-01 00:00  grant      +5.0000  trying it                owner@example.com"
    assert c.grant_note(account, "grant", 5.0) == "ab12cd34: grant +$5.00 — balance $4.50"
    assert c.grant_note(account, "adjust", -1.0) == "ab12cd34: adjust -$1.00 — balance $4.50"


def test_list_show_grant(server, capsys):  # noqa: F811
    cookie = c.local_owner_cookie()
    users = UserStore()
    friend = users.upsert_by_email("cli-credits@example.com")["user_id"]

    rc, out = run(server, cookie, capsys, "grant", friend, "5", "--note", "trying it")
    assert rc == 0 and out.strip() == f"{friend}: grant +$5.00 — balance $5.00"
    rc, out = run(server, cookie, capsys, "grant", friend, "-1.5", "--reason", "adjust", "--note", "oops")
    assert rc == 0 and out.strip() == f"{friend}: adjust -$1.50 — balance $3.50"

    rc, out = run(server, cookie, capsys, "list")
    row = next(line for line in out.splitlines() if line.startswith(friend))
    assert "$    3.50" in row and "free" in row
    rc, out = run(server, cookie, capsys, "list", "--json")
    rows = {json.loads(line)["user_id"]: json.loads(line) for line in out.splitlines()}
    assert rows[friend]["balance_usd"] == 3.5

    rc, out = run(server, cookie, capsys, "show", friend)
    lines = out.splitlines()
    assert lines[0].startswith(friend)
    # newest first, and the note is the row's ref
    assert [line.split()[2] for line in lines[1:]] == ["adjust", "grant"]
    assert lines[1].strip().endswith(UserStore().ensure_owner()["email"]) and "oops" in lines[1]
    rc, out = run(server, cookie, capsys, "show", friend, "--limit", "1")
    assert len(out.splitlines()) == 2
