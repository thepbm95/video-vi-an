"""Big numeral (`VideoClip.numeral`, set by code for the Top 3 items): a transparent canvas the size
of the safe zone, one big yellow digit that shrinks from 148 % to its size in 0.88 s while it fades
in and out and sharpens (staged blur), overlaid at the clip's start BEFORE the text chain so text
stays on top. A timeline without a numeral keeps the exact graph it always had."""

import re
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.drawexpr import argument, evaluate
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    ACCENT_COLOR,
    NUMERAL_BLUR,
    NUMERAL_BORDER,
    NUMERAL_FADE_IN_MS,
    NUMERAL_FADE_OUT_MS,
    NUMERAL_FONT,
    NUMERAL_FROM,
    NUMERAL_LIFE_MS,
    NUMERAL_MIN_LIFE_MS,
    NUMERAL_SHRINK_MS,
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
    numeral_font_size,
)
from vian_studio.rendering.subtitles import (
    REF_HEIGHT,
    REF_WIDTH,
    SAFE_ZONE,
    ApproxMeasure,
    PillowMeasure,
    TextLayouter,
    find_font,
)

BOUNDS = make_bounds(20)
IDS = list(BOUNDS)
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
LAYOUTER = TextLayouter(ApproxMeasure())
SETTINGS = Settings(_env_file=None, render_fps=30)
# the safe-zone box the numeral lives in (reference px)
BOX_X = max(SAFE_ZONE.left, SAFE_ZONE.right)
BOX_Y = SAFE_ZONE.top
BOX_W = REF_WIDTH - 2 * BOX_X
BOX_H = REF_HEIGHT - SAFE_ZONE.bottom - SAFE_ZONE.top


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def draft_with(index: int = 1, numeral: int | None = 2, **fields: Any) -> TimelineDraft:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, index).update(numeral=numeral, **fields)

    return make_effect_draft(BOUNDS, edit, video_format="story")


def build(draft: TimelineDraft, quality: RenderQuality = RenderQuality.REVIEW) -> FfmpegPlan:
    builder = FilterGraphBuilder(SETTINGS, LAYOUTER)
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    return builder.build(draft, assets, quality=quality, ffmpeg="ffmpeg", output=Path("out.mp4"))


def numeral_chain(plan: FfmpegPlan) -> str:
    return next(c for c in plan.filter_graph.split(";") if c.startswith("color=c=black@0:"))


def numeral_drawtext(plan: FfmpegPlan) -> str:
    """The numeral's drawtext filter (from `drawtext=` up to the `split`)."""
    return "drawtext=" + numeral_chain(plan).split(",drawtext=")[1].split(",split=")[0]


def test_constants() -> None:
    assert (
        NUMERAL_FROM,
        NUMERAL_SHRINK_MS,
        NUMERAL_LIFE_MS,
        NUMERAL_FADE_IN_MS,
        NUMERAL_FADE_OUT_MS,
        NUMERAL_FONT,
        NUMERAL_BORDER,
        NUMERAL_MIN_LIFE_MS,
        NUMERAL_BLUR,
    ) == (1.48, 880, 1200, 180, 320, 900, 8, 500, ((0, 120, 14.0), (120, 260, 6.0)))
    assert (BOX_X, BOX_Y, BOX_W, BOX_H) == (120, 200, 840, 1240)


# ---------------------------------------------------------------- font size


class WideDigits:
    """A font whose digits are 0.696 em wide (DejaVu Sans Bold's), the widest we expect."""

    def width(self, text: str, size: int) -> float:
        return 0.696 * size * len(text)


def test_the_digit_font_keeps_the_peak_inside_the_canvas_for_every_digit() -> None:
    measures: list[Any] = [ApproxMeasure(), WideDigits()]
    font = find_font(SETTINGS)
    if font is not None:
        measures.append(PillowMeasure(font))
    for measure in measures:
        for digit in range(1, 10):
            size = numeral_font_size(measure, digit)
            assert 100 <= size <= NUMERAL_FONT
            assert measure.width(str(digit), size) * NUMERAL_FROM <= BOX_W * 0.96 + 1, (
                type(measure).__name__,
                digit,
            )


