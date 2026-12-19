"""Steam after the lid comes off (phase B, task R1e): a clip's `steam_open_ms` is when the vapour
starts; a scene with a pot the lid detector could not vouch for draws no steam without it and warns
(`steam_needs_lid_time`), never an error. A video with no lid moment keeps its graph."""

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.display_text import is_display_safe
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
)
from vian_studio.rendering.overlays import (
    STEAM_DELAY_MS,
    STEAM_MAX_MS,
    STEAM_MIN_AFTER_OPEN_MS,
    steam_timing,
)
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter
from vian_studio.rendering.validator import TimelineValidator, ValidationIssue, _Collector

BOUNDS = make_bounds(20)
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
LAYOUTER = TextLayouter(ApproxMeasure())
CLIP = 3  # story clip 3 starts at 11000 ms and lasts 5000 ms


def draft_with(**clip_fields: Any) -> TimelineDraft:
    def edit(raw: dict[str, Any]) -> None:
        raw["timeline"]["tracks"]["video"][CLIP].update(steam=True, **clip_fields)

    return make_effect_draft(BOUNDS, edit, video_format="story")


def build(draft: TimelineDraft, lid_scenes: frozenset[str] = frozenset()) -> FfmpegPlan:
    builder = FilterGraphBuilder(
        Settings(_env_file=None, render_fps=30, render_steam=True), LAYOUTER
    )
    assets = RenderAssets(
        clips={s: ClipAsset(SOURCE, True) for s in BOUNDS},
        font=FONT,
        lid_time_scenes=lid_scenes,
    )
    return builder.build(
        draft, assets, quality=RenderQuality.REVIEW, ffmpeg="ffmpeg", output=Path("out.mp4")
    )


def start_of_steam(plan: FfmpegPlan) -> float:
    found = re.search(r"setpts=PTS\+([0-9.]+)/TB\[stm3\]", plan.filter_graph)
    assert found, plan.filter_graph
    return float(found.group(1))


# ---------------------------------------------------------------- the pure timing
def test_without_a_lid_moment_the_timing_is_what_it_was() -> None:
    assert steam_timing(11000, 5000) == (11100, 4000)
    assert steam_timing(0, 2000) == (100, 1900)
    assert steam_timing(0, 1499) is None


def test_the_steam_starts_at_the_lid_moment_and_lives_what_is_left() -> None:
    assert steam_timing(11000, 5000, 1_500) == (12_500, 3_500)
    assert steam_timing(11000, 5000, 0) == (11_100, STEAM_MAX_MS)  # never before the usual delay
    assert steam_timing(11000, 5000, 50) == (11_100, STEAM_MAX_MS)
    assert steam_timing(11000, 9000, 1_000) == (12_000, STEAM_MAX_MS)


def test_a_lid_moment_with_too_little_left_draws_nothing() -> None:
    assert STEAM_MIN_AFTER_OPEN_MS == 800 and STEAM_DELAY_MS == 100
    assert steam_timing(0, 5000, 5000 - STEAM_MIN_AFTER_OPEN_MS) == (4_200, 800)
    assert steam_timing(0, 5000, 5000 - STEAM_MIN_AFTER_OPEN_MS + 1) is None


# ---------------------------------------------------------------- the graph
def test_the_vapour_comes_on_after_the_lid_moment_and_not_before() -> None:
    plan = build(draft_with(steam_open_ms=2_000))
    assert start_of_steam(plan) == pytest.approx(13.0)  # 11 s + 2 s
    assert not any(w.startswith("steam_skipped") for w in plan.warnings)
    assert start_of_steam(build(draft_with())) == pytest.approx(11.1)


def test_a_pot_scene_without_a_lid_moment_draws_no_steam_and_warns() -> None:
    draft = draft_with()
    scene = draft.timeline.tracks.video[CLIP].scene_id
    plan = build(draft, frozenset({scene}))
    assert "[stm3]" not in plan.filter_graph
    assert any(
        w.startswith("steam_skipped: clip 3") and "steam_needs_lid_time" in w for w in plan.warnings
    )


def test_a_pot_scene_with_a_lid_moment_draws_its_steam() -> None:
    draft = draft_with(steam_open_ms=1_000)
    scene = draft.timeline.tracks.video[CLIP].scene_id
    plan = build(draft, frozenset({scene}))
    assert start_of_steam(plan) == pytest.approx(12.0)
    assert not any("steam_needs_lid_time" in w for w in plan.warnings)


def test_a_late_lid_moment_draws_no_steam_and_warns() -> None:
    plan = build(draft_with(steam_open_ms=4_500))
    assert "[stm3]" not in plan.filter_graph
    assert any(w.startswith("steam_skipped: clip 3") for w in plan.warnings)


def test_a_scene_that_is_not_a_pot_scene_is_unchanged() -> None:
    draft = draft_with()
    plain = build(draft)
    other = build(draft, frozenset({"another-scene"}))
    assert other.filter_graph == plain.filter_graph and other.warnings == plain.warnings


def test_the_lid_moment_does_not_change_the_length() -> None:
    plain = build(draft_with())
    moved = build(draft_with(steam_open_ms=2_000))
    assert moved.expected_duration_ms == plain.expected_duration_ms


# ---------------------------------------------------------------- the validator
def _rows(draft: TimelineDraft, regions: object) -> dict[str, Any]:
    rows: dict[str, Any] = {}
    for scene_id, bounds in BOUNDS.items():
        scene = SimpleNamespace(
            start_ms=bounds.start_ms,
            end_ms=bounds.end_ms,
            source_video_id=bounds.source_video_id,
            regions=regions if scene_id == draft.timeline.tracks.video[CLIP].scene_id else None,
            ocr=None,
        )
        # The validator reads the clip's origin (K4c-1: reading floor of animated cards).
        source = SimpleNamespace(origin="real", duration_ms=None, extracted_meta=None)
        rows[scene_id] = SimpleNamespace(scene=scene, source=source)
    return rows


def _lid_warnings(draft: TimelineDraft, regions: object) -> list[ValidationIssue]:
    found = _Collector()
    TimelineValidator._warnings(found, draft, _rows(draft, regions), "story")  # type: ignore[arg-type]
    return [issue for issue in found.issues if issue.code == "steam_needs_lid_time"]


POT = {
    "version": "v3",
    "keyframe": "k.jpg",
    "boxes": [{"label": "pot", "box": [0, 0, 1, 1], "score": 0.7, "steam_ok": False}],
}


def test_the_validator_warns_about_steam_on_a_pot_without_a_lid_moment() -> None:
    [issue] = _lid_warnings(draft_with(), POT)
    assert issue.severity == "warning" and issue.path == "tracks.video[3]"
    assert issue.message.startswith("Hơi nóng ở cảnh 4 sẽ không hiện")
    assert is_display_safe(issue.message)


def test_the_validator_is_quiet_with_a_lid_moment_or_a_bowl_or_no_regions() -> None:
    assert _lid_warnings(draft_with(steam_open_ms=1_000), POT) == []
    bowl = {
        "version": "v3",
        "keyframe": "k",
        "boxes": [{"label": "bowl", "box": [0, 0, 1, 1], "score": 0.7, "steam_ok": True}],
    }
    assert _lid_warnings(draft_with(), bowl) == []
    assert _lid_warnings(draft_with(), None) == []
