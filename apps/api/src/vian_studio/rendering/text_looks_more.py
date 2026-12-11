"""The other text looks (T11e): the designs of the text spike that need a motion of their own, plus
the two labels. Same rules as `text_looks`: one transparent PNG of the resting text (Pillow, fixed
seeds, no ffmpeg), the motion belongs to the filter graph (`look_motion`).

8 handwriting, 9 word by word, 10 letter by letter, 11 wipe + underline, 13 stamp, 14 chalkboard,
16b gold-rule tag, 16c round badge, 17 speech bubble, 20 gold foil, 23 order slip, 25 handwriting
that writes itself, 27 word flip, 28 split slide, 29 elastic, 30 count up, 31 light sweep.

Looks 9, 10, 27 and 30 move piece by piece: `look_pieces` gives the words, letters or parts as
separate pictures, placed on the one picture (`render_look`) that holds them all.

Differences from the spike, all on purpose:
- every font comes from the font pack; the handwriting looks (8, 25) use Playwrite VN (the p4
  headline font) in whatever pack the video wears, as the spike's script fonts are not shipped;
- no invented text: the speech bubble (17) has no viewer name or avatar, and the order slip (23)
  prints the overlay's own lines, not made-up dishes;
- looks 9, 27 take their key words like look 2 (`key_words`, else the last line);
- look 30 needs a number to start the text (a "3" in "3 món phải thử"); without one it is not drawn.
"""

import hashlib
import math
import random
import re
import zlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from vian_studio.rendering.font_packs import FONT_PACKS
from vian_studio.rendering.text_looks import (
    CREAM,
    DARK,
    MAX_W,
    RGB,
    WHITE,
    Ink,
    LookRequest,
    Placed,
    Run,
    Shadow,
    _Ctx,
    _ctx_of,
    _encode,
    _look_1,
    _look_7,
    _luma,
    _noise,
    _on_paper,
    _outline,
    _pad_to,
    _rotate,
    _stack,
    _stack_spots,
    _tint,
    adv_of,
    fit_size,
    place_lines,
    render_run,
    rrect,
    with_shadow,
)

NUMBER_AT_START = re.compile(r"^(\d{1,2})(?:\s+(.*))?$")
CHALK: RGB = (246, 246, 238)
GOLD_RULE: RGB = (212, 168, 83)
HAND_PACK = "p4"  # the pack whose headline font is the handwriting (Playwrite VN)


def _script_font(c: _Ctx) -> Ink:
    """Ink of the handwriting font, whatever pack the video wears."""
    return Ink(FONT_PACKS[HAND_PACK].headline)


def number_of(lines: Sequence[str]) -> tuple[int, str] | None:
    """(the number the text starts with, the rest of its first line), or None: look 30 counts to
    a number that the text itself names."""
    found = NUMBER_AT_START.match(lines[0].strip())
    if found is None:
        return None
    return int(found.group(1)), (found.group(2) or "").strip()


# ---- looks that rest like an older one ---------------------------------------------------------
def _grad_ink(c: _Ctx) -> Ink:  # the spike's orange gradient (10, 31)
    return Ink(
        c.head, grad=((255, 242, 120), (255, 112, 16)), stroke=9, stroke_col=DARK,
        shadow=Shadow(0, 9, 10, 0.58, DARK),
    )  # fmt: skip


def _word_parts(c: _Ctx) -> list[Placed]:  # 9, 27: one picture per word, key words in the accent
    ink = _outline(c)
    key = replace(ink, fill=c.accent, stroke_col=CREAM if _luma(c.accent) < 110 else DARK)
    size = fit_size(c.lines, ink, MAX_W, c.cap(140))
    return place_lines(
        c.lines, lambda li, wi: key if c.is_key(li, wi) else ink, size, 0, c.gap, cx=0, split="word"
    )


def _char_parts(c: _Ctx) -> list[Placed]:  # 10: one picture per letter
    ink = _grad_ink(c)
    size = fit_size(c.lines, ink, MAX_W, c.cap(140))
    return place_lines(c.lines, lambda li, wi: ink, size, 0, c.gap, cx=0, split="char")


