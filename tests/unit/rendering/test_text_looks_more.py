"""The other text looks (T11e, text_looks_more): every one is drawn, deterministic, inside the
safe width; the pieces of the looks that move piece by piece sit on the one picture; no invented
text; look 30 needs the number its text starts with."""

import io

import numpy as np
import pytest
from PIL import Image

from vian_studio.planning.formats import LOOK_IDS
from vian_studio.rendering.font_packs import FONT_PACKS
from vian_studio.rendering.text_looks import (
    DRAWN_LOOKS,
    EXPENSIVE_LOOKS,
    LABEL_LOOKS,
    MORE_LOOKS,
    PIECE_LOOKS,
    STATIC_LOOKS,
    LookRequest,
    look_png,
    render_look,
)
from vian_studio.rendering.text_looks_more import (
    MORE_DRAWERS,
    LookPiece,
    look_pieces,
    number_of,
)

LINES = ("Nóng hổi vừa", "thổi vừa ăn")
SAMPLES = {
    "14": ("Nóng hổi", "vừa thổi vừa ăn"),
    "23": ("Phiếu gọi món", "Nóng hổi", "Cảm ơn quý khách"),
    "30": ("3 món", "phải thử"),
    "25": ("tuyệt vời",),
    "16c": ("Món mới",),
}


def request(look: str, **fields: object) -> LookRequest:
    return LookRequest(look, SAMPLES.get(look, LINES), **fields)  # type: ignore[arg-type]


def pixels(image: Image.Image) -> np.ndarray:
    return np.asarray(image.convert("RGBA"))


def test_the_looks_drawn_are_the_twelve_static_ones_and_the_twenty_others() -> None:
    assert len(MORE_LOOKS) == 20  # 17 of T11e and 12, 18, 26 of T11g
    assert set(MORE_DRAWERS) == set(MORE_LOOKS)
    assert set(DRAWN_LOOKS) == set(STATIC_LOOKS) | set(MORE_LOOKS)
    assert set(DRAWN_LOOKS) == set(LOOK_IDS)  # every look of the list is drawn now


def test_the_costly_looks_the_labels_and_the_piece_looks_are_named() -> None:
    assert EXPENSIVE_LOOKS == {"11", "14", "20", "23", "25", "31"}
    assert LABEL_LOOKS == {"16b", "16c"}
    assert PIECE_LOOKS == {"9", "10", "26", "27", "30"}
    assert EXPENSIVE_LOOKS | LABEL_LOOKS | PIECE_LOOKS <= set(MORE_LOOKS)


@pytest.mark.parametrize("look", MORE_LOOKS)
def test_every_look_is_drawn_the_same_every_time(look: str) -> None:
    first = look_png(request(look))
    assert look_png(request(look)) is first  # cached
    assert render_look(request(look)).tobytes() == render_look(request(look)).tobytes()
    image = Image.open(io.BytesIO(first.png))
    assert image.mode == "RGBA" and image.size == (first.width, first.height)
    alpha = pixels(image)[..., 3]
    assert (alpha > 200).sum() > 500  # there is ink
    assert 0 in alpha  # on a transparent canvas


@pytest.mark.parametrize("look", MORE_LOOKS)
def test_no_look_is_wider_than_the_safe_width_by_more_than_its_shadow_and_turn(look: str) -> None:
    assert look_png(request(look)).width <= 1100


def test_diacritics_change_the_picture() -> None:
    for look in ("9", "11", "17", "20"):
        plain = look_png(LookRequest(look, ("Nong hoi vua", "thoi vua an")))
        marked = look_png(LookRequest(look, LINES))
        assert plain.png != marked.png


def test_each_look_in_the_font_pack_drawn_in_every_pack() -> None:
    for pack in FONT_PACKS:
        for look in ("8", "14", "16b", "23", "25"):
            assert look_png(request(look, pack=pack)).width > 100


@pytest.mark.parametrize(
    ("look", "like"), [("13", "7"), ("28", "1"), ("29", "1"), ("10", "4"), ("31", "4")]
)
def test_a_look_that_rests_like_another_is_drawn_from_it(look: str, like: str) -> None:
    mine = render_look(request(look))
    other = render_look(request(like))
    if look in ("13", "28", "29"):  # the very same drawing
        assert mine.tobytes() == other.tobytes()
    else:  # the orange gradient of the spike, not look 4's pale one
        assert mine.tobytes() != other.tobytes()


def test_the_chalkboard_is_as_wide_as_its_text_not_a_fixed_card() -> None:
    narrow = look_png(LookRequest("14", ("Ăn", "ngon")))
    wide = look_png(LookRequest("14", ("Nóng hổi vừa thổi", "vừa thổi vừa ăn")))
    assert narrow.width < wide.width <= 1000


def test_the_order_slip_prints_the_overlay_text_only() -> None:
    two = render_look(LookRequest("23", ("Phiếu", "Nóng hổi")))
    three = render_look(LookRequest("23", ("Phiếu", "Nóng hổi", "Cảm ơn")))
    assert three.height > two.height  # one more row, nothing made up


def test_the_speech_bubble_has_no_name_or_avatar_only_the_text() -> None:
    one = render_look(LookRequest("17", ("Ngon",)))
    two = render_look(LookRequest("17", ("Ngon", "quá")))
    assert two.height > one.height  # every line goes in the bubble, nothing else is added
    rgb = pixels(one)
    orange = (rgb[..., 0] > 240) & (rgb[..., 1] < 170) & (rgb[..., 2] < 90) & (rgb[..., 3] > 200)
    assert not orange.any()  # the spike's orange avatar circle is not drawn


