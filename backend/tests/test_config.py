from pathlib import Path

import pytest

from app.core.config import Settings


def test_anthropic_key_is_read_from_dotenv_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: a key that only exists in backend/.env must reach the Claude client."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("ANTHROPIC_API_KEY=sk-ant-test-123\nBAC_LLM_FALLBACK=none\n", encoding="utf-8")
    settings = Settings(_env_file=env_file)  # type: ignore[call-arg]
    assert settings.anthropic_api_key is not None
    assert settings.anthropic_api_key.get_secret_value() == "sk-ant-test-123"
    assert settings.llm_fallback == "none"
    assert "sk-ant-test-123" not in repr(settings)  # SecretStr keeps it out of logs


def test_empty_key_means_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert not (settings.anthropic_api_key and settings.anthropic_api_key.get_secret_value())
