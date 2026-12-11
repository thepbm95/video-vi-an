"""Claude waits: an account switch or a hit usage limit is something to wait out, not a failure.

The owner rotates several Claude Max accounts. While one is being swapped the CLI reports "not
logged in"; when one runs out it reports when the limit resets. Both must re-queue the job at a
sensible time (`retry_at`) instead of failing it.
"""

import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from vian_studio.config import resolve_timezone
from vian_studio.jobs.schemas import JobError, RetryableJobError, WaitingJobError
from vian_studio.planning.claude_client import (
    ACCOUNT_WAIT,
    LIMIT_CLOCK_PAST_TOLERANCE,
    LIMIT_FALLBACK_WAIT,
    LIMIT_POLL_WAIT,
    LIMIT_RESET_MARGIN,
    OVERLOAD_WAIT,
    ClaudeCliMissingError,
    ClaudeNotLoggedInError,
    ClaudeUsageLimitError,
    ClaudeWaitError,
    parse_cli_envelope,
    parse_limit_reset,
    usage_limit_retry_at,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "claude"
ICT = timezone(timedelta(hours=7), "ICT")
# 2026-11-07 10:00 in Hà Nội
NOW = datetime(2026, 11, 7, 3, 0, tzinfo=UTC)


def envelope_with(text: str) -> str:
    envelope = json.loads((FIXTURES / "cli_not_logged_in_envelope.json").read_text("utf-8"))
    envelope.update(is_error=True, result=text)
    return json.dumps(envelope)


# ---- reset time parsing ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected_local"),
    [
        ("You've hit your 5-hour limit · resets 1:30pm (Asia/Ho_Chi_Minh)", (2026, 11, 7, 13, 30)),
        ("5-hour limit reached ∙ resets 5:10pm", (2026, 11, 7, 17, 10)),
        ("You've hit your limit · resets 9pm", (2026, 11, 7, 21, 0)),
        ("You've hit your limit · resets 3pm (Asia/Saigon)", (2026, 11, 7, 15, 0)),
        # well past today (more than LIMIT_CLOCK_PAST_TOLERANCE ago) -> tomorrow's occurrence
        ("You've hit your limit · resets 7am", (2026, 11, 8, 7, 0)),
        ("You've hit your limit · resets 12am", (2026, 11, 8, 0, 0)),
        ("You've hit your limit · resets 12:15pm", (2026, 11, 7, 12, 15)),
    ],
)
def test_human_reset_times_are_the_next_occurrence_in_the_local_zone(
    text: str, expected_local: tuple[int, int, int, int, int]
) -> None:
    reset = parse_limit_reset(text, now=NOW, local_tz=ICT)
    assert reset is not None
    assert reset.astimezone(ICT).replace(tzinfo=None) == datetime(*expected_local)


def test_a_stated_zone_wins_over_the_local_zone() -> None:
    reset = parse_limit_reset(
        "You've hit your limit · resets 1:30pm (Asia/Ho_Chi_Minh)", now=NOW, local_tz=UTC
    )
    assert reset == datetime(2026, 11, 7, 6, 30, tzinfo=UTC)


def test_an_unknown_stated_zone_falls_back_to_the_local_zone() -> None:
    reset = parse_limit_reset("resets 1:30pm (Mars/Olympus_Mons)", now=NOW, local_tz=ICT)
    assert reset == datetime(2026, 11, 7, 6, 30, tzinfo=UTC)


def test_epoch_reset_form() -> None:
    reset = parse_limit_reset("Claude AI usage limit reached|1794049200", now=NOW, local_tz=ICT)
    assert reset == datetime.fromtimestamp(1794049200, UTC)


@pytest.mark.parametrize(
    "text",
    ["API Error: 429 rate_limit_error", "weekly limit reached ∙ resets Mon", "resets soon", ""],
)
def test_unparseable_reset_is_none(text: str) -> None:
    assert parse_limit_reset(text, now=NOW, local_tz=ICT) is None


def test_retry_at_is_the_reset_plus_a_margin_or_a_fallback() -> None:
    assert LIMIT_RESET_MARGIN == timedelta(minutes=2)
    assert LIMIT_FALLBACK_WAIT == timedelta(minutes=15)
    # a reset within the next 15 minutes: just after it
    assert usage_limit_retry_at(
        "You've hit your limit · resets 10:10am", now=NOW, local_tz=ICT
    ) == NOW + timedelta(minutes=12)
    assert usage_limit_retry_at("API Error: 429 rate_limit_error", now=NOW, local_tz=ICT) == (
        NOW + timedelta(minutes=15)
    )


