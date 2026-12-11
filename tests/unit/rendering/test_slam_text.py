"""Slam text (`slam`): words come in 2-3 at a time, each chunk punches in bigger and settles in
130 ms. Every word is drawn from its own staged file at a place computed from `word_boxes`; the
chunk grows about its own centre only as far as the block's padding (+12 px) and the safe zone
allow, and ends exactly at the laid-out place."""

import math
import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from tests.helpers.drawexpr import argument, drawtexts, evaluate
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    SLAM_BACK,
    SLAM_CHUNK_MAX,
    SLAM_FROM,
    SLAM_MS,
    SLAM_REVEAL_MAX_MS,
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
    SafeZone,
    TextLayout,
    TextLayouter,
    slam_chunks,
    slam_peak,
    word_boxes,
)

BOUNDS = make_bounds(20)
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
MEASURE = ApproxMeasure()
LAYOUTER = TextLayouter(MEASURE)
HOOK = "Bún chả Hà Nội thơm lừng khói than hoa ngon quá"  # ten words
CTA = "Ghé quán ăn thử ngay hôm nay"  # six words


def draft_with(*, hook: str = HOOK, cta: str = CTA, video_format: str = "story") -> TimelineDraft:
    def edit(raw: dict[str, Any]) -> None:
        for number, text in enumerate((hook, cta)):
            raw["timeline"]["tracks"]["text"][number].update(animation="slam", text=text)

    return make_effect_draft(
        BOUNDS, edit, video_format=video_format, pillar=FORMATS[video_format].pillars[0]
    )


def build(draft: TimelineDraft, quality: RenderQuality = RenderQuality.REVIEW) -> FfmpegPlan:
    builder = FilterGraphBuilder(Settings(_env_file=None, render_fps=30), LAYOUTER)
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    return builder.build(draft, assets, quality=quality, ffmpeg="ffmpeg", output=Path("out.mp4"))


class Word:
    """One slam drawtext: its size, place and window as expressions."""

    def __init__(self, filters: str) -> None:
        self.filters = filters
        self.file = argument("textfile", filters)
        self.number = int(re.search(r"_w(\d+)\.txt", self.file).group(1))  # type: ignore[union-attr]
        self.fontsize = argument("fontsize", filters)
        self.x = argument("x", filters)
        self.y = argument("y", filters)
        window = re.search(r"enable='between\(t,([0-9.]+),([0-9.]+)\)'", filters)
        assert window, filters
        self.on, self.off = float(window.group(1)), float(window.group(2))

    def at(self, t: float) -> tuple[float, float, float]:
        return (
            evaluate(self.fontsize, t=t),
            evaluate(self.x, t=t),
            evaluate(self.y, t=t),
        )


def words_of(plan: FfmpegPlan, overlay: int) -> list[Word]:
    return [Word(f) for f in drawtexts(plan.filter_graph, f"overlay_{overlay:02d}_w")]


# ---------------------------------------------------------------- chunking

CHUNKS = {
    1: [1],
    2: [2],
    3: [3],
    4: [2, 2],
    5: [3, 2],
    6: [3, 3],
    7: [3, 2, 2],
    8: [3, 3, 2],
    9: [3, 3, 3],
    10: [3, 3, 2, 2],
    11: [3, 3, 3, 2],
    12: [3, 3, 3, 3],
    13: [3, 3, 3, 2, 2],
    14: [3, 3, 3, 3, 2],
}


@pytest.mark.parametrize("count", sorted(CHUNKS))
def test_slam_chunks_split_the_words_evenly_with_the_bigger_chunks_first(count: int) -> None:
    assert slam_chunks(count) == CHUNKS[count]
    assert sum(CHUNKS[count]) == count
    assert max(CHUNKS[count]) <= SLAM_CHUNK_MAX


def test_slam_chunks_of_no_words_is_empty() -> None:
    assert slam_chunks(0) == []


# ---------------------------------------------------------------- the pure containment maths


def layout_of(text: str, style: str = "hook_primary") -> TextLayout:
    return LAYOUTER.layout(text, style)


def test_a_short_chunk_in_a_wide_block_gets_the_full_punch() -> None:
    layout = layout_of(HOOK)
    boxes = word_boxes(layout, MEASURE)
    first = boxes[0]
    rect = (
        first.x,
        first.y,
        first.x + MEASURE.width(first.text, layout.font_size),
        first.y + round(layout.font_size * 1.2),
    )
    assert slam_peak(rect, layout, SAFE_ZONE, SLAM_FROM) == pytest.approx(SLAM_FROM)


def test_a_chunk_that_fills_its_line_may_only_use_the_padding() -> None:
    layout = layout_of("Ngon quá trời")  # one tight line: the block is the line + 18 px
    boxes = word_boxes(layout, MEASURE)
    left = boxes[0].x
    right = boxes[-1].x + MEASURE.width(boxes[-1].text, layout.font_size)
    rect = (left, boxes[0].y, right, boxes[0].y + round(layout.font_size * 1.2))
    peak = slam_peak(rect, layout, SAFE_ZONE, SLAM_FROM)
    half = (right - left) / 2
    assert peak == pytest.approx(1 + (18 + 12) / half, abs=0.02)
    assert 1.0 < peak < SLAM_FROM


