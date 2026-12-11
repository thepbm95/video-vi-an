"""Minimum readable text size: for `body` and `cta`, before the font goes below 48 px the layouter
tries one more line at 48 px and keeps it when it fits the safe zone. A text that fits at 48 px or
more today lays out exactly as before; a text that still has to go below 48 px keeps today's
layout and the render says so (`text_small`). The validator, QC and the renderer share the
layouter, so they agree."""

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
from vian_studio.rendering.subtitles import (
    BOX_PADDING,
    REF_HEIGHT,
    SAFE_ZONE,
    STYLES,
    ApproxMeasure,
    TextLayouter,
)

MEASURE = ApproxMeasure()
LAYOUTER = TextLayouter(MEASURE)
BOUNDS = make_bounds(20)
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
WORDS = "ngon tuyệt vời quá chừng hôm nay ghé quán ăn thử món mới nhé cả nhà ơi".split()


def text_of(length: int) -> str:
    """Words (a fixed cycle) up to about `length` characters."""
    result: list[str] = []
    while len(" ".join(result)) < length:
        result.append(WORDS[len(result) % len(WORDS)])
    return " ".join(result)


def line_counts(text: str, size: int) -> int:
    lines, problems = LAYOUTER._wrap(text, size)
    return len(lines) if not problems else 99


def squeezed_text() -> str:
    """A text that needs 4 lines at 48 px and 3 at 44 px: today the body font goes to 44."""
    for length in range(60, 130):
        text = text_of(length)
        if line_counts(text, 52) > 3 and line_counts(text, 48) == 4 and line_counts(text, 44) == 3:
            return text
    raise AssertionError("no such text found")


def assert_in_zone(layout: Any) -> None:
    assert layout.fits, layout.problems
    assert layout.top >= SAFE_ZONE.top
    assert layout.top + layout.height <= REF_HEIGHT - SAFE_ZONE.bottom
    assert layout.left >= max(SAFE_ZONE.left, SAFE_ZONE.right)


# ---------------------------------------------------------------- the layouter


def test_a_body_text_that_would_shrink_to_44_sits_at_48_on_four_lines_instead() -> None:
    text = squeezed_text()
    layout = LAYOUTER.layout(text, "body")
    assert layout.font_size == 48 and len(layout.lines) == 4
    assert layout.fits
    assert_in_zone(layout)
    assert layout.height == 4 * round(48 * 1.2) + 2 * BOX_PADDING
    assert " ".join(layout.lines) == text


@pytest.mark.parametrize("position", ["top", "middle", "bottom"])
def test_the_four_line_layout_fits_the_safe_zone_wherever_the_body_sits(position: str) -> None:
    layout = LAYOUTER.layout(squeezed_text(), "body", position)
    assert layout.font_size == 48 and len(layout.lines) == 4
    assert_in_zone(layout)


def test_a_text_that_fits_at_56_is_unchanged() -> None:
    layout = LAYOUTER.layout("Ghé quán ăn thử ngay hôm nay nhé cả nhà", "body")
    assert layout.font_size == 56 and layout.fits and len(layout.lines) <= 3


@pytest.mark.parametrize(("style", "start"), [("body", 56), ("cta", 60)])
def test_every_text_that_fits_at_48_or_more_lays_out_as_it_always_did(
    style: str, start: int
) -> None:
    """Re-derives the OLD rule (shrink in 4 px steps to the style's minimum, at most its lines)
    and compares on many lengths: whenever the old rule ended at 48 px or more with no problem,
    the layout is the same."""
    spec = STYLES[style]
    for length in range(5, 130, 3):
        text = text_of(length)
        size = start
        while True:
            lines, problems = LAYOUTER._wrap(text, size)
            if len(lines) > spec.max_lines:
                problems = [*problems, "too many lines"]
            if not problems or size - 4 < spec.min_font_size:
                break
            size -= 4
        if problems or size < 48:
            continue
        layout = LAYOUTER.layout(text, style)
        assert (layout.font_size, layout.lines, layout.fits) == (size, tuple(lines), True), length


