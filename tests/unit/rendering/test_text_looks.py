"""Static text looks (T11b): twelve looks drawn into transparent PNGs, deterministic, in the
Vị An colours, with Vietnamese marks intact."""

import io
from dataclasses import replace

import numpy as np
import pytest
from PIL import Image

from vian_studio.planning.formats import ACCENT_IDS, FONT_PACK_IDS, LOOK_IDS
from vian_studio.rendering import text_looks
from vian_studio.rendering.font_packs import FONT_PACKS
from vian_studio.rendering.text_looks import (
    ACCENT_RGB,
    DARK,
    LOOKS_VERSION,
    MAX_W,
    STATIC_LOOKS,
    Ink,
    LookRequest,
    fit_size,
    line_gap,
    look_png,
    place_lines,
    render_look,
    render_run,
)

# Looks that need an ffmpeg expression to draw (geq) or a picture sequence: not in this task.
LATER = {"11", "12", "14", "18", "20", "23", "25", "26", "31"}  # all drawn since T11e / T11g
LINES = ("Mâm cơm", "nhà làm")
VIET = ("Ẩ Ễ Ộ Ừ Ữ Ỡ Ặ", "ẩ ễ ộ ừ ữ ỡ ặ")


def request(look: str, **kw: object) -> LookRequest:
    params: dict[str, object] = {"look": look, "lines": LINES}
    params.update(kw)
    return LookRequest(**params)  # type: ignore[arg-type]


def decode(png: bytes) -> Image.Image:
    return Image.open(io.BytesIO(png)).convert("RGBA")


def alpha_bbox(img: Image.Image) -> tuple[int, int, int, int]:
    box = img.getchannel("A").getbbox()
    assert box is not None, "the picture is empty"
    return box


def test_twelve_static_looks() -> None:
    assert len(STATIC_LOOKS) == 12
    assert len(set(STATIC_LOOKS)) == 12
    assert set(STATIC_LOOKS) <= set(LOOK_IDS)
    assert not set(STATIC_LOOKS) & LATER
    assert not {"16b", "16c"} & set(STATIC_LOOKS)  # the labels belong to T11e


@pytest.mark.parametrize("look", STATIC_LOOKS)
def test_same_request_same_bytes(look: str) -> None:
    first = render_look(request(look))
    second = render_look(request(look))
    assert first.tobytes() == second.tobytes()
    assert look_png(request(look)) is look_png(request(look))  # served from the cache


@pytest.mark.parametrize("look", STATIC_LOOKS)
def test_png_box_nothing_cut_off(look: str) -> None:
    out = look_png(request(look))
    img = decode(out.png)
    assert img.size == (out.width, out.height)
    # fits the 1080 px frame, and the ink (shadow, glow) never touches the picture edge
    assert 100 < out.width <= 1000
    assert 60 < out.height <= 760  # the red stamp is square (about 730 px for two short lines)
    left, top, right, bottom = alpha_bbox(img)
    if look == "22":  # the stamp has no shadow or glow: the picture is exactly its tilted frame
        return
    assert left > 0 and top > 0 and right < out.width and bottom < out.height, (
        f"look {look} touches the edge: {(left, top, right, bottom)} of {img.size}"
    )


def test_twelve_looks_are_twelve_different_pictures() -> None:
    digests = {look: look_png(request(look)).png for look in STATIC_LOOKS}
    assert len(set(digests.values())) == 12


def test_cache_key_has_the_version(monkeypatch: pytest.MonkeyPatch) -> None:
    key = request("1").key
    assert len(key) == 64 and int(key, 16) >= 0
    assert request("1").key == key
    assert request("2").key != key
    assert request("1", lines=("Mâm cơm",)).key != key
    monkeypatch.setattr(text_looks, "LOOKS_VERSION", LOOKS_VERSION + 1)
    assert request("1").key != key  # a changed drawing never reuses an old picture


@pytest.mark.parametrize("look", STATIC_LOOKS)
def test_vietnamese_text_has_its_own_picture(look: str) -> None:
    marked = look_png(request(look, lines=VIET))
    plain = look_png(request(look, lines=("A E O U U O A", "a e o u u o a")))
    assert marked.png != plain.png
    assert marked.png == look_png(request(look, lines=VIET)).png  # and is stable


@pytest.mark.parametrize("look", ["1", "2", "4", "5", "6", "19", "21", "24"])
def test_stacked_marks_are_drawn_not_boxes(look: str) -> None:
    # A capital with a stacked mark (Ẩ) reaches higher than the bare capital (A) at the same
    # size; a missing glyph would be an empty box as tall as the bare one.
    marked = alpha_bbox(render_look(request(look, lines=("Ẩ",), max_size=100)))
    plain = alpha_bbox(render_look(request(look, lines=("A",), max_size=100)))
    assert (marked[3] - marked[1]) > (plain[3] - plain[1])


