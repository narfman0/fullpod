from fastapi.testclient import TestClient
from helpers import FakeProvider, make_app, sign_in

from fullpod_server import features, llm
from fullpod_server.auth import UserStore


def test_key_from_env_wins_and_empty_forces_off(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text('ANTHROPIC_API_KEY="from-dotenv"\n# comment\n')
    monkeypatch.setattr(llm, "repo_root", lambda: tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-env")
    assert llm.provider().key() == "from-env" and features.llm_enabled()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert llm.provider() is None and not features.llm_enabled()


def test_dotenv_is_the_dev_fallback(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(llm, "repo_root", lambda: tmp_path)
    assert not features.llm_enabled()
    (tmp_path / ".env").write_text("ANTHROPIC_API_KEY=from-dotenv\n")
    assert llm.provider().key() == "from-dotenv" and features.features() == {"llm": True}


def test_owner_only_flag_holds_llm_features_back_from_everyone_else(monkeypatch, tmp_path):
    """Providers come from keys; who may use them is a runtime decision — the
    `llm_owner_only` flag locks LLM features for every account but the owner."""
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'f.sqlite3'}")
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path / "games")
    monkeypatch.setattr(llm, "_all", lambda: [FakeProvider()])
    with TestClient(make_app()) as c:
        sign_in(c)
        pro = sign_in(c, "pro@example.com")
        UserStore().set_plan(pro, "pro")
        assert c.get("/api/me").json()["llm_allowed"] is True
        assert c.get("/api/status").json()["features"]["llm"] is True  # switch off: public
        sign_in(c)
        assert c.post("/api/admin/flags/llm_owner_only", json={"enabled": True}).json()["enabled"] is True
        assert c.get("/api/me").json()["llm_allowed"] is True  # the owner keeps them
        sign_in(c, "pro@example.com")
        me = c.get("/api/me").json()
        assert me["llm_allowed"] is False
        # Hidden, not locked: nothing tells this account LLM features exist —
        # no credit balance, and the public status says no LLM either.
        assert me["llm_visible"] is False and me["credits"] is None
        c.cookies.clear()
        assert c.get("/api/status").json()["features"]["llm"] is False
        sign_in(c, "pro@example.com")
        r = c.post("/api/games", json={"opponents": [{"cpu": False}]})
        assert r.status_code == 403 and "everyone but the host" in r.json()["detail"]
        # A tester is on the owner's side of the switch (plan still applies: pro here).
        sign_in(c)
        set_role = lambda user, role: c.post(f"/api/admin/users/{user}/role", json={"role": role})  # noqa: E731
        assert set_role(pro, "tester").json() == {"user_id": pro, "role": "tester"}
        assert set_role(pro, "boss").status_code == 400
        assert set_role("owner", "friend").status_code == 404  # the owner's row is fixed
        sign_in(c, "pro@example.com")
        me = c.get("/api/me").json()
        assert me["role"] == "tester" and me["llm_allowed"] is True and me["llm_visible"] is True
        assert me["credits"] is not None
        sign_in(c)
        assert set_role(pro, "friend").json()["role"] == "friend"
        sign_in(c, "pro@example.com")
        assert c.get("/api/me").json()["llm_allowed"] is False
