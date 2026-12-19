"""R3: the dish of a scene is the default `focus` of its zoom, and the steam rises where the dish
or the pot is (setting `render_region_focus`). No regions, the flag off or a focus the person
chose = what the render did before."""

import re
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
)
from vian_studio.rendering.region_avoid import DEFAULT_FOCUS_MIN_OFFSET, focus_from_dish
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

BOUNDS = make_bounds(20)
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
LAYOUTER = TextLayouter(ApproxMeasure())
DISH = (0.3, 0.7)


# The format that offers each motion (planning/formats.py); story has steam and the zooms.
FORMAT_OF = {"push_in": "kitchen", "shake": "kitchen", "spotlight": "slow_closeup"}


def draft_with(index: int = 0, **clip_fields: Any) -> TimelineDraft:
    """Clip `index` with `clip_fields`, in a format that offers its motion."""

    def edit(raw: dict[str, Any]) -> None:
        raw["timeline"]["tracks"]["video"][index].update(**clip_fields)

    video_format = FORMAT_OF.get(str(clip_fields.get("motion")), "story")
    return make_effect_draft(BOUNDS, edit, video_format=video_format)


def build(
    draft: TimelineDraft,
    *,
    flag: bool = True,
    dish: dict[str, tuple[float, float]] | None = None,
    steam: dict[str, tuple[float, float]] | None = None,
) -> FfmpegPlan:
    config = Settings(_env_file=None, render_fps=30, render_region_focus=flag, render_steam=True)
    assets = RenderAssets(
        clips={s: ClipAsset(SOURCE, True) for s in BOUNDS},
        font=FONT,
        dish_focus=dish or {},
        steam_focus=steam or {},
    )
    return FilterGraphBuilder(config, LAYOUTER).build(
        draft, assets, ffmpeg="ffmpeg", output=Path("out.mp4")
    )


def scene_of(draft: TimelineDraft, index: int = 0) -> str:
    return draft.timeline.tracks.video[index].scene_id


def steam_chains(plan: FfmpegPlan) -> list[str]:
    return [c for c in plan.filter_graph.split(";") if re.search(r"st[a-z]*\d+[x]?\]", c)]


# ------------------------------------------------------------------ the pure rule
def test_a_dish_near_the_middle_is_no_focus() -> None:
    assert DEFAULT_FOCUS_MIN_OFFSET == 0.1
    assert focus_from_dish(None) is None
    assert focus_from_dish((0.5, 0.5)) is None
    assert focus_from_dish((0.55, 0.45)) is None
    assert focus_from_dish((0.3, 0.7)) == (0.3, 0.7)
    assert focus_from_dish((0.5, 0.62)) == (0.5, 0.62)
    assert focus_from_dish((1.4, 0.2)) is None  # not a point of the frame


# ------------------------------------------------------------------ the zoom
@pytest.mark.parametrize("motion", ["zoom_in", "zoom_out", "push_in", "spotlight", "freeze_push"])
def test_the_dish_is_the_default_focus_of_a_focus_motion(motion: str) -> None:
    plain = draft_with(motion=motion)
    chosen = draft_with(motion=motion, focus={"x": DISH[0], "y": DISH[1]})
    plan = build(plain, dish={scene_of(plain): DISH})
    assert plan.filter_graph == build(chosen).filter_graph
    assert plan.filter_graph != build(plain).filter_graph


def test_without_regions_or_with_the_flag_off_the_graph_is_what_it_was() -> None:
    plain = draft_with(motion="zoom_in")
    base = build(plain, flag=False)
    assert build(plain).filter_graph == base.filter_graph
    assert build(plain, dish={"not-a-scene": DISH}).filter_graph == base.filter_graph
    assert build(plain, flag=False, dish={scene_of(plain): DISH}).filter_graph == base.filter_graph


def test_a_focus_somebody_chose_stays() -> None:
    chosen = draft_with(motion="zoom_in", focus={"x": 0.8, "y": 0.2})
    assert build(chosen, dish={scene_of(chosen): DISH}).filter_graph == build(chosen).filter_graph


@pytest.mark.parametrize("motion", ["none", "pan_left", "swing", "shake"])
def test_a_motion_that_takes_no_focus_gets_none(motion: str) -> None:
    plain = draft_with(motion=motion)
    assert build(plain, dish={scene_of(plain): DISH}).filter_graph == build(plain).filter_graph


def test_a_dish_near_the_middle_changes_nothing() -> None:
    plain = draft_with(motion="zoom_in")
    near = build(plain, dish={scene_of(plain): (0.52, 0.48)})
    assert near.filter_graph == build(plain).filter_graph


# ------------------------------------------------------------------ the steam
def steamed(**fields: Any) -> TimelineDraft:
    return draft_with(3, steam=True, **fields)


def test_the_steam_rises_where_the_regions_say() -> None:
    plain = steamed()
    anchored = build(plain, steam={scene_of(plain, 3): (0.25, 0.75)})
    chosen = steamed(motion="zoom_in", focus={"x": 0.25, "y": 0.75})
    assert steam_chains(anchored) == steam_chains(build(chosen))
    assert steam_chains(anchored) != steam_chains(build(plain))


def test_the_steam_anchor_goes_before_a_focus_and_after_a_placement() -> None:
    plain = steamed(motion="zoom_in", focus={"x": 0.8, "y": 0.2})
    anchored = build(plain, steam={scene_of(plain, 3): (0.25, 0.75)})
    assert steam_chains(anchored) != steam_chains(build(plain))
    placed = steamed(placements={"steam": {"x": 0.5, "y": 0.4}})
    assert steam_chains(build(placed, steam={scene_of(placed, 3): (0.25, 0.75)})) == steam_chains(
        build(placed)
    )


def test_the_steam_without_regions_or_with_the_flag_off_is_as_before() -> None:
    plain = steamed()
    base = build(plain, flag=False)
    assert build(plain).filter_graph == base.filter_graph
    assert build(plain, flag=False, steam={scene_of(plain, 3): (0.25, 0.75)}).filter_graph == (
        base.filter_graph
    )
