"""Stickers in the render (`VideoClip.sticker`): a small emoji picture that pops up in a free
corner of the safe zone after 35 % of its clip, sits 1.8 s and leaves; drawn above the picture
(and the numeral), below the text, never over text. Whatever cannot be drawn is skipped (a warning
where the corner is the problem), never an error."""

import math
import re
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from tests.helpers.drawexpr import evaluate
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.effects import STICKERS
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering import sticker as sticker_module
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
)
from vian_studio.rendering.sticker import (
    STICKER_CORNERS,
    STICKER_DELAY_SHARE,
    STICKER_DIR,
    STICKER_LIFE_MS,
    STICKER_MARGIN,
    STICKER_MIN_LIFE_MS,
    STICKER_OUT_MS,
    STICKER_OUT_SCALE,
    STICKER_POP_MS,
    STICKER_SIZE,
    StickerTiming,
    corner_rects,
    free_corner,
    pop_scale,
    rotated_canvas,
    sticker_extent,
    sticker_path,
    sticker_tilt,
    sticker_timing,
    tilt_at,
    widened,
)
from vian_studio.rendering.subtitles import (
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
NAMES = [name for name in STICKERS if name != "none"]
# Story clips: index -> (start, duration) in ms
CLIPS = {0: (0, 2000), 1: (2000, 4000), 2: (6000, 5000), 3: (11000, 5000), 4: (16000, 4000)}


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def draft_with(
    index: int = 3,
    name: str = "yum",
    texts: list[tuple[int, int, int]] | None = None,
    top_text: tuple[int, int] | None = None,
    **clip_fields: Any,
) -> TimelineDraft:
    """A story draft with `name` on clip `index`; `texts` = (overlay, start_ms, end_ms) moves;
    `top_text` adds a body text at the top."""

    def edit(raw: dict[str, Any]) -> None:
        clip(raw, index).update(sticker=name, **clip_fields)
        for overlay, start, end in texts or []:
            raw["timeline"]["tracks"]["text"][overlay].update(start_ms=start, end_ms=end)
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

    return make_effect_draft(BOUNDS, edit, video_format="story")


def build(draft: TimelineDraft, quality: RenderQuality = RenderQuality.REVIEW) -> FfmpegPlan:
    builder = FilterGraphBuilder(Settings(_env_file=None, render_fps=30), LAYOUTER)
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    return builder.build(draft, assets, quality=quality, ffmpeg="ffmpeg", output=Path("out.mp4"))


def sticker_chain(plan: FfmpegPlan, number: int = 0) -> str:
    chains = [c for c in plan.filter_graph.split(";") if "loop=loop=" in c and "rotate=" in c]
    return chains[number]


def overlay_chain(plan: FfmpegPlan, number: int = 0) -> str:
    chains = [c for c in plan.filter_graph.split(";") if re.search(r"\[stk\d+\]overlay=", c)]
    return chains[number]


def quoted(name: str, text: str) -> str:
    found = re.search(rf"{name}='([^']*)'", text)
    assert found, (name, text)
    return found.group(1)


# ---------------------------------------------------------------- the bundled pictures


@pytest.mark.parametrize("name", NAMES)
def test_every_sticker_name_resolves_to_a_real_512_rgba_png(name: str) -> None:
    path = sticker_path(name)
    assert path.parent == STICKER_DIR and path.is_file(), path
    with Image.open(path) as image:
        assert image.size == (512, 512) and image.mode == "RGBA"
        assert image.getchannel("A").getextrema()[0] == 0  # it has transparent pixels


def test_the_picture_folder_carries_its_licence_and_a_readme() -> None:
    assert (STICKER_DIR / "LICENSE-APACHE-2.0.txt").is_file()
    readme = (STICKER_DIR / "README.md").read_text(encoding="utf-8")
    assert "v2.047" in readme and "noto-emoji" in readme.lower() and "Apache-2.0" in readme
    assert sorted(p.stem for p in STICKER_DIR.glob("*.png")) == sorted(NAMES)


# ---------------------------------------------------------------- the pure parts


def test_constants() -> None:
    assert (STICKER_SIZE, STICKER_MARGIN, STICKER_DELAY_SHARE) == (240, 36, 0.35)
    assert (STICKER_LIFE_MS, STICKER_MIN_LIFE_MS, STICKER_POP_MS, STICKER_OUT_MS) == (
        1800,
        700,
        300,
        150,
    )
    assert STICKER_OUT_SCALE == 0.85


def test_the_tilt_alternates_with_the_clip_index() -> None:
    assert [sticker_tilt(i) for i in range(4)] == [4, -4, 4, -4]


def test_it_appears_after_35_percent_of_the_clip_for_1800_ms() -> None:
    assert sticker_timing(11000, 5000) == StickerTiming(11000 + 1750, 1800)


def test_it_appears_at_least_300_ms_in_and_never_outlives_its_clip() -> None:
    assert sticker_timing(0, 600) is None  # 300 ms in, 300 ms left
    assert sticker_timing(0, 1000) is None  # 350 ms in, 650 ms left: under the 700 ms minimum
    assert sticker_timing(0, 1100) == StickerTiming(385, 715)
    assert sticker_timing(0, 2000) == StickerTiming(700, 1300)
    timing = sticker_timing(5000, 3000)
    assert timing is not None and timing.on_ms + timing.life_ms <= 8000


def test_the_pop_goes_from_half_size_to_full_with_a_small_overshoot_then_shrinks_out() -> None:
    assert pop_scale(0, 1.8) == pytest.approx(0.5)
    assert pop_scale(0.3, 1.8) == pytest.approx(1.0)
    peak = max(pop_scale(k / 1000, 1.8) for k in range(300))
    assert 1.02 < peak < 1.06
    assert pop_scale(1.0, 1.8) == 1.0
    assert pop_scale(1.8, 1.8) == pytest.approx(0.85)
    assert pop_scale(1.725, 1.8) == pytest.approx(1 - 0.15 * 0.5)


def test_the_tilt_arrives_14_degrees_further_round_and_settles_exactly() -> None:
    assert tilt_at(0, 4) == pytest.approx(18)
    assert tilt_at(0, -4) == pytest.approx(10)
    assert tilt_at(0.3, 4) == 4 and tilt_at(1.0, -4) == -4


def test_every_corner_is_inside_the_safe_zone_with_the_margin() -> None:
    side = sticker_extent()
    assert STICKER_SIZE < side < STICKER_SIZE * 1.25
    rects = corner_rects()
    assert (
        tuple(rects) == STICKER_CORNERS == ("bottom_right", "bottom_left", "top_right", "top_left")
    )
    margin = max(SAFE_ZONE.left, SAFE_ZONE.right)
    for rect in rects.values():
        assert (rect.w, rect.h) == (side, side)
        assert rect.x >= margin + STICKER_MARGIN
        assert rect.x + rect.w <= REF_WIDTH - margin - STICKER_MARGIN
        assert rect.y >= SAFE_ZONE.top + STICKER_MARGIN
        assert rect.y + rect.h <= REF_HEIGHT - SAFE_ZONE.bottom - STICKER_MARGIN


def test_the_rotated_canvas_holds_the_picture_at_its_largest_tilt() -> None:
    canvas = rotated_canvas()
    radians = math.radians(18)
    assert canvas % 2 == 0 and canvas >= 512 * (math.cos(radians) + math.sin(radians))


def test_the_picture_never_leaves_its_square_while_it_moves() -> None:
    side = sticker_extent()
    for tilt in (4, -4):
        for k in range(0, 1801, 10):
            seconds = k / 1000
            radians = math.radians(tilt_at(seconds, tilt))
            reach = (
                STICKER_SIZE
                * pop_scale(seconds, 1.8)
                * (abs(math.cos(radians)) + abs(math.sin(radians)))
            )
            assert reach <= side + 1e-9


def test_free_corner_takes_the_first_one_no_live_blocker_meets() -> None:
    rects = corner_rects()
    timing = StickerTiming(1000, 1800)
    assert free_corner(timing, []) == "bottom_right"
    assert free_corner(timing, [(0, 5000, rects["bottom_right"])]) == "bottom_left"
    both = [(0, 5000, rects["bottom_right"]), (0, 5000, rects["bottom_left"])]
    assert free_corner(timing, both) == "top_right"
    everything = [(0, 5000, r) for r in rects.values()]
    assert free_corner(timing, everything) is None


def test_a_blocker_that_is_not_on_screen_while_the_sticker_is_does_not_count() -> None:
    rects = corner_rects()
    timing = StickerTiming(1000, 1800)
    assert (
        free_corner(timing, [(0, 1000, rects["bottom_right"])]) == "bottom_right"
    )  # ends as it starts
    assert free_corner(timing, [(2800, 4000, rects["bottom_right"])]) == "bottom_right"
    assert free_corner(timing, [(2799, 4000, rects["bottom_right"])]) == "bottom_left"


def test_a_widened_box_reaches_12_px_further() -> None:
    rect = widened(100, 200, 300, 50)
    assert (rect.x, rect.y, rect.w, rect.h) == (88, 188, 324, 74)


# ---------------------------------------------------------------- the graph


def test_the_sticker_is_a_second_png_input_read_as_png_pipe() -> None:
    plan = build(draft_with())
    inputs = [i for i, arg in enumerate(plan.argv) if arg == "-i"]
    last = inputs[-1]
    assert plan.argv[last + 1] == str(sticker_path("yum"))
    assert plan.argv[last - 2 : last] == ("-f", "png_pipe")
    assert "-protocol_whitelist" in plan.argv[last - 6 : last]
    assert re.search(
        rf"\[{len(inputs) - 1}:v:0\]format=rgba,loop=loop=-?\d+:size=1,", plan.filter_graph
    )


def test_the_sticker_lives_on_the_timeline_from_its_onset_for_its_life() -> None:
    plan = build(draft_with())
    text = sticker_chain(plan)
    assert "trim=duration=1.800," in text
    assert "setpts=PTS+12.750/TB" in text
    assert "fade=t=in:st=0:d=0.100:alpha=1,fade=t=out:st=1.650:d=0.150:alpha=1" in text
    assert "format=rgba[stk3]" in text


def test_it_is_overlaid_above_the_picture_and_the_text_comes_after() -> None:
    plan = build(draft_with())
    graph = plan.filter_graph
    overlay = re.search(r"\[vjoin\]\[stk3\]overlay=([^;]*)\[vs3\]", graph)
    assert overlay, graph
    assert "eof_action=pass" in overlay.group(1) and "format=auto" in overlay.group(1)
    assert re.search(r"\[vs3\]drawtext=.*format=yuv420p\[vout\]", graph)
    assert graph.index("[vs3]drawtext") > graph.index("[vjoin][stk3]overlay=")


def scale_of(plan: FfmpegPlan) -> str:
    return quoted(
        "w", re.search(r"scale=w='[^']*':h='[^']*':eval=frame", sticker_chain(plan)).group(0)
    )  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("quality", "factor"), [(RenderQuality.REVIEW, 1.0), (RenderQuality.PREVIEW, 0.5)]
)
def test_the_size_expression_pops_from_half_rests_and_shrinks_out(
    quality: RenderQuality, factor: float
) -> None:
    plan = build(draft_with(), quality)
    width = scale_of(plan)
    canvas = rotated_canvas()
    base = STICKER_SIZE * factor * canvas / 512

    def even(value: float) -> float:
        return max(2, math.trunc(value / 2) * 2)

    assert evaluate(width, t=0) == even(base * 0.5)
    assert evaluate(width, t=0.3) == even(base)
    assert evaluate(width, t=1.0) == even(base)
    assert evaluate(width, t=1.8) == even(base * 0.85)
    assert max(evaluate(width, t=k / 100) for k in range(30)) > even(base) + 1  # overshoot
    sizes = [evaluate(width, t=1.65 + k / 100) for k in range(16)]
    assert sizes == sorted(sizes, reverse=True)


