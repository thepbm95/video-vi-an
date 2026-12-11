import logging
import uuid
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.intelligence import FakeEmbedder, FakeOcr, FakeTranscriber
from tests.helpers.scenes import (
    add_scene,
    add_source,
    keyframe,
    make_factory,
    make_settings,
    quality,
)

from vian_studio.config import Settings
from vian_studio.domain.enums import JobKind, JobStatus, SourceStatus
from vian_studio.domain.errors import IntelligenceDependencyError, InvalidMediaError
from vian_studio.intelligence.indexing import (
    IntelligenceAdapters,
    SceneIndexer,
    embedder_identity,
    enqueue_missing_index_jobs,
    index_unavailable_reason,
)
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.service import JobService
from vian_studio.media import analysis_service
from vian_studio.media.analysis_service import AnalysisResult
from vian_studio.models import Embedding, Job, SourceVideo
from vian_studio.worker import register_pipeline_handlers

Factory = Callable[[Settings], IntelligenceAdapters | None]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


def _runner(
    settings: Settings,
    factory: sessionmaker[Session],
    adapters: Factory | None = None,
    unavailable: Callable[[Settings], str | None] = lambda _s: None,
) -> JobRunner:
    runner = JobRunner(settings, factory, heartbeat_interval=60, retry_delay=timedelta(0))
    register_pipeline_handlers(
        runner, adapters=adapters or (lambda _s: None), index_unavailable=unavailable
    )
    return runner


def _jobs(factory: sessionmaker[Session], kind: JobKind) -> list[Job]:
    with factory() as session:
        return list(session.scalars(select(Job).where(Job.kind == kind).order_by(Job.created_at)))


class _FakeAnalysis:
    """Stands in for MediaAnalysisService so the chaining test needs no ffmpeg."""

    outcome: Any = SourceStatus.INDEXED

    def __init__(self, settings: Settings, factory: sessionmaker[Session]) -> None:
        pass

    def analyze_source(self, source_id: uuid.UUID) -> AnalysisResult:
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return AnalysisResult(source_id, "media-v1", self.outcome, "p", 1, 1, 0, 0, 0)


def _analyze(factory: sessionmaker[Session], source_id: uuid.UUID) -> None:
    JobService(factory).enqueue(
        JobKind.SOURCE_ANALYZE, {"source_id": str(source_id)}, f"source_analyze:{source_id}"
    )


def test_successful_analysis_enqueues_exactly_one_index_job(
    settings: Settings, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(analysis_service, "MediaAnalysisService", _FakeAnalysis)
    source_id = add_source(settings, factory)
    runner = _runner(settings, factory)

    _analyze(factory, source_id)
    assert runner.run_once() is True
    _analyze(factory, source_id)  # re-analysis while the index job is still queued
    assert runner.run_once() is True

    analyses = _jobs(factory, JobKind.SOURCE_ANALYZE)
    assert [job.status for job in analyses] == [JobStatus.SUCCEEDED, JobStatus.SUCCEEDED]
    index_jobs = _jobs(factory, JobKind.SOURCE_INDEX)
    assert len(index_jobs) == 1
    assert index_jobs[0].status is JobStatus.QUEUED
    assert index_jobs[0].dedupe_key == f"source_index:{source_id}"
    assert index_jobs[0].payload == {"source_id": str(source_id)}
    assert analyses[0].result is not None
    assert analyses[0].result["index_job_id"] == str(index_jobs[0].id)


@pytest.mark.parametrize(
    "outcome",
    [InvalidMediaError("corrupt"), SourceStatus.BLOCKED],
    ids=["failed-analysis", "all-scenes-blocked"],
)
def test_unsuccessful_analysis_enqueues_no_index_job(
    settings: Settings,
    factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    outcome: Any,
) -> None:
    monkeypatch.setattr(analysis_service, "MediaAnalysisService", _FakeAnalysis)
    monkeypatch.setattr(_FakeAnalysis, "outcome", outcome)
    source_id = add_source(settings, factory)

    _analyze(factory, source_id)
    _runner(settings, factory).run_pending()

    assert _jobs(factory, JobKind.SOURCE_INDEX) == []


def _seeded(settings: Settings, factory: sessionmaker[Session]) -> tuple[uuid.UUID, uuid.UUID]:
    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=0)
    return source_id, scene_id


