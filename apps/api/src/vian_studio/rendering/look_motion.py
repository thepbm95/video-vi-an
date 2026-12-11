"""The motion of the text looks that move by more than fade, pop or up (T11e).

A look is one picture (a PNG, text_looks) or, for 9, 10, 27 and 30, several (LookPiece). Its
motion is named after the look (OWN_MOTION); an overlay whose animation is fade, pop or slide_in
keeps that generic motion (filtergraph.LOOK_MOTIONS), any other animation gives the look its own.
Everything here only builds filter strings: the pictures are inputs, no text enters an expression.

- wipe (11, 14, 23, 25): geq lowers the alpha of the picture right of (or below) a soft moving edge,
  only while the wipe runs (Wipe.dur_ms); the picture, held still, takes over after it. The geq
  stream is cut to that window, so the cost grows with the window and the picture's size, not
  with the length of the overlay.
- shine (20, 31): a white band crosses the picture once (geq on a stream cut to the sweep's
  window) over the picture, which has a motion of its own (zoom for 20, up for 31).
- stamp (13): the picture lands from 1.6 times its size; zoom (20) from 1.06; elastic (16c, 29):
  it stretches sideways past its size and settles; split (28): the upper half slides in from the
  left and the lower half from the right.
- pieces: 9 words pop in one after the other, 10 letters drop (bounce), 27 words flip about their
  horizontal axis (perspective), 30 counts through the numbers up to the one in the text, which
  pops, and then the text slides in.

Times are on the overlay's own clock and shrink together when the overlay is short, so the
motion always ends before the overlay does.

A video keeps few of the looks that cost render time (EXPENSIVE_LOOKS): capped_indices.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from vian_studio.rendering.look_layout import LookText, look_text
from vian_studio.rendering.text_looks import EXPENSIVE_LOOKS
from vian_studio.rendering.text_looks_more import LookPiece

if TYPE_CHECKING:
    from vian_studio.planning.schemas import TextOverlay

FADE_OUT_MS = 300  # how long the picture fades at the end of its overlay
FADE_IN_MS = 300
GEQ_FRAMES_MARGIN = 1  # frames: the wipe reaches its end on the last frame of its window
MAX_PIECES = 30  # more pieces than this (a long sentence by letters): the whole picture fades
HOLD_SHARE = 0.75  # the motion takes at most this share of the overlay

# look -> its own motion
OWN_MOTION: dict[str, str] = {
    "8": "up",
    "11": "wipe",
    "12": "blur",
    "13": "stamp",
    "14": "wipe",
    "16b": "up",
    "16c": "elastic",
    "17": "pop",
    "18": "pop",
    "20": "zoom",
    "23": "wipe",
    "25": "wipe",
    "26": "pieces",
    "28": "split",
    "29": "elastic",
    "31": "up",
    "9": "pieces",
    "10": "pieces",
    "27": "pieces",
    "30": "pieces",
}
# motions that filtergraph draws with its own generic code (none, fade, pop, up)
GENERIC_MOTIONS = frozenset({"none", "fade", "pop", "up"})


@dataclass(frozen=True)
class Wipe:
    axis: str  # "x": left to right, "y": top to bottom
    soft: int  # px (1080 frame) of the soft edge
    slant: float  # x shift per y px: a slanted edge (x axis only)
    start_ms: int
    dur_ms: int
    ease: str  # "lin" or "cubic" (out)


@dataclass(frozen=True)
class Shine:
    start_ms: int
    dur_ms: int
    band: int  # px (1080 frame) half width of the band
    slant: float
    peak: float  # alpha of the white at the middle of the band


WIPES: dict[str, Wipe] = {
    "11": Wipe("x", 70, 0.0, 150, 900, "cubic"),
    "14": Wipe("x", 60, 0.35, 250, 900, "lin"),
    "23": Wipe("y", 70, 0.0, 150, 1200, "lin"),
    "25": Wipe("x", 60, 0.55, 300, 1500, "lin"),
}
SHINES: dict[str, Shine] = {
    "20": Shine(1100, 1000, 110, 0.45, 0.9),
    "31": Shine(900, 900, 100, 0.5, 0.95),
}
# blur to sharp (12): the picture's blur steps down in windows of BLUR_STEP_MS (gblur sigma at the
# 1080-wide frame), then it is whole; the whole motion takes at most HOLD_SHARE of its life
BLUR_SIGMAS = (16.0, 10.0, 6.0, 3.0, 1.2)
BLUR_STEP_MS = 150
BLUR_FADE_MS = 300
# a scramble (26) shows each picture this long; the last (resting) picture stays
SCRAMBLE_FIRST_MS, SCRAMBLE_STEP_MS = 100, 70
# the time a base motion takes, ms
STAMP_MS, ZOOM_MS, ELASTIC_MS, SPLIT_MS, SPLIT_AT_MS = 420, 700, 900, 600, 150
UP_PX, UP_MS = 60, 450  # the same rise as the generic up


def _s(ms: float) -> str:
    return f"{ms / 1000:.3f}"


def _n(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".") or "0"


def capped_indices(looks: Sequence[str | None], limit: int) -> frozenset[int]:
    """The positions of the looks that go over the cost cap: of the looks in EXPENSIVE_LOOKS (None
    = a text without one), the first `limit` stay and the others are capped."""
    kept = 0
    capped: set[int] = set()
    for index, look in enumerate(looks):
        if look in EXPENSIVE_LOOKS:
            if kept < limit:
                kept += 1
            else:
                capped.add(index)
    return frozenset(capped)


# an overlay with one of these animations keeps the generic motion of that name
GENERIC_CHOICES = ("fade", "pop", "slide_in")


USER_EXPENSIVE_LOOKS = 2  # in all, in a video that has a text of a person's own (origin 'user')


def _costly(overlays: "Sequence[TextOverlay]", pack: str | None) -> list[str | None]:
    """The look of each overlay that costs render time and is drawn with its own motion; None for
    one that costs nothing (a fade, a pop or a slide was asked for, or its look is not drawn)."""
    return [
        overlay.look
        if overlay.look in EXPENSIVE_LOOKS
        and overlay.animation not in GENERIC_CHOICES
        and isinstance(look_text(overlay, pack), LookText)
        else None
        for overlay in overlays
    ]


def expensive_limit(overlays: "Sequence[TextOverlay]", limit: int) -> int:
    """How many costly looks the video keeps in all: `limit` (what the planner may choose), or two
    when a costly look is a person's own text (origin 'user') and the setting allows any."""
    if limit <= 0:
        return limit
    if any(o.origin == "user" and o.look in EXPENSIVE_LOOKS for o in overlays):
        return max(limit, USER_EXPENSIVE_LOOKS)
    return limit


