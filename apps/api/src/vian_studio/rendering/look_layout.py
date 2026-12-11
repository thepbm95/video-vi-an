"""Where a text overlay drawn as a look sits: its picture and its box (setting `render_text_looks`).

With the setting on, the renderer draws an overlay that has a `look` (`TextOverlay.look`) as one
transparent PNG (`text_looks`) instead of `drawtext`. This module decides that picture and where
it goes from the timeline alone (no render profile), so the renderer and everything that keeps
clear of on-screen text (panel labels, pip, polaroid, stickers, glass tags, the checklist, the
render validator) see the same box:

- the lines are wrapped by `TextLayouter` measuring the font pack's headline font (the font the PNG
  is drawn in) at the style's size, or the placement's, so role, position and placement mean what
  they mean for plain text;
- the PNG is drawn with that size as its cap (never under 48 px, 52 for the hook); a picture that
  does not fit the safe zone is drawn LOOK_SIZE_STEP px smaller until it does, down to that floor,
  else the overlay stays plain text (`look_text` returns why);
- a placement's turn is baked into the PNG by Pillow (`text_looks.turned_look_png`): drawn once and
  cached, supersampled, and the graph needs no per-frame `rotate`;
- the box (`LookText.layout`) is the picture's own upright box in the 1080x1920 frame (`rotation`
  0, the turned picture included, so callers reading left/top/width/height keep clear of every
  pixel), anchored like the plain block (top edge, middle or bottom edge; a placement's centre),
  then moved inside the safe zone if the picture's shadow or glow pushes it out.
"""

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

from vian_studio.rendering.font_packs import FONT_PACKS
from vian_studio.rendering.subtitles import (
    MIN_READABLE_SIZE,
    PLACEMENT_MIN_HOOK_SIZE,
    REF_HEIGHT,
    REF_WIDTH,
    SAFE_ZONE,
    PillowMeasure,
    TextLayout,
    TextLayouter,
)
from vian_studio.rendering.text_looks import (
    DEFAULT_ACCENT,
    DRAWN_LOOKS,
    LABEL_LOOKS,
    ROLE_OF_STYLE,
    STAMP_MAX_WORDS,
    LookPng,
    LookRequest,
    turned_look_png,
)
from vian_studio.rendering.text_looks_more import number_of

if TYPE_CHECKING:
    from vian_studio.planning.schemas import TextOverlay, Timeline

DEFAULT_FONT_PACK = "vi_an"  # a timeline without `font_pack` wears the house pack
LOOK_SIZE_STEP = 4  # px the cap goes down by while the picture is too big for the safe zone


@dataclass(frozen=True)
class LookText:
    """An overlay drawn as a look: the request, the (turned) picture and its box."""

    request: LookRequest
    rotation: float
    picture: LookPng
    layout: TextLayout  # the picture's upright box, 1080x1920 frame
    centre_y: float

    @property
    def centre_x(self) -> float:
        return self.layout.center_x

    @property
    def file_name(self) -> str:
        """The staged file: named by the picture's hash, so equal pictures share one file."""
        return f"look_{self.picture.key[:16]}.png"


def unverified_labels(timeline: "Timeline") -> tuple[int, ...]:
    """The overlays drawn as a label ("Món mới", "Đặc biệt": looks 16b and 16c) that are on screen
    over a clip with no dish the timeline verified. Such a label says something about a dish, so
    every clip under it needs one: `effects.dish_names_by_clip` (a dish_name claim, checked against
    the approved menu when the timeline was planned and again by the render validator) must name
    it."""
    from vian_studio.planning.effects import dish_names_by_clip  # local: planning imports us

    names = dish_names_by_clip(timeline)
    found: list[int] = []
    for index, overlay in enumerate(timeline.tracks.text):
        if overlay.look not in LABEL_LOOKS:
            continue
        under = [  # every clip the label is on screen over
            at
            for at, clip in enumerate(timeline.tracks.video)
            if overlay.start_ms < clip.timeline_in_ms + clip.duration_ms
            and overlay.end_ms > clip.timeline_in_ms
        ]
        if not under or any(at not in names for at in under):
            found.append(index)
    return tuple(found)


@lru_cache(maxsize=32)
def _measure(pack: str, role: str = "headline") -> PillowMeasure:
    fonts = FONT_PACKS[pack]
    return PillowMeasure.for_spec(fonts.secondary if role == "body" else fonts.headline)


