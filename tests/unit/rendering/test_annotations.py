"""Rings and arrows (T11g): the pictures are drawn by code and are the same every time, the ink
keeps to the safe zone, an arrow starts at the edge of its text and ends short of the target,
and the draw-on is a geq cut to its window."""

import io
import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import Annotation, TimelineDraft
from vian_studio.rendering.annotations import (
    ARROW_GAP,
    RING_BASE_H,
    AnnotationPlan,
    annotation_chains,
    draw_annotation,
    draw_on_geq,
    ink_in_safe_zone,
    ink_rect,
    place_annotations,
    resolve,
    safe_rect,
)
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
)
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
BOUNDS = make_bounds(20)
LAYOUTER = TextLayouter(ApproxMeasure(), balance=True)


def ann(**fields: Any) -> Annotation:
    values: dict[str, Any] = {"kind": "ring", "placement": {"x": 0.5, "y": 0.5}}
    values.update(fields)
    return Annotation.model_validate(values)


def spec_of(annotation: Annotation, text: tuple[float, float, float, float] | None = None) -> Any:
    spec = resolve(annotation, text)
    assert not isinstance(spec, str), spec
    return spec


def draft_with(*annotations: dict[str, Any], clip: int = 1) -> TimelineDraft:
    def edit(raw: dict[str, Any]) -> None:
        raw["timeline"]["tracks"]["video"][clip]["annotations"] = list(annotations)

    return make_effect_draft(BOUNDS, edit)


def build(draft: TimelineDraft, **settings: Any) -> FfmpegPlan:
    config = Settings(_env_file=None, render_fps=30, **{"render_text_looks": True, **settings})
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    return FilterGraphBuilder(config, LAYOUTER).build(
        draft, assets, quality=RenderQuality.REVIEW, ffmpeg="ffmpeg", output=Path("out.mp4")
    )


# ---------------------------------------------------------------- the pictures
def test_the_same_annotation_gives_the_same_bytes() -> None:
    a = draw_annotation(spec_of(ann(aspect=1.5)))
    draw_annotation.cache_clear()
    b = draw_annotation(spec_of(ann(aspect=1.5)))
    assert a.png == b.png and (a.left, a.top) == (b.left, b.top)
    other = draw_annotation(spec_of(ann(aspect=1.5, color="beige")))
    assert other.png != a.png  # another pen colour, another picture


def test_a_ring_is_an_ellipse_of_the_size_the_placement_says() -> None:
    wide = ink_rect(spec_of(ann(aspect=1.6, placement={"x": 0.5, "y": 0.5, "scale": 1.0})))
    width, height = wide[2] - wide[0], wide[3] - wide[1]
    assert abs(height - RING_BASE_H) < 0.14 * RING_BASE_H  # the hand wobbles, the size holds
    assert 1.4 < width / height < 1.9
    big = ink_rect(spec_of(ann(placement={"x": 0.5, "y": 0.5, "scale": 1.5})))
    assert (big[3] - big[1]) > 1.3 * height  # scale 1.5 draws a bigger ring


def test_a_turned_ring_is_an_oblique_ellipse() -> None:
    flat = ink_rect(spec_of(ann(aspect=2.0)))
    turned = ink_rect(spec_of(ann(aspect=2.0, placement={"x": 0.5, "y": 0.5, "rotation": 30})))
    assert (turned[2] - turned[0]) < (flat[2] - flat[0])  # a turned long ring is narrower ...
    assert (turned[3] - turned[1]) > (flat[3] - flat[1])  # ... and taller


