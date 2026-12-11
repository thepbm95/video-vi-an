"""Backfill of regions for scenes indexed before the flag (intelligence/regions_backfill.py).

The detector and the motion pass are fakes: no model, no ffmpeg, no network. Each scene has one
keyframe, so the detector is called on the keyframe it would be given in the real pass.
"""

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.scenes import add_scene, add_source, make_factory, make_settings, quality

from vian_studio.config import Settings
from vian_studio.domain.errors import IntelligenceDependencyError
from vian_studio.intelligence.regions import RegionBox, RegionsStage, select_targets
from vian_studio.intelligence.regions_backfill import run_backfill
from vian_studio.models import Scene

CURRENT = "owlv2-test"


class FakeDetector:
    version = CURRENT
    model_id = "fake/owlv2"

    def __init__(self) -> None:
        self.calls: list[Path] = []

    def detect(self, image: Path, prompts: Any) -> list[RegionBox]:
        self.calls.append(image)
        return [RegionBox(label="bowl", box=(0.2, 0.4, 0.8, 0.9), score=0.5)]


def _stage_factory(detector: FakeDetector) -> Callable[[Settings, sessionmaker[Session]], Any]:
    def build(settings: Settings, factory: sessionmaker[Session]) -> RegionsStage:
        return RegionsStage(settings, factory, detector, motion=lambda *_a, **_k: None)

    return build


def _called_scenes(detector: FakeDetector) -> list[str]:
    return [path.parent.name for path in detector.calls]


def _regions(factory: sessionmaker[Session], scene_id: uuid.UUID) -> Any:
    with factory() as session:
        return session.get(Scene, scene_id).regions  # type: ignore[union-attr]


def _set_regions(factory: sessionmaker[Session], scene_id: uuid.UUID, data: Any) -> None:
    with factory() as session:
        session.get(Scene, scene_id).regions = data  # type: ignore[union-attr]
        session.commit()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # the flag stays off: the backfill is a hand-run command, not the import pass
    return make_settings(tmp_path, import_regions=False, regions_version=CURRENT)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def scenes(settings: Settings, factory: sessionmaker[Session]) -> dict[str, uuid.UUID]:
    """Four scenes of one source, in time order: no regions, an old version, the current
    version, and a blocked one (never eligible)."""
    source_id = add_source(settings, factory)
    found = {
        "missing": add_scene(settings, factory, source_id, start_ms=0),
        "old": add_scene(settings, factory, source_id, start_ms=2000),
        "current": add_scene(settings, factory, source_id, start_ms=4000),
        "blocked": add_scene(
            settings, factory, source_id, start_ms=6000, scores=quality(blocked=True)
        ),
    }
    _set_regions(factory, found["old"], {"version": "owlv2-old", "keyframe": "k", "boxes": []})
    current = {"version": CURRENT, "keyframe": "k", "boxes": []}
    _set_regions(factory, found["current"], current)
    return found


def test_by_default_only_scenes_without_regions_or_with_an_old_version_are_selected(
    factory: sessionmaker[Session], scenes: dict[str, uuid.UUID]
) -> None:
    targets = select_targets(factory, CURRENT)
    assert [t.scene_id for t in targets] == [scenes["missing"], scenes["old"]]


def test_no_only_missing_selects_every_eligible_scene(
    factory: sessionmaker[Session], scenes: dict[str, uuid.UUID]
) -> None:
    targets = select_targets(factory, CURRENT, only_missing=False)
    assert [t.scene_id for t in targets] == [scenes["missing"], scenes["old"], scenes["current"]]


def test_limit_takes_the_first_scenes_in_time_order(
    factory: sessionmaker[Session], scenes: dict[str, uuid.UUID]
) -> None:
    assert [t.scene_id for t in select_targets(factory, CURRENT, limit=1)] == [scenes["missing"]]


