from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from vian_studio.config import Settings


def test_manual_upload_is_the_default_provider_and_needs_no_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VIAN_TTS_PROVIDER", raising=False)
    monkeypatch.delenv("VIAN_GEMINI_API_KEY", raising=False)
    settings = Settings(_env_file=None)
    assert settings.tts_provider == "manual"
    assert settings.gemini_api_key.get_secret_value() == ""


@pytest.mark.parametrize("value", ["none", "manual", "gemini"])
def test_provider_choices(value: str) -> None:
    assert Settings(_env_file=None, tts_provider=value).tts_provider == value  # type: ignore[arg-type]


@pytest.mark.parametrize("value", ["fpt_ai", "elevenlabs", "cloud", "local", "edge"])
def test_paid_providers_are_not_offered(value: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, tts_provider=value)  # type: ignore[arg-type]


def test_gemini_key_is_read_from_the_environment_and_masked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VIAN_GEMINI_API_KEY", "AIza-secret-123")
    settings = Settings(_env_file=None)
    assert isinstance(settings.gemini_api_key, SecretStr)
    assert settings.gemini_api_key.get_secret_value() == "AIza-secret-123"
    assert "AIza-secret-123" not in repr(settings)
    assert "AIza-secret-123" not in settings.model_dump_json()


def test_leftover_edge_variables_in_the_env_file_are_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Edge TTS provider was removed; an old .env that still sets its variables must load."""
    for name in ("VIAN_TTS_PROVIDER", "VIAN_EDGE_VOICE", "VIAN_EDGE_TIMEOUT_S"):
        monkeypatch.delenv(name, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(["VIAN_TTS_PROVIDER=manual", "VIAN_EDGE_VOICE=x", "VIAN_EDGE_TIMEOUT_S=30", ""]),
        encoding="utf-8",
    )
    settings = Settings(_env_file=env_file)
    assert settings.tts_provider == "manual"
    assert not hasattr(settings, "edge_voice")
