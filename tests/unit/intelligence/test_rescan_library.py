"""Unit tests for dense OCR + regions library rescan (`quet-lai-kho`)."""

import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.scenes import add_scene, add_source, make_factory, make_settings, quality

from vian_studio.config import Settings
from vian_studio.domain.enums import SourceOrigin, SourcePlatform, SourceStatus
from vian_studio.intelligence.protocols import OcrEngine, OcrSpan
from vian_studio.intelligence.regions import RegionBox, RegionsStage
from vian_studio.intelligence.rescan_library import (
    DEFAULT_OCR_MIN_CONFIDENCE,
    OCR_RESCAN_VERSION,
    merge_ocr_spans,
    run_ocr_rescan,
    run_rescan,
    sample_timestamps_ms,
    select_ocr_targets,
)
from vian_studio.models import Scene, SourceVideo
from vian_studio.rendering.source_text import frame_boxes
from vian_studio.rendering.threejs.graph import heavy_text


class _RecordingOcr(OcrEngine):
    model_id = "fake-ocr"

    def __init__(
        self,
        spans: Sequence[OcrSpan] = (),
        *,
        fail_on_call: int | None = None,
    ) -> None:
        self._spans = list(spans)
        self._fail_on_call = fail_on_call
        self.calls: list[Path] = []

    def read(self, image: Path) -> list[OcrSpan]:
        self.calls.append(image)
        if self._fail_on_call is not None and len(self.calls) >= self._fail_on_call:
            raise RuntimeError("simulated OCR failure")
        return list(self._spans)


class _FakeDetector:
    version = "owlv2-test"
    model_id = "fake/owlv2"

    def __init__(self) -> None:
        self.calls: list[Path] = []

    def detect(self, image: Path, prompts: Any) -> list[RegionBox]:
        self.calls.append(image)
        return [RegionBox(label="bowl", box=(0.2, 0.4, 0.8, 0.9), score=0.5)]


def _fake_extractor(
    size: tuple[int, int] = (576, 1024),
) -> Any:
    def extract(
        _video: Path,
        _start_ms: int,
        _end_ms: int,
        timestamps_ms: Sequence[int],
        work_dir: Path,
    ) -> list[tuple[int, Path, tuple[int, int]]]:
        out: list[tuple[int, Path, tuple[int, int]]] = []
        for idx, ts in enumerate(timestamps_ms, start=1):
            path = work_dir / f"f{idx:03d}.png"
            Image.new("RGB", size).save(path)
            out.append((ts, path, size))
        return out

    return extract


def _scene(factory: sessionmaker[Session], scene_id: uuid.UUID) -> Scene:
    with factory() as session:
        return session.get_one(Scene, scene_id)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, regions_version="owlv2-test")


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


def test_sample_timestamps_respects_bounds_and_min_max_frames() -> None:
    short = sample_timestamps_ms(1000, 1300)
    assert len(short) == 3
    assert all(1000 < ts < 1300 for ts in short)
    assert short == sorted(short)

    medium = sample_timestamps_ms(3167, 4750)
    assert 3 <= len(medium) <= 12
    assert all(3167 < ts < 4750 for ts in medium)

    long_scene = sample_timestamps_ms(0, 20_000)
    assert len(long_scene) == 12
    assert all(0 < ts < 20_000 for ts in long_scene)
    assert sample_timestamps_ms(500, 500) == []


