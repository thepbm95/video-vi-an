"""Collage layouts `grid4` (2x2: the clip's scene and three panels) and `side2` (two scenes side by
side): each cell is cut like a split panel and the cells are joined by one `xstack` or `hstack`.
A timeline with only single/split2/split3 keeps the exact graph it had (pinned hashes below), and
a look colours only the clip's own cell."""

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.planning import dish_claims, make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
    _look,
)
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
BOUNDS = make_bounds(20)  # 6 s scenes "scene-1".."scene-20"
IDS = list(BOUNDS)
SETTINGS = Settings(_env_file=None, render_fps=30)
LAYOUTER = TextLayouter(ApproxMeasure())
TOP3_CLAIMS = dish_claims([(IDS[1], "Cá kho tộ"), (IDS[3], "Thịt kho tàu"), (IDS[5], "Canh chua")])

# sha256 of (argv, filter_graph, staged files) of the timelines below, captured from the graph
# builder BEFORE grid4/side2 existed (2026-11-11): these layouts must keep producing exactly it.
SPLIT2_SHA256 = "91bb54f8f38147954f7fa8e137cc10f8c42c58e424699a25adf72eaf50f85378"
SPLIT3_SHA256 = "bbe495a786418fa6e767fb4942326aa3606708c21c5e0f04da26d724df2ae41a"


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


def split2_timeline() -> TimelineDraft:
    """The legacy story plan; clip 2 (5 s) is a split2 with a clip label and a panel label."""

    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 2).update(
            layout="split2",
            label="Cận cảnh",
            panels=[panel(raw, 2, "scene-10", "Mâm cơm")],
        )

    return make_effect_draft(BOUNDS, edit)


def split3_timeline() -> TimelineDraft:
    """top3 whose last clip (index 6, 2.5 s) shows three dishes, with labels."""

    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 6).update(
            layout="split3",
            label="Món 1",
            panels=[panel(raw, 6, IDS[10], "Món 2"), panel(raw, 6, IDS[11], "Món 3")],
        )

    return make_effect_draft(BOUNDS, edit, video_format="top3", claims=TOP3_CLAIMS)


def grid4_timeline(look: str | None = None) -> TimelineDraft:
    """top3 whose last clip (index 6, 2.5 s) is a 2x2 grid of its own scene and three panels."""

    def edit(raw: dict[str, Any]) -> None:
        fields: dict[str, Any] = {
            "layout": "grid4",
            "panels": [panel(raw, 6, IDS[9]), panel(raw, 6, IDS[10]), panel(raw, 6, IDS[11])],
        }
        if look is not None:
            fields["look"] = look
        clip(raw, 6).update(**fields)

    return make_effect_draft(BOUNDS, edit, video_format="top3", claims=TOP3_CLAIMS)


def side2_timeline() -> TimelineDraft:
    """story whose clip 2 (5 s) shows its own scene beside one panel."""

    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 2).update(layout="side2", panels=[panel(raw, 2, "scene-10")])

    return make_effect_draft(BOUNDS, edit, video_format="story")


def build(draft: TimelineDraft, quality: RenderQuality = RenderQuality.REVIEW) -> FfmpegPlan:
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    builder = FilterGraphBuilder(SETTINGS, LAYOUTER)
    return builder.build(draft, assets, quality=quality, ffmpeg="ffmpeg", output=Path("out.mp4"))


def fingerprint(plan: FfmpegPlan) -> str:
    staged = [(f.name, f.text, str(f.copy_from)) for f in plan.staged]
    return hashlib.sha256(repr((plan.argv, plan.filter_graph, staged)).encode("utf-8")).hexdigest()


def video_chain(plan: FfmpegPlan, label: str) -> str:
    return next(c for c in plan.filter_graph.split(";") if c.endswith(f"[{label}]"))


@pytest.mark.parametrize(
    ("make", "pinned"),
    [(split2_timeline, SPLIT2_SHA256), (split3_timeline, SPLIT3_SHA256)],
    ids=["split2", "split3"],
)
def test_split2_and_split3_timelines_keep_the_exact_graph_they_had(
    make: Callable[[], TimelineDraft], pinned: str
) -> None:
    assert fingerprint(build(make())) == pinned


def test_grid4_cuts_four_half_size_cells_and_joins_them_with_one_xstack() -> None:
    draft = grid4_timeline()
    plan = build(draft)
    assert video_chain(plan, "v6p0").startswith("[6:v:0]fps=30,")
    assert video_chain(plan, "v6p1").startswith("[7:v:0]fps=30,")
    assert video_chain(plan, "v6p2").startswith("[8:v:0]fps=30,")
    assert video_chain(plan, "v6p3").startswith("[9:v:0]fps=30,")
    for number in range(4):
        assert "crop=540:960" in video_chain(plan, f"v6p{number}")
    assert video_chain(plan, "v6") == (
        "[v6p0][v6p1][v6p2][v6p3]xstack=inputs=4:layout=0_0|w0_0|0_h0|w0_h0[v6]"
    )
    assert plan.expected_duration_ms == draft.timeline.duration_ms


def test_side2_cuts_two_half_width_cells_and_joins_them_with_one_hstack() -> None:
    draft = side2_timeline()
    plan = build(draft)
    assert video_chain(plan, "v2p0").startswith("[2:v:0]fps=30,")
    assert video_chain(plan, "v2p1").startswith("[7:v:0]fps=30,")  # 7 clips, then the panels
    for number in range(2):
        assert "crop=540:1920" in video_chain(plan, f"v2p{number}")
    assert video_chain(plan, "v2") == "[v2p0][v2p1]hstack=inputs=2[v2]"
    assert plan.expected_duration_ms == draft.timeline.duration_ms


def test_preview_cells_are_a_quarter_and_a_half_of_the_preview_frame() -> None:
    grid = build(grid4_timeline(), RenderQuality.PREVIEW)
    assert "crop=270:480" in video_chain(grid, "v6p3")
    side = build(side2_timeline(), RenderQuality.PREVIEW)
    assert "crop=270:960" in video_chain(side, "v2p1")


def test_a_look_on_a_grid4_clip_colours_only_its_own_cell() -> None:
    draft = grid4_timeline(look="warm")
    plan = build(draft)
    item = draft.timeline.tracks.video[6]
    look = _look(item, item.duration_ms)
    assert look
    assert look in video_chain(plan, "v6p0")
    for number in range(1, 4):
        assert look not in video_chain(plan, f"v6p{number}")
    assert look not in video_chain(plan, "v6")
    others = [c for c in plan.filter_graph.split(";") if not c.endswith("[v6p0]")]
    assert all(look not in c for c in others)
