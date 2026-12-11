"""Hook punch (`punch`): the hook text starts several times its size and settles to its laid-out
size in 0.6 s (expo-out with a 3 % settle dip), over a narrower wrap so the block can grow; the
first clip's picture is pulled back from 124 % to 100 % at the same time. The text never leaves
the safe zone: the peak is clamped to what fits. Anything that cannot be drawn this way is drawn
as `pop` (silently), never as an error."""

import re
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.drawexpr import argument, evaluate
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering import filtergraph
from vian_studio.rendering.filtergraph import (
    HOOK_PUNCH_FROM,
    HOOK_PUNCH_MIN,
    HOOK_PUNCH_MS,
    HOOK_PUNCH_SETTLE,
    HOOK_PUNCH_SETTLE_MS,
    HOOK_PUNCH_WRAP,
    PULL_FROM,
    PULL_MS,
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
    hook_punch_zone,
)
from vian_studio.rendering.subtitles import (
    BOX_PADDING,
    REF_HEIGHT,
    REF_WIDTH,
    SAFE_ZONE,
    ApproxMeasure,
    SafeZone,
    TextLayout,
    TextLayouter,
    punch_peak,
)

BOUNDS = make_bounds(20)
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
MEASURE = ApproxMeasure()
LAYOUTER = TextLayouter(MEASURE)
HOOK = "Mâm cơm này khiến bạn muốn tan làm sớm"  # nine words: four lines in the narrow wrap
WORDS = "Mâm cơm này khiến bạn muốn tan làm sớm hơn nữa vì thơm quá trời ơi đất hỡi".split()


def hook(words: int) -> str:
    return " ".join(WORDS[:words])


def draft_with(
    animation: str = "punch",
    *,
    hook_text: str = HOOK,
    video_format: str = "story",
    cta_animation: str | None = None,
    motion: str | None = None,
) -> TimelineDraft:
    def edit(raw: dict[str, Any]) -> None:
        overlays = raw["timeline"]["tracks"]["text"]
        overlays[0].update(animation=animation, text=hook_text)
        if cta_animation is not None:
            overlays[1].update(animation=cta_animation)
        if motion is not None:
            raw["timeline"]["tracks"]["video"][0]["motion"] = motion

    return make_effect_draft(BOUNDS, edit, video_format=video_format)


def build(draft: TimelineDraft, quality: RenderQuality = RenderQuality.REVIEW) -> FfmpegPlan:
    builder = FilterGraphBuilder(Settings(_env_file=None, render_fps=30), LAYOUTER)
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    return builder.build(draft, assets, quality=quality, ffmpeg="ffmpeg", output=Path("out.mp4"))


def hook_filter(plan: FfmpegPlan, overlay: int = 0) -> str:
    found = re.findall(
        rf"drawtext=fontfile=font\.ttf:textfile=overlay_{overlay:02d}\.txt:.*?enable='[^']*'",
        plan.filter_graph,
    )
    assert len(found) == 1, plan.filter_graph
    return found[0]


def at(filters: str, t: float) -> tuple[float, float]:
    """(fontsize, y) of a punch/pop drawtext at time t."""
    return evaluate(argument("fontsize", filters), t=t), evaluate(argument("y", filters), t=t)


def test_constants() -> None:
    assert (
        HOOK_PUNCH_FROM,
        HOOK_PUNCH_MS,
        HOOK_PUNCH_WRAP,
        HOOK_PUNCH_MIN,
        HOOK_PUNCH_SETTLE,
        HOOK_PUNCH_SETTLE_MS,
        PULL_FROM,
        PULL_MS,
    ) == (2.7, 600, 1.6, 1.25, 0.03, 200, 1.24, 600)


# ---------------------------------------------------------------- punch_peak


def narrow_layout(text: str) -> TextLayout:
    return TextLayouter(MEASURE, hook_punch_zone(SAFE_ZONE)).layout(text, "hook_primary")


