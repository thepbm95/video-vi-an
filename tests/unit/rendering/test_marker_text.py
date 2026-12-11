"""Marker (`marker`): a block of the accent colour wipes left to right behind a phrase of the text
(five stepped `drawbox`es: a box has no time variable), and the words on it turn from white to a
dark ink. The phrase is `highlight_text`; one that is missing or not in the drawn text leaves the
words plain with a warning (never an error). The block stays inside the overlay's laid-out block."""

import re
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.drawexpr import argument, drawtexts
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    ACCENT_COLOR,
    MARKER_DELAY_MS,
    MARKER_INK,
    MARKER_MS,
    MARKER_PAD,
    MARKER_STEPS,
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
)
from vian_studio.rendering.subtitles import (
    REF_HEIGHT,
    REF_WIDTH,
    SAFE_ZONE,
    ApproxMeasure,
    TextLayout,
    TextLayouter,
    highlighted_words,
    word_boxes,
)

BOUNDS = make_bounds(20)
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
MEASURE = ApproxMeasure()
LAYOUTER = TextLayouter(MEASURE)
HOOK = "Bún chả Hà Nội thơm lừng khói than hoa ngon quá"
CTA = "Ghé quán ăn thử ngay hôm nay"  # two lines at the CTA's size


def draft_with(phrase: str | None = "ăn thử", *, cta: str = CTA) -> TimelineDraft:
    def edit(raw: dict[str, Any]) -> None:
        overlay = raw["timeline"]["tracks"]["text"][1]
        overlay.update(animation="marker", text=cta)
        if phrase is not None:
            overlay["highlight_text"] = phrase

    return make_effect_draft(BOUNDS, edit, video_format="kitchen")


def build(draft: TimelineDraft, quality: RenderQuality = RenderQuality.REVIEW) -> FfmpegPlan:
    builder = FilterGraphBuilder(Settings(_env_file=None, render_fps=30), LAYOUTER)
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    return builder.build(draft, assets, quality=quality, ffmpeg="ffmpeg", output=Path("out.mp4"))


def ms(value: float) -> int:
    return round(value * 1000)


class Rect:
    def __init__(self, filters: str) -> None:
        self.x, self.y, self.w, self.h = (int(argument(k, filters)) for k in "xywh")
        window = re.search(r"enable='between\(t,([0-9.]+),([0-9.]+)\)'", filters)
        assert window, filters
        self.on, self.off = float(window.group(1)), float(window.group(2))


def marker_boxes(plan: FfmpegPlan) -> list[Rect]:
    """The accent-coloured drawboxes of the graph, in graph order."""
    found = re.findall(
        rf"drawbox=[^;,]*color={ACCENT_COLOR}:t=fill:enable='[^']*'", plan.filter_graph
    )
    return [Rect(f) for f in found]


def expected_runs(layout: TextLayout, phrase: str, scale: float = 1.0) -> list[tuple[int, ...]]:
    """(x, y, w, h) of each run of marked words on one line: the plan's formula."""
    boxes = word_boxes(layout, MEASURE)
    marked = sorted(highlighted_words(layout, boxes, phrase))
    runs: list[list[int]] = []
    for number in marked:
        if runs and runs[-1][-1] == number - 1 and boxes[number].line == boxes[runs[-1][0]].line:
            runs[-1].append(number)
        else:
            runs.append([number])
    result: list[tuple[int, ...]] = []
    for run in runs:
        first, last = boxes[run[0]], boxes[run[-1]]
        width = last.x + MEASURE.width(last.text, layout.font_size) - first.x + 2 * MARKER_PAD
        height = round(layout.font_size * 1.2)
        result.append(
            (
                round((first.x - MARKER_PAD) * scale),
                round(first.y * scale),
                round(width * scale),
                round(height * scale),
            )
        )
    return result


def test_constants() -> None:
    assert (MARKER_STEPS, MARKER_MS, MARKER_DELAY_MS, MARKER_PAD, MARKER_INK) == (
        5,
        200,
        250,
        6,
        "0x1B1B1B",
    )