def test_merge_ocr_spans_preserves_old_and_replaces_only_better_duplicates() -> None:
    existing = [
        {
            "text": "Món cũ",
            "confidence": 0.6,
            "keyframe": "scenes/a/keyframe_01.webp",
            "box": [[1, 1], [10, 1], [10, 10], [1, 10]],
            "model": "easyocr/vi+en",
        },
        {
            "text": "Cá kho tộ",
            "confidence": 0.4,
            "keyframe": "scenes/a/keyframe_02.webp",
            "box": [[1, 1], [20, 1], [20, 20], [1, 20]],
            "model": "easyocr/vi+en",
        },
        {
            "text": "Nem rán",
            "confidence": 0.35,
            "keyframe": "scenes/a/keyframe_03.webp",
            "box": [[1, 1], [20, 1], [20, 20], [1, 20]],
            "reviewed_by": "anh",
        },
    ]
    incoming = [
        # Duplicate with LOWER confidence -> keep old
        {"text": "  món   cũ ", "confidence": 0.3, "keyframe": "rescan_1", "box": []},
        # Duplicate with HIGHER confidence -> replace
        {"text": "cá kho tộ", "confidence": 0.85, "keyframe": "rescan_2", "box": []},
        # Human reviewed -> never overwrite even if higher confidence
        {"text": "nem rán", "confidence": 0.99, "keyframe": "rescan_3", "box": []},
        # New span -> append
        {"text": "3 năm Michelin", "confidence": 0.55, "keyframe": "rescan_4", "box": []},
    ]
    existing_with_null = existing + [{"text": "null conf", "confidence": None, "keyframe": "k0"}]
    merged = merge_ocr_spans(
        existing_with_null,
        incoming + [{"text": "null conf", "confidence": 0.4, "keyframe": "rescan_5", "box": []}],
    )
    by_text = {item["text"]: item for item in merged}
    assert len(merged) == 5
    assert by_text["Món cũ"]["confidence"] == 0.6
    assert by_text["cá kho tộ"]["confidence"] == 0.85
    assert by_text["Nem rán"]["reviewed_by"] == "anh"
    assert by_text["3 năm Michelin"]["confidence"] == 0.55
    assert by_text["null conf"]["confidence"] == 0.4


def test_heavy_text_and_frame_boxes_use_embedded_frame_size() -> None:
    spans = [
        {
            "text": "Michelin",
            "confidence": 0.6,
            "keyframe": "scenes/x/rescan_003500ms",
            "frame_size": [576, 1024],
            "box": [[50.0, 200.0], [500.0, 200.0], [500.0, 350.0], [50.0, 350.0]],
        }
    ]
    assert frame_boxes(spans, lambda _k: None) == ((93, 375, 938, 657),)
    assert heavy_text(spans, lambda _k: None) is True


def test_confidence_threshold_filters_low_spans(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    assert DEFAULT_OCR_MIN_CONFIDENCE == pytest.approx(0.2)
    source = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source, start_ms=0, end_ms=1500)
    ocr = _RecordingOcr(
        [
            OcrSpan("nhiễu", 0.15, ((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0))),
            OcrSpan("3 năm liên tiếp", 0.25, ((0.0, 0.0), (20.0, 0.0), (20.0, 10.0), (0.0, 10.0))),
        ]
    )
    code = run_ocr_rescan(
        settings,
        factory=factory,
        ocr_factory=lambda _s: ocr,
        frame_extractor=_fake_extractor(),
        report=lambda _l: None,
    )
    assert code == 0
    stored = _scene(factory, scene_id).ocr or []
    assert [s["text"] for s in stored] == ["3 năm liên tiếp"]