def angle_of(plan: FfmpegPlan) -> str:
    return quoted("a", sticker_chain(plan))


@pytest.mark.parametrize(("index", "sign"), [(3, -1), (2, 1), (4, 1), (1, -1)])
def test_the_tilt_alternates_between_stickers_on_even_and_odd_clips(index: int, sign: int) -> None:
    plan = build(draft_with(index=index))
    angle = angle_of(plan)
    tilt = sign * 4
    assert math.degrees(evaluate(angle, t=0.3)) == pytest.approx(tilt, abs=1e-4)
    assert math.degrees(evaluate(angle, t=1.5)) == pytest.approx(tilt, abs=1e-4)
    assert math.degrees(evaluate(angle, t=0)) == pytest.approx(tilt + 14, abs=1e-4)
    arrival = [math.degrees(evaluate(angle, t=k / 100)) for k in range(31)]
    assert arrival == sorted(arrival, reverse=True)  # settles monotonically toward the tilt


def test_the_rotation_canvas_is_transparent_and_square() -> None:
    text = sticker_chain(build(draft_with()))
    canvas = rotated_canvas()
    assert f"ow={canvas}:oh={canvas}:c=black@0" in text


def centre_of(plan: FfmpegPlan) -> tuple[float, float]:
    text = overlay_chain(plan)
    x = evaluate(quoted("x", text), overlay_w=0.0)
    y = evaluate(quoted("y", text), overlay_h=0.0)
    return x, y