def test_a_chunk_touching_the_safe_zone_does_not_grow_at_all() -> None:
    layout = layout_of("Ngon quá trời")
    zone = SafeZone(
        left=layout.left, right=layout.left, top=layout.top + 18, bottom=REF_HEIGHT - layout.top
    )
    rect = (layout.left, layout.top + 18, layout.left + layout.width, layout.top + 60)
    assert slam_peak(rect, layout, zone, SLAM_FROM) == pytest.approx(1.0)


def test_slam_peak_never_exceeds_the_limit_nor_goes_below_one() -> None:
    layout = layout_of(HOOK)
    for box in word_boxes(layout, MEASURE):
        rect = (box.x, box.y, box.x + MEASURE.width(box.text, layout.font_size), box.y + 86)
        assert 1.0 <= slam_peak(rect, layout, SAFE_ZONE, 1.1) <= 1.1


# ---------------------------------------------------------------- the graph


def test_constants() -> None:
    assert (SLAM_FROM, SLAM_MS, SLAM_BACK, SLAM_CHUNK_MAX, SLAM_REVEAL_MAX_MS) == (
        1.3,
        130,
        1.6,
        3,
        900,
    )


def test_every_word_has_its_own_drawtext_file_and_the_text_never_enters_the_graph() -> None:
    plan = build(draft_with())
    for index, text in enumerate((HOOK, CTA)):
        drawn = words_of(plan, index)
        assert [w.number for w in drawn] == list(range(len(text.split())))
        for word in drawn:
            assert "expansion=none" in word.filters
            assert "y_align=font" in word.filters
            assert "borderw=3" in word.filters
        staged = [f.text for f in plan.staged if f.name.startswith(f"overlay_{index:02d}_w")]
        assert staged == [w.text for w in word_boxes(plan.layouts[index], MEASURE)]
        assert f"overlay_{index:02d}.txt" not in {f.name for f in plan.staged}
        assert not any(word in plan.filter_graph for word in text.split() if len(word) > 3)
    for index in range(2):  # the box grows with the chunks (test_box_first), then is the block's
        layout = plan.layouts[index]
        whole = f"drawbox=x={layout.left}:y={layout.top}:w={layout.width}:h={layout.height}:"
        assert whole in plan.filter_graph


