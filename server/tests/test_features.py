import pytest
from fastapi.testclient import TestClient
from helpers import make_app

from fullpod_server import features, llm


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


def test_two_keys_refuse_to_boot(monkeypatch, tmp_path):
    """Two provider keys is a misconfiguration: the server says so at startup
    instead of quietly preferring one (owner decision 2026-09-18)."""
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'f.sqlite3'}")
    monkeypatch.setattr("fullpod_server.app.DATA_DIR", tmp_path / "games")
    monkeypatch.setattr(llm, "repo_root", lambda: tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "an")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or")
    with pytest.raises(llm.ProviderConflict, match="unset one"), TestClient(make_app()):
        pass
