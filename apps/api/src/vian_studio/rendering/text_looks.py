"""Static text looks: a block of text drawn into one transparent PNG (Pillow), the way the owner
approved them in the text spike (tools/spikes/text_styles*.py of the vian-text branch).

A look is a picture of the final, resting state of the text. The motion (fade, pop, slam, wipe)
belongs to the filter graph, which only receives the PNG as an image input, so no text ever
enters a filter expression. Everything here is deterministic: the same request gives the same
PNG bytes (fixed seeds for the paper and ink textures, a fixed PNG encoder setting), and
`look_png` caches by the sha256 of the request together with `LOOKS_VERSION`: bump the version
whenever a drawing changes, so that stale pictures are never reused.

Colours follow the "Vị An" pack: the outline and the soft shadow are deep brown (#3a2420), the key
word takes the accent colour (cream #dfc5ab by default), and every font comes from the font pack
(`font_packs.FONT_PACKS`), so a look wears the same headline font as the rest of the video.

The first twelve looks (STATIC_LOOKS) are the ones that need no ffmpeg expression to rest: 1 thick
outline, 2 key word colour, 3 pill label, 4 gradient, 5 glow, 6 3D extrude, 7 sticker, 15 torn
paper, 19 hollow letters, 21 neon sign, 22 red stamp, 24 retro layers. The seventeen of T11e
(MORE_LOOKS) are drawn in `text_looks_more` and move in their own way (`look_motion`); 12, 18 and
26 (baked picture sequences) are not drawn yet.
"""

import hashlib
import io
import json
import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from vian_studio.planning.formats import ACCENT_IDS, FONT_PACK_IDS, LOOK_IDS
from vian_studio.rendering.font_packs import FONT_PACKS, FontPack, FontSpec, font_file, load_face

# Bump when any drawing changes: it is part of every cache key.
LOOKS_VERSION = 1

SS = 2  # supersampling of the text drawing
MAX_W = 900  # width of the studio safe zone (the text of a look must fit in it)
CX = 510  # its centre: x of the middle of a block in the video frame
MIN_SIZE = 48  # smallest font size fit_size goes down to

ROLES: tuple[str, ...] = ("headline", "body")
# The overlay style -> role: the hook wears the headline font, the lines under it the secondary.
ROLE_OF_STYLE: dict[str, str] = {"hook_primary": "headline", "body": "body", "cta": "body"}

RGB = tuple[int, int, int]
WHITE: RGB = (255, 255, 255)
CREAM: RGB = (255, 246, 226)
# The Vị An outline and shadow colour: deep brown #3a2420 instead of the spike's #6e453b.
DARK: RGB = (58, 36, 32)

# The accent colours of the editor palette (formats.AccentId). Provisional values: the owner has
# not fixed the palette yet; beige is the cream #dfc5ab of the chosen "Vị An" pack.
ACCENT_RGB: dict[str, RGB] = {
    "vi_an_brown": (110, 69, 59),  # #6e453b
    "earth_brown": (150, 98, 62),
    "earth_orange": (224, 128, 40),
    "beige": (223, 197, 171),  # #dfc5ab
}
DEFAULT_ACCENT = "beige"

# The red of the stamp (look 22): a bright vermilion (the first stamp's #cc2624 was dark on a dark
# picture).
STAMP_RED: RGB = (232, 64, 44)
STAMP_CREAM: RGB = (255, 238, 208)
STAMP_MAX_WORDS = 3  # a stamp holds a short word or two; a longer text is drawn as plain text

# Distance between baselines in font sizes. Playwrite VN (pack p4) has tall, wide marks.
DEFAULT_LINE_GAP = 1.12
LINE_GAP: dict[str, float] = {"p4": 1.5}

# The looks drawn here (spike numbers), and the ones the plan keeps for later tasks.
STATIC_LOOKS: tuple[str, ...] = (
    "1", "2", "3", "4", "5", "6", "7", "15", "19", "21", "22", "24",
)  # fmt: skip
assert set(STATIC_LOOKS) <= set(LOOK_IDS)  # a typo in an id fails at import

# T11e: the other looks whose picture is drawn (`text_looks_more`); T11g added 12, 18 and 26, each
# the cheap way (no baked picture sequence). Each has its own motion (`look_motion.OWN_MOTION`).
MORE_LOOKS: tuple[str, ...] = (
    "8", "9", "10", "11", "12", "13", "14", "16b", "16c", "17", "18", "20", "23", "25", "26",
    "27", "28", "29", "30", "31",
)  # fmt: skip
DRAWN_LOOKS: tuple[str, ...] = (*STATIC_LOOKS, *MORE_LOOKS)
assert set(DRAWN_LOOKS) <= set(LOOK_IDS) and len(set(DRAWN_LOOKS)) == len(DRAWN_LOOKS)
# Looks whose motion is a `geq` sweep or a per-frame warp: the render time of a video grows with
# each one, so a video keeps few of them (`look_motion.expensive_overlays`).
EXPENSIVE_LOOKS: frozenset[str] = frozenset({"11", "14", "20", "23", "25", "31"})
# Labels: a look that says "new" or "special" is only for a dish that is on the menu and that the
# timeline verified for the clip it sits on (`validator` and `filtergraph` both check).
LABEL_LOOKS: frozenset[str] = frozenset({"16b", "16c"})
# Looks drawn as several pictures (one per word, letter or part) that move one after the other.
PIECE_LOOKS: frozenset[str] = frozenset({"9", "10", "26", "27", "30"})


# ---- ink ------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Shadow:
    dx: float
    dy: float
    blur: float
    alpha: float
    rgb: RGB = (0, 0, 0)


@dataclass(frozen=True)
class Glow:
    radius: float
    rgb: RGB
    alpha: float


@dataclass(frozen=True)
class Extrude:
    layers: int
    dx: float
    dy: float
    near: RGB
    far: RGB


