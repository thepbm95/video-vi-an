"""Collage layouts in the timeline contract: grid4 takes exactly three panels, side2 exactly one,
neither takes a label or a motion, and each video format allows exactly the layouts it declares."""

from collections.abc import Callable
from typing import Any

import pytest
from pydantic import ValidationError
from tests.helpers.planning import dish_claims, make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.planning.effects import LABEL_LAYOUTS, LAYOUTS, PANELS_PER_LAYOUT
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.prompts import LAYOUT_TEXT, effects_text

BOUNDS = make_bounds(20)  # 6 s scenes "scene-1".."scene-20"
IDS = list(BOUNDS)
TOP3_CLAIMS = dish_claims([(IDS[1], "Cá kho tộ"), (IDS[3], "Thịt kho tàu"), (IDS[5], "Canh chua")])
LABEL_RULE = "labels are only used with layout split2/split3"
Edit = Callable[[dict[str, Any]], None]


def errors(excinfo: pytest.ExceptionInfo[ValidationError]) -> str:
    return " | ".join(str(error["msg"]) for error in excinfo.value.errors())


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def panel(raw: dict[str, Any], index: int, scene: str, label: str | None = None) -> dict[str, Any]:
    """A panel showing `scene` exactly as long as clip `index` of the raw answer."""
    video = clip(raw, index)
    length = video["source_out_ms"] - video["source_in_ms"]
    start = BOUNDS[scene].start_ms
    item: dict[str, Any] = {
        "scene_id": scene,
        "source_in_ms": start,
        "source_out_ms": start + length,
    }
    if label is not None:
        item["label"] = label
    return item


def grid(count: int, *, label: str | None = None, clip_label: str | None = None) -> Edit:
    """A grid4 at clip 6 (top3) with `count` panels; `label` goes on the first panel."""

    def edit(raw: dict[str, Any]) -> None:
        panels = [panel(raw, 6, IDS[9 + n], label if n == 0 else None) for n in range(count)]
        fields: dict[str, Any] = {"layout": "grid4", "panels": panels}
        if clip_label is not None:
            fields["label"] = clip_label
        clip(raw, 6).update(**fields)

    return edit


def side(count: int, *, label: str | None = None, clip_label: str | None = None) -> Edit:
    """A side2 at clip 2 (story) with `count` panels; `label` goes on the first panel."""

    def edit(raw: dict[str, Any]) -> None:
        panels = [panel(raw, 2, IDS[9 + n], label if n == 0 else None) for n in range(count)]
        fields: dict[str, Any] = {"layout": "side2", "panels": panels}
        if clip_label is not None:
            fields["label"] = clip_label
        clip(raw, 2).update(**fields)

    return edit


def grid_draft(edit: Edit) -> Any:
    return make_effect_draft(BOUNDS, edit, video_format="top3", claims=TOP3_CLAIMS)


def side_draft(edit: Edit) -> Any:
    return make_effect_draft(BOUNDS, edit, video_format="story")


def test_the_panel_counts_of_the_new_layouts() -> None:
    assert PANELS_PER_LAYOUT["grid4"] == 3
    assert PANELS_PER_LAYOUT["side2"] == 1
    assert LABEL_LAYOUTS == frozenset({"split2", "split3"})


def test_grid4_needs_exactly_three_panels() -> None:
    ok = grid_draft(grid(3))
    assert ok.timeline.tracks.video[6].layout == "grid4"
    assert len(ok.timeline.tracks.video[6].panels) == 3
    with pytest.raises(ValidationError) as excinfo:
        grid_draft(grid(2))
    assert "layout 'grid4' of scene" in errors(excinfo)
    assert "needs 3 panel(s); got 2" in errors(excinfo)
    with pytest.raises(ValidationError) as excinfo:
        grid_draft(grid(4))
    assert "at most 3 items" in errors(excinfo)


def test_side2_needs_exactly_one_panel() -> None:
    ok = side_draft(side(1))
    assert ok.timeline.tracks.video[2].layout == "side2"
    for count in (0, 2):
        with pytest.raises(ValidationError) as excinfo:
            side_draft(side(count))
        assert f"needs 1 panel(s); got {count}" in errors(excinfo)