def test_a_normal_font_gets_the_full_900_px_and_a_wide_one_less() -> None:
    assert numeral_font_size(ApproxMeasure(), 3) == NUMERAL_FONT
    assert numeral_font_size(WideDigits(), 3) == 782  # floor(0.96 * 840 / (1.48 * 0.696))


# ---------------------------------------------------------------- the graph


@pytest.mark.parametrize(
    ("quality", "scale"), [(RenderQuality.REVIEW, 1.0), (RenderQuality.PREVIEW, 0.5)]
)
def test_the_canvas_is_the_safe_zone_box_and_is_overlaid_where_the_box_is(
    quality: RenderQuality, scale: float
) -> None:
    plan = build(draft_with(), quality)
    chain = numeral_chain(plan)
    assert f"s={round(BOX_W * scale)}x{round(BOX_H * scale)}:" in chain
    assert re.search(r":r=30:d=1\.200,format=rgba,drawtext=", chain)
    overlay = (
        f"overlay=x={round(BOX_X * scale)}:y={round(BOX_Y * scale)}:eof_action=pass:format=auto"
    )
    assert overlay in plan.filter_graph


def test_the_digit_shrinks_from_148_percent_to_its_size_in_880_ms_then_holds() -> None:
    plan = build(draft_with())
    size = numeral_font_size(ApproxMeasure(), 2)
    fontsize = argument("fontsize", numeral_drawtext(plan))
    assert evaluate(fontsize, t=0.0) == round(size * NUMERAL_FROM)
    assert evaluate(fontsize, t=0.88) == size
    assert evaluate(fontsize, t=1.1) == size
    sizes = [evaluate(fontsize, t=k * 0.02) for k in range(45)]
    assert sizes == sorted(sizes, reverse=True)  # only shrinks
    assert evaluate(fontsize, t=0.44) < size * 1.07  # ease-out: most of the travel is early


def test_the_digit_fades_in_over_180_ms_and_out_over_the_last_320_ms() -> None:
    """Fades scale the alpha channel only (`fade alpha=1`), in the digit's own time (the layer is
    shifted to the clip's start afterwards)."""
    plan = build(draft_with())
    joined = next(c for c in plan.filter_graph.split(";") if "concat=n=3" in c)
    assert "fade=t=in:st=0:d=0.180:alpha=1,fade=t=out:st=0.880:d=0.320:alpha=1" in joined
    assert joined.index("concat=n=3") < joined.index("fade=t=in") < joined.index("setpts=PTS+")
    assert "alpha=" not in numeral_drawtext(plan).replace("alpha=1", "")


def test_the_digit_is_centred_in_the_canvas_yellow_with_a_dark_border() -> None:
    plan = build(draft_with())
    drawtext = numeral_drawtext(plan)
    assert (
        argument("x", drawtext) == "'(w-text_w)/2'" and argument("y", drawtext) == "'(h-text_h)/2'"
    )
    assert f"fontcolor={ACCENT_COLOR}" in drawtext
    assert "borderw=8:bordercolor=black@0.85" in drawtext
    assert "textfile=numeral_01.txt:expansion=none" in drawtext


def test_the_digit_is_staged_alone_and_never_enters_the_graph() -> None:
    plan = build(draft_with(numeral=2))
    staged = {f.name: f.text for f in plan.staged if f.text is not None}
    assert staged["numeral_01.txt"] == "2"
    assert ":text=" not in plan.filter_graph
    assert any(f.name == "font.ttf" for f in plan.staged)


def test_the_blur_is_two_stages_then_sharp_and_scales_with_the_render() -> None:
    for quality, scale in ((RenderQuality.REVIEW, 1.0), (RenderQuality.PREVIEW, 0.5)):
        chain = ";".join(
            c
            for c in build(draft_with(), quality).filter_graph.split(";")
            if c.startswith("[n1") or "split=3" in c
        )
        assert "split=3[n1a][n1b][n1c]" in chain
        assert (
            f"[n1a]gblur=sigma={14 * scale:g},trim=duration=0.120,setpts=PTS-STARTPTS[n1a2]"
            in chain
        )
        assert (
            f"[n1b]gblur=sigma={6 * scale:g},trim=start=0.120:end=0.260,setpts=PTS-STARTPTS[n1b2]"
            in chain
        )
        assert "[n1c]trim=start=0.260,setpts=PTS-STARTPTS[n1c2]" in chain
        assert "[n1a2][n1b2][n1c2]concat=n=3:v=1:a=0" in chain


