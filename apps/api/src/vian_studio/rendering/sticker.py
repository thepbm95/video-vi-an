"""Stickers ("Sticker bật"): the pure part. A clip with `sticker` set shows a small emoji picture
(`stickers/<name>.png`, 512x512 RGBA) that pops up in a corner, sits a moment and leaves; this
module holds the constants, where the picture lives, when it is on screen, how far it reaches
while it moves, and which corner of the safe zone is free of text. The FFmpeg chain is
`FilterGraphBuilder._sticker_chains`. Reference frame 1080x1920.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from vian_studio.rendering.collage import Rect
from vian_studio.rendering.subtitles import REF_HEIGHT, REF_WIDTH, SAFE_ZONE

STICKER_DIR = Path(__file__).resolve().parent / "stickers"
STICKER_SIZE = 240  # the picture, px, at rest
STICKER_MARGIN = 36  # px between the picture's reach and the safe zone's edge
STICKER_DELAY_SHARE = 0.35  # it appears after this share of the clip ...
STICKER_MIN_DELAY_MS = 300  # ... and at least this long after the clip starts
STICKER_LIFE_MS = 1_800  # it stays this long (or what is left of the clip)
STICKER_MIN_LIFE_MS = 700  # a clip with less left than this gets no sticker (silently)
STICKER_NUMERAL_GAP_MS = 100  # a sticker waits this long after the numeral of its own clip
STICKER_POP_MS = 300  # pop in: scale 0.5 -> 1 with a small overshoot, tilt settles
STICKER_POP_FROM = 0.5
STICKER_BACK = 1.6  # the overshoot of the pop (the same family as the slam text's)
STICKER_OUT_MS = 150  # leave: fade out and shrink to STICKER_OUT_SCALE
STICKER_OUT_SCALE = 0.85
STICKER_FADE_IN_MS = 100
STICKER_TILT = 4  # degrees at rest: +4 on an even clip index, -4 on an odd one
STICKER_TILT_FROM = 14  # it arrives this many degrees further round
STICKER_SOURCE_PX = 512  # the PNG's side
STICKER_REACH = 12  # px a text box is widened by when looking for a free corner (text animations)
STICKER_CORNERS = ("bottom_right", "bottom_left", "top_right", "top_left")  # in order of preference


def sticker_path(name: str) -> Path:
    """The bundled picture of sticker `name` (it may not exist: the renderer checks)."""
    return STICKER_DIR / f"{name}.png"


def sticker_tilt(clip_index: int) -> int:
    """The resting tilt in degrees: alternates with the clip's index."""
    return STICKER_TILT if clip_index % 2 == 0 else -STICKER_TILT


def pop_scale(seconds: float, life_s: float) -> float:
    """The picture's scale (1 = STICKER_SIZE) `seconds` after it appears: back-out from
    STICKER_POP_FROM to 1 with a small overshoot, then (last STICKER_OUT_MS) down to
    STICKER_OUT_SCALE. The renderer writes the same curve as an FFmpeg expression."""
    q = min(max(seconds / (STICKER_POP_MS / 1000), 0.0), 1.0) - 1
    pop = 1 + (1 - STICKER_POP_FROM) * q * q * ((STICKER_BACK + 1) * q + STICKER_BACK)
    out = min(max((seconds - (life_s - STICKER_OUT_MS / 1000)) / (STICKER_OUT_MS / 1000), 0), 1)
    return pop * (1 - (1 - STICKER_OUT_SCALE) * out)


def tilt_at(seconds: float, tilt: float) -> float:
    """The picture's angle (degrees) `seconds` after it appears: `tilt` + STICKER_TILT_FROM, easing
    to `tilt` over STICKER_POP_MS."""
    p = min(max(seconds / (STICKER_POP_MS / 1000), 0.0), 1.0)
    return tilt + STICKER_TILT_FROM * (1 - p) ** 3


