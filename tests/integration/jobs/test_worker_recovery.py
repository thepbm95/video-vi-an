"""Crash/restart recovery against a file SQLite database."""

import socket
import subprocess
import sys
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psutil
import pytest
from sqlalchemy import Column, MetaData, String, Table, Uuid, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from vian_studio import worker
from vian_studio.config import Settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.enums import JobKind, JobStatus
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.schemas import JobContext, RetryableJobError
from vian_studio.jobs.service import JobService
from vian_studio.models import Base, Job

# Test-only "artifact" table on its own MetaData (does not touch the app schema). It has no
# unique constraint on purpose: only the handler's get-or-create keeps it to one row.
_test_metadata = MetaData()
artifacts = Table(
    "test_artifacts",
    _test_metadata,
    Column("id", Uuid(), primary_key=True, default=uuid.uuid4),
    Column("job_id", Uuid(), nullable=False),
    Column("path", String(255), nullable=False),
)


class SimulatedCrash(BaseException):
    """Escapes the runner like a killed process: no failure bookkeeping happens."""


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        data_root=tmp_path / "data",
        database_url=f"sqlite:///{(tmp_path / 'data' / 'recovery.db').as_posix()}",
    )


@pytest.fixture
def factory(settings: Settings) -> Iterator[sessionmaker[Session]]:
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    _test_metadata.create_all(engine)
    yield session_factory(settings, engine=engine)
    engine.dispose()


def _new_runner(settings: Settings, factory: sessionmaker[Session]) -> JobRunner:
    return JobRunner(
        settings,
        factory,
        worker_id=f"w-{uuid.uuid4().hex[:6]}",
        heartbeat_interval=0.05,
        retry_delay=timedelta(0),
        stale_after=timedelta(0),
    )


def _write_artifact_idempotently(ctx: JobContext) -> None:
    """Get-or-create by natural key (job_id): the pattern every later handler follows."""
    with ctx.session_factory.begin() as session:
        exists = session.execute(
            select(artifacts.c.id).where(artifacts.c.job_id == ctx.job_id)
        ).first()
        if exists is None:
            session.execute(artifacts.insert().values(job_id=ctx.job_id, path="out/clip.mp4"))


def _artifact_count(factory: sessionmaker[Session]) -> int:
    with factory() as session:
        return session.execute(select(func.count()).select_from(artifacts)).scalar_one()