@dataclass(frozen=True)
class Ink:
    """How a run of text is painted."""

    font: FontSpec
    fill: RGB = WHITE
    grad: tuple[RGB, ...] | None = None  # top to bottom
    stroke: int = 0
    stroke_col: RGB = DARK
    shadow: Shadow | None = None
    glow: tuple[Glow, ...] = ()
    extrude: Extrude | None = None
    track: float = 0.0  # letter spacing in em
    bevel: bool = False  # a light rim on the top-left edge of the letters, a dark one bottom-right


@dataclass(frozen=True)
class Run:
    img: Image.Image
    ox: int  # x of the text origin inside img
    base: int  # y of the baseline inside img
    adv: float  # advance width of the text (px)


@dataclass(frozen=True)
class Placed:
    img: Image.Image
    x0: float
    y0: float
    line: int
    index: int  # group / word / char index in the line
    text: str


@lru_cache(maxsize=256)
def _face(spec: FontSpec, size: int) -> ImageFont.FreeTypeFont:
    return load_face(font_file(spec.file), size, dict(spec.axes))


def _face_at(spec: FontSpec, size: float) -> ImageFont.FreeTypeFont:
    return _face(spec, max(4, round(size)))


def ink_span(text: str, font: FontSpec, size: float) -> tuple[float, float]:
    """The ink of `text` above and below its baseline, marks and tails included: (top, bottom),
    top negative (above the baseline)."""
    _, top, _, bottom = _face_at(font, size).getbbox(text, anchor="ls")
    return float(top), float(bottom)


def cap_height(font: FontSpec, size: float) -> float:
    """The height of a capital H: the "text height" that the paper and the stamp pad by."""
    return -ink_span("H", font, size)[0]


def adv_of(text: str, ink: Ink, size: float, track_px: float | None = None) -> float:
    face = _face_at(ink.font, size)
    tp = ink.track * size if track_px is None else track_px
    if not tp:
        return float(face.getlength(text))
    return sum(face.getlength(c) for c in text) + tp * (len(text) - 1)


def prefix_adv(text: str, i: int, ink: Ink, size: float) -> float:
    """Advance of text[:i] plus the tracking gaps before char i."""
    tp = ink.track * size
    face = _face_at(ink.font, size)
    if not tp:
        return float(face.getlength(text[:i]))
    return sum(face.getlength(c) for c in text[:i]) + tp * i


def pad_for(ink: Ink, size: float) -> int:
    """Room around the glyphs that the stroke, extrusion, shadow and glow need."""
    reach = float(ink.stroke)
    ext = 0.0
    if ink.extrude:
        ext = ink.extrude.layers * max(abs(ink.extrude.dx), abs(ink.extrude.dy))
        reach += ext
    if ink.shadow:
        sh = ink.shadow
        reach = max(reach, ink.stroke + ext + max(abs(sh.dx), abs(sh.dy)) + sh.blur * 2.2)
    for glow in ink.glow:
        reach = max(reach, glow.radius * 2.4 + ink.stroke)
    return math.ceil(reach) + 6


def _lerp(a: RGB, b: RGB, t: float) -> RGB:
    return (
        round(a[0] + (b[0] - a[0]) * t),
        round(a[1] + (b[1] - a[1]) * t),
        round(a[2] + (b[2] - a[2]) * t),
    )


def _tint(mask: Image.Image, rgb: RGB, alpha: float = 1.0) -> Image.Image:
    layer = Image.new("RGBA", mask.size, (*rgb, 0))
    if alpha < 1.0:
        mask = mask.point(lambda v: int(v * alpha))
    layer.putalpha(mask)
    return layer


def _glyph_mask(
    text: str,
    face: ImageFont.FreeTypeFont,
    track_px: float,
    canvas: tuple[int, int],
    at: tuple[float, float],
    stroke: int = 0,
) -> Image.Image:
    """Glyphs (with an optional stroke ring) as an 8-bit mask; at = origin on the baseline."""
    mask = Image.new("L", canvas, 0)
    draw = ImageDraw.Draw(mask)
    x, y = at
    if not track_px:
        draw.text((x, y), text, font=face, fill=255, anchor="ls", stroke_width=stroke)
        return mask
    for ch in text:
        draw.text((x, y), ch, font=face, fill=255, anchor="ls", stroke_width=stroke)
        x += face.getlength(ch) + track_px
    return mask


def _vertical_gradient(
    width: int, height: int, y0: float, y1: float, stops: Sequence[RGB]
) -> Image.Image:
    ys = np.clip((np.arange(height) - y0) / (y1 - y0), 0, 1)
    pos = np.linspace(0, 1, len(stops))
    col = np.stack([np.interp(ys, pos, [c[k] for c in stops]) for k in range(3)], axis=1)
    arr = np.repeat(col[:, None, :], width, axis=1).astype(np.uint8)
    return Image.fromarray(arr).convert("RGBA")


def render_run(text: str, ink: Ink, size: float, track_px: float | None = None) -> Run:
    """Draw `text` in `ink` on a transparent canvas. The baseline and the origin are known, so runs
    of the same font and size line up when placed at (x - ox, y - base)."""
    tp = ink.track * size if track_px is None else track_px
    pad = pad_for(ink, size)
    adv = adv_of(text, ink, size, tp)
    w = math.ceil(adv) + 2 * pad
    asc, desc = _face_at(ink.font, size).getmetrics()
    base = pad + int(size * 0.3) + asc
    h = base + desc + pad
    face2 = _face_at(ink.font, size * SS)
    canvas = (w * SS, h * SS)

    def mask(offx: float = 0.0, offy: float = 0.0, stroke: int = 0) -> Image.Image:
        return _glyph_mask(
            text, face2, tp * SS, canvas, ((pad + offx) * SS, (base + offy) * SS), stroke * SS
        )

    out = Image.new("RGBA", canvas, (0, 0, 0, 0))
    for glow in ink.glow:
        gm = mask(stroke=max(ink.stroke, 2)).filter(ImageFilter.GaussianBlur(glow.radius * SS))
        gm = gm.point(lambda v, a=glow.alpha: min(255, int(v * 2.6 * a)))
        out.alpha_composite(_tint(gm, glow.rgb))
    ext = ink.extrude
    ext_x, ext_y = (ext.layers * ext.dx, ext.layers * ext.dy) if ext else (0.0, 0.0)
    if ink.shadow:
        sh = ink.shadow
        sm = mask(sh.dx + ext_x, sh.dy + ext_y, ink.stroke)
        if sh.blur:
            sm = sm.filter(ImageFilter.GaussianBlur(sh.blur * SS))
        out.alpha_composite(_tint(sm, sh.rgb, sh.alpha))
    if ext:
        for k in range(ext.layers, 0, -1):
            col = _lerp(ext.near, ext.far, (k - 1) / max(1, ext.layers - 1))
            out.alpha_composite(_tint(mask(k * ext.dx, k * ext.dy, ink.stroke), col))
    if ink.stroke:
        out.alpha_composite(_tint(mask(stroke=ink.stroke), ink.stroke_col))
    face_mask = mask()
    if ink.grad:
        grad = _vertical_gradient(
            canvas[0], canvas[1], (base - 0.80 * size) * SS, (base + 0.06 * size) * SS, ink.grad
        )
        grad.putalpha(face_mask)
        out.alpha_composite(grad)
    else:
        out.alpha_composite(_tint(face_mask, ink.fill))
    if ink.bevel:
        out.alpha_composite(_bevel(face_mask, size))
    img = out.resize((w, h), Image.Resampling.LANCZOS)
    return Run(img, pad, base, adv)


