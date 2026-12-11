import logging
import threading
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import add_scene, add_source, make_factory, make_settings

from vian_studio import worker
from vian_studio.config import Settings
from vian_studio.domain.enums import JobKind, JobStatus, SourceStatus
from vian_studio.intelligence.indexing import IntelligenceAdapters
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.service import JobService
from vian_studio.media import analysis_service
from vian_studio.media.analysis_service import AnalysisResult
from vian_studio.models import Embedding, Job


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


def _jobs(factory: sessionmaker[Session], kind: JobKind) -> list[Job]:
    with factory() as session:
        return list(session.scalars(select(Job).where(Job.kind == kind)))


def _fakes(_settings: Settings) -> IntelligenceAdapters:
    return IntelligenceAdapters(embedder=FakeEmbedder())


def _pending_source(settings: Settings, factory: sessionmaker[Session]) -> uuid.UUID:
    source_id = add_source(settings, factory)  # `indexed`, one scene, no embeddings
    add_scene(settings, factory, source_id, start_ms=0)
    return source_id


def test_worker_once_sweeps_missing_index_jobs_and_runs_them(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id = _pending_source(settings, factory)

    worker.run_worker(settings, once=True, adapters=_fakes, index_unavailable=lambda _s: None)

    (job,) = _jobs(factory, JobKind.SOURCE_INDEX)
    assert job.payload == {"source_id": str(source_id)}
    assert job.status is JobStatus.SUCCEEDED
    with factory() as session:
        assert len(list(session.scalars(select(Embedding)))) == 1


def test_worker_skips_the_sweep_when_ml_is_unavailable(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    _pending_source(settings, factory)

    worker.run_worker(
        settings, once=True, adapters=_fakes, index_unavailable=lambda _s: "no ml extra"
    )

    assert _jobs(factory, JobKind.SOURCE_INDEX) == []


def test_worker_default_probe_skips_the_sweep_without_the_ml_extra(
    settings: Settings, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    _pending_source(settings, factory)
    monkeypatch.setattr(worker, "index_unavailable_reason", lambda _s: "missing open_clip")

    worker.run_worker(settings, once=True)

    assert _jobs(factory, JobKind.SOURCE_INDEX) == []


def test_sweep_errors_are_logged_and_never_stop_the_worker(
    settings: Settings,
    factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source_id = _pending_source(settings, factory)

    def broken(*_args: object, **_kwargs: object) -> list[uuid.UUID]:
        raise RuntimeError("sweep exploded")

    monkeypatch.setattr(worker, "enqueue_missing_index_jobs", broken)
    JobService(factory).enqueue(
        JobKind.SOURCE_INDEX, {"source_id": str(source_id)}, f"source_index:{source_id}"
    )

    with caplog.at_level(logging.ERROR, logger=worker.__name__):
        worker.run_worker(settings, once=True, adapters=_fakes, index_unavailable=lambda _s: None)

    assert "missing-index sweep failed" in caplog.text
    (job,) = _jobs(factory, JobKind.SOURCE_INDEX)
    assert job.status is JobStatus.SUCCEEDED  # the queue was still drained


def test_run_forever_runs_periodic_tasks_and_survives_their_errors(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    runner = JobRunner(settings, factory, heartbeat_interval=60)
    stop = threading.Event()
    calls: list[int] = []

    def flaky() -> None:
        calls.append(1)
        if len(calls) >= 3:
            stop.set()
        raise RuntimeError("periodic task failed")

    runner.register_periodic(flaky, interval=0.0)
    thread = threading.Thread(
        target=runner.run_forever, args=(stop,), kwargs={"poll_interval": 0.01}
    )
    thread.start()
    thread.join(timeout=10)

    assert not thread.is_alive()
    assert len(calls) >= 3  # first call right after recovery, then each idle poll


def test_custom_adapters_imply_availability_for_the_chain(
    settings: Settings, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    class Analysis:
        def __init__(self, *_args: object) -> None:
            pass

        def analyze_source(self, source_id: uuid.UUID) -> AnalysisResult:
            return AnalysisResult(source_id, "v", SourceStatus.INDEXED, "p", 1, 1, 0, 0, 0)

    monkeypatch.setattr(analysis_service, "MediaAnalysisService", Analysis)
    monkeypatch.setattr(worker, "index_unavailable_reason", lambda _s: "missing open_clip")
    source_id = add_source(settings, factory)
    JobService(factory).enqueue(
        JobKind.SOURCE_ANALYZE, {"source_id": str(source_id)}, f"source_analyze:{source_id}"
    )
    custom = JobRunner(settings, factory, heartbeat_interval=60)
    worker.register_pipeline_handlers(custom, adapters=_fakes)  # no explicit probe

    assert custom.run_once() is True

    assert len(_jobs(factory, JobKind.SOURCE_INDEX)) == 1