def test_the_narrow_wrap_is_a_column_one_point_six_times_narrower_than_the_safe_zone() -> None:
    zone = hook_punch_zone(SAFE_ZONE)
    assert zone.left == zone.right == 278
    assert (zone.top, zone.bottom) == (SAFE_ZONE.top, SAFE_ZONE.bottom)
    assert (REF_WIDTH - 2 * zone.left) * HOOK_PUNCH_WRAP == pytest.approx(840, abs=2)


def test_a_one_or_two_word_hook_gets_the_full_punch() -> None:
    for words in (1, 2):
        layout = narrow_layout(hook(words))
        assert len(layout.lines) == 1
        assert punch_peak(layout, SAFE_ZONE, BOX_PADDING, HOOK_PUNCH_FROM) == HOOK_PUNCH_FROM


def test_a_four_line_hook_peaks_around_one_and_a_half() -> None:
    layout = narrow_layout(HOOK)
    assert len(layout.lines) == 4
    assert punch_peak(layout, SAFE_ZONE, BOX_PADDING, HOOK_PUNCH_FROM) == pytest.approx(
        1.58, abs=0.1
    )


def test_a_block_that_touches_the_zone_cannot_grow() -> None:
    layout = LAYOUTER.layout("Ngon quá trời ơi này", "hook_primary")
    wide = TextLayout(
        layout.style,
        layout.lines,
        layout.font_size,
        REF_WIDTH - 2 * SAFE_ZONE.right,  # the full zone
        layout.height,
        SAFE_ZONE.right,
        layout.top,
        (),
    )
    assert punch_peak(wide, SAFE_ZONE, BOX_PADDING, HOOK_PUNCH_FROM) <= 1.0
    tall = TextLayout(
        layout.style,
        layout.lines,
        layout.font_size,
        layout.width,
        REF_HEIGHT - SAFE_ZONE.bottom - SAFE_ZONE.top,  # the full zone
        layout.left,
        SAFE_ZONE.top,
        (),
    )
    assert punch_peak(tall, SAFE_ZONE, BOX_PADDING, HOOK_PUNCH_FROM) <= 1.0


def test_the_peak_never_exceeds_the_limit() -> None:
    layout = narrow_layout(hook(1))
    assert punch_peak(layout, SAFE_ZONE, BOX_PADDING, 1.4) == 1.4


# ---------------------------------------------------------------- the text


def test_a_typical_hook_is_drawn_in_the_narrow_layout_as_one_drawtext() -> None:
    plan = build(draft_with())
    layout = plan.layouts[0]
    assert layout.width <= REF_WIDTH - 2 * 278  # the narrow column
    assert len(layout.lines) == 4
    filters = hook_filter(plan)
    assert "expansion=none" in filters and "box=1" in filters and "x=(w-text_w)/2" in filters
    assert any(f.name == "overlay_00.txt" and f.text == layout.file_text for f in plan.staged)
    assert HOOK not in plan.filter_graph


def test_the_size_starts_at_the_clamped_peak_settles_dips_at_most_three_percent_and_rests() -> None:
    plan = build(draft_with())
    layout = plan.layouts[0]
    filters = hook_filter(plan)
    peak = punch_peak(layout, SAFE_ZONE, BOX_PADDING, HOOK_PUNCH_FROM)
    size = layout.font_size
    assert at(filters, 0.0)[0] == round(size * peak)
    assert at(filters, 0.8)[0] == size and at(filters, 1.5)[0] == size
    sizes = [at(filters, k * 0.01)[0] for k in range(120)]
    assert max(sizes) == sizes[0]
    assert min(sizes) >= size * (1 - HOOK_PUNCH_SETTLE) - 1
    # a fast ease-out: most of the travel is done by the first fifth of a second
    assert at(filters, 0.2)[0] - size < 0.3 * (sizes[0] - size)


