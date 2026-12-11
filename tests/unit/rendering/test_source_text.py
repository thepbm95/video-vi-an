"""T11-fix: text keeps clear of the text that is already burned into a clip (Scene.ocr boxes).

The OCR gives 4 points per span in the keyframe's pixels; they are mapped into the 1080x1920
frame the way the renderer fits a clip (cover, centred crop). A text with no placement moves to
a free default position (top / middle / bottom) when it would cover that text, else it stays and
`text_over_source_text` is warned. Behind `render_text_looks`; no boxes = the old graph."""

import math
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft
from tests.unit.rendering.test_filtergraph import legacy_fixture

from vian_studio.config import Settings
from vian_studio.planning.display_text import is_display_safe
from vian_studio.planning.schemas import Placement, TimelineDraft
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
)
from vian_studio.rendering.source_text import (
    OVERLAP_WARNING,
    boxes_in_window,
    clip_spans,
    frame_boxes,
    free_position,
    overlaps,
)
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
BOUNDS = make_bounds(20)
LAYOUTER = TextLayouter(ApproxMeasure())


def quad(left: float, top: float, right: float, bottom: float) -> list[list[float]]:
    return [[left, top], [right, top], [right, bottom], [left, bottom]]


def span(box: list[list[float]], keyframe: str = "scenes/a/keyframe_01.webp") -> dict[str, Any]:
    return {"text": "Bao nhiêu tiền", "confidence": 0.9, "keyframe": keyframe, "box": box}


# ------------------------------------------------------------------ boxes in the frame
def test_a_vertical_keyframe_maps_one_to_one_scaled_to_the_frame() -> None:
    # a 540x960 keyframe: every pixel is two frame pixels
    boxes = frame_boxes([span(quad(50, 100, 250, 160))], lambda _: (540, 960))
    assert boxes == ((100, 200, 500, 320),)


def test_a_wide_keyframe_is_covered_and_centre_cropped_like_the_renderer() -> None:
    # 1920x1080 -> scale 1920/1080 = 1.7778, the frame shows the middle 607.5 px of the width
    [box] = frame_boxes([span(quad(900, 100, 1000, 200))], lambda _: (1920, 1080))
    assert box[0] == math.floor((900 - (1920 - 607.5) / 2) * 1920 / 1080)
    assert box[1] == math.floor(100 * 1920 / 1080)
    # text wholly in the cropped-away margin is not on screen
    assert frame_boxes([span(quad(10, 100, 100, 200))], lambda _: (1920, 1080)) == ()


def test_a_box_half_outside_the_frame_is_cut_to_it() -> None:
    [box] = frame_boxes([span(quad(500, 100, 600, 200))], lambda _: (540, 960))
    assert box[2] == 1080


@pytest.mark.parametrize(
    "ocr",
    [
        None,
        [],
        [{"text": "chỉ có chữ"}],  # text without a box
        [{"text": "x", "box": "oops"}],
        [{"text": "x", "box": [[1, 2]], "keyframe": "k"}],
        [{"text": "x", "box": [[0, 0], [1, 1], [2, "a"], [3, 3]], "keyframe": "k"}],
        ["text only"],
    ],
)
def test_ocr_without_a_usable_box_gives_no_boxes(ocr: Any) -> None:
    assert frame_boxes(ocr, lambda _: (540, 960)) == ()


def test_an_unreadable_keyframe_gives_no_box() -> None:
    assert frame_boxes([span(quad(0, 0, 10, 10))], lambda _: None) == ()