def capped_overlays(
    overlays: "Sequence[TextOverlay]", pack: str | None, limit: int
) -> frozenset[int]:
    """The overlays whose costly look (EXPENSIVE_LOOKS) goes over the cap of `limit` per video:
    the first `limit` looks that are drawn and move by their own motion stay, the rest are drawn
    with a fade. An overlay that asked for a fade, a pop or a slide, or whose look is not drawn
    (plain text instead), costs nothing and takes no place. The renderer and the render
    validator both use this, so both name the same overlays.

    A text a person wrote or edited (origin 'user') is served first, and with one of them the video
    keeps up to `expensive_limit` (two) costly looks in all: theirs, then the AI's, in order."""
    costly = _costly(overlays, pack)
    own = [i for i, look in enumerate(costly) if look is not None and overlays[i].origin == "user"]
    if not own or limit <= 0:  # no person's costly look: the AI's cap, as before
        return capped_indices(costly, limit)
    total = expensive_limit(overlays, limit)
    kept = set(own[:total])
    room = min(limit, total - len(kept))
    others = [i for i, look in enumerate(costly) if look is not None and i not in kept]
    kept |= set(others[: max(0, room)])
    return frozenset(i for i, look in enumerate(costly) if look is not None and i not in kept)


def fitted(start_ms: int, dur_ms: int, life_ms: int) -> tuple[int, int]:
    """(start, duration) shrunk together so that the motion ends within HOLD_SHARE of the life."""
    end = start_ms + dur_ms
    factor = min(1.0, HOLD_SHARE * life_ms / end) if end else 1.0
    return round(start_ms * factor), max(1, round(dur_ms * factor))


