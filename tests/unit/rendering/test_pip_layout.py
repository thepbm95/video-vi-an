"""Layout `pip` (picture in picture): the clip's scene fills the frame and its one panel is a small
inset (36 % of the width, 9:16, white 6 px border) in a corner: top-right unless the inset would
cover a text box that is on screen while the clip is, then the next corner that is free (top-left,
bottom-right, bottom-left); with none free it stays top-right and warns `pip_over_text`.

Also pins the graphs of every layout that existed before `pip`: they must not change by a byte."""

from pathlib import Path
from typing import Any

import pytest
from tests.helpers.brand import seed_snapshot
from tests.helpers.render_seed import seed_library
from tests.helpers.scenes import make_factory, make_settings
from tests.helpers.timelines import make_effect_draft
from tests.unit.rendering.test_collage_layouts import (
    BOUNDS,
    LAYOUTER,
    SETTINGS,
    SOURCE,
    TOP3_CLAIMS,
    clip,
    fingerprint,
    grid4_timeline,
    panel,
    side2_timeline,
    split2_timeline,
    split3_timeline,
)

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.collage import PIP_CORNERS, pip_rect
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
    _look,
    place_pips,
)
from vian_studio.rendering.validator import TimelineValidator

FONT = Path("C:/Windows/Fonts/arial.ttf")
DISSOLVE_MS = SETTINGS.render_dissolve_ms

# sha256 of (argv, filter_graph, staged files), captured from the graph builder BEFORE `pip`
# existed (2026-11-11): these timelines must keep producing exactly it.
PINNED = {
    "single": "4dd88d37c82b1bf0e2bb3d35bce4adccff8e0fc39fe8c7c51b9af216e814d812",
    "single_top3": "13e201a498600610a6f87c1a0743c7f7b17c87e5c1565c57100cb88555203eb9",
    "split2": "91bb54f8f38147954f7fa8e137cc10f8c42c58e424699a25adf72eaf50f85378",
    "split3": "bbe495a786418fa6e767fb4942326aa3606708c21c5e0f04da26d724df2ae41a",
    "grid4": "eb46c6a0d3960525d79c2c500c67d3b4ef0e2c29339b45fe51fd7872b6d49512",
    "grid4_warm": "6e3e01710fcfc7ee01f6e97c195612b0040f858cffb067ec427ed89bc20cd809",
    "side2": "8616d390a9b70f10601a6b4a6fab2f0e518ed1aeb6cac92b019d96b201438809",
}


def build(draft: TimelineDraft, quality: RenderQuality = RenderQuality.REVIEW) -> FfmpegPlan:
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    builder = FilterGraphBuilder(SETTINGS, LAYOUTER)
    return builder.build(draft, assets, quality=quality, ffmpeg="ffmpeg", output=Path("out.mp4"))


def video_chain(plan: FfmpegPlan, label: str) -> str:
    return next(c for c in plan.filter_graph.split(";") if c.endswith(f"[{label}]"))


def pinned_drafts() -> dict[str, TimelineDraft]:
    return {
        "single": make_effect_draft(BOUNDS, lambda raw: None),
        "single_top3": make_effect_draft(
            BOUNDS, lambda raw: None, video_format="top3", claims=TOP3_CLAIMS
        ),
        "split2": split2_timeline(),
        "split3": split3_timeline(),
        "grid4": grid4_timeline(),
        "grid4_warm": grid4_timeline("warm"),
        "side2": side2_timeline(),
    }


@pytest.mark.parametrize("name", sorted(PINNED))
def test_layouts_that_existed_before_keep_the_exact_graph_they_had(name: str) -> None:
    assert fingerprint(build(pinned_drafts()[name])) == PINNED[name]


def text(start: int, end: int, style: str, words: str, position: str | None) -> dict[str, Any]:
    item: dict[str, Any] = {"text": words, "start_ms": start, "end_ms": end, "style": style}
    if position is not None:
        item["position"] = position
    return item


def pip_draft(
    texts: list[dict[str, Any]] | None = None,
    *,
    look: str | None = None,
    transition: str | None = None,
) -> TimelineDraft:
    """story: clip 2 (scene-3, 6000-11000 ms) shows scene-10 as an inset. The legacy plan's hook
    (0-2 s) and CTA (25.5-28 s) are outside the clip; `texts` are added to them."""

    def edit(raw: dict[str, Any]) -> None:
        fields: dict[str, Any] = {"layout": "pip", "panels": [panel(raw, 2, "scene-10")]}
        if look is not None:
            fields["look"] = look
        if transition is not None:
            fields["transition_out"] = transition
        clip(raw, 2).update(**fields)
        raw["timeline"]["tracks"]["text"] += texts or []

    return make_effect_draft(BOUNDS, edit, video_format="story")


def placements(draft: TimelineDraft) -> Any:
    return place_pips(draft.timeline, LAYOUTER, DISSOLVE_MS)


