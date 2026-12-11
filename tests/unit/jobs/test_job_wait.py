"""`WaitingJobError`: an outside resource (a Claude account being switched, a usage limit) is
unavailable for a while. The runner re-queues the job at the error's `retry_at` WITHOUT using up
an attempt, for at most `job_max_wait_hours` since the first wait; past that the job fails with
the error's plain message."""

import logging
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, tzinfo
from pathlib import Path

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.ai.base import ProviderTimeout
from vian_studio.config import Settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.enums import JobKind, JobStatus
from vian_studio.jobs.runner import WAIT_RESULT_KEY, JobRunner
from vian_studio.jobs.schemas import (
    JobContext,
    JobError,
    RetryableJobError,
    WaitingJobError,
    signal_available,
)
from vian_studio.jobs.service import JobService
from vian_studio.models import Base, Job
from vian_studio.models.base import utcnow


class AccountBusy(WaitingJobError):
    wait_reason = "test_wait"

    def notice(self, run_at: datetime, tz: tzinfo) -> str:
        return f"Đang chờ tài khoản, chạy lại lúc {run_at.astimezone(tz):%H:%M}."

    def expired_notice(self, waited: timedelta) -> str:
        return f"Đã chờ quá {waited.total_seconds() / 3600:g} giờ."


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        data_root=tmp_path / "data",
        database_url=f"sqlite:///{(tmp_path / 'data' / 'test.db').as_posix()}",
    )


@pytest.fixture
def factory(settings: Settings) -> Iterator[sessionmaker[Session]]:
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    yield session_factory(settings, engine=engine)
    engine.dispose()


def _runner(settings: Settings, factory: sessionmaker[Session]) -> JobRunner:
    return JobRunner(
        settings,
        factory,
        worker_id="w-test",
        heartbeat_interval=0.05,
        retry_delay=timedelta(0),
        stale_after=timedelta(0),
    )


def _load(factory: sessionmaker[Session], job_id: uuid.UUID) -> Job:
    with factory() as session:
        job = session.get(Job, job_id)
        assert job is not None
        session.expunge(job)
        return job


def _make_due(factory: sessionmaker[Session], job_id: uuid.UUID) -> None:
    with factory() as session:
        session.execute(
            update(Job).where(Job.id == job_id).values(run_after=utcnow() - timedelta(seconds=1))
        )
        session.commit()


def test_default_max_wait_is_a_day(settings: Settings) -> None:
    assert settings.job_max_wait_hours == 24