# ---- expressions --------------------------------------------------------------------------------
def _p(var: str, start: float, dur: float) -> str:
    return f"clip(({var}-{_n(start)})/{_n(dur)},0,1)"


def _out_cubic(p: str) -> str:
    return f"(1-pow(1-{p},3))"


def _out_back(p: str, c: float) -> str:
    q = f"({p}-1)"
    return f"(1+{_n(c + 1)}*{q}*{q}*{q}+{_n(c)}*{q}*{q})"


def _out_bounce(p: str) -> str:
    n1, d1 = 7.5625, 2.75
    return (
        f"if(lt({p},{_n(1 / d1)}),{n1}*{p}*{p},"
        f"if(lt({p},{_n(2 / d1)}),{n1}*({p}-{_n(1.5 / d1)})*({p}-{_n(1.5 / d1)})+0.75,"
        f"if(lt({p},{_n(2.5 / d1)}),{n1}*({p}-{_n(2.25 / d1)})*({p}-{_n(2.25 / d1)})+0.9375,"
        f"{n1}*({p}-{_n(2.625 / d1)})*({p}-{_n(2.625 / d1)})+0.984375)))"
    )


def wipe_geq(wipe: Wipe, scale: float, dur_ms: int, fps: int) -> str:
    """The geq of a wipe over its stream (time T from 0 at the start of the window)."""
    soft = max(1, round(wipe.soft * scale))
    last = max(0.001, dur_ms / 1000 - GEQ_FRAMES_MARGIN / fps)
    p = f"clip(T/{_n(last)},0,1)"
    e = p if wipe.ease == "lin" else _out_cubic(p)
    if wipe.axis == "y":
        edge = f"clip((((H+{soft})*{e})-Y)/{soft},0,1)"
    else:
        k = _n(wipe.slant)
        edge = f"clip((((W+{soft}+{k}*H)*{e})-(X+{k}*Y))/{soft},0,1)"
    return f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='alpha(X,Y)*{edge}'"


def shine_geq(shine: Shine, scale: float, dur_ms: int, fps: int) -> str:
    """The geq of the sheen: white where the band is, over the letters' own alpha."""
    band = max(2, round(shine.band * scale))
    k = _n(shine.slant)
    last = max(0.001, dur_ms / 1000 - GEQ_FRAMES_MARGIN / fps)
    pos = f"(-{band}+((W+{k}*H+2*{band})*clip(T/{_n(last)},0,1)))"
    edge = f"clip(1-abs((X+{k}*(H-Y))-{pos})/{band},0,1)"
    return f"geq=r='255':g='252':b='235':a='alpha(X,Y)*{_n(shine.peak)}*{edge}'"


# ---- one picture --------------------------------------------------------------------------------
def _source(
    source: int, life_ms: int, fps: int, ref: tuple[int, int], scale: float
) -> tuple[list[str], tuple[int, int]]:
    """The steps that turn an input picture into a stream of its life at the render size."""
    width, height = max(2, round(ref[0] * scale)), max(2, round(ref[1] * scale))
    steps = [
        f"[{source}:v:0]format=rgba",
        f"loop=loop={math.ceil(life_ms / 1000 * 50) + 5}:size=1",
        f"trim=duration={_s(life_ms)}",
        f"fps={fps}",
        "setpts=PTS-STARTPTS",
    ]
    if (width, height) != ref:
        steps.append(f"scale={width}:{height}:flags=lanczos")
    return steps, (width, height)


