import uuid
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers import media_factory

from vian_studio.config import Settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.enums import JobKind, JobStatus, SourcePlatform, SourceQuality, SourceStatus
from vian_studio.domain.errors import InvalidMediaError
from vian_studio.intelligence.edge_dark_backfill import run_edge_dark_backfill
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.service import JobService
from vian_studio.media.analysis_service import MediaAnalysisService
from vian_studio.media.ffmpeg import MediaToolTimeoutError, resolve_tools
from vian_studio.media.probe import MediaProbe
from vian_studio.media.scene_detector import SceneDetector, SceneSpan
from vian_studio.models import (
    Base,
    Concept,
    Job,
    RenderJob,
    Scene,
    SceneUsage,
    Script,
    SourceVideo,
    Timeline,
)
from vian_studio.rendering.edge_black import EdgeDark, edge_dark_bounds
from vian_studio.sources.storage import sha256_file, store_original
from vian_studio.worker import register_handlers, register_pipeline_handlers


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    media_factory.ffmpeg_binary()  # skips when ffmpeg is missing
    return Settings(
        _env_file=None,
        data_root=tmp_path / "data",
        database_url=f"sqlite:///{(tmp_path / 'data' / 'vian.db').as_posix()}",
    )


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    return session_factory(settings, engine=engine)


def _import(
    settings: Settings,
    factory: sessionmaker[Session],
    tmp_path: Path,
    make: Callable[[Path], Path],
    *,
    extension: str = "mp4",
) -> uuid.UUID:
    clip = make(tmp_path / f"clip.{extension}")
    digest = sha256_file(clip)
    stored = store_original(settings, clip, digest, extension)
    with factory() as session:
        source = SourceVideo(
            platform=SourcePlatform.MANUAL,
            file_path=stored.relative_to(settings.data_root).as_posix(),
            hash=digest,
            import_status=SourceStatus.DOWNLOADED,
        )
        session.add(source)
        session.commit()
        return source.id


def _scenes(factory: sessionmaker[Session], source_id: uuid.UUID) -> list[Scene]:
    with factory() as session:
        stmt = select(Scene).where(Scene.source_video_id == source_id).order_by(Scene.start_ms)
        return list(session.scalars(stmt))


def _source(factory: sessionmaker[Session], source_id: uuid.UUID) -> SourceVideo:
    with factory() as session:
        source = session.get(SourceVideo, source_id)
        assert source is not None
        return source


def _original(settings: Settings, factory: sessionmaker[Session], source_id: uuid.UUID) -> Path:
    relative = _source(factory, source_id).file_path
    assert relative is not None
    return settings.data_root / relative


class FixedDetector(SceneDetector):
    def __init__(self, spans: list[SceneSpan]) -> None:
        super().__init__()
        self.spans = spans

    def detect(self, proxy: Path) -> list[SceneSpan]:
        return list(self.spans)


