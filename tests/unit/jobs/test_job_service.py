import threading
import uuid
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.enums import JobKind, JobStatus
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.schemas import JobContext, JobError, RetryableJobError
from vian_studio.jobs.service import JobService
from vian_studio.models import Base, Job
from vian_studio.models.base import utcnow
from vian_studio.repositories import JobRepository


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


@pytest.fixture
def service(factory: sessionmaker[Session]) -> JobService:
    return JobService(factory)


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


# ---------------------------------------------------------------- enqueue


def test_enqueue_creates_queued_job(service: JobService) -> None:
    job = service.enqueue(JobKind.SOURCE_SYNC, {"a": 1}, "k1", priority=7)
    assert job.status is JobStatus.QUEUED
    assert (job.payload, job.priority, job.attempt, job.max_attempts) == ({"a": 1}, 7, 0, 3)


def test_enqueue_same_active_dedupe_key_returns_existing_job(service: JobService) -> None:
    first = service.enqueue(JobKind.SOURCE_SYNC, {"a": 1}, "k1")
    second = service.enqueue(JobKind.SOURCE_SYNC, {"a": 2}, "k1")
    assert second.id == first.id
    assert second.payload == {"a": 1}
    claimed = service.claim("w1")
    assert claimed is not None and claimed.id == first.id
    # still deduped while running
    assert service.enqueue(JobKind.SOURCE_SYNC, {}, "k1").id == first.id


def test_enqueue_dedupe_is_per_kind(service: JobService) -> None:
    a = service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    b = service.enqueue(JobKind.BRAND_SYNC, {}, "k1")
    assert a.id != b.id


def test_enqueue_after_terminal_job_creates_new_job(service: JobService) -> None:
    first = service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    claimed = service.claim("w1")
    assert claimed is not None
    service.complete(claimed.id, "w1", {"ok": True})
    second = service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    assert second.id != first.id
    assert second.status is JobStatus.QUEUED


def test_enqueue_dedupe_race_returns_existing_job(
    service: JobService, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    existing = service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    real = JobRepository.find_active
    calls = {"n": 0}

    def blind_first_lookup(self: JobRepository, kind: JobKind, dedupe_key: str) -> Job | None:
        calls["n"] += 1
        return None if calls["n"] == 1 else real(self, kind, dedupe_key)

    monkeypatch.setattr(JobRepository, "find_active", blind_first_lookup)
    again = service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    assert again.id == existing.id
    assert calls["n"] == 2
    with factory() as session:
        assert len(JobRepository(session).list()) == 1


# ------------------------------------------------------------------ claim


def test_claim_returns_none_when_empty(service: JobService) -> None:
    assert service.claim("w1") is None


def test_claim_marks_running_and_records_lock_fields(service: JobService) -> None:
    queued = service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    job = service.claim("w1")
    assert job is not None and job.id == queued.id
    assert job.status is JobStatus.RUNNING
    assert job.worker_id == "w1"
    assert job.attempt == 1
    assert job.locked_at is not None and job.heartbeat_at is not None
    assert job.started_at is not None
    assert service.claim("w2") is None


def test_claim_lower_priority_number_first_then_oldest(service: JobService) -> None:
    low = service.enqueue(JobKind.SOURCE_SYNC, {}, "low", priority=200)
    first = service.enqueue(JobKind.SOURCE_SYNC, {}, "first", priority=10)
    second = service.enqueue(JobKind.SOURCE_SYNC, {}, "second", priority=10)
    order = [service.claim("w") for _ in range(3)]
    assert [j.id for j in order if j] == [first.id, second.id, low.id]


def test_claim_skips_jobs_not_yet_due(service: JobService, factory: sessionmaker[Session]) -> None:
    job = service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    with factory.begin() as session:
        session.execute(
            update(Job).where(Job.id == job.id).values(run_after=utcnow() + timedelta(hours=1))
        )
    assert service.claim("w1") is None
    with factory.begin() as session:
        session.execute(
            update(Job).where(Job.id == job.id).values(run_after=utcnow() - timedelta(seconds=1))
        )
    assert service.claim("w1") is not None


def test_claim_is_atomic_for_two_concurrent_claimers(service: JobService) -> None:
    service.enqueue(JobKind.SOURCE_SYNC, {}, "only-one")
    barrier = threading.Barrier(2)
    results: list[Job | None] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def claimer(name: str) -> None:
        try:
            barrier.wait(timeout=10)
            got = service.claim(name)
            with lock:
                results.append(got)
        except BaseException as exc:
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=claimer, args=(f"w{i}",)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors
    assert len([r for r in results if r is not None]) == 1


def test_many_concurrent_claimers_never_double_claim(service: JobService) -> None:
    total = 12
    ids = {service.enqueue(JobKind.SOURCE_SYNC, {}, f"k{i}").id for i in range(total)}
    barrier = threading.Barrier(3)
    claimed: list[uuid.UUID] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def claimer(name: str) -> None:
        try:
            barrier.wait(timeout=10)
            while (job := service.claim(name)) is not None:
                with lock:
                    claimed.append(job.id)
        except BaseException as exc:
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=claimer, args=(f"w{i}",)) for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors
    assert len(claimed) == total
    assert set(claimed) == ids