def test_the_png_is_transparent_round_the_ink_and_has_two_strokes() -> None:
    picture = draw_annotation(spec_of(ann()))
    image = Image.open(io.BytesIO(picture.png)).convert("RGBA")
    assert image.size == (picture.width, picture.height)
    assert image.getpixel((0, 0))[3] == 0
    alpha = image.getchannel("A")
    inner = image.getpixel((picture.width // 2, picture.height // 2))
    assert inner[3] == 0  # a ring is hollow
    assert alpha.getbbox() is not None
    # the colour of the pen is there (earth orange by default)
    pixels = np.asarray(image).reshape(-1, 4)
    solid = pixels[pixels[:, 3] == 255]
    assert len(solid) and (abs(solid[:, 0].astype(int) - 224) < 12).any()


def test_the_ink_keeps_to_the_safe_zone_or_not() -> None:
    assert ink_in_safe_zone(ink_rect(spec_of(ann())))
    left, top, right, bottom = safe_rect()
    assert not ink_in_safe_zone(ink_rect(spec_of(ann(placement={"x": 0.02, "y": 0.5}))))
    assert not ink_in_safe_zone(ink_rect(spec_of(ann(placement={"x": 0.5, "y": 0.95}))))
    assert (left, top, right, bottom) == (120, 200, 960, 1440)


# ---------------------------------------------------------------- arrows
def test_an_arrow_from_a_text_starts_at_its_edge_and_stops_short_of_the_target() -> None:
    box = (240.0, 400.0, 840.0, 520.0)
    arrow = ann(
        kind="arrow", text_ref=0, target={"x": 0.5, "y": 0.6}, placement={"x": 0.5, "y": 0.6}
    )
    spec = spec_of(arrow, box)
    assert spec.tail is not None and spec.tip is not None
    assert abs(spec.tail[1] - (520 + ARROW_GAP)) < 1 and 240 <= spec.tail[0] <= 840
    assert abs(math.dist(spec.tip, (540, 1152)) - ARROW_GAP) < 1  # short of the target
    picture = draw_annotation(spec)
    assert picture.kind == "arrow" and picture.sweep[1] > 0.9  # drawn on downwards


def test_an_arrow_is_not_drawn_when_it_has_nowhere_to_go() -> None:
    box = (240.0, 400.0, 840.0, 520.0)
    inside = ann(
        kind="arrow", text_ref=0, target={"x": 0.5, "y": 0.24}, placement={"x": 0.5, "y": 0.5}
    )
    assert isinstance(resolve(inside, box), str)  # the target is inside the text box
    no_text = ann(
        kind="arrow", text_ref=0, target={"x": 0.5, "y": 0.6}, placement={"x": 0.5, "y": 0.5}
    )
    assert isinstance(resolve(no_text, None), str)  # the text is not on screen as a box
    near = ann(kind="arrow", target={"x": 0.5, "y": 0.51}, placement={"x": 0.5, "y": 0.5})
    assert isinstance(resolve(near, None), str)  # too short


def test_a_free_arrow_points_down_turned_by_its_rotation() -> None:
    spec = spec_of(ann(kind="arrow", placement={"x": 0.5, "y": 0.4, "rotation": 0}))
    left, top, right, bottom = ink_rect(spec)
    assert bottom - top > 250 and right - left < 150  # long and thin
    turned = spec_of(ann(kind="arrow", placement={"x": 0.5, "y": 0.4, "rotation": 30}))
    assert ink_rect(turned)[2] - ink_rect(turned)[0] > right - left  # leans sideways


# ---------------------------------------------------------------- what the video draws
def test_the_plan_names_the_clip_the_window_and_the_files() -> None:
    draft = draft_with({"kind": "ring", "placement": {"x": 0.5, "y": 0.5}, "start_ms": 500})
    plans, problems = place_annotations(draft.timeline, LAYOUTER, None)
    assert not problems and len(plans) == 1
    clip = draft.timeline.tracks.video[1]
    assert plans[0].clip == 1 and plans[0].start_ms == clip.timeline_in_ms + 500
    assert plans[0].life_ms == clip.duration_ms - 500
    assert plans[0].file_name == "annotation_01_0.png"


def test_what_cannot_be_drawn_is_left_out_with_a_reason() -> None:
    draft = draft_with(
        {"kind": "ring", "placement": {"x": 0.02, "y": 0.5}},
        {"kind": "ring", "placement": {"x": 0.5, "y": 0.5}, "start_ms": 0, "end_ms": 300},
    )
    plans, problems = place_annotations(draft.timeline, LAYOUTER, None)
    assert plans == []
    assert [p.code for p in problems] == ["annotation_skipped"] * 2
    assert "safe zone" in problems[0].message and "briefly" in problems[1].message
    assert problems[0].path == "tracks.video[1].annotations[0]"


def test_a_clip_without_annotations_changes_nothing_in_the_graph() -> None:
    plain = build(make_effect_draft(BOUNDS, lambda raw: None))
    assert "annotation" not in plain.filter_graph and "van" not in plain.filter_graph
    assert not any(s.name.startswith("annotation_") for s in plain.staged)


def test_the_flag_off_draws_nothing_and_on_draws_the_ring_over_its_window() -> None:
    draft = draft_with({"kind": "ring", "placement": {"x": 0.5, "y": 0.5}, "aspect": 1.4})
    off = build(draft, render_text_looks=False)
    assert "annotation" not in off.filter_graph and not off.warnings
    on = build(draft)
    clip = draft.timeline.tracks.video[1]
    assert any(s.name == "annotation_01_0.png" and s.data for s in on.staged)
    geq = [c for c in on.filter_graph.split(";") if "geq=" in c]
    assert len(geq) == 1 and "atan2" in geq[0]
    assert "trim=start=0.150:duration=0.800" in geq[0]  # only the draw-on window runs the geq
    start = f"{(clip.timeline_in_ms + 150) / 1000:.3f}"
    assert f"setpts=PTS+{start}/TB" in geq[0]
    assert "van0" in on.filter_graph and "annotation_01_0.png" in " ".join(on.argv)


def test_a_ring_that_is_not_drawn_on_fades_in_and_runs_no_geq() -> None:
    draft = draft_with({"kind": "ring", "placement": {"x": 0.5, "y": 0.5}, "draw_on": False})
    plan = build(draft)
    assert "geq=" not in plan.filter_graph and "fade=t=in" in plan.filter_graph
    assert "van0" in plan.filter_graph


def test_an_annotation_out_of_the_safe_zone_is_a_warning_not_an_error() -> None:
    draft = draft_with({"kind": "ring", "placement": {"x": 0.02, "y": 0.5}})
    plan = build(draft)
    assert [w for w in plan.warnings if w.startswith("annotation_skipped: clip 1 annotation 0")]
    assert "van0" not in plan.filter_graph


def test_the_draw_on_shrinks_with_a_short_annotation() -> None:
    picture = draw_annotation(spec_of(ann()))
    short = AnnotationPlan(0, 0, picture, 1000, 600, True)
    chains, _ = annotation_chains(short, 3, 0.5, 30, "vsrc", 0)
    geq = next(c for c in chains if "geq=" in c)
    assert "duration=0.8" not in geq  # shrunk to fit the 600 ms it is on screen
    assert "geq=" in draw_on_geq(picture, 0.5, 300, 30)


def test_a_ring_round_a_dish_keeps_to_the_safe_zone_even_near_the_edge() -> None:
    from vian_studio.rendering.annotations import ring_at_dish

    centre = ring_at_dish((0.5, 0.5))
    assert (centre.placement.x, centre.placement.y) == (0.5, 0.5)
    for point in [(0.02, 0.5), (0.98, 0.9), (0.5, 0.02), (0.5, 1.0)]:
        ring = ring_at_dish(point)
        assert ink_in_safe_zone(ink_rect(spec_of(ring))), point
    corner = ring_at_dish((0.02, 0.5))
    assert corner.placement.x > 0.2  # moved in from the edge
