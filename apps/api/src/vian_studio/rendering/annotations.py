"""Rings and arrows drawn over a clip (`VideoClip.annotations`, phase B, task T11g).

A ring is a hand-drawn ellipse of two strokes round the dish; an arrow is a curved stroke with an
open head, from the edge of a text box (`text_ref`) to a target or, with no text, from the
placement point. Both are drawn here with Pillow into one transparent PNG per annotation (the
1080x1920 reference frame; the renderer scales it), the same for the same arguments (no random
numbers: the wobble comes from a seed made of the annotation's own numbers). The picture is then
drawn on over time by a mask (`draw_on_geq`): a ring is swept round from where its stroke starts, an
arrow along its direction. The FFmpeg chain is `annotation_chains`; it exists only when
`render_text_looks` is on, like the rest of the hand-made text. Nothing here holds a word of text.

Safe zone: the ink of an annotation (its strokes, not the PNG's padding) must lie in the safe zone
(`ink_in_safe_zone`); the editor refuses one that does not, the renderer leaves it out with a
warning.
"""

import math
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from typing import TYPE_CHECKING

from PIL import Image, ImageDraw, ImageFilter

from vian_studio.rendering.look_layout import text_box
from vian_studio.rendering.look_motion import FADE_OUT_MS, _n, _overlay, _s, _source, fitted
from vian_studio.rendering.subtitles import REF_HEIGHT, REF_WIDTH, SAFE_ZONE, TextLayouter
from vian_studio.rendering.text_looks import ACCENT_RGB, DARK

if TYPE_CHECKING:
    from vian_studio.planning.schemas import Annotation, Timeline

Point = tuple[float, float]
Box = tuple[float, float, float, float]  # left, top, right, bottom (reference px)

SS = 2  # supersampling of the drawing
RING_BASE_H = 360.0  # px, the height of a ring at scale 1; its width is this times its aspect
STROKE = 14.0  # px, the pen
STROKE_SCALE_MIN, STROKE_SCALE_MAX = 0.7, 1.5  # how far the scale changes the pen
ARROW_LEN = 300.0  # px, a free arrow (no target) at scale 1
ARROW_GAP = 16.0  # px between a text box (or the target) and the arrow
ARROW_MIN_LEN = 90.0  # a shorter arrow is not drawn
HEAD_LEN = 58.0
HEAD_SPREAD = 0.52  # radians each wing leans from the shaft
SHADOW_PAD = 12
RING_DISH_ASPECT = 1.3  # a ring round a dish
DEFAULT_ACCENT = "earth_orange"  # a pen that shows on a dish picture and on a plain one
RING_DRAW_MS, ARROW_DRAW_MS = 800, 650
DRAW_DELAY_MS = 150
FADE_IN_MS = 250  # when it is not drawn on
EDGE_SOFT = 0.05  # share of the sweep the edge of the mask is soft over
MIN_LIFE_MS = 500  # an annotation with less than this on screen is left out


# ---------------------------------------------------------------------- geometry


@dataclass(frozen=True)
class AnnotationSpec:
    """What is drawn, in reference px. A ring: centred on (x, y). An arrow: from `tail` (or, with
    none, (x, y)) to `tip` (or, with none, `ARROW_LEN` * scale away, pointing down turned by
    `rotation`)."""

    kind: str
    x: float
    y: float
    scale: float
    rotation: float
    aspect: float
    rgb: tuple[int, int, int]
    seed: int
    tail: Point | None = None
    tip: Point | None = None

    @property
    def pen(self) -> float:
        return STROKE * min(STROKE_SCALE_MAX, max(STROKE_SCALE_MIN, self.scale))


def _turn(dx: float, dy: float, degrees: float) -> Point:
    """(dx, dy) turned clockwise on the screen (y points down) by `degrees`."""
    r = math.radians(degrees)
    return dx * math.cos(r) - dy * math.sin(r), dx * math.sin(r) + dy * math.cos(r)


def safe_rect() -> Box:
    """(left, top, right, bottom) of the safe zone in the 1080x1920 frame."""
    margin = max(SAFE_ZONE.left, SAFE_ZONE.right)
    return margin, SAFE_ZONE.top, REF_WIDTH - margin, REF_HEIGHT - SAFE_ZONE.bottom


