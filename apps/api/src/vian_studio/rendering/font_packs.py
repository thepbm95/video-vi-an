"""Font packs for on-screen text: the files shipped in `rendering/fonts/` and which pair of fonts
each pack uses.

A pack is a headline font and a secondary font (at most two fonts per video). "vi_an" is the
house pack; p1..p9 are the nine packs the owner looked at in the text spike. Every font file
ships with its family's OFL licence (`OFL-<family>.txt`). Variable fonts are set by axis name
(weight, optical_size, width, softness, wonky), never by position: the order of the axes
differs from font to font (Newsreader lists weight first, Inter optical size first).

The files are looked up through `importlib.resources`, so they are found in an installed wheel
as well as in the source tree. This module draws nothing and is not part of any filter graph:
the layout (`subtitles.PillowMeasure`) and the text pictures use it to open the same font.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from PIL import ImageFont

FONTS_PACKAGE = "vian_studio.rendering"
FONTS_FOLDER = "fonts"

AxisValues = tuple[tuple[str, float], ...]


@dataclass(frozen=True)
class FontSpec:
    """One font file and the variable-axis values to draw it at (empty for a static font)."""

    family: str  # lower-case family name: the licence is `OFL-<family>.txt`
    file: str
    axes: AxisValues = ()


@dataclass(frozen=True)
class FontPack:
    id: str
    headline: FontSpec
    secondary: FontSpec
    extras: tuple[FontSpec, ...] = ()  # shipped with the pack, used by a text look on request


def _spec(family: str, file: str, **axes: float) -> FontSpec:
    return FontSpec(family, file, tuple(axes.items()))


_BE_VIETNAM = "bevietnampro"
_NUNITO = _spec("nunito", "Nunito[wght].ttf", weight=800)
_LORA = _spec("lora", "Lora[wght].ttf", weight=600)

FONT_PACKS: dict[str, FontPack] = {
    pack.id: pack
    for pack in (
        # The house pack: Baloo 2 ExtraBold headlines, Be Vietnam Pro for the lines under them.
        FontPack(
            "vi_an",
            _spec("baloo2", "Baloo2[wght].ttf", weight=800),
            _spec(_BE_VIETNAM, "BeVietnamPro-SemiBold.ttf"),
            (_spec(_BE_VIETNAM, "BeVietnamPro-Bold.ttf"),),
        ),
        FontPack(  # warm and luxurious
            "p1",
            _spec("playfairdisplay", "PlayfairDisplay[wght].ttf", weight=700),
            _spec(_BE_VIETNAM, "BeVietnamPro-Light.ttf"),
        ),
        FontPack(  # modern and minimal
            "p2",
            _spec(
                "bricolagegrotesque",
                "BricolageGrotesque[opsz,wdth,wght].ttf",
                optical_size=96,
                weight=800,
                width=100,
            ),
            _spec("plusjakartasans", "PlusJakartaSans[wght].ttf", weight=600),
        ),
        FontPack(  # young and playful
            "p3", _spec("paytoneone", "PaytoneOne-Regular.ttf"), _NUNITO
        ),
        FontPack(  # handwritten
            "p4", _spec("playwritevn", "PlaywriteVN[wght].ttf", weight=400), _LORA
        ),
        FontPack(  # traditional Vietnamese
            "p5",
            _spec(
                "fraunces",
                "Fraunces[SOFT,WONK,opsz,wght].ttf",
                optical_size=96,
                weight=800,
                softness=0,
                wonky=0,
            ),
            _LORA,
        ),
        FontPack(  # street food
            "p6",
            _spec("phudu", "Phudu[wght].ttf", weight=800),
            _spec("barlowcondensed", "BarlowCondensed-Bold.ttf"),
        ),
        FontPack(  # bistro
            "p7",
            _spec("chonburi", "Chonburi-Regular.ttf"),
            _spec("inter", "Inter[opsz,wght].ttf", optical_size=24, weight=600),
        ),
        FontPack(  # retro
            "p8", _spec("sigmarone", "SigmarOne-Regular.ttf"), _NUNITO
        ),
        FontPack(  # elegant and minimal
            "p9",
            # T11-polish: weight 400 at optical size 72 (hairline strokes) sank into a bright
            # dish; Medium at optical size 36 is sturdier and still a light, elegant serif.
            _spec("newsreader", "Newsreader[opsz,wght].ttf", weight=500, optical_size=36),
            _spec("inter", "Inter[opsz,wght].ttf", optical_size=24, weight=500),
        ),
    )
}


def pack_fonts(pack: FontPack) -> tuple[FontSpec, ...]:
    """Every font a pack ships: headline, secondary, then its extras."""
    return (pack.headline, pack.secondary, *pack.extras)


def _fonts_folder() -> resources.abc.Traversable:
    return resources.files(FONTS_PACKAGE) / FONTS_FOLDER


def _as_path(name: str) -> Path:
    item = _fonts_folder() / name
    if not item.is_file():
        raise FileNotFoundError(f"font resource missing: {FONTS_FOLDER}/{name}")
    # The package is unpacked on disk (source tree or installed wheel), so this is a real path.
    return Path(str(item))


def font_file(name: str) -> Path:
    """The path of a shipped font file; FileNotFoundError when it is not in the package."""
    return _as_path(name)


def license_file(spec: FontSpec) -> Path:
    """The OFL licence text shipped with a font's family."""
    return _as_path(f"OFL-{spec.family}.txt")


def _axis_key(name: bytes | str | None) -> str:
    text = name.decode("utf-8", "replace") if isinstance(name, bytes) else (name or "")
    return text.casefold().replace(" ", "_")


def font_axes(face: ImageFont.FreeTypeFont) -> dict[str, tuple[float, float, float]]:
    """A font's variable axes by key (`weight`, `optical_size`, ...) in the font's own order, each
    as (minimum, default, maximum); empty for a static font."""
    try:
        axes = face.get_variation_axes()
    except OSError:  # FreeType: not a variable font
        return {}
    return {
        _axis_key(axis.get("name")): (
            float(axis.get("minimum") or 0),
            float(axis.get("default") or 0),
            float(axis.get("maximum") or 0),
        )
        for axis in axes
    }


def load_face(
    path: Path, size: int, axes: Mapping[str, float] | None = None
) -> ImageFont.FreeTypeFont:
    """Open `path` at `size` px with the named axes set; an axis not named keeps its default.

    ValueError for an axis the font does not have, or a value outside its range, or axes on a
    static font: a wrong axis would silently draw (and measure) another weight.
    """
    face = ImageFont.truetype(str(path), size)
    if not axes:
        return face
    available = font_axes(face)
    if not available:
        raise ValueError(f"{path.name} has no variable axes, got axes {sorted(axes)}")
    unknown = sorted(set(axes) - set(available))
    if unknown:
        raise ValueError(f"{path.name} has no axis {unknown[0]} (it has {sorted(available)})")
    values: list[float] = []
    for key, (low, default, high) in available.items():
        value = axes.get(key, default)
        if not low <= value <= high:
            raise ValueError(f"{path.name} axis {key}={value} is outside {low}..{high}")
        values.append(value)
    face.set_variation_by_axes(values)
    return face
