"""R3: text keeps off the dish and the faces of its scene (`Scene.regions`).

The regions are mapped into the 1080x1920 frame like burned-in text (cover, centre crop), the boxes
are padded by 8% of their size, and a text with no placement moves to a free default position when
it would cover them; a text that cannot get clear stays, and a face under it is warned
(`text_over_face`). Behind `render_text_looks`; no regions = the old graph."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft
from tests.unit.rendering.test_filtergraph import legacy_fixture

from vian_studio.config import Settings
from vian_studio.planning.display_text import is_display_safe
from vian_studio.planning.schemas import Panel, Placement, TimelineDraft
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
)
from vian_studio.rendering.region_avoid import (
    FACE_WARNING,
    PAD_SHARE,
    FrameRegions,
    RegionAssets,
    faces_under,
    frame_regions,
    pad_box,
    scene_region_assets,
    window_regions,
)
from vian_studio.rendering.source_text import overlaps
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
BOUNDS = make_bounds(20)
LAYOUTER = TextLayouter(ApproxMeasure())


def regions_json(**parts: Any) -> dict[str, Any]:
    return {"version": "v", "keyframe": "scenes/a/keyframe_01.webp", "boxes": [], **parts}


def face(box: list[float], score: float = 0.5) -> dict[str, Any]:
    return {"label": "face", "box": box, "score": score}


def bowl(box: list[float], score: float = 0.6) -> dict[str, Any]:
    return {"label": "bowl", "box": box, "score": score}


# ------------------------------------------------------------------ the pure parts
def test_pad_box_adds_a_share_of_the_box_on_each_side_and_stays_in_the_frame() -> None:
    assert PAD_SHARE == 0.08
    x0, y0, x1, y1 = pad_box((0.4, 0.4, 0.6, 0.6))
    assert (round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)) == (0.384, 0.384, 0.616, 0.616)
    assert pad_box((0.0, 0.0, 0.5, 0.5)) == (0.0, 0.0, 0.54, 0.54)
    assert pad_box((0.5, 0.5, 1.0, 1.0)) == (0.46, 0.46, 1.0, 1.0)


def test_a_vertical_keyframe_maps_one_to_one_and_faces_are_padded() -> None:
    regions = regions_json(faces=[face([0.25, 0.1, 0.5, 0.2])])
    found = frame_regions(regions, lambda _: (540, 960))
    assert found.faces_seen == ((270, 192, 540, 384),)
    left, top, right, bottom = found.faces[0]
    assert (left, top) < (270, 192) and (right, bottom) > (540, 384)
    assert left == round(270 - 0.08 * 270) or left == int(270 - 0.08 * 270)
    assert found.dish == ()


def test_a_wide_keyframe_is_covered_and_centre_cropped() -> None:
    # 1920x1080: the frame shows the middle 607.5 px of the width, scaled by 1920/1080
    regions = regions_json(faces=[face([0.45, 0.1, 0.55, 0.3])])
    found = frame_regions(regions, lambda _: (1920, 1080))
    [seen] = found.faces_seen
    assert 0 <= seen[0] < seen[2] <= 1080 and seen[1] == round(0.1 * 1080 * 1920 / 1080)
    # a face wholly in the cropped-away margin is not on screen
    margin = regions_json(faces=[face([0.0, 0.1, 0.1, 0.3])])
    assert frame_regions(margin, lambda _: (1920, 1080)).faces_seen == ()


def test_the_dish_boxes_are_padded_and_weak_ones_are_left_out() -> None:
    regions = regions_json(
        boxes=[bowl([0.2, 0.5, 0.8, 0.9], 0.6), bowl([0.0, 0.0, 0.1, 0.1], 0.2)],
        faces=[face([0.4, 0.1, 0.5, 0.15], 0.05)],  # under the face floor
    )
    found = frame_regions(regions, lambda _: (540, 960))
    assert len(found.dish) == 1 and found.faces == () and found.faces_seen == ()


def test_an_unknown_keyframe_size_reads_the_boxes_as_fractions_of_the_frame() -> None:
    found = frame_regions(regions_json(faces=[face([0.25, 0.1, 0.5, 0.2])]), lambda _: None)
    assert found.faces_seen == ((270, 192, 540, 384),)


@pytest.mark.parametrize("bad", [None, {}, "x", [], {"version": "v"}, {"faces": "oops"}])
def test_bad_or_missing_regions_give_nothing(bad: object) -> None:
    found = frame_regions(bad, lambda _: (540, 960))
    assert found == FrameRegions() and found.empty


def test_a_face_counts_as_covered_from_fifteen_percent_of_its_area() -> None:
    face_box = (100, 100, 200, 200)
    assert faces_under((100, 100, 200, 114), (face_box,)) == []  # 14%
    assert faces_under((100, 100, 200, 116), (face_box,)) == [face_box]  # 16%
    assert faces_under((300, 300, 400, 400), (face_box,)) == []


def test_window_regions_joins_the_clips_on_screen_in_the_window() -> None:
    a = FrameRegions(faces=((1, 1, 2, 2),), faces_seen=((1, 1, 2, 2),))
    b = FrameRegions(dish=((5, 5, 6, 6),))
    spans = [(0, 1000), (1000, 2000), (2000, 3000)]
    joined = window_regions(spans, [a, None, b], 500, 1500)
    assert joined.faces == a.faces and joined.dish == ()
    both = window_regions(spans, [a, None, b], 500, 2500)
    assert both.faces == a.faces and both.dish == b.dish
    assert window_regions(spans, [a, None, b], 1000, 2000).empty


def test_the_warning_words_are_plain_vietnamese() -> None:
    assert FACE_WARNING == "Có thể che mặt người"
    assert is_display_safe(FACE_WARNING)


def test_the_render_takes_from_the_regions_only_what_its_flags_ask_for(tmp_path: Path) -> None:
    pot = {"label": "pot", "label_vi": "nồi", "box": [0.2, 0.4, 0.8, 0.9], "score": 0.6}
    regions = regions_json(boxes=[pot], dish_center=[0.5, 0.65], faces=[face([0.4, 0.1, 0.6, 0.2])])

    def read(looks: bool = False, focus: bool = False, scene: object = regions) -> RegionAssets:
        settings = Settings(
            _env_file=None, data_root=tmp_path, render_text_looks=looks, render_region_focus=focus
        )
        return scene_region_assets(scene, settings)

    assert read() == RegionAssets()
    looks = read(looks=True)
    assert looks.dish == (0.5, 0.65) and looks.steam is None
    assert looks.avoid is not None and looks.avoid.faces and looks.avoid.dish
    focus = read(focus=True)
    assert focus.dish == (0.5, 0.65) and focus.avoid is None
    assert focus.steam == pytest.approx((0.5, 0.4875))
    assert read(True, True, None) == RegionAssets() and read(True, True, {}) == RegionAssets()


# ------------------------------------------------------------------ the renderer
def builder(looks: bool = True) -> FilterGraphBuilder:
    return FilterGraphBuilder(
        Settings(_env_file=None, render_fps=30, render_text_looks=looks), LAYOUTER
    )


def plain() -> TimelineDraft:
    """7 clips of 4 s; overlay 0 = the hook (0-2 s, top), 1 = the cta (at the end)."""
    return make_draft(BOUNDS)


def build(
    draft: TimelineDraft, regions: dict[str, FrameRegions] | None = None, looks: bool = True
) -> FfmpegPlan:
    assets = RenderAssets(
        clips={s: ClipAsset(SOURCE, True) for s in BOUNDS},
        font=FONT,
        region_avoid=regions or {},
    )
    return builder(looks).build(draft, assets, ffmpeg="ffmpeg", output=Path("out.mp4"))


def hook_box(plan: FfmpegPlan) -> tuple[int, int, int, int]:
    return plan.layouts[0].bounds


def faces_at(box: tuple[int, int, int, int]) -> FrameRegions:
    return FrameRegions(faces=(box,), faces_seen=(box,))


def first_scene(draft: TimelineDraft) -> str:
    return draft.timeline.tracks.video[0].scene_id


def warned(plan: FfmpegPlan) -> list[str]:
    return [w for w in plan.warnings if w.startswith("text_over_face")]


def test_no_regions_or_the_flag_off_keeps_the_exact_graph() -> None:
    draft = plain()
    base = build(draft)
    covering = {first_scene(draft): faces_at((0, 0, 1080, 1920))}
    assert build(draft, {}).filter_graph == base.filter_graph
    assert build(draft, {first_scene(draft): FrameRegions()}).filter_graph == base.filter_graph
    off = build(draft, covering, looks=False)
    assert off.filter_graph == build(draft, looks=False).filter_graph
    assert off.warnings == build(draft, looks=False).warnings


def test_the_legacy_graph_stays_with_regions_for_other_scenes() -> None:
    draft, assets = legacy_fixture()
    plan = builder(True).build(draft, assets, ffmpeg="ffmpeg", output=Path("out.mp4"))
    other = replace(assets, region_avoid={"not-a-scene": faces_at((0, 0, 1080, 1920))})
    again = builder(True).build(draft, other, ffmpeg="ffmpeg", output=Path("out.mp4"))
    assert again.filter_graph == plan.filter_graph


def test_the_hook_moves_off_a_face() -> None:
    draft = plain()
    base = build(draft)
    plan = build(draft, {first_scene(draft): faces_at(hook_box(base))})
    moved = plan.layouts[0]
    assert (moved.top, moved.left) != (base.layouts[0].top, base.layouts[0].left)
    assert not overlaps(moved.bounds, (hook_box(base),))
    assert warned(plan) == []
    assert plan.layouts[1:] == base.layouts[1:]  # the other texts are not on that clip


def test_the_hook_moves_off_a_dish() -> None:
    draft = plain()
    base = build(draft)
    covered = FrameRegions(dish=(hook_box(base),))
    plan = build(draft, {first_scene(draft): covered})
    assert not overlaps(plan.layouts[0].bounds, (hook_box(base),))
    assert warned(plan) == []


def test_a_face_far_from_the_text_leaves_the_graph_alone() -> None:
    draft = plain()
    far = {first_scene(draft): faces_at((0, 1500, 1080, 1700))}
    assert build(draft, far).filter_graph == build(draft).filter_graph


def test_a_dish_that_fills_the_frame_is_tolerated_but_the_face_is_still_avoided() -> None:
    draft = plain()
    base = build(draft)
    regions = FrameRegions(
        dish=((0, 0, 1080, 1920),), faces=(hook_box(base),), faces_seen=(hook_box(base),)
    )
    plan = build(draft, {first_scene(draft): regions})
    assert not overlaps(plan.layouts[0].bounds, (hook_box(base),))
    assert warned(plan) == []


def test_a_face_margin_gives_way_when_no_place_is_free_of_it() -> None:
    draft = plain()
    spots = {}
    for position in ("top", "middle", "bottom"):
        moved = draft.model_copy(deep=True)
        moved.timeline.tracks.text[0] = moved.timeline.tracks.text[0].model_copy(
            update={"position": position}
        )
        spots[position] = hook_box(build(moved))
    top, middle, bottom = spots["top"], spots["middle"], spots["bottom"]
    own = hook_box(build(draft))  # the style's own spot
    just_above = (0, bottom[1] - 120, 1080, bottom[1] - 30)  # 30 px clear; its margin is not
    upper = (middle[0], middle[1], middle[2], middle[1] + 150)  # blocks the middle, not the bottom
    seen = (own, top, upper, just_above)
    padded = (own, top, upper, (0, just_above[1] - 10, 1080, bottom[1] + 20))
    regions = FrameRegions(faces=padded, faces_seen=seen)
    plan = build(draft, {first_scene(draft): regions})
    assert plan.layouts[0].bounds == bottom  # the margin is dropped, the face itself is still clear
    assert warned(plan) == []


def test_a_text_that_cannot_get_clear_of_a_face_stays_and_warns() -> None:
    draft = plain()
    thirds = ((0, 0, 1080, 640), (0, 640, 1080, 1280), (0, 1280, 1080, 1920))
    everywhere = FrameRegions(faces=thirds, faces_seen=thirds)  # a face at every default place
    plan = build(draft, {first_scene(draft): everywhere})
    assert plan.layouts == build(draft).layouts
    [line] = warned(plan)
    assert "overlay 0" in line


def test_a_placed_text_is_never_moved_but_a_face_under_it_is_warned() -> None:
    draft = plain().model_copy(deep=True)
    draft.timeline.tracks.text[0] = draft.timeline.tracks.text[0].model_copy(
        update={"placement": Placement(x=0.5, y=0.5)}
    )
    base = build(draft)
    plan = build(draft, {first_scene(draft): faces_at(hook_box(base))})
    assert plan.layouts == base.layouts
    assert any(w.startswith("text_over_face: overlay 0") for w in plan.warnings)
    clear = build(draft, {first_scene(draft): faces_at((0, 1500, 1080, 1700))})
    assert warned(clear) == []


def test_a_dish_under_a_placed_text_is_not_warned() -> None:
    draft = plain().model_copy(deep=True)
    draft.timeline.tracks.text[0] = draft.timeline.tracks.text[0].model_copy(
        update={"placement": Placement(x=0.5, y=0.5)}
    )
    base = build(draft)
    plan = build(draft, {first_scene(draft): FrameRegions(dish=(hook_box(base),))})
    assert plan.layouts == base.layouts and warned(plan) == []


def test_a_clip_with_panels_gives_no_regions() -> None:
    draft = plain().model_copy(deep=True)
    video = draft.timeline.tracks.video
    other = video[1]
    panel = Panel.model_construct(
        scene_id=other.scene_id,
        source_in_ms=other.source_in_ms,
        source_out_ms=other.source_out_ms,
        label=None,
    )
    video[0] = video[0].model_copy(update={"layout": "split2", "panels": [panel]})
    base = build(draft)
    covered = {first_scene(draft): faces_at(hook_box(base))}
    # a split clip shows its scene smaller: the scene's boxes are not where the frame says
    assert build(draft, covered).filter_graph == base.filter_graph


def test_it_is_deterministic() -> None:
    draft = plain()
    box = hook_box(build(draft))
    regions = {first_scene(draft): faces_at(box)}
    assert build(draft, regions).filter_graph == build(draft, regions).filter_graph