def test_five_stepped_boxes_per_run_each_wider_than_the_one_before() -> None:
    draft = draft_with("ăn thử")
    plan = build(draft)
    overlay = draft.timeline.tracks.text[1]
    ((x, y, w, h),) = expected_runs(plan.layouts[1], "ăn thử")
    boxes = marker_boxes(plan)
    assert len(boxes) == 5
    span = overlay.end_ms - overlay.start_ms
    on = overlay.start_ms + min(250, span // 4)
    dur = min(200, span // 4)
    for k, box in enumerate(boxes):
        assert (box.x, box.y, box.h) == (x, y, h)
        assert box.w == round(w * (k + 1) / 5)
        assert box.on == pytest.approx((on + dur * k // 5) / 1000, abs=0.0006)
        assert box.off == pytest.approx(overlay.end_ms / 1000)
    assert [b.w for b in boxes] == sorted(b.w for b in boxes) and boxes[-1].w == w


def test_a_phrase_that_crosses_a_line_break_gets_one_run_per_line() -> None:
    draft = draft_with("thử ngay hôm")
    plan = build(draft)
    layout = plan.layouts[1]
    runs = expected_runs(layout, "thử ngay hôm")
    assert len(runs) == 2  # the layout puts the break inside the phrase
    boxes = marker_boxes(plan)
    assert len(boxes) == 10
    finals = [b for k, b in enumerate(boxes) if k % 5 == 4]
    assert [(b.x, b.y, b.w, b.h) for b in finals] == runs


def test_the_whole_text_marks_every_line_and_a_one_word_phrase_one_word() -> None:
    plan = build(draft_with(CTA))
    assert len(marker_boxes(plan)) == 5 * len(plan.layouts[1].lines)
    plan = build(draft_with("quán"))
    assert len(marker_boxes(plan)) == 5


@pytest.mark.parametrize("phrase", ["quán", "ăn thử", "thử ngay hôm", CTA])
@pytest.mark.parametrize("quality", [RenderQuality.REVIEW, RenderQuality.PREVIEW])
def test_every_box_stays_inside_the_laid_out_block_and_the_safe_zone(
    phrase: str, quality: RenderQuality
) -> None:
    plan = build(draft_with(phrase), quality)
    scale = 1.0 if quality is RenderQuality.REVIEW else 0.5
    layout = plan.layouts[1]
    margin = max(SAFE_ZONE.left, SAFE_ZONE.right)
    for box in marker_boxes(plan):
        assert box.x >= layout.left * scale - 1.01
        assert box.x + box.w <= (layout.left + layout.width) * scale + 1.01
        assert box.y >= layout.top * scale - 1.01
        assert box.y + box.h <= (layout.top + layout.height) * scale + 1.01
        assert box.x >= margin * scale - 1.01
        assert box.x + box.w <= (REF_WIDTH - margin) * scale + 1.01
        assert box.y >= SAFE_ZONE.top * scale - 1.01
        assert box.y + box.h <= (REF_HEIGHT - SAFE_ZONE.bottom) * scale + 1.01


def test_preview_boxes_are_half_the_review_ones() -> None:
    review = marker_boxes(build(draft_with("thử ngay hôm"), RenderQuality.REVIEW))
    preview = marker_boxes(build(draft_with("thử ngay hôm"), RenderQuality.PREVIEW))
    assert len(review) == len(preview)
    for big, small in zip(review, preview, strict=True):
        assert (big.on, big.off) == (small.on, small.off)
        for a, b in ((big.x, small.x), (big.y, small.y), (big.w, small.w), (big.h, small.h)):
            assert abs(b - a / 2) <= 1


class Word:
    def __init__(self, filters: str) -> None:
        self.file = argument("textfile", filters)
        self.number = int(re.search(r"_w(\d+)\.txt", self.file).group(1))  # type: ignore[union-attr]
        self.colour = argument("fontcolor", filters)
        self.border = "borderw=" in filters
        window = re.search(r"enable='between\(t,([0-9.]+),([0-9.]+)\)'", filters)
        assert window, filters
        self.on, self.off = float(window.group(1)), float(window.group(2))


def words_of(plan: FfmpegPlan, overlay: int) -> list[Word]:
    return [Word(f) for f in drawtexts(plan.filter_graph, f"overlay_{overlay:02d}_w")]


def test_marked_words_are_white_until_the_wipe_ends_then_dark_ink_without_a_border() -> None:
    draft = draft_with("ăn thử")
    plan = build(draft)
    overlay = draft.timeline.tracks.text[1]
    boxes = word_boxes(plan.layouts[1], MEASURE)
    marked = highlighted_words(plan.layouts[1], boxes, "ăn thử")
    assert len(marked) == 2
    start, end = overlay.start_ms / 1000, overlay.end_ms / 1000
    done = start + (min(250, (overlay.end_ms - overlay.start_ms) // 4) + 200) / 1000
    drawn = words_of(plan, 1)
    for number in range(len(boxes)):
        mine = [w for w in drawn if w.number == number]
        if number in marked:
            white, ink = mine
            assert (white.colour, white.border, white.on, white.off) == ("white", True, start, done)
            assert (ink.colour, ink.border, ink.on, ink.off) == (MARKER_INK, False, done, end)
        else:
            (plain,) = mine
            assert (plain.colour, plain.border, plain.on, plain.off) == ("white", True, start, end)
    assert len(drawn) == len(boxes) + len(marked)


def test_the_block_box_comes_first_then_the_marker_boxes_then_the_words() -> None:
    plan = build(draft_with("ăn thử"))
    graph = plan.filter_graph
    first_marker = graph.index(f"color={ACCENT_COLOR}:t=fill")
    first_word = graph.index("textfile=overlay_01_w00.txt")
    block = graph.rindex("color=black@0.4:t=fill", 0, first_marker)
    assert "textfile=overlay_01" not in graph[block:first_marker]  # box, then the marker boxes
    assert first_marker < first_word
    assert graph.rindex(f"color={ACCENT_COLOR}:t=fill") < first_word


def test_every_word_is_read_from_its_own_file_and_the_text_stays_out_of_the_graph() -> None:
    plan = build(draft_with("ăn thử"))
    words = [w.text for w in word_boxes(plan.layouts[1], MEASURE)]
    staged = [f.text for f in plan.staged if f.name.startswith("overlay_01_w")]
    assert staged == words
    assert "overlay_01.txt" not in {f.name for f in plan.staged}
    for filters in drawtexts(plan.filter_graph, "overlay_01_w"):
        assert "expansion=none" in filters and "y_align=font" in filters
    assert not any(word in plan.filter_graph for word in words if len(word) > 2)


@pytest.mark.parametrize("phrase", [None, "không có trong chữ"])
def test_a_missing_or_unknown_phrase_leaves_the_words_plain_with_a_warning(
    phrase: str | None,
) -> None:
    draft = draft_with(phrase)
    plan = build(draft)
    assert marker_boxes(plan) == []
    assert MARKER_INK not in plan.filter_graph
    boxes = word_boxes(plan.layouts[1], MEASURE)
    drawn = words_of(plan, 1)
    assert len(drawn) == len(boxes) and all(w.colour == "white" and w.border for w in drawn)
    found = [w for w in plan.warnings if w.startswith("marker of overlay 1:")]
    assert len(found) == 1 and "not in the drawn text" in found[0]
    assert plan.filter_graph.count("drawbox=") == 1  # only the block box (overlay 0 is plain)


def test_a_phrase_with_other_spacing_is_found_like_highlight_finds_it() -> None:
    plan = build(draft_with("ăn   thử"))  # collapsed spaces, like `highlight`
    assert len(marker_boxes(plan)) == 5


# ---------------------------------------------------------------- schema


def test_marker_validates_with_and_without_a_phrase_and_with_one_not_in_the_text() -> None:
    for phrase in ("ăn thử", None, "không có trong chữ"):
        draft = draft_with(phrase)
        assert draft.timeline.tracks.text[1].animation == "marker"
        assert draft.timeline.tracks.text[1].highlight_text == phrase