def _bevel(face: Image.Image, size: float) -> Image.Image:
    """The rims of a bevelled letter (at SS x resolution): the letter's own edge, a few pixels deep,
    light where the neighbour above-left is empty and dark where the one below-right is."""
    reach = max(1, round(size * 0.022 * SS))
    shifted_br = ImageChops.offset(face, reach, reach)  # empty edge above-left of the letter
    shifted_tl = ImageChops.offset(face, -reach, -reach)  # empty edge below-right of it
    light = ImageChops.multiply(face, ImageChops.invert(shifted_br)).point(lambda v: int(v * 0.6))
    dark = ImageChops.multiply(face, ImageChops.invert(shifted_tl)).point(lambda v: int(v * 0.5))
    rim = _tint(light, (255, 252, 226))
    rim.alpha_composite(_tint(dark, (96, 52, 10)))
    return rim


def ring_run(
    text: str, ink: Ink, size: float, ring: int, rgb: RGB, glow: tuple[Glow, ...] = ()
) -> Run:
    """Outline-only text: a ring of width `ring` outside the glyph edge, the inside left empty."""
    extra = int(max((g.radius for g in glow), default=0) * 2.4) + ring
    pad = pad_for(ink, size) + extra
    adv = adv_of(text, ink, size)
    w = math.ceil(adv) + 2 * pad
    asc, desc = _face_at(ink.font, size).getmetrics()
    base = pad + int(size * 0.3) + asc
    h = base + desc + pad
    face2 = _face_at(ink.font, size * SS)
    canvas = (w * SS, h * SS)
    tp = ink.track * size * SS
    outer = _glyph_mask(text, face2, tp, canvas, (pad * SS, base * SS), ring * SS)
    inner = _glyph_mask(text, face2, tp, canvas, (pad * SS, base * SS))
    ring_mask = ImageChops.subtract(outer, inner)
    out = Image.new("RGBA", canvas, (0, 0, 0, 0))
    for g in glow:
        gm = ring_mask.filter(ImageFilter.GaussianBlur(g.radius * SS))
        gm = gm.point(lambda v, a=g.alpha: min(255, int(v * 3.0 * a)))
        out.alpha_composite(_tint(gm, g.rgb))
    out.alpha_composite(_tint(ring_mask, rgb))
    return Run(out.resize((w, h), Image.Resampling.LANCZOS), pad, base, adv)


def hollow_run(
    text: str,
    ink: Ink,
    size: float,
    ring: int,
    rgb: RGB,
    fill: RGB,
    fill_alpha: float,
    shadow: Shadow,
) -> Run:
    """Hollow letters (T11-polish): a ring of width `ring` outside the glyph edge, a translucent
    `fill` inside the letters (so the picture behind shows through), and a soft shadow that falls
    only outside the letters. No second copy of the text."""
    reach = math.ceil(shadow.blur * 2.4 + max(abs(shadow.dx), abs(shadow.dy)))
    pad = pad_for(ink, size) + ring + reach
    adv = adv_of(text, ink, size)
    w = math.ceil(adv) + 2 * pad
    asc, desc = _face_at(ink.font, size).getmetrics()
    base = pad + int(size * 0.3) + asc
    h = base + desc + pad
    face2 = _face_at(ink.font, size * SS)
    canvas = (w * SS, h * SS)
    tp = ink.track * size * SS
    outer = _glyph_mask(text, face2, tp, canvas, (pad * SS, base * SS), ring * SS)
    inner = _glyph_mask(text, face2, tp, canvas, (pad * SS, base * SS))
    ring_mask = ImageChops.subtract(outer, inner)
    cast = _glyph_mask(
        text, face2, tp, canvas, ((pad + shadow.dx) * SS, (base + shadow.dy) * SS), ring * SS
    )
    cast = cast.filter(ImageFilter.GaussianBlur(shadow.blur * SS))
    cast = ImageChops.subtract(cast, outer)  # nothing under the letters: the picture shows through
    out = Image.new("RGBA", canvas, (0, 0, 0, 0))
    out.alpha_composite(_tint(cast, shadow.rgb, shadow.alpha))
    out.alpha_composite(_tint(inner, fill, fill_alpha))
    out.alpha_composite(_tint(ring_mask, rgb))
    return Run(out.resize((w, h), Image.Resampling.LANCZOS), pad, base, adv)


