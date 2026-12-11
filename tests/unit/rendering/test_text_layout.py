from pathlib import Path

import pytest

from vian_studio.config import Settings
from vian_studio.rendering.subtitles import (
    REF_HEIGHT,
    REF_WIDTH,
    SAFE_ZONE,
    STYLES,
    ApproxMeasure,
    PillowMeasure,
    TextLayouter,
    find_font,
)

LAYOUTER = TextLayouter(ApproxMeasure())


def test_a_short_hook_fits_at_the_nominal_size_inside_the_safe_zone() -> None:
    layout = LAYOUTER.layout("Mâm cơm này khiến bạn muốn tan làm sớm", "hook_primary")
    assert layout.fits and not layout.problems
    assert layout.font_size == STYLES["hook_primary"].font_size
    assert 1 <= len(layout.lines) <= STYLES["hook_primary"].max_lines
    assert "".join(layout.lines).replace(" ", "") == "Mâmcơmnàykhiếnbạnmuốntanlàmsớm"
    assert layout.top >= SAFE_ZONE.top
    assert layout.top + layout.height <= REF_HEIGHT - SAFE_ZONE.bottom
    # centred on the frame, never closer to an edge than the wider safe margin
    assert layout.left >= max(SAFE_ZONE.left, SAFE_ZONE.right)
    assert layout.left + layout.width <= REF_WIDTH - max(SAFE_ZONE.left, SAFE_ZONE.right)


def test_a_longer_text_shrinks_before_it_is_called_an_overflow() -> None:
    text = "Nếu được chọn một món trong mâm này bạn sẽ chọn món nào trước tiên"
    layout = LAYOUTER.layout(text, "cta")
    assert layout.fits
    assert STYLES["cta"].min_font_size <= layout.font_size <= STYLES["cta"].font_size


def test_a_word_wider_than_the_safe_zone_is_an_overflow() -> None:
    layout = LAYOUTER.layout("A" + "ê" * 80, "body")
    assert not layout.fits
    assert any("wider" in problem for problem in layout.problems)


def test_too_many_lines_is_an_overflow() -> None:
    layout = LAYOUTER.layout(" ".join(["cơm nóng canh ngọt"] * 40), "hook_primary")
    assert not layout.fits
    assert any("lines" in problem for problem in layout.problems)


def test_blank_text_and_control_characters_are_handled() -> None:
    assert not LAYOUTER.layout("   \n ", "body").fits
    layout = LAYOUTER.layout("Cơm\x00 nóng\x07\r\nCanh ngọt", "body")
    assert layout.fits
    assert layout.lines == ("Cơm nóng", "Canh ngọt")  # explicit line break kept, controls gone


def test_bottom_anchored_styles_grow_upwards_and_stay_above_the_ui_area() -> None:
    one = LAYOUTER.layout("Bạn chọn món nào?", "cta")
    two = LAYOUTER.layout("Bạn chọn món nào?\nHãy kể cho Vị An nghe nhé", "cta")
    assert one.top + one.height == two.top + two.height
    assert two.top < one.top
    assert two.top + two.height <= REF_HEIGHT - SAFE_ZONE.bottom


def test_text_file_content_is_the_wrapped_text_only() -> None:
    layout = LAYOUTER.layout("100% %{metadata:x} 'quote' \\ ; , [a]", "body")
    assert layout.fits
    assert layout.file_text == "\n".join(layout.lines)
    assert "%{metadata:x}" in layout.file_text  # data is data: drawtext expansion is disabled


def test_find_font_prefers_the_configured_file_and_ignores_a_missing_one(tmp_path: Path) -> None:
    font = tmp_path / "f.ttf"
    font.write_bytes(b"x")
    assert find_font(Settings(_env_file=None, render_font_path=font)) == font
    found = find_font(Settings(_env_file=None, render_font_path=tmp_path / "missing.ttf"))
    assert found is None or found.is_file()


def test_pillow_measure_widths_grow_with_text_and_size() -> None:
    font = find_font(Settings(_env_file=None))
    if font is None:
        pytest.skip("no system font with Vietnamese support")
    measure = PillowMeasure(font)
    assert measure.width("Cơm", 50) < measure.width("Cơm nóng", 50) < measure.width("Cơm nóng", 80)
    assert measure.width("tộ", 60) > 0


def test_a_position_moves_the_text_block_and_keeps_the_safe_zone() -> None:
    layouter = TextLayouter(ApproxMeasure())
    top = layouter.layout("Bạn có biết?", "body", "top")
    middle = layouter.layout("Bạn có biết?", "body", "middle")
    bottom = layouter.layout("Bạn có biết?", "body", "bottom")
    default = layouter.layout("Bạn có biết?", "body")
    assert (top.anchor, top.top) == ("top", 300)
    assert middle.anchor == "center" and middle.top + middle.height // 2 == 960
    assert bottom.anchor == "bottom" and bottom.top + bottom.height == 1340
    assert (default.anchor, default.top) == (bottom.anchor, bottom.top)  # body sits at the bottom
    assert all(layout.fits for layout in (top, middle, bottom))


def test_the_hook_can_move_to_the_middle() -> None:
    hook = TextLayouter(ApproxMeasure()).layout("Mâm cơm chiều nay", "hook_primary", "middle")
    assert hook.anchor == "center" and hook.fits
    assert TextLayouter(ApproxMeasure()).layout("Mâm cơm", "hook_primary").anchor == "top"
