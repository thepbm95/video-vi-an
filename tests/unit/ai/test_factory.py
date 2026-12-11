"""The AI provider layer: the factory picks the adapter, the old `ClaudeClient` names still
work, and every Claude error is also one of the provider-neutral errors."""

from pathlib import Path

import pytest
from pydantic import ValidationError
from tests.fakes.claude import FakeClaudeClient

from vian_studio.ai import base, factory
from vian_studio.ai.base import (
    AiProvider,
    AiRequest,
    AiResult,
    ProviderCaps,
    ProviderMissing,
    ProviderNotLoggedIn,
    ProviderOutput,
    ProviderProcess,
    ProviderTimeout,
    ProviderUsageLimit,
    ProviderWait,
    caps_of,
)
from vian_studio.config import Settings
from vian_studio.jobs.schemas import JobError, RetryableJobError, WaitingJobError
from vian_studio.planning import claude_client
from vian_studio.planning.claude_client import ClaudeCliClient


def settings_for(tmp_path: Path, **overrides: object) -> Settings:
    return Settings(data_root=tmp_path, **overrides)  # type: ignore[arg-type]


# ---- settings -------------------------------------------------------------------------------


def test_ai_provider_defaults_to_claude(tmp_path: Path) -> None:
    assert settings_for(tmp_path).ai_provider == "claude"


def test_ai_provider_rejects_unknown_name(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        settings_for(tmp_path, ai_provider="gemini")


@pytest.mark.parametrize("name", ["claude", "codex", "agy"])
def test_ai_provider_accepts_the_three_names(tmp_path: Path, name: str) -> None:
    assert settings_for(tmp_path, ai_provider=name).ai_provider == name


# ---- factory --------------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["planner", "qc"])
def test_claude_is_the_default_adapter(tmp_path: Path, role: str) -> None:
    provider = factory.build_provider(settings_for(tmp_path), role=role)  # type: ignore[arg-type]
    assert isinstance(provider, ClaudeCliClient)
    assert provider.provider == claude_client.PROVIDER_CLI


def test_role_defaults_to_planner(tmp_path: Path) -> None:
    assert isinstance(factory.build_provider(settings_for(tmp_path)), ClaudeCliClient)


def test_the_configured_name_selects_the_registered_adapter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[str, str]] = []

    def build(settings: Settings, role: str) -> AiProvider:
        seen.append((settings.ai_provider, role))
        return FakeClaudeClient()

    monkeypatch.setitem(factory._BUILDERS, "codex", build)
    provider = factory.build_provider(settings_for(tmp_path, ai_provider="codex"), role="qc")
    assert isinstance(provider, FakeClaudeClient)
    assert seen == [("codex", "qc")]


def test_register_provider_replaces_a_builder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(factory, "_BUILDERS", dict(factory._BUILDERS))
    fake = FakeClaudeClient()
    factory.register_provider("agy", lambda settings, role: fake)
    assert factory.build_provider(settings_for(tmp_path, ai_provider="agy")) is fake


@pytest.mark.parametrize("name", ["claude", "codex", "agy"])
def test_every_provider_name_has_an_adapter(tmp_path: Path, name: str) -> None:
    provider = factory.build_provider(settings_for(tmp_path, ai_provider=name))
    assert isinstance(provider, AiProvider)
    assert provider.provider == f"{name}_cli"


def test_a_name_without_an_adapter_is_a_terminal_vietnamese_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(factory, "_BUILDERS", {"claude": factory._BUILDERS["claude"]})
    with pytest.raises(ProviderMissing) as excinfo:
        factory.build_provider(settings_for(tmp_path, ai_provider="agy"))
    assert isinstance(excinfo.value, JobError)
    assert not isinstance(excinfo.value, RetryableJobError)
    assert "agy" in str(excinfo.value)
    assert "chưa" in str(excinfo.value)


# ---- old names ------------------------------------------------------------------------------


