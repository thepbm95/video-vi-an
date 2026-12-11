"""Where a scene's regions are in the 1080x1920 frame, and the text that keeps off them (R3).

`Scene.regions` (`intelligence/regions.py`) holds boxes as fractions of the keyframe. Here they are
mapped into the frame the way the renderer fits a clip (scaled to cover, centre-cropped, as the
burned-in text of `source_text.py`); a keyframe whose size is unknown is read as the frame itself.

- `FrameRegions.dish` and `FrameRegions.faces` are what text should stay off (the dishes the
  detector is sure of and the faces from `FACE_MIN_SCORE`), each box padded by PAD_SHARE of its own
  size on every side: the face box has no chin or hair, a bowl's rim goes past its box;
- `FrameRegions.faces_seen` are the faces as found, unpadded: a text covers a face from
  `FACE_COVER_SHARE` of its area (`faces_under`), the same measure as `regions.faces_covered_by`,
  here in frame pixels so the keyframe's crop is honoured;
- `focus_from_dish`: a dish clearly off the middle is the default `focus` of a zoom or spotlight.

Nothing here is read unless a scene has regions, and regions only exist once `import_regions` ran.
"""

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from vian_studio.config import Settings
from vian_studio.intelligence.regions import FACE_COVER_SHARE, Box, SceneRegions, steam_anchor
from vian_studio.rendering.dish_place import dish_point
from vian_studio.rendering.source_text import SourceBox, boxes_in_window, keyframe_size
from vian_studio.rendering.subtitles import REF_HEIGHT, REF_WIDTH

# The words the editor shows when a text may cover a face.
FACE_WARNING = "Có thể che mặt người"
PAD_SHARE = 0.08  # each box grows by this share of its own width and height, on every side
# A dish nearer than this to the middle of the frame (either way) is no reason to aim a zoom.
DEFAULT_FOCUS_MIN_OFFSET = 0.1
Point = tuple[float, float]


@dataclass(frozen=True)
class FrameRegions:
    dish: tuple[SourceBox, ...] = ()  # padded
    faces: tuple[SourceBox, ...] = ()  # padded
    faces_seen: tuple[SourceBox, ...] = ()  # as found

    @property
    def empty(self) -> bool:
        return not (self.dish or self.faces or self.faces_seen)


def pad_box(box: Box, share: float = PAD_SHARE) -> Box:
    """`box` (fractions of the frame) grown by `share` of its size on every side, kept in 0..1."""
    x0, y0, x1, y1 = box
    dx, dy = (x1 - x0) * share, (y1 - y0) * share
    return max(0.0, x0 - dx), max(0.0, y0 - dy), min(1.0, x1 + dx), min(1.0, y1 + dy)


def _to_frame(box: Box, size: tuple[int, int]) -> SourceBox | None:
    width, height = size
    scale = max(REF_WIDTH / width, REF_HEIGHT / height)  # cover
    shift_x = (width * scale - REF_WIDTH) / 2  # the centre crop
    shift_y = (height * scale - REF_HEIGHT) / 2
    left = max(0, math.floor(round(box[0] * width * scale - shift_x, 3)))
    top = max(0, math.floor(round(box[1] * height * scale - shift_y, 3)))
    right = min(REF_WIDTH, math.ceil(round(box[2] * width * scale - shift_x, 3)))
    bottom = min(REF_HEIGHT, math.ceil(round(box[3] * height * scale - shift_y, 3)))
    if right <= left or bottom <= top:  # wholly in the part that the crop throws away
        return None
    return left, top, right, bottom


def _frame_boxes(
    boxes: Sequence[Box], size: tuple[int, int], *, pad: bool
) -> tuple[SourceBox, ...]:
    found: list[SourceBox] = []
    for box in boxes:
        mapped = _to_frame(pad_box(box) if pad else box, size)
        if mapped is not None and mapped not in found:
            found.append(mapped)
    return tuple(found)


def frame_regions(
    regions: object, size_of: Callable[[str], tuple[int, int] | None]
) -> FrameRegions:
    """The dishes and faces of a stored `Scene.regions` value in the frame. `size_of(keyframe)`
    gives the pixel size of the keyframe the regions were found on (None: read as the frame). A
    value that is not regions, or holds nothing to avoid, gives an empty `FrameRegions`."""
    if not isinstance(regions, Mapping) or not regions:
        return FrameRegions()
    try:
        parsed = SceneRegions.from_json(dict(regions))
    except (KeyError, TypeError, ValueError, IndexError):
        return FrameRegions()
    dish, faces = parsed.avoid_dish, parsed.avoid_faces
    if not dish and not faces:
        return FrameRegions()
    size = size_of(parsed.keyframe)
    if size is None or size[0] <= 0 or size[1] <= 0:
        size = (REF_WIDTH, REF_HEIGHT)
    return FrameRegions(
        dish=_frame_boxes(dish, size, pad=True),
        faces=_frame_boxes(faces, size, pad=True),
        faces_seen=_frame_boxes(faces, size, pad=False),
    )