def _look_9(c: _Ctx) -> Image.Image:
    return _stack(_word_parts(c))


def _look_10(c: _Ctx) -> Image.Image:
    return _stack(_char_parts(c))


def _look_13(c: _Ctx) -> Image.Image:  # stamp: the sticker (7) that lands with a thump
    return _look_7(c)


def _look_28(c: _Ctx) -> Image.Image:  # split slide: thick outline (1)
    return _look_1(c)


def _look_29(c: _Ctx) -> Image.Image:  # elastic: thick outline (1)
    return _look_1(c)


def _look_27(c: _Ctx) -> Image.Image:  # word flip: the words of look 9
    return _stack(_word_parts(c))


def _look_31(c: _Ctx) -> Image.Image:  # light sweep: the orange gradient
    ink = _grad_ink(c)
    size = fit_size(c.lines, ink, MAX_W, c.cap(136))
    return c.lines_block(lambda li, wi: ink, size)


# ---- 8 handwriting -----------------------------------------------------------------------------
def _look_8(c: _Ctx) -> Image.Image:
    ink = _outline(c)
    script = replace(
        _script_font(c), grad=((255, 236, 120), (255, 150, 30)), stroke=7, stroke_col=DARK,
        shadow=Shadow(0, 8, 8, 0.55, DARK),
    )  # fmt: skip
    head, last = c.lines[:-1], c.lines[-1]
    size_s = fit_size([last], script, MAX_W - 100, c.cap(150))
    parts: list[Placed] = []
    base = 0.0
    if head:
        size_h = fit_size(head, ink, MAX_W, min(c.cap(120), size_s))
        parts += place_lines(head, lambda li, wi: ink, size_h, 0, c.gap, cx=0)
        base = (len(head) - 1) * size_h * c.gap + size_h * 0.25
    run = render_run(last, script, size_s)
    turned = _rotate(run.img, 5)
    centre_y = base + size_s * (0.62 if head else 0.0)
    parts.append(
        Placed(turned, -turned.width / 2, centre_y - turned.height / 2, len(head), 0, last)
    )
    return _stack(parts)


# ---- 11 wipe + underline -----------------------------------------------------------------------
def _look_11(c: _Ctx) -> Image.Image:
    ink = _outline(c)
    size = fit_size(c.lines, ink, MAX_W, c.cap(140))
    parts = place_lines(c.lines, lambda li, wi: ink, size, 0, c.gap, cx=0)
    width = max(8, int(adv_of(c.lines[-1], ink, size) * 0.78))
    bar = rrect(width, 22, 11, None, grad=((255, 206, 60), (255, 120, 26)))
    shaped, mg = with_shadow(bar, 0, 4, 5, 0.5, DARK)
    top = (len(c.lines) - 1) * size * c.gap + size * 0.27
    parts.append(Placed(shaped, -width / 2 - mg, top - mg, len(c.lines) - 1, 99, "underline"))
    return _stack(parts)


# ---- 14 chalkboard -----------------------------------------------------------------------------
def _chalk(img: Image.Image, seed: int) -> Image.Image:
    """Chalk dust: grain and rough edges taken out of the letters' alpha, a faint halo."""
    alpha = img.getchannel("A")
    grain = _noise(*img.size, seed, 1, 0, 255).point(lambda v: 255 if v > 70 else 120)
    rough = _noise(*img.size, seed + 1, 3, 0, 255).filter(ImageFilter.GaussianBlur(0.6))
    rough = rough.point(lambda v: 255 if v > 38 else 140)
    alpha = ImageChops.multiply(ImageChops.multiply(alpha, grain), rough)
    dust = alpha.filter(ImageFilter.GaussianBlur(4)).point(lambda v: int(v * 0.35))
    out = Image.new("RGBA", img.size, (*CHALK, 0))
    out.putalpha(ImageChops.lighter(alpha, dust))
    return out