def sticker_extent(tilt: float = STICKER_TILT, size: float = 1.0) -> int:
    """The side of the square (px) the picture never leaves while it moves: its rotated bounds
    times its scale, at the worst moment (the pop overshoot, at the larger tilt). `tilt` and
    `size` (times STICKER_SIZE) are those of a placed sticker."""
    worst = 0.0
    for step in range(0, STICKER_POP_MS + 1):
        seconds = step / 1000
        radians = math.radians(tilt_at(seconds, tilt))
        bounds = abs(math.cos(radians)) + abs(math.sin(radians))
        worst = max(worst, STICKER_SIZE * size * pop_scale(seconds, 99.0) * bounds)
    return math.ceil(worst)


def rotated_canvas(degrees: float = STICKER_TILT + STICKER_TILT_FROM) -> int:
    """The side (even, at the source's size) of the transparent canvas the PNG is rotated in: the
    rotated square at the largest angle (`degrees`) fits."""
    radians = math.radians(degrees)
    side = STICKER_SOURCE_PX * (math.cos(radians) + math.sin(radians))
    return math.ceil(side / 2) * 2


def corner_rects() -> dict[str, Rect]:
    """Where each corner's picture lives (reference px): a square of `sticker_extent()` inside the
    safe zone, `STICKER_MARGIN` from its edges."""
    side = sticker_extent()
    left = max(SAFE_ZONE.left, SAFE_ZONE.right) + STICKER_MARGIN
    right = REF_WIDTH - max(SAFE_ZONE.left, SAFE_ZONE.right) - STICKER_MARGIN - side
    top = SAFE_ZONE.top + STICKER_MARGIN
    bottom = REF_HEIGHT - SAFE_ZONE.bottom - STICKER_MARGIN - side
    return {
        "bottom_right": Rect(right, bottom, side, side),
        "bottom_left": Rect(left, bottom, side, side),
        "top_right": Rect(right, top, side, side),
        "top_left": Rect(left, top, side, side),
    }


@dataclass(frozen=True)
class StickerTiming:
    on_ms: int  # when it appears on the timeline
    life_ms: int  # how long it stays


def sticker_timing(
    clip_start_ms: int, clip_duration_ms: int, numeral_end_ms: int | None = None
) -> StickerTiming | None:
    """When a clip's sticker is on screen: after STICKER_DELAY_SHARE of the clip (at least
    STICKER_MIN_DELAY_MS), for STICKER_LIFE_MS or what is left of the clip's planned time. If the
    clip's own numeral (`numeral_end_ms`) is still up then, the sticker waits until it has gone
    (plus STICKER_NUMERAL_GAP_MS). None when what is left is under STICKER_MIN_LIFE_MS."""
    delay = max(STICKER_MIN_DELAY_MS, round(STICKER_DELAY_SHARE * clip_duration_ms))
    on = clip_start_ms + delay
    if numeral_end_ms is not None and on < numeral_end_ms:
        on = numeral_end_ms + STICKER_NUMERAL_GAP_MS
    life = min(STICKER_LIFE_MS, clip_start_ms + clip_duration_ms - on)
    if life < STICKER_MIN_LIFE_MS:
        return None
    return StickerTiming(on, life)


def widened(x: float, y: float, w: float, h: float, reach: int = STICKER_REACH) -> Rect:
    """A box as a Rect, `reach` px wider on every side."""
    return Rect(
        math.floor(x - reach),
        math.floor(y - reach),
        math.ceil(w + 2 * reach),
        math.ceil(h + 2 * reach),
    )


def rects_meet(a: Rect, b: Rect) -> bool:
    return a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and b.y < a.y + a.h


def free_corner(timing: StickerTiming, blockers: Sequence[tuple[int, int, Rect]]) -> str | None:
    """The first of STICKER_CORNERS whose rectangle meets no blocker `(on_ms, off_ms, rect)` that
    is on screen while the sticker is; None when every corner meets one."""
    off = timing.on_ms + timing.life_ms
    live = [rect for on, end, rect in blockers if on < off and timing.on_ms < end]
    rects = corner_rects()
    return next(
        (name for name in STICKER_CORNERS if not any(rects_meet(rects[name], r) for r in live)),
        None,
    )