def test_the_layer_starts_at_the_clip_and_lives_1200_ms() -> None:
    draft = draft_with(index=1)
    plan = build(draft)
    start = draft.timeline.tracks.video[1].timeline_in_ms / 1000
    assert f"setpts=PTS+{start:.3f}/TB,format=rgba[num1]" in plan.filter_graph


def test_the_layer_is_shorter_when_the_video_ends_sooner() -> None:
    draft = draft_with(index=-1, numeral=3)
    copy = draft.model_copy(deep=True)
    video = copy.timeline.tracks.video
    video[-1] = video[-1].model_copy(update={"source_out_ms": video[-1].source_in_ms + 700})
    plan = build(copy)
    assert re.search(r":r=30:d=0\.700,format=rgba", numeral_chain(plan))
    assert "d=0.700" in plan.filter_graph


def test_the_text_chain_comes_after_the_numeral_overlay() -> None:
    plan = build(draft_with())
    graph = plan.filter_graph
    overlay = re.search(r"\[vjoin\]\[num1\]overlay=[^;]*\[(vn1)\]", graph)
    assert overlay, graph
    assert re.search(r"\[vn1\]drawtext=.*format=yuv420p\[vout\]", graph)
    assert graph.index("[vn1]drawtext") > graph.index("overlay=x=")


def test_every_numeral_of_a_timeline_is_chained_in_clip_order() -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 1).update(numeral=1)
        clip(raw, 3).update(numeral=2)

    plan = build(make_effect_draft(BOUNDS, edit, video_format="story"))
    graph = plan.filter_graph
    assert "[vjoin][num1]overlay=" in graph and "[vn1][num3]overlay=" in graph
    assert "[vn3]drawtext" in graph
    assert {f.name for f in plan.staged if f.name.startswith("numeral_")} == {
        "numeral_01.txt",
        "numeral_03.txt",
    }


# ---------------------------------------------------------------- ignored and untouched


def graph_without_numeral() -> str:
    return build(draft_with(numeral=None)).filter_graph


@pytest.mark.parametrize("value", [None, 0, 10, -1, 99])
def test_a_missing_or_out_of_range_numeral_changes_nothing(value: int | None) -> None:
    plan = build(draft_with(numeral=value))
    assert plan.filter_graph == graph_without_numeral()
    assert not [f for f in plan.staged if f.name.startswith("numeral_")]


def test_a_numeral_on_a_clip_that_is_not_single_is_ignored() -> None:
    def edit(raw: dict[str, Any]) -> None:
        video = clip(raw, 2)
        length = video["source_out_ms"] - video["source_in_ms"]
        start = BOUNDS["scene-10"].start_ms
        video.update(
            layout="split2",
            numeral=1,
            panels=[
                {"scene_id": "scene-10", "source_in_ms": start, "source_out_ms": start + length}
            ],
        )

    split = make_effect_draft(BOUNDS, edit, video_format="story")
    plain = split.model_copy(deep=True)
    plain.timeline.tracks.video[2] = plain.timeline.tracks.video[2].model_copy(
        update={"numeral": None}
    )
    assert build(split).filter_graph == build(plain).filter_graph


def test_a_numeral_that_would_live_under_500_ms_is_skipped() -> None:
    draft = draft_with(index=-1, numeral=3)
    copy = draft.model_copy(deep=True)
    video = copy.timeline.tracks.video
    video[-1] = video[-1].model_copy(update={"source_out_ms": video[-1].source_in_ms + 400})
    plain = copy.model_copy(deep=True)
    plain.timeline.tracks.video[-1] = plain.timeline.tracks.video[-1].model_copy(
        update={"numeral": None}
    )
    assert build(copy).filter_graph == build(plain).filter_graph


def test_a_timeline_without_a_numeral_has_the_old_text_chain_head() -> None:
    graph = graph_without_numeral()
    assert "[vjoin]drawtext=" in graph or "[vjoin]drawbox=" in graph
    assert "color=c=black@0" not in graph and "numeral" not in graph