def test_dry_run_prints_the_count_and_builds_nothing_nor_writes(
    settings: Settings, factory: sessionmaker[Session], scenes: dict[str, uuid.UUID]
) -> None:
    lines: list[str] = []

    def no_detector(*_args: Any) -> RegionsStage:
        raise AssertionError("a dry run must not load the detector")

    code = run_backfill(
        settings, factory=factory, dry_run=True, stage_factory=no_detector, report=lines.append
    )
    assert code == 0
    assert "2 cảnh" in "\n".join(lines)
    assert _regions(factory, scenes["missing"]) is None
    assert _regions(factory, scenes["old"])["version"] == "owlv2-old"


def test_a_run_writes_only_the_selected_scenes_and_a_rerun_finds_nothing(
    settings: Settings, factory: sessionmaker[Session], scenes: dict[str, uuid.UUID]
) -> None:
    detector = FakeDetector()
    code = run_backfill(
        settings, factory=factory, stage_factory=_stage_factory(detector), report=lambda _l: None
    )
    assert code == 0
    assert _called_scenes(detector) == [str(scenes["missing"]), str(scenes["old"])]
    assert _regions(factory, scenes["missing"])["version"] == CURRENT
    assert _regions(factory, scenes["old"])["version"] == CURRENT
    assert _regions(factory, scenes["current"]) == {
        "version": CURRENT,
        "keyframe": "k",
        "boxes": [],
    }

    again = FakeDetector()
    assert (
        run_backfill(
            settings, factory=factory, stage_factory=_stage_factory(again), report=lambda _l: None
        )
        == 0
    )
    assert again.calls == []


def test_an_interrupted_run_resumes_without_redoing_finished_scenes(
    settings: Settings, factory: sessionmaker[Session], scenes: dict[str, uuid.UUID]
) -> None:
    detector = FakeDetector()
    run_backfill(
        settings,
        factory=factory,
        limit=1,
        stage_factory=_stage_factory(detector),
        report=lambda _l: None,
    )
    assert _called_scenes(detector) == [str(scenes["missing"])]
    run_backfill(
        settings, factory=factory, stage_factory=_stage_factory(detector), report=lambda _l: None
    )
    assert _called_scenes(detector) == [str(scenes["missing"]), str(scenes["old"])]


def test_no_only_missing_redoes_the_scenes_of_the_current_version(
    settings: Settings, factory: sessionmaker[Session], scenes: dict[str, uuid.UUID]
) -> None:
    detector = FakeDetector()
    run_backfill(
        settings,
        factory=factory,
        only_missing=False,
        stage_factory=_stage_factory(detector),
        report=lambda _l: None,
    )
    assert _called_scenes(detector) == [
        str(scenes["missing"]),
        str(scenes["old"]),
        str(scenes["current"]),
    ]


def test_progress_is_reported_per_scene(
    settings: Settings, factory: sessionmaker[Session], scenes: dict[str, uuid.UUID]
) -> None:
    lines: list[str] = []
    run_backfill(
        settings,
        factory=factory,
        stage_factory=_stage_factory(FakeDetector()),
        report=lines.append,
    )
    progress = [line for line in lines if line.startswith("[")]
    assert len(progress) == 2
    assert progress[0].startswith("[1/2]") and progress[1].startswith("[2/2]")


def test_a_missing_ml_extra_exits_2_and_writes_nothing(
    settings: Settings, factory: sessionmaker[Session], scenes: dict[str, uuid.UUID]
) -> None:
    def no_ml(*_args: Any) -> RegionsStage:
        raise IntelligenceDependencyError("cần cài extra ml")

    lines: list[str] = []
    code = run_backfill(settings, factory=factory, stage_factory=no_ml, report=lines.append)
    assert code == 2
    assert any("ml" in line for line in lines)
    assert _regions(factory, scenes["missing"]) is None


def test_a_detector_of_another_version_is_refused_before_any_write(
    settings: Settings, factory: sessionmaker[Session], scenes: dict[str, uuid.UUID]
) -> None:
    # the selection is by version: a detector writing another one would be re-selected forever
    other = FakeDetector()
    other.version = "owlv2-other"
    lines: list[str] = []
    code = run_backfill(
        settings, factory=factory, stage_factory=_stage_factory(other), report=lines.append
    )
    assert code == 2
    assert other.calls == []
    assert _regions(factory, scenes["missing"]) is None