def test_a_limit_is_polled_every_15_minutes_however_far_its_reset() -> None:
    # The owner switches to another Claude Max account when one runs out; a limited call fails
    # fast and costs nothing, so a job never sleeps until a reset hours away.
    assert LIMIT_POLL_WAIT == timedelta(minutes=15)
    for text in (
        "You've hit your limit · resets 1:30pm",
        "You've hit your limit · resets 9pm (Asia/Ho_Chi_Minh)",
        f"Claude AI usage limit reached|{int((NOW + timedelta(days=3)).timestamp())}",
        "weekly limit reached ∙ resets Nov 9, 1pm",
    ):
        assert usage_limit_retry_at(text, now=NOW, local_tz=ICT) == NOW + LIMIT_POLL_WAIT, text


@pytest.mark.parametrize(
    "text", ["API Error: 529 Overloaded", "overloaded_error", "API Error: Repeated 529"]
)
def test_an_overload_without_a_reset_time_waits_2_minutes(text: str) -> None:
    assert OVERLOAD_WAIT == timedelta(minutes=2)
    assert usage_limit_retry_at(text, now=NOW, local_tz=ICT) == NOW + OVERLOAD_WAIT


@pytest.mark.parametrize("late", [timedelta(seconds=30), timedelta(minutes=5)])
def test_a_clock_reset_that_just_passed_is_not_moved_to_tomorrow(late: timedelta) -> None:
    # "resets 3pm" read at 15:00:30 means the limit is (about to be) over, not "tomorrow 15:00".
    now = datetime(2026, 11, 7, 8, 0, tzinfo=UTC) + late  # 15:00 ICT + late
    text = "You've hit your limit · resets 3pm"
    assert parse_limit_reset(text, now=now, local_tz=ICT) is None
    assert usage_limit_retry_at(text, now=now, local_tz=ICT) == now + LIMIT_FALLBACK_WAIT


def test_a_clock_reset_long_past_is_tomorrow_and_still_polled() -> None:
    now = datetime(2026, 11, 7, 11, 0, tzinfo=UTC)  # 18:00 ICT, three hours after 3pm
    text = "You've hit your limit · resets 3pm"
    assert LIMIT_CLOCK_PAST_TOLERANCE == timedelta(hours=2)
    reset = parse_limit_reset(text, now=now, local_tz=ICT)
    assert reset == datetime(2026, 11, 8, 8, 0, tzinfo=UTC)
    assert usage_limit_retry_at(text, now=now, local_tz=ICT) == now + LIMIT_POLL_WAIT


# ---- named zones (tzdata) --------------------------------------------------------------------


def test_named_zones_resolve_on_this_pc() -> None:
    # Windows has no tz database of its own: the `tzdata` package provides it.
    assert resolve_timezone("America/New_York").utcoffset(NOW) == timedelta(hours=-5)


def test_a_zone_less_reset_is_read_in_the_given_named_zone() -> None:
    new_york = ZoneInfo("America/New_York")
    # NOW is 22:00 on Nov 6 in New York (EST)
    reset = parse_limit_reset("You've hit your limit · resets 11pm", now=NOW, local_tz=new_york)
    assert reset == datetime(2026, 11, 7, 4, 0, tzinfo=UTC)


def test_a_stated_named_zone_is_read_in_that_zone() -> None:
    reset = parse_limit_reset(
        "You've hit your limit · resets 11pm (America/New_York)", now=NOW, local_tz=ICT
    )
    assert reset == datetime(2026, 11, 7, 4, 0, tzinfo=UTC)


def test_a_stale_epoch_never_schedules_in_the_past() -> None:
    stale = int((NOW - timedelta(hours=3)).timestamp())
    retry_at = usage_limit_retry_at(f"Claude AI usage limit reached|{stale}", now=NOW, local_tz=ICT)
    assert retry_at == NOW + LIMIT_RESET_MARGIN


# ---- error classes ---------------------------------------------------------------------------