# ------------------------------------------------ heartbeat / stale recovery


def test_heartbeat_updates_only_for_owner(
    service: JobService, factory: sessionmaker[Session]
) -> None:
    service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    job = service.claim("w1")
    assert job is not None and job.heartbeat_at is not None
    assert service.heartbeat(job.id, "other") is False
    assert service.heartbeat(job.id, "w1") is True
    beat = _load(factory, job.id).heartbeat_at
    assert beat is not None and beat >= job.heartbeat_at


def test_recover_stale_requeues_only_stale_running_jobs(
    service: JobService, factory: sessionmaker[Session]
) -> None:
    stale = service.enqueue(JobKind.SOURCE_SYNC, {}, "stale")
    fresh = service.enqueue(JobKind.SOURCE_SYNC, {}, "fresh")
    claimed = [service.claim("w1"), service.claim("w1")]
    assert all(claimed)
    old = utcnow() - timedelta(minutes=10)
    with factory.begin() as session:
        session.execute(update(Job).where(Job.id == stale.id).values(heartbeat_at=old))
    assert service.recover_stale(timedelta(minutes=2)) == 1
    recovered = _load(factory, stale.id)
    assert recovered.status is JobStatus.QUEUED
    assert recovered.worker_id is None and recovered.locked_at is None
    assert recovered.heartbeat_at is None
    assert "stale" in (recovered.last_error or "")
    assert _load(factory, fresh.id).status is JobStatus.RUNNING
    again = service.claim("w2")
    assert again is not None and again.id == stale.id and again.attempt == 2


def test_recover_stale_fails_job_whose_attempts_are_exhausted(
    service: JobService, factory: sessionmaker[Session]
) -> None:
    job = service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    with factory.begin() as session:
        session.execute(update(Job).where(Job.id == job.id).values(attempt=2))
    assert service.claim("w1") is not None  # attempt -> 3 == max_attempts
    assert service.recover_stale(timedelta(0)) == 1
    final = _load(factory, job.id)
    assert final.status is JobStatus.FAILED
    assert final.finished_at is not None


# --------------------------------------------------- complete / fail fencing


def test_complete_and_fail_require_ownership(
    service: JobService, factory: sessionmaker[Session]
) -> None:
    service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    job = service.claim("w1")
    assert job is not None
    assert service.complete(job.id, "intruder", None) is False
    assert service.fail(job.id, "intruder", "x", retry_at=None) is False
    assert _load(factory, job.id).status is JobStatus.RUNNING
    assert service.complete(job.id, "w1", {"n": 1}) is True
    done = _load(factory, job.id)
    assert (done.status, done.result) == (JobStatus.SUCCEEDED, {"n": 1})
    assert done.finished_at is not None and done.worker_id is None


# ------------------------------------------------------------------ runner


def test_runner_runs_handler_with_context_and_marks_succeeded(
    settings: Settings, factory: sessionmaker[Session], service: JobService
) -> None:
    seen: list[JobContext] = []

    def handler(ctx: JobContext) -> dict[str, int]:
        seen.append(ctx)
        return {"done": 1}

    runner = _runner(settings, factory)
    runner.register(JobKind.SOURCE_SYNC, handler)
    queued = service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    assert runner.run_pending() == 1
    ctx = seen[0]
    assert (ctx.job_id, ctx.attempt, ctx.settings, ctx.session_factory) == (
        queued.id,
        1,
        settings,
        factory,
    )
    done = _load(factory, queued.id)
    assert (done.status, done.result) == (JobStatus.SUCCEEDED, {"done": 1})