def test_the_block_grows_about_its_centre_and_rests_exactly_at_the_laid_out_top() -> None:
    plan = build(draft_with())
    layout = plan.layouts[0]
    filters = hook_filter(plan)
    rest = layout.top + BOX_PADDING
    assert at(filters, 0.8)[1] == rest and at(filters, 1.9)[1] == rest
    height = len(layout.lines) * round(layout.font_size * 1.2)
    peak = punch_peak(layout, SAFE_ZONE, BOX_PADDING, HOOK_PUNCH_FROM)
    assert at(filters, 0.0)[1] == pytest.approx(rest - (peak - 1) * height / 2, abs=0.5)


@pytest.mark.parametrize("hook_text", [hook(1), hook(3), HOOK, hook(14)])
@pytest.mark.parametrize("quality", [RenderQuality.REVIEW, RenderQuality.PREVIEW])
def test_the_block_stays_inside_the_safe_zone_at_every_sample(
    hook_text: str, quality: RenderQuality
) -> None:
    plan = build(draft_with(hook_text=hook_text), quality)
    scale = 1.0 if quality is RenderQuality.REVIEW else 0.5
    layout = plan.layouts[0]
    filters = hook_filter(plan)
    pad = BOX_PADDING * scale
    height = len(layout.lines) * round(layout.font_size * 1.2) * scale
    text_width = (layout.width - 2 * BOX_PADDING) * scale
    rest = (layout.top + BOX_PADDING) * scale
    margin = max(SAFE_ZONE.left, SAFE_ZONE.right) * scale
    for t in (0.0, 0.05, 0.1, 0.2, 0.35, 0.6, 0.7, 0.8, 1.2, 1.9):
        _, y = at(filters, t)
        k = 1 + 2 * (rest - y) / height  # the scale, from where the block's top sits
        left = REF_WIDTH * scale / 2 - k * text_width / 2 - pad
        right = REF_WIDTH * scale / 2 + k * text_width / 2 + pad
        assert left >= margin - 1.01 and right <= REF_WIDTH * scale - margin + 1.01, (t, k)
        assert y - pad >= SAFE_ZONE.top * scale - 1.01, (t, y)
        assert y + k * height + pad <= (REF_HEIGHT - SAFE_ZONE.bottom) * scale + 1.01, (t, y)


def test_in_the_preview_the_sizes_and_offsets_are_half_and_the_times_equal() -> None:
    review = hook_filter(build(draft_with(), RenderQuality.REVIEW))
    preview = hook_filter(build(draft_with(), RenderQuality.PREVIEW))
    for t in (0.0, 0.1, 0.3, 0.7, 1.5):
        big, small = at(review, t), at(preview, t)
        assert abs(small[0] - big[0] / 2) <= 1
        assert abs(small[1] - big[1] / 2) <= 1.5
    assert re.search(r"enable='between\(t,0\.000,", review) and "between(t,0.000," in preview


def test_a_hook_that_does_not_fit_the_narrow_wrap_is_drawn_as_pop_on_the_normal_layout() -> None:
    text = hook(15)
    assert not narrow_layout(text).fits and LAYOUTER.layout(text, "hook_primary").fits
    plan = build(draft_with(hook_text=text))
    assert plan.layouts[0] == LAYOUTER.layout(text, "hook_primary")
    filters = hook_filter(plan)
    assert "0.6+0.4*clip(" in filters  # the pop ramp
    assert at(filters, 0.0)[0] < at(filters, 1.0)[0]  # pop grows from small, punch shrinks


def test_a_peak_below_the_minimum_is_drawn_as_pop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(filtergraph, "HOOK_PUNCH_MIN", 9.0)
    plan = build(draft_with())
    assert "0.6+0.4*clip(" in hook_filter(plan)
    assert plan.layouts[0] == LAYOUTER.layout(HOOK, "hook_primary")


