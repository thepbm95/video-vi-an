"""T11-fix: balanced line breaks. Text that wraps to several lines is split into lines of even
length (no lone last word); one line that fits stays as it was. The text look pictures always
balance; plain drawtext balances only with `render_text_looks` (the SHA-pinned graphs, made with
the greedy wrap, are those of the flag off)."""

import pytest

from vian_studio.planning.schemas import Placement, TextOverlay
from vian_studio.rendering.look_layout import LookText, _measure, look_text
from vian_studio.rendering.subtitles import (
    ApproxMeasure,
    TextLayouter,
)

HOOK = "Nóng hổi vừa thổi vừa ăn"
PHRASES = (
    HOOK,
    "Bao nhiêu tiền mâm này là hợp lý?",
    "Nóng hổi vừa thổi vừa ăn ngon tuyệt",
    "Cơm tấm sườn bì chả thơm lừng cả xóm",
    "Một bát phở nóng giữa trời mưa",
    "Ngon quá trời quá đất luôn nha cả nhà",
)
VI_AN = _measure("vi_an")


def greedy(measure: object = VI_AN) -> TextLayouter:
    return TextLayouter(measure)  # type: ignore[arg-type]


def balanced(measure: object = VI_AN) -> TextLayouter:
    return TextLayouter(measure, balance=True)  # type: ignore[arg-type]


def test_the_old_wrap_leaves_a_lone_word_which_is_what_this_fixes() -> None:
    assert greedy().layout(HOOK, "hook_primary").lines == ("Nóng hổi vừa thổi vừa", "ăn")


def test_balanced_hook_has_no_lone_last_word() -> None:
    layout = balanced().layout(HOOK, "hook_primary")
    assert len(layout.lines) == 2
    assert "ăn" not in layout.lines
    assert layout.lines == ("Nóng hổi vừa", "thổi vừa ăn")
    assert layout.fits


@pytest.mark.parametrize("text", PHRASES)
@pytest.mark.parametrize("style", ["hook_primary", "body", "cta"])
def test_balanced_keeps_words_and_line_count_and_is_never_wider(text: str, style: str) -> None:
    old = greedy().layout(text, style)
    new = balanced().layout(text, style)
    assert " ".join(new.lines) == " ".join(old.lines) == text
    assert len(new.lines) == len(old.lines)
    assert new.font_size == old.font_size
    assert new.width <= old.width
    assert new.fits == old.fits
    if len(new.lines) > 1:
        assert len(new.lines[-1].split(" ")) > 1


def test_balanced_lines_are_closer_in_length_than_greedy() -> None:
    old = greedy().layout(HOOK, "hook_primary").lines
    new = balanced().layout(HOOK, "hook_primary").lines
    spread = lambda lines: max(map(len, lines)) - min(map(len, lines))  # noqa: E731
    assert spread(new) < spread(old)


@pytest.mark.parametrize("style", ["hook_primary", "body", "cta"])
def test_text_that_fits_one_line_is_unchanged(style: str) -> None:
    text = "Cơm ngon"
    assert balanced().layout(text, style) == greedy().layout(text, style)


def test_explicit_line_breaks_are_kept() -> None:
    layout = balanced().layout("Cơm tấm\nSườn nướng thơm lừng cả xóm ngon quá trời", "body")
    assert layout.lines[0] == "Cơm tấm"
    assert " ".join(layout.lines[1:]) == "Sườn nướng thơm lừng cả xóm ngon quá trời"


def test_a_word_wider_than_the_zone_falls_back_to_the_old_wrap() -> None:
    text = "Cơm " + "x" * 80 + " ngon"
    new = balanced().layout(text, "hook_primary")
    old = greedy().layout(text, "hook_primary")
    assert new.lines == old.lines
    assert new.problems == old.problems


def test_the_flag_balances_plain_text_with_or_without_a_placement() -> None:
    spot = Placement(x=0.5, y=0.5, scale=1.0, rotation=0.0)
    on = TextLayouter(VI_AN, balance=True)
    assert on.layout(HOOK, "hook_primary", None, spot).lines == ("Nóng hổi vừa", "thổi vừa ăn")
    assert on.layout(HOOK, "hook_primary").lines == ("Nóng hổi vừa", "thổi vừa ăn")
    # not asked (the flag off): the old greedy wrap, placement or not
    off = TextLayouter(VI_AN)
    assert off.layout(HOOK, "hook_primary", None, spot).lines == ("Nóng hổi vừa thổi vừa", "ăn")
    assert off.layout(HOOK, "hook_primary").lines == ("Nóng hổi vừa thổi vừa", "ăn")


def test_the_settings_flag_turns_balance_on_in_the_renderer_layouter() -> None:
    from vian_studio.config import Settings
    from vian_studio.rendering.filtergraph import FilterGraphBuilder

    off = FilterGraphBuilder(Settings(_env_file=None, render_text_looks=False)).layouter_for(  # type: ignore[call-arg]
        None
    )
    on = FilterGraphBuilder(Settings(_env_file=None, render_text_looks=True)).layouter_for(None)  # type: ignore[call-arg]
    assert (off.balance, on.balance) == (False, True)


def test_the_default_layouter_keeps_the_old_wrap() -> None:
    approx = TextLayouter(ApproxMeasure())
    assert approx.balance is False
    assert approx.layout(HOOK, "hook_primary") == approx.layout(HOOK, "hook_primary", None, None)


@pytest.mark.parametrize("look", ["1", "3", "7"])
def test_look_pictures_get_balanced_lines(look: str) -> None:
    overlay = TextOverlay(text=HOOK, start_ms=0, end_ms=1500, style="hook_primary", look=look)
    drawn = look_text(overlay, None)
    assert isinstance(drawn, LookText)
    assert drawn.layout.lines == ("Nóng hổi vừa", "thổi vừa ăn")
    assert drawn.request.lines == drawn.layout.lines