def _index(factory: sessionmaker[Session], source_id: uuid.UUID) -> None:
    JobService(factory).enqueue(
        JobKind.SOURCE_INDEX, {"source_id": str(source_id)}, f"source_index:{source_id}"
    )


def test_index_job_end_to_end_with_fakes_is_idempotent(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id, scene_id = _seeded(settings, factory)
    embedder = FakeEmbedder()
    embedder.caption(keyframe(settings, scene_id), "mâm cơm gia đình")
    ocr = FakeOcr()
    ocr.register(keyframe(settings, scene_id), ("Vị An", 0.9))
    adapters = IntelligenceAdapters(
        embedder=embedder, transcriber=FakeTranscriber([(100, 300, "ngon")]), ocr=ocr
    )
    runner = _runner(settings, factory, lambda _s: adapters)

    for _ in range(2):
        _index(factory, source_id)
        runner.run_pending()

    jobs = _jobs(factory, JobKind.SOURCE_INDEX)
    assert [job.status for job in jobs] == [JobStatus.SUCCEEDED, JobStatus.SUCCEEDED]
    assert jobs[0].result is not None and jobs[0].result["embedded"] == 1
    with factory() as session:
        rows = list(session.scalars(select(Embedding)))
        assert [(row.entity_id, row.version) for row in rows] == [(scene_id, "fake-v1")]
        assert session.get_one(SourceVideo, source_id).import_status is SourceStatus.INDEXED


def test_index_job_is_a_no_op_when_the_embedder_is_disabled(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id, _ = _seeded(settings, factory)
    _index(factory, source_id)

    _runner(settings, factory, lambda _s: None).run_pending()

    (job,) = _jobs(factory, JobKind.SOURCE_INDEX)
    assert job.status is JobStatus.SUCCEEDED
    assert job.result is not None and job.result["skipped"] == "embedder_provider=none"


class _Exploding(FakeEmbedder):
    def __init__(self, error: BaseException) -> None:
        super().__init__()
        self.error = error

    def embed_images(self, paths: Any) -> Any:
        raise self.error


@pytest.mark.parametrize(
    ("error", "retried"),
    [
        (OSError("disk busy"), True),
        (PermissionError("index.npz is locked"), True),
        (TimeoutError("model load timed out"), True),
        (RuntimeError("CUDA out of memory"), False),
    ],
    ids=["oserror", "permission", "timeout", "ml-runtime"],
)
def test_index_job_error_mapping(
    settings: Settings, factory: sessionmaker[Session], error: BaseException, retried: bool
) -> None:
    source_id, _ = _seeded(settings, factory)
    _index(factory, source_id)
    adapters = IntelligenceAdapters(embedder=_Exploding(error))

    assert _runner(settings, factory, lambda _s: adapters).run_once() is True

    (job,) = _jobs(factory, JobKind.SOURCE_INDEX)
    assert job.attempt == 1
    assert job.status is (JobStatus.QUEUED if retried else JobStatus.FAILED)
    assert job.last_error
    if not retried:
        assert "ML runtime error" in job.last_error and "CUDA out of memory" in job.last_error


def test_runtime_error_message_hides_the_data_root(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id, _ = _seeded(settings, factory)
    _index(factory, source_id)
    root = str(settings.data_root.resolve())
    adapters = IntelligenceAdapters(embedder=_Exploding(RuntimeError(f"bad tensor in {root}\\x")))

    _runner(settings, factory, lambda _s: adapters).run_once()

    (job,) = _jobs(factory, JobKind.SOURCE_INDEX)
    assert job.status is JobStatus.FAILED
    assert job.last_error and root not in job.last_error


def test_missing_ml_extra_fails_terminally_with_an_install_hint(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id, _ = _seeded(settings, factory)
    _index(factory, source_id)

    def missing(_settings: Settings) -> IntelligenceAdapters:
        raise IntelligenceDependencyError("open_clip_torch is missing; `uv sync --extra ml`")

    _runner(settings, factory, missing).run_once()

    (job,) = _jobs(factory, JobKind.SOURCE_INDEX)
    assert (job.status, job.attempt) == (JobStatus.FAILED, 1)
    assert job.last_error and "uv sync --extra ml" in job.last_error


def test_default_handlers_include_the_pipeline(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    from vian_studio.worker import register_handlers

    runner = JobRunner(settings, factory, heartbeat_interval=60)
    register_handlers(runner)
    with pytest.raises(ValueError):
        runner.register(JobKind.SOURCE_INDEX, lambda _ctx: None)


# --------------------------------------------------------------------------- resilience


def test_transient_enqueue_failure_is_retried_in_place(
    settings: Settings, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(analysis_service, "MediaAnalysisService", _FakeAnalysis)
    monkeypatch.setattr(analysis_service.time, "sleep", lambda _s: None)
    real_enqueue = JobService.enqueue
    failures = {"left": 1}

    def flaky(self: JobService, kind: JobKind, *args: Any, **kwargs: Any) -> Job:
        if kind is JobKind.SOURCE_INDEX and failures["left"]:
            failures["left"] -= 1
            raise OperationalError("INSERT", {}, Exception("database is locked"))
        return real_enqueue(self, kind, *args, **kwargs)

    monkeypatch.setattr(JobService, "enqueue", flaky)
    source_id = add_source(settings, factory)
    _analyze(factory, source_id)

    assert _runner(settings, factory).run_once() is True

    (analysis,) = _jobs(factory, JobKind.SOURCE_ANALYZE)
    assert (analysis.status, analysis.attempt) == (JobStatus.SUCCEEDED, 1)
    (index_job,) = _jobs(factory, JobKind.SOURCE_INDEX)
    assert analysis.result is not None and analysis.result["index_job_id"] == str(index_job.id)


def test_persistent_enqueue_failure_keeps_the_analysis_successful_and_self_heals(
    settings: Settings,
    factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(analysis_service, "MediaAnalysisService", _FakeAnalysis)
    monkeypatch.setattr(analysis_service.time, "sleep", lambda _s: None)
    real_enqueue = JobService.enqueue

    def broken(self: JobService, kind: JobKind, *args: Any, **kwargs: Any) -> Job:
        if kind is JobKind.SOURCE_INDEX:
            raise OperationalError("INSERT", {}, Exception("database is locked"))
        return real_enqueue(self, kind, *args, **kwargs)

    monkeypatch.setattr(JobService, "enqueue", broken)
    source_id, _ = _seeded(settings, factory)
    _analyze(factory, source_id)

    with caplog.at_level(logging.WARNING, logger=analysis_service.__name__):
        assert _runner(settings, factory).run_once() is True

    (analysis,) = _jobs(factory, JobKind.SOURCE_ANALYZE)
    assert (analysis.status, analysis.attempt) == (JobStatus.SUCCEEDED, 1)
    assert analysis.result is not None and analysis.result["index_job_id"] is None
    assert _jobs(factory, JobKind.SOURCE_INDEX) == []
    assert "could not enqueue source_index" in caplog.text

    monkeypatch.setattr(JobService, "enqueue", real_enqueue)
    identity = ("fake-concepts", "fake-v1")
    assert enqueue_missing_index_jobs(settings, factory, identity=identity) == [source_id]
    assert len(_jobs(factory, JobKind.SOURCE_INDEX)) == 1


def test_enqueue_missing_index_jobs_only_targets_indexed_sources_with_pending_scenes(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    identity = ("fake-concepts", "fake-v1")
    pending, _ = _seeded(settings, factory)
    done, _ = _seeded(settings, factory)
    blocked_source, _ = _seeded(settings, factory)
    only_blocked = add_source(settings, factory)
    add_scene(settings, factory, only_blocked, start_ms=0, scores=quality(blocked=True))
    no_keyframes = add_source(settings, factory)
    add_scene(settings, factory, no_keyframes, start_ms=0, keyframes=0)
    queued, _ = _seeded(settings, factory)
    _index(factory, queued)
    SceneIndexer(settings, factory, embedder=FakeEmbedder()).index_source(done)
    with factory() as session:
        session.get_one(SourceVideo, blocked_source).import_status = SourceStatus.BLOCKED
        session.commit()

    assert enqueue_missing_index_jobs(settings, factory, identity=identity) == [pending]
    assert enqueue_missing_index_jobs(settings, factory, identity=identity) == []  # active now
    other_version = ("fake-concepts", "fake-v2")
    assert done in enqueue_missing_index_jobs(settings, factory, identity=other_version)
    assert embedder_identity(settings.model_copy(update={"embedder_provider": "none"})) is None
    assert (
        enqueue_missing_index_jobs(
            settings.model_copy(update={"embedder_provider": "none"}), factory
        )
        == []
    )


def test_unavailable_ml_extra_skips_the_chain_quietly(
    settings: Settings,
    factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(analysis_service, "MediaAnalysisService", _FakeAnalysis)
    source_id = add_source(settings, factory)
    _analyze(factory, source_id)
    runner = _runner(settings, factory, unavailable=lambda _s: "open_clip is not installed")

    with caplog.at_level(logging.INFO, logger=analysis_service.__name__):
        runner.run_pending()

    (analysis,) = _jobs(factory, JobKind.SOURCE_ANALYZE)
    assert analysis.status is JobStatus.SUCCEEDED
    assert analysis.result is not None and analysis.result["index_job_id"] is None
    assert analysis.result["index_skipped"] == "open_clip is not installed"
    assert _jobs(factory, JobKind.SOURCE_INDEX) == []  # no FAILED rows piling up
    assert "open_clip is not installed" in caplog.text


def test_index_unavailable_reason_probes_imports_without_loading_models(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vian_studio.intelligence import indexing

    installed: set[str] = {"open_clip", "torch", "faster_whisper", "easyocr"}
    monkeypatch.setattr(indexing, "find_spec", lambda name: object() if name in installed else None)
    assert index_unavailable_reason(settings) is None

    installed.discard("easyocr")
    reason = index_unavailable_reason(settings)
    assert reason is not None and "easyocr" in reason and "uv sync --extra ml" in reason
    assert index_unavailable_reason(settings.model_copy(update={"ocr_provider": "none"})) is None
    off = settings.model_copy(update={"embedder_provider": "none"})
    assert index_unavailable_reason(off) == "embedder_provider=none"


class _GrowingEmbedder(FakeEmbedder):
    """Inserts a new scene into the source while the first pass is embedding."""

    def __init__(self, grow: Callable[[], uuid.UUID]) -> None:
        super().__init__()
        self.grow = grow
        self.added: list[uuid.UUID] = []

    def embed_images(self, paths: Any) -> Any:
        if not self.added:
            self.added.append(self.grow())
        return super().embed_images(paths)


def test_index_job_picks_up_scenes_added_while_it_was_running(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id, first = _seeded(settings, factory)
    embedder = _GrowingEmbedder(lambda: add_scene(settings, factory, source_id, start_ms=5000))
    _index(factory, source_id)

    _runner(settings, factory, lambda _s: IntelligenceAdapters(embedder=embedder)).run_pending()

    (job,) = _jobs(factory, JobKind.SOURCE_INDEX)
    assert job.status is JobStatus.SUCCEEDED
    assert job.result is not None and job.result["passes"] == 2
    with factory() as session:
        embedded = set(session.scalars(select(Embedding.entity_id)))
    assert embedded == {first, embedder.added[0]}


def test_scenes_still_pending_after_the_pass_cap_are_logged(
    settings: Settings, factory: sessionmaker[Session], caplog: pytest.LogCaptureFixture
) -> None:
    source_id, _ = _seeded(settings, factory)
    starts = iter(range(5000, 100000, 2000))

    class AlwaysGrowing(FakeEmbedder):
        def embed_images(self, paths: Any) -> Any:
            add_scene(settings, factory, source_id, start_ms=next(starts))
            return super().embed_images(paths)

    with caplog.at_level(logging.WARNING, logger="vian_studio.intelligence.indexing"):
        result, passes = SceneIndexer(
            settings, factory, embedder=AlwaysGrowing()
        ).index_source_settled(source_id)

    assert passes == 3  # one pass plus MAX_EXTRA_PASSES
    assert result.embedded >= 1
    assert "still pending" in caplog.text