def test_runner_register_twice_for_kind_is_rejected(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    runner = _runner(settings, factory)
    runner.register(JobKind.SOURCE_SYNC, lambda ctx: None)
    with pytest.raises(ValueError):
        runner.register(JobKind.SOURCE_SYNC, lambda ctx: None)


def test_transient_failure_retries_at_most_twice(
    settings: Settings, factory: sessionmaker[Session], service: JobService
) -> None:
    attempts: list[int] = []

    def flaky(ctx: JobContext) -> None:
        attempts.append(ctx.attempt)
        raise RetryableJobError("network blip")

    runner = _runner(settings, factory)
    runner.register(JobKind.SOURCE_SYNC, flaky)
    queued = service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    assert runner.run_pending() == 3
    assert attempts == [1, 2, 3]
    final = _load(factory, queued.id)
    assert final.status is JobStatus.FAILED
    assert final.attempt == 3
    assert "network blip" in (final.last_error or "")
    assert runner.run_pending() == 0


def test_retryable_failure_then_success(
    settings: Settings, factory: sessionmaker[Session], service: JobService
) -> None:
    def handler(ctx: JobContext) -> None:
        if ctx.attempt == 1:
            raise RetryableJobError("once")

    runner = _runner(settings, factory)
    runner.register(JobKind.SOURCE_SYNC, handler)
    queued = service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    runner.run_pending()
    final = _load(factory, queued.id)
    assert (final.status, final.attempt) == (JobStatus.SUCCEEDED, 2)


def test_retry_is_delayed_by_run_after(
    settings: Settings, factory: sessionmaker[Session], service: JobService
) -> None:
    def handler(ctx: JobContext) -> None:
        raise RetryableJobError("later")

    runner = JobRunner(settings, factory, worker_id="w", retry_delay=timedelta(hours=1))
    runner.register(JobKind.SOURCE_SYNC, handler)
    queued = service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    assert runner.run_pending() == 1
    waiting = _load(factory, queued.id)
    assert waiting.status is JobStatus.QUEUED
    assert waiting.run_after is not None and waiting.run_after > utcnow()
    assert waiting.worker_id is None


@pytest.mark.parametrize("exc", [JobError("bad input"), RuntimeError("bug")])
def test_terminal_and_unexpected_errors_fail_without_retry(
    settings: Settings,
    factory: sessionmaker[Session],
    service: JobService,
    exc: Exception,
) -> None:
    calls = {"n": 0}

    def handler(ctx: JobContext) -> None:
        calls["n"] += 1
        raise exc

    runner = _runner(settings, factory)
    runner.register(JobKind.SOURCE_SYNC, handler)
    queued = service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    runner.run_pending()
    final = _load(factory, queued.id)
    assert calls["n"] == 1
    assert final.status is JobStatus.FAILED
    assert str(exc) in (final.last_error or "")


def test_job_without_handler_fails_terminally(
    settings: Settings, factory: sessionmaker[Session], service: JobService
) -> None:
    runner = _runner(settings, factory)
    queued = service.enqueue(JobKind.EXPORT, {}, "k1")
    runner.run_pending()
    final = _load(factory, queued.id)
    assert final.status is JobStatus.FAILED
    assert "no handler" in (final.last_error or "")


def test_runner_heartbeats_while_handler_runs(
    settings: Settings, factory: sessionmaker[Session], service: JobService
) -> None:
    beats: list[object] = []

    def handler(ctx: JobContext) -> None:
        start = _load(factory, ctx.job_id).heartbeat_at
        pause = threading.Event()
        for _ in range(200):
            now = _load(factory, ctx.job_id).heartbeat_at
            if now != start:
                beats.append(now)
                return
            pause.wait(0.05)

    runner = _runner(settings, factory)
    runner.register(JobKind.SOURCE_SYNC, handler)
    service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    runner.run_pending()
    assert beats, "heartbeat thread never advanced heartbeat_at"


def test_run_forever_stops_gracefully_after_current_job(
    settings: Settings, factory: sessionmaker[Session], service: JobService
) -> None:
    stop = threading.Event()

    def handler(ctx: JobContext) -> None:
        stop.set()

    runner = _runner(settings, factory)
    runner.register(JobKind.SOURCE_SYNC, handler)
    first = service.enqueue(JobKind.SOURCE_SYNC, {}, "a")
    second = service.enqueue(JobKind.SOURCE_SYNC, {}, "b")
    runner.run_forever(stop, poll_interval=0.01)
    assert _load(factory, first.id).status is JobStatus.SUCCEEDED
    assert _load(factory, second.id).status is JobStatus.QUEUED


def test_keyboard_interrupt_in_handler_requeues_job_and_propagates(
    settings: Settings, factory: sessionmaker[Session], service: JobService
) -> None:
    def handler(ctx: JobContext) -> None:
        raise KeyboardInterrupt

    runner = _runner(settings, factory)
    runner.register(JobKind.SOURCE_SYNC, handler)
    queued = service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    with pytest.raises(KeyboardInterrupt):
        runner.run_pending()
    job = _load(factory, queued.id)
    assert (job.status, job.attempt, job.worker_id) == (JobStatus.QUEUED, 0, None)


# ------------------------------------------------------- error redaction


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        ("auth failed with sk-ant-DUMMY_abc123DEF456", "DUMMY_abc123DEF456"),
        ("401 for Authorization: Bearer eyJDUMMYhdr.payload.sig", "eyJDUMMYhdr"),
        ("bad request api_key=DUMMY_hunter2 retry", "DUMMY_hunter2"),
        ("token: s3cr3tvalue123 rejected", "s3cr3tvalue123"),
        ('call failed api_key="DUMMY_hunter2" now', "DUMMY_hunter2"),
        ("call failed token='abc123secret' now", "abc123secret"),
        ('payload {"api_key": "abc123secret", "n": 1}', "abc123secret"),
        ("payload {'token': 'abc123secret', 'n': 1}", "abc123secret"),
        ("payload {'api_key': 'abc 123 secret'}", "abc 123 secret"),
        ("GET https://api.example.com/v1/x?user=bob&sig=abcdef123456 failed", "abcdef123456"),
    ],
)
def test_failure_message_is_redacted_before_storage(
    settings: Settings,
    factory: sessionmaker[Session],
    service: JobService,
    raw: str,
    secret: str,
) -> None:
    def handler(ctx: JobContext) -> None:
        raise JobError(raw)

    runner = _runner(settings, factory)
    runner.register(JobKind.SOURCE_SYNC, handler)
    queued = service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    runner.run_pending()
    error = _load(factory, queued.id).last_error or ""
    assert secret not in error
    assert "***" in error


