"""The cut profile inside the `source_index` job (intelligence/indexing.py): best effort, no flag,
no ML extra, never fails the job. The decoder is a fake: no ffmpeg."""

from datetime import timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.intelligence import FakeEmbedder, FakeOcr, FakeTranscriber
from tests.helpers.scenes import add_scene, add_source, make_factory, make_settings

from vian_studio.config import Settings
from vian_studio.domain.enums import JobKind, JobStatus
from vian_studio.intelligence.cut_profile import CutProfileStage
from vian_studio.intelligence.indexing import IntelligenceAdapters, make_source_index_handler
from vian_studio.intelligence.scene_motion import HEIGHT, WIDTH
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.service import JobService
from vian_studio.models import Job, Scene


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)  # import_regions stays off: the profile does not need it


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


def _run_index(
    settings: Settings, factory: sessionmaker[Session], cut_profile: Any
) -> tuple[Job, Any]:
    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=0, end_ms=2000)
    adapters = IntelligenceAdapters(
        embedder=FakeEmbedder(), transcriber=FakeTranscriber([]), ocr=FakeOcr()
    )
    runner = JobRunner(settings, factory, heartbeat_interval=60, retry_delay=timedelta(0))
    runner.register(
        JobKind.SOURCE_INDEX,
        make_source_index_handler(lambda _s: adapters, cut_profile=cut_profile),
    )
    JobService(factory).enqueue(
        JobKind.SOURCE_INDEX, {"source_id": str(source_id)}, f"source_index:{source_id}"
    )
    runner.run_pending()
    with factory() as session:
        job = session.scalars(select(Job).where(Job.kind == JobKind.SOURCE_INDEX)).one()
        return job, session.get_one(Scene, scene_id).cut_profile


def test_the_index_job_measures_the_rhythm_of_the_scenes(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    def decode(_video: Path, _start_s: float, _duration_s: float) -> Any:
        return np.zeros((15, HEIGHT, WIDTH, 3), np.uint8)

    job, profile = _run_index(settings, factory, lambda s, f: CutProfileStage(s, f, decode))

    assert job.status is JobStatus.SUCCEEDED
    assert job.result is not None
    assert job.result["cut_profile"] == {"scenes": 1, "profiled": 1, "skipped": 0, "failed": 0}
    assert profile["segments"] == [[0, 1500, "still"]]


def test_a_cut_profile_that_cannot_start_does_not_fail_the_index_job(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    def no_ffmpeg(_s: Settings, _f: sessionmaker[Session]) -> CutProfileStage:
        raise FileNotFoundError("ffmpeg")

    job, profile = _run_index(settings, factory, no_ffmpeg)

    assert job.status is JobStatus.SUCCEEDED
    assert job.result is not None and job.result["embedded"] == 1
    assert "FileNotFoundError" in job.result["cut_profile_error"]
    assert profile is None


def test_a_scene_that_cannot_be_decoded_is_counted_not_raised(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    def broken(_video: Path, _start_s: float, _duration_s: float) -> Any:
        raise RuntimeError("bad proxy")

    job, profile = _run_index(settings, factory, lambda s, f: CutProfileStage(s, f, broken))

    assert job.status is JobStatus.SUCCEEDED
    assert job.result is not None and job.result["cut_profile"]["failed"] == 1
    assert profile is None
