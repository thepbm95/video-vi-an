"""Types shared between job handlers, the runner and the service."""

import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings
from vian_studio.domain.errors import VianError


class JobError(VianError):
    """Terminal job failure: the job is marked `failed` and is not retried.

    Only `RetryableJobError` triggers a retry. Any other exception escaping a handler is also
    terminal, so handlers must catch transient errors (httpx timeouts/connection errors,
    `OSError` on a busy file, ...) and re-raise them as `RetryableJobError`.

    `notice`, when given, is what staff read in `last_error` (plain words); `str(exc)` then stays
    the technical detail, which the runner only logs.
    """

    # The code of a provider failure ("ai_usage_limit", "ai_login", "ai_timeout", "ai_other"; set by
    # ai/base.py; "ai_output_invalid": an answer still invalid after the repair). The runner keeps
    # it in the failed job's result (`error_code`), never the detail.
    failure_code: str | None = None

    def __init__(self, message: str = "", *, notice: str | None = None) -> None:
        super().__init__(message)
        self.notice = notice


class RetryableJobError(VianError):
    """Transient failure (network blip, busy resource): the job is retried up to its limit.

    A job gets `max_attempts` runs in total (default 3: one run plus at most two retries).
    """

    failure_code: str | None = None  # see JobError.failure_code


class WaitingJobError(RetryableJobError):
    """Something outside the app is unavailable for a while and will come back without anyone
    fixing the job (a Claude account being switched, a usage limit that resets at a known time).

    The runner re-queues the job at `retry_at` WITHOUT using up an attempt, for at most
    `Settings.job_max_wait_hours` counted from the first wait; past that the job fails with
    `expired_notice`. `notice` is what staff read in `last_error` meanwhile (plain words, no
    technical codes); `str(exc)` stays the technical detail for logs and AI-run records.
    """

    wait_reason = "waiting"

    def __init__(self, message: str, *, retry_at: datetime) -> None:
        super().__init__(message)
        self.retry_at = retry_at

    def notice(self, run_at: datetime, tz: tzinfo) -> str:
        return f"Đang chờ để chạy tiếp. Hệ thống sẽ tự chạy lại lúc {run_at.astimezone(tz):%H:%M}."

    def expired_notice(self, waited: timedelta) -> str:
        hours = waited.total_seconds() / 3600
        return (
            f"Đã chờ quá {hours:g} giờ mà vẫn chưa chạy được nên đã dừng. "
            "Bấm Thử lại để chạy lại."
        )


def failure_code_of(exc: BaseException) -> str | None:
    """The `failure_code` a failure carries, if any (only provider errors carry one)."""
    code = getattr(exc, "failure_code", None)
    return code if isinstance(code, str) and code else None


@dataclass(frozen=True)
class JobContext:
    """What a handler receives. Load the job row via `session_factory` if the payload is needed.

    `attempt` is 1-based. Handlers must be idempotent: a job may run again after a retry or
    after crash recovery, so write outputs with get-or-create on a natural key. Only
    `RetryableJobError` is retried; wrap transient httpx/OSError failures in it.
    """

    job_id: uuid.UUID
    attempt: int
    settings: Settings
    session_factory: sessionmaker[Session]


JobHandler = Callable[[JobContext], dict[str, Any] | None]


# ---- waking waits early ----------------------------------------------------------------------
# A wait ends early when the outside resource is seen working again: a Claude call succeeded
# (the owner switched to an account with quota), so every job waiting for Claude can run now.
# The resource is named by its wait group, the part of `wait_reason` before the first "_"
# ("claude_usage_limit" -> "claude"). Counters are per process: the worker runs the calls and
# reads them around each job (`JobRunner`).
_available_lock = threading.Lock()
_available: dict[str, int] = {}


def wait_group(reason: str) -> str:
    """The resource a `wait_reason` waits for ("claude_login" -> "claude")."""
    return reason.split("_", 1)[0]


def signal_available(group: str) -> None:
    """Record that `group` (e.g. "claude") answered again."""
    with _available_lock:
        _available[group] = _available.get(group, 0) + 1


def availability_snapshot() -> dict[str, int]:
    with _available_lock:
        return dict(_available)


def became_available(since: dict[str, int]) -> set[str]:
    """The groups signalled after `since` (an `availability_snapshot`)."""
    with _available_lock:
        return {group for group, count in _available.items() if count > since.get(group, 0)}