def test_a_cta_that_needed_a_fourth_line_at_48_now_fits() -> None:
    for length in range(70, 130):
        text = text_of(length)
        if line_counts(text, 48) == 4:
            layout = LAYOUTER.layout(text, "cta")
            assert layout.fits and layout.font_size == 48 and len(layout.lines) == 4
            assert_in_zone(layout)
            return
    raise AssertionError("no such text found")


def test_the_other_styles_keep_their_rules() -> None:
    long_hook = "Mâm cơm này khiến bạn muốn tan làm sớm hơn nữa vì thơm quá trời ơi"
    hook = LAYOUTER.layout(long_hook, "hook_primary")
    assert len(hook.lines) <= STYLES["hook_primary"].max_lines
    assert hook.font_size >= STYLES["hook_primary"].min_font_size
    label = LAYOUTER.layout("Cận cảnh mâm cơm đầy đặn", "panel_label")
    assert len(label.lines) <= 1 or not label.fits  # never a second line
    assert not LAYOUTER.layout(text_of(200), "hook_primary").fits


def test_a_text_too_long_even_for_four_lines_at_48_behaves_as_before() -> None:
    text = text_of(135)
    assert line_counts(text, 48) > 4
    layout = LAYOUTER.layout(text, "body")
    assert not layout.fits and layout.font_size == STYLES["body"].min_font_size  # 44, as before
    assert any("lines" in problem for problem in layout.problems)


def test_a_word_that_is_only_narrow_enough_below_48_keeps_the_old_layout() -> None:
    word = "x" * 31  # 0.56 * 31 * 48 = 833 px > 804, but 763 px at 44
    layout = LAYOUTER.layout(word, "body")
    assert layout.fits and layout.font_size == 44 and layout.lines == (word,)


# ---------------------------------------------------------------- the renderer's warning


def build(draft: TimelineDraft) -> FfmpegPlan:
    builder = FilterGraphBuilder(Settings(_env_file=None, render_fps=30), LAYOUTER)
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    return builder.build(draft, assets, ffmpeg="ffmpeg", output=Path("out.mp4"))


def draft_with(text: str, style: str = "body") -> TimelineDraft:
    def edit(raw: dict[str, Any]) -> None:
        raw["timeline"]["tracks"]["text"][1].update(text=text, style=style)

    return make_effect_draft(BOUNDS, edit, video_format="story")


def test_the_renderer_draws_the_squeezed_text_on_four_lines_without_a_warning() -> None:
    text = squeezed_text()
    plan = build(draft_with(text))
    assert plan.layouts[1] == LAYOUTER.layout(text, "body", None)
    assert plan.layouts[1].font_size == 48
    assert not [w for w in plan.warnings if w.startswith("text_small")]


def test_a_text_that_has_to_go_below_48_px_is_warned_about() -> None:
    plan = build(draft_with("x" * 31))
    assert plan.layouts[1].font_size == 44
    assert [w for w in plan.warnings if w.startswith("text_small")] == [
        "text_small: overlay 1 is drawn at 44 px"
    ]


def test_a_text_at_48_or_more_has_no_warning() -> None:
    plan = build(draft_with("Ghé quán ăn thử ngay hôm nay nhé cả nhà"))
    assert not [w for w in plan.warnings if w.startswith("text_small")]


def test_the_validator_and_the_renderer_use_the_same_layout() -> None:
    """The validator and technical QC call `layouter.layout(text, style, position)`, the very
    call the renderer makes: the layout of the draft's overlay is the plan's."""
    draft = draft_with(squeezed_text())
    overlay = draft.timeline.tracks.text[1]
    plan = build(draft)
    assert plan.layouts[1] == LAYOUTER.layout(overlay.text, overlay.style, overlay.position)
