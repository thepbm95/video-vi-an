"""T11-polish: the fixes of the K2 gate for the text looks (torn paper 15, red stamp 22, hollow
letters 19) and the body font (the pack's secondary font for the lines under the hook)."""

import io

import numpy as np
import pytest
from PIL import Image
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft

from vian_studio.planning.formats import AI_LOOK_IDS, LOOK_IDS
from vian_studio.rendering.font_packs import FONT_PACKS
from vian_studio.rendering.look_layout import LookText, look_text
from vian_studio.rendering.text_looks import (
    DARK,
    STAMP_MAX_WORDS,
    STAMP_RED,
    LookRequest,
    _ctx_of,
    cap_height,
    ink_span,
    look_png,
    paper_layout,
    render_look,
    stamp_layout,
    stamp_sheet,
    torn_paper_sheet,
)

HEAD = FONT_PACKS["vi_an"].headline
LINES = ("Chả cá lăng", "vừa ra lò")


def decode(png: bytes) -> Image.Image:
    return Image.open(io.BytesIO(png)).convert("RGBA")


def request(look: str, **kw: object) -> LookRequest:
    params: dict[str, object] = {"look": look, "lines": LINES}
    params.update(kw)
    return LookRequest(**params)  # type: ignore[arg-type]


def ink_box(arr: np.ndarray, mask: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(mask)
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


# ---------------------------------------------------------------- 15: torn paper
@pytest.mark.parametrize("lines", [("Chả cá lăng",), LINES])
def test_the_torn_paper_body_is_at_least_half_a_cap_height_taller_than_its_text(
    lines: tuple[str, ...],
) -> None:
    size = 100
    lay = paper_layout(lines, HEAD, size, 600)
    cap = cap_height(HEAD, size)
    assert lay.cap_h == pytest.approx(cap)
    assert lay.ink_top - lay.body_top >= 0.5 * cap - 0.01
    assert lay.body_bottom - lay.ink_bottom >= 0.5 * cap - 0.01
    # the text sits in the middle of the paper body (the part without teeth)
    assert abs((lay.ink_top - lay.body_top) - (lay.body_bottom - lay.ink_bottom)) <= 1.0


def test_the_torn_paper_text_is_drawn_inside_the_smooth_body() -> None:
    size = 100
    sheet, lay = torn_paper_sheet(("Chả cá lăng",), HEAD, (223, 197, 171), size)
    arr = np.asarray(sheet)
    dark = (arr[..., 3] > 200) & (
        np.abs(arr[..., :3].astype(int) - np.array(DARK)).sum(axis=2) < 40
    )
    left, top, right, bottom = ink_box(arr, dark)
    cap = cap_height(HEAD, size)
    assert top >= lay.body_top + 0.5 * cap - 2
    assert bottom <= lay.body_bottom - 0.5 * cap + 2
    # between the smooth edges the paper is solid under the whole text: no tooth cuts into it
    body = arr[int(lay.body_top) : int(lay.body_bottom), left : right + 1, 3]
    assert body.min() >= 250


def test_the_torn_paper_picture_is_taller_for_the_same_text() -> None:
    one_line = look_png(request("15", lines=("Chả cá lăng",), max_size=100))
    assert one_line.height >= 100 * 1.9  # was 1.37 x the size before T11-polish (+ the tilt)


# ---------------------------------------------------------------- 22: red stamp
def test_the_stamp_is_a_flat_rectangle_around_its_text() -> None:
    size = 100
    lay = stamp_layout(("Chả cá lăng",), HEAD, size)
    cap = cap_height(HEAD, size)
    assert lay.width / lay.height >= 2.4  # a flat label, not the old near-square 3:4 box
    pad_top = lay.ink_top - lay.inner_top
    pad_bottom = lay.inner_bottom - lay.ink_bottom
    assert 0.38 * cap <= pad_top <= 0.5 * cap
    assert 0.38 * cap <= pad_bottom <= 0.5 * cap
    assert lay.ink_left - lay.inner_left >= 0.38 * cap
    assert lay.inner_right - lay.ink_right >= 0.38 * cap


def test_the_stamp_is_a_brighter_vermilion_with_a_thicker_frame() -> None:
    old_red = (204, 38, 36)
    luma = lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]  # noqa: E731
    assert luma(STAMP_RED) >= luma(old_red) + 15
    assert STAMP_RED[0] > STAMP_RED[1] + 120  # still a red
    size = 132
    lay = stamp_layout(("Chả cá lăng",), HEAD, size)
    assert lay.frame_w >= 17 > 14  # the frame was 14 px at this size


def test_the_stamp_has_a_faint_cream_inside() -> None:
    sheet, lay = stamp_sheet(("Chả cá lăng",), HEAD, 100)
    arr = np.asarray(sheet)
    # a spot between the inner frame and the text, in the left padding
    x = int(lay.inner_left + (lay.ink_left - lay.inner_left) / 2)
    y = int(lay.height / 2)
    r, g, b, a = (int(v) for v in arr[y, x])
    assert 25 <= a <= 110, a
    assert r > 220 and g > 200 and b > 170  # cream, not red


def test_a_stamp_for_more_than_three_words_falls_back_to_plain_text() -> None:
    assert STAMP_MAX_WORDS == 3
    draft = make_draft(make_bounds(12))
    hook = draft.timeline.tracks.text[0]
    short = hook.model_copy(update={"look": "22", "text": "Chả cá lăng"})
    assert isinstance(look_text(short, "vi_an"), LookText)
    long_ = hook.model_copy(update={"look": "22", "text": "Chả cá lăng vừa ra lò"})
    reason = look_text(long_, "vi_an")
    assert isinstance(reason, str) and "3 words" in reason
    other = hook.model_copy(update={"look": "1", "text": "Chả cá lăng vừa ra lò"})
    assert isinstance(look_text(other, "vi_an"), LookText)  # only the stamp is capped


