"""Two texts on screen together keep apart (phase B, task T-collide).

The rule: when the times two text overlays are shown share a moment, the boxes the renderer draws
them in (`look_layout.text_box`: the box once turned and scaled, a look's own picture included)
must not meet. Three places use it:

- the renderer (`filtergraph`, with `render_text_looks`) moves a text it may move (`movable`) to the
  nearest free spot in the safe zone: first the named positions (top, middle, bottom), then the
  same text slid up or down as a placement. A spot is free when it meets no other text shown at
  the same time, none of the text burned into the clip under it and, if the choice allows, not the
  dish. With no free spot the text stays and the pair is warned (`text_overlap`);
- the render validator warns about the pairs that are left (`separate_texts` with what a timeline
  alone can tell: no burned-in text, no dish) and, with the looks off, about every pair that meets;
- the editor (PATCH overlays) never refuses or moves: it warns about the texts a person changed
  (`OVERLAP_WARNING`).

A text may be moved when a person did not write or place it (`origin` is not 'user') and it has no
placement of its own, or it has one and an annotation names it (`text_ref`: its arrow follows the
text wherever the text goes, so a spot where that arrow could not be drawn, or would run across
another text, is not free). Of two
texts that meet, the one that comes later (its start, then its index) is tried first, then the
earlier.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from vian_studio.rendering.annotations import ink_in_safe_zone, ink_rect, resolve
from vian_studio.rendering.look_layout import text_box
from vian_studio.rendering.source_text import overlaps as meets_source
from vian_studio.rendering.subtitles import (
    POSITION_ANCHORS,
    REF_HEIGHT,
    REF_WIDTH,
    SAFE_ZONE,
    TextLayouter,
)

if TYPE_CHECKING:
    from vian_studio.planning.schemas import Annotation, TextOverlay, Timeline

Box = tuple[int, int, int, int]  # (left, top, right, bottom) in the 1080x1920 frame
# The words the editor shows when a text a person changed sits on another text.
OVERLAP_WARNING = "Chữ chồng lên chữ khác"
GRID_STEP = 0.025  # of the frame height: how far a text slides when no named position is free
DISH_HALF = 300  # px: half the side of the square kept free round the dish point of a clip


def boxes_meet(a: Box, b: Box) -> bool:
    """Whether two upright boxes share some area (touching edges do not)."""
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def dish_box(x: float, y: float) -> Box:
    """The square round the dish (a fraction (x, y) of the frame), cut to the frame."""
    px, py = x * REF_WIDTH, y * REF_HEIGHT
    return (
        max(0, round(px - DISH_HALF)),
        max(0, round(py - DISH_HALF)),
        min(REF_WIDTH, round(px + DISH_HALF)),
        min(REF_HEIGHT, round(py + DISH_HALF)),
    )


@dataclass(frozen=True)
class Avoid:
    """What a text keeps off besides other texts: `hard` (burned-in text of the clips under it) is
    always kept clear of; `soft` (the dish) is kept clear of when a spot allows it."""

    hard: Sequence[Box] = ()
    soft: Sequence[Box] = ()


@dataclass
class Separation:
    """`moves`: overlay index -> the fields it is moved by (`position` or `placement`);
    `left`: the pairs (lower index first) that still meet, which the caller warns about."""

    moves: dict[int, dict[str, Any]] = field(default_factory=dict)
    left: list[tuple[int, int]] = field(default_factory=list)


def _windows(timeline: "Timeline", body_ms: int | None) -> list[tuple[int, int]]:
    total = body_ms if body_ms is not None else sum(c.duration_ms for c in timeline.tracks.video)
    return [(min(o.start_ms, total), min(o.end_ms, total)) for o in timeline.tracks.text]


def _together(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def meeting_pairs(
    timeline: "Timeline",
    pack: str | None,
    looks: bool,
    layouter: TextLayouter,
    body_ms: int | None = None,
) -> list[tuple[int, int]]:
    """Every pair of overlays (lower index first) that is shown at the same time with boxes that
    meet."""
    texts = timeline.tracks.text
    windows = _windows(timeline, body_ms)
    boxes = [text_box(o, pack, looks, layouter).bounds for o in texts]
    return [
        (i, j)
        for i in range(len(texts))
        for j in range(i + 1, len(texts))
        if _together(windows[i], windows[j]) and boxes_meet(boxes[i], boxes[j])
    ]


def marks_by_text(timeline: "Timeline") -> dict[int, list["Annotation"]]:
    """The arrows that start at a text, by the index of that text (`text_ref` of an annotation)."""
    found: dict[int, list[Annotation]] = {}
    for clip in timeline.tracks.video:
        for mark in clip.annotations or []:
            if mark.text_ref is not None:
                found.setdefault(mark.text_ref, []).append(mark)
    return found


def arrows_hold(marks: Sequence["Annotation"], box: Box, others: Sequence[Box]) -> bool:
    """Whether every arrow in `marks` can still be drawn from a text in `box`: it is long enough,
    its target is not inside the text, its strokes keep to the safe zone and do not run across
    the `others` (the texts shown at the same time)."""
    for mark in marks:
        spec = resolve(mark, tuple(float(v) for v in box))  # type: ignore[arg-type]
        if isinstance(spec, str):
            return False
        ink = ink_rect(spec)
        if not ink_in_safe_zone(ink) or any(boxes_meet(_ints(ink), other) for other in others):
            return False
    return True


def _ints(box: tuple[float, float, float, float]) -> Box:
    return int(box[0]), int(box[1]), int(box[2]), int(box[3])


def movable(overlay: "TextOverlay", named: bool) -> bool:
    """Whether the code may move `overlay`: not written or moved by a person (`origin` 'user'),
    and it has no placement, or an annotation names it (`named`)."""
    if overlay.origin == "user":
        return False
    return overlay.placement is None or named


def _slides(overlay: "TextOverlay", centre: float) -> list[dict[str, Any]]:
    """The moves that slide `overlay` (its box centre now at `centre`, a y in px) to a y inside
    the safe zone as a placement, nearest first. A placed text keeps its x, scale and turn."""
    from vian_studio.planning.schemas import Placement  # local: planning imports the renderer

    low = SAFE_ZONE.top / REF_HEIGHT
    high = (REF_HEIGHT - SAFE_ZONE.bottom) / REF_HEIGHT
    ys = [round(low + n * GRID_STEP, 4) for n in range(int((high - low) / GRID_STEP) + 1)]
    ys = [y for y in ys if abs(y * REF_HEIGHT - centre) >= 1]
    ys.sort(key=lambda y: abs(y * REF_HEIGHT - centre))
    base = overlay.placement
    return [
        {"placement": base.model_copy(update={"y": y}) if base else Placement(x=0.5, y=y)}
        for y in ys
    ]


def separate_texts(
    timeline: "Timeline",
    pack: str | None,
    looks: bool,
    layouter: TextLayouter,
    *,
    body_ms: int | None = None,
    avoid: Callable[[int], Avoid] | None = None,
) -> Separation:
    """Where each text that meets another one shown at the same time moves to (see the module
    doc), and the pairs that cannot be parted. `avoid(index)` gives what text `index` keeps off
    besides texts (None: only texts)."""
    texts = list(timeline.tracks.text)
    windows = _windows(timeline, body_ms)
    arrows = marks_by_text(timeline)
    named = frozenset(arrows)
    boxes = [text_box(o, pack, looks, layouter).bounds for o in texts]
    result = Separation()

    def free(index: int, box: Box, tiers: Avoid) -> bool:
        others = [
            boxes[other]
            for other in range(len(texts))
            if other != index and _together(windows[index], windows[other])
        ]
        if any(boxes_meet(box, other) for other in others):
            return False
        if tiers.hard and meets_source(box, tiers.hard):
            return False
        if index in arrows and not arrows_hold(arrows[index], box, others):
            return False  # the arrow that starts at this text could not be drawn from there
        return not any(boxes_meet(box, soft) for soft in tiers.soft)

    def place(index: int) -> bool:
        overlay = texts[index]
        kept = avoid(index) if avoid is not None else Avoid()
        here = boxes[index]
        centre = (here[1] + here[3]) / 2
        named_moves: list[tuple[float, dict[str, Any]]] = []
        if overlay.placement is None:
            for name in POSITION_ANCHORS:
                if name != overlay.position:
                    box = text_box(
                        overlay.model_copy(update={"position": name}), pack, looks, layouter
                    )
                    named_moves.append(
                        (abs((box.bounds[1] + box.bounds[3]) / 2 - centre), {"position": name})
                    )
        tried = [move for _, move in sorted(named_moves, key=lambda item: item[0])]
        tried += _slides(overlay, centre)
        for tiers in (kept, Avoid(kept.hard)) if kept.soft else (kept,):
            for move in tried:
                moved = overlay.model_copy(update=move)
                layout = text_box(moved, pack, looks, layouter)
                if layout.fits and free(index, layout.bounds, tiers):
                    texts[index] = moved
                    boxes[index] = layout.bounds
                    result.moves[index] = move
                    return True
        return False

    for first, second in meeting_pairs(timeline, pack, looks, layouter, body_ms):
        if not (
            _together(windows[first], windows[second]) and boxes_meet(boxes[first], boxes[second])
        ):
            continue  # an earlier move already parted them
        later, earlier = sorted((first, second), key=lambda n: (texts[n].start_ms, n), reverse=True)
        for index in (later, earlier):
            if movable(texts[index], index in named) and place(index):
                break
        else:
            result.left.append((first, second))
    return result
