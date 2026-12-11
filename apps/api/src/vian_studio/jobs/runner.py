"""Polling job runner: claim, run the registered handler, heartbeat, classify the outcome."""

import logging
import os
import re
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any

import psutil
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings, resolve_timezone
from vian_studio.domain.enums import JobKind
from vian_studio.jobs.schemas import (
    JobContext,
    JobError,
    JobHandler,
    RetryableJobError,
    WaitingJobError,
    availability_snapshot,
    became_available,
    failure_code_of,
)
from vian_studio.jobs.service import ERROR_CODE_KEY, WAIT_RESULT_KEY, JobService, wait_marker
from vian_studio.models import Job
from vian_studio.models.base import utcnow

logger = logging.getLogger(__name__)

DEFAULT_HEARTBEAT_INTERVAL = 10.0
STALE_HEARTBEAT_MULTIPLE = 3
DEFAULT_RETRY_DELAY = timedelta(seconds=30)
STALE_SWEEP_INTERVAL = 30.0
# psutil create_time and locked_at come from different clocks; tolerate this much skew.
PID_REUSE_MARGIN_SECONDS = 5.0
_MAX_ERROR_CHARS = 2000


# Order matters: the `sk-` and `Bearer` rules run before the generic key/value rule, so that rule
# cannot consume the word "Bearer" and leave its token behind. The key/value rule allows optional
# quotes around key and value (key=v, key="v", "key": "v", {'key': 'v'}), prefixed key names
# (refresh_token, client_secret, x-goog-api-key), backslash-escaped quotes inside a quoted value
# and a quoted value that is never closed (redacted to the end of the line).
# The key name may only START where a run of word characters starts (lookbehind), so the prefix
# loop is entered once per run and the rule is linear. A `\b` start re-scanned the same run from
# every position: quadratic on long hyphen/underscore-joined text.
_SECRET_KEY = r"(?:[A-Za-z0-9]+[_-])*(?:api[_-]?key|token|secret|password|passwd|pwd|key)"
_KEY_START = r"(?<![A-Za-z0-9_-])"
# Longest input the redaction rules ever look at; the stored result is cut to _MAX_ERROR_CHARS.
_MAX_REDACTION_INPUT_CHARS = 4 * _MAX_ERROR_CHARS
_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{6,}"), "sk-***"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=\-]+", re.IGNORECASE), "Bearer ***"),
    (
        re.compile(
            rf"""(["']?{_KEY_START}{_SECRET_KEY}\b["']?)(\s*[=:]\s*)"""
            r"""(?:"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|"[^\n]*|'[^\n]*"""
            r"""|[^\s&"',;}\]]+)""",
            re.IGNORECASE,
        ),
        r"\1\2***",
    ),
    # URL query-string values: ?a=b&c=d -> ?a=***&c=***
    (re.compile(r"(?<=[?&])([^=\s&#]+)=[^&\s#]*"), r"\1=***"),
)

_MIN_SECRET_CHARS = 4
_known_secrets: tuple[str, ...] = ()


def register_secrets(*values: str) -> None:
    """Replace the literal secret values the process knows (API keys) in
    every sanitized message. Without arguments the list is cleared. Values shorter than
    4 characters are ignored (they would mangle ordinary text)."""
    global _known_secrets
    unique = {v for v in values if len(v) >= _MIN_SECRET_CHARS}
    _known_secrets = tuple(sorted(unique, key=len, reverse=True))


def register_settings_secrets(settings: Settings) -> None:
    """Register the secrets of `settings` (called by the API and the worker at startup)."""
    register_secrets(settings.gemini_api_key.get_secret_value())


def sanitize_error(message: str) -> str:
    """Redact obvious secrets, then truncate, before a message is stored in `last_error`."""
    message = message[:_MAX_REDACTION_INPUT_CHARS]  # bound the work before any regex runs
    for secret in _known_secrets:
        message = message.replace(secret, "***")
    for pattern, replacement in _REDACTIONS:
        message = pattern.sub(replacement, message)
    return message[:_MAX_ERROR_CHARS]