def test_the_stamp_picture_is_small_on_the_screen() -> None:
    out = look_png(request("22", lines=("Chả cá lăng",), max_size=132))
    assert out.height <= 360  # the old stamp was about 730 px tall: a third of the screen


# ---------------------------------------------------------------- 19: hollow letters
def test_hollow_letters_have_no_offset_accent_copy() -> None:
    beige = look_png(request("19", accent="beige")).png
    orange = look_png(request("19", accent="earth_orange")).png
    assert beige == orange  # the accent-coloured copy behind the letters is gone


def test_hollow_letters_sit_on_a_translucent_dark_backing_with_a_soft_shadow() -> None:
    arr = np.asarray(render_look(request("19", lines=("HIH",), max_size=140)))
    alpha = arr[..., 3].astype(int)
    rgb = arr[..., :3].astype(int)
    backing = (alpha >= 76) & (alpha <= 102) & (np.abs(rgb - np.array(DARK)).sum(axis=2) < 40)
    assert backing.sum() > 800  # the letters' inside: 30-40 % of a dark brown
    ring = (alpha >= 250) & (rgb.min(axis=2) >= 235)
    assert ring.sum() > 300  # the white outline is still there
    shadow = (alpha > 8) & (alpha < 76) & (np.abs(rgb - np.array(DARK)).sum(axis=2) < 40)
    assert shadow.sum() > 300  # a soft shadow outside the letters


# ---------------------------------------------------------------- 7 or 13, the AI's list
def test_the_ai_look_list_drops_the_looks_that_spoil_the_dish() -> None:
    dropped = {"5", "8", "13", "14", "17", "19", "21", "24", "26"}
    assert set(AI_LOOK_IDS) == set(LOOK_IDS) - dropped
    assert len(AI_LOOK_IDS) == 23
    assert "7" in AI_LOOK_IDS and "13" not in AI_LOOK_IDS  # one of the two near twins
    assert tuple(i for i in LOOK_IDS if i in AI_LOOK_IDS) == AI_LOOK_IDS  # same order


# ---------------------------------------------------------------- the body font
def test_a_look_key_without_a_role_is_the_old_key() -> None:
    # pinned before T11-polish: a headline request keeps its bytes (and its cache file name)
    assert request("1", lines=("Mâm cơm", "nhà làm")).key == (
        "78cfaa723a00b7bbf0061dafb2ca44e05b6fd4a985e208cae2b33b251044dc18"
    )
    assert request("22", lines=("Mâm cơm",), pack="p3").key == (
        "e5637c409867634c22f350d49b705c2ec0c1507c33b9aade0ef772fd194bf004"
    )
    assert request("1", role="body").key != request("1").key


@pytest.mark.parametrize("pack", ["vi_an", "p1", "p4", "p6", "p8", "p9"])
def test_a_body_request_is_drawn_in_the_secondary_font(pack: str) -> None:
    body = request("1", pack=pack, role="body")
    assert _ctx_of(body).head == FONT_PACKS[pack].secondary
    assert _ctx_of(request("1", pack=pack)).head == FONT_PACKS[pack].headline
    assert look_png(body).png != look_png(request("1", pack=pack)).png


def test_an_unknown_role_is_refused() -> None:
    with pytest.raises(ValueError):
        render_look(request("1", role="shout"))


@pytest.mark.parametrize("pack", ["p6", "p8"])
def test_body_text_of_the_caps_packs_is_not_all_capitals(pack: str) -> None:
    # Phudu and Sigmar One draw lower case as capitals; the secondary font has real lower case
    def height(role: str, text: str) -> int:
        img = render_look(request("1", pack=pack, role=role, lines=(text,), max_size=100))
        box = img.getchannel("A").getbbox()
        assert box is not None
        return box[3] - box[1]

    assert height("body", "mmmm") < height("body", "MMMM")


def test_the_playwrite_line_gap_is_only_for_its_headline() -> None:
    two = ("Chả cá lăng", "vừa ra lò")
    head = render_look(request("1", pack="p4", lines=two, max_size=100))
    body = render_look(request("1", pack="p4", lines=two, role="body", max_size=100))
    assert body.height < head.height  # Lora needs no 1.5 gap


def test_the_overlay_style_decides_the_font() -> None:
    draft = make_draft(make_bounds(12))
    hook, cta = draft.timeline.tracks.text[:2]
    as_hook = look_text(hook.model_copy(update={"look": "1", "style": "hook_primary"}), "p6")
    as_body = look_text(cta.model_copy(update={"look": "1", "style": "body"}), "p6")
    as_cta = look_text(cta.model_copy(update={"look": "1", "style": "cta"}), "p6")
    assert isinstance(as_hook, LookText) and as_hook.request.role == "headline"
    assert isinstance(as_body, LookText) and as_body.request.role == "body"
    assert isinstance(as_cta, LookText) and as_cta.request.role == "body"


def test_ink_span_covers_the_marks_and_tails() -> None:
    top_plain, _ = ink_span("a", HEAD, 100)
    top_marked, _ = ink_span("ẩ", HEAD, 100)
    _, bottom_plain = ink_span("a", HEAD, 100)
    _, bottom_tail = ink_span("g", HEAD, 100)
    assert top_marked < top_plain and bottom_tail > bottom_plain
