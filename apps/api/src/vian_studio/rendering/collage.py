"""Geometry of the collage layouts that draw on top of a full-frame scene (`pip`, `polaroid`).

Every number is in the 1080x1920 reference frame and is multiplied by the render profile's scale
when the graph is written (`even` keeps the sizes and positions FFmpeg's 4:2:0 frames like).
Nothing here touches FFmpeg or any text: the filter graph holds only these numbers.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass

from vian_studio.rendering.subtitles import REF_HEIGHT, REF_WIDTH, SAFE_ZONE

# ------------------------------------------------------------------ pip (picture in picture)
PIP_INNER_WIDTH = 388  # 36 % of 1080, even
PIP_INNER_HEIGHT = 690  # 9:16, even
PIP_BORDER = 6  # white, all round
PIP_CORNERS = ("top_right", "top_left", "bottom_right", "bottom_left")  # in order of preference


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int


def even(value: float) -> int:
    """`value` rounded down to an even whole number (at least 2)."""
    return max(2, int(value) // 2 * 2)


def pip_rect(corner: str) -> Rect:
    """The inset with its border at `corner`, just inside the safe zone (1080x1920 frame). The
    positions are multiples of 4 so they stay even at half size (the preview)."""
    width = PIP_INNER_WIDTH + 2 * PIP_BORDER
    height = PIP_INNER_HEIGHT + 2 * PIP_BORDER
    left = SAFE_ZONE.left
    right = (REF_WIDTH - SAFE_ZONE.right - width) // 4 * 4
    top = SAFE_ZONE.top
    bottom = (REF_HEIGHT - SAFE_ZONE.bottom - height) // 4 * 4
    x, y = {
        "top_right": (right, top),
        "top_left": (left, top),
        "bottom_right": (right, bottom),
        "bottom_left": (left, bottom),
    }[corner]
    return Rect(x, y, width, height)


@dataclass(frozen=True)
class PipSize:
    """The inset at one render scale: the picture, the border and the corner's position."""

    inner_w: int
    inner_h: int
    border: int
    x: int
    y: int

    @property
    def outer_w(self) -> int:
        return self.inner_w + 2 * self.border

    @property
    def outer_h(self) -> int:
        return self.inner_h + 2 * self.border


def pip_size(corner: str, scale: float) -> PipSize:
    rect = pip_rect(corner)
    return PipSize(
        inner_w=even(PIP_INNER_WIDTH * scale),
        inner_h=even(PIP_INNER_HEIGHT * scale),
        border=max(1, round(PIP_BORDER * scale)),
        x=even(rect.x * scale),
        y=even(rect.y * scale),
    )


# ------------------------------------------------------------------ polaroid (tilted photo cards)
# The backdrop is the clip's own scene: shrunk to 1/BACKDROP_SHRINK, blurred, darkened a little and
# enlarged again (cheap and smooth): still recognisable, clearly behind the cards.
BACKDROP_SHRINK = 6
BACKDROP_SIGMA = 2.5  # on the shrunk picture
BACKDROP_BRIGHTNESS = -0.12
BACKDROP_SATURATION = 0.85
POLAROID_ANGLES = (-6.0, 4.0, -3.0)  # degrees, card 1..3 (negative: tilted to the left)
POLAROID_BORDER = 16  # white, sides and top
POLAROID_CHIN = 64  # white, bottom: the polaroid's wide strip
CARD_MARGIN = 24  # transparent room round the card for its shadow
CARD_SHADOW_X, CARD_SHADOW_Y = 6, 10  # the shadow lies down and to the right
CARD_SHADOW_BLUR = 10
CARD_SHADOW_ALPHA = 0.45
ENTRANCE_STEP_MS = 250  # a card appears this long after the one before it (the first: after one)
ENTRANCE_FADE_MS = 200
CARD_DROP = 40  # a card settles from 40 px above its place (ease-out)


@dataclass(frozen=True)
class Card:
    """One photo card: its tilt, the centre of its rotated box and its picture size (1080x1920)."""

    angle: float
    x: int
    y: int
    inner_w: int
    inner_h: int

    @property
    def outer_w(self) -> int:
        return self.inner_w + 2 * POLAROID_BORDER

    @property
    def outer_h(self) -> int:
        return self.inner_h + POLAROID_BORDER + POLAROID_CHIN