def rrect(
    w: int,
    h: int,
    r: int,
    fill: RGB | None,
    outline: RGB | None = None,
    ow: int = 0,
    grad: tuple[RGB, RGB] | None = None,
    gloss: bool = False,
) -> Image.Image:
    """Anti-aliased rounded rectangle (RGBA), optional vertical gradient, outline and top gloss."""
    s = 3
    big = (w * s, h * s)
    mask = Image.new("L", big, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, big[0] - 1, big[1] - 1), r * s, fill=255)
    if grad:
        ys = np.linspace(0, 1, big[1])[:, None]
        col = np.array(grad[0], float)[None, :] * (1 - ys) + np.array(grad[1], float)[None, :] * ys
        arr = np.repeat(col[:, None, :], big[0], axis=1).astype(np.uint8)
        body = Image.fromarray(arr).convert("RGBA")
    else:
        body = Image.new("RGBA", big, (*(fill or WHITE), 255))
    body.putalpha(mask)
    if outline and ow:
        ring = Image.new("L", big, 0)
        draw = ImageDraw.Draw(ring)
        draw.rounded_rectangle((0, 0, big[0] - 1, big[1] - 1), r * s, fill=255)
        draw.rounded_rectangle(
            (ow * s, ow * s, big[0] - 1 - ow * s, big[1] - 1 - ow * s), max(1, r - ow) * s, fill=0
        )
        body.alpha_composite(_tint(ring, outline))  # the ring sits on top of the body fill
    if gloss:
        gm = Image.new("L", big, 0)
        ImageDraw.Draw(gm).rounded_rectangle(
            (4 * s, 3 * s, big[0] - 4 * s, int(big[1] * 0.48)), max(2, r - 4) * s, fill=70
        )
        body.alpha_composite(_tint(ImageChops.multiply(gm, mask), WHITE))
    return body.resize((w, h), Image.Resampling.LANCZOS)


def with_shadow(
    img: Image.Image, dx: int, dy: int, blur: int, alpha: float, rgb: RGB = (0, 0, 0)
) -> tuple[Image.Image, int]:
    """The image on a bigger transparent canvas with a soft drop shadow; returns (image, margin)."""
    mg = int(blur * 2.4 + max(abs(dx), abs(dy))) + 4
    canvas = Image.new("RGBA", (img.width + 2 * mg, img.height + 2 * mg), (0, 0, 0, 0))
    shade = Image.new("L", canvas.size, 0)
    shade.paste(img.getchannel("A"), (mg + dx, mg + dy))
    if blur:
        shade = shade.filter(ImageFilter.GaussianBlur(blur))
    canvas.alpha_composite(_tint(shade, rgb, alpha))
    canvas.alpha_composite(img, (mg, mg))
    return canvas, mg


