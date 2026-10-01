"""Every JSON route declares its response shape (`shapes.py`), FastAPI
validates what it returns against it, and the client's types are generated
from the OpenAPI document. These tests hit each read route so a shape that
drifts from what the code builds fails here, not in a browser."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from helpers import make_app, sign_in

CARDS = [
    {
        "oracle_id": "o1",
        "name": "Sol Ring",
        "layout": "normal",
        "cmc": 1,
        "mana_cost": "{1}",
        "type_line": "Artifact",
        "oracle_text": "{T}: Add {C}{C}.",
        "color_identity": [],
        "legalities": {"commander": "legal"},
        "image_uris": {"normal": "img/sol", "small": "img/sol-s"},
    },
]


@pytest.fixture
def client(tmp_path, monkeypatch):
    oracle = tmp_path / "oracle.jsonl"
    oracle.write_text("\n".join(json.dumps(c) for c in CARDS) + "\n")
    monkeypatch.setenv("FULLPOD_CARDS_BULK", str(oracle))
    monkeypatch.setenv("FULLPOD_CARD_DB", str(tmp_path / "cards.sqlite3"))
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'home' / 'fullpod.sqlite3'}")
    monkeypatch.setenv("FULLPOD_IMPORT_DECKS", str(tmp_path / "none"))
    import importlib

    import fullpod_server.card_data as cd
    import fullpod_server.decks as dk

    importlib.reload(cd)
    importlib.reload(dk)
    with TestClient(make_app()) as c:
        sign_in(c)
        yield c


READ_ROUTES = [
    "/api/status",
    "/api/usage",
    "/api/precons",
    "/api/cards/search?q=sol",
    "/api/cards/by-name/Sol Ring",
    "/api/decks",
    "/api/ai-decks",
    "/api/games",
    "/api/me",
    "/api/auth/tokens",
    "/api/tables",
    "/api/reports/mine",
    "/api/reports",
    "/api/admin/flags",
    "/api/admin/allowlist",
    "/api/admin/users",
    "/api/admin/pending-links",
    "/api/admin/requests",
    "/api/admin/health",
    "/api/admin/metrics",
    "/api/admin/alerts",
    "/api/admin/reports",
    "/api/admin/engine-log",
]


@pytest.mark.parametrize("path", READ_ROUTES)
def test_read_routes_match_their_shapes(client, path):
    r = client.get(path)
    assert r.status_code == 200, r.text


def test_write_routes_match_their_shapes(client):
    """The routes that build a record: a deck saved both ways, a token, a
    flag, a report and its notes, a table and its seats."""
    deck = client.post("/api/decks", json={"paste": "1 Sol Ring\n\n1 Sol Ring", "name": "T"})
    assert deck.status_code == 200, deck.text
    deck_id = deck.json()["deck_id"]
    r = client.post(
        "/api/decks", json={"name": "U", "commanders": ["Sol Ring"], "mainboard": [{"name": "Sol Ring", "count": 1}]}
    )
    assert r.status_code == 200, r.text
    assert client.get(f"/api/decks/{deck_id}").status_code == 200
    assert client.post("/api/decks/parse", json={"text": "1 Sol Ring"}).status_code == 200
    assert client.delete(f"/api/decks/{deck_id}").json() == {"deleted": True}

    tok = client.post("/api/auth/tokens", json={"label": "ci"})
    assert tok.status_code == 200 and tok.json()["token"], tok.text
    assert client.delete(f"/api/auth/tokens/{tok.json()['id']}").json() == {"ok": True}
    assert client.post("/api/me", json={"name": "Jon"}).json() == {"name": "Jon"}
    assert client.post("/api/me/password", json={"password": "correct horse battery"}).json() == {
        "ok": True,
        "has_password": True,
    }

    flag = client.post("/api/admin/flags/open_signin", json={"enabled": True})
    assert flag.status_code == 200 and flag.json()["enabled"] is True, flag.text
    assert client.post("/api/admin/allowlist", json={"email": "a@b.c"}).status_code == 200
    assert client.delete("/api/admin/allowlist/a@b.c").status_code == 200

    rep = client.post("/api/reports", json={"note": "the board stuck", "category": "rules"})
    assert rep.status_code == 200, rep.text
    rid = rep.json()["id"]
    assert client.get(f"/api/reports/{rid}").status_code == 200
    assert client.post(f"/api/reports/{rid}/notes", json={"text": "looking"}).status_code == 200
    assert client.patch(f"/api/reports/{rid}", json={"state": "in_progress"}).status_code == 200
    assert client.get(f"/api/admin/reports/{rid}").status_code == 200

    table = client.post("/api/tables", json={"seats": 3})
    assert table.status_code == 200, table.text
    code = table.json()["code"]
    assert client.get(f"/api/tables/{code}").status_code == 200
    assert client.post(f"/api/tables/{code}/ai", json={"cpu": True}).status_code == 200
    assert client.post(f"/api/tables/{code}/ready", json={"ready": True}).status_code == 200
    assert client.post(f"/api/tables/{code}/visibility", json={"visibility": "public"}).status_code == 200
    assert client.post(f"/api/tables/{code}/leave").status_code == 200


def test_openapi_types_every_json_route():
    """A JSON route without a declared shape is invisible to the generated
    client types: the document must carry a schema for every 200 JSON body."""
    from fullpod_server.openapi import document

    doc = document()
    untyped = []
    for path, ops in doc["paths"].items():
        for method, op in ops.items():
            body = op.get("responses", {}).get("200", {}).get("content", {}).get("application/json", {})
            if "schema" in body and not body["schema"]:
                untyped.append(f"{method.upper()} {path}")
    assert not untyped, untyped
