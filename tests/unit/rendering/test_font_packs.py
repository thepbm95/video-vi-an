"""The font packs: the house font ("vi_an") and nine packs (p1..p9) shipped inside the app with
each family's OFL licence, and `PillowMeasure` measuring a pack font along its variable axes.

The files are read through `importlib.resources` (what a wheel offers), never through a path
built from the source tree, so a wheel that lacks a font fails here first."""

from importlib import resources

import pytest
from PIL import Image, ImageDraw, ImageFont

from vian_studio.planning.formats import FONT_PACK_IDS
from vian_studio.rendering.font_packs import (
    FONT_PACKS,
    FontSpec,
    font_axes,
    font_file,
    license_file,
    load_face,
    pack_fonts,
)
from vian_studio.rendering.subtitles import PillowMeasure

# Vietnamese letters with stacked marks, the hardest case for a font (the spike's check string).
VIET = "Ẩ Ễ Ộ Ừ Ữ Ỡ Ặ ẩ ễ ộ ừ ữ ỡ ặ"

# pack -> (headline file, headline axes, secondary file, secondary axes)
EXPECTED = {
    "vi_an": ("Baloo2[wght].ttf", {"weight": 800}, "BeVietnamPro-SemiBold.ttf", {}),
    "p1": ("PlayfairDisplay[wght].ttf", {"weight": 700}, "BeVietnamPro-Light.ttf", {}),
    "p2": (
        "BricolageGrotesque[opsz,wdth,wght].ttf",
        {"optical_size": 96, "weight": 800, "width": 100},
        "PlusJakartaSans[wght].ttf",
        {"weight": 600},
    ),
    "p3": ("PaytoneOne-Regular.ttf", {}, "Nunito[wght].ttf", {"weight": 800}),
    "p4": ("PlaywriteVN[wght].ttf", {"weight": 400}, "Lora[wght].ttf", {"weight": 600}),
    "p5": (
        "Fraunces[SOFT,WONK,opsz,wght].ttf",
        {"optical_size": 96, "weight": 800, "softness": 0, "wonky": 0},
        "Lora[wght].ttf",
        {"weight": 600},
    ),
    "p6": ("Phudu[wght].ttf", {"weight": 800}, "BarlowCondensed-Bold.ttf", {}),
    "p7": (
        "Chonburi-Regular.ttf",
        {},
        "Inter[opsz,wght].ttf",
        {"optical_size": 24, "weight": 600},
    ),
    "p8": ("SigmarOne-Regular.ttf", {}, "Nunito[wght].ttf", {"weight": 800}),
    "p9": (
        "Newsreader[opsz,wght].ttf",
        {"weight": 500, "optical_size": 36},  # T11-polish: was 400 / 72 (hairlines)
        "Inter[opsz,wght].ttf",
        {"optical_size": 24, "weight": 500},
    ),
}


def all_specs() -> list[FontSpec]:
    return [spec for pack in FONT_PACKS.values() for spec in pack_fonts(pack)]


def test_there_is_a_pack_for_every_pack_id_and_no_other() -> None:
    assert tuple(FONT_PACKS) == FONT_PACK_IDS
    assert all(pack.id == key for key, pack in FONT_PACKS.items())


@pytest.mark.parametrize("pack_id", FONT_PACK_IDS)
def test_a_pack_names_its_two_fonts(pack_id: str) -> None:
    head_file, head_axes, second_file, second_axes = EXPECTED[pack_id]
    pack = FONT_PACKS[pack_id]
    assert pack.headline.file == head_file
    assert dict(pack.headline.axes) == head_axes
    assert pack.secondary.file == second_file
    assert dict(pack.secondary.axes) == second_axes


def test_the_house_pack_is_baloo_2_extra_bold_with_be_vietnam_pro() -> None:
    house = FONT_PACKS["vi_an"]
    assert house.headline.family == "baloo2" and dict(house.headline.axes) == {"weight": 800}
    assert house.secondary.family == "bevietnampro"
    # Bold is shipped for the house body text next to SemiBold.
    assert [spec.file for spec in house.extras] == ["BeVietnamPro-Bold.ttf"]
    assert font_file("BeVietnamPro-Bold.ttf").is_file()


@pytest.mark.parametrize("spec", all_specs(), ids=lambda spec: spec.file)
def test_every_font_is_shipped_with_its_licence(spec: FontSpec) -> None:
    assert font_file(spec.file).is_file()
    licence = license_file(spec)
    assert licence.is_file()
    assert "SIL OPEN FONT LICENSE" in licence.read_text(encoding="utf-8").upper()


