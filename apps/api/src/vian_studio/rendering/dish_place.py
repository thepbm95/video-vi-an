"""Where a text look goes so that it does not cover the dish (setting `render_text_looks`).

A scene may know where its dish is: `Scene.regions` (`intelligence/regions.py`) holds a
`dish_center`, a fraction (x, y) of the frame. When it does not, the clip's own `focus`
(`VideoClip.focus`, what a zoom or spotlight aims at) says the same thing, if the clip has one.
With the dish in the lower part of the frame its text goes to the top; with the dish in the upper
part, to the bottom; a dish near the middle leaves the text where it is.

With `render_solid_look_top`: a look with a solid card behind it (SOLID_LOOKS: 3, 7, 13, 14, 15,
16b, 16c, 17, 23) at the style's own top spot, over a clip whose dish nobody has located (no dish
centre, no focus), goes up to the top edge of the safe zone (TOP_EDGE): a card that thick would
cover the face of a person standing below it. With a dish known the rule above decides, as before.

Only an overlay with a look, no `position` and no `placement` is placed (a person's or the
planner's choice of place is never overruled), and only on a clip shown alone (a collage, a
picture in picture or polaroids show the clip smaller, so its dish is not where the scene says).
The scene's dish is the one of the clip under the overlay's start.
"""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from vian_studio.rendering.subtitles import STYLES
from vian_studio.rendering.text_looks import DRAWN_LOOKS

if TYPE_CHECKING:
    from vian_studio.planning.schemas import Timeline

Point = tuple[float, float]
LOW_DISH = 0.55  # a dish at or below this y (fraction of the frame height): the text goes up
HIGH_DISH = 0.45  # a dish at or above this y: the text goes down
# Looks drawn on a card: pill label (3), sticker (7) and its stamp (13), chalkboard (14), torn
# paper (15), the two labels (16b, 16c), speech bubble (17), order slip (23).
SOLID_LOOKS = frozenset({"3", "7", "13", "14", "15", "16b", "16c", "17", "23"})
# A render-only position, never stored on a timeline: the top edge of the safe zone
# (`subtitles.RENDER_POSITIONS`).
TOP_EDGE = "top_edge"


def dish_point(regions: object) -> Point | None:
    """`dish_center` of a stored `Scene.regions` value as (x, y), None when it has none."""
    if not isinstance(regions, dict):
        return None
    value: Any = regions.get("dish_center")
    if not isinstance(value, list | tuple) or len(value) != 2:
        return None
    x, y = value
    if not all(isinstance(v, int | float) and not isinstance(v, bool) for v in (x, y)):
        return None
    if not (0 <= x <= 1 and 0 <= y <= 1):
        return None
    return float(x), float(y)


def side_for(y: float | None) -> str | None:
    """ "top" or "bottom": the half of the frame away from a dish at height `y`; None when the dish
    is unknown or near the middle."""
    if y is None:
        return None
    if y >= LOW_DISH:
        return "top"
    if y <= HIGH_DISH:
        return "bottom"
    return None


def place_by_dish(
    timeline: "Timeline", dish_of: Mapping[str, Point], *, solid_top: bool = False
) -> dict[int, str]:
    """overlay index -> the position (top, bottom) its look takes to keep off the dish; with
    `solid_top` (`render_solid_look_top`) a solid card whose dish is unknown goes to TOP_EDGE."""
    moved: dict[int, str] = {}
    clips = timeline.tracks.video
    for index, overlay in enumerate(timeline.tracks.text):
        if overlay.look not in DRAWN_LOOKS or overlay.position is not None:
            continue
        if overlay.placement is not None:
            continue
        under = next(
            (
                clip
                for clip in clips
                if clip.timeline_in_ms <= overlay.start_ms < clip.timeline_in_ms + clip.duration_ms
            ),
            None,
        )
        if under is None or under.layout != "single" or under.panels:
            continue
        point = dish_of.get(under.scene_id)
        if point is None and under.focus is not None:
            point = (under.focus.x, under.focus.y)
        side = side_for(None if point is None else point[1])
        if (
            solid_top
            and point is None
            and overlay.look in SOLID_LOOKS
            and STYLES[overlay.style].anchor == "top"
        ):
            side = TOP_EDGE  # no dish known: a card at the top edge, clear of a face below
        if side is not None:
            moved[index] = side
    return moved