def _overlay(head: str, label: str, out: str, x: str, y: str, last: bool = True) -> str:
    tail = ",format=yuv420p" if last else ""
    return f"[{head}][{label}]overlay=x='{x}':y='{y}':eof_action=pass:format=auto{tail}[{out}]"


def _grow(kind: str, size: tuple[int, int], life_ms: int) -> tuple[list[str], int]:
    """Steps (scale per frame, fade in) of the base motions stamp, zoom and elastic, and the ms
    they take."""
    width, height = size
    if kind == "stamp":
        k = f"(1+0.6*pow(1-{_p('t', 0, STAMP_MS / 1000)},6))"
        scaled = f"scale=w='max(2,round({width}*{k}))':h='max(2,round({height}*{k}))'"
        return [f"{scaled}:eval=frame:flags=lanczos", "fade=t=in:st=0:d=0.07:alpha=1"], STAMP_MS
    if kind == "zoom":
        k = f"(1+0.06*(1-{_out_cubic(_p('t', 0, ZOOM_MS / 1000))}))"
        scaled = f"scale=w='max(2,round({width}*{k}))':h='max(2,round({height}*{k}))'"
        return [f"{scaled}:eval=frame:flags=lanczos", "fade=t=in:st=0:d=0.2:alpha=1"], ZOOM_MS
    p = _p("t", 0, ELASTIC_MS / 1000)  # elastic
    el = f"if(gte({p},1),1,pow(2,-10*{p})*sin(({p}*10-0.75)*2.0944)+1)"
    scaled = (
        f"scale=w='max(2,round({width}*max(0.02,{el})))':"
        f"h='max(2,round({height}*(1+(1-{el})*0.28)))'"
    )
    return [f"{scaled}:eval=frame:flags=lanczos", "fade=t=in:st=0:d=0.2:alpha=1"], ELASTIC_MS