@pytest.mark.parametrize(
    ("quality", "factor"), [(RenderQuality.REVIEW, 1.0), (RenderQuality.PREVIEW, 0.5)]
)
def test_with_no_text_in_its_way_it_takes_the_bottom_right_corner(
    quality: RenderQuality, factor: float
) -> None:
    plan = build(draft_with(), quality)
    rect = corner_rects()["bottom_right"]
    cx, cy = centre_of(plan)
    assert cx == pytest.approx(round((rect.x + rect.w / 2) * factor), abs=1)
    assert cy == pytest.approx(round((rect.y + rect.h / 2) * factor), abs=1)
    assert not [w for w in plan.warnings if w.startswith("sticker")]


def corner_of(plan: FfmpegPlan) -> str:
    cx, cy = centre_of(plan)
    for name, rect in corner_rects().items():
        if abs(cx - (rect.x + rect.w / 2)) <= 1 and abs(cy - (rect.y + rect.h / 2)) <= 1:
            return name
    raise AssertionError((cx, cy))


def test_text_at_the_bottom_while_it_is_up_sends_it_to_the_top_right() -> None:
    # the cta (bottom) is moved onto the sticker's life (12.75 s - 14.55 s)
    plan = build(draft_with(texts=[(1, 12_000, 15_000)]))
    assert corner_of(plan) == "top_right"
    assert not [w for w in plan.warnings if w.startswith("sticker")]


