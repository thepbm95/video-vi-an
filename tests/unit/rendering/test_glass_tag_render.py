"""Glass tag in the render (`VideoClip.glass_tag`): a frosted-glass tag with the VERIFIED name of
the clip's dish - a blurred copy of the picture behind it cut to a rounded rectangle, the name
drawn on that copy so both fade and slide in as one picture - at least 48 px, inside the safe
zone, clear of the text, the numeral and the stickers, above the steam and below the text.
Whatever cannot be drawn is left out with a warning, never an error."""

import re
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.planning import dish_claims, make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering import overlays as overlays_module
from vian_studio.rendering.collage import Rect
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
    numeral_ink_rect,
)
from vian_studio.rendering.overlays import (
    GLASS_DELAY_MS,
    GLASS_LIFE_MS,
    GLASS_MIN_LIFE_MS,
    GLASS_ROWS,
    GLASS_SIZES,
    fit_glass_text,
    free_place,
    glass_candidates,
    glass_timing,
    rects_meet,
)
from vian_studio.rendering.subtitles import (
    MIN_READABLE_SIZE,
    REF_HEIGHT,
    REF_WIDTH,
    SAFE_ZONE,
    ApproxMeasure,
    TextLayouter,
)

BOUNDS = make_bounds(20)
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
LAYOUTER = TextLayouter(ApproxMeasure())
MEASURE = ApproxMeasure()
NAME = "Thịt kho trứng cút"
# Story clip i shows scene-(i+1): clips start at 0, 2000, 6000, 11000, 16000, 20000, 25000 ms.
CLAIMS = dish_claims([("scene-2", "Cá kho tộ"), ("scene-4", NAME), ("scene-6", "Canh chua")])


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def draft_with(
    index: int = 3,
    claims: Any = CLAIMS,
    video_format: str = "story",
    top_text: tuple[int, int] | None = None,
    **clip_fields: Any,
) -> TimelineDraft:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, index).update(glass_tag=True, **clip_fields)
        if top_text is not None:
            raw["timeline"]["tracks"]["text"].append(
                {
                    "text": "Mâm cơm này thơm quá trời ơi",
                    "start_ms": top_text[0],
                    "end_ms": top_text[1],
                    "style": "body",
                    "position": "top",
                }
            )

    return make_effect_draft(BOUNDS, edit, video_format=video_format, claims=list(claims))


def build(draft: TimelineDraft, quality: RenderQuality = RenderQuality.REVIEW) -> FfmpegPlan:
    builder = FilterGraphBuilder(
        Settings(_env_file=None, render_fps=30, render_steam=True), LAYOUTER
    )
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    return builder.build(draft, assets, quality=quality, ffmpeg="ffmpeg", output=Path("out.mp4"))


def tag_chains(plan: FfmpegPlan, number: int = 3) -> list[str]:
    found = [
        c for c in plan.filter_graph.split(";") if re.search(rf"\[?g[a-z]{number}\]|vg{number}", c)
    ]
    assert found, plan.filter_graph
    return found


def staged_text(plan: FfmpegPlan, name: str) -> str:
    texts = [s.text for s in plan.staged if s.name == name]
    assert len(texts) == 1 and texts[0] is not None, [s.name for s in plan.staged]
    return texts[0]


def panel_box(plan: FfmpegPlan, number: int = 3) -> tuple[int, int, int, int]:
    """`(x, y, w, h)` of the glass panel, from its `crop`."""
    found = re.search(rf"\[gs{number}\]crop=(\d+):(\d+):(\d+):(\d+),", plan.filter_graph)
    assert found, plan.filter_graph
    w, h, x, y = (int(g) for g in found.groups())
    return x, y, w, h


# ---------------------------------------------------------------- the pure parts
def test_a_short_name_is_one_line_at_the_biggest_size_and_never_under_48_px() -> None:
    lines, size, width, height = fit_glass_text(NAME, MEASURE) or ((), 0, 0, 0)
    assert lines == (NAME,) and size == GLASS_SIZES[0] == 60
    assert min(GLASS_SIZES) == MIN_READABLE_SIZE == 48
    assert width % 2 == 0 and height % 2 == 0
    assert width <= REF_WIDTH - 2 * max(SAFE_ZONE.left, SAFE_ZONE.right)


