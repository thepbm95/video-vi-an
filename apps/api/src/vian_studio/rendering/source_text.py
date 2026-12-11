"""Text that is already burned into a clip (`Scene.ocr`) and text that keeps clear of it.

Indexing (`intelligence/indexing.py`) stores, for every text span read from a keyframe, its words
and its box: four [x, y] points in the keyframe's own pixels (EasyOCR on the keyframe picture).
Here those boxes are mapped into the 1080x1920 frame the way the renderer fits a clip: scaled to
cover the frame and centre-cropped (the `scale=...:force_original_aspect_ratio=increase,crop`
of the clip chain in `filtergraph.py`). A span with no box (older
data, or text only) gives nothing: there is nowhere to point at, so nothing is claimed.

A box is not tied to a moment in the scene (the spans of all keyframes are merged), so a clip's
boxes are all of them: the check errs on the side of moving text. Collage panels and picture in
picture show the clip smaller, so only a full-frame clip is checked.
"""

import math
from collections.abc import Callable, Sequence

from vian_studio.config import Settings
from vian_studio.rendering.subtitles import REF_HEIGHT, REF_WIDTH
from vian_studio.sources.frame_text import keyframe_size as _shared_keyframe_size
from vian_studio.sources.frame_text import span_frame_size as span_frame_size

# (left, top, right, bottom) in the 1080x1920 frame.
SourceBox = tuple[int, int, int, int]
# The words the editor shows when a text covers the text that is already in the clip.
OVERLAP_WARNING = "Đè lên chữ có sẵn trong clip"
CLEARANCE = 8  # px: text closer than this to burned-in text counts as covering it
POSITIONS = ("top", "middle", "bottom")


def frame_boxes(
    ocr: object, size_of: Callable[[str], tuple[int, int] | None]
) -> tuple[SourceBox, ...]:
    """The boxes of `ocr` (`Scene.ocr`) in the frame. `size_of(keyframe)` gives the pixel size of
    the keyframe a span was read from (None: unreadable, the span is skipped)."""
    if not isinstance(ocr, list):
        return ()
    boxes: list[SourceBox] = []
    for span in ocr:
        if not isinstance(span, dict):
            continue
        points = _points(span.get("box"))
        if points is None:
            continue
        size = span_frame_size(span, size_of)
        if size is None or size[0] <= 0 or size[1] <= 0:
            continue
        box = _to_frame(points, size)
        if box is not None and box not in boxes:
            boxes.append(box)
    return tuple(boxes)


def _points(raw: object) -> list[tuple[float, float]] | None:
    if not isinstance(raw, list | tuple) or len(raw) < 2:
        return None
    points: list[tuple[float, float]] = []
    for point in raw:
        if (
            not isinstance(point, list | tuple)
            or len(point) != 2
            or not all(isinstance(v, int | float) and math.isfinite(v) for v in point)
        ):
            return None
        points.append((float(point[0]), float(point[1])))
    return points


def _to_frame(points: Sequence[tuple[float, float]], size: tuple[int, int]) -> SourceBox | None:
    width, height = size
    scale = max(REF_WIDTH / width, REF_HEIGHT / height)  # cover
    shift_x = (width * scale - REF_WIDTH) / 2  # the centre crop
    shift_y = (height * scale - REF_HEIGHT) / 2
    xs = [x * scale - shift_x for x, _ in points]
    ys = [y * scale - shift_y for _, y in points]
    left, top = max(0, math.floor(min(xs))), max(0, math.floor(min(ys)))
    right, bottom = min(REF_WIDTH, math.ceil(max(xs))), min(REF_HEIGHT, math.ceil(max(ys)))
    if right <= left or bottom <= top:  # wholly in the part that the crop throws away
        return None
    return left, top, right, bottom


def scene_source_boxes(
    ocr: object, settings: Settings, cache: dict[str, tuple[int, int] | None] | None = None
) -> tuple[SourceBox, ...]:
    """`frame_boxes` with the keyframe sizes read from the data folder (the picture's header only;
    `cache` keeps them per path across the scenes of one script)."""
    sizes: dict[str, tuple[int, int] | None] = {} if cache is None else cache

    def size_of(relative: str) -> tuple[int, int] | None:
        if relative not in sizes:
            sizes[relative] = _keyframe_size(relative, settings)
        return sizes[relative]

    return frame_boxes(ocr, size_of)


def keyframe_size(relative: str, settings: Settings) -> tuple[int, int] | None:
    """The pixel size of a keyframe (relative to the data folder); None when it is unreadable."""
    return _shared_keyframe_size(relative, settings)


def _keyframe_size(relative: str, settings: Settings) -> tuple[int, int] | None:
    return _shared_keyframe_size(relative, settings)


def clip_spans(durations: Sequence[int]) -> list[tuple[int, int]]:
    """Where each clip sits on the script's own clock: back to back, in order."""
    spans: list[tuple[int, int]] = []
    at = 0
    for duration in durations:
        spans.append((at, at + duration))
        at += duration
    return spans


def boxes_in_window(
    spans: Sequence[tuple[int, int]],
    per_clip: Sequence[Sequence[SourceBox]],
    start_ms: int,
    end_ms: int,
) -> tuple[SourceBox, ...]:
    """The boxes of every clip that is on screen at some moment of [start_ms, end_ms)."""
    found: list[SourceBox] = []
    for (clip_start, clip_end), boxes in zip(spans, per_clip, strict=False):
        if start_ms < clip_end and end_ms > clip_start:
            found.extend(box for box in boxes if box not in found)
    return tuple(found)


def overlaps(bounds: SourceBox, boxes: Sequence[SourceBox]) -> bool:
    """`bounds` (a text block's upright box) covers, or is within CLEARANCE of, one of `boxes`."""
    left, top, right, bottom = bounds
    return any(
        left < b_right + CLEARANCE
        and right > b_left - CLEARANCE
        and top < b_bottom + CLEARANCE
        and bottom > b_top - CLEARANCE
        for b_left, b_top, b_right, b_bottom in boxes
    )


def free_position(
    current: str | None,
    bounds_at: Callable[[str | None], SourceBox | None],
    blocked: Sequence[SourceBox],
) -> tuple[str | None, bool]:
    """(position, clear): where a text with no placement is best drawn. `current` (None: the
    style's own spot) is kept when it covers nothing in `blocked`; else the free default
    position (top, middle, bottom) nearest to it; if none is free `current` stays and `clear` is
    False. `bounds_at(position)` is the text's upright box there, None when it does not fit."""
    here = bounds_at(current)
    if here is None or not overlaps(here, blocked):
        return current, True
    centre = (here[1] + here[3]) / 2
    options: list[tuple[float, str, SourceBox]] = []
    for name in POSITIONS:
        if name == current:
            continue
        box = bounds_at(name)
        if box is not None:
            options.append((abs((box[1] + box[3]) / 2 - centre), name, box))
    for _, name, box in sorted(options, key=lambda option: option[:2]):
        if not overlaps(box, blocked):
            return name, True
    return current, False