def test_redaction_happens_before_truncation() -> None:
    from vian_studio.jobs.runner import sanitize_error

    text = "x" * 1990 + " api_key=" + "A" * 50
    out = sanitize_error(text)
    assert "AAAA" not in out
    assert len(out) <= 2000


def test_default_stale_after_is_a_small_multiple_of_heartbeat(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    runner = JobRunner(settings, factory, heartbeat_interval=4.0)
    assert runner.stale_after == timedelta(seconds=12)


# ------------------------------------------- recovery fenced on observed owner


def test_requeue_is_fenced_on_the_observed_owner(
    service: JobService, factory: sessionmaker[Session]
) -> None:
    """A re-claim between observing a dead owner and the requeue must not be undone."""
    service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    job = service.claim("dead-owner")
    assert job is not None
    observed = service.observe_dead_owners(lambda worker_id, locked_at: worker_id == "dead-owner")
    assert [o.job_id for o in observed] == [job.id]

    # worker B recovers and re-claims the job (live owner, new lock) before our UPDATE lands
    assert service.recover_stale(timedelta(0)) == 1
    reclaimed = service.claim("live-owner")
    assert reclaimed is not None and reclaimed.id == job.id

    assert service.requeue_stale(timedelta(hours=1), observed) == 0
    after = _load(factory, job.id)
    assert (after.status, after.worker_id, after.attempt) == (JobStatus.RUNNING, "live-owner", 2)


def test_requeue_applies_when_observation_is_still_current(service: JobService) -> None:
    service.enqueue(JobKind.SOURCE_SYNC, {}, "k1")
    assert service.claim("dead-owner") is not None
    observed = service.observe_dead_owners(lambda worker_id, locked_at: True)
    assert service.requeue_stale(timedelta(hours=1), observed) == 1


def test_jobs_enqueued_in_the_same_clock_tick_are_claimed_in_enqueue_order(
    service: JobService, factory: sessionmaker[Session]
) -> None:
    """Windows' clock is coarse: equal created_at must not fall back to random UUID order."""
    jobs = [service.enqueue(JobKind.SOURCE_SYNC, {}, f"tick-{n}") for n in range(25)]
    tick = utcnow()
    with factory.begin() as session:  # a frozen clock: every job was created at the same instant
        session.execute(update(Job).values(created_at=tick))
    claimed = [service.claim("w") for _ in jobs]
    assert [j.id for j in claimed if j] == [j.id for j in jobs]