def test_the_bevel_adds_a_light_rim_and_a_dark_rim_to_the_letters() -> None:
    from dataclasses import replace

    from vian_studio.rendering.text_looks import DARK, Ink, render_run

    flat = Ink(FONT_PACKS["vi_an"].headline, fill=(200, 160, 60), stroke=4, stroke_col=DARK)
    bevel = replace(flat, bevel=True)
    a, b = pixels(render_run("MÓN", flat, 120).img), pixels(render_run("MÓN", bevel, 120).img)
    assert a.shape == b.shape and (a != b).any()
    lit = (b[..., :3].sum(axis=2) > a[..., :3].sum(axis=2) + 60) & (b[..., 3] > 200)
    shaded = (b[..., :3].sum(axis=2) + 60 < a[..., :3].sum(axis=2)) & (b[..., 3] > 200)
    assert lit.sum() > 50 and shaded.sum() > 50


def test_a_look_without_bevel_is_unchanged_by_the_new_field() -> None:
    from vian_studio.rendering.text_looks import Ink

    assert Ink(FONT_PACKS["vi_an"].headline).bevel is False


# ---------------------------------------------------------------- look 30 and its number
def test_the_number_a_text_starts_with() -> None:
    assert number_of(("3 món phải thử",)) == (3, "món phải thử")
    assert number_of(("10",)) == (10, "")
    assert number_of(("  7  ngon ",)) == (7, "ngon")
    assert number_of(("Top 3 món",)) is None
    assert number_of(("3món",)) is None
    assert number_of(("100 món",)) is None  # two digits at most


def test_look_30_is_not_drawn_without_a_number() -> None:
    with pytest.raises(ValueError, match="number"):
        render_look(LookRequest("30", ("Phải thử", "ngay")))


# ---------------------------------------------------------------- pieces
def recomposed(pieces: tuple[LookPiece, ...], size: tuple[int, int]) -> Image.Image:
    canvas = Image.new("RGBA", size, (0, 0, 0, 0))
    for piece in pieces:
        canvas.alpha_composite(
            Image.open(io.BytesIO(piece.png)).convert("RGBA"), (piece.x, piece.y)
        )
    return canvas


@pytest.mark.parametrize("look", ["9", "27"])
def test_the_pieces_of_word_looks_are_the_words_placed_on_the_one_picture(look: str) -> None:
    pieces = look_pieces(request(look))
    whole = render_look(request(look))
    assert [p.kind for p in pieces] == ["word"] * 6
    assert [p.order for p in pieces] == list(range(6))
    assert all(p.x >= 0 and p.y >= 0 for p in pieces)
    assert max(p.x + p.width for p in pieces) == whole.width
    assert max(p.y + p.height for p in pieces) == whole.height
    assert recomposed(pieces, whole.size).tobytes() == whole.tobytes()  # same pixels


def test_the_pieces_of_look_10_are_its_letters_without_the_spaces() -> None:
    pieces = look_pieces(request("10"))
    whole = render_look(request("10"))
    assert [p.kind for p in pieces] == ["char"] * len("Nónghổivừathổivừaăn")
    assert recomposed(pieces, whole.size).tobytes() == whole.tobytes()


def test_look_30_counts_up_through_the_three_numbers_before_its_own() -> None:
    pieces = look_pieces(request("30"))
    kinds = [p.kind for p in pieces]
    assert kinds == ["final", "text", "text", "count", "count", "count"]
    final = pieces[0]
    counters = [p for p in pieces if p.kind == "count"]
    assert [p.order for p in counters] == [0, 1, 2]
    assert len({p.key for p in pieces}) == len(pieces)  # three different digits, three pictures
    for piece in counters:  # all at the centre of the number the text names
        assert abs((piece.x + piece.width / 2) - (final.x + final.width / 2)) <= 1
        assert abs((piece.y + piece.height / 2) - (final.y + final.height / 2)) <= 2
    whole = render_look(request("30"))
    texts = tuple(p for p in pieces if p.kind != "count")
    assert recomposed(texts, whole.size).tobytes() == whole.tobytes()


@pytest.mark.parametrize(
    ("text", "shown"), [("1 ngon", 1), ("10 món", 3), ("0 món", 0), ("2 món", 2)]
)
def test_look_30_counts_only_the_last_three_steps(text: str, shown: int) -> None:
    pieces = look_pieces(LookRequest("30", (text,)))
    assert sum(1 for p in pieces if p.kind == "count") == shown


def test_the_other_looks_have_no_pieces() -> None:
    for look in ("1", "11", "14", "20", "13", "16b"):
        assert look_pieces(request(look)) == ()


def test_pieces_are_deterministic_and_named_by_their_hash() -> None:
    first = look_pieces(request("9"))
    assert look_pieces(request("9")) is first
    assert all(p.file_name == f"look_{p.key[:16]}.png" for p in first)
    other = look_pieces(request("9", accent="earth_orange"))
    assert [p.key for p in other] != [p.key for p in first]


def test_look_14_draws_a_text_of_one_line() -> None:
    """A text of one line has a title and no sub-lines: the card is as wide as the title needs
    (it once failed with `max()` of a single number)."""
    picture = look_png(LookRequest("14", ("Nóng hổi",)))
    assert picture.png and picture.width >= 520 and picture.height >= 280
    assert look_png(LookRequest("14", ("Nóng hổi",))).png == picture.png  # deterministic