def test_keyframe_sizes_are_read_from_the_data_folder_once(tmp_path: Path) -> None:
    from PIL import Image

    from vian_studio.rendering.source_text import scene_source_boxes

    settings = Settings(_env_file=None, data_root=tmp_path)  # type: ignore[call-arg]
    folder = tmp_path / "scenes" / "a"
    folder.mkdir(parents=True)
    Image.new("RGB", (540, 960)).save(folder / "keyframe_01.webp")
    ocr = [
        span(quad(50, 100, 250, 160)),
        span(quad(0, 0, 10, 10), keyframe="scenes/a/missing.webp"),
        span(quad(0, 0, 10, 10), keyframe="../outside.webp"),
    ]
    cache: dict[str, tuple[int, int] | None] = {}
    assert scene_source_boxes(ocr, settings, cache) == ((100, 200, 500, 320),)
    assert cache["scenes/a/keyframe_01.webp"] == (540, 960)
    assert cache["scenes/a/missing.webp"] is None and cache["../outside.webp"] is None


# ------------------------------------------------------------------ windows and overlap
def test_clip_spans_and_the_boxes_under_a_window() -> None:
    spans = clip_spans([4000, 4000, 4000])
    assert spans == [(0, 4000), (4000, 8000), (8000, 12000)]
    per_clip = [((1, 2, 3, 4),), (), ((5, 6, 7, 8),)]
    assert boxes_in_window(spans, per_clip, 0, 2000) == ((1, 2, 3, 4),)
    assert boxes_in_window(spans, per_clip, 3000, 9000) == ((1, 2, 3, 4), (5, 6, 7, 8))
    assert boxes_in_window(spans, per_clip, 4000, 8000) == ()  # touching is not under
    assert boxes_in_window(spans, per_clip, 12000, 15000) == ()  # the end card


def test_overlap_counts_the_clearance() -> None:
    box = ((100, 100, 200, 200),)
    assert overlaps((150, 150, 300, 300), box)
    assert not overlaps((300, 300, 400, 400), box)
    assert overlaps((205, 100, 300, 200), box)  # 5 px apart: too close
    assert not overlaps((260, 100, 300, 200), box)


# ------------------------------------------------------------------ choosing a position
def spots(**by_position: tuple[int, int, int, int]) -> Any:
    return lambda position: by_position.get(position or "none")


def test_a_clear_position_stays() -> None:
    pick = free_position("top", spots(top=(0, 0, 10, 10)), ((500, 500, 600, 600),))
    assert pick == ("top", True)


def test_a_covered_position_moves_to_the_nearest_free_one() -> None:
    at = spots(top=(0, 200, 100, 300), middle=(0, 900, 100, 1000), bottom=(0, 1300, 100, 1400))
    blocked = ((0, 250, 100, 280),)
    assert free_position("top", at, blocked) == ("middle", True)
    blocked2 = ((0, 250, 100, 280), (0, 950, 100, 980))
    assert free_position("top", at, blocked2) == ("bottom", True)


def test_a_none_position_is_the_style_default_and_tried_first() -> None:
    at = spots(none=(0, 200, 100, 300), top=(0, 200, 100, 300), bottom=(0, 1300, 100, 1400))
    assert free_position(None, at, ((0, 500, 100, 600),)) == (None, True)
    assert free_position(None, at, ((0, 250, 100, 280),)) == ("bottom", True)


def test_when_every_position_is_covered_it_stays_and_says_so() -> None:
    at = spots(top=(0, 200, 100, 300), middle=(0, 900, 100, 1000), bottom=(0, 1300, 100, 1400))
    blocked = ((0, 0, 1080, 1920),)
    assert free_position("middle", at, blocked) == ("middle", False)


def test_a_position_that_does_not_fit_is_not_a_choice() -> None:
    at = spots(top=(0, 200, 100, 300), middle=None, bottom=None)
    assert free_position("top", at, ((0, 250, 100, 280),)) == ("top", False)


def test_the_words_are_plain_vietnamese() -> None:
    assert OVERLAP_WARNING == "Đè lên chữ có sẵn trong clip"
    assert is_display_safe(OVERLAP_WARNING)


# ------------------------------------------------------------------ the renderer
def builder(looks: bool = True) -> FilterGraphBuilder:
    return FilterGraphBuilder(
        Settings(_env_file=None, render_fps=30, render_text_looks=looks), LAYOUTER
    )


def plain() -> TimelineDraft:
    """7 clips of 4 s; overlay 0 = the hook (0-2 s, top), 1 = the cta (at the end)."""
    return make_draft(BOUNDS)


