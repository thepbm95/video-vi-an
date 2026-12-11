"""Effects through RenderService with real FFmpeg: panel scenes are resolved, checked and
counted; the end card comes from the saved info, or is skipped with a mild warning."""

import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.helpers.render_env import build_env
from tests.helpers.render_seed import Library
from tests.helpers.scenes import make_settings

from vian_studio.brand.restaurant import Branch, RestaurantInfo, save_restaurant_info
from vian_studio.config import Settings
from vian_studio.models import Scene, SceneUsage
from vian_studio.planning.effects import END_CARD_MS
from vian_studio.rendering.filtergraph import RenderQuality
from vian_studio.rendering.service import TimelineInvalidError

FRAME_MS = 1000 / 30
INFO = RestaurantInfo(
    display_name="Nhà hàng Vị An",
    branches=[Branch(name="Cơ sở 1", address="12 Phố Huế, Hà Nội")],
    hotline="0912 345 678",
)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, render_preset="ultrafast", render_fps=30)


def effects(raw: dict[str, Any], library: Library) -> None:
    """pop hook, zoom on clip 0, clip 2 split2 with the extra scene below, end card on."""
    raw["timeline"]["tracks"]["text"][0]["animation"] = "pop"
    video = raw["timeline"]["tracks"]["video"]
    video[0]["motion"] = "zoom_in"
    third = video[2]
    scene = library.scene_ids[5]
    start = library.bounds[scene].start_ms
    length = third["source_out_ms"] - third["source_in_ms"]
    panel = {"scene_id": scene, "source_in_ms": start, "source_out_ms": start + length}
    third.update(layout="split2", panels=[{**panel, "label": "Ô dưới"}])
    raw["timeline"]["end_card"] = True


def test_a_review_render_with_effects_and_the_end_card(
    settings: Settings, media_sources: list[Path]
) -> None:
    env = build_env(settings, media_sources, extra_scenes=1, edit=effects)
    with env.factory() as session:
        save_restaurant_info(session, INFO)
        session.commit()
    artifact = env.service.render(env.timeline_id, RenderQuality.REVIEW)
    body = env.draft.timeline.duration_ms
    assert artifact.expected_duration_ms == body + END_CARD_MS
    assert artifact.end_card_ms == END_CARD_MS
    assert abs(artifact.duration_ms - (body + END_CARD_MS)) <= FRAME_MS + 1
    assert not any(w.startswith("end_card_skipped") for w in artifact.warnings)
    with env.factory() as session:
        used = {str(row.scene_id) for row in session.scalars(select(SceneUsage))}
    assert used == set(env.library.scene_ids)  # 5 clip scenes + the panel scene
    report = env.qc.check(
        artifact.path,
        env.draft.timeline,
        quality=RenderQuality.REVIEW,
        expected_duration_ms=artifact.expected_duration_ms,
        end_card_ms=artifact.end_card_ms,
    )
    codes = {finding.code for finding in report.findings}
    assert not codes & {"duration", "duration_mismatch", "black_frames", "text_overflow"}, codes


def test_without_saved_info_the_video_has_no_card_and_says_so(
    settings: Settings, media_sources: list[Path]
) -> None:
    env = build_env(settings, media_sources, extra_scenes=1, edit=effects)
    artifact = env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    assert artifact.expected_duration_ms == env.draft.timeline.duration_ms
    assert artifact.end_card_ms == 0
    assert any(w.startswith("end_card_skipped") for w in artifact.warnings)


def test_info_too_long_for_the_card_skips_it_with_a_warning_not_an_error(
    settings: Settings, media_sources: list[Path]
) -> None:
    env = build_env(settings, media_sources, extra_scenes=1, edit=effects)
    too_long = INFO.model_copy(update={"display_name": "Vị" * 30})
    with env.factory() as session:
        save_restaurant_info(session, too_long)
        session.commit()
    artifact = env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    assert artifact.end_card_ms == 0
    assert any(w.startswith("end_card_skipped") for w in artifact.warnings)


def test_a_blocked_panel_scene_stops_the_render_before_any_file(
    settings: Settings, media_sources: list[Path]
) -> None:
    env = build_env(settings, media_sources, extra_scenes=1, edit=effects)
    with env.factory() as session:
        scene = session.get(Scene, uuid.UUID(env.library.scene_ids[5]))
        assert scene is not None
        scene.quality_scores = {**(scene.quality_scores or {}), "blocked": True}
        session.commit()
    with pytest.raises(TimelineInvalidError) as excinfo:
        env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    assert "scene_blocked" in {issue.code for issue in excinfo.value.report.errors}
    assert env.rows() == []