def test_accent_changes_only_looks_that_use_it() -> None:
    for look in ("2", "7", "15"):  # 19 lost its accent copy in T11-polish
        beige = look_png(request(look, accent="beige")).png
        orange = look_png(request(look, accent="earth_orange")).png
        assert beige != orange, f"look {look} ignores the accent"
    for look in ("1", "4", "5", "6", "19", "21", "22", "24"):
        assert (
            look_png(request(look, accent="beige")).png
            == look_png(request(look, accent="earth_orange")).png
        )


def test_key_words_pick_the_words() -> None:
    last_line = look_png(request("2"))
    one_word = look_png(request("2", key_words=("cơm",)))
    same_again = look_png(request("2", key_words=("cơm",)))
    assert one_word.png != last_line.png
    assert one_word.png == same_again.png
    # case and punctuation do not matter
    assert look_png(request("2", key_words=("CƠM",))).png == one_word.png


def test_outline_is_vi_an_deep_brown() -> None:
    arr = np.asarray(render_look(request("1")))
    solid = arr[arr[..., 3] == 255][:, :3].astype(int)
    assert DARK == (0x3A, 0x24, 0x20)
    exact = (np.abs(solid - np.array(DARK)).sum(axis=1) == 0).sum()
    assert exact > 2000, "the outline is not #3a2420"  # the spike's #6e453b would give none
    assert not (np.abs(solid - np.array((110, 69, 59))).sum(axis=1) == 0).any()
    dark_ratio = (solid.sum(axis=1) < 3 * 20).mean()
    assert dark_ratio < 0.001  # no black outline (a few resampling overshoot pixels aside)


def test_soft_shadow_is_translucent_brown() -> None:
    arr = np.asarray(render_look(request("1")))
    part = arr[(arr[..., 3] > 20) & (arr[..., 3] < 120)][:, :3].astype(int)
    assert len(part) > 100
    assert abs(part.mean(axis=0) - np.array(DARK)).max() < 40


@pytest.mark.parametrize("pack", FONT_PACK_IDS)
def test_every_font_pack_draws_look_1(pack: str) -> None:
    img = render_look(request("1", pack=pack, lines=("Nóng hổi", "vừa thổi vừa ăn")))
    left, _, right, _ = alpha_bbox(img)
    assert right - left > 200


def test_line_gap_for_the_handwriting_pack() -> None:
    assert line_gap("p4") == 1.5
    assert line_gap("vi_an") == line_gap("p1") == 1.12
    tight = render_look(request("1", pack="p1"))
    # the same two lines on the handwriting font are placed further apart than the default gap
    spaced = render_look(request("1", pack="p4"))
    assert spaced.height > tight.height


def test_house_pack_uses_baloo_headline() -> None:
    assert FONT_PACKS["vi_an"].headline.file == "Baloo2[wght].ttf"
    wide = look_png(request("1", pack="vi_an")).png
    assert wide != look_png(request("1", pack="p1")).png


def test_max_size_caps_the_font() -> None:
    big = render_look(request("1"))
    small = render_look(request("1", max_size=60))
    assert small.height < big.height and small.width < big.width


@pytest.mark.parametrize(
    "bad",
    [
        {"look": "99"},
        {"pack": "p0"},
        {"accent": "red"},
        {"lines": ()},
        {"lines": ("ok", " ")},
        {"lines": ("a\nb",)},
        {"max_size": 20},
    ],
)
def test_bad_request_is_refused(bad: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        render_look(replace(request("1"), **bad))  # type: ignore[arg-type]


def test_accent_table_matches_the_schema() -> None:
    assert set(ACCENT_RGB) == set(ACCENT_IDS)
    assert ACCENT_RGB["beige"] == (0xDF, 0xC5, 0xAB)


def test_fit_size_shrinks_to_the_safe_zone() -> None:
    spec = FONT_PACKS["vi_an"].headline
    ink = Ink(spec, stroke=8)
    short = fit_size(["Ngon"], ink, MAX_W, 150)
    long_line = fit_size(["Nóng hổi vừa thổi vừa ăn nhé"], ink, MAX_W, 150)
    assert short == 150
    assert 48 <= long_line < 150
    assert long_line % 2 == 0
    # at the fitted size the line fits (or the floor of 48 px is reached)
    run = render_run("Nóng hổi vừa thổi vừa ăn nhé", ink, long_line)
    assert run.img.width <= MAX_W + 2 or long_line == 48


def test_place_lines_centres_and_splits() -> None:
    ink = Ink(FONT_PACKS["vi_an"].headline)
    lines = ["Top 3 món", "phải thử"]
    by_line = place_lines(lines, lambda li, wi: ink, 100, 0, cx=0)
    assert [p.text for p in by_line] == lines
    for placed in by_line:
        centre = placed.x0 + placed.img.width / 2
        assert abs(centre) < 3  # centred on cx (the run is symmetric around its text)
    assert by_line[1].y0 > by_line[0].y0
    by_word = place_lines(lines, lambda li, wi: ink, 100, 0, cx=0, split="word")
    assert [p.text for p in by_word] == ["Top", "3", "món", "phải", "thử"]
    by_char = place_lines(["Ẩn"], lambda li, wi: ink, 100, 0, cx=0, split="char")
    assert [p.text for p in by_char] == ["Ẩ", "n"]
    assert by_char[1].x0 > by_char[0].x0
