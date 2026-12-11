"""The pieces the Codex and agy adapters share (vian_studio.ai.cli_common)."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from vian_studio.ai import cli_common
from vian_studio.ai.base import LIMIT_FALLBACK_WAIT
from vian_studio.ai.claude_cli import LIMIT_POLL_WAIT, LIMIT_RESET_MARGIN

NOW = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


def test_the_environment_is_an_allowlist_without_keys_or_claude_logins() -> None:
    parent = {
        "Path": "p",
        "SystemRoot": "r",
        "USERPROFILE": "u",
        "OPENAI_API_KEY": "k",
        "CODEX_API_KEY": "k",
        "GEMINI_API_KEY": "k",
        "GOOGLE_API_KEY": "k",
        "ANTHROPIC_API_KEY": "k",
        "CLAUDE_CODE_OAUTH_TOKEN": "t",
        "CODEX_HOME": "h",
    }
    assert cli_common.build_env(parent) == {"Path": "p", "SystemRoot": "r", "USERPROFILE": "u"}
    with_home = cli_common.build_env(parent, extra_allow=("codex_home",))
    assert with_home["CODEX_HOME"] == "h" and "OPENAI_API_KEY" not in with_home


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (r"C:\Users\Hà Nội\x.txt", r"'C:\Users\Hà Nội\x.txt'"),
        ("it's", '"it\'s"'.replace("\\'", "'")),
        ('a"b', "'a\"b'"),
        ("line\nbreak", '"line\\nbreak"'),
    ],
)
def test_toml_strings(value: str, expected: str) -> None:
    assert cli_common.toml_string(value) == expected


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("Try again in 3 days 4 hours 5 minutes.", 3 * 86400 + 4 * 3600 + 5 * 60),
        ("quota will reset after 3h12m45s.", 3 * 3600 + 12 * 60 + 45),
        ("in 1 hour and 30 mins", 5400),
        ("in 45 seconds", 45),
        ("in 5 minutes", 300),
    ],
)
def test_durations(text: str, seconds: int) -> None:
    assert cli_common.parse_duration(text) == timedelta(seconds=seconds)


@pytest.mark.parametrize("text", ["không có giờ nào", "mã 429 dòng", "a model of 5 may do"])
def test_no_duration(text: str) -> None:
    assert cli_common.parse_duration(text) is None


def test_retry_at_policy() -> None:
    assert cli_common.limit_retry_at(None, now=NOW) == NOW + LIMIT_FALLBACK_WAIT
    soon = NOW + timedelta(minutes=3)
    assert cli_common.limit_retry_at(soon, now=NOW) == soon + LIMIT_RESET_MARGIN
    assert cli_common.limit_retry_at(NOW + timedelta(days=2), now=NOW) == NOW + LIMIT_POLL_WAIT
    assert cli_common.limit_retry_at(NOW - timedelta(hours=1), now=NOW) == NOW + LIMIT_RESET_MARGIN


def test_run_cli_feeds_stdin_and_returns_output(tmp_path: Path) -> None:
    code = (
        "import sys; data = sys.stdin.buffer.read().decode('utf-8');"
        "sys.stdout.buffer.write(data.upper().encode('utf-8')); sys.stderr.write('e')"
    )
    run = cli_common.run_cli(
        [sys.executable, "-c", code],
        "xin chào".encode(),
        tmp_path,
        cli_common.build_env({}) | {"SYSTEMROOT": "C:\\Windows"},
        20,
    )
    assert run.stdout == "XIN CHÀO" and run.stderr == "e" and run.returncode == 0


def test_run_cli_times_out(tmp_path: Path) -> None:
    with pytest.raises(cli_common.CliTimeoutError):
        cli_common.run_cli(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            None,
            tmp_path,
            {"SYSTEMROOT": "C:\\Windows"},
            1.0,
        )