def test_a_longer_name_takes_a_smaller_size_before_it_wraps() -> None:
    name = "Cá kho riềng nấu trứng cút"
    one = fit_glass_text(name, MEASURE)
    assert one is not None and len(one[0]) == 1 and 48 <= one[1] < 60


def test_a_name_too_long_for_one_line_wraps_into_two_at_48_px() -> None:
    name = "Thịt kho trứng cút nấu riềng mẻ ngon lắm đó nha mọi người"
    fit = fit_glass_text(name, MEASURE)
    assert fit is not None and len(fit[0]) == 2 and fit[1] == 48
    assert " ".join(fit[0]) == name  # nothing lost, nothing added


def test_a_name_that_needs_three_lines_or_no_name_has_no_tag() -> None:
    assert fit_glass_text("Thịt kho trứng cút " * 12, MEASURE) is None
    assert fit_glass_text("   ", MEASURE) is None


@pytest.mark.parametrize("size", [(588, 120), (840, 240), (300, 120)])
def test_every_candidate_is_inside_the_safe_zone(size: tuple[int, int]) -> None:
    margin = max(SAFE_ZONE.left, SAFE_ZONE.right)
    candidates = glass_candidates(*size)
    assert candidates
    for rect in candidates:
        assert rect.x >= margin and rect.x + rect.w <= REF_WIDTH - margin
        assert rect.y >= SAFE_ZONE.top and rect.y + rect.h <= REF_HEIGHT - SAFE_ZONE.bottom
    if size[0] < 800:  # left then right at the first row (a full-width box has one place per row)
        assert [r.y for r in candidates[:2]] == [GLASS_ROWS[0]] * 2
        assert candidates[0].x < candidates[1].x


def test_a_full_width_tag_has_one_place_per_row() -> None:
    assert len(glass_candidates(840, 120)) == len(GLASS_ROWS)


def test_it_appears_300_ms_in_and_stays_2_6_s_or_what_is_left() -> None:
    assert (GLASS_DELAY_MS, GLASS_LIFE_MS, GLASS_MIN_LIFE_MS) == (300, 2600, 1200)
    assert glass_timing(11000, 5000) == (11300, 2600)
    assert glass_timing(0, 2000) == (300, 1700)
    assert glass_timing(0, 1500) == (300, 1200)
    assert glass_timing(0, 1499) is None


def test_a_tag_waits_for_the_numeral_of_its_own_clip() -> None:
    assert glass_timing(2000, 4000, 3200) == (3300, 2600)  # the numeral ends at 3.2 s
    assert glass_timing(2000, 2500, 3200) == (3300, 1200)  # what is left of the clip
    assert glass_timing(2000, 2400, 3200) is None  # under the minimum
    assert glass_timing(2000, 4000, 2100) == (2300, 2600)  # a numeral that is gone by then


def test_free_place_takes_the_first_candidate_no_live_blocker_meets() -> None:
    first, second = Rect(0, 0, 100, 100), Rect(200, 0, 100, 100)
    assert free_place([first, second], 1000, 2000, []) == first
    assert free_place([first, second], 1000, 2000, [(0, 5000, first)]) == second
    assert free_place([first, second], 1000, 2000, [(0, 1000, first)]) == first  # gone as it comes
    assert free_place([first, second], 1000, 2000, [(0, 5000, first), (0, 5000, second)]) is None
    assert rects_meet(first, Rect(99, 99, 10, 10)) and not rects_meet(first, Rect(100, 0, 5, 5))


# ---------------------------------------------------------------- the graph
def test_a_video_without_a_tag_has_no_tag_chain() -> None:
    plan = build(make_effect_draft(BOUNDS, lambda raw: None, video_format="story", claims=CLAIMS))
    assert not re.search(r"\[g[a-z]\d", plan.filter_graph)
    assert not [s for s in plan.staged if s.name.startswith("glass_")]
    assert not [w for w in plan.warnings if "glass_tag" in w]


def test_the_name_lives_in_a_staged_file_and_never_in_the_graph() -> None:
    plan = build(draft_with())
    assert staged_text(plan, "glass_03.txt") == NAME
    assert any(s.name == "font.ttf" for s in plan.staged)
    assert NAME not in plan.filter_graph and "Thịt" not in plan.filter_graph
    text = ";".join(tag_chains(plan))
    assert "textfile=glass_03.txt:expansion=none" in text
    assert all(ord(ch) < 128 for ch in text)


