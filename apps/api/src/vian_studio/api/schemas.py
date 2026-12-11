"""Response models shared by several route modules (jobs, pages, media links)."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from vian_studio.domain.enums import JobKind, JobStatus
from vian_studio.jobs.runner import sanitize_error
from vian_studio.jobs.service import ERROR_CODE_KEY, wait_marker
from vian_studio.models import Job


class JobOut(BaseModel):
    """A queued or finished background job. Work is done by the worker, never in a request."""

    id: uuid.UUID
    kind: JobKind
    status: JobStatus
    attempt: int
    max_attempts: int
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    last_error: str | None = None
    result: dict[str, Any] | None = None
    # Set while a queued job waits for Claude (account being switched, usage limit): when it
    # will run again by itself. `last_error` then holds the plain message for staff, and
    # POST /api/jobs/{id}/retry runs it at once.
    waiting_until: datetime | None = None
    # The code of that wait ("claude_usage_limit", "codex_login", "ai_usage_limit"; ai/base.py
    # `wait_reason_for`), None for any other job. Only the code: `last_error` is the sentence.
    wait_reason: str | None = None
    # A failed job whose failure came from an AI provider: its code ("ai_usage_limit", "ai_login",
    # "ai_timeout", "ai_other"). None for every other job and for every other status.
    error_code: str | None = None


class JobPage(BaseModel):
    items: list[JobOut]
    total: int
    limit: int
    offset: int


class JobStatusCountsOut(BaseModel):
    """How many jobs of one kind are in each status."""

    queued: int = 0
    running: int = 0
    succeeded: int = 0
    failed: int = 0
    # Clips (source videos) whose import is failed right now, counted per clip, not per job.
    # Only set for `source_import`; the route leaves it out for the other kinds.
    failed_clips: int | None = None


def redact(value: Any) -> Any:
    """Copy of a JSON value with every string passed through the secret redaction."""
    if isinstance(value, str):
        return sanitize_error(value)
    if isinstance(value, dict):
        return {str(key): redact(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [redact(item) for item in value]
    return value


def job_out(job: Job) -> JobOut:
    return JobOut(
        id=job.id,
        kind=job.kind,
        status=job.status,
        attempt=job.attempt,
        max_attempts=job.max_attempts,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        last_error=sanitize_error(job.last_error) if job.last_error else None,
        result=redact(job.result) if job.result is not None else None,
        waiting_until=job.run_after if is_waiting(job) else None,
        wait_reason=wait_reason_of(job),
        error_code=error_code_of(job),
    )


def wait_reason_of(job: Job) -> str | None:
    """The `wait_reason` code of a job that is waiting now (see `is_waiting`), else None."""
    if not is_waiting(job):
        return None
    reason = (wait_marker(job.result) or {}).get("reason")
    return reason if isinstance(reason, str) and reason else None


def error_code_of(job: Job) -> str | None:
    """The `error_code` of a failed job (see `ERROR_CODE_KEY`), else None."""
    if job.status != JobStatus.FAILED or not isinstance(job.result, dict):
        return None
    code = job.result.get(ERROR_CODE_KEY)
    return code if isinstance(code, str) and code else None


def is_waiting(job: Job) -> bool:
    """A queued job whose latest run ended in a `WaitingJobError` (see `JobRunner._record_wait`;
    an ordinary failure after it drops the marker, so the job is then a plain retry)."""
    return job.status == JobStatus.QUEUED and wait_marker(job.result) is not None