def _phases(seed: int) -> tuple[float, float, float]:
    """Three phases in 0..2pi from the seed (the wobble of the hand)."""
    return tuple(  # type: ignore[return-value]
        ((seed >> shift) & 0xFF) / 255 * 2 * math.pi for shift in (0, 8, 16)
    )


def ring_start(seed: int) -> float:
    """Where the first stroke of a ring starts, as an angle round the ellipse (radians)."""
    return math.radians(-125 + ((seed >> 24) & 0x3F) / 63 * 40)


def _ellipse_stroke(
    spec: AnnotationSpec, start: float, sweep: float, grow: tuple[float, float], phase: float
) -> list[Point]:
    a = RING_BASE_H * spec.aspect * spec.scale / 2
    b = RING_BASE_H * spec.scale / 2
    p1, p2, _ = _phases(spec.seed)
    steps = max(24, round(math.degrees(sweep) / 4))
    points: list[Point] = []
    for i in range(steps + 1):
        t = i / steps
        theta = start + sweep * t
        wobble = 1 + 0.028 * math.sin(2 * theta + p1 + phase) + 0.018 * math.sin(3 * theta + p2)
        k = (grow[0] + (grow[1] - grow[0]) * t) * wobble
        dx, dy = _turn(a * k * math.cos(theta), b * k * math.sin(theta), spec.rotation)
        points.append((spec.x + dx, spec.y + dy))
    return points