@pytest.mark.parametrize(
    ("edit_factory", "draft_of"),
    [
        (lambda: grid(3, clip_label="Món 1"), grid_draft),
        (lambda: grid(3, label="Món 2"), grid_draft),
        (lambda: side(1, clip_label="Món 1"), side_draft),
        (lambda: side(1, label="Món 2"), side_draft),
    ],
    ids=["grid4-clip-label", "grid4-panel-label", "side2-clip-label", "side2-panel-label"],
)
def test_labels_are_refused_on_the_new_layouts(
    edit_factory: Callable[[], Edit], draft_of: Callable[[Edit], Any]
) -> None:
    with pytest.raises(ValidationError) as excinfo:
        draft_of(edit_factory())
    assert LABEL_RULE in errors(excinfo)


def test_labels_still_work_on_split2() -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 2).update(
            layout="split2", label="Cận cảnh", panels=[panel(raw, 2, "scene-10", "Mâm cơm")]
        )

    timeline = make_effect_draft(BOUNDS, edit).timeline
    assert timeline.labels() == [("scene-3", "Cận cảnh"), ("scene-10", "Mâm cơm")]


@pytest.mark.parametrize(
    ("draft_of", "edit"),
    [
        (grid_draft, grid(3)),
        (side_draft, side(1)),
    ],
    ids=["grid4", "side2"],
)
def test_a_motion_is_refused_on_the_new_layouts(
    draft_of: Callable[[Edit], Any], edit: Edit
) -> None:
    def with_motion(raw: dict[str, Any]) -> None:
        edit(raw)
        clip(raw, 6 if draft_of is grid_draft else 2)["motion"] = "zoom_in"

    with pytest.raises(ValidationError) as excinfo:
        draft_of(with_motion)
    assert "motion is only used on one-panel clips" in errors(excinfo)


def test_each_format_keeps_its_layouts_and_adds_only_the_new_ones() -> None:
    before = {"story": {"split2"}, "top3": {"split3"}}
    added = {
        "story": {"side2", "pip", "polaroid"},
        "top3": {"grid4", "polaroid"},
        "kitchen": {"side2", "pip"},
        "fast_montage": {"grid4"},
        "guest_pov": {"pip"},
        "space": {"polaroid"},
    }
    for key, fmt in FORMATS.items():
        assert fmt.layouts == frozenset(before.get(key, set()) | added.get(key, set())), key
    assert FORMATS["story"].max_panel_clips == 2
    assert FORMATS["top3"].max_panel_clips == 1
    assert FORMATS["kitchen"].max_panel_clips == 1
    assert FORMATS["fast_montage"].max_panel_clips == 1


def test_a_grid4_clip_is_valid_in_top3_and_refused_in_story() -> None:
    assert grid_draft(grid(3)).timeline.tracks.video[6].layout == "grid4"
    with pytest.raises(ValidationError) as excinfo:
        make_effect_draft(BOUNDS, grid(3), video_format="story")
    assert "layout 'grid4' of scene" in errors(excinfo)
    assert "is not used in story" in errors(excinfo)


def test_a_side2_clip_is_valid_in_story_and_refused_in_top3() -> None:
    assert side_draft(side(1)).timeline.tracks.video[2].layout == "side2"
    with pytest.raises(ValidationError) as excinfo:
        make_effect_draft(BOUNDS, side(1), video_format="top3", claims=TOP3_CLAIMS)
    assert "layout 'side2' of scene" in errors(excinfo)
    assert "is not used in top3" in errors(excinfo)


def test_every_layout_but_single_has_its_prompt_line() -> None:
    assert set(LAYOUT_TEXT) == set(LAYOUTS) - {"single"}
    assert "grid4" in LAYOUT_TEXT["grid4"] and "side2" in LAYOUT_TEXT["side2"]


def test_the_format_prompts_name_the_new_layouts() -> None:
    assert "side2" in effects_text(FORMATS["kitchen"])
    assert "grid4" in effects_text(FORMATS["fast_montage"])