def test_a_punch_that_falls_back_adds_no_warning() -> None:
    plan = build(draft_with(hook_text=hook(15)))
    assert not [w for w in plan.warnings if "punch" in w]


def test_punch_on_any_other_overlay_is_drawn_as_pop() -> None:
    plan = build(draft_with(cta_animation="punch"))
    cta = hook_filter(plan, 1)
    assert "0.6+0.4*clip(" in cta
    overlay = build_draft_overlay(1)
    assert plan.layouts[1] == LAYOUTER.layout(overlay.text, overlay.style, overlay.position)


def build_draft_overlay(index: int) -> Any:
    return draft_with(cta_animation="punch").timeline.tracks.text[index]


# ---------------------------------------------------------------- the picture pull


def clip_chain(plan: FfmpegPlan, index: int) -> str:
    return next(c for c in plan.filter_graph.split(";") if c.endswith(f"[v{index}]"))


def corner(chain: str, name: str, **variables: float) -> float:
    found = re.search(rf"{name}='([^']*)'", chain.split("perspective=")[1])
    assert found, chain
    return evaluate(found.group(1), **variables)


def test_the_first_clip_is_pulled_back_from_124_percent_while_the_hook_punches() -> None:
    plan = build(draft_with())
    chain = clip_chain(plan, 0)
    assert "perspective=" in chain and "exp(" in chain
    w, h = 1080, 1920
    first = round(0.6 * 30)
    # first frame (FFmpeg's `on` is 1 there): a window 1/1.24 of the frame, centred
    for on in (0, 1):
        assert corner(chain, "x0", on=on, W=w, H=h) == pytest.approx(w / 2 - w / 2 / PULL_FROM)
        assert corner(chain, "x1", on=on, W=w, H=h) == pytest.approx(w / 2 + w / 2 / PULL_FROM)
        assert corner(chain, "y0", on=on, W=w, H=h) == pytest.approx(h / 2 - h / 2 / PULL_FROM)
    # from frame 18 (0.6 s) on the window is the whole frame, exactly
    for on in (first + 1, first + 2, 60):
        assert corner(chain, "x0", on=on, W=w, H=h) == 0
        assert corner(chain, "x1", on=on, W=w, H=h) == w
        assert corner(chain, "y2", on=on, W=w, H=h) == h
    # it only ever gets wider
    lefts = [corner(chain, "x0", on=on, W=w, H=h) for on in range(1, first + 2)]
    assert lefts == sorted(lefts, reverse=True) and lefts[0] > 100


def test_no_pull_without_a_punch_hook_so_the_graph_is_the_plain_one() -> None:
    for animation in ("none", "pop", "fade"):
        assert "exp(" not in build(draft_with(animation)).filter_graph
    plain = build(draft_with("none"))
    assert "perspective" not in clip_chain(plain, 0)


def test_the_pull_does_not_depend_on_the_text_falling_back_to_pop() -> None:
    plan = build(draft_with(hook_text=hook(15)))
    assert "exp(" in clip_chain(plan, 0)


def test_only_the_first_clip_is_pulled() -> None:
    plan = build(draft_with())
    for index in range(1, 5):
        assert "perspective" not in clip_chain(plan, index)


def test_a_first_clip_with_its_own_motion_keeps_it() -> None:
    plan = build(draft_with(motion="zoom_in"))
    chain = clip_chain(plan, 0)
    assert "perspective=" in chain and "exp(" not in chain
    assert "on/" in chain  # zoom_in's own frame-number expression


def test_a_punch_on_a_later_overlay_does_not_pull_the_picture() -> None:
    plan = build(draft_with("none", cta_animation="punch"))
    assert "exp(" not in clip_chain(plan, 0)
    assert "exp(" not in plan.filter_graph


def test_the_narrow_zone_is_never_wider_than_the_one_it_comes_from() -> None:
    wide = SafeZone(left=400, right=400, top=200, bottom=480)
    assert hook_punch_zone(wide).left >= 400