def test_chunks_enter_one_after_another_spread_over_half_the_overlay_at_most() -> None:
    draft = draft_with()
    plan = build(draft)
    for index, overlay in enumerate(draft.timeline.tracks.text):
        drawn = words_of(plan, index)
        sizes = slam_chunks(len(drawn))
        reveal = min(SLAM_REVEAL_MAX_MS, (overlay.end_ms - overlay.start_ms) // 2)
        expected: list[float] = []
        for number, size in enumerate(sizes):
            onset = (overlay.start_ms + reveal * number // len(sizes)) / 1000
            expected += [onset] * size
        assert [w.on for w in drawn] == [pytest.approx(e, abs=0.0006) for e in expected]
        assert all(w.off == pytest.approx(overlay.end_ms / 1000) for w in drawn)
        assert expected[0] == overlay.start_ms / 1000  # the first chunk is there at once


def test_a_single_chunk_appears_at_the_start() -> None:
    draft = draft_with(hook="Ngon quá trời", cta="Ghé ngay")
    plan = build(draft)
    for index, overlay in enumerate(draft.timeline.tracks.text):
        assert {w.on for w in words_of(plan, index)} == {overlay.start_ms / 1000}


def chunk_words(plan: FfmpegPlan, index: int) -> list[list[Word]]:
    drawn = words_of(plan, index)
    result: list[list[Word]] = []
    at = 0
    for size in slam_chunks(len(drawn)):
        result.append(drawn[at : at + size])
        at += size
    return result


def sample_times(on: float, off: float) -> list[float]:
    return [on, on + 0.02, on + 0.05, on + 0.09, on + 0.13, on + 0.3, (on + off) / 2, off]


@pytest.mark.parametrize("quality", [RenderQuality.REVIEW, RenderQuality.PREVIEW])
def test_every_word_stays_in_its_block_plus_12_px_and_the_safe_zone(
    quality: RenderQuality,
) -> None:
    """Hard limit at the 8 sample times of every chunk: the word's box (font size at that moment)
    is inside the laid-out block + 12 px and inside the safe zone."""
    draft = draft_with()
    plan = build(draft, quality)
    scale = 1.0 if quality is RenderQuality.REVIEW else 0.5
    slack = 12 * scale + 1.01
    margin = max(SAFE_ZONE.left, SAFE_ZONE.right)
    for index in range(2):
        layout = plan.layouts[index]
        for word in words_of(plan, index):
            text = word_boxes(layout, MEASURE)[word.number].text
            for t in sample_times(word.on, word.off):
                size, x, y = word.at(t)
                width = MEASURE.width(text, round(size))
                height = size * 1.2
                assert x >= layout.left * scale - slack, (word.file, t, x)
                assert x + width <= (layout.left + layout.width) * scale + slack, (word.file, t)
                assert y >= layout.top * scale - slack, (word.file, t, y)
                assert y + height <= (layout.top + layout.height) * scale + slack, (word.file, t)
                assert (
                    x >= margin * scale - 1.01 and x + width <= (REF_WIDTH - margin) * scale + 1.01
                )
                assert y >= SAFE_ZONE.top * scale - 1.01
                assert y + height <= (REF_HEIGHT - SAFE_ZONE.bottom) * scale + 1.01


@pytest.mark.parametrize("quality", [RenderQuality.REVIEW, RenderQuality.PREVIEW])
def test_after_130_ms_every_word_sits_exactly_at_its_laid_out_place(
    quality: RenderQuality,
) -> None:
    draft = draft_with()
    plan = build(draft, quality)
    scale = 1.0 if quality is RenderQuality.REVIEW else 0.5
    for index in range(2):
        layout = plan.layouts[index]
        boxes = word_boxes(layout, MEASURE)
        for word in words_of(plan, index):
            for t in (word.on + SLAM_MS / 1000, word.on + 0.4, word.off):
                size, x, y = word.at(t)
                assert size == max(8, round(layout.font_size * scale))
                assert x == pytest.approx(round(boxes[word.number].x * scale), abs=1e-9)
                assert y == pytest.approx(round(boxes[word.number].y * scale), abs=1e-9)


def test_a_chunk_starts_bigger_overshoots_nothing_and_never_gets_smaller_than_97_percent() -> None:
    plan = build(draft_with())
    layout = plan.layouts[1]
    rest = layout.font_size
    seen_big = False
    for group in chunk_words(plan, 1):
        sizes = [
            [group[0].at(group[0].on + k * 0.005)[0] for k in range(27)],
        ][0]
        assert sizes[0] >= rest  # starts at the peak
        assert min(sizes) >= math.floor(rest * 0.97)
        assert max(sizes) <= round(rest * SLAM_FROM)
        assert sizes[-1] == rest
        seen_big |= sizes[0] > rest * 1.05
    assert seen_big  # at least one chunk has room for a clearly visible punch


def test_the_words_of_a_chunk_move_together_about_their_common_centre() -> None:
    plan = build(draft_with())
    boxes = word_boxes(plan.layouts[0], MEASURE)
    for group in chunk_words(plan, 0):
        if len(group) < 2:
            continue
        t = group[0].on
        size0, x0, y0 = group[0].at(t)
        ratio = size0 / plan.layouts[0].font_size
        for word in group[1:]:
            size, x, y = word.at(t)
            assert size == size0
            # distances between words are scaled by the same factor as the font
            rest_dx = round(boxes[word.number].x) - round(boxes[group[0].number].x)
            rest_dy = round(boxes[word.number].y) - round(boxes[group[0].number].y)
            assert x - x0 == pytest.approx(rest_dx * ratio, abs=2.0)
            assert y - y0 == pytest.approx(rest_dy * ratio, abs=2.0)


def test_the_preview_font_at_the_onset_is_half_the_review_one() -> None:
    review = build(draft_with(), RenderQuality.REVIEW)
    preview = build(draft_with(), RenderQuality.PREVIEW)
    for index in range(2):
        for big, small in zip(words_of(review, index), words_of(preview, index), strict=True):
            assert big.on == small.on
            assert abs(small.at(small.on)[0] - big.at(big.on)[0] / 2) <= 1


def test_expressions_keep_the_text_out_and_use_no_text_size_variables() -> None:
    plan = build(draft_with())
    for word in words_of(plan, 0):
        for expression in (word.fontsize, word.x, word.y):
            assert "text_w" not in expression and "text_h" not in expression


# ---------------------------------------------------------------- schema


def test_slam_is_declared_by_story_top3_kitchen_and_fast_montage_only() -> None:
    assert {k for k, fmt in FORMATS.items() if "slam" in fmt.text_animations} == {
        "story",
        "top3",
        "kitchen",
        "fast_montage",
    }


@pytest.mark.parametrize("video_format", ["story", "kitchen", "fast_montage"])
def test_slam_is_accepted_where_the_format_declares_it(video_format: str) -> None:
    draft = draft_with(video_format=video_format)
    assert {o.animation for o in draft.timeline.tracks.text} == {"slam"}


@pytest.mark.parametrize("video_format", ["slow_closeup", "space", "guest_pov"])
def test_slam_is_refused_where_the_format_does_not_declare_it(video_format: str) -> None:
    def edit(raw: dict[str, Any]) -> None:
        raw["timeline"]["tracks"]["text"][0]["animation"] = "slam"

    with pytest.raises(ValidationError) as excinfo:
        make_effect_draft(
            BOUNDS, edit, video_format=video_format, pillar=FORMATS[video_format].pillars[0]
        )
    assert "animation 'slam'" in " | ".join(str(e["msg"]) for e in excinfo.value.errors())
