from __future__ import annotations

from argus.settings import Settings


def test_settings_load_dotenv_with_environment_precedence(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text(
        "ARGUS_MODEL_PROVIDER=openai\nARGUS_INDEX_PATH='custom/index.db'\n"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ARGUS_MODEL_PROVIDER", raising=False)
    settings = Settings.from_env()
    assert settings.model_provider == "openai"
    assert settings.index_path.as_posix() == "custom/index.db"
    monkeypatch.setenv("ARGUS_MODEL_PROVIDER", "local")
    assert Settings.from_env().model_provider == "local"