def test_usage_limit_and_login_are_retryable_waits_with_a_retry_time() -> None:
    before = datetime.now(UTC)
    limit = ClaudeUsageLimitError("Claude usage limit reached; retry later")
    login = ClaudeNotLoggedInError("not logged in")
    for exc in (limit, login):
        assert isinstance(exc, ClaudeWaitError)
        assert isinstance(exc, WaitingJobError)
        assert isinstance(exc, RetryableJobError)
        assert not isinstance(exc, JobError)
    assert before + LIMIT_FALLBACK_WAIT <= limit.retry_at <= datetime.now(UTC) + LIMIT_FALLBACK_WAIT
    assert ACCOUNT_WAIT == timedelta(minutes=3)
    assert before + ACCOUNT_WAIT <= login.retry_at <= datetime.now(UTC) + ACCOUNT_WAIT


def test_a_usage_limit_built_from_a_message_reads_its_reset_time() -> None:
    soon = int((datetime.now(UTC) + timedelta(minutes=5)).timestamp())
    exc = ClaudeUsageLimitError(
        f"Claude usage limit reached; retry later (Claude AI usage limit reached|{soon})"
    )
    assert exc.retry_at == datetime.fromtimestamp(soon, UTC) + LIMIT_RESET_MARGIN


def _clock_in(minutes: int) -> tuple[str, datetime]:
    """A "resets h:mm(am|pm) (Asia/Ho_Chi_Minh)" text `minutes` from now, and that time (UTC)."""
    at = (datetime.now(UTC) + timedelta(minutes=minutes)).replace(second=0, microsecond=0)
    local = at.astimezone(ICT)
    clock = f"{local.hour % 12 or 12}:{local.minute:02d}{'pm' if local.hour >= 12 else 'am'}"
    return f"resets {clock} (Asia/Ho_Chi_Minh)", at


def test_cli_missing_stays_terminal() -> None:
    exc = ClaudeCliMissingError("no claude")
    assert isinstance(exc, JobError) and not isinstance(exc, RetryableJobError)


def test_wait_notices_are_plain_vietnamese_without_codes() -> None:
    run_at = datetime(2026, 11, 7, 6, 32, tzinfo=UTC)
    limit = ClaudeUsageLimitError("limit").notice(run_at, ICT)
    assert limit == (
        "Tài khoản Claude đã hết lượt dùng. Hệ thống sẽ tự chạy lại lúc 13:32. "
        "Nếu đã đổi sang tài khoản khác, bấm Thử lại."
    )
    login = ClaudeNotLoggedInError("x").notice(run_at, ICT)
    assert login == (
        "Claude chưa đăng nhập (có thể đang đổi tài khoản). "
        "Hệ thống sẽ tự thử lại sau ít phút."
    )
    for text in (limit, login, ClaudeUsageLimitError("x").expired_notice(timedelta(hours=24))):
        assert "_" not in text and "/login" not in text and "429" not in text


# ---- envelope mapping carries the parsed reset -----------------------------------------------


def test_envelope_limit_carries_the_parsed_reset() -> None:
    clock, at = _clock_in(10)
    with pytest.raises(ClaudeUsageLimitError) as excinfo:
        parse_cli_envelope(
            envelope_with(f"You've hit your 5-hour limit · {clock}"), "", 1, latency_ms=1
        )
    assert excinfo.value.retry_at == at + LIMIT_RESET_MARGIN


@pytest.mark.parametrize("text", ["API Error: Repeated 529 Overloaded", "Service unavailable"])
def test_an_envelope_529_without_a_reset_waits_2_minutes(text: str) -> None:
    envelope = json.loads(envelope_with(text))
    envelope["api_error_status"] = 529
    before = datetime.now(UTC)
    with pytest.raises(ClaudeUsageLimitError) as excinfo:
        parse_cli_envelope(json.dumps(envelope), "", 1, latency_ms=1)
    assert before + OVERLOAD_WAIT <= excinfo.value.retry_at <= datetime.now(UTC) + OVERLOAD_WAIT


def test_stderr_limit_carries_the_epoch_reset() -> None:
    future = int((datetime.now(UTC) + timedelta(minutes=5)).timestamp())
    with pytest.raises(ClaudeUsageLimitError) as excinfo:
        parse_cli_envelope("", f"Claude AI usage limit reached|{future}", 1, latency_ms=1)
    assert excinfo.value.retry_at == datetime.fromtimestamp(future, UTC) + LIMIT_RESET_MARGIN


def test_envelope_login_error_is_a_wait() -> None:
    with pytest.raises(ClaudeNotLoggedInError) as excinfo:
        parse_cli_envelope(envelope_with("OAuth token has expired"), "", 1, latency_ms=1)
    assert isinstance(excinfo.value, WaitingJobError)