def test_the_tag_is_laid_above_the_picture_and_the_text_comes_after() -> None:
    graph = build(draft_with()).filter_graph
    overlay = re.search(r"\[gb3\]\[gl3\]overlay=([^;]*)\[vg3\]", graph)
    assert overlay, graph
    assert "eof_action=pass" in overlay.group(1) and "format=auto" in overlay.group(1)
    assert re.search(r"\[vg3\]drawtext=.*format=yuv420p\[vout\]", graph)
    assert "[vjoin]split=2[gb3][gs3]" in graph


def test_it_is_above_the_steam_when_a_clip_has_both() -> None:
    graph = build(draft_with(steam=True)).filter_graph
    assert graph.index("[vm3]") < graph.index("[vm3]split=2[gb3][gs3]")
    assert re.search(r"\[vg3\]drawtext", graph)


def test_the_glass_is_a_blurred_copy_cut_to_a_rounded_rectangle() -> None:
    plan = build(draft_with())
    graph = plan.filter_graph
    x, y, w, h = panel_box(plan)
    assert f"[gs3]crop={w}:{h}:{x}:{y},gblur=sigma=16:steps=2," in graph
    assert "alphamerge" in graph and "hypot(" in graph  # the mask is a rounded rectangle
    assert re.search(r"geq=lum='clip\(255\*\(\(34-hypot", graph)


def test_the_name_is_drawn_on_the_glass_so_both_come_and_go_as_one() -> None:
    graph = build(draft_with()).filter_graph
    panel = re.search(r"([^;]*drawtext=[^;]*glass_03\.txt[^;]*\[gt3\])", graph)
    assert panel, graph
    text = panel.group(1)
    assert "alpha=" not in text and "enable=" not in text  # no timing of its own on the name
    # the glass is faded (alpha) AFTER the name is on it, by the same two filters
    assert graph.index("drawtext=fontfile=font.ttf:textfile=glass_03.txt") < graph.index(
        "[gt3][gm3]alphamerge"
    )
    assert "fade=t=in:st=11.3:d=0.450:alpha=1,fade=t=out:st=13.6:d=0.300:alpha=1[gl3]" in graph
    assert "enable='between(t,11.3,13.9)'" in graph


@pytest.mark.parametrize(
    ("quality", "scale"), [(RenderQuality.REVIEW, 1.0), (RenderQuality.PREVIEW, 0.5)]
)
def test_the_name_is_at_least_48_px_at_the_render_scale(
    quality: RenderQuality, scale: float
) -> None:
    graph = build(draft_with(), quality).filter_graph
    size = int(re.search(r"glass_03\.txt:expansion=none:fontsize=(\d+)", graph).group(1))  # type: ignore[union-attr]
    assert size >= MIN_READABLE_SIZE * scale - 1


def test_the_box_is_inside_the_safe_zone() -> None:
    plan = build(draft_with())
    x, y, w, h = panel_box(plan)
    margin = max(SAFE_ZONE.left, SAFE_ZONE.right)
    assert x >= margin and x + w <= REF_WIDTH - margin
    assert y >= SAFE_ZONE.top and y + h <= REF_HEIGHT - SAFE_ZONE.bottom


def test_the_box_keeps_clear_of_the_text_on_screen_while_it_is_up() -> None:
    free = panel_box(build(draft_with()))
    assert free[1] == GLASS_ROWS[0]  # nothing in the way: the first place
    busy = build(draft_with(top_text=(11000, 14500)))  # a body text at the top of the frame
    x, y, w, h = panel_box(busy)
    assert y != GLASS_ROWS[0]
    layout = LAYOUTER.layout("Mâm cơm này thơm quá trời ơi", "body", "top")
    assert not rects_meet(
        Rect(x, y, w, h), Rect(layout.left, layout.top, layout.width, layout.height)
    )


def test_the_box_keeps_clear_of_a_numeral_while_it_is_up() -> None:
    draft = draft_with(
        index=1,
        video_format="top3",
        claims=dish_claims([("scene-2", "Cá kho tộ"), ("scene-4", NAME), ("scene-6", "Canh chua")]),
        numeral=1,
    )
    plan = build(draft)
    x, y, w, h = panel_box(plan, 1)
    ink = numeral_ink_rect(LAYOUTER.measure, 1)
    assert not rects_meet(Rect(x, y, w, h), ink)
    # it comes on after the numeral (1.2 s from the clip's start at 2 s, plus 100 ms)
    assert "fade=t=in:st=3.3:d=0.450:alpha=1" in plan.filter_graph