def test_rescan_skips_animated_and_flow_sources_for_ocr(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    real_src = add_source(settings, factory)
    real_scene = add_scene(settings, factory, real_src, start_ms=0, end_ms=1500)
    with factory() as session:
        for origin in (SourceOrigin.ANIMATED.value, SourceOrigin.FLOW.value):
            src = SourceVideo(
                platform=SourcePlatform.MANUAL,
                file_path=f"raw/{origin}.mp4",
                hash=uuid.uuid4().hex * 2,
                import_status=SourceStatus.INDEXED,
                origin=origin,
            )
            session.add(src)
            session.flush()
            session.add(
                Scene(
                    id=uuid.uuid4(),
                    source_video_id=src.id,
                    start_ms=0,
                    end_ms=1500,
                    keyframes=[],
                    quality_scores=quality(),
                )
            )
        session.commit()

    targets = select_ocr_targets(factory, OCR_RESCAN_VERSION)
    assert [t.scene_id for t in targets] == [real_scene]


def test_rerun_skips_completed_scenes_and_resumes_after_batch_failure(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source = add_source(settings, factory)
    scene_ids = [
        add_scene(settings, factory, source, start_ms=i * 1500, end_ms=(i + 1) * 1500)
        for i in range(4)
    ]
    # 4 frames/1500ms scene -> batch_size=2 commits scenes 0,1 (calls 1..8), fails on scene 2
    failing_ocr = _RecordingOcr(
        [OcrSpan("Vị An", 0.7, ((0.0, 0.0), (50.0, 0.0), (50.0, 20.0), (0.0, 20.0)))],
        fail_on_call=9,
    )
    code1 = run_ocr_rescan(
        settings,
        factory=factory,
        batch_size=2,
        ocr_factory=lambda _s: failing_ocr,
        frame_extractor=_fake_extractor(),
        report=lambda _l: None,
    )
    assert code1 == 1
    assert (_scene(factory, scene_ids[0]).quality_scores or {}).get("ocr_rescan", {}).get(
        "version"
    ) == OCR_RESCAN_VERSION
    assert (_scene(factory, scene_ids[1]).quality_scores or {}).get("ocr_rescan", {}).get(
        "version"
    ) == OCR_RESCAN_VERSION
    assert "ocr_rescan" not in (_scene(factory, scene_ids[2]).quality_scores or {})

    resuming_ocr = _RecordingOcr(
        [OcrSpan("Vị An", 0.7, ((0.0, 0.0), (50.0, 0.0), (50.0, 20.0), (0.0, 20.0)))]
    )
    code2 = run_ocr_rescan(
        settings,
        factory=factory,
        batch_size=2,
        ocr_factory=lambda _s: resuming_ocr,
        frame_extractor=_fake_extractor(),
        report=lambda _l: None,
    )
    assert code2 == 0
    # Only scenes 2 and 3 (4 frames each = 8 calls) were processed
    assert len(resuming_ocr.calls) == 8

    third_ocr = _RecordingOcr()
    code3 = run_ocr_rescan(
        settings,
        factory=factory,
        ocr_factory=lambda _s: third_ocr,
        frame_extractor=_fake_extractor(),
        report=lambda _l: None,
    )
    assert code3 == 0
    assert third_ocr.calls == []


def test_dry_run_only_and_source_filter(settings: Settings, factory: sessionmaker[Session]) -> None:
    s1 = add_source(settings, factory)
    s2 = add_source(settings, factory)
    sc1 = add_scene(settings, factory, s1, start_ms=0, end_ms=1500)
    sc2 = add_scene(settings, factory, s2, start_ms=0, end_ms=1500)

    lines: list[str] = []
    code = run_rescan(
        settings,
        factory=factory,
        source_id=s1,
        dry_run=True,
        ocr_factory=lambda _s: (_ for _ in ()).throw(AssertionError("must not load ocr")),
        regions_factory=lambda _s, _f: (_ for _ in ()).throw(
            AssertionError("must not load regions")
        ),
        report=lines.append,
    )
    assert code == 0
    joined = "\n".join(lines)
    assert "1 cảnh" in joined
    assert "ocr_rescan" not in (_scene(factory, sc1).quality_scores or {})

    detector = _FakeDetector()
    ocr = _RecordingOcr()
    code_ocr = run_rescan(
        settings,
        factory=factory,
        only="ocr",
        source_id=s1,
        ocr_factory=lambda _s: ocr,
        regions_factory=lambda _s, _f: (_ for _ in ()).throw(AssertionError("regions skipped")),
        frame_extractor=_fake_extractor(),
        report=lambda _l: None,
    )
    assert code_ocr == 0
    assert "ocr_rescan" in (_scene(factory, sc1).quality_scores or {})
    assert "ocr_rescan" not in (_scene(factory, sc2).quality_scores or {})

    code_reg = run_rescan(
        settings,
        factory=factory,
        only="regions",
        source_id=s2,
        ocr_factory=lambda _s: (_ for _ in ()).throw(AssertionError("ocr skipped")),
        regions_factory=lambda s, f: RegionsStage(s, f, detector, motion=lambda *_a, **_k: None),
        report=lambda _l: None,
    )
    assert code_reg == 0
    assert _scene(factory, sc1).regions is None
    assert _scene(factory, sc2).regions is not None
