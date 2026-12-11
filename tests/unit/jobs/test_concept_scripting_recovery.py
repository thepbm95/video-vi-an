"""An idea is SCRIPTING while the concept job that holds it runs or will run again. The job puts
its ideas back only when it ends for good (FAILED or CANCELLED); a retry, a wait or a requeue keeps
them, and the next run of the same job continues them (planning/scripting.py)."""

import uuid
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.enums import ConceptStatus, ContentPillar, JobKind, JobStatus
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.schemas import JobContext, JobError, RetryableJobError
from vian_studio.jobs.service import JobService
from vian_studio.models import Base, Concept, Job
from vian_studio.models.base import utcnow
from vian_studio.planning.scripting import (
    SCRIPTING_FROM_KEY,
    SCRIPTING_JOB_KEY,
    begin_scripting,
    effective_status,
    leave_scripting,
    running_job,
)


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


def _idea(factory: sessionmaker[Session], status: ConceptStatus) -> uuid.UUID:
    with factory() as session:
        concept = Concept(
            pillar=ContentPillar.FOOD_CRAVING,
            prompt_version="test",
            summary="Ý tưởng thử",
            data={},
            status=status,
        )
        session.add(concept)
        session.commit()
        return concept.id


def _hold(
    factory: sessionmaker[Session],
    concept_ids: list[uuid.UUID],
    job_id: uuid.UUID,
    before: ConceptStatus,
) -> None:
    """What the worker does when the job starts scripting these ideas (the real helpers)."""
    with running_job(job_id):
        with factory.begin() as session:
            for concept_id in concept_ids:
                concept = session.get(Concept, concept_id)
                assert concept is not None
                begin_scripting(concept, before)


def _enqueue_script(service: JobService, concept_id: uuid.UUID) -> Job:
    return service.enqueue(
        JobKind.CONCEPT_GENERATE, {"concept_id": str(concept_id)}, f"script:{concept_id}"
    )


def _concept(factory: sessionmaker[Session], concept_id: uuid.UUID) -> Concept:
    with factory() as session:
        concept = session.get(Concept, concept_id)
        assert concept is not None
        session.expunge(concept)
        return concept


def _job(factory: sessionmaker[Session], job_id: uuid.UUID) -> Job:
    with factory() as session:
        job = session.get(Job, job_id)
        assert job is not None
        session.expunge(job)
        return job


def _assert_not_scripting_keys(concept: Concept) -> None:
    assert SCRIPTING_FROM_KEY not in (concept.data or {})
    assert SCRIPTING_JOB_KEY not in (concept.data or {})


# ----------------------------------------------------------- the job ends for good


def test_failed_job_puts_its_idea_back(service: JobService, factory: sessionmaker[Session]) -> None:
    concept_id = _idea(factory, ConceptStatus.PROPOSED)
    queued = _enqueue_script(service, concept_id)
    claimed = service.claim("w1")
    assert claimed is not None and claimed.id == queued.id
    _hold(factory, [concept_id], queued.id, ConceptStatus.PROPOSED)

    assert service.fail(claimed.id, "w1", "AI hết hạn mức", retry_at=None)

    assert _job(factory, queued.id).status is JobStatus.FAILED
    restored = _concept(factory, concept_id)
    assert restored.status is ConceptStatus.PROPOSED
    _assert_not_scripting_keys(restored)


def test_orphaned_job_out_of_attempts_puts_its_idea_back(
    service: JobService, factory: sessionmaker[Session]
) -> None:
    concept_id = _idea(factory, ConceptStatus.SHORTLISTED)
    queued = _enqueue_script(service, concept_id)
    with factory.begin() as session:
        session.execute(update(Job).where(Job.id == queued.id).values(attempt=2))
    assert service.claim("w1") is not None  # attempt 3 == max_attempts
    _hold(factory, [concept_id], queued.id, ConceptStatus.SHORTLISTED)

    assert service.recover_stale(timedelta(0)) == 1

    final = _job(factory, queued.id)
    assert final.status is JobStatus.FAILED
    assert final.last_error and "stale" not in final.last_error
    assert _concept(factory, concept_id).status is ConceptStatus.SHORTLISTED


def test_a_batch_job_puts_back_every_idea_it_holds_and_only_those(
    service: JobService, factory: sessionmaker[Session]
) -> None:
    proposed = _idea(factory, ConceptStatus.PROPOSED)
    shortlisted = _idea(factory, ConceptStatus.SHORTLISTED)
    other_job_idea = _idea(factory, ConceptStatus.PROPOSED)
    batch = service.enqueue(JobKind.CONCEPT_GENERATE, {"pillar": "food_craving"}, "batch:1")
    other = service.enqueue(JobKind.CONCEPT_GENERATE, {"pillar": "brand_story"}, "batch:2")
    claimed = service.claim("w1")
    assert claimed is not None and claimed.id == batch.id
    _hold(factory, [proposed, shortlisted], batch.id, ConceptStatus.PROPOSED)
    _hold(factory, [other_job_idea], other.id, ConceptStatus.PROPOSED)

    assert service.fail(batch.id, "w1", "boom", retry_at=None)

    assert _concept(factory, proposed).status is ConceptStatus.PROPOSED
    assert _concept(factory, shortlisted).status is ConceptStatus.PROPOSED
    still = _concept(factory, other_job_idea)
    assert still.status is ConceptStatus.SCRIPTING  # its job is still queued: not ours to touch