def _wobble(points: list[tuple[float, float]], amp: float, seed: int) -> list[tuple[float, float]]:
    rnd = random.Random(seed)
    phase = [rnd.uniform(0, 6.28) for _ in range(2)]
    count = len(points)
    return [
        (
            x + amp * math.sin(i / max(1, count - 1) * 9 + phase[0]),
            y + amp * math.sin(i / max(1, count - 1) * 7 + phase[1]),
        )
        for i, (x, y) in enumerate(points)
    ]


def _look_14(c: _Ctx) -> Image.Image:
    chalk = Ink(c.head, fill=CHALK, stroke=2, stroke_col=CHALK)
    title = c.lines[0]
    subs = c.lines[1:]
    inner_max = MAX_W - 44 - 120  # the card is as wide as its text needs, up to the safe width
    size_t = fit_size([title], chalk, inner_max, c.cap(150))
    size_s = fit_size(subs, chalk, inner_max, min(c.cap(74), max(48, size_t - 20))) if subs else 0
    widest = max([adv_of(title, chalk, size_t), *(adv_of(t, chalk, size_s) for t in subs)])
    card_w = min(MAX_W, max(520, int(widest) + 44 + 120))
    pad_top, pad_bottom = 70, 70
    title_h = int(size_t * 1.45)
    sub_h = int(size_s * 1.25)
    card_h = pad_top + title_h + (30 + sub_h * len(subs) if subs else 0) + pad_bottom
    card_h = max(card_h, 280)
    frame = rrect(card_w, card_h, 26, (142, 100, 62))
    grain = ImageChops.multiply(
        _noise(card_w, card_h, 5, 3, 0, 255).point(lambda v: v // 5), frame.getchannel("A")
    )
    frame.alpha_composite(_tint(grain, (60, 34, 14)))
    slate = rrect(card_w - 44, card_h - 44, 14, None, grad=((44, 58, 52), (30, 40, 36)))
    mask = slate.getchannel("A")
    specks = _noise(card_w - 44, card_h - 44, 7, 2, 0, 255).point(lambda v: 22 if v > 235 else 0)
    slate.alpha_composite(_tint(ImageChops.multiply(specks, mask), WHITE))
    smudge = _noise(card_w - 44, card_h - 44, 9, 90, 0, 255).filter(ImageFilter.GaussianBlur(14))
    slate.alpha_composite(
        _tint(ImageChops.multiply(smudge.point(lambda v: int(v * 0.12)), mask), (230, 235, 230))
    )
    frame.alpha_composite(slate, (22, 22))
    run = render_run(title, chalk, size_t)
    base_t = pad_top + size_t * 0.95
    frame.alpha_composite(
        _chalk(run.img, 40),
        (round((card_w - run.adv) / 2 - run.ox), round(base_t - run.base)),
    )
    # a chalk line under the title, a little crooked
    line_w = int(run.adv)
    points = _wobble([(x, 0.0) for x in range(0, line_w + 1, max(1, line_w // 40))], 2.5, 3)
    layer = Image.new("L", (line_w * 3 + 60, 60), 0)
    draw = ImageDraw.Draw(layer)
    draw.line([(x * 3 + 30, y * 3 + 30) for x, y in points], fill=255, width=21, joint="curve")
    layer = layer.resize((line_w + 20, 20), Image.Resampling.LANCZOS)
    rule = _chalk(_tint(layer, CHALK), 77)
    frame.alpha_composite(rule, (round((card_w - line_w) / 2 - 10), round(base_t + size_t * 0.14)))
    for i, text in enumerate(subs):
        sub = render_run(text, chalk, size_s)
        base_s = pad_top + title_h + 30 + sub_h * i + size_s * 0.75
        frame.alpha_composite(
            _chalk(sub.img, 50 + i),
            (round((card_w - sub.adv) / 2 - sub.ox), round(base_s - sub.base)),
        )
    shaped, _ = with_shadow(frame, 0, 12, 14, 0.6, DARK)
    return shaped


# ---- 16b gold-rule tag --------------------------------------------------------------------------
def _look_16b(c: _Ctx) -> Image.Image:
    text = c.lines[0].upper()
    sub_text = " ".join(c.lines[1:]).upper()
    ink = Ink(c.head, fill=CREAM, shadow=Shadow(0, 3, 8, 0.7, DARK), track=0.2)
    size = fit_size([text], ink, 620, c.cap(110))
    run = render_run(text, ink, size)
    rule_w = int(run.adv * 0.92) + 40
    top_y, bot_y = -size * 0.92, size * 0.62
    parts: list[Placed] = []
    sub = None
    if sub_text:
        sub_ink = Ink(
            c.pack.secondary, fill=(232, 192, 112), shadow=Shadow(0, 2, 5, 0.9, DARK), track=0.2
        )
        sub = render_run(sub_text, sub_ink, fit_size([sub_text], sub_ink, 620, 50, 40))
    panel_w = max(rule_w, int(sub.adv) if sub else 0) + 140
    panel_top, panel_bottom = top_y - 70, bot_y + (130 if sub else 60)
    panel_h = int(panel_bottom - panel_top)
    soft = Image.new("L", (panel_w + 120, panel_h + 120), 0)
    ImageDraw.Draw(soft).rounded_rectangle((60, 60, panel_w + 60, panel_h + 60), 40, fill=170)
    soft = soft.filter(ImageFilter.GaussianBlur(24))
    scrim = _tint(soft, DARK)
    parts.append(Placed(scrim, -(panel_w + 120) / 2, panel_top - 60, 0, 0, "scrim"))
    for y in (top_y, bot_y):
        rule = rrect(rule_w, 3, 1, GOLD_RULE)
        parts.append(Placed(rule, -rule_w / 2, y, 0, 1, "rule"))
    diamond = Image.new("RGBA", (88, 88), (0, 0, 0, 0))
    ImageDraw.Draw(diamond).polygon([(44, 0), (88, 44), (44, 88), (0, 44)], fill=(*GOLD_RULE, 255))
    parts.append(
        Placed(diamond.resize((22, 22), Image.Resampling.LANCZOS), -11, top_y - 9, 0, 2, "d")
    )
    parts.append(Placed(run.img, -run.adv / 2 - run.ox, -run.base + 0.0, 0, 3, text))
    if sub is not None:
        parts.append(Placed(sub.img, -sub.adv / 2 - sub.ox, bot_y + 70 - sub.base, 1, 0, sub_text))
    return _stack(parts)


# ---- 16c round badge ---------------------------------------------------------------------------
def _star(size: int, rgb: RGB) -> Image.Image:
    s = 4
    img = Image.new("RGBA", (size * s, size * s), (0, 0, 0, 0))
    centre, reach = size * s / 2, size * s / 2 * 0.96
    points = []
    for i in range(10):
        radius = reach if i % 2 == 0 else reach * 0.45
        angle = -math.pi / 2 + i * math.pi / 5
        points.append((centre + radius * math.cos(angle), centre + radius * math.sin(angle)))
    ImageDraw.Draw(img).polygon(points, fill=(*rgb, 255))
    return img.resize((size, size), Image.Resampling.LANCZOS)


def _look_16c(c: _Ctx) -> Image.Image:
    text = " ".join(c.lines)
    ink = Ink(c.head, fill=(255, 252, 244), shadow=Shadow(0, 4, 4, 0.35, (120, 30, 10)))
    star = 62
    size = fit_size([text], ink, MAX_W - 120 - star - 24 - 112, c.cap(150))
    run = render_run(text, ink, size)
    pad_x, height = 56, int(size * 1.42)
    width = int(run.adv) + star + 24 + 2 * pad_x
    badge = rrect(
        width, height, height // 2, None, grad=((255, 176, 70), (240, 94, 52)),
        outline=(255, 244, 226), ow=5, gloss=True,
    )  # fmt: skip
    badge.alpha_composite(_star(star, (255, 248, 226)), (pad_x, height // 2 - star // 2))
    badge.alpha_composite(
        run.img,
        (round(pad_x + star + 24 - run.ox), round(height / 2 + 0.36 * size - run.base)),
    )
    shaped, mg = with_shadow(badge, 0, 12, 14, 0.45, (110, 30, 10))
    twinkle = _star(34, (255, 236, 170))
    parts = [
        Placed(shaped, -shaped.width / 2, 0, 0, 0, text),
        Placed(twinkle, width / 2 - 40 - 17, -22, 0, 1, "star"),
    ]
    return _stack(parts)


# ---- 17 speech bubble --------------------------------------------------------------------------
def _look_17(c: _Ctx) -> Image.Image:
    ink = Ink(c.head, fill=(24, 24, 28))
    key = replace(ink, fill=_on_paper(c.accent))
    size = fit_size(c.lines, ink, MAX_W - 2 * 56 - 100, c.cap(84))
    runs = [
        render_run(
            t, key if c.key_words and any(w in c.key_words for w in _words(t)) else ink, size
        )
        for t in c.lines
    ]
    pad_x, pad_y = 56, int(size * 0.5)
    line_h = int(size * 1.15)
    width = int(max(r.adv for r in runs)) + 2 * pad_x
    height = int(line_h * (len(runs) - 1) + size * 0.95) + 2 * pad_y
    s = 3
    bubble = rrect(width, height, 44, (255, 255, 255))
    for i, run in enumerate(runs):
        bubble.alpha_composite(
            run.img,
            (
                round((width - run.adv) / 2 - run.ox),
                round(pad_y + size * 0.78 + i * line_h - run.base),
            ),
        )
    tail = Image.new("RGBA", (60 * s, 40 * s), (0, 0, 0, 0))
    ImageDraw.Draw(tail).polygon([(0, 0), (60 * s, 0), (6 * s, 40 * s)], fill=(255, 255, 255, 255))
    canvas = Image.new("RGBA", (width, height + 34), (0, 0, 0, 0))
    canvas.alpha_composite(bubble, (0, 0))
    canvas.alpha_composite(tail.resize((60, 40), Image.Resampling.LANCZOS), (50, height - 8))
    shaped, _ = with_shadow(_pad_to(canvas, 4), 0, 8, 10, 0.4, DARK)
    return shaped


def _words(text: str) -> list[str]:
    return [w.strip(".,!?;:\"'()").casefold() for w in text.split(" ")]


# ---- 20 gold foil ------------------------------------------------------------------------------
GOLD_STOPS: tuple[RGB, ...] = (
    (255, 248, 205),
    (244, 200, 92),
    (255, 238, 160),
    (196, 138, 40),
    (250, 218, 120),
    (212, 158, 56),
)


def _look_20(c: _Ctx) -> Image.Image:
    ink = Ink(
        c.head, grad=GOLD_STOPS, stroke=4, stroke_col=(70, 38, 6),
        shadow=Shadow(0, 8, 10, 0.6, (20, 8, 0)), bevel=True, track=0.04,
    )  # fmt: skip
    size = fit_size(c.lines, ink, MAX_W, c.cap(112))
    return _stack(place_lines(c.lines, lambda li, wi: ink, size, 0, max(c.gap, 1.25), cx=0))


# ---- 23 order slip -----------------------------------------------------------------------------
def _look_23(c: _Ctx) -> Image.Image:
    mono = Ink(c.pack.secondary, fill=(36, 32, 28))
    width = 700
    inner = width - 2 * 40
    head = c.lines[0]
    foot = c.lines[-1] if len(c.lines) >= 3 else None
    items = list(c.lines[1:-1] if foot is not None else c.lines[1:])
    size = fit_size(list(c.lines), mono, inner, c.cap(54), 44)
    line_h = int(size * 1.3)
    rows: list[tuple[str, str]] = [("c", head)]
    rows += [("rule", "")] if items else []
    rows += [("l", t) for t in items]
    if foot is not None:
        rows += [("rule", ""), ("c", foot)]
    height = len(rows) * line_h + 70
    zig, s = 14, 2
    mask = Image.new("L", (width * s, height * s), 0)
    points = [(0, zig)] + [(i, 0 if (i // 20) % 2 == 0 else zig) for i in range(0, width + 1, 20)]
    points += [(width, height - zig)]
    points += [(i, height if (i // 20) % 2 == 0 else height - zig) for i in range(width, -1, -20)]
    ImageDraw.Draw(mask).polygon([(x * s, y * s) for x, y in points], fill=255)
    mask = mask.resize((width, height), Image.Resampling.LANCZOS)
    tex = _noise(width, height, 8, 1, 236, 255)
    paper = Image.merge(
        "RGBA", (tex, tex, ImageChops.multiply(tex, Image.new("L", (width, height), 238)), mask)
    )
    for i, (kind, text) in enumerate(rows):
        top = 44 + i * line_h
        if kind == "rule":
            draw = ImageDraw.Draw(paper)
            for dash in range(40, width - 40, 26):
                draw.line(
                    [(dash, top + 30), (dash + 14, top + 30)], fill=(90, 82, 74, 255), width=4
                )
            continue
        run = render_run(text, mono, size)
        x = (width - run.adv) / 2 if kind == "c" else 40
        paper.alpha_composite(run.img, (round(x - run.ox), round(top + 0.74 * size - run.base)))
    shaped, _ = with_shadow(_rotate(paper, -2.0), 0, 12, 14, 0.5, DARK)
    return shaped


# ---- 25 handwriting that writes itself ---------------------------------------------------------
def _look_25(c: _Ctx) -> Image.Image:
    ink = replace(
        _script_font(c), fill=(255, 248, 232), stroke=5, stroke_col=DARK,
        shadow=Shadow(0, 6, 8, 0.55, DARK),
    )  # fmt: skip
    size = fit_size(c.lines, ink, MAX_W, c.cap(190))
    return _stack(place_lines(c.lines, lambda li, wi: ink, size, 0, 1.5, cx=0))


# ---- 30 count up -------------------------------------------------------------------------------
def _count_ink(c: _Ctx) -> Ink:
    return Ink(
        c.head, grad=((255, 242, 120), (255, 112, 16)), stroke=12, stroke_col=(74, 26, 4),
        shadow=Shadow(0, 10, 12, 0.6, DARK),
    )  # fmt: skip


@dataclass(frozen=True)
class _CountLayout:
    final: Placed
    texts: list[Placed]
    counters: list[Placed]  # the numbers shown before the last one, in order
    number: int


def _count_layout(c: _Ctx) -> _CountLayout:
    found = number_of(c.lines)
    if found is None:
        raise ValueError("look 30 needs a number at the start of the text")
    number, rest = found
    text_lines = [t for t in ([rest] if rest else []) + list(c.lines[1:])]
    num_ink, text_ink = _count_ink(c), _outline(c)
    digits = str(number)
    ns = min(c.cap(300), 300)
    gap = 34
    ts = fit_size(text_lines, text_ink, MAX_W, c.cap(112)) if text_lines else 0
    while True:
        num_w = adv_of(digits, num_ink, ns)
        text_w = max((adv_of(t, text_ink, ts) for t in text_lines), default=0.0)
        total = num_w + (gap + text_w if text_lines else 0)
        if total <= MAX_W - 2 * 20 or ns <= 120:
            break
        ns -= 10
        ts = max(48, ts - 4) if text_lines else 0
    if text_lines:
        ts = fit_size(text_lines, text_ink, MAX_W - num_w - gap - 20, ts, 40)
        text_w = max(adv_of(t, text_ink, ts) for t in text_lines)
        total = num_w + gap + text_w
    left = -total / 2
    base_n = 0.0
    centre_x = left + num_w / 2
    final_run = render_run(digits, num_ink, ns)
    final = Placed(
        final_run.img,
        centre_x - final_run.adv / 2 - final_run.ox,
        base_n - final_run.base,
        0,
        0,
        digits,
    )
    texts: list[Placed] = []
    block_h = (len(text_lines) - 1) * ts * 1.2
    first_base = (
        base_n - 0.36 * ns - block_h / 2 + 0.36 * ts
    )  # the text block centred on the number
    for i, line in enumerate(text_lines):
        run = render_run(line, text_ink, ts)
        x0 = left + num_w + gap
        texts.append(
            Placed(run.img, x0 - run.ox, first_base + i * ts * 1.2 - run.base, i + 1, 0, line)
        )
    counters: list[Placed] = []
    for value in range(max(0, number - 3), number):
        run = render_run(str(value), num_ink, ns)
        counters.append(
            Placed(run.img, centre_x - run.adv / 2 - run.ox, base_n - run.base, 0, 0, str(value))
        )
    return _CountLayout(final, texts, counters, number)


def _look_30(c: _Ctx) -> Image.Image:
    layout = _count_layout(c)
    return _stack([layout.final, *layout.texts])


# ---- 12 blur to sharp, 26 scramble, 18 note ------------------------------------------------------
def _look_12(c: _Ctx) -> Image.Image:  # blur to sharp: rests as the thick outline (1)
    return _look_1(c)


SCRAMBLE_FRAMES = 10  # scrambled pictures before the resting one: at most 11 small pictures in all
SCRAMBLE_FIRST_LOCK = 3  # the frame at which the first letter settles; the last settles at the end


def _scramble_parts(c: _Ctx) -> tuple[list[Placed], Ink, int]:
    ink = _outline(c)
    size = fit_size(c.lines, ink, MAX_W, c.cap(140))
    return place_lines(c.lines, lambda li, wi: ink, size, 0, c.gap, cx=0, split="char"), ink, size


def _look_26(c: _Ctx) -> Image.Image:  # scramble: rests as the letters of the outline text
    return _stack(_scramble_parts(c)[0])


def _word_pool(line: str, at: int) -> str:
    """The letters of the word of `line` that holds the letter at `at` (a letter is scrambled
    with the letters of its own word)."""
    start = line.rfind(" ", 0, at) + 1
    end = line.find(" ", at)
    return line[start : end if end >= 0 else len(line)]


def _scramble_pictures(request: LookRequest) -> list[Image.Image]:
    """The SCRAMBLE_FRAMES pictures of look 26, each as big as the resting one: every letter that
    has not settled yet shows another letter of its word, centred on its own place. Same request,
    same pictures (the choice is seeded by the request's key)."""
    ctx = _ctx_for(request)
    parts, ink, size = _scramble_parts(ctx)
    union, spots = _stack_spots(parts)
    top = min(round(p.y0) for p in parts)
    rng = random.Random(zlib.crc32(request.key.encode()))
    span = SCRAMBLE_FRAMES - SCRAMBLE_FIRST_LOCK
    locks = [SCRAMBLE_FIRST_LOCK + (i * span) // len(parts) for i in range(len(parts))]
    glyphs: dict[str, Run] = {}
    pad = size
    frames: list[Image.Image] = []
    for frame in range(SCRAMBLE_FRAMES):
        canvas = Image.new("RGBA", (union.width + 2 * pad, union.height + 2 * pad), (0, 0, 0, 0))
        for part, (sx, sy), lock in zip(parts, spots, locks, strict=True):
            img, x, y = part.img, sx, sy
            if frame < lock:
                pool = [
                    ch for ch in _word_pool(request.lines[part.line], part.index) if ch != part.text
                ]
                ch = rng.choice(pool) if pool else part.text
                run = glyphs.get(ch) or glyphs.setdefault(ch, render_run(ch, ink, size))
                img = run.img
                base_y = part.line * size * ctx.gap - top  # the baseline of the line, on the canvas
                x = round(sx + part.img.width / 2 - img.width / 2)
                y = round(base_y - run.base)
            canvas.alpha_composite(img, (x + pad, y + pad))
        frames.append(canvas.crop((pad, pad, pad + union.width, pad + union.height)))
    return frames


def _look_18(
    c: _Ctx,
) -> Image.Image:  # note: handwriting, a little tilted; the arrow is drawn apart
    script = replace(
        _script_font(c), fill=(255, 250, 235), stroke=7, stroke_col=DARK,
        shadow=Shadow(0, 6, 6, 0.55, DARK),
    )  # fmt: skip
    size = fit_size(c.lines, script, MAX_W - 100, c.cap(124))
    block = _stack(place_lines(c.lines, lambda li, wi: script, size, 0, c.gap, cx=0))
    return _rotate(block, 5)


MORE_DRAWERS: dict[str, Callable[[_Ctx], Image.Image]] = {
    "8": _look_8,
    "9": _look_9,
    "10": _look_10,
    "11": _look_11,
    "12": _look_12,
    "13": _look_13,
    "14": _look_14,
    "16b": _look_16b,
    "16c": _look_16c,
    "17": _look_17,
    "18": _look_18,
    "20": _look_20,
    "23": _look_23,
    "25": _look_25,
    "26": _look_26,
    "27": _look_27,
    "28": _look_28,
    "29": _look_29,
    "30": _look_30,
    "31": _look_31,
}


# ---- pieces ------------------------------------------------------------------------------------
@dataclass(frozen=True)
class LookPiece:
    """One picture of a look that moves on its own, on the look's union picture: top-left (x, y),
    its size and what it is: "word", "char", "count" (a number counted through before the last
    one, `order` = the step), "final" (the number it counts to) or "text"."""

    key: str
    png: bytes
    width: int
    height: int
    x: int
    y: int
    kind: str
    order: int

    @property
    def file_name(self) -> str:
        return f"look_{self.key[:16]}.png"


def _ctx_for(request: LookRequest) -> _Ctx:
    return _ctx_of(request)


@lru_cache(maxsize=32)
def look_pieces(request: LookRequest) -> tuple[LookPiece, ...]:
    """The pieces of looks 9, 10, 27 and 30, placed on the one picture `render_look` draws for the
    same request (same drawing, same positions); empty for every other look."""
    request.validate()
    ctx = _ctx_for(request)
    if request.look in ("9", "27"):
        parts, kind = _word_parts(ctx), "word"
    elif request.look == "10":
        parts, kind = _char_parts(ctx), "char"
    elif request.look == "26":
        pictures = [*_scramble_pictures(request), _look_26(ctx)]  # the last one is the rest
        return tuple(
            _piece(
                request,
                i,
                Placed(img, 0, 0, 0, i, ""),
                (0, 0),
                "frame" if i < SCRAMBLE_FRAMES else "rest",
                i,
            )  # fmt: skip
            for i, img in enumerate(pictures)
        )
    elif request.look == "30":
        layout = _count_layout(ctx)
        parts = [layout.final, *layout.texts]
        kinds = ["final"] + ["text"] * len(layout.texts)
        union, spots = _stack_spots(parts)
        pieces = [
            _piece(request, i, part, spot, kinds[i], i)
            for i, (part, spot) in enumerate(zip(parts, spots, strict=True))
        ]
        fx, fy = spots[0]
        for step, part in enumerate(layout.counters):  # centred on the final number
            x = fx + round((layout.final.img.width - part.img.width) / 2)
            y = fy + round((layout.final.img.height - part.img.height) / 2)
            pieces.append(_piece(request, 100 + step, part, (x, y), "count", step))
        return tuple(pieces)
    else:
        return ()
    _, spots = _stack_spots(parts)
    return tuple(
        _piece(request, i, part, spot, kind, i)
        for i, (part, spot) in enumerate(zip(parts, spots, strict=True))
    )


def _piece(
    request: LookRequest, index: int, part: Placed, spot: tuple[int, int], kind: str, order: int
) -> LookPiece:
    key = hashlib.sha256(f"{request.key}:piece:{index}".encode()).hexdigest()
    png = _encode(key, part.img)
    return LookPiece(key, png.png, png.width, png.height, spot[0], spot[1], kind, order)
