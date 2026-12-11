"""The Claude Code CLI adapter lives in `vian_studio.ai.claude_cli`; `planning.claude_client`
re-exports it. Wait notices and wait reasons come from the provider, `healthcheck()` does not
spend a Claude turn."""

import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from tests.helpers.scenes import make_settings

from vian_studio.ai import base, claude_cli, factory
from vian_studio.ai.base import (
    HealthResult,
    ProviderNotLoggedIn,
    ProviderUsageLimit,
    healthcheck_of,
    provider_label,
    wait_reason_for,
)
from vian_studio.config import Settings
from vian_studio.jobs.schemas import wait_group
from vian_studio.planning import claude_client

ICT = timezone(timedelta(hours=7), "ICT")
RUN_AT = datetime(2026, 12, 10, 8, 30, tzinfo=UTC)  # 15:30 in Hà Nội


# ---- the move ---------------------------------------------------------------------------------


def test_claude_client_re_exports_the_adapter_objects() -> None:
    for name in (
        "ClaudeCliClient",
        "ClaudeWaitError",
        "ClaudeUsageLimitError",
        "ClaudeNotLoggedInError",
        "ClaudeTimeoutError",
        "ClaudeProcessError",
        "ClaudeCliMissingError",
        "ClaudeOutputError",
        "ClaudeTerminalError",
        "ClaudeRetryableError",
        "parse_cli_envelope",
        "parse_limit_reset",
        "usage_limit_retry_at",
        "resolve_cli_executable",
        "build_cli_env",
        "image_listing",
        "prepare_images",
        "PROVIDER_CLI",
        "WAIT_GROUP",
        "LIMIT_POLL_WAIT",
        "_machine_zone",
    ):
        assert getattr(claude_client, name) is getattr(claude_cli, name), name
    assert claude_client.ClaudeRequest is base.AiRequest
    assert claude_client.ClaudeResult is base.AiResult
    assert claude_client.ClaudeClient is base.AiProvider


def test_the_factory_builds_the_adapter_from_the_new_module(tmp_path: Path) -> None:
    provider = factory.build_provider(Settings(data_root=tmp_path))
    assert type(provider) is claude_cli.ClaudeCliClient


# ---- wait reasons and notices come from the provider ------------------------------------------


def test_wait_reason_names_the_provider_and_the_why() -> None:
    assert wait_reason_for("codex") == "codex"
    assert wait_reason_for("codex", "usage_limit") == "codex_usage_limit"
    assert wait_reason_for("agy", "login") == "agy_login"
    assert wait_group(wait_reason_for("codex", "usage_limit")) == "codex"


def test_provider_labels_are_readable_names() -> None:
    assert provider_label("claude") == "Claude"
    assert provider_label("codex") == "Codex"
    assert provider_label("agy") == "Antigravity"
    assert provider_label("khác") == "khác"


class CodexLimit(ProviderUsageLimit):
    wait_reason = wait_reason_for("codex", "usage_limit")
    provider_label = "Codex"


class CodexLogin(ProviderNotLoggedIn):
    wait_reason = wait_reason_for("codex", "login")
    provider_label = "Codex"


def test_notices_say_the_provider_of_the_error() -> None:
    limit = CodexLimit("x")
    assert limit.notice(RUN_AT, ICT) == (
        "Tài khoản Codex đã hết lượt dùng. Hệ thống sẽ tự chạy lại lúc 15:30. "
        "Nếu đã đổi sang tài khoản khác, bấm Thử lại."
    )
    assert limit.expired_notice(timedelta(hours=6)) == (
        "Đã chờ tài khoản Codex quá 6 giờ mà vẫn chưa dùng được nên đã dừng. "
        "Đổi sang tài khoản Codex còn lượt rồi bấm Thử lại."
    )
    login = CodexLogin("x")
    assert login.notice(RUN_AT, ICT) == (
        "Codex chưa đăng nhập (có thể đang đổi tài khoản). Hệ thống sẽ tự thử lại sau ít phút."
    )
    assert login.expired_notice(timedelta(hours=6)) == (
        "Codex vẫn chưa đăng nhập sau 6 giờ chờ nên đã dừng. "
        "Đăng nhập lại tài khoản Codex rồi bấm Thử lại."
    )