def scene_frame_regions(
    regions: object, settings: Settings, cache: dict[str, tuple[int, int] | None] | None = None
) -> FrameRegions:
    """`frame_regions` with the keyframe size read from the data folder (the picture's header only;
    `cache` keeps them per path across the scenes of one script)."""
    sizes: dict[str, tuple[int, int] | None] = {} if cache is None else cache

    def size_of(relative: str) -> tuple[int, int] | None:
        if relative not in sizes:
            sizes[relative] = keyframe_size(relative, settings)
        return sizes[relative]

    return frame_regions(regions, size_of)


@dataclass(frozen=True)
class RegionAssets:
    """What the render takes from one scene's regions, each None when it is not asked for or the
    scene has nothing: the dish (`dish_point`), the dishes and faces to keep text off, the place
    steam rises."""

    dish: Point | None = None
    avoid: FrameRegions | None = None
    steam: Point | None = None


def scene_region_assets(
    regions: object, settings: Settings, cache: dict[str, tuple[int, int] | None] | None = None
) -> RegionAssets:
    """The render's view of a scene's stored regions: the dish when `render_text_looks` (text keeps
    off it) or `render_region_focus` (a zoom aims at it) is on, the dishes and faces to avoid with
    `render_text_looks`, the steam anchor with `render_region_focus`. Scenes without regions give
    nothing, so every flag off or no regions = the render as it was."""
    if not regions:
        return RegionAssets()
    looks, focus = settings.render_text_looks, settings.render_region_focus
    avoid = scene_frame_regions(regions, settings, cache) if looks else FrameRegions()
    return RegionAssets(
        dish=dish_point(regions) if looks or focus else None,
        avoid=None if avoid.empty else avoid,
        steam=steam_anchor(regions) if focus and isinstance(regions, Mapping) else None,
    )


def faces_under(bounds: SourceBox, faces: Sequence[SourceBox]) -> list[SourceBox]:
    """The `faces` that the text block `bounds` covers by FACE_COVER_SHARE of their area or more."""
    left, top, right, bottom = bounds
    covered: list[SourceBox] = []
    for f_left, f_top, f_right, f_bottom in faces:
        area = (f_right - f_left) * (f_bottom - f_top)
        wide = min(right, f_right) - max(left, f_left)
        high = min(bottom, f_bottom) - max(top, f_top)
        if area > 0 and wide > 0 and high > 0 and wide * high / area >= FACE_COVER_SHARE:
            covered.append((f_left, f_top, f_right, f_bottom))
    return covered


def window_regions(
    spans: Sequence[tuple[int, int]],
    per_clip: Sequence[FrameRegions | None],
    start_ms: int,
    end_ms: int,
) -> FrameRegions:
    """The regions of every clip that is on screen at some moment of [start_ms, end_ms)."""
    parts = [r if r is not None else FrameRegions() for r in per_clip]
    dish = boxes_in_window(spans, [p.dish for p in parts], start_ms, end_ms)
    faces = boxes_in_window(spans, [p.faces for p in parts], start_ms, end_ms)
    seen = boxes_in_window(spans, [p.faces_seen for p in parts], start_ms, end_ms)
    return FrameRegions(dish, faces, seen)


def focus_from_dish(point: Any) -> Point | None:
    """The default `focus` for a dish at `point` (x, y as fractions of the frame): the point itself
    when it is a point of the frame and at least DEFAULT_FOCUS_MIN_OFFSET off the middle in x or
    y; else None (a dish in the middle needs no aiming: the clip's own zoom is centred)."""
    if not isinstance(point, tuple | list) or len(point) != 2:
        return None
    x, y = point
    if not all(isinstance(v, int | float) and not isinstance(v, bool) for v in (x, y)):
        return None
    if not (0 <= x <= 1 and 0 <= y <= 1):
        return None
    if max(abs(x - 0.5), abs(y - 0.5)) < DEFAULT_FOCUS_MIN_OFFSET:
        return None
    return float(x), float(y)
