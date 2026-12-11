"""Where a person put an effect: the pure maths shared by the renderer's effects (stickers, the big
numeral, steam, glass tags, the checklist).

`VideoClip.placements` (and `Timeline.checklist_at`) hold a `Placement`: the effect's centre as
fractions of the frame, a scale (1 = the size the renderer gives it) and a turn in degrees. The
renderer draws an effect there instead of where it would put it itself, never outside the safe
zone (the centre is moved in, never the size changed to make it fit, unless the effect is bigger
than the zone). Reference frame 1080x1920. An effect with no placement is drawn as it always was.
"""

import math

from vian_studio.rendering.subtitles import REF_HEIGHT, REF_WIDTH, SAFE_ZONE


def safe_bounds() -> tuple[float, float, float, float]:
    """(left, top, right, bottom) of the safe zone, reference px (the wider margin binds both
    sides, as for centred text)."""
    margin = max(SAFE_ZONE.left, SAFE_ZONE.right)
    return margin, SAFE_ZONE.top, REF_WIDTH - margin, REF_HEIGHT - SAFE_ZONE.bottom


def turned_extent(width: float, height: float, degrees: float) -> tuple[float, float]:
    """The upright box (width, height) around a `width` x `height` box turned by `degrees`."""
    radians = math.radians(abs(degrees))
    sin, cos = math.sin(radians), math.cos(radians)
    return width * cos + height * sin, width * sin + height * cos


def clamp_centre(cx: float, cy: float, width: float, height: float) -> tuple[float, float]:
    """The centre (reference px) nearest to (`cx`, `cy`) at which a `width` x `height` box is
    inside the safe zone; the zone's middle on an axis where the box is bigger than the zone."""
    left, top, right, bottom = safe_bounds()

    def inside(value: float, low: float, high: float, size: float) -> float:
        if size >= high - low:
            return (low + high) / 2
        return min(max(value, low + size / 2), high - size / 2)

    return inside(cx, left, right, width), inside(cy, top, bottom, height)