def test_the_neutral_notices_stay_neutral() -> None:
    assert "Tài khoản AI đã hết lượt dùng" in ProviderUsageLimit("x").notice(RUN_AT, ICT)
    assert "Công cụ AI chưa đăng nhập" in ProviderNotLoggedIn("x").notice(RUN_AT, ICT)
    assert (
        ProviderNotLoggedIn("x")
        .expired_notice(timedelta(hours=1))
        .endswith("Đăng nhập lại tài khoản rồi bấm Thử lại.")
    )


def test_the_claude_notices_are_unchanged() -> None:
    usage = claude_cli.ClaudeUsageLimitError("x")
    assert usage.notice(RUN_AT, ICT) == (
        "Tài khoản Claude đã hết lượt dùng. Hệ thống sẽ tự chạy lại lúc 15:30. "
        "Nếu đã đổi sang tài khoản khác, bấm Thử lại."
    )
    assert usage.expired_notice(timedelta(hours=6)) == (
        "Đã chờ tài khoản Claude quá 6 giờ mà vẫn chưa dùng được nên đã dừng. "
        "Đổi sang tài khoản Claude còn lượt rồi bấm Thử lại."
    )
    login = claude_cli.ClaudeNotLoggedInError("x")
    assert login.notice(RUN_AT, ICT) == (
        "Claude chưa đăng nhập (có thể đang đổi tài khoản). Hệ thống sẽ tự thử lại sau ít phút."
    )
    assert login.expired_notice(timedelta(hours=6)) == (
        "Claude vẫn chưa đăng nhập sau 6 giờ chờ nên đã dừng. "
        "Đăng nhập lại tài khoản Claude rồi bấm Thử lại."
    )
    assert claude_cli.ClaudeWaitError.wait_reason == "claude"
    assert claude_cli.WAIT_GROUP == "claude"


# ---- healthcheck ------------------------------------------------------------------------------

VERSION_CLI = """
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
Path(args[0]).write_text(json.dumps({"argv": args[1:], "env": dict(os.environ)}))
if "--version" in args and args[1] == "ok":
    print("2.1.293 (Claude Code)")
elif args[1] == "slow":
    import time
    time.sleep(30)
else:
    sys.stderr.write("boom")
    sys.exit(2)
"""


def cli_settings(tmp_path: Path, mode: str) -> tuple[Settings, Path]:
    script = tmp_path / "fake_version_cli.py"
    script.write_text(VERSION_CLI, encoding="utf-8")
    dump = tmp_path / "dump.json"
    settings = make_settings(
        tmp_path,
        claude_cli_path=Path(sys.executable),
        claude_cli_prefix_args=[str(script), str(dump), mode],
    )
    return settings, dump


def test_healthcheck_asks_only_for_the_version(tmp_path: Path) -> None:
    import json

    settings, dump = cli_settings(tmp_path, "ok")
    result = claude_cli.ClaudeCliClient(settings).healthcheck()
    assert result.ok is True
    assert result.version == "2.1.293 (Claude Code)"
    assert "2.1.293" in result.detail
    seen = json.loads(dump.read_text(encoding="utf-8"))
    assert seen["argv"] == ["ok", "--version"]  # no prompt, no --print: no turn is spent
    assert not any(key.upper().startswith("ANTHROPIC_") for key in seen["env"])


def test_healthcheck_reports_a_missing_executable_in_vietnamese(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, claude_cli_path=tmp_path / "khong-co.exe")
    result = claude_cli.ClaudeCliClient(settings).healthcheck()
    assert result.ok is False
    assert result.version is None
    assert "Claude" in result.detail and "VIAN_CLAUDE_CLI_PATH" in result.detail


def test_healthcheck_reports_a_failing_cli(tmp_path: Path) -> None:
    settings, _ = cli_settings(tmp_path, "fail")
    result = claude_cli.ClaudeCliClient(settings).healthcheck()
    assert result.ok is False
    assert "mã thoát 2" in result.detail


def test_healthcheck_gives_up_on_a_hanging_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(claude_cli, "HEALTHCHECK_TIMEOUT_S", 1.0)
    settings, _ = cli_settings(tmp_path, "slow")
    result = claude_cli.ClaudeCliClient(settings).healthcheck()
    assert result.ok is False
    assert "quá 1 giây" in result.detail


def test_healthcheck_of_a_provider_without_one_says_so() -> None:
    from tests.fakes.claude import FakeClaudeClient

    result = healthcheck_of(FakeClaudeClient([]))
    assert isinstance(result, HealthResult)
    assert result.ok is False
    assert "chưa hỗ trợ" in result.detail