def test_two_scene_fixture_is_analyzed_into_scenes_with_keyframes_and_rerun_is_idempotent(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    source_id = _import(settings, factory, tmp_path, media_factory.two_scenes_with_audio)
    original = _original(settings, factory, source_id)
    original_hash = sha256_file(original)
    service = MediaAnalysisService(settings, factory)

    result = service.analyze_source(source_id)

    proxy = settings.data_root / "proxies" / str(source_id) / "analysis.mp4"
    assert proxy.is_file()
    assert result.proxy_path == f"proxies/{source_id}/analysis.mp4"
    scenes = _scenes(factory, source_id)
    assert len(scenes) >= 2
    assert result.scene_count == len(scenes)
    assert scenes[0].start_ms == 0
    for previous, current in zip(scenes, scenes[1:], strict=False):
        assert previous.start_ms < previous.end_ms <= current.start_ms < current.end_ms
    assert abs(scenes[0].end_ms - 1500) <= 100  # the hard cut between the two patterns

    accepted = [scene for scene in scenes if not (scene.quality_scores or {}).get("blocked")]
    assert len(accepted) >= 2
    for scene in accepted:
        assert scene.analysis_version == service.analysis_version
        assert scene.keyframes == [f"scenes/{scene.id}/keyframe_0{i}.webp" for i in (1, 2, 3)]
        for relative in scene.keyframes:
            with Image.open(settings.data_root / relative) as image:
                assert image.format == "WEBP"
        scores = scene.quality_scores or {}
        for key in ("sharpness", "blur", "brightness", "darkness"):
            assert 0.0 <= scores[key] <= 1.0

    source = _source(factory, source_id)
    assert source.import_status is SourceStatus.INDEXED
    assert source.source_quality is SourceQuality.ORIGINAL
    assert source.duration_ms is not None and abs(source.duration_ms - 3000) <= 100
    assert sha256_file(original) == original_hash  # the source is never modified
    assert not list(settings.data_root.rglob("*.tmp*"))

    service.analyze_source(source_id)

    rerun = _scenes(factory, source_id)
    assert [(s.id, s.start_ms, s.end_ms) for s in rerun] == [
        (s.id, s.start_ms, s.end_ms) for s in scenes
    ]


def test_new_analysis_version_replaces_unused_scenes_and_keeps_used_ones(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    source_id = _import(settings, factory, tmp_path, media_factory.two_scenes_with_audio)
    v1 = MediaAnalysisService(
        settings,
        factory,
        detector=FixedDetector([SceneSpan(0, 1500), SceneSpan(1500, 3000)]),
        analysis_version="test-v1",
    )
    v1.analyze_source(source_id)
    used, unused = _scenes(factory, source_id)
    with factory() as session:
        concept = Concept(pillar="food_craving", prompt_version="concept-v1", summary="Mâm cơm")
        script = Script(concept=concept, version=1, hook="h", body="b", caption="c")
        render = RenderJob(timeline=Timeline(script=script, schema_version="1.0", data={}))
        session.add(render)
        session.flush()
        session.add(SceneUsage(scene_id=used.id, render_id=render.id, duration_ms=1000))
        session.commit()

    v2 = MediaAnalysisService(
        settings,
        factory,
        detector=FixedDetector([SceneSpan(0, 1000), SceneSpan(1000, 2000), SceneSpan(2000, 3000)]),
        analysis_version="test-v2",
    )
    result = v2.analyze_source(source_id)
    v2.analyze_source(source_id)  # same version again: no duplicates

    scenes = _scenes(factory, source_id)
    current = [s for s in scenes if s.analysis_version == "test-v2"]
    assert [(s.start_ms, s.end_ms) for s in current] == [(0, 1000), (1000, 2000), (2000, 3000)]
    kept = [s for s in scenes if s.analysis_version == "test-v1"]
    assert [s.id for s in kept] == [used.id]
    assert (kept[0].quality_scores or {})["superseded_by"] == "test-v2"
    assert (kept[0].quality_scores or {})["blocked"] is True
    assert unused.id not in {s.id for s in scenes}
    assert not (settings.data_root / "scenes" / str(unused.id)).exists()
    assert (settings.data_root / "scenes" / str(used.id) / "keyframe_01.webp").is_file()
    assert result.superseded == 1
    assert result.deleted == 1


@pytest.mark.parametrize(
    ("make", "portrait"),
    [
        (media_factory.no_audio, False),
        (lambda path: media_factory.rotated(path, rotation=90), True),
        (media_factory.vfr_like, False),
    ],
    ids=["no-audio", "rotation", "vfr"],
)
def test_proxy_is_normalized_for_awkward_sources(
    settings: Settings,
    factory: sessionmaker[Session],
    tmp_path: Path,
    make: Callable[[Path], Path],
    portrait: bool,
) -> None:
    source_id = _import(settings, factory, tmp_path, make)

    MediaAnalysisService(settings, factory).analyze_source(source_id)

    proxy = MediaProbe(resolve_tools(settings)).probe(
        settings.data_root / "proxies" / str(source_id) / "analysis.mp4"
    )
    assert proxy.has_audio is True  # silent track added to the proxy only
    assert proxy.rotation == 0
    assert proxy.is_vfr is False
    assert proxy.fps == pytest.approx(24.0)
    assert (proxy.height > proxy.width) is portrait
    assert _source(factory, source_id).import_status is SourceStatus.INDEXED
    assert _scenes(factory, source_id)


def test_corrupt_source_is_blocked_and_never_deleted(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    source_id = _import(settings, factory, tmp_path, media_factory.corrupt)
    original = _original(settings, factory, source_id)

    with pytest.raises(InvalidMediaError):
        MediaAnalysisService(settings, factory).analyze_source(source_id)

    source = _source(factory, source_id)
    assert source.import_status is SourceStatus.BLOCKED
    assert source.last_error and str(settings.data_root) not in source.last_error
    assert original.is_file()
    assert _scenes(factory, source_id) == []


def test_dark_source_keeps_blocked_scenes_and_blocks_the_source(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    source_id = _import(settings, factory, tmp_path, media_factory.dark)

    result = MediaAnalysisService(settings, factory).analyze_source(source_id)

    scenes = _scenes(factory, source_id)
    assert scenes and all((s.quality_scores or {})["blocked"] for s in scenes)
    assert all(len(s.keyframes) == 3 for s in scenes)
    assert "dark" in (scenes[0].quality_scores or {})["reasons"]
    assert result.accepted == 0
    assert _source(factory, source_id).import_status is SourceStatus.BLOCKED


def test_worker_handler_analyzes_and_fails_corrupt_media_terminally(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    good_dir, bad_dir = tmp_path / "good", tmp_path / "bad"
    good_dir.mkdir()
    bad_dir.mkdir()
    good = _import(settings, factory, good_dir, media_factory.two_scenes_with_audio)
    bad = _import(settings, factory, bad_dir, media_factory.corrupt)
    jobs = JobService(factory)
    for source_id in (good, bad):
        jobs.enqueue(
            JobKind.SOURCE_ANALYZE,
            {"source_id": str(source_id)},
            dedupe_key=f"source_analyze:{source_id}",
        )
    runner = JobRunner(settings, factory, heartbeat_interval=60)
    register_pipeline_handlers(
        runner, adapters=lambda _settings: None, index_unavailable=lambda _settings: None
    )

    assert runner.run_pending() == 3  # two analyses + the index job chained for `good`

    with factory() as session:
        statuses = {
            job.payload["source_id"]: (job.status, job.attempt)
            for job in session.scalars(select(Job).where(Job.kind == JobKind.SOURCE_ANALYZE))
        }
        index_jobs = list(session.scalars(select(Job).where(Job.kind == JobKind.SOURCE_INDEX)))
    assert [(job.payload["source_id"], job.status) for job in index_jobs] == [
        (str(good), JobStatus.SUCCEEDED)
    ]
    assert statuses[str(good)][0] is JobStatus.SUCCEEDED
    assert statuses[str(bad)] == (JobStatus.FAILED, 1)  # terminal, not retried
    assert _source(factory, good).import_status is SourceStatus.INDEXED
    assert _source(factory, bad).import_status is SourceStatus.BLOCKED


def test_tool_timeout_is_retryable_and_fails_the_source_on_the_last_attempt(
    settings: Settings,
    factory: sessionmaker[Session],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from vian_studio.media import analysis_service

    def hang(*_args: object, **_kwargs: object) -> None:
        raise MediaToolTimeoutError("ffmpeg timed out after 900s")

    monkeypatch.setattr(analysis_service, "build_proxy", hang)
    source_id = _import(settings, factory, tmp_path, media_factory.no_audio)
    JobService(factory).enqueue(
        JobKind.SOURCE_ANALYZE, {"source_id": str(source_id)}, f"source_analyze:{source_id}"
    )
    runner = JobRunner(settings, factory, heartbeat_interval=60, retry_delay=timedelta(0))
    register_handlers(runner)

    assert runner.run_once() is True
    with factory() as session:
        job = session.scalars(select(Job)).one()
        assert (job.status, job.attempt) == (JobStatus.QUEUED, 1)
    source = _source(factory, source_id)
    assert source.import_status is SourceStatus.ANALYZING
    assert source.last_error and "timed out" in source.last_error

    runner.run_pending()

    with factory() as session:
        job = session.scalars(select(Job)).one()
        assert (job.status, job.attempt) == (JobStatus.FAILED, job.max_attempts)
    assert _source(factory, source_id).import_status is SourceStatus.FAILED
    assert _original(settings, factory, source_id).is_file()


@pytest.mark.parametrize("extension", ["mp4", "mkv"])
@pytest.mark.parametrize(
    "make", [media_factory.short_audio, media_factory.long_audio], ids=["short", "long"]
)
def test_audio_length_mismatch_keeps_exact_video_length_in_proxy(
    settings: Settings,
    factory: sessionmaker[Session],
    tmp_path: Path,
    make: Callable[[Path], Path],
    extension: str,
) -> None:
    source_id = _import(settings, factory, tmp_path, make, extension=extension)

    MediaAnalysisService(settings, factory).analyze_source(source_id)

    proxy = MediaProbe(resolve_tools(settings)).probe(
        settings.data_root / "proxies" / str(source_id) / "analysis.mp4"
    )
    assert proxy.has_audio is True
    assert proxy.video_duration_ms is not None
    assert abs(proxy.video_duration_ms - 3000) <= 150
    assert proxy.audio_duration_ms is not None
    assert abs(proxy.audio_duration_ms - 3000) <= 150
    assert _source(factory, source_id).import_status is SourceStatus.INDEXED
    scenes = _scenes(factory, source_id)
    assert scenes[0].start_ms == 0
    assert abs(scenes[-1].end_ms - 3000) <= 150


def test_truncated_proxy_is_rejected_and_nothing_is_indexed(
    settings: Settings,
    factory: sessionmaker[Session],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from vian_studio.media import analysis_service

    def truncated(_tools: object, _source: Path, target: Path, **_kwargs: object) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        media_factory.no_audio(target, seconds=1.0)

    monkeypatch.setattr(analysis_service, "build_proxy", truncated)
    source_id = _import(settings, factory, tmp_path, media_factory.two_scenes_with_audio)

    with pytest.raises(InvalidMediaError, match="proxy duration"):
        MediaAnalysisService(settings, factory).analyze_source(source_id)

    source = _source(factory, source_id)
    assert source.import_status is SourceStatus.BLOCKED
    assert source.last_error and "proxy duration" in source.last_error
    assert _scenes(factory, source_id) == []
    assert _original(settings, factory, source_id).is_file()


@pytest.mark.parametrize(
    ("make", "extension", "audible"),
    [
        (media_factory.long_audio, "mkv", True),
        (media_factory.short_audio, "mkv", True),
        (media_factory.short_audio, "mp4", True),
        (media_factory.two_scenes_with_audio, "mp4", True),
        (media_factory.no_audio, "mp4", False),
    ],
    ids=["mkv-audio-longer", "mkv-audio-shorter", "mp4-audio-shorter", "mp4-equal", "no-audio"],
)
def test_proxy_keeps_real_audio_and_only_silent_sources_get_silence(
    settings: Settings,
    factory: sessionmaker[Session],
    tmp_path: Path,
    make: Callable[[Path], Path],
    extension: str,
    audible: bool,
) -> None:
    source_id = _import(settings, factory, tmp_path, make, extension=extension)

    MediaAnalysisService(settings, factory).analyze_source(source_id)

    volume = media_factory.mean_volume_db(
        settings.data_root / "proxies" / str(source_id) / "analysis.mp4"
    )
    if audible:
        assert volume > -50.0  # the source's sine survives into the proxy
    else:
        assert volume < -80.0  # the added track is silence


def test_reanalysis_never_lifts_a_blocked_source(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    source_id = _import(settings, factory, tmp_path, media_factory.two_scenes_with_audio)
    service = MediaAnalysisService(settings, factory)
    assert service.analyze_source(source_id).status is SourceStatus.INDEXED

    service.mark_status(
        source_id, SourceStatus.BLOCKED, error="duplicate content of another source"
    )
    result = service.analyze_source(source_id)  # e.g. a new analysis version is rolled out

    assert result.status is SourceStatus.BLOCKED
    source = _source(factory, source_id)
    assert source.import_status is SourceStatus.BLOCKED
    assert source.last_error == "duplicate content of another source"
    assert _scenes(factory, source_id)  # the scenes are still refreshed; only the status stays


def test_a_failing_reanalysis_leaves_a_blocked_source_blocked(
    settings: Settings,
    factory: sessionmaker[Session],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from vian_studio.media import analysis_service

    def hang(*_args: object, **_kwargs: object) -> None:
        raise MediaToolTimeoutError("ffmpeg timed out after 900s")

    monkeypatch.setattr(analysis_service, "build_proxy", hang)
    source_id = _import(settings, factory, tmp_path, media_factory.no_audio)
    MediaAnalysisService(settings, factory).mark_status(
        source_id, SourceStatus.BLOCKED, error="duplicate content"
    )
    JobService(factory).enqueue(
        JobKind.SOURCE_ANALYZE, {"source_id": str(source_id)}, f"source_analyze:{source_id}"
    )
    runner = JobRunner(settings, factory, heartbeat_interval=60, retry_delay=timedelta(0))
    register_handlers(runner)

    runner.run_pending()  # every attempt times out

    source = _source(factory, source_id)
    assert source.import_status is SourceStatus.BLOCKED
    assert source.last_error == "duplicate content"


def test_intake_records_the_edge_dark_runs_of_the_source(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    source_id = _import(settings, factory, tmp_path, media_factory.two_scenes_with_audio)
    MediaAnalysisService(settings, factory).analyze_source(source_id)

    meta = (_source(factory, source_id).extracted_meta or {})["edge_dark"]
    assert meta["version"] == 1
    assert {"head_hard_ms", "tail_hard_ms", "head_soft_ms", "tail_soft_ms"} <= set(meta)
    assert edge_dark_bounds(_source(factory, source_id)) is not None


def test_backfill_records_a_dark_source_and_skips_it_once_recorded(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    # a 2 s flat near-black clip (luma ~20) is a uniform picture to the rule: no dark run
    source_id = _import(settings, factory, tmp_path, lambda p: media_factory.dark(p, seconds=2.0))
    lines: list[str] = []
    assert run_edge_dark_backfill(settings, factory=factory, report=lines.append) == 0
    assert edge_dark_bounds(_source(factory, source_id)) == EdgeDark(0, 0, 0, 0)

    lines.clear()
    assert run_edge_dark_backfill(settings, factory=factory, report=lines.append) == 0
    assert lines == ["edge-dark: 0 nguồn cần đo"]


def test_a_failed_measure_records_no_key_and_fails_no_job(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    source_id = _import(settings, factory, tmp_path, media_factory.corrupt)
    lines: list[str] = []
    assert run_edge_dark_backfill(settings, factory=factory, report=lines.append) == 0
    assert edge_dark_bounds(_source(factory, source_id)) is None
    assert "edge_dark" not in (_source(factory, source_id).extracted_meta or {})
    assert any("bỏ qua" in line for line in lines)