# ------------------------------------------------------------------ the graph
def test_a_pip_clip_is_the_full_frame_scene_with_one_bordered_inset_overlaid() -> None:
    draft = pip_draft()
    plan = build(draft)
    main = video_chain(plan, "v2p0")
    assert main.startswith("[2:v:0]fps=30,") and "crop=1080:1920" in main
    inset = video_chain(plan, "v2p1")
    assert inset.startswith("[7:v:0]fps=30,")  # 7 clips, then the panel
    assert "crop=388:690" in inset  # 36 % of 1080, 9:16, both even
    assert inset.endswith(",pad=400:702:6:6:color=white,setsar=1[v2p1]")  # 6 px white border
    assert video_chain(plan, "v2") == "[v2p0][v2p1]overlay=x=560:y=200[v2]"  # top-right
    assert plan.expected_duration_ms == draft.timeline.duration_ms


def test_the_inset_scales_with_the_preview_profile() -> None:
    plan = build(pip_draft(), RenderQuality.PREVIEW)
    assert "crop=194:344" in video_chain(plan, "v2p1")
    assert ",pad=200:350:3:3:color=white," in video_chain(plan, "v2p1")
    assert video_chain(plan, "v2") == "[v2p0][v2p1]overlay=x=280:y=100[v2]"


def test_the_inset_rectangles_sit_inside_the_safe_zone_in_each_corner() -> None:
    rects = {corner: pip_rect(corner) for corner in PIP_CORNERS}
    assert PIP_CORNERS == ("top_right", "top_left", "bottom_right", "bottom_left")
    for rect in rects.values():
        assert (rect.w, rect.h) == (400, 702)  # 388 x 690 plus 6 px all round
        assert 60 <= rect.x and rect.x + rect.w <= 1080 - 120
        assert 200 <= rect.y and rect.y + rect.h <= 1920 - 480
    assert (rects["top_right"].x, rects["top_right"].y) == (560, 200)
    assert (rects["top_left"].x, rects["top_left"].y) == (60, 200)
    assert (rects["bottom_right"].x, rects["bottom_right"].y) == (560, 736)
    assert (rects["bottom_left"].x, rects["bottom_left"].y) == (60, 736)


def test_a_pip_clip_draws_no_text_and_stages_no_label_file() -> None:
    plan = build(pip_draft())
    plain = build(make_effect_draft(BOUNDS, lambda raw: None, video_format="story"))
    assert not any(f.name.startswith("label_") for f in plan.staged)
    assert plan.filter_graph.count("drawtext") == plain.filter_graph.count("drawtext")  # hook, CTA
    assert plan.staged == plain.staged
    assert plan.warnings == ()


def test_a_look_on_a_pip_clip_colours_the_scene_only_not_the_inset() -> None:
    draft = pip_draft(look="warm")
    plan = build(draft)
    item = draft.timeline.tracks.video[2]
    look = _look(item, item.duration_ms)
    assert look
    assert look in video_chain(plan, "v2p0")
    assert look not in video_chain(plan, "v2p1")
    assert look not in video_chain(plan, "v2")


def test_a_pip_clip_between_soft_transitions_is_a_full_frame_stream_of_its_length() -> None:
    draft = pip_draft(transition="slide")
    plan = build(draft)
    assert plan.filter_graph.count("xfade=") >= 1
    assert plan.expected_duration_ms == draft.timeline.duration_ms
    # the clip is longer by its overlap; the inset holds its last frame for it
    assert "tpad=stop_mode=clone:stop_duration=1" in video_chain(plan, "v2p1")


# ------------------------------------------------------------------ corner choice
def free_corners(draft: TimelineDraft, window: tuple[int, int]) -> list[str]:
    """Independent check: corners whose rectangle meets no text box on screen in `window`."""
    boxes = [
        LAYOUTER.layout(o.text, o.style, o.position)
        for o in draft.timeline.tracks.text
        if o.start_ms < window[1] and window[0] < o.end_ms
    ]
    found = []
    for corner in PIP_CORNERS:
        rect = pip_rect(corner)
        if not any(
            rect.y < b.top + b.height
            and b.top < rect.y + rect.h
            and rect.x < b.left + b.width
            and b.left < rect.x + rect.w
            for b in boxes
        ):
            found.append(corner)
    return found


def test_without_text_the_inset_is_top_right() -> None:
    (placed,) = placements(pip_draft())
    assert (placed.clip, placed.corner, placed.over_text) == (2, "top_right", False)


def test_a_wide_text_at_the_top_moves_the_inset_to_the_bottom_right() -> None:
    texts = [text(6500, 9000, "hook_primary", "Mâm cơm này khiến bạn muốn tan làm sớm", "top")]
    draft = pip_draft(texts)
    assert free_corners(draft, (6000, 11000)) == ["bottom_right", "bottom_left"]  # the premise
    (placed,) = placements(draft)
    assert (placed.corner, placed.over_text) == ("bottom_right", False)
    plan = build(draft)
    assert video_chain(plan, "v2") == "[v2p0][v2p1]overlay=x=560:y=736[v2]"
    assert plan.warnings == ()