def test_a_tag_whose_name_is_not_verified_is_left_out_with_a_warning() -> None:
    plan = build(draft_with(index=2))  # scene-3 has no claim
    assert not re.search(r"\[gs\d", plan.filter_graph)
    assert "glass_tag_skipped: clip 2 has no verified dish name" in plan.warnings


def test_a_name_flagged_for_review_is_not_shown() -> None:
    claims = dish_claims([("scene-4", NAME)])
    claims[0]["human_review"] = True
    plan = build(draft_with(claims=claims))
    assert not [s for s in plan.staged if s.name.startswith("glass_")]
    assert "glass_tag_skipped: clip 3 has no verified dish name" in plan.warnings


def test_a_collage_clip_draws_no_tag() -> None:
    plan = build(
        draft_with(
            index=1,
            layout="split2",
            panels=[{"scene_id": "scene-19", "source_in_ms": 10_000, "source_out_ms": 14_000}],
        )
    )
    assert not re.search(r"\[gs\d", plan.filter_graph)
    assert "glass_tag_skipped: clip 1 is not a single clip" in plan.warnings


def test_a_short_clip_draws_no_tag() -> None:
    draft = draft_with()
    clips = list(draft.timeline.tracks.video)
    clips[3] = clips[3].model_copy(update={"source_out_ms": clips[3].source_in_ms + 1_000})
    tracks = draft.timeline.tracks.model_copy(update={"video": clips})
    short = draft.model_copy(
        update={"timeline": draft.timeline.model_copy(update={"tracks": tracks})}
    )
    plan = build(short)
    assert not re.search(r"\[gs\d", plan.filter_graph)
    assert "glass_tag_skipped: clip 3 is too short for a tag" in plan.warnings


def test_a_name_too_long_for_a_tag_is_left_out_with_a_warning() -> None:
    claims = dish_claims([("scene-4", "Thịt kho trứng cút " * 6)])
    plan = build(draft_with(claims=claims))
    assert not re.search(r"\[gs\d", plan.filter_graph)
    assert "glass_tag_skipped: clip 3 has a dish name that does not fit a tag" in plan.warnings


def test_a_clip_with_no_free_place_draws_no_tag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(overlays_module, "GLASS_ROWS", ())
    plan = build(draft_with())
    assert not re.search(r"\[gs\d", plan.filter_graph)
    assert "glass_tag_skipped: clip 3 has no free place for a tag" in plan.warnings


def test_two_tags_have_their_own_labels_files_and_places() -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 1).update(glass_tag=True)
        clip(raw, 3).update(glass_tag=True)

    plan = build(make_effect_draft(BOUNDS, edit, video_format="story", claims=CLAIMS))
    graph = plan.filter_graph
    assert staged_text(plan, "glass_01.txt") == "Cá kho tộ"
    assert staged_text(plan, "glass_03.txt") == NAME
    assert graph.index("[vg1]") < graph.index("[vg1]split=2[gb3][gs3]")
    outputs = re.findall(r"\[([a-z0-9]+)\](?=;)", graph)
    assert len(outputs) == len(set(outputs))


def test_a_sticker_keeps_clear_of_a_tag() -> None:
    from vian_studio.rendering.sticker import corner_rects

    draft = draft_with(sticker="yum")
    builder = FilterGraphBuilder(
        Settings(_env_file=None, render_fps=30, render_steam=True), LAYOUTER
    )
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    rects = corner_rects()
    body = sum(c.duration_ms for c in draft.timeline.tracks.video)
    plain = builder._place_stickers(draft, assets, body, [])
    assert plain and plain[0].centre == (
        rects["bottom_right"].x + rects["bottom_right"].w / 2,
        rects["bottom_right"].y + rects["bottom_right"].h / 2,
    )
    extra = [(0, 99_999, rects["bottom_right"]), (0, 99_999, rects["bottom_left"])]
    moved = builder._place_stickers(draft, assets, body, [], extra)
    assert moved[0].centre != plain[0].centre
    assert moved[0].centre[1] < REF_HEIGHT / 2  # a top corner


def test_the_plan_keeps_its_length_and_time_points() -> None:
    plain = build(make_effect_draft(BOUNDS, lambda raw: None, video_format="story", claims=CLAIMS))
    tagged = build(draft_with())
    assert tagged.expected_duration_ms == plain.expected_duration_ms
    assert tagged.time_points == plain.time_points