def look_text(overlay: "TextOverlay", pack: str | None) -> LookText | str:
    """`overlay` drawn as its look in font pack `pack` (None: the house pack), or why it is drawn
    as plain text instead. Deterministic and cached."""
    if overlay.look is None:
        return "it has no look"
    if overlay.look not in DRAWN_LOOKS:
        return f"look {overlay.look} is not drawn yet"
    chosen = pack or DEFAULT_FONT_PACK
    if chosen not in FONT_PACKS:
        return f"font pack {chosen} is unknown"
    if overlay.look == "30" and number_of((overlay.text.strip(),)) is None:
        return "look 30 counts up to a number that the text starts with, and it has none"
    words = len(overlay.text.split())
    if overlay.look == "22" and words > STAMP_MAX_WORDS:
        return f"look 22 is a stamp for at most {STAMP_MAX_WORDS} words, and the text has {words}"
    placement = overlay.placement
    spot = (
        None
        if placement is None
        else (placement.x, placement.y, placement.scale, placement.rotation)
    )
    return _look_text(
        overlay.text,
        overlay.style,
        overlay.position,
        spot,
        overlay.look,
        overlay.accent or DEFAULT_ACCENT,
        chosen,
        ROLE_OF_STYLE.get(overlay.style, "headline"),
    )


def text_box(
    overlay: "TextOverlay", pack: str | None, looks: bool, layouter: TextLayouter
) -> TextLayout:
    """The box the renderer draws `overlay` in: with `looks` (`render_text_looks`) and a look
    it can draw, its picture's box (always inside the safe zone); else the plain block that
    `layouter` lays out (its own problems included). The renderer, the render validator and
    technical QC all judge on-screen text by this box."""
    if looks and overlay.look is not None:
        drawn = look_text(overlay, pack)
        if isinstance(drawn, LookText):
            return drawn.layout
    return layouter.layout(overlay.text, overlay.style, overlay.position, overlay.placement)


@lru_cache(maxsize=256)
def _look_text(
    text: str,
    style: str,
    position: str | None,
    spot: tuple[float, float, float, float] | None,
    look: str,
    accent: str,
    pack: str,
    role: str = "headline",
) -> LookText | str:
    from vian_studio.planning.schemas import Placement  # local: schemas imports rendering

    placement = (
        None
        if spot is None
        else Placement.model_construct(x=spot[0], y=spot[1], scale=spot[2], rotation=spot[3])
    )
    zone = SAFE_ZONE
    measure = _measure(pack, role)
    base = TextLayouter(measure, zone, balance=True).layout(text, style, position, placement)
    if not base.fits:
        return f"it does not fit with the font of the look ({'; '.join(base.problems)})"
    floor = PLACEMENT_MIN_HOOK_SIZE if style == "hook_primary" else MIN_READABLE_SIZE
    margin = max(zone.left, zone.right)  # centred text: the wider margin binds both sides
    room_w, room_h = REF_WIDTH - 2 * margin, REF_HEIGHT - zone.top - zone.bottom
    size = max(base.font_size, floor)
    while True:
        request = LookRequest(look, base.lines, pack, accent, max_size=size, role=role)
        picture = turned_look_png(request, base.rotation)
        if picture.width <= room_w and picture.height <= room_h:
            break
        if size - LOOK_SIZE_STEP < floor:
            return f"the picture is bigger than the safe zone even at {size} px"
        size -= LOOK_SIZE_STEP
    w, h = picture.width, picture.height
    if base.anchor == "top":
        cy = base.top + h / 2
    elif base.anchor == "bottom":
        cy = base.top + base.height - h / 2
    else:
        cy = base.top + base.height / 2
    cx = min(max(base.center_x, margin + w / 2), REF_WIDTH - margin - w / 2)
    cy = min(max(cy, zone.top + h / 2), REF_HEIGHT - zone.bottom - h / 2)
    layout = TextLayout(
        style=style,
        lines=base.lines,
        font_size=size,
        width=w,
        height=h,
        left=math.floor(cx - w / 2),
        top=math.floor(cy - h / 2),
        problems=(),
        anchor=base.anchor,
        center_x=cx,
    )
    return LookText(request, base.rotation, picture, layout, cy)