def _quadratic(p0: Point, ctrl: Point, p2: Point, steps: int) -> list[Point]:
    return [
        (
            (1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * ctrl[0] + t**2 * p2[0],
            (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * ctrl[1] + t**2 * p2[1],
        )
        for t in (i / steps for i in range(steps + 1))
    ]


def arrow_ends(spec: AnnotationSpec) -> tuple[Point, Point]:
    """(tail, tip) of an arrow."""
    tail = spec.tail if spec.tail is not None else (spec.x, spec.y)
    if spec.tip is not None:
        return tail, spec.tip
    dx, dy = _turn(0.0, ARROW_LEN * spec.scale, spec.rotation)  # pointing down, turned
    return tail, (tail[0] + dx, tail[1] + dy)


def spec_strokes(spec: AnnotationSpec) -> list[tuple[list[Point], float]]:
    """The paths of the picture, each with its pen width (px): a ring's two strokes, an arrow's
    shaft and head."""
    if spec.kind == "ring":
        start = ring_start(spec.seed)
        first = _ellipse_stroke(spec, start, math.radians(382), (1.0, 1.05), 0.0)
        second = _ellipse_stroke(
            spec, start + math.radians(34), math.radians(336), (1.07, 1.02), 2.1
        )
        return [(first, spec.pen), (second, spec.pen * 0.7)]
    tail, tip = arrow_ends(spec)
    length = math.dist(tail, tip)
    sign = 1 if (spec.seed >> 4) & 1 else -1
    ux, uy = (tip[0] - tail[0]) / length, (tip[1] - tail[1]) / length
    bend = 0.2 * length * sign
    ctrl = ((tail[0] + tip[0]) / 2 - uy * bend, (tail[1] + tip[1]) / 2 + ux * bend)
    shaft = _quadratic(tail, ctrl, tip, 36)
    ex, ey = shaft[-1][0] - shaft[-4][0], shaft[-1][1] - shaft[-4][1]
    heading = math.atan2(ey, ex)
    reach = HEAD_LEN * min(STROKE_SCALE_MAX, max(STROKE_SCALE_MIN, spec.scale))
    wings = [
        (
            tip[0] + reach * math.cos(heading + math.pi + side),
            tip[1] + reach * math.sin(heading + math.pi + side),
        )
        for side in (-HEAD_SPREAD, HEAD_SPREAD)
    ]
    head = [wings[0], tip, wings[1]]
    return [(shaft, spec.pen), (head, spec.pen)]


def ink_rect(spec: AnnotationSpec) -> Box:
    """The smallest upright box round the strokes (their pen included)."""
    xs, ys = [], []
    for points, pen in spec_strokes(spec):
        xs += [p[0] - pen / 2 for p in points] + [p[0] + pen / 2 for p in points]
        ys += [p[1] - pen / 2 for p in points] + [p[1] + pen / 2 for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def ink_in_safe_zone(box: Box) -> bool:
    left, top, right, bottom = safe_rect()
    return left <= box[0] and top <= box[1] and box[2] <= right and box[3] <= bottom


def _edge_point(box: Box, target: Point, gap: float) -> Point | None:
    """Where the ray from the middle of `box` towards `target` leaves the box widened by `gap`;
    None when the target is inside that widened box (or on the middle)."""
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    vx, vy = target[0] - cx, target[1] - cy
    half_w, half_h = (box[2] - box[0]) / 2 + gap, (box[3] - box[1]) / 2 + gap
    reach = min(
        half_w / abs(vx) if vx else math.inf,
        half_h / abs(vy) if vy else math.inf,
    )
    if reach >= 1:
        return None
    return cx + vx * reach, cy + vy * reach


def resolve(annotation: "Annotation", text: Box | None) -> AnnotationSpec | str:
    """What to draw for `annotation`, or why nothing is drawn. `text` is the box of the text the
    annotation names (`text_ref`): None when that text is not on screen as a box."""
    place = annotation.placement
    x, y = place.x * REF_WIDTH, place.y * REF_HEIGHT
    rgb = ACCENT_RGB[annotation.color or DEFAULT_ACCENT]
    seed = zlib.crc32(f"{annotation.kind}|{round(x)}|{round(y)}|{annotation.aspect}".encode())
    base = AnnotationSpec(
        annotation.kind, x, y, place.scale, place.rotation, annotation.aspect, rgb, seed
    )
    if annotation.kind == "ring":
        return base
    target: Point | None = None
    if annotation.target is not None:
        target = annotation.target.x * REF_WIDTH, annotation.target.y * REF_HEIGHT
    tail: Point | None = None
    if annotation.text_ref is not None:
        if text is None or target is None:
            return "the text of the arrow is not drawn"
        tail = _edge_point(text, target, ARROW_GAP)
        if tail is None:
            return "the target is inside the text box"
    start = tail if tail is not None else (x, y)
    tip: Point | None = None
    if target is not None:
        length = math.dist(start, target)
        if length < ARROW_MIN_LEN + ARROW_GAP:
            return "the arrow would be too short"
        k = (length - ARROW_GAP) / length  # it stops short of the target
        tip = start[0] + (target[0] - start[0]) * k, start[1] + (target[1] - start[1]) * k
    spec = AnnotationSpec(**{**base.__dict__, "tail": tail, "tip": tip})
    if tip is None:
        _, free_tip = arrow_ends(spec)
        if ARROW_LEN * place.scale < ARROW_MIN_LEN or math.dist(start, free_tip) < ARROW_MIN_LEN:
            return "the arrow would be too short"
    return spec


def ring_at_dish(point: tuple[float, float]) -> "Annotation":
    """A ring round a dish whose centre is `point` (a fraction of the frame: `dish_center` of the
    scene's regions), a little wider than tall like a plate seen from above at an angle. The
    centre is moved in until the ring lies in the safe zone, so a dish near the edge still gets
    one. This is what a "Khoanh món" suggestion places when the owner takes it."""
    from vian_studio.planning.schemas import Annotation  # local: schemas imports rendering

    left, top, right, bottom = safe_rect()
    half_w = RING_BASE_H * RING_DISH_ASPECT / 2 + STROKE
    half_h = RING_BASE_H / 2 + STROKE
    x = min(max(point[0] * REF_WIDTH, left + half_w * 1.1), right - half_w * 1.1)
    y = min(max(point[1] * REF_HEIGHT, top + half_h * 1.1), bottom - half_h * 1.1)
    return Annotation.model_validate(
        {
            "kind": "ring",
            "placement": {"x": round(x / REF_WIDTH, 4), "y": round(y / REF_HEIGHT, 4)},
            "aspect": RING_DISH_ASPECT,
        }
    )


# ---------------------------------------------------------------------- the picture


@dataclass(frozen=True)
class AnnotationPicture:
    """The PNG and where it goes (reference px): the canvas (`left`, `top`, `width`, `height`), the
    ink inside it and how it is drawn on (`sweep`: ring = (centre x, centre y, start angle) in
    picture px, 0; arrow = (ux, uy, smallest projection, span))."""

    png: bytes
    left: int
    top: int
    width: int
    height: int
    ink: Box
    kind: str
    sweep: tuple[float, float, float, float]


def _even(value: float) -> int:
    return int(math.ceil(value / 2) * 2)


@lru_cache(maxsize=64)
def draw_annotation(spec: AnnotationSpec) -> AnnotationPicture:
    """The PNG of `spec`: ink in the pen colour over a soft dark shadow (so it reads on a pale
    plate and on a dark one), on a transparent canvas as big as the ink plus a margin."""
    strokes = spec_strokes(spec)
    ink = ink_rect(spec)
    margin = SHADOW_PAD
    left, top = math.floor(ink[0] - margin), math.floor(ink[1] - margin)
    width = _even(ink[2] + margin - left)
    height = _even(ink[3] + margin - top)
    size = (width * SS, height * SS)

    def layer(colour: tuple[int, int, int, int], extra: float, shift: float) -> Image.Image:
        image = Image.new("RGBA", size, (0, 0, 0, 0))
        pen = ImageDraw.Draw(image)
        for points, width_px in strokes:
            line = [((x - left) * SS, (y - top + shift) * SS) for x, y in points]
            w = max(2, round((width_px + extra) * SS))
            pen.line(line, fill=colour, width=w, joint="curve")
            for x, y in (line[0], line[-1]):
                pen.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=colour)
        return image

    shadow = layer((*DARK, 150), 6, 4).filter(ImageFilter.GaussianBlur(3 * SS))
    shadow.alpha_composite(layer((*spec.rgb, 255), 0, 0))
    picture = shadow.resize((width, height), Image.Resampling.LANCZOS)
    out = BytesIO()
    picture.save(out, format="PNG", optimize=False, compress_level=6)
    sweep: tuple[float, float, float, float]
    if spec.kind == "ring":
        first = strokes[0][0][0]
        cx, cy = spec.x - left, spec.y - top
        sweep = (cx, cy, math.atan2(first[1] - spec.y, first[0] - spec.x), 0.0)
    else:
        tail, tip = arrow_ends(spec)
        length = math.dist(tail, tip)
        ux, uy = (tip[0] - tail[0]) / length, (tip[1] - tail[1]) / length
        corners = [(0, 0), (width, 0), (0, height), (width, height)]
        proj = [x * ux + y * uy for x, y in corners]
        sweep = (ux, uy, min(proj), max(proj) - min(proj))
    return AnnotationPicture(out.getvalue(), left, top, width, height, ink, spec.kind, sweep)


# ---------------------------------------------------------------------- what the video draws


@dataclass(frozen=True)
class AnnotationPlan:
    """An annotation the renderer draws: its clip, its picture and when it is on screen."""

    clip: int
    index: int  # in the clip's `annotations`
    picture: AnnotationPicture
    start_ms: int  # on the video's clock
    life_ms: int
    draw_on: bool

    @property
    def file_name(self) -> str:
        return f"annotation_{self.clip:02d}_{self.index}.png"


@dataclass(frozen=True)
class AnnotationProblem:
    clip: int
    index: int
    code: str  # annotation_skipped
    message: str

    @property
    def path(self) -> str:
        return f"tracks.video[{self.clip}].annotations[{self.index}]"


def place_annotations(
    timeline: "Timeline",
    layouter: TextLayouter,
    pack: str | None,
    body_ms: int | None = None,
    dish_focus: Mapping[str, tuple[float, float]] | None = None,
) -> tuple[list[AnnotationPlan], list[AnnotationProblem]]:
    """The annotations of every clip as pictures with their time on screen, and the ones that are
    left out (the text of an arrow is not a box, the target is inside the text, the ink leaves the
    safe zone, too short on screen). The renderer and the render validator both use this."""
    plans: list[AnnotationPlan] = []
    problems: list[AnnotationProblem] = []
    texts = timeline.tracks.text
    for clip_index, clip in enumerate(timeline.tracks.video):
        for index, annotation in enumerate(clip.annotations or []):
            box: Box | None = None
            if annotation.text_ref is not None and annotation.text_ref < len(texts):
                layout = text_box(texts[annotation.text_ref], pack, True, layouter)
                if layout.fits:
                    box = tuple(float(v) for v in layout.bounds)  # type: ignore[assignment]
            spec = resolve(annotation, box)
            if isinstance(spec, str):
                problems.append(AnnotationProblem(clip_index, index, "annotation_skipped", spec))
                continue
            if not ink_in_safe_zone(ink_rect(spec)):
                problems.append(
                    AnnotationProblem(
                        clip_index,
                        index,
                        "annotation_skipped",
                        "its strokes leave the safe zone of the frame",
                    )
                )
                continue
            start = annotation.start_ms or 0
            end = min(annotation.end_ms or clip.duration_ms, clip.duration_ms)
            life = end - start
            if body_ms is not None:
                life = min(life, body_ms - (clip.timeline_in_ms + start))
            if life < MIN_LIFE_MS:
                problems.append(
                    AnnotationProblem(
                        clip_index, index, "annotation_skipped", "it is on screen too briefly"
                    )
                )
                continue
            plans.append(
                AnnotationPlan(
                    clip_index,
                    index,
                    draw_annotation(spec),
                    clip.timeline_in_ms + start,
                    life,
                    annotation.draw_on,
                )
            )
    note_arrows(timeline, layouter, pack, body_ms, dish_focus or {}, plans, problems)
    return plans, problems


NOTE_LOOK = "18"  # "Ghi chú + mũi tên": the note's own arrow, drawn here
NOTE_ARROW_DELAY_MS = 500  # the arrow starts after the note has popped
NOTE_NUMBER = 100  # an arrow of a note is numbered from here (apart from the clip's own)


def note_arrows(
    timeline: "Timeline",
    layouter: TextLayouter,
    pack: str | None,
    body_ms: int | None,
    dish_focus: Mapping[str, tuple[float, float]],
    plans: list[AnnotationPlan],
    problems: list[AnnotationProblem],
) -> None:
    """Look 18 is a note and an arrow: for every text with it, an arrow from the edge of the
    note to the dish of the clip the note starts over (`dish_focus`: the clip's scene -> the
    dish's centre) or, when the clip has none, straight down from the note. It is drawn on after
    the note has popped, in the note's accent colour (cream by default) and goes with the note or
    the clip, whichever is first. A note whose arrow cannot be drawn keeps its text."""
    from vian_studio.planning.schemas import Annotation  # local: schemas imports rendering

    for index, overlay in enumerate(timeline.tracks.text):
        if overlay.look != NOTE_LOOK:
            continue
        clip_index = next(
            (
                i
                for i, clip in enumerate(timeline.tracks.video)
                if clip.timeline_in_ms <= overlay.start_ms < clip.timeline_in_ms + clip.duration_ms
            ),
            None,
        )
        layout = text_box(overlay, pack, True, layouter)
        if clip_index is None or not layout.fits:
            continue
        clip = timeline.tracks.video[clip_index]
        left, top, right, bottom = (float(v) for v in layout.bounds)
        dish = dish_focus.get(clip.scene_id)
        target = dish or ((left + right) / 2 / REF_WIDTH, (bottom + ARROW_LEN) / REF_HEIGHT)
        mark = Annotation.model_validate(
            {
                "kind": "arrow",
                "placement": {"x": target[0], "y": target[1]},
                "text_ref": index,
                "target": {"x": target[0], "y": target[1]},
                "color": overlay.accent or "beige",
            }
        )
        number = NOTE_NUMBER + index
        spec = resolve(mark, (left, top, right, bottom))
        why = spec if isinstance(spec, str) else None
        if not isinstance(spec, str) and not ink_in_safe_zone(ink_rect(spec)):
            why = "its strokes leave the safe zone of the frame"
        start = overlay.start_ms + NOTE_ARROW_DELAY_MS
        end = min(overlay.end_ms, clip.timeline_in_ms + clip.duration_ms)
        if body_ms is not None:
            end = min(end, body_ms)
        if why is None and end - start < MIN_LIFE_MS:
            why = "it is on screen too briefly"
        if isinstance(spec, str) or why is not None:
            problems.append(AnnotationProblem(clip_index, number, "annotation_skipped", why or ""))
            continue
        plans.append(
            AnnotationPlan(clip_index, number, draw_annotation(spec), start, end - start, True)
        )


# ---------------------------------------------------------------------- FFmpeg


def draw_on_geq(picture: AnnotationPicture, scale: float, dur_ms: int, fps: int) -> str:
    """The geq of the draw-on over its stream (time T from 0 at the start of the sweep): the
    alpha grows from where the pen starts. A ring is swept round its centre, an arrow along its
    direction."""
    last = max(0.001, dur_ms / 1000 - 1 / fps)
    p = f"clip(T/{_n(last)},0,1)"
    e = f"(1-pow(1-{p},2))"  # out-quad: the pen is quick at first
    soft = EDGE_SOFT
    if picture.kind == "ring":
        cx, cy, start, _ = picture.sweep
        turn = f"(mod(atan2(Y-{_n(cy * scale)},X-{_n(cx * scale)})-{_n(start)}+4*PI,2*PI)/(2*PI))"
        edge = f"clip(({e}*{_n(1 + soft)}-{turn})/{_n(soft)},0,1)"
    else:
        ux, uy, low, span = picture.sweep
        along = f"((X*{_n(ux)}+Y*{_n(uy)})-{_n(low * scale)})"
        reach = _n(span * scale)
        edge = f"clip(({e}*{reach}*{_n(1 + soft)}-{along})/{_n(span * scale * soft)},0,1)"
    return f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='alpha(X,Y)*{edge}'"


def annotation_chains(
    plan: AnnotationPlan, source: int, scale: float, fps: int, head: str, number: int
) -> tuple[list[str], str]:
    """The chains that draw one annotation over `head`; returns them and the last label
    (van<number>). Times are on the video's clock (`setpts`); a draw-on is a geq on a stream cut
    to its window, then the still picture takes over."""
    picture = plan.picture
    steps, _ = _source(source, plan.life_ms, fps, (picture.width, picture.height), scale)
    fade_out = min(FADE_OUT_MS, plan.life_ms // 2)
    if fade_out > 0:
        steps.append(f"fade=t=out:st={_s(plan.life_ms - fade_out)}:d={_s(fade_out)}:alpha=1")
    x = f"{_n(picture.left * scale)}"
    y = f"{_n(picture.top * scale)}"
    out = f"van{number}"
    n = number
    if not plan.draw_on:
        fade_in = min(FADE_IN_MS, plan.life_ms // 2)
        if fade_in > 0:
            steps.append(f"fade=t=in:st=0:d={_s(fade_in)}:alpha=1")
        steps.append(f"setpts=PTS+{_s(plan.start_ms)}/TB[an{n}]")
        return [",".join(steps), _overlay(head, f"an{n}", out, x, y)], out
    draw_ms = RING_DRAW_MS if picture.kind == "ring" else ARROW_DRAW_MS
    at, dur = fitted(DRAW_DELAY_MS, draw_ms, plan.life_ms)
    chains = [",".join([*steps, f"split=2[aa{n}][ab{n}]"])]
    chains.append(
        f"[aa{n}]trim=start={_s(at)}:duration={_s(dur)},setpts=PTS-STARTPTS,"
        f"{draw_on_geq(picture, scale, dur, fps)},setpts=PTS+{_s(plan.start_ms + at)}/TB[ap{n}]"
    )
    chains.append(f"[ab{n}]trim=start={_s(at + dur)},setpts=PTS+{_s(plan.start_ms)}/TB[ah{n}]")
    chains.append(_overlay(head, f"ap{n}", f"ao{n}", x, y, last=False))
    chains.append(_overlay(f"ao{n}", f"ah{n}", out, x, y))
    return chains, out