# Centres and sizes are chosen so every rotated card sits inside the safe zone (60-960 x
# 200-1440) with room for the entrance, and neighbours only touch at a corner.
_CARDS = {
    2: ((340, 560, 460, 500), (690, 1120, 460, 500)),
    3: ((310, 480, 400, 420), (715, 825, 400, 420), (300, 1170, 400, 420)),
}


def polaroid_cards(count: int) -> tuple[Card, ...]:
    """The cards of a polaroid with `count` (2 or 3) panels, first card first."""
    return tuple(
        Card(angle, x, y, w, h)
        for angle, (x, y, w, h) in zip(POLAROID_ANGLES, _CARDS[count], strict=False)
    )


def card_bounds(card: Card) -> Rect:
    """The box that holds the rotated card (not its shadow) in the 1080x1920 frame."""
    turn = math.radians(card.angle)
    cos, sin = abs(math.cos(turn)), abs(math.sin(turn))
    width = math.ceil(card.outer_w * cos + card.outer_h * sin)
    height = math.ceil(card.outer_h * cos + card.outer_w * sin)
    return Rect(card.x - width // 2, card.y - height // 2, width, height)


def card_entrance(length_ms: int) -> tuple[int, int]:
    """(step, fade) in ms: cards appear `step` apart, each fading in over `fade`. A short clip
    squeezes them so the last card is in within half of it."""
    step = min(ENTRANCE_STEP_MS, length_ms // 8)
    return step, min(ENTRANCE_FADE_MS, step)


@dataclass(frozen=True)
class CardSize:
    """A card at one render scale (every size even)."""

    inner_w: int
    inner_h: int
    border: int
    chin: int
    margin: int
    shadow_x: int
    shadow_y: int
    blur: int
    x: int  # centre of the rotated card
    y: int

    @property
    def outer_w(self) -> int:
        return self.inner_w + 2 * self.border

    @property
    def outer_h(self) -> int:
        return self.inner_h + self.border + self.chin

    @property
    def canvas_w(self) -> int:
        return self.outer_w + 2 * self.margin

    @property
    def canvas_h(self) -> int:
        return self.outer_h + 2 * self.margin


def card_size(card: Card, scale: float) -> CardSize:
    return CardSize(
        inner_w=even(card.inner_w * scale),
        inner_h=even(card.inner_h * scale),
        border=even(POLAROID_BORDER * scale),
        chin=even(POLAROID_CHIN * scale),
        margin=even(CARD_MARGIN * scale),
        shadow_x=max(1, round(CARD_SHADOW_X * scale)),
        shadow_y=max(1, round(CARD_SHADOW_Y * scale)),
        blur=max(1, round(CARD_SHADOW_BLUR * scale)),
        x=round(card.x * scale),
        y=round(card.y * scale),
    )


# ------------------------------------------------------------------ polaroid clear of the text
# The cards are laid out for the text that is on screen while the clip is: first as they always
# were; if a card would meet a text box, the same card set moved up or down, else smaller (down
# to 75 %), with its cards closer together vertically and/or further apart sideways: whichever
# changes the picture least and leaves every card clear of the text.
POLAROID_MIN_SCALE = 0.70  # never smaller than this share of the usual photo size
POLAROID_TEXT_GAP = 16  # px kept between a card (and its shadow) and any text box
POLAROID_MAX_SHARED = 0.10  # two cards share at most this much of the upper one (test: 12 %)
_SHIFT_STEP = 8  # the card set moves in steps of this many px (even at half size)
_SCALES = tuple(1 - i * 0.025 for i in range(13))  # 1.0 .. 0.70
_SPACINGS = tuple(1 - i * 0.1 for i in range(8))  # vertical distance between centres: 1.0 .. 0.3
_SPREADS = tuple(1 + i * 0.1 for i in range(7))  # sideways distance from the centre: 1.0 .. 1.6


def _quad(value: float) -> int:
    """`value` rounded to a multiple of 4, so the preview's half is even too."""
    return max(4, round(value / 4) * 4)


def _shared(a: Rect, b: Rect) -> int:
    width = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
    height = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
    return max(0, width) * max(0, height)


def _transformed(
    cards: tuple[Card, ...], scale: float, spacing: float, spread: float, ref: float
) -> tuple[Card, ...]:
    """`cards` with photos `scale` as big; centres `spread` times as far from the frame's centre
    line and `scale * spacing` times as far from `ref` (the middle of the set) vertically."""
    return tuple(
        Card(
            card.angle,
            round(REF_WIDTH / 2 + (card.x - REF_WIDTH / 2) * spread),
            round(ref + (card.y - ref) * scale * spacing),
            _quad(card.inner_w * scale),
            _quad(card.inner_h * scale),
        )
        for card in cards
    )


def _variants(count: int) -> list[tuple[Card, ...]]:
    """Every smaller / tighter / wider version of the usual card set, the usual one first and
    then by how much it differs from it, as far as the cards stay mostly visible (no two
    share more than POLAROID_MAX_SHARED) and inside the safe zone sideways."""
    usual = polaroid_cards(count)
    boxes = [card_bounds(card) for card in usual]
    ref = (min(b.y for b in boxes) + max(b.y + b.h for b in boxes)) / 2
    found: list[tuple[float, tuple[Card, ...]]] = []
    for scale in _SCALES:
        for spacing in _SPACINGS:
            for spread in _SPREADS:
                cards = (
                    usual
                    if scale == spacing == spread == 1
                    else _transformed(usual, scale, spacing, spread, ref)
                )
                rects = [card_bounds(card) for card in cards]
                if any(
                    r.x < SAFE_ZONE.left or r.x + r.w > REF_WIDTH - SAFE_ZONE.right for r in rects
                ):
                    continue
                if all(
                    _shared(a, b) <= POLAROID_MAX_SHARED * a.w * a.h
                    for k, a in enumerate(rects)
                    for b in rects[k + 1 :]
                ):
                    cost = (1 - scale) + 0.3 * (1 - spacing) + 0.2 * (spread - 1)
                    found.append((cost, cards))
    found.sort(key=lambda item: item[0])  # stable: equal cost keeps the generated order
    return [cards for _, cards in found]


def _shifted(cards: tuple[Card, ...], dy: int) -> tuple[Card, ...]:
    return tuple(Card(c.angle, c.x, c.y + dy, c.inner_w, c.inner_h) for c in cards)


def fit_polaroid(count: int, hits: Callable[[Rect], int]) -> tuple[tuple[Card, ...], bool]:
    """The cards of a `count`-card polaroid laid out clear of the text, and whether that failed.

    `hits(rect)` is how many text boxes `rect` meets. A card is tested with its shadow, a gap of
    POLAROID_TEXT_GAP all round and the CARD_DROP it comes in from above. The result is the
    first layout (usual size and place, else the least changed) where no card meets a box, with
    False; when there is none (text above and below leaves too little room) the layout that meets
    the fewest boxes, with True. Deterministic."""
    best: tuple[int, tuple[Card, ...]] | None = None
    variants = _variants(count)
    for rise in (CARD_DROP, 0):  # clear while dropping in; else clear at rest
        for cards in variants:
            rects = [card_bounds(card) for card in cards]
            top = min(r.y for r in rects)
            bottom = max(r.y + r.h for r in rects)
            low, high = SAFE_ZONE.top - top, REF_HEIGHT - SAFE_ZONE.bottom - bottom
            if low > high:
                continue
            aligned = -(-low // _SHIFT_STEP) * _SHIFT_STEP
            shifts = sorted(
                {*range(aligned, high + 1, _SHIFT_STEP), *([0] if low <= 0 <= high else [])},
                key=lambda dy: (abs(dy), dy),
            )
            for dy in shifts:
                cost = sum(
                    hits(
                        Rect(
                            r.x - POLAROID_TEXT_GAP,
                            r.y + dy - rise - POLAROID_TEXT_GAP,
                            r.w + CARD_SHADOW_X + 2 * POLAROID_TEXT_GAP,
                            r.h + rise + CARD_SHADOW_Y + 2 * POLAROID_TEXT_GAP,
                        )
                    )
                    for r in rects
                )
                if cost == 0:
                    return _shifted(cards, dy), False
                if best is None or cost < best[0]:
                    best = (cost, _shifted(cards, dy))
    assert best is not None  # the usual layout is always a candidate
    return best[1], True