def test_a_wait_requeues_at_retry_at_without_using_an_attempt(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    retry_at = utcnow() + timedelta(hours=3)
    seen: list[int] = []

    def handler(ctx: JobContext) -> None:
        seen.append(ctx.attempt)
        raise AccountBusy("limit reached", retry_at=retry_at)

    runner = _runner(settings, factory)
    runner.register(JobKind.CONCEPT_GENERATE, handler)
    job = JobService(factory).enqueue(JobKind.CONCEPT_GENERATE, {}, "k1")
    assert runner.run_pending() == 1
    waiting = _load(factory, job.id)
    assert waiting.status is JobStatus.QUEUED
    assert waiting.attempt == 0  # the run did not count
    assert waiting.run_after == retry_at
    assert waiting.worker_id is None
    assert waiting.last_error is not None and waiting.last_error.startswith(
        "Đang chờ tài khoản, chạy lại lúc "
    )
    marker = (waiting.result or {})[WAIT_RESULT_KEY]
    assert marker["reason"] == "test_wait"
    assert datetime.fromisoformat(marker["started_at"]) <= utcnow()
    assert datetime.fromisoformat(marker["retry_at"]) == retry_at


def test_many_waits_never_exhaust_the_attempts_and_success_clears_the_marker(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    runs: list[int] = []

    def handler(ctx: JobContext) -> dict[str, bool]:
        runs.append(ctx.attempt)
        if len(runs) <= 5:
            raise AccountBusy("still switching", retry_at=utcnow() + timedelta(minutes=3))
        return {"ok": True}

    runner = _runner(settings, factory)
    runner.register(JobKind.CONCEPT_GENERATE, handler)
    job = JobService(factory).enqueue(JobKind.CONCEPT_GENERATE, {}, "k1")
    for _ in range(6):
        _make_due(factory, job.id)
        assert runner.run_pending() == 1
    done = _load(factory, job.id)
    assert done.status is JobStatus.SUCCEEDED, done.last_error
    assert runs == [1, 1, 1, 1, 1, 1]
    assert done.result == {"ok": True}
    assert done.last_error is None


def test_the_first_wait_start_is_kept_across_waits(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    def handler(ctx: JobContext) -> None:
        raise AccountBusy("limit", retry_at=utcnow() + timedelta(minutes=3))

    runner = _runner(settings, factory)
    runner.register(JobKind.CONCEPT_GENERATE, handler)
    job = JobService(factory).enqueue(JobKind.CONCEPT_GENERATE, {}, "k1")
    runner.run_pending()
    first = (_load(factory, job.id).result or {})[WAIT_RESULT_KEY]["started_at"]
    _make_due(factory, job.id)
    runner.run_pending()
    assert (_load(factory, job.id).result or {})[WAIT_RESULT_KEY]["started_at"] == first


def _start_waiting_since(factory: sessionmaker[Session], job_id: uuid.UUID, ago: timedelta) -> None:
    started = utcnow() - ago
    with factory() as session:
        session.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(
                result={
                    WAIT_RESULT_KEY: {
                        "started_at": started.isoformat(),
                        "retry_at": started.isoformat(),
                        "reason": "test_wait",
                    }
                }
            )
        )
        session.commit()


def test_past_the_maximum_wait_the_job_fails_with_a_plain_message(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    def handler(ctx: JobContext) -> None:
        raise AccountBusy("limit", retry_at=utcnow() + timedelta(hours=2))

    runner = _runner(settings, factory)
    runner.register(JobKind.CONCEPT_GENERATE, handler)
    job = JobService(factory).enqueue(JobKind.CONCEPT_GENERATE, {}, "k1")
    _start_waiting_since(factory, job.id, timedelta(hours=24, minutes=1))
    assert runner.run_pending() == 1
    failed = _load(factory, job.id)
    assert failed.status is JobStatus.FAILED
    assert failed.last_error == "Đã chờ quá 24 giờ."
    assert runner.run_pending() == 0


def test_a_retry_time_past_the_maximum_wait_is_brought_forward_to_the_deadline(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    def handler(ctx: JobContext) -> None:
        raise AccountBusy("weekly limit", retry_at=utcnow() + timedelta(days=3))

    runner = _runner(settings, factory)
    runner.register(JobKind.CONCEPT_GENERATE, handler)
    job = JobService(factory).enqueue(JobKind.CONCEPT_GENERATE, {}, "k1")
    _start_waiting_since(factory, job.id, timedelta(hours=20))
    runner.run_pending()
    waiting = _load(factory, job.id)
    assert waiting.status is JobStatus.QUEUED
    assert waiting.run_after is not None
    deadline = utcnow() + timedelta(hours=4)
    assert abs((waiting.run_after - deadline).total_seconds()) < 60


def test_the_maximum_wait_is_a_setting(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        data_root=tmp_path / "data",
        database_url=f"sqlite:///{(tmp_path / 'data' / 'test.db').as_posix()}",
        job_max_wait_hours=1,
    )
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    factory = session_factory(settings, engine=engine)
    try:

        def handler(ctx: JobContext) -> None:
            raise AccountBusy("limit", retry_at=utcnow() + timedelta(minutes=3))

        runner = _runner(settings, factory)
        runner.register(JobKind.CONCEPT_GENERATE, handler)
        job = JobService(factory).enqueue(JobKind.CONCEPT_GENERATE, {}, "k1")
        _start_waiting_since(factory, job.id, timedelta(hours=1, minutes=1))
        runner.run_pending()
        assert _load(factory, job.id).last_error == "Đã chờ quá 1 giờ."
    finally:
        engine.dispose()


def test_ordinary_retryable_errors_still_use_attempts(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    def handler(ctx: JobContext) -> None:
        raise RetryableJobError("network blip")

    runner = _runner(settings, factory)
    runner.register(JobKind.CONCEPT_GENERATE, handler)
    job = JobService(factory).enqueue(JobKind.CONCEPT_GENERATE, {}, "k1")
    assert runner.run_pending() == 3
    final = _load(factory, job.id)
    assert (final.status, final.attempt) == (JobStatus.FAILED, 3)
    assert final.result is None


def test_wait_messages_are_redacted(settings: Settings, factory: sessionmaker[Session]) -> None:
    class Leaky(AccountBusy):
        def notice(self, run_at: datetime, tz: tzinfo) -> str:
            return "token=abcdef123456 chờ chút"

    def handler(ctx: JobContext) -> None:
        raise Leaky("x", retry_at=utcnow() + timedelta(minutes=3))

    runner = _runner(settings, factory)
    runner.register(JobKind.CONCEPT_GENERATE, handler)
    job = JobService(factory).enqueue(JobKind.CONCEPT_GENERATE, {}, "k1")
    runner.run_pending()
    assert "abcdef123456" not in (_load(factory, job.id).last_error or "")


# ---- a wait ends early when the resource answers again ---------------------------------------


class ClaudeBusy(AccountBusy):
    wait_reason = "claude_usage_limit"


def _waiting_job(
    factory: sessionmaker[Session], key: str, reason: str, *, hours: float = 3
) -> uuid.UUID:
    now = utcnow()
    retry_at = now + timedelta(hours=hours)
    with factory() as session:
        job = Job(
            kind=JobKind.CONCEPT_GENERATE,
            status=JobStatus.QUEUED,
            dedupe_key=key,
            payload={},
            run_after=retry_at,
            last_error="Đang chờ.",
            result={
                WAIT_RESULT_KEY: {
                    "started_at": now.isoformat(),
                    "retry_at": retry_at.isoformat(),
                    "reason": reason,
                }
            },
        )
        session.add(job)
        session.commit()
        return job.id


def test_a_job_that_reached_claude_wakes_every_job_waiting_for_claude(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    usage = _waiting_job(factory, "w1", "claude_usage_limit")
    login = _waiting_job(factory, "w2", "claude_login")
    other = _waiting_job(factory, "w3", "test_wait")

    def handler(ctx: JobContext) -> dict[str, bool]:
        signal_available("claude")  # what a successful Claude call does
        return {"ok": True}

    runner = _runner(settings, factory)
    runner.register(JobKind.SOURCE_INDEX, handler)
    JobService(factory).enqueue(JobKind.SOURCE_INDEX, {}, "ok")
    assert runner.run_once()
    now = utcnow()
    for woken in (usage, login):
        job = _load(factory, woken)
        assert job.status is JobStatus.QUEUED and job.run_after is not None
        assert job.run_after <= now
        assert job.attempt == 0
    assert (_load(factory, other).run_after or now) > now + timedelta(hours=2)


def test_another_providers_success_does_not_wake_claude_waits(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    claude = _waiting_job(factory, "w1", "claude_usage_limit")
    codex = _waiting_job(factory, "w2", "codex_usage_limit")

    def handler(ctx: JobContext) -> dict[str, bool]:
        signal_available("codex")  # what a successful Codex call does
        return {"ok": True}

    runner = _runner(settings, factory)
    runner.register(JobKind.SOURCE_INDEX, handler)
    JobService(factory).enqueue(JobKind.SOURCE_INDEX, {}, "ok")
    assert runner.run_once()
    now = utcnow()
    woken = _load(factory, codex)
    assert woken.run_after is not None and woken.run_after <= now
    assert (_load(factory, claude).run_after or now) > now + timedelta(hours=2)


def test_a_job_without_a_claude_success_wakes_nobody(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    usage = _waiting_job(factory, "w1", "claude_usage_limit")
    runner = _runner(settings, factory)
    runner.register(JobKind.SOURCE_INDEX, lambda ctx: {"ok": True})
    JobService(factory).enqueue(JobKind.SOURCE_INDEX, {}, "ok")
    assert runner.run_once()
    assert (_load(factory, usage).run_after or utcnow()) > utcnow() + timedelta(hours=2)


def test_a_job_that_still_waits_does_not_wake_the_others(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    # One call answered, the next one hit the limit: the account is still out of quota.
    usage = _waiting_job(factory, "w1", "claude_usage_limit")

    def handler(ctx: JobContext) -> None:
        signal_available("claude")
        raise ClaudeBusy("limit", retry_at=utcnow() + timedelta(minutes=15))

    runner = _runner(settings, factory)
    runner.register(JobKind.SOURCE_INDEX, handler)
    JobService(factory).enqueue(JobKind.SOURCE_INDEX, {}, "ok")
    assert runner.run_once()
    assert (_load(factory, usage).run_after or utcnow()) > utcnow() + timedelta(hours=2)


def test_wake_waiting_never_touches_a_running_job(factory: sessionmaker[Session]) -> None:
    usage = _waiting_job(factory, "w1", "claude_usage_limit")
    service = JobService(factory)
    claimed = service.claim("w-other")
    assert claimed is None  # not due yet
    with factory() as session:
        session.execute(
            update(Job).where(Job.id == usage).values(status=JobStatus.RUNNING, worker_id="w-x")
        )
        session.commit()
    assert service.wake_waiting("claude") == 0
    assert _load(factory, usage).status is JobStatus.RUNNING


# ---- the waiting marker only describes the latest failure -------------------------------------


def test_an_ordinary_failure_after_a_wait_clears_the_waiting_marker(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    runs: list[int] = []

    def handler(ctx: JobContext) -> None:
        runs.append(ctx.attempt)
        if len(runs) == 1:
            raise AccountBusy("switching", retry_at=utcnow() + timedelta(minutes=3))
        raise RetryableJobError("network blip")

    runner = _runner(settings, factory)
    runner.register(JobKind.CONCEPT_GENERATE, handler)
    job = JobService(factory).enqueue(JobKind.CONCEPT_GENERATE, {}, "k1")
    runner.run_pending()
    assert WAIT_RESULT_KEY in (_load(factory, job.id).result or {})
    _make_due(factory, job.id)
    runner.run_once()
    after = _load(factory, job.id)
    assert after.status is JobStatus.QUEUED
    assert after.last_error == "network blip"
    assert WAIT_RESULT_KEY not in (after.result or {})


# ---- logs: one warning per wait, then quiet --------------------------------------------------


def test_a_wait_is_logged_as_a_warning_once_then_at_debug(
    settings: Settings, factory: sessionmaker[Session], caplog: pytest.LogCaptureFixture
) -> None:
    def handler(ctx: JobContext) -> None:
        raise AccountBusy("not logged in", retry_at=utcnow() + timedelta(minutes=3))

    runner = _runner(settings, factory)
    runner.register(JobKind.CONCEPT_GENERATE, handler)
    job = JobService(factory).enqueue(JobKind.CONCEPT_GENERATE, {}, "k1")
    caplog.set_level(logging.DEBUG, logger="vian_studio.jobs.runner")
    for _ in range(3):
        _make_due(factory, job.id)
        runner.run_once()
    waits = [r for r in caplog.records if "waits" in r.getMessage()]
    assert [r.levelno for r in waits] == [logging.WARNING, logging.DEBUG, logging.DEBUG]


# ---- the code of a provider failure that ends the job (error_code) -------------------------


def test_a_provider_failure_that_ends_the_job_keeps_its_code(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    def handler(ctx: JobContext) -> None:
        raise ProviderTimeout("Claude không trả lời kịp.")

    runner = _runner(settings, factory)
    runner.register(JobKind.CONCEPT_GENERATE, handler)
    job = JobService(factory).enqueue(JobKind.CONCEPT_GENERATE, {}, "k-timeout")
    runner.run_pending()  # retried until the attempts run out
    failed = _load(factory, job.id)
    assert failed.status is JobStatus.FAILED
    assert failed.result == {"error_code": "ai_timeout"}


def test_a_plain_failure_stores_no_code(settings: Settings, factory: sessionmaker[Session]) -> None:
    def handler(ctx: JobContext) -> None:
        raise JobError("", notice="Thiếu dữ liệu để làm tiếp.")

    runner = _runner(settings, factory)
    runner.register(JobKind.CONCEPT_GENERATE, handler)
    job = JobService(factory).enqueue(JobKind.CONCEPT_GENERATE, {}, "k-plain")
    runner.run_pending()
    failed = _load(factory, job.id)
    assert failed.status is JobStatus.FAILED
    assert "error_code" not in (failed.result or {})


def test_a_retry_still_to_come_stores_no_code(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    def handler(ctx: JobContext) -> None:
        raise ProviderTimeout("Codex trả lời quá lâu.")

    runner = _runner(settings, factory)
    runner.register(JobKind.CONCEPT_GENERATE, handler)
    job = JobService(factory).enqueue(JobKind.CONCEPT_GENERATE, {}, "k-retry")
    assert runner.run_once() is True
    queued = _load(factory, job.id)
    assert queued.status is JobStatus.QUEUED
    assert "error_code" not in (queued.result or {})


def test_provider_errors_carry_the_code_of_their_kind() -> None:
    from vian_studio.ai import agy_cli, claude_cli, codex_cli

    assert claude_cli.ClaudeUsageLimitError.failure_code == "ai_usage_limit"
    assert claude_cli.ClaudeNotLoggedInError.failure_code == "ai_login"
    assert claude_cli.ClaudeTimeoutError.failure_code == "ai_timeout"
    assert claude_cli.ClaudeProcessError.failure_code == "ai_other"
    assert codex_cli.CodexUsageLimitError.failure_code == "ai_usage_limit"
    assert codex_cli.CodexTimeoutError.failure_code == "ai_timeout"
    assert agy_cli.AgyNotLoggedInError.failure_code == "ai_login"
    assert agy_cli.AgyTimeoutError.failure_code == "ai_timeout"
    assert agy_cli.AgyCliMissingError.failure_code == "ai_other"