def build(
    draft: TimelineDraft, source_text: dict[str, Any] | None = None, looks: bool = True
) -> FfmpegPlan:
    assets = RenderAssets(
        clips={s: ClipAsset(SOURCE, True) for s in BOUNDS},
        font=FONT,
        **({} if source_text is None else {"source_text": source_text}),
    )
    return builder(looks).build(draft, assets, ffmpeg="ffmpeg", output=Path("out.mp4"))


def hook_top(plan: FfmpegPlan) -> int:
    return plan.layouts[0].top


def test_no_source_text_or_the_flag_off_keeps_the_exact_graph() -> None:
    draft = plain()
    base = build(draft)
    first = draft.timeline.tracks.video[0].scene_id
    covering = {first: ((0, 0, 1080, 1920),)}
    assert build(draft, {}).filter_graph == base.filter_graph
    assert (
        build(draft, covering, looks=False).filter_graph == build(draft, looks=False).filter_graph
    )
    assert build(draft, covering, looks=False).warnings == build(draft, looks=False).warnings


def test_the_legacy_graph_stays_with_the_flag_on_and_boxes_for_other_scenes() -> None:
    draft, assets = legacy_fixture()
    plan = builder(True).build(draft, assets, ffmpeg="ffmpeg", output=Path("out.mp4"))
    other = replace(assets, source_text={"not-a-scene": ((0, 0, 1080, 1920),)})
    again = builder(True).build(draft, other, ffmpeg="ffmpeg", output=Path("out.mp4"))
    assert again.filter_graph == plan.filter_graph


def test_the_hook_moves_off_a_burned_in_title() -> None:
    draft = plain()
    base = build(draft)
    first = draft.timeline.tracks.video[0].scene_id
    hook = base.layouts[0]
    title = (hook.left, hook.top, hook.left + hook.width, hook.top + hook.height)
    plan = build(draft, {first: (title,)})
    moved = plan.layouts[0]
    assert (moved.top, moved.left) != (hook.top, hook.left)
    assert not overlaps(moved.bounds, (title,))
    assert not any(w.startswith("text_over_source_text") for w in plan.warnings)
    assert plan.layouts[1:] == base.layouts[1:]  # the other texts are not on that clip


def test_text_over_a_clip_with_boxes_elsewhere_is_left_alone() -> None:
    draft = plain()
    first = draft.timeline.tracks.video[0].scene_id
    far = {first: ((0, 1500, 1080, 1560),)}  # below the hook, above nothing
    assert build(draft, far).filter_graph == build(draft).filter_graph


def test_a_text_that_cannot_get_clear_stays_and_warns() -> None:
    draft = plain()
    first = draft.timeline.tracks.video[0].scene_id
    plan = build(draft, {first: ((0, 0, 1080, 1920),)})
    assert plan.layouts == build(draft).layouts
    warned = [w for w in plan.warnings if w.startswith("text_over_source_text")]
    assert len(warned) == 1 and "overlay 0" in warned[0]


def test_a_placed_text_is_never_moved_but_the_overlap_is_warned() -> None:
    draft = plain().model_copy(deep=True)
    draft.timeline.tracks.text[0] = draft.timeline.tracks.text[0].model_copy(
        update={"placement": Placement(x=0.5, y=0.5)}
    )
    first = draft.timeline.tracks.video[0].scene_id
    plan = build(draft, {first: ((0, 800, 1080, 1100),)})
    assert plan.layouts == build(draft).layouts
    assert any(w.startswith("text_over_source_text: overlay 0") for w in plan.warnings)


def test_it_is_deterministic() -> None:
    draft = plain()
    first = draft.timeline.tracks.video[0].scene_id
    boxes = {first: ((60, 280, 1020, 420),)}
    assert build(draft, boxes).filter_graph == build(draft, boxes).filter_graph
    assert re.search(r"text_over_source_text", " ".join(build(draft, boxes).warnings)) is None