def test_a_text_at_the_bottom_leaves_the_top_right_where_it_is() -> None:
    texts = [text(6500, 9000, "body", "Nem rán giòn tan", "bottom")]
    draft = pip_draft(texts)
    assert "top_right" in free_corners(draft, (6000, 11000))
    (placed,) = placements(draft)
    assert placed.corner == "top_right"


@pytest.mark.parametrize("position", ["top", "middle", "bottom"])
@pytest.mark.parametrize("words", ["Giòn tan", "Mâm cơm này khiến bạn muốn tan làm sớm"])
def test_the_corner_is_always_the_first_one_clear_of_the_text(position: str, words: str) -> None:
    draft = pip_draft([text(6500, 9000, "body", words, position)])
    free = free_corners(draft, (6000, 11000))
    (placed,) = placements(draft)
    assert placed.corner == (free[0] if free else "top_right")
    assert placed.over_text == (not free)


def test_text_that_is_not_on_screen_while_the_clip_is_does_not_count() -> None:
    texts = [
        text(1000, 5900, "hook_primary", "Mâm cơm này khiến bạn muốn tan làm sớm", "top"),
        text(11000, 13000, "hook_primary", "Mâm cơm này khiến bạn muốn tan làm sớm", "top"),
    ]
    (placed,) = placements(pip_draft(texts))
    assert placed.corner == "top_right"


def test_text_in_the_overlap_into_the_next_clip_counts_as_on_screen() -> None:
    # The clip ends at 11000 ms; with a soft transition it stays on screen DISSOLVE_MS longer.
    start = 11000 + DISSOLVE_MS // 3
    texts = [
        text(start, start + 800, "hook_primary", "Mâm cơm này khiến bạn muốn tan làm sớm", "top")
    ]
    soft = pip_draft(texts, transition="slide")
    cut = pip_draft(texts)
    (with_overlap,) = placements(soft)
    (without,) = placements(cut)
    assert with_overlap.corner == "bottom_right"
    assert without.corner == "top_right"


def test_with_every_corner_blocked_it_stays_top_right_and_warns() -> None:
    long_text = "Mâm cơm này khiến bạn muốn tan làm sớm"
    texts = [
        text(6500, 9000, "hook_primary", long_text, "top"),
        text(6500, 9000, "body", long_text, "bottom"),
    ]
    draft = pip_draft(texts)
    assert free_corners(draft, (6000, 11000)) == []
    (placed,) = placements(draft)
    assert (placed.corner, placed.over_text) == ("top_right", True)
    plan = build(draft)
    assert video_chain(plan, "v2") == "[v2p0][v2p1]overlay=x=560:y=200[v2]"
    warned = [w for w in plan.warnings if w.startswith("pip_over_text: ")]
    assert warned == [f"pip_over_text: {placed.warning}"]
    assert "clip 2" in placed.warning


def test_the_render_and_the_placement_function_agree_on_the_corner() -> None:
    texts = [text(6500, 9000, "hook_primary", "Mâm cơm này khiến bạn muốn tan làm sớm", "top")]
    draft = pip_draft(texts)
    (placed,) = placements(draft)
    rect = pip_rect(placed.corner)
    assert f"overlay=x={rect.x}:y={rect.y}" in build(draft).filter_graph


# ------------------------------------------------------------------ the validator agrees
def test_the_validator_warns_pip_over_text_exactly_when_the_renderer_does(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    factory = make_factory(settings)
    library = seed_library(settings, factory, scenes=12)
    seed_snapshot(factory, [("Món không xuất hiện trong video", [])])
    ids = library.scene_ids
    bounds = library.bounds
    long_text = "Mâm cơm này khiến bạn muốn tan làm sớm"

    def edit(raw: dict[str, Any]) -> None:
        video = clip(raw, 2)
        length = video["source_out_ms"] - video["source_in_ms"]
        start = bounds[ids[9]].start_ms
        video.update(
            layout="pip",
            panels=[{"scene_id": ids[9], "source_in_ms": start, "source_out_ms": start + length}],
        )
        begin = video["timeline_in_ms"] + 500
        raw["timeline"]["tracks"]["text"] += [
            text(begin, begin + 2000, "hook_primary", long_text, "top"),
            text(begin, begin + 2000, "body", long_text, "bottom"),
        ]

    draft = make_effect_draft(bounds, edit, video_format="story")
    validator = TimelineValidator(settings, factory, EvidenceResolver(settings, factory), LAYOUTER)
    report = validator.validate(draft)
    (placed,) = place_pips(draft.timeline, LAYOUTER, settings.render_dissolve_ms)
    assert placed.over_text
    warned = [issue for issue in report.warnings if issue.code == "pip_over_text"]
    assert [(issue.message, issue.path) for issue in warned] == [
        (placed.warning, "tracks.video[2]")
    ]
    assert "pip_over_text" not in {issue.code for issue in report.errors}