def test_text_at_the_top_while_it_is_up_leaves_the_bottom_corner() -> None:
    plan = build(draft_with(top_text=(12_000, 15_000)))
    assert corner_of(plan) == "bottom_right"


def test_text_that_has_left_before_it_appears_does_not_matter() -> None:
    plan = build(draft_with(texts=[(1, 10_000, 12_700)]))
    assert corner_of(plan) == "bottom_right"


def test_text_top_and_bottom_leaves_no_free_corner_so_it_is_skipped_with_a_warning() -> None:
    draft = draft_with(texts=[(1, 12_000, 15_000)], top_text=(12_000, 15_000))
    plan = build(draft)
    assert "stk0" not in plan.filter_graph and "stk3" not in plan.filter_graph
    assert plan.warnings.count("sticker_skipped: clip 3 has no free corner") == 1
    assert len([a for a in plan.argv if a == "-i"]) == len(draft.timeline.tracks.video)


def test_the_numeral_of_another_clip_that_is_still_up_blocks_by_time() -> None:
    # clip 0's numeral (0-1.2 s) is not on clip 1's sticker (appears at 3.4 s): free corner; but a
    # numeral that is up at the onset keeps blocking the corners it covers
    from vian_studio.rendering.sticker import corner_rects as rects_of

    assert free_corner(StickerTiming(500, 1000), [(0, 1200, rects_of()["bottom_right"])]) == (
        "bottom_left"
    )


def test_a_numeral_that_is_gone_before_the_sticker_appears_leaves_the_corner_free() -> None:
    # clip 1 (2-6 s): the numeral lives 2-3.2 s, the sticker appears at 3.4 s
    plan = build(draft_with(index=1, numeral=2))
    assert corner_of(plan) == "bottom_right"
    assert "stk" in plan.filter_graph and not [w for w in plan.warnings if "sticker" in w]


def test_a_sticker_with_under_700_ms_to_live_is_skipped_without_a_warning() -> None:
    draft = draft_with(index=4)
    copy = draft.model_copy(deep=True)
    video = copy.timeline.tracks.video
    video[4] = video[4].model_copy(update={"source_out_ms": video[4].source_in_ms + 1000})
    plan = build(copy)
    assert "[stk" not in plan.filter_graph and not [w for w in plan.warnings if "sticker" in w]


def test_a_sticker_on_a_collage_is_ignored_by_the_renderer() -> None:
    def edit(raw: dict[str, Any]) -> None:
        video = clip(raw, 2)
        start = BOUNDS["scene-10"].start_ms
        length = video["source_out_ms"] - video["source_in_ms"]
        video.update(
            layout="split2",
            sticker="wow",
            panels=[
                {"scene_id": "scene-10", "source_in_ms": start, "source_out_ms": start + length}
            ],
        )

    plan = build(make_effect_draft(BOUNDS, edit, video_format="story"))
    assert "[stk" not in plan.filter_graph