def test_old_claude_names_are_the_neutral_ones() -> None:
    assert claude_client.ClaudeClient is AiProvider
    assert claude_client.ClaudeRequest is AiRequest
    assert claude_client.ClaudeResult is AiResult


def test_the_scripted_fake_satisfies_the_protocol() -> None:
    client: AiProvider = FakeClaudeClient()
    assert isinstance(client, AiProvider)


def test_claude_cli_client_declares_its_capabilities(tmp_path: Path) -> None:
    caps = caps_of(ClaudeCliClient(settings_for(tmp_path)))
    assert caps == ProviderCaps(
        native_schema=True,
        supports_images=True,
        supports_system_prompt=True,
        max_prompt_bytes=None,
    )


def test_a_provider_without_caps_gets_the_conservative_default() -> None:
    caps = caps_of(FakeClaudeClient())
    assert caps == base.DEFAULT_CAPS
    assert not caps.native_schema
    assert not caps.supports_images


def test_caps_are_immutable() -> None:
    with pytest.raises(AttributeError):
        base.DEFAULT_CAPS.native_schema = True  # type: ignore[misc]


# ---- errors ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("claude_error", "neutral"),
    [
        (claude_client.ClaudeUsageLimitError, ProviderUsageLimit),
        (claude_client.ClaudeNotLoggedInError, ProviderNotLoggedIn),
        (claude_client.ClaudeWaitError, ProviderWait),
        (claude_client.ClaudeTimeoutError, ProviderTimeout),
        (claude_client.ClaudeProcessError, ProviderProcess),
        (claude_client.ClaudeOutputError, ProviderOutput),
        (claude_client.ClaudeCliMissingError, ProviderMissing),
    ],
)
def test_claude_errors_map_to_the_neutral_classes(
    claude_error: type[Exception], neutral: type[Exception]
) -> None:
    assert issubclass(claude_error, neutral)


def test_neutral_wait_errors_are_waits_without_an_attempt() -> None:
    for cls in (ProviderWait, ProviderUsageLimit, ProviderNotLoggedIn):
        assert issubclass(cls, WaitingJobError)
        assert issubclass(cls, RetryableJobError)
    for retryable in (ProviderTimeout, ProviderProcess):
        assert issubclass(retryable, RetryableJobError)
        assert not issubclass(retryable, WaitingJobError)
    for terminal in (ProviderOutput, ProviderMissing):
        assert issubclass(terminal, JobError)
        assert not issubclass(terminal, RetryableJobError)


def test_usage_limit_keeps_the_given_retry_at() -> None:
    from datetime import UTC, datetime

    retry_at = datetime(2026, 12, 11, 3, 0, tzinfo=UTC)
    error = ProviderUsageLimit("limit", retry_at=retry_at)
    assert error.retry_at == retry_at


def test_neutral_waits_have_a_default_retry_in_the_future() -> None:
    from datetime import UTC, datetime

    for cls in (ProviderWait, ProviderUsageLimit, ProviderNotLoggedIn):
        assert cls("x").retry_at > datetime.now(UTC)


def test_neutral_wait_notices_are_plain_vietnamese() -> None:
    from datetime import UTC, datetime, timedelta

    run_at = datetime(2026, 12, 11, 3, 0, tzinfo=UTC)
    error = ProviderUsageLimit("limit", retry_at=run_at)
    assert "tự chạy lại" in error.notice(run_at, UTC)
    assert "Thử lại" in error.expired_notice(timedelta(hours=24))
    login = ProviderNotLoggedIn("x")
    assert "đăng nhập" in login.notice(run_at, UTC)


def test_claude_wait_reasons_are_unchanged() -> None:
    assert claude_client.ClaudeWaitError.wait_reason == "claude"
    assert claude_client.ClaudeUsageLimitError.wait_reason == "claude_usage_limit"
    assert claude_client.ClaudeNotLoggedInError.wait_reason == "claude_login"