def test_failure_after_the_timeline_was_built_puts_the_idea_back(
    settings: Settings, service: JobService, factory: sessionmaker[Session]
) -> None:
    concept_id = _idea(factory, ConceptStatus.PROPOSED)
    queued = _enqueue_script(service, concept_id)

    def handler(ctx: JobContext) -> None:
        _hold(factory, [concept_id], ctx.job_id, ConceptStatus.PROPOSED)
        raise JobError("ý tưởng chưa lập được kịch bản")  # e.g. a check after build_timeline

    runner = _runner(settings, factory)
    runner.register(JobKind.CONCEPT_GENERATE, handler)
    assert runner.run_once() is True

    assert _job(factory, queued.id).status is JobStatus.FAILED
    assert _concept(factory, concept_id).status is ConceptStatus.PROPOSED


# ------------------------------------------------- the job will run again


def test_retryable_failure_keeps_its_idea_scripting(
    service: JobService, factory: sessionmaker[Session]
) -> None:
    concept_id = _idea(factory, ConceptStatus.SHORTLISTED)
    queued = _enqueue_script(service, concept_id)
    claimed = service.claim("w1")
    assert claimed is not None
    _hold(factory, [concept_id], queued.id, ConceptStatus.SHORTLISTED)

    assert service.fail(claimed.id, "w1", "tạm lỗi", retry_at=utcnow() + timedelta(hours=1))

    assert _job(factory, queued.id).status is JobStatus.QUEUED
    held = _concept(factory, concept_id)
    assert held.status is ConceptStatus.SCRIPTING
    assert (held.data or {})[SCRIPTING_JOB_KEY] == str(queued.id)


def test_deferred_job_keeps_its_idea_scripting(
    service: JobService, factory: sessionmaker[Session]
) -> None:
    concept_id = _idea(factory, ConceptStatus.PROPOSED)
    queued = _enqueue_script(service, concept_id)
    assert service.claim("w1") is not None
    _hold(factory, [concept_id], queued.id, ConceptStatus.PROPOSED)

    assert service.defer(
        queued.id,
        "w1",
        "chờ hạn mức",
        run_after=utcnow() + timedelta(hours=1),
        result={"waiting": {"reason": "claude"}},
    )

    assert _job(factory, queued.id).status is JobStatus.QUEUED
    assert _concept(factory, concept_id).status is ConceptStatus.SCRIPTING


def test_released_job_keeps_its_idea_scripting(
    service: JobService, factory: sessionmaker[Session]
) -> None:
    concept_id = _idea(factory, ConceptStatus.PROPOSED)
    queued = _enqueue_script(service, concept_id)
    assert service.claim("w1") is not None
    _hold(factory, [concept_id], queued.id, ConceptStatus.PROPOSED)

    assert service.release(queued.id, "w1")

    assert _job(factory, queued.id).status is JobStatus.QUEUED
    assert _concept(factory, concept_id).status is ConceptStatus.SCRIPTING


def test_orphaned_job_requeued_keeps_its_idea_scripting(
    service: JobService, factory: sessionmaker[Session]
) -> None:
    concept_id = _idea(factory, ConceptStatus.PROPOSED)
    queued = _enqueue_script(service, concept_id)
    assert service.claim("w1") is not None
    _hold(factory, [concept_id], queued.id, ConceptStatus.PROPOSED)
    with factory.begin() as session:  # the worker died: its heartbeat stopped long ago
        session.execute(
            update(Job)
            .where(Job.id == queued.id)
            .values(heartbeat_at=utcnow() - timedelta(minutes=10))
        )

    assert service.recover_stale(timedelta(minutes=2)) == 1

    assert _job(factory, queued.id).status is JobStatus.QUEUED
    assert _concept(factory, concept_id).status is ConceptStatus.SCRIPTING


def test_retried_run_continues_the_idea_its_job_holds(
    settings: Settings, service: JobService, factory: sessionmaker[Session]
) -> None:
    concept_id = _idea(factory, ConceptStatus.PROPOSED)
    queued = _enqueue_script(service, concept_id)
    seen: list[ConceptStatus] = []

    def handler(ctx: JobContext) -> None:
        with running_job(ctx.job_id):
            if ctx.attempt == 1:
                _hold(factory, [concept_id], ctx.job_id, ConceptStatus.PROPOSED)
                raise RetryableJobError("tạm lỗi")
            with factory.begin() as session:
                concept = session.get(Concept, concept_id)
                assert concept is not None
                seen.append(effective_status(session, concept))
                leave_scripting(concept, ConceptStatus.VALIDATED)

    runner = _runner(settings, factory)
    runner.register(JobKind.CONCEPT_GENERATE, handler)
    runner.run_pending()

    assert seen == [ConceptStatus.PROPOSED]  # the retry judges the idea by its status before
    assert _job(factory, queued.id).status is JobStatus.SUCCEEDED
    assert _concept(factory, concept_id).status is ConceptStatus.VALIDATED