def _noise(w: int, h: int, seed: int, scale: int = 1, lo: int = 0, hi: int = 255) -> Image.Image:
    rnd = np.random.default_rng(seed)
    arr = rnd.integers(lo, hi + 1, size=(max(1, h // scale), max(1, w // scale)), dtype=np.uint8)
    img = Image.fromarray(arr)
    return img.resize((w, h), Image.Resampling.BILINEAR) if scale > 1 else img


def _torn_edge(w: int, amp: float, seed: int, step: int = 7) -> list[float]:
    rnd = random.Random(seed)
    v, out = 0.0, []
    for _ in range(0, w + step, step):
        v = max(-amp, min(amp, v + rnd.uniform(-amp * 0.7, amp * 0.7)))
        out.append(v)
    return out


def _rotate(img: Image.Image, degrees: float) -> Image.Image:
    """Rotate with 3x supersampling (the final text is never resampled by ffmpeg)."""
    big = img.resize((img.width * 3, img.height * 3), Image.Resampling.LANCZOS)
    big = big.rotate(degrees, resample=Image.Resampling.BICUBIC, expand=True)
    size = (max(1, round(big.width / 3)), max(1, round(big.height / 3)))
    return big.resize(size, Image.Resampling.LANCZOS)


# ---- layout ---------------------------------------------------------------------------------
InkOf = Callable[[int, int], Ink]


def fit_size(
    lines: Sequence[str], ink: Ink, max_w: float, max_size: int, min_size: int = MIN_SIZE
) -> int:
    """The biggest font size (down from max_size, in steps of 2) at which every line fits max_w."""
    size = max_size
    while (
        size > min_size
        and max(adv_of(t, ink, size) for t in lines) + 2 * pad_for(ink, size) > max_w
    ):
        size -= 2
    return size


def place_lines(
    lines: Sequence[str],
    ink_of: InkOf,
    size: int,
    base0: float,
    gap: float = DEFAULT_LINE_GAP,
    cx: float = CX,
    split: str = "line",
    align: str = "center",
    left: float = 90,
    word_extra: float = 0.0,
) -> list[Placed]:
    """Place text lines; `ink_of(line, word)` gives the ink. split: "line" (runs of one ink go in
    one picture), "word" or "char". Returns pictures with their top-left corner."""
    out: list[Placed] = []
    for li, line in enumerate(lines):
        base_y = base0 + li * size * gap
        words = line.split(" ")
        starts, pos = [], 0
        for wd in words:
            starts.append(pos)
            pos += len(wd) + 1
        ink0 = ink_of(li, 0)
        total = adv_of(line, ink0, size) + (len(words) - 1) * word_extra
        x_left = cx - total / 2 if align == "center" else left
        if split == "char":
            for ci, ch in enumerate(line):
                if ch == " ":
                    continue
                run = render_run(ch, ink0, size)
                x0 = x_left + prefix_adv(line, ci, ink0, size)
                out.append(Placed(run.img, x0 - run.ox, base_y - run.base, li, ci, ch))
            continue
        groups: list[tuple[int, int]] = []  # word index ranges
        if split == "word":
            groups = [(j, j) for j in range(len(words))]
        else:
            j = 0
            while j < len(words):
                k = j
                while k + 1 < len(words) and ink_of(li, k + 1) == ink_of(li, j):
                    k += 1
                groups.append((j, k))
                j = k + 1
        for gi, (j, k) in enumerate(groups):
            text = " ".join(words[j : k + 1])
            ink = ink_of(li, j)
            run = render_run(text, ink, size)
            x0 = x_left + prefix_adv(line, starts[j], ink0, size) + j * word_extra
            out.append(Placed(run.img, x0 - run.ox, base_y - run.base, li, gi, text))
    return out


def _stack_spots(parts: Sequence[Placed]) -> tuple[Image.Image, list[tuple[int, int]]]:
    """The union canvas of the pictures (in list order) and where each one sits on it."""
    spots = [(round(p.x0), round(p.y0), p.img) for p in parts]
    x_min = min(x for x, _, _ in spots)
    y_min = min(y for _, y, _ in spots)
    x_max = max(x + img.width for x, _, img in spots)
    y_max = max(y + img.height for _, y, img in spots)
    canvas = Image.new("RGBA", (x_max - x_min, y_max - y_min), (0, 0, 0, 0))
    for x, y, img in spots:
        canvas.alpha_composite(img, (x - x_min, y - y_min))
    return canvas, [(x - x_min, y - y_min) for x, y, _ in spots]


def _stack(parts: Sequence[Placed]) -> Image.Image:
    """Put the pictures on one transparent canvas that is exactly their union (in list order)."""
    return _stack_spots(parts)[0]


# ---- request --------------------------------------------------------------------------------
@dataclass(frozen=True)
class LookRequest:
    """Everything a picture depends on. Same request, same bytes."""

    look: str
    lines: tuple[str, ...]
    pack: str = "vi_an"
    accent: str = DEFAULT_ACCENT
    key_words: tuple[str, ...] = ()  # words that take the accent colour; none = the last line
    max_size: int | None = None  # cap on the font size; each look has its own default
    # "headline": the pack's headline font (the hook); "body": its secondary font, for the lines
    # under the hook and the price line (T11-polish). A headline request keeps its old key.
    role: str = "headline"

    def validate(self) -> None:
        if self.look not in DRAWN_LOOKS:
            raise ValueError(f"look {self.look!r} is not drawn yet (drawn looks: {DRAWN_LOOKS})")
        if self.pack not in FONT_PACKS or self.pack not in FONT_PACK_IDS:
            raise ValueError(f"unknown font pack {self.pack!r}")
        if self.accent not in ACCENT_RGB or self.accent not in ACCENT_IDS:
            raise ValueError(f"unknown accent {self.accent!r}")
        if not self.lines or any(not line.strip() for line in self.lines):
            raise ValueError("a look needs at least one line and no blank line")
        if any("\n" in line for line in self.lines):
            raise ValueError("one line per item: split the text before drawing it")
        if self.max_size is not None and self.max_size < MIN_SIZE:
            raise ValueError(f"max_size must be at least {MIN_SIZE}")
        if self.role not in ROLES:
            raise ValueError(f"unknown role {self.role!r} (roles: {ROLES})")

    @property
    def key(self) -> str:
        """sha256 of the request and LOOKS_VERSION: the cache key and the picture's file name."""
        fields: list[object] = [
            LOOKS_VERSION,
            self.look,
            list(self.lines),
            self.pack,
            self.accent,
            list(self.key_words),
            self.max_size,
        ]
        if self.role != "headline":  # a new field: the old requests keep their old keys
            fields.append(self.role)
        payload = json.dumps(
            fields,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class LookPng:
    key: str  # LookRequest.key
    png: bytes
    width: int
    height: int


@dataclass(frozen=True)
class _Ctx:
    lines: tuple[str, ...]
    pack: FontPack
    accent: RGB
    key_words: frozenset[str]
    max_size: int | None
    gap: float
    role: str = "headline"

    @property
    def head(self) -> FontSpec:
        return self.pack.secondary if self.role == "body" else self.pack.headline

    def cap(self, default: int) -> int:
        return min(default, self.max_size) if self.max_size else default

    def is_key(self, li: int, wi: int) -> bool:
        if not self.key_words:
            return li == len(self.lines) - 1
        word = self.lines[li].split(" ")[wi]
        return word.strip(".,!?;:\"'()").casefold() in self.key_words

    def lines_block(self, ink_of: InkOf, size: int, split: str = "line") -> Image.Image:
        return _stack(place_lines(self.lines, ink_of, size, 0, self.gap, cx=0, split=split))


def _luma(rgb: RGB) -> float:
    return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]


def _on_paper(rgb: RGB) -> RGB:
    """The accent as text colour on a light card: a light accent is darkened until it reads."""
    if _luma(rgb) <= 150:
        return rgb
    return (round(rgb[0] * 0.55), round(rgb[1] * 0.55), round(rgb[2] * 0.55))


def _outline(c: _Ctx, fill: RGB = WHITE, stroke_col: RGB = DARK) -> Ink:
    return Ink(
        c.head, fill=fill, stroke=8, stroke_col=stroke_col, shadow=Shadow(0, 8, 10, 0.5, DARK)
    )


# ---- the twelve looks -----------------------------------------------------------------------
def _look_1(c: _Ctx) -> Image.Image:  # thick outline
    ink = _outline(c)
    return c.lines_block(lambda li, wi: ink, fit_size(c.lines, ink, MAX_W, c.cap(150)))


def _look_2(c: _Ctx) -> Image.Image:  # key word in the accent colour
    ink = _outline(c)
    # A dark accent (brown) gets a cream ring so it still reads on a dark picture.
    key = replace(ink, fill=c.accent, stroke_col=CREAM if _luma(c.accent) < 110 else DARK)
    size = fit_size(c.lines, ink, MAX_W, c.cap(150))
    return c.lines_block(lambda li, wi: key if c.is_key(li, wi) else ink, size)


def _look_3(c: _Ctx) -> Image.Image:  # pill label under the lines
    ink = _outline(c)
    pill_ink = Ink(c.head, fill=CREAM, shadow=Shadow(0, 3, 4, 0.45, DARK))
    size = fit_size(c.lines, ink, MAX_W - 120, c.cap(128))
    gap = max(c.gap, 1.5)
    head, last = c.lines[:-1], c.lines[-1]
    parts = place_lines(head, lambda li, wi: ink, size, 0, gap, cx=0) if head else []
    run = render_run(last, pill_ink, size)
    pill_h = int(size * 1.3)
    pill_w = int(run.adv) + 2 * int(size * 0.42)
    pill = rrect(
        pill_w, pill_h, pill_h // 2, None, grad=((140, 92, 78), (94, 58, 48)), outline=WHITE,
        ow=5, gloss=True,
    )  # fmt: skip
    shaped, mg = with_shadow(pill, 0, 8, 10, 0.55, DARK)
    base = len(head) * size * gap
    py = base - 0.36 * size - pill_h / 2
    parts.append(Placed(shaped, -pill_w / 2 - mg, py - mg, len(head), 0, "pill"))
    parts.append(Placed(run.img, -run.adv / 2 - run.ox, base - run.base, len(head), 1, last))
    return _stack(parts)


def _look_4(c: _Ctx) -> Image.Image:  # gradient
    ink = Ink(
        c.head, grad=((255, 236, 170), (235, 150, 60)), stroke=8, stroke_col=DARK,
        shadow=Shadow(0, 8, 10, 0.5, DARK),
    )  # fmt: skip
    return c.lines_block(lambda li, wi: ink, fit_size(c.lines, ink, MAX_W, c.cap(128)))


def _look_5(c: _Ctx) -> Image.Image:  # glow
    ink = Ink(
        c.head, fill=(255, 247, 228), stroke=2, stroke_col=(255, 178, 70),
        glow=(
            Glow(7, (255, 150, 30), 0.95),
            Glow(22, (255, 92, 12), 0.8),
            Glow(50, (255, 56, 0), 0.5),
        ),
    )  # fmt: skip
    return c.lines_block(lambda li, wi: ink, fit_size(c.lines, ink, MAX_W, c.cap(140)))


def _look_6(c: _Ctx) -> Image.Image:  # 3D extrude
    ink = Ink(
        c.head, grad=((255, 250, 180), (255, 198, 40)), stroke=5, stroke_col=DARK,
        extrude=Extrude(16, 0.9, 1.35, (214, 110, 30), (88, 48, 30)),
        shadow=Shadow(8, 14, 14, 0.5, DARK),
    )  # fmt: skip
    return c.lines_block(lambda li, wi: ink, fit_size(c.lines, ink, MAX_W, c.cap(140)))


def _look_7(c: _Ctx) -> Image.Image:  # sticker: a light card with dark text, tilted 4 degrees
    ink = Ink(c.head, fill=DARK)
    key_ink = replace(ink, fill=_on_paper(c.accent))
    size = fit_size(c.lines, ink, MAX_W - 150, c.cap(112))
    runs = [
        render_run(t, key_ink if i == len(c.lines) - 1 else ink, size)
        for i, t in enumerate(c.lines)
    ]
    line_h = int(size * 1.12)
    pad_x, pad_y = int(size * 0.5), int(size * 0.34)
    card_w = int(max(r.adv for r in runs)) + 2 * pad_x
    card_h = int(line_h * (len(c.lines) - 1) + size * 0.95) + 2 * pad_y
    card = rrect(
        card_w, card_h, int(size * 0.34), None, grad=((255, 255, 255), (250, 244, 232)),
        outline=WHITE, ow=2,
    )  # fmt: skip
    for i, r in enumerate(runs):
        layer = Image.new("RGBA", card.size, (0, 0, 0, 0))
        x = round((card_w - r.adv) / 2 - r.ox)
        y = round(pad_y + size * 0.78 + i * line_h - r.base)
        layer.paste(r.img, (x, y))
        card.alpha_composite(layer)
    upright, _ = with_shadow(_pad_to(card, int(size * 0.6)), 0, 12, 14, 0.55, DARK)
    return _rotate(upright, 4)


def _pad_to(img: Image.Image, margin: int) -> Image.Image:
    canvas = Image.new("RGBA", (img.width + 2 * margin, img.height + 2 * margin), (0, 0, 0, 0))
    canvas.alpha_composite(img, (margin, margin))
    return canvas


# ---- torn paper (15) -------------------------------------------------------------------------
PAPER_MARGIN = 16  # transparent room around the sheet (before the teeth)
PAPER_TOOTH = 9  # how far the torn edge strays from its line (px)
PAPER_PAD = 0.5  # room above and below the text, in cap heights (T11-polish; was about 0.2)


@dataclass(frozen=True)
class PaperLayout:
    """Where the text sits on a torn sheet (px, canvas of the unturned sheet). `body_top` and
    `body_bottom` are the edges of the smooth part: no tooth of the torn edge goes inside them."""

    width: int
    height: int
    body_top: float
    body_bottom: float
    ink_top: float  # the highest mark of the first line
    ink_bottom: float  # the lowest tail of the last line
    baselines: tuple[float, ...]
    cap_h: float


def paper_layout(lines: Sequence[str], font: FontSpec, size: float, width: int) -> PaperLayout:
    """The sheet around `lines`: the text block is centred in the smooth body, with at least half
    a cap height of paper above its highest mark and below its lowest tail."""
    lh = size * 1.18
    cap = cap_height(font, size)
    pad = PAPER_PAD * cap
    top_first = ink_span(lines[0], font, size)[0]
    bottom_last = ink_span(lines[-1], font, size)[1]
    body_top = float(PAPER_MARGIN + PAPER_TOOTH)
    ink_top = body_top + pad
    first = ink_top - top_first
    baselines = tuple(first + i * lh for i in range(len(lines)))
    height = math.ceil(baselines[-1] + bottom_last + pad) + PAPER_TOOTH + PAPER_MARGIN
    return PaperLayout(
        width,
        height,
        body_top,
        float(height - PAPER_MARGIN - PAPER_TOOTH),
        ink_top,
        baselines[-1] + bottom_last,
        baselines,
        cap,
    )


def torn_paper_sheet(
    lines: Sequence[str], font: FontSpec, accent: RGB, size: float
) -> tuple[Image.Image, PaperLayout]:
    """The unturned sheet (no shadow): torn paper with a marker stripe behind the last line."""
    ink = Ink(font, fill=DARK)
    runs = [render_run(t, ink, size) for t in lines]
    sw = int(max(r.adv for r in runs)) + 130
    lay = paper_layout(lines, font, size, sw)
    sh = lay.height
    s = 2
    top = _torn_edge(sw, PAPER_TOOTH, 11)
    bot = _torn_edge(sw, PAPER_TOOTH, 23)
    poly = [(i * 7 * s, (PAPER_MARGIN + top[i]) * s) for i in range(len(top))] + [
        (i * 7 * s, (sh - PAPER_MARGIN + bot[i]) * s) for i in reversed(range(len(bot)))
    ]
    big = Image.new("L", (sw * s, sh * s), 0)
    ImageDraw.Draw(big).polygon(poly, fill=255)
    mask = big.resize((sw, sh), Image.Resampling.LANCZOS)
    fibre = mask.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(1.0))
    tex = _noise(sw, sh, 3, 1, 225, 255)
    paper = Image.merge(
        "RGBA",
        (
            tex,
            ImageChops.multiply(tex, Image.new("L", (sw, sh), 245)),
            ImageChops.multiply(tex, Image.new("L", (sw, sh), 226)),
            fibre,
        ),
    )
    core = Image.new("RGBA", (sw, sh), (252, 248, 238, 0))
    core.putalpha(mask)
    paper.alpha_composite(core)
    last = runs[-1]
    stripe = rrect(int(last.adv) + 24, int(size * 0.55), 12, accent)
    paper.alpha_composite(
        stripe, (round((sw - last.adv) / 2 - 12), round(lay.baselines[-1] - size * 0.62))
    )
    for r, yb in zip(runs, lay.baselines, strict=True):
        paper.alpha_composite(r.img, (round((sw - r.adv) / 2 - r.ox), round(yb - r.base)))
    return paper, lay


def _look_15(c: _Ctx) -> Image.Image:  # torn paper with a marker stripe behind the last line
    ink = Ink(c.head, fill=DARK)
    size = fit_size(c.lines, ink, MAX_W - 160, c.cap(128))
    paper, _ = torn_paper_sheet(c.lines, c.head, c.accent, size)
    shaped, _ = with_shadow(_rotate(paper, 2.2), 0, 10, 10, 0.5, DARK)
    return shaped


def _look_19(c: _Ctx) -> Image.Image:  # hollow letters on a translucent dark backing
    ink = Ink(c.head, fill=WHITE)
    size = fit_size(c.lines, ink, MAX_W - 20 - 40, c.cap(140))
    ring = max(4, round(size * 0.05))
    parts: list[Placed] = []
    for li, text in enumerate(c.lines):
        run = hollow_run(text, ink, size, ring, WHITE, DARK, 0.35, Shadow(0, 6, 8, 0.5, DARK))
        parts.append(
            Placed(run.img, -run.adv / 2 - run.ox, li * size * 1.25 - run.base, li, 0, text)
        )
    return _stack(parts)


def _look_21(c: _Ctx) -> Image.Image:  # neon sign, lit
    pink = (255, 70, 140)
    glow = (Glow(6, pink, 0.95), Glow(20, (255, 40, 110), 0.8), Glow(46, (230, 20, 90), 0.55))
    sizing = Ink(c.head, stroke=8, glow=glow)
    size = fit_size(c.lines, sizing, MAX_W - 40, c.cap(130))
    ink = Ink(c.head)
    parts = []
    for li, text in enumerate(c.lines):
        run = ring_run(text, ink, size, 8, (255, 232, 240), glow)
        parts.append(
            Placed(run.img, -run.adv / 2 - run.ox, li * size * 1.1 - run.base, li, 0, text)
        )
    return _stack(parts)


# ---- red stamp (22) ---------------------------------------------------------------------------
STAMP_PAD_Y = 0.4  # room above and below the text inside the frame, in cap heights
STAMP_PAD_X = 0.6  # ... left and right


@dataclass(frozen=True)
class StampLayout:
    """The flat frame of the stamp around its text (px, canvas of the unturned stamp)."""

    width: int
    height: int
    frame_w: int  # the outer ring
    ink_left: float
    ink_right: float
    ink_top: float  # the highest mark of the first line
    ink_bottom: float  # the lowest tail of the last line
    inner_left: float  # the inside edge of the inner ring: what the padding is measured from
    inner_right: float
    inner_top: float
    inner_bottom: float
    baselines: tuple[float, ...]
    gap: int
    inner_w: int
    stroke: int


def stamp_layout(lines: Sequence[str], font: FontSpec, size: float) -> StampLayout:
    """A flat rectangle that hugs the text: 0.4 cap heights above and below it, 0.6 at the sides."""
    cap = cap_height(font, size)
    stroke = max(2, round(size * 0.025))
    frame = max(10, round(size * 0.13))
    gap = max(3, round(size * 0.04))
    inner = max(4, round(size * 0.045))
    rim = frame + gap + inner
    lh = size * 1.08
    top_first = ink_span(lines[0], font, size)[0] - stroke
    bottom_last = ink_span(lines[-1], font, size)[1] + stroke
    face = _face_at(font, size)
    text_w = max(float(face.getlength(t)) for t in lines) + 2 * stroke
    width = math.ceil(text_w + 2 * STAMP_PAD_X * cap + 2 * rim)
    ink_top = rim + STAMP_PAD_Y * cap
    first = ink_top - top_first
    baselines = tuple(first + i * lh for i in range(len(lines)))
    ink_bottom = baselines[-1] + bottom_last
    height = math.ceil(ink_bottom + STAMP_PAD_Y * cap + rim)
    return StampLayout(
        width, height, frame, width / 2 - text_w / 2, width / 2 + text_w / 2, ink_top, ink_bottom,
        float(rim), float(width - rim), float(rim), float(height - rim), baselines, gap, inner,
        stroke,
    )  # fmt: skip


def stamp_sheet(
    lines: Sequence[str], font: FontSpec, size: float
) -> tuple[Image.Image, StampLayout]:
    """The unturned stamp: a double frame and the text in worn vermilion ink, over a faint cream."""
    lay = stamp_layout(lines, font, size)
    sw, sh, s = lay.width, lay.height, 3
    red = STAMP_RED
    frame = Image.new("RGBA", (sw * s, sh * s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)
    f, g, i = lay.frame_w, lay.gap, lay.inner_w
    draw.rounded_rectangle((0, 0, sw * s - 1, sh * s - 1), 12 * s, outline=(*red, 255), width=f * s)
    o = (f + g) * s
    draw.rounded_rectangle(
        (o, o, sw * s - 1 - o, sh * s - 1 - o), 7 * s, outline=(*red, 255), width=i * s
    )
    img = frame.resize((sw, sh), Image.Resampling.LANCZOS)
    ink = Ink(font, fill=red, stroke=lay.stroke, stroke_col=red)
    for text, base in zip(lines, lay.baselines, strict=True):
        r = render_run(text, ink, size)
        img.alpha_composite(r.img, (round(sw / 2 - r.adv / 2 - r.ox), round(base - r.base)))
    alpha = img.getchannel("A")
    n1 = _noise(sw, sh, 31, 1, 0, 255).point(lambda v: 0 if v < 20 else 255)
    n2 = _noise(sw, sh, 32, 4, 0, 255).filter(ImageFilter.GaussianBlur(1.2))
    n2 = n2.point(lambda v: 0 if v < 36 else 255)
    worn = ImageChops.multiply(ImageChops.multiply(alpha, n1), n2)
    bleed = alpha.filter(ImageFilter.GaussianBlur(2.5)).point(lambda v: int(v * 0.35))
    stamp = Image.new("RGBA", (sw, sh), (*red, 0))
    stamp.putalpha(ImageChops.lighter(worn, ImageChops.multiply(bleed, n1)))
    # a very faint cream inside the inner ring, so that the red text reads on a dark picture
    inside = Image.new("L", (sw * s, sh * s), 0)
    ImageDraw.Draw(inside).rounded_rectangle(
        (o + i * s, o + i * s, sw * s - 1 - o - i * s, sh * s - 1 - o - i * s), 4 * s, fill=55
    )
    out = _tint(inside.resize((sw, sh), Image.Resampling.LANCZOS), STAMP_CREAM)
    out.alpha_composite(stamp)
    return out, lay


def _look_22(c: _Ctx) -> Image.Image:  # red stamp with a worn ink texture, tilted 7 degrees
    size = c.cap(132)
    while size > MIN_SIZE and stamp_layout(c.lines, c.head, size).width > MAX_W - 60:
        size -= 2
    sheet, _ = stamp_sheet(c.lines, c.head, size)
    return _rotate(sheet, 7)


def _look_24(c: _Ctx) -> Image.Image:  # retro: stacked offset colour layers
    cream = (252, 238, 205)
    ink = Ink(c.head, fill=cream, stroke=7, stroke_col=DARK)
    size = fit_size(c.lines, ink, MAX_W - 100, c.cap(130))
    layers = (((46, 118, 114), 0.415), ((214, 78, 38), 0.28), ((240, 160, 38), 0.14))
    parts: list[Placed] = []
    for li, text in enumerate(c.lines):
        base_y = li * size * 1.3  # room for the offset layers of the line above
        for col, rel in layers:
            run = render_run(text, replace(ink, fill=col), size)
            off = round(size * rel)
            parts.append(
                Placed(run.img, -run.adv / 2 - run.ox + off, base_y - run.base + off, li, 0, text)
            )
        run = render_run(text, ink, size)
        parts.append(Placed(run.img, -run.adv / 2 - run.ox, base_y - run.base, li, 1, text))
    return _stack(parts)


_LOOK_DRAWERS: dict[str, Callable[[_Ctx], Image.Image]] = {
    "1": _look_1,
    "2": _look_2,
    "3": _look_3,
    "4": _look_4,
    "5": _look_5,
    "6": _look_6,
    "7": _look_7,
    "15": _look_15,
    "19": _look_19,
    "21": _look_21,
    "22": _look_22,
    "24": _look_24,
}


def line_gap(pack_id: str) -> float:
    return LINE_GAP.get(pack_id, DEFAULT_LINE_GAP)


def _ctx_of(request: LookRequest) -> _Ctx:
    return _Ctx(
        lines=request.lines,
        pack=FONT_PACKS[request.pack],
        accent=ACCENT_RGB[request.accent],
        key_words=frozenset(w.casefold() for w in request.key_words),
        max_size=request.max_size,
        gap=line_gap(request.pack) if request.role == "headline" else DEFAULT_LINE_GAP,
        role=request.role,
    )


def render_look(request: LookRequest) -> Image.Image:
    """Draw a look (RGBA, cropped to its ink, shadow and glow). Not cached."""
    request.validate()
    ctx = _ctx_of(request)
    drawer = _LOOK_DRAWERS.get(request.look)
    if drawer is None:  # a T11e look: its drawings live in text_looks_more
        from vian_studio.rendering.text_looks_more import MORE_DRAWERS  # local: it imports us

        drawer = MORE_DRAWERS[request.look]
    return drawer(ctx)


def _encode(key: str, img: Image.Image) -> LookPng:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=False, compress_level=6)
    return LookPng(key, buf.getvalue(), img.width, img.height)


@lru_cache(maxsize=64)
def look_png(request: LookRequest) -> LookPng:
    """The PNG of a look, cached by request (request.key holds LOOKS_VERSION)."""
    return _encode(request.key, render_look(request))


@lru_cache(maxsize=64)
def turned_look_png(request: LookRequest, degrees: float) -> LookPng:
    """The look turned `degrees` clockwise (a placement's rotation; positive = clockwise, as a CSS
    `rotate` and ffmpeg's `rotate` filter), on a canvas grown to hold it (transparent corners),
    about its centre. Turned once here with 3x supersampling (`_rotate`), so the filter graph
    never resamples the text per frame. 0 degrees: `look_png` itself. The key is the request's key
    and the turn."""
    if degrees == 0:
        return look_png(request)
    flat = Image.open(io.BytesIO(look_png(request).png))
    flat.load()
    key = hashlib.sha256(f"{request.key}:turn:{degrees:.3f}".encode()).hexdigest()
    return _encode(key, _rotate(flat.convert("RGBA"), -degrees))
