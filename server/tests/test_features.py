from fullpod_server import features


def test_key_from_env_wins_and_empty_forces_off(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text('ANTHROPIC_API_KEY="from-dotenv"\n# comment\n')
    monkeypatch.setattr(features, "mage_root", lambda: tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-env")
    assert features.anthropic_api_key() == "from-env" and features.llm_enabled()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    assert features.anthropic_api_key() == "" and not features.llm_enabled()


def test_dotenv_is_the_dev_fallback(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(features, "mage_root", lambda: tmp_path)
    assert not features.llm_enabled()
    (tmp_path / ".env").write_text("ANTHROPIC_API_KEY=from-dotenv\n")
    assert features.anthropic_api_key() == "from-dotenv" and features.features() == {"llm": True}