def test_a_missing_picture_file_is_skipped_with_a_warning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(sticker_module, "STICKER_DIR", tmp_path)
    plan = build(draft_with())
    assert "[stk" not in plan.filter_graph
    assert [w for w in plan.warnings if w.startswith("sticker_skipped")] == [
        "sticker_skipped: clip 3 has no picture file for 'yum'"
    ]


def test_two_stickers_are_chained_in_clip_order() -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 1).update(sticker="fire")
        clip(raw, 3).update(sticker="heart")

    plan = build(make_effect_draft(BOUNDS, edit, video_format="story"))
    graph = plan.filter_graph
    assert "[vjoin][stk1]overlay=" in graph and "[vs1][stk3]overlay=" in graph
    assert "[vs3]drawtext" in graph
    pictures = [a for a in plan.argv if a.endswith(".png")]
    assert pictures == [str(sticker_path("fire")), str(sticker_path("heart"))]


def test_the_sticker_and_the_numeral_of_one_timeline_share_the_overlay_chain() -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 1).update(numeral=1)
        clip(raw, 3).update(sticker="yum")

    graph = build(make_effect_draft(BOUNDS, edit, video_format="story")).filter_graph
    assert "[vjoin][num1]overlay=" in graph and "[vn1][stk3]overlay=" in graph
    assert "[vs3]drawtext" in graph


def test_no_sticker_keeps_the_old_graph_and_inputs() -> None:
    plain = build(draft_with(name="none"))
    assert "stk" not in plain.filter_graph and ".png" not in " ".join(plain.argv)
    assert "[vjoin]drawtext=" in plain.filter_graph or "[vjoin]drawbox=" in plain.filter_graph


# ------------------------------------------------------ a sticker waits for its own numeral


def shortened_clip(draft: TimelineDraft, index: int, duration_ms: int) -> TimelineDraft:
    copy = draft.model_copy(deep=True)
    video = copy.timeline.tracks.video
    video[index] = video[index].model_copy(
        update={"source_out_ms": video[index].source_in_ms + duration_ms}
    )
    return copy


def test_timing_without_a_numeral_is_what_it_always_was() -> None:
    assert sticker_timing(11000, 5000) == StickerTiming(12750, 1800)
    assert sticker_timing(11000, 5000, None) == StickerTiming(12750, 1800)
    assert sticker_timing(0, 5000, 400) == StickerTiming(1750, 1800)  # numeral gone by then


def test_a_sticker_waits_until_the_numeral_of_its_clip_has_gone_plus_100_ms() -> None:
    # a 2.2 s item clip from 11 s: it would appear at 11.77 s, the numeral is up until 12.2 s
    assert sticker_timing(11000, 2200, 12200) == StickerTiming(12300, 900)
    assert sticker_timing(0, 2500, 1200) == StickerTiming(1300, 1200)


def test_a_clip_with_too_little_time_left_after_the_numeral_gets_none() -> None:
    assert sticker_timing(11000, 1600, 12200) is None  # 300 ms left
    assert sticker_timing(0, 2000, 1200) == StickerTiming(1300, 700)  # exactly the minimum
    assert sticker_timing(0, 1990, 1200) is None


def test_an_item_clip_of_2_2_s_shows_its_sticker_after_the_numeral_inside_the_clip() -> None:
    base = draft_with(index=3, numeral=2)
    plan = build(shortened_clip(base, 3, 2200))
    text = sticker_chain(plan)
    assert "setpts=PTS+12.300/TB" in text and "trim=duration=0.900," in text
    assert not [w for w in plan.warnings if "sticker" in w]
    assert corner_of(plan) == "bottom_right"  # the numeral no longer blocks the corners
    assert 12.300 + 0.900 <= (11000 + 2200) / 1000 + 1e-9  # it leaves with its clip


def test_an_item_clip_of_1_6_s_skips_its_sticker_silently() -> None:
    base = draft_with(index=3, numeral=2)
    plan = build(shortened_clip(base, 3, 1600))
    assert "[stk" not in plan.filter_graph and not [w for w in plan.warnings if "sticker" in w]
    assert "[vn3]" in plan.filter_graph or "num3" in plan.filter_graph  # the numeral stays


def test_a_clip_without_a_numeral_keeps_its_old_sticker_chain() -> None:
    text = sticker_chain(build(draft_with()))
    assert "setpts=PTS+12.750/TB" in text and "trim=duration=1.800," in text