@dataclass
class _PeriodicTask:
    task: Callable[[], object]
    interval: float
    last_run: float = float("-inf")


def default_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def owner_is_dead(worker_id: str, locked_at: datetime | None) -> bool:
    """True only when `worker_id` (`host:pid`) provably belongs to a dead process on this host.

    Other hosts and unparsable ids are never judged dead (the heartbeat rule applies). A live
    pid whose process started after the job was locked is a reused pid, so the owner is dead.
    """
    host, _, pid_text = worker_id.rpartition(":")
    if not host or host != socket.gethostname() or not pid_text.isdigit():
        return False
    try:
        started = psutil.Process(int(pid_text)).create_time()
    except psutil.NoSuchProcess:
        return True
    except psutil.Error:
        return False  # e.g. access denied: be conservative
    if locked_at is None:
        return False
    return started > locked_at.astimezone(UTC).timestamp() + PID_REUSE_MARGIN_SECONDS


class JobRunner:
    """Runs jobs one at a time in the calling thread; a side thread keeps the heartbeat fresh.

    Outcomes: handler returns -> `succeeded`; `WaitingJobError` -> back to `queued` at the
    error's `retry_at` WITHOUT using up an attempt, until `job_max_wait_hours` have passed since
    the first wait (then `failed` with the error's plain `expired_notice`);
    a run in which the waited-for resource answered again (`signal_available`, e.g. a Claude
    call succeeded) and that did not end in a wait itself wakes every job waiting for it;
    `RetryableJobError` -> back to `queued` after
    `retry_delay` while attempts remain (at most 2 retries, 3 runs total), then `failed`;
    `JobError`, any other `Exception`, or a missing handler -> `failed` immediately.
    `KeyboardInterrupt` releases the job to the queue (no attempt consumed) and propagates.
    Any other `BaseException` (simulated hard crash) leaves the job `running` for recovery.
    """

    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        *,
        worker_id: str | None = None,
        heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL,
        stale_after: timedelta | None = None,
        retry_delay: timedelta = DEFAULT_RETRY_DELAY,
    ) -> None:
        register_settings_secrets(settings)
        self.settings = settings
        self.session_factory = factory
        self.service = JobService(factory)
        self.worker_id = worker_id or default_worker_id()
        self.heartbeat_interval = heartbeat_interval
        self.stale_after = (
            stale_after
            if stale_after is not None
            else timedelta(seconds=heartbeat_interval * STALE_HEARTBEAT_MULTIPLE)
        )
        self.retry_delay = retry_delay
        self.max_wait = timedelta(hours=settings.job_max_wait_hours)
        self.local_tz = _local_zone(settings)
        self._handlers: dict[JobKind, JobHandler] = {}
        self._periodic: list[_PeriodicTask] = []

    def register(self, kind: JobKind, handler: JobHandler) -> None:
        if kind in self._handlers:
            raise ValueError(f"handler already registered for {kind.value}")
        self._handlers[kind] = handler

    def recover(self, *, startup: bool = True) -> int:
        """Requeue `running` jobs whose worker is gone.

        Always applies the heartbeat rule (`stale_after`). With `startup=True` it also requeues
        immediately any job whose owner is provably a dead process on this host, so a hard kill
        followed by a quick restart resumes at once instead of waiting for the heartbeat to age.
        """
        recovered = self.service.recover_stale(
            self.stale_after, owner_is_dead=owner_is_dead if startup else None
        )
        if recovered:
            logger.warning("recovered %d stale running job(s)", recovered)
        return recovered

    def run_once(self) -> bool:
        """Claim and process a single job. Returns False when nothing was due."""
        job = self.service.claim(self.worker_id)
        if job is None:
            return False
        self._execute(job)
        return True

    def run_pending(self) -> int:
        """Process jobs until none is due; returns how many runs were executed."""
        processed = 0
        while self.run_once():
            processed += 1
        return processed

    def register_periodic(self, task: Callable[[], object], *, interval: float) -> None:
        """Run `task` once right after startup recovery, then every `interval` seconds while
        `run_forever` is idle. Exceptions are logged and never stop the loop."""
        self._periodic.append(_PeriodicTask(task, interval))

    def run_periodic(self, *, force: bool = False) -> None:
        """Run every due periodic task (all of them with `force`), isolating their errors."""
        now = time.monotonic()
        for periodic in self._periodic:
            if not force and now - periodic.last_run < periodic.interval:
                continue
            periodic.last_run = now
            try:
                periodic.task()
            except Exception:
                logger.exception("periodic task %r failed", periodic.task)

    def run_forever(self, stop: threading.Event, *, poll_interval: float = 2.0) -> None:
        """Poll until `stop` is set. The current job always finishes before returning."""
        self.recover()
        self.run_periodic(force=True)
        last_sweep = time.monotonic()
        while not stop.is_set():
            if self.run_once():
                continue
            if time.monotonic() - last_sweep >= STALE_SWEEP_INTERVAL:
                last_sweep = time.monotonic()
                self.recover(startup=False)
            self.run_periodic()
            stop.wait(poll_interval)

    def _execute(self, job: Job) -> None:
        handler = self._handlers.get(job.kind)
        if handler is None:
            self.service.fail(
                job.id, self.worker_id, f"no handler registered for {job.kind.value}", retry_at=None
            )
            return

        ctx = JobContext(job.id, job.attempt, self.settings, self.session_factory)
        done = threading.Event()
        beat = threading.Thread(
            target=self._heartbeat_loop, args=(job, done), name=f"heartbeat-{job.id}", daemon=True
        )
        beat.start()
        before = availability_snapshot()
        waited = False
        try:
            result = handler(ctx)
        except WaitingJobError as exc:
            waited = True
            self._record_wait(job, exc)
        except RetryableJobError as exc:
            self._record_failure(job, str(exc), retryable=True, code=failure_code_of(exc))
        except JobError as exc:
            if exc.notice:
                logger.warning("job %s (%s) failed: %s", job.id, job.kind.value, exc)
            self._record_failure(
                job, exc.notice or str(exc), retryable=False, code=failure_code_of(exc)
            )
        except KeyboardInterrupt:
            self.service.release(job.id, self.worker_id)
            raise
        except Exception as exc:
            logger.exception("job %s (%s) crashed", job.id, job.kind.value)
            self._record_failure(job, f"{type(exc).__name__}: {exc}", retryable=False)
        else:
            if not self.service.complete(job.id, self.worker_id, result):
                logger.warning("job %s finished but was no longer owned by us", job.id)
        finally:
            done.set()
            beat.join(timeout=5)
        if not waited:
            self._wake_waits(became_available(before))

    def _wake_waits(self, groups: set[str]) -> None:
        """Wake the jobs waiting for a resource this run saw answering again."""
        for group in sorted(groups):
            try:
                woken = self.service.wake_waiting(group)
            except Exception:
                logger.exception("could not wake the jobs waiting for %s", group)
                continue
            if woken:
                logger.info("%s answers again: %d waiting job(s) run now", group, woken)

    def _record_failure(
        self, job: Job, message: str, *, retryable: bool, code: str | None = None
    ) -> None:
        message = sanitize_error(message)
        retry_at = None
        if retryable and job.attempt < job.max_attempts:
            retry_at = utcnow() + self.retry_delay
        if retry_at is not None and wait_marker(job.result) is not None:
            # No longer waiting for anything: the job shows as an ordinary retry (a later wait
            # starts a new one).
            kept = {k: v for k, v in (job.result or {}).items() if k != WAIT_RESULT_KEY}
            self.service.fail(
                job.id, self.worker_id, message, retry_at=retry_at, result=kept or None
            )
            return
        if retry_at is None:
            self._fail_for_good(job, message, code)
            return
        self.service.fail(job.id, self.worker_id, message, retry_at=retry_at)

    def _fail_for_good(self, job: Job, message: str, code: str | None) -> None:
        """Terminal failure. A provider failure keeps its code as `error_code` in the job's
        result; any older code is dropped, so a failed job never shows another failure's code."""
        previous: dict[str, Any] = job.result if isinstance(job.result, dict) else {}
        if code is None and ERROR_CODE_KEY not in previous:
            self.service.fail(job.id, self.worker_id, message, retry_at=None)
            return
        stored = {k: v for k, v in previous.items() if k != ERROR_CODE_KEY}
        if code is not None:
            stored[ERROR_CODE_KEY] = code
        self.service.fail(job.id, self.worker_id, message, retry_at=None, result=stored or None)

    def _record_wait(self, job: Job, exc: WaitingJobError) -> None:
        """Re-queue `job` at `exc.retry_at` (attempt not used), or fail it once the maximum wait
        since its first wait is over. A retry time past that deadline is brought forward to it,
        so the job gets one last try (the owner may have switched accounts meanwhile)."""
        now = utcnow()
        previous: dict[str, Any] = dict(job.result) if isinstance(job.result, dict) else {}
        marker = wait_marker(previous)
        started = _parse_time(marker.get("started_at")) if marker is not None else None
        if started is None or started > now:
            started = now
        deadline = started + self.max_wait
        # One warning when a wait starts; the polls that follow (every few minutes for hours)
        # are logged at debug level.
        first = marker is None or marker.get("reason") != exc.wait_reason
        logger.log(
            logging.WARNING if first else logging.DEBUG,
            "job %s (%s) waits (%s): %s",
            job.id,
            job.kind.value,
            exc.wait_reason,
            sanitize_error(str(exc)),
        )
        if now >= deadline:
            notice = sanitize_error(exc.expired_notice(self.max_wait))
            self._fail_for_good(job, notice, failure_code_of(exc))
            return
        retry_at = exc.retry_at if exc.retry_at.tzinfo else exc.retry_at.replace(tzinfo=UTC)
        run_at = min(max(retry_at, now), deadline)
        previous[WAIT_RESULT_KEY] = {
            "started_at": started.isoformat(),
            "retry_at": run_at.isoformat(),
            "reason": exc.wait_reason,
        }
        if not self.service.defer(
            job.id,
            self.worker_id,
            sanitize_error(exc.notice(run_at, self.local_tz)),
            run_after=run_at,
            result=previous,
        ):
            logger.warning("job %s waited but was no longer owned by us", job.id)

    def _heartbeat_loop(self, job: Job, done: threading.Event) -> None:
        while not done.wait(self.heartbeat_interval):
            try:
                if not self.service.heartbeat(job.id, self.worker_id):
                    return
            except Exception:
                logger.exception("heartbeat failed for job %s", job.id)


def wait_deadline_passed(job: Job, settings: Settings, *, now: datetime | None = None) -> bool:
    """True when `job` has waited out `WaitingJobError`s for `job_max_wait_hours` already: this
    run is its last chance (another wait fails it). Handlers that must not leave work hanging
    (editorial QC) treat it like the last attempt."""
    marker = wait_marker(job.result)
    started = _parse_time(marker.get("started_at")) if marker is not None else None
    if started is None:
        return False
    return (now or utcnow()) >= started + timedelta(hours=settings.job_max_wait_hours)


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _local_zone(settings: Settings) -> tzinfo:
    """The zone staff read clock times in (`schedule_timezone`); this PC's zone as a fallback."""
    try:
        return resolve_timezone(settings.schedule_timezone)
    except ValueError:
        return datetime.now().astimezone().tzinfo or UTC