def test_the_fonts_folder_holds_exactly_the_fonts_the_packs_use() -> None:
    shipped = {item.name for item in (resources.files("vian_studio.rendering") / "fonts").iterdir()}
    used_fonts = {spec.file for spec in all_specs()}
    used_licences = {license_file(spec).name for spec in all_specs()}
    assert shipped == used_fonts | used_licences


def test_the_fonts_are_found_through_importlib_resources() -> None:
    # The same lookup a wheel gives: a Traversable of the installed package.
    folder = resources.files("vian_studio.rendering") / "fonts"
    assert (folder / "Baloo2[wght].ttf").is_file()
    assert font_file("Baloo2[wght].ttf").read_bytes() == (folder / "Baloo2[wght].ttf").read_bytes()


def test_an_unknown_font_file_is_an_error() -> None:
    with pytest.raises(FileNotFoundError):
        font_file("NoSuchFont.ttf")


@pytest.mark.parametrize("spec", all_specs(), ids=lambda spec: f"{spec.file}-{dict(spec.axes)}")
def test_axes_exist_and_are_in_range(spec: FontSpec) -> None:
    available = font_axes(ImageFont.truetype(str(font_file(spec.file)), 40))
    assert bool(spec.axes) <= bool(available)  # axes only on a variable font
    for name, value in spec.axes:
        assert name in available, f"{spec.file} has no axis {name}"
        low, _default, high = available[name]
        assert low <= value <= high


def test_an_unknown_axis_or_value_out_of_range_is_an_error() -> None:
    path = font_file("Baloo2[wght].ttf")
    with pytest.raises(ValueError, match="width"):
        load_face(path, 48, {"width": 100})
    with pytest.raises(ValueError, match="weight"):
        load_face(path, 48, {"weight": 1000})
    with pytest.raises(ValueError, match="axes"):
        load_face(font_file("PaytoneOne-Regular.ttf"), 48, {"weight": 400})


def test_a_missing_axis_takes_its_default() -> None:
    path = font_file("Inter[opsz,wght].ttf")
    only_weight = PillowMeasure(path, {"weight": 600}).width(VIET, 48)
    both = PillowMeasure(path, {"weight": 600, "optical_size": 14}).width(VIET, 48)
    assert only_weight == both  # Inter's optical size defaults to 14


def test_the_weight_axis_changes_the_measure() -> None:
    path = font_file("Baloo2[wght].ttf")
    regular = PillowMeasure(path, {"weight": 400}).width(VIET, 48)
    extra_bold = PillowMeasure(path, {"weight": 800}).width(VIET, 48)
    assert extra_bold > regular
    # No axes -> the font's default (400).
    assert PillowMeasure(path).width(VIET, 48) == regular


@pytest.mark.parametrize("pack_id", FONT_PACK_IDS)
@pytest.mark.parametrize("role", ["headline", "secondary"])
def test_vietnamese_text_measures_the_same_every_time(pack_id: str, role: str) -> None:
    spec = getattr(FONT_PACKS[pack_id], role)
    first = PillowMeasure.for_spec(spec)
    second = PillowMeasure.for_spec(spec)
    for size in (48, 72):
        width = first.width(VIET, size)
        assert width > 0
        assert width == first.width(VIET, size) == second.width(VIET, size)
    assert first.width(VIET, 72) > first.width(VIET, 48)


@pytest.mark.parametrize("pack_id", FONT_PACK_IDS)
def test_stacked_marks_are_drawn_not_replaced_by_an_empty_box(pack_id: str) -> None:
    # Tofu (the "missing glyph" box) has the same ink for any missing letter; real stacked-mark
    # letters differ from each other and rise above the plain letter.
    face = load_face(
        font_file(FONT_PACKS[pack_id].headline.file), 72, dict(FONT_PACKS[pack_id].headline.axes)
    )

    def ink(text: str) -> tuple[int, int, int, int]:
        image = Image.new("L", (200, 200), 0)
        ImageDraw.Draw(image).text((40, 120), text, font=face, fill=255, anchor="ls")
        box = image.getbbox()
        assert box is not None
        return box

    assert ink("Ẩ")[1] < ink("A")[1]  # the marks rise above the capital
    assert ink("Ẩ") != ink("Ễ")