def test_handler_raising_after_write_retries_without_duplicate_artifact(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    def handler(ctx: JobContext) -> None:
        _write_artifact_idempotently(ctx)
        if ctx.attempt == 1:
            raise RetryableJobError("interrupted after writing artifact")

    job = JobService(factory).enqueue(JobKind.RENDER_PREVIEW, {}, "render:1")

    first = _new_runner(settings, factory)
    first.register(JobKind.RENDER_PREVIEW, handler)
    assert first.run_once() is True
    assert _artifact_count(factory) == 1
    with factory() as session:
        queued = session.get(Job, job.id)
        assert queued is not None and queued.status is JobStatus.QUEUED

    restarted = _new_runner(settings, factory)  # "restart runner"
    restarted.register(JobKind.RENDER_PREVIEW, handler)
    restarted.recover()
    restarted.run_pending()

    assert _artifact_count(factory) == 1
    with factory() as session:
        final = session.get(Job, job.id)
        assert final is not None
        assert (final.status, final.attempt) == (JobStatus.SUCCEEDED, 2)


def test_process_crash_after_write_is_recovered_on_restart(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    def handler(ctx: JobContext) -> None:
        _write_artifact_idempotently(ctx)
        if ctx.attempt == 1:
            raise SimulatedCrash

    job = JobService(factory).enqueue(JobKind.RENDER_PREVIEW, {}, "render:1")
    crashed = _new_runner(settings, factory)
    crashed.register(JobKind.RENDER_PREVIEW, handler)
    with pytest.raises(SimulatedCrash):
        crashed.run_once()
    with factory() as session:
        stuck = session.get(Job, job.id)
        assert stuck is not None and stuck.status is JobStatus.RUNNING

    restarted = _new_runner(settings, factory)
    restarted.register(JobKind.RENDER_PREVIEW, handler)
    assert restarted.recover() == 1
    restarted.run_pending()

    assert _artifact_count(factory) == 1
    with factory() as session:
        final = session.get(Job, job.id)
        assert final is not None
        assert (final.status, final.attempt) == (JobStatus.SUCCEEDED, 2)


def test_worker_once_recovers_and_drains_queue(
    settings: Settings, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[int] = []

    def register(runner: JobRunner) -> None:
        runner.register(JobKind.CLEANUP, lambda ctx: ran.append(ctx.attempt))

    monkeypatch.setattr(worker, "register_handlers", register)
    monkeypatch.setattr(worker, "get_settings", lambda: settings)
    job = JobService(factory).enqueue(JobKind.CLEANUP, {}, "c1")

    assert worker.main(["--once"]) == 0

    assert ran == [1]
    with factory() as session:
        done = session.get(Job, job.id)
        assert done is not None and done.status is JobStatus.SUCCEEDED


# ------------------------------------------- startup recovery with DEFAULT stale_after


def _dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait(timeout=30)
    return proc.pid


@pytest.fixture
def live_process() -> Iterator[psutil.Process]:
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        yield psutil.Process(proc.pid)
    finally:
        proc.kill()
        proc.wait(timeout=30)


def _default_runner(settings: Settings, factory: sessionmaker[Session]) -> JobRunner:
    return JobRunner(settings, factory, worker_id="host-new:1", retry_delay=timedelta(0))


def test_startup_requeues_job_of_dead_local_pid_despite_fresh_heartbeat(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    service = JobService(factory)
    queued = service.enqueue(JobKind.RENDER_PREVIEW, {}, "render:1")
    claimed = service.claim(f"{socket.gethostname()}:{_dead_pid()}")
    assert claimed is not None and claimed.id == queued.id

    runner = _default_runner(settings, factory)  # default stale_after
    ran: list[int] = []
    runner.register(JobKind.RENDER_PREVIEW, lambda ctx: ran.append(ctx.attempt))
    assert runner.recover() == 1

    # dedupe still points at the very same (now queued) row: no duplicate job appears
    again = service.enqueue(JobKind.RENDER_PREVIEW, {}, "render:1")
    assert again.id == queued.id and again.status is JobStatus.QUEUED
    runner.run_pending()
    assert ran == [2]
    with factory() as session:
        rows = session.execute(select(Job).where(Job.dedupe_key == "render:1")).scalars().all()
        assert [(r.id, r.status) for r in rows] == [(queued.id, JobStatus.SUCCEEDED)]


def test_worker_once_recovers_dead_pid_job_with_default_settings(
    settings: Settings, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[int] = []
    monkeypatch.setattr(
        worker,
        "register_handlers",
        lambda runner: runner.register(JobKind.CLEANUP, lambda ctx: ran.append(ctx.attempt)),
    )
    monkeypatch.setattr(worker, "get_settings", lambda: settings)
    service = JobService(factory)
    job = service.enqueue(JobKind.CLEANUP, {}, "c1")
    assert service.claim(f"{socket.gethostname()}:{_dead_pid()}") is not None

    assert worker.main(["--once"]) == 0

    assert ran == [2]
    with factory() as session:
        done = session.get(Job, job.id)
        assert done is not None and done.status is JobStatus.SUCCEEDED


def test_startup_keeps_job_of_live_pid_with_fresh_heartbeat(
    settings: Settings, factory: sessionmaker[Session], live_process: psutil.Process
) -> None:
    service = JobService(factory)
    job = service.enqueue(JobKind.RENDER_PREVIEW, {}, "render:1")
    assert service.claim(f"{socket.gethostname()}:{live_process.pid}") is not None
    runner = _default_runner(settings, factory)
    assert runner.recover() == 0
    with factory() as session:
        still = session.get(Job, job.id)
        assert still is not None and still.status is JobStatus.RUNNING


def test_startup_keeps_job_of_other_host_with_fresh_heartbeat(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    service = JobService(factory)
    job = service.enqueue(JobKind.RENDER_PREVIEW, {}, "render:1")
    assert service.claim(f"some-other-host:{_dead_pid()}") is not None
    assert _default_runner(settings, factory).recover() == 0
    with factory() as session:
        still = session.get(Job, job.id)
        assert still is not None and still.status is JobStatus.RUNNING


def test_startup_requeues_when_pid_was_reused_by_newer_process(
    settings: Settings, factory: sessionmaker[Session], live_process: psutil.Process
) -> None:
    service = JobService(factory)
    job = service.enqueue(JobKind.RENDER_PREVIEW, {}, "render:1")
    assert service.claim(f"{socket.gethostname()}:{live_process.pid}") is not None
    # the job was locked before the process that now owns this pid even started
    long_ago = datetime.fromtimestamp(live_process.create_time(), UTC) - timedelta(hours=1)
    with factory.begin() as session:
        session.execute(update(Job).where(Job.id == job.id).values(locked_at=long_ago))
    assert _default_runner(settings, factory).recover() == 1
    with factory() as session:
        recovered = session.get(Job, job.id)
        assert recovered is not None
        assert (recovered.status, recovered.attempt) == (JobStatus.QUEUED, 1)
        assert recovered.worker_id is None


def test_startup_fails_dead_owner_job_with_exhausted_attempts(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    service = JobService(factory)
    job = service.enqueue(JobKind.RENDER_PREVIEW, {}, "render:1")
    with factory.begin() as session:
        session.execute(update(Job).where(Job.id == job.id).values(attempt=2))
    assert service.claim(f"{socket.gethostname()}:{_dead_pid()}") is not None  # attempt 3 of 3
    assert _default_runner(settings, factory).recover() == 1
    with factory() as session:
        final = session.get(Job, job.id)
        assert final is not None
        assert (final.status, final.attempt) == (JobStatus.FAILED, 3)
        assert final.finished_at is not None


def test_periodic_sweep_keeps_heartbeat_rule_for_dead_pid(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    service = JobService(factory)
    job = service.enqueue(JobKind.RENDER_PREVIEW, {}, "render:1")
    assert service.claim(f"{socket.gethostname()}:{_dead_pid()}") is not None
    assert _default_runner(settings, factory).recover(startup=False) == 0
    with factory() as session:
        still = session.get(Job, job.id)
        assert still is not None and still.status is JobStatus.RUNNING