def layer_chains(
    *,
    number: int,
    source: int,
    ref: tuple[int, int],
    centre: tuple[float, float],
    scale: float,
    fps: int,
    head: str,
    life_ms: int,
    start_ms: int,
    motion: str,
    wipe: Wipe | None,
    shine: Shine | None,
) -> tuple[list[str], str]:
    """The chains of one picture whose motion is wipe, split, stamp, zoom, elastic or up with a
    shine over it; returns them and the label of the video with the picture overlaid
    (vlk<number>). The picture is a stream of its life at the render size; its fade out is the
    last step before anything moves it."""
    prefix, (width, height) = _source(source, life_ms, fps, ref, scale)
    fade_out = min(FADE_OUT_MS, life_ms // 2)
    if fade_out > 0:
        prefix.append(f"fade=t=out:st={_s(life_ms - fade_out)}:d={_s(fade_out)}:alpha=1")
    cx, cy = _n(centre[0] * scale), _n(centre[1] * scale)
    x = f"{cx}-overlay_w/2"
    y = f"{cy}-overlay_h/2"
    out = f"vlk{number}"
    n = number
    chains: list[str] = []
    if motion == "wipe" and wipe is not None:
        at, dur = fitted(wipe.start_ms, wipe.dur_ms, life_ms)
        chains.append(",".join([*prefix, f"split=2[wa{n}][wb{n}]"]))
        chains.append(
            f"[wa{n}]trim=start={_s(at)}:duration={_s(dur)},setpts=PTS-STARTPTS,"
            f"{wipe_geq(wipe, scale, dur, fps)},setpts=PTS+{_s(start_ms + at)}/TB[wp{n}]"
        )
        chains.append(f"[wb{n}]trim=start={_s(at + dur)},setpts=PTS+{_s(start_ms)}/TB[wh{n}]")
        chains.append(_overlay(head, f"wp{n}", f"wo{n}", x, y, last=False))
        chains.append(_overlay(f"wo{n}", f"wh{n}", out, x, y))
        return chains, out
    if motion == "blur":
        step = fitted(0, BLUR_STEP_MS * len(BLUR_SIGMAS), life_ms)[1] // len(BLUR_SIGMAS)
        step = max(1, step)
        steps_in = [*prefix, f"fade=t=in:st=0:d={_s(min(BLUR_FADE_MS, life_ms // 2))}:alpha=1"]
        chains.append(
            ",".join([*steps_in, f"split={len(BLUR_SIGMAS) + 1}"])
            + "".join(f"[bl{n}_{i}]" for i in range(len(BLUR_SIGMAS) + 1))
        )
        shown = head
        for i, sigma in enumerate(BLUR_SIGMAS):
            chains.append(
                f"[bl{n}_{i}]trim=start={_s(i * step)}:duration={_s(step)},setpts=PTS-STARTPTS,"
                f"gblur=sigma={_n(sigma * scale)}:steps=2,"
                f"setpts=PTS+{_s(start_ms + i * step)}/TB[bw{n}_{i}]"
            )
            chains.append(_overlay(shown, f"bw{n}_{i}", f"bo{n}_{i}", x, y, last=False))
            shown = f"bo{n}_{i}"
        sharp = len(BLUR_SIGMAS)
        chains.append(
            f"[bl{n}_{sharp}]trim=start={_s(sharp * step)},"
            f"setpts=PTS+{_s(start_ms + sharp * step)}/TB[bh{n}]"
        )
        chains.append(_overlay(shown, f"bh{n}", out, x, y))
        return chains, out
    if motion == "split":
        at, dur = fitted(SPLIT_AT_MS, SPLIT_MS, life_ms)
        end = at + dur
        cut = max(1, height // 2)
        shift = f"setpts=PTS+{_s(start_ms)}/TB"
        chains.append(",".join([*prefix, f"split=3[sa{n}][sb{n}][sc{n}]"]))
        chains.append(f"[sa{n}]trim=duration={_s(end)},crop=iw:{cut}:0:0,{shift}[spa{n}]")
        chains.append(f"[sb{n}]trim=duration={_s(end)},crop=iw:ih-{cut}:0:{cut},{shift}[spb{n}]")
        chains.append(f"[sc{n}]trim=start={_s(end)},{shift}[spc{n}]")
        ease = _out_cubic(_p("t", (start_ms + at) / 1000, dur / 1000))
        reach = _n(1080 * scale)
        left = f"{cx}-overlay_w/2-{reach}*(1-{ease})"
        right = f"{cx}-overlay_w/2+{reach}*(1-{ease})"
        chains.append(_overlay(head, f"spa{n}", f"soa{n}", left, y, last=False))
        chains.append(
            _overlay(f"soa{n}", f"spb{n}", f"sob{n}", right, f"{cy}-{_n(height / 2)}+{cut}", False)
        )
        chains.append(_overlay(f"sob{n}", f"spc{n}", out, x, y))
        return chains, out
    # a base motion: up, stamp, zoom or elastic, with a shine over it or not
    if motion == "up":
        rise = _p(f"(t-{_n(start_ms / 1000)})", 0, UP_MS / 1000)
        steps = [f"fade=t=in:st=0:d={_s(UP_MS)}:alpha=1"]
        base_y = f"{y}+{_n(UP_PX * scale)}*pow(1-{rise},3)"
    else:
        steps, _ = _grow(motion, (width, height), life_ms)
        base_y = y
    shift = f"setpts=PTS+{_s(start_ms)}/TB"
    if shine is None:
        chains.append(",".join([*prefix, *steps, f"{shift}[lk{n}]"]))
        chains.append(_overlay(head, f"lk{n}", out, x, base_y))
        return chains, out
    at, dur = fitted(shine.start_ms, shine.dur_ms, life_ms)
    chains.append(",".join([*prefix, f"split=2[ha{n}][hb{n}]"]))
    chains.append(f"[hb{n}]{','.join([*steps, shift])}[lk{n}]")
    chains.append(
        f"[ha{n}]trim=start={_s(at)}:duration={_s(dur)},setpts=PTS-STARTPTS,"
        f"{shine_geq(shine, scale, dur, fps)},setpts=PTS+{_s(start_ms + at)}/TB[sh{n}]"
    )
    chains.append(_overlay(head, f"lk{n}", f"bo{n}", x, base_y, last=False))
    chains.append(_overlay(f"bo{n}", f"sh{n}", out, x, y))
    return chains, out


# ---- pieces -------------------------------------------------------------------------------------
@dataclass(frozen=True)
class _Beat:
    """When one piece moves, on the overlay's clock: it starts at at_ms and takes dur_ms; a piece
    with hold_ms stays only that long (a number that is counted through)."""

    at_ms: int
    dur_ms: int
    hold_ms: int | None = None


PIECE_MS = {"9": 500, "10": 550, "27": 700}  # what one piece takes, by look
PIECE_FIRST = {"9": 150, "10": 120, "27": 150}
PIECE_STEP = {"9": 200, "10": 55, "27": 200}
COUNT_STEP_MS, COUNT_FIRST_MS, COUNT_POP_MS = 300, 150, 500
COUNT_TEXT_MS, COUNT_TEXT_GAP_MS, COUNT_SLIDE_PX = 450, 100, 200
DROP_PX = 150


def beats(look: str, pieces: Sequence[LookPiece], life_ms: int) -> list[_Beat]:
    """The beat of every piece, shrunk together to fit the life of the overlay."""
    raw: list[_Beat] = []
    if look == "26":  # every scrambled picture for one step, the resting one stays
        last = len(pieces) - 1
        for index, _ in enumerate(pieces):
            at = SCRAMBLE_FIRST_MS + SCRAMBLE_STEP_MS * index
            raw.append(_Beat(at, 1, None if index == last else SCRAMBLE_STEP_MS))
    elif look == "30":
        steps = sum(1 for piece in pieces if piece.kind == "count")
        final_at = COUNT_FIRST_MS + COUNT_STEP_MS * steps
        for piece in pieces:
            if piece.kind == "count":
                at = COUNT_FIRST_MS + COUNT_STEP_MS * piece.order
                raw.append(_Beat(at, 50, COUNT_STEP_MS))
            elif piece.kind == "final":
                raw.append(_Beat(final_at, COUNT_POP_MS))
            else:
                at = final_at + 150 + COUNT_TEXT_GAP_MS * piece.order
                raw.append(_Beat(at, COUNT_TEXT_MS))
    else:
        for index, _ in enumerate(pieces):
            raw.append(_Beat(PIECE_FIRST[look] + PIECE_STEP[look] * index, PIECE_MS[look]))
    end = max(beat.at_ms + beat.dur_ms for beat in raw)
    factor = min(1.0, HOLD_SHARE * life_ms / end)
    return [
        _Beat(
            round(beat.at_ms * factor),
            max(1, round(beat.dur_ms * factor)),
            None if beat.hold_ms is None else max(1, round(beat.hold_ms * factor)),
        )
        for beat in raw
    ]


def _flip(size: tuple[int, int], fps: int, dur_ms: int) -> list[str]:
    """pad (room for the turn) and perspective: the piece stands up from its horizontal axis."""
    width, height = size
    pad_x, pad_y = round(width * 0.25), round(height * 0.5)
    full_w, full_h = width + 2 * pad_x, height + 2 * pad_y
    half_w, half_h = full_w / 2, full_h / 2
    dist = _n(3.2 * half_h)
    ph = f"clip(in/{fps}/{_n(dur_ms / 1000)},0,1)"
    theta = f"(1.45*(1-{_out_back(ph, 1.2)}))"
    top = f"({dist}/({dist}+{_n(half_h)}*sin({theta})))"
    bottom = f"({dist}/({dist}-{_n(half_h)}*sin({theta})))"
    cx, cy = _n(full_w / 2), _n(full_h / 2)
    ytop = f"{cy}-{_n(half_h)}*cos({theta})*{top}"
    ybot = f"{cy}+{_n(half_h)}*cos({theta})*{bottom}"
    return [
        f"pad=w={full_w}:h={full_h}:x={pad_x}:y={pad_y}:color=black@0",
        f"perspective=x0='{cx}-{_n(half_w)}*{top}':y0='{ytop}':"
        f"x1='{cx}+{_n(half_w)}*{top}':y1='{ytop}':"
        f"x2='{cx}-{_n(half_w)}*{bottom}':y2='{ybot}':"
        f"x3='{cx}+{_n(half_w)}*{bottom}':y3='{ybot}':"
        "eval=frame:sense=destination:interpolation=linear",
    ]


def piece_chains(
    *,
    number: int,
    sources: Sequence[int],
    pieces: Sequence[LookPiece],
    look: str,
    union: tuple[int, int],
    centre: tuple[float, float],
    scale: float,
    fps: int,
    head: str,
    life_ms: int,
    start_ms: int,
) -> tuple[list[str], str]:
    """One chain and one overlay per piece (words, letters or parts of the look), each from its
    own input; returns them and the label of the last overlaid video (vlk<number>)."""
    chains: list[str] = []
    timing = beats(look, pieces, life_ms)
    left, top = centre[0] - union[0] / 2, centre[1] - union[1] / 2
    shown = head
    kept = [i for i, beat in enumerate(timing) if life_ms - beat.at_ms > 0]
    for rank, index in enumerate(kept):
        piece, beat, source = pieces[index], timing[index], sources[index]
        life = life_ms - beat.at_ms
        if beat.hold_ms is not None:
            life = min(life, beat.hold_ms)
        steps, (width, height) = _source(source, life, fps, (piece.width, piece.height), scale)
        pcx = (left + piece.x + piece.width / 2) * scale
        pcy = (top + piece.y + piece.height / 2) * scale
        x = f"{_n(pcx)}-overlay_w/2"
        y = f"{_n(pcy)}-overlay_h/2"
        clock = (start_ms + beat.at_ms) / 1000
        if piece.kind == "count":
            steps.append("fade=t=in:st=0:d=0.05:alpha=1")
        elif piece.kind == "final" or look == "9":
            p = _p("t", 0, beat.dur_ms / 1000)
            k = f"(0.6+0.4*{_out_cubic(p)})"
            steps.append(
                f"scale=w='max(2,round({width}*{k}))':h='max(2,round({height}*{k}))':"
                "eval=frame:flags=lanczos"
            )
            steps.append(f"fade=t=in:st=0:d={_s(min(100, beat.dur_ms))}:alpha=1")
        elif look == "26":
            pass  # the scrambled pictures only come and go; the resting one fades out with the text
        elif piece.kind == "text":
            steps.append(f"fade=t=in:st=0:d={_s(beat.dur_ms)}:alpha=1")
            e = _out_cubic(_p("t", clock, beat.dur_ms / 1000))
            x += f"-{_n(COUNT_SLIDE_PX * scale)}*(1-{e})"
        elif look == "10":
            steps.append("fade=t=in:st=0:d=0.07:alpha=1")
            bounce = _out_bounce(_p("t", clock, beat.dur_ms / 1000))
            y += f"-{_n(DROP_PX * scale)}*(1-{bounce})"
        else:  # 27: flip
            steps += _flip((width, height), fps, beat.dur_ms)
        fade_out = min(FADE_OUT_MS, life // 2)
        if beat.hold_ms is None and fade_out > 0:
            steps.append(f"fade=t=out:st={_s(life - fade_out)}:d={_s(fade_out)}:alpha=1")
        label = f"pc{number}_{rank}"
        chains.append(",".join([*steps, f"setpts=PTS+{_s(start_ms + beat.at_ms)}/TB[{label}]"]))
        out = f"vlk{number}" if rank == len(kept) - 1 else f"po{number}_{rank}"
        chains.append(_overlay(shown, label, out, x, y, last=rank == len(kept) - 1))
        shown = out
    return chains, shown
