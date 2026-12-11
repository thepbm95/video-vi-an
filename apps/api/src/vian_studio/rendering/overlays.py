"""Overlays the code draws on top of the joined picture (below the text): `steam` (rising hot
vapour above a dish), `glass_tag` (a frosted-glass tag with a dish name) and the checklist of the
dishes of a video. This module holds what is pure - where each goes, when it is on screen, the
chains that draw it - and `FilterGraphBuilder` places them in the graph. Reference frame 1080x1920.

Like every layer the graph only holds numbers, fixed filter names and fixed bare file names;
no text of ours or of the planner reaches an expression.
"""

import io
import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

from PIL import Image, ImageDraw

from vian_studio.rendering.collage import Rect
from vian_studio.rendering.effect_place import clamp_centre
from vian_studio.rendering.subtitles import (
    LINE_HEIGHT,
    REF_HEIGHT,
    REF_WIDTH,
    SAFE_ZONE,
    TextMeasure,
)

# ---------------------------------------------------------------------- steam
# Hot vapour over a dish (`VideoClip.steam`), made by code (spike v2 "steam_bowl", the bowl is the
# reference): two scrolling soft-noise textures (one mirrored, different speed and sway) averaged,
# thresholded to sparse wisps, shaped by a vertical/lateral envelope (fading toward the top, soft
# at the foot), enlarged and blurred a little, then used as the ALPHA of a warm white layer that is
# overlaid on the picture (the same result as the spike's screen blend of a white layer, without
# reading the picture: the layer is a source of its own, so it can start at any time without the
# picture before it waiting in a queue). Work resolution is 1/STEAM_WORK of the region.
STEAM_W = 520  # the region, reference px (the spike's bowl: 520 x 480)
STEAM_H = 480
STEAM_FOOT = 60  # the region's foot is this far ABOVE the focus: the vapour climbs off the dish
STEAM_DEFAULT_FOOT = 840  # no focus: upper middle of the frame (the foot is at this y)
STEAM_MIN_MS = 1_500  # a clip shorter than this gets no steam
STEAM_DELAY_MS = 100  # it starts this long after its clip
STEAM_MIN_AFTER_OPEN_MS = 800  # a lid moment (steam_open_ms) with less than this left: no steam
STEAM_MAX_MS = 4_000
# J2-fix round 3: steam is drawn at a fixed place, so on a moving shot it drifts off the pot. A
# clip whose steam window moves more than this (intelligence/scene_motion.camera_motion: median of
# the mean |frame - previous frame|, 0-255, at regions_motion_fps on 108x192, decoded from the
# SOURCE as the render does; the analysis proxies read ~10 % lower) gets none. Measured on the 269
# live scenes with a pot or wok box (R1c, proxies): 10/25/50/75/90 % = 3.8/7.1/12.4/17.3/24.2.
# Looked at, source scale: a claypot on a still camera with a flickering flame 8.6, a slight drift
# 8.8, slight 10.7, camera moving or busy chopsticks 12.5-13.6, the J2 demo claypot (a slow tilt
# that took the steam onto the soup bowl) 16.5. About 30 % of the pot scenes stay under it.
STEAM_MAX_CAMERA_MOTION = 10.0
STEAM_WORK = 3
STEAM_FADE_IN_S = 0.8
STEAM_FADE_OUT_S = 0.4
STEAM_SPEED = 62.0  # work px per second the wisps climb
STEAM_SWAY = 10
STEAM_THRESHOLD = 126
STEAM_GAIN = 6.0
STEAM_CELL = (7, 18)
STEAM_LATERAL = 0.8
STEAM_WISP_BLUR = 3.6
STEAM_BOOST = 2.0  # the spike's 2.25 for a bowl; thinner here (the owner found the pan too dense)
STEAM_COLOR = "0xFFF7E6"  # warm white


def _seconds(ms: float) -> str:
    return f"{ms / 1000:.3f}"


def _num(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".") or "0"


@dataclass(frozen=True)
class SteamPlan:
    """A clip's steam: the region (reference px), when it starts and how long it lives."""

    clip: int
    rect: Rect
    on_ms: int
    life_ms: int
    seed: int
    # a placed steam (`VideoClip.placements`): `rect` is the region at its size (STEAM_W x STEAM_H
    # times `size`) and the layer is turned by `turn` degrees about its centre
    size: float = 1.0
    turn: float = 0.0


def steam_rect(focus: tuple[float, float] | None) -> Rect:
    """The region the vapour fills: centred above the clip's focus (`x, y` 0-1 of the frame) with
    its foot STEAM_FOOT px above it (the wisps show in the middle and upper part of the region, so
    they stay off the food), or the upper middle of the frame when there is none; kept inside the
    frame."""
    centre: float
    foot: float
    if focus is None:
        centre, foot = REF_WIDTH / 2, STEAM_DEFAULT_FOOT
    else:
        centre, foot = focus[0] * REF_WIDTH, focus[1] * REF_HEIGHT - STEAM_FOOT
    x = min(max(round(centre - STEAM_W / 2), 0), REF_WIDTH - STEAM_W)
    y = min(max(round(foot - STEAM_H), 0), REF_HEIGHT - STEAM_H)
    return Rect(x, y, STEAM_W, STEAM_H)


def placed_steam_rect(cx: float, cy: float, size: float) -> Rect:
    """The region of a placed steam: STEAM_W x STEAM_H times `size`, centred on (`cx`, `cy`)
    (reference px) moved into the safe zone."""
    width, height = round(STEAM_W * size), round(STEAM_H * size)
    cx, cy = clamp_centre(cx, cy, width, height)
    return Rect(round(cx - width / 2), round(cy - height / 2), width, height)


def steam_timing(
    clip_start_ms: int, clip_duration_ms: int, open_ms: int | None = None
) -> tuple[int, int] | None:
    """`(on_ms, life_ms)` of a clip's steam: from STEAM_DELAY_MS after it starts, for at most
    STEAM_MAX_MS or what is left of the clip; None for a clip under STEAM_MIN_MS. With `open_ms`
    (the moment the lid comes off, ms from the start of the clip) it starts then, never before
    STEAM_DELAY_MS, and None when less than STEAM_MIN_AFTER_OPEN_MS of the clip is left."""
    if clip_duration_ms < STEAM_MIN_MS:
        return None
    delay = STEAM_DELAY_MS if open_ms is None else max(STEAM_DELAY_MS, open_ms)
    left = clip_duration_ms - delay
    if open_ms is not None and left < STEAM_MIN_AFTER_OPEN_MS:
        return None
    return clip_start_ms + delay, min(STEAM_MAX_MS, left)


def steam_work_size(scale: float) -> tuple[int, int]:
    """The work resolution (width, height) of the region at `scale` (1 = 1080x1920); the region
    itself is STEAM_WORK times that, even in both directions."""
    return (
        2 * max(1, round(STEAM_W * scale / (2 * STEAM_WORK))),
        2 * max(1, round(STEAM_H * scale / (2 * STEAM_WORK))),
    )


def _noise_texture(
    label: str, tw: int, th: int, cells: tuple[int, int], seed: int, fps: int
) -> str:
    """A soft noise texture `tw` x `th` (cells wide x high random cells, stretched and blurred)
    looped from one frame (the cells are taller than wide: vertical wisps)."""
    cw, ch = max(tw // cells[0], 4), max(th // cells[1], 6)
    return (
        f"nullsrc=s={cw}x{ch}:r={fps}:d=0.05,format=gray,"
        f"geq=lum='255*(st(0,sin(X*12.9898+Y*78.233+{seed})*43758.5453)*0+ld(0)-floor(ld(0)))',"
        f"trim=end_frame=1,scale={tw}:{th}:flags=bicubic,gblur=sigma=3:steps=2,"
        f"loop=loop=-1:size=1:start=0,{{trim}}setpts=N/({fps}*TB)[{label}]"
    )


def steam_chains(plan: SteamPlan, scale: float, fps: int, head: str, out: str) -> list[str]:
    """The chains that overlay `plan`'s steam on `head` and name the result `out`."""
    n = plan.clip
    ws, hs = steam_work_size(scale)
    rw, rh = ws * STEAM_WORK, hs * STEAM_WORK
    if plan.size != 1.0:  # a placed steam: the same wisps, enlarged or reduced to its size
        rw, rh = _even_up(rw * plan.size), _even_up(rh * plan.size)
    life = _seconds(plan.life_ms)
    travel = int(STEAM_SPEED * plan.life_ms / 1000) + 12
    tw, th = ws + 28, hs + travel
    sway = STEAM_SWAY
    # the texture is bounded to the life of the layer (the wisps are cropped from it for ever
    # otherwise); both crops move down (`y` grows with t) at different speeds
    texture = _noise_texture(f"stx{n}", tw, th, STEAM_CELL, plan.seed, fps).replace(
        "{trim}", f"trim=duration={life},"
    )
    envelope = (
        f"nullsrc=s={ws}x{hs}:r={fps}:d=0.05,format=gray,"
        f"geq=lum='255*pow(Y/{hs},1.15)*(1-pow(Y/{hs},9))*pow(sin(PI*X/{ws}),{_num(STEAM_LATERAL)})',"
        f"trim=end_frame=1,loop=loop=-1:size=1:start=0,trim=duration={life},"
        f"setpts=N/({fps}*TB)[ste{n}]"
    )
    first = (
        f"[stx{n}]split=2[sta{n}][stb{n}];"
        f"[sta{n}]crop={ws}:{hs}:x='{sway + 4}+{sway}*sin(2*PI*0.55*t)':"
        f"y='{_num(STEAM_SPEED)}*t':exact=0[stc{n}];"
        f"[stb{n}]hflip,crop={ws}:{hs}:x='{sway + 4}+{_num(sway * 1.3)}*sin(2*PI*0.4*t+1.7)':"
        f"y='{_num(STEAM_SPEED * 0.72)}*t+9':exact=0[std{n}]"
    )
    fade_out = max(plan.life_ms / 1000 - STEAM_FADE_OUT_S, 0)
    wisps = (
        f"[stc{n}][std{n}]blend=all_mode=average,"
        f"lutyuv=y='clip((val-{STEAM_THRESHOLD})*{_num(STEAM_GAIN)},0,255)',"
        f"gblur=sigma={_num(STEAM_WISP_BLUR)}[stw{n}]"
    )
    alpha = (
        f"[stw{n}][ste{n}]blend=all_mode=multiply,format=gray,"
        f"lutyuv=y='clip(val*{_num(STEAM_BOOST)},0,255)',"
        f"scale={rw}:{rh}:flags=bicubic,gblur=sigma={_num(3 * scale)},"
        f"fade=t=in:st=0.1:d={_num(STEAM_FADE_IN_S)},"
        f"fade=t=out:st={_num(fade_out)}:d={_num(STEAM_FADE_OUT_S)},format=gray[sta{n}x]"
    )
    turn = ""
    x = round(plan.rect.x * scale) // 2 * 2
    y = round(plan.rect.y * scale) // 2 * 2
    if plan.turn:  # turned about its centre on a transparent canvas that holds it
        radians = math.radians(abs(plan.turn))
        ow = _even_up(rw * math.cos(radians) + rh * math.sin(radians))
        oh = _even_up(rw * math.sin(radians) + rh * math.cos(radians))
        turn = f",rotate=a={math.radians(plan.turn):.6f}:ow={ow}:oh={oh}:c=black@0"
        x = round((plan.rect.x + plan.rect.w / 2) * scale - ow / 2) // 2 * 2
        y = round((plan.rect.y + plan.rect.h / 2) * scale - oh / 2) // 2 * 2
    layer = (
        f"color=c={STEAM_COLOR}:s={rw}x{rh}:r={fps}:d={life},format=rgb24[stp{n}];"
        f"[stp{n}][sta{n}x]alphamerge,format=rgba{turn},"
        f"setpts=PTS+{_seconds(plan.on_ms)}/TB[stm{n}]"
    )
    overlay = (
        f"[{head}][stm{n}]overlay=x={x}:y={y}:eof_action=pass:format=auto,format=yuv420p[{out}]"
    )
    return [texture, envelope, *first.split(";"), wisps, alpha, *layer.split(";"), overlay]


# ---------------------------------------------------------------------- glass tag
# A frosted-glass tag with the dish name (`VideoClip.glass_tag`, spike v2 "glass_tag"): a copy of
# the picture behind the tag, blurred, whitened a little and cut to a rounded rectangle with a thin
# light rim, the name drawn ON that copy, so the glass and the name fade and slide in as one
# picture (the spike drew the name after the box: the owner saw them out of step). It only ever
# shows the name of a dish the timeline VERIFIED for the clip (`effects.dish_names_by_clip`).
GLASS_SIZES = (60, 56, 52, 48)  # font sizes tried, biggest first; never under MIN_READABLE_SIZE
GLASS_PAD_X = 34
GLASS_PAD_Y = 24
GLASS_RADIUS = 34
GLASS_RIM = 3  # the light rim, px
GLASS_BLUR = 16
GLASS_VEIL = 0.20  # how far the glass is whitened
GLASS_MAX_LINES = 2
GLASS_DELAY_MS = 300  # it appears this long after its clip starts ...
GLASS_LIFE_MS = 2_600  # ... stays this long (or what is left of the clip) ...
GLASS_MIN_LIFE_MS = 1_200  # ... and a clip with less left than this gets none
NUMERAL_LIFE_MS = 1_200  # how long the big numeral of a clip lives (it is drawn by filtergraph.py)
GLASS_NUMERAL_GAP_MS = 100  # a tag waits this long after the numeral of its own clip
GLASS_FADE_IN_MS = 450
GLASS_FADE_OUT_MS = 300
GLASS_SLIDE = 90  # it slides in from this far to its left, px
GLASS_MIN_CLIP_MS = GLASS_DELAY_MS + GLASS_MIN_LIFE_MS  # the house rules' minimum clip length ...
# ... and with a numeral on the same clip (the tag waits for it; `glass_timing` agrees exactly)
GLASS_MIN_CLIP_WITH_NUMERAL_MS = NUMERAL_LIFE_MS + GLASS_NUMERAL_GAP_MS + GLASS_MIN_LIFE_MS
# Candidate places, in order of preference: left then right at each height (the top of the box).
GLASS_ROWS = (330, 1000, 640, 230)


@dataclass(frozen=True)
class GlassTagPlan:
    """A clip's glass tag: its text lines at `font_size`, the box (reference px), when it is on."""

    clip: int
    lines: tuple[str, ...]
    font_size: int
    rect: Rect
    on_ms: int
    life_ms: int

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def glass_timing(
    clip_start_ms: int, clip_duration_ms: int, numeral_end_ms: int | None = None
) -> tuple[int, int] | None:
    """`(on_ms, life_ms)` of a clip's glass tag: GLASS_DELAY_MS into the clip (after the clip's own
    numeral, `numeral_end_ms`, plus GLASS_NUMERAL_GAP_MS, when that is later) for GLASS_LIFE_MS or
    what is left of the clip; None when under GLASS_MIN_LIFE_MS is left."""
    on = clip_start_ms + GLASS_DELAY_MS
    if numeral_end_ms is not None:
        on = max(on, numeral_end_ms + GLASS_NUMERAL_GAP_MS)
    life = min(GLASS_LIFE_MS, clip_start_ms + clip_duration_ms - on)
    if life < GLASS_MIN_LIFE_MS:
        return None
    return on, life


def _even_up(value: float) -> int:
    return math.ceil(value / 2) * 2


def fit_glass_text(
    name: str, measure: "TextMeasure", scale: float = 1.0
) -> tuple[tuple[str, ...], int, int, int] | None:
    """`(lines, font_size, width, height)` of the box for `name`: one line at the biggest of
    GLASS_SIZES that fits the safe width, else the name wrapped into at most GLASS_MAX_LINES lines
    at the smallest; None when even that does not fit (or the name is empty). A placed tag has a
    `scale`: the sizes are those times it (never under GLASS_SIZES[-1], the readable minimum)."""
    words = name.split()
    if not words:
        return None
    inner = REF_WIDTH - 2 * max(SAFE_ZONE.left, SAFE_ZONE.right) - 2 * GLASS_PAD_X
    text = " ".join(words)
    sizes: tuple[int, ...] = GLASS_SIZES
    if scale != 1.0:
        floor = GLASS_SIZES[-1]
        sizes = tuple(sorted({max(floor, round(s * scale)) for s in GLASS_SIZES}, reverse=True))
    for size in sizes:
        if measure.width(text, size) <= inner:
            return _glass_box((text,), size, measure)
    size = sizes[-1]
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = word if not current else f"{current} {word}"
        if current and measure.width(candidate, size) > inner:
            lines.append(current)
            current = word
        else:
            current = candidate
    lines.append(current)
    if len(lines) > GLASS_MAX_LINES or any(measure.width(line, size) > inner for line in lines):
        return None
    return _glass_box(tuple(lines), size, measure)


def _glass_box(
    lines: tuple[str, ...], size: int, measure: "TextMeasure"
) -> tuple[tuple[str, ...], int, int, int]:
    widest = max(measure.width(line, size) for line in lines)
    width = _even_up(widest + 2 * GLASS_PAD_X)
    height = _even_up(len(lines) * round(size * LINE_HEIGHT) + 2 * GLASS_PAD_Y)
    return lines, size, width, height


def glass_candidates(width: int, height: int) -> tuple[Rect, ...]:
    """The places a `width` x `height` tag may take, best first, all inside the safe zone."""
    margin = max(SAFE_ZONE.left, SAFE_ZONE.right)
    left, right = margin, REF_WIDTH - margin - width
    lowest = REF_HEIGHT - SAFE_ZONE.bottom - height
    return tuple(
        Rect(x, y, width, height)
        for y in GLASS_ROWS
        if SAFE_ZONE.top <= y <= lowest
        for x in dict.fromkeys((left, right))
    )


def rects_meet(a: Rect, b: Rect) -> bool:
    return a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and b.y < a.y + a.h


def free_place(
    candidates: Sequence[Rect], on_ms: int, off_ms: int, blockers: Sequence[tuple[int, int, Rect]]
) -> Rect | None:
    """The first of `candidates` that meets no blocker `(on_ms, off_ms, rect)` on screen while
    `[on_ms, off_ms)` is."""
    live = [rect for start, end, rect in blockers if start < off_ms and on_ms < end]
    return next((c for c in candidates if not any(rects_meet(c, r) for r in live)), None)


def _rounded_depth(w: int, h: int, r: float) -> str:
    """`geq` text: how far inside a rounded rectangle (w x h, corner radius r) a pixel is, px;
    negative outside."""
    dx = f"max(abs(X-{_num(w / 2)})-{_num(w / 2 - r)},0)"
    dy = f"max(abs(Y-{_num(h / 2)})-{_num(h / 2 - r)},0)"
    return f"({_num(r)}-hypot({dx},{dy}))"


def _still(size: str, fps: int, expression: str, label: str, seconds: str) -> str:
    """A gray picture made once (a single `geq` frame) and looped for `seconds`."""
    return (
        f"nullsrc=s={size}:r={fps}:d=0.05,format=gray,geq=lum='{expression}',trim=end_frame=1,"
        f"loop=loop=-1:size=1:start=0,trim=duration={seconds},setpts=N/({fps}*TB)[{label}]"
    )


def glass_chains(
    plan: GlassTagPlan, scale: float, fps: int, body_ms: int, font: str, head: str, out: str
) -> list[str]:
    """The chains that lay `plan`'s glass tag over `head` (named `out`). The panel is cut from
    a copy of the whole picture that runs beside it (a source that is no later than the picture
    needs no waiting), alpha 0 outside the tag's own time; its name file is `glass_<clip>.txt`."""
    n = plan.clip
    pw, ph = _even_up(plan.rect.w * scale), _even_up(plan.rect.h * scale)
    px, py = round(plan.rect.x * scale) // 2 * 2, round(plan.rect.y * scale) // 2 * 2
    radius = GLASS_RADIUS * scale
    depth = _rounded_depth(pw, ph, radius)
    rim = _num(max(GLASS_RIM * scale, 1.0))
    total = _seconds(body_ms)
    on, off = plan.on_ms / 1000, (plan.on_ms + plan.life_ms) / 1000
    size = f"{pw}x{ph}"
    shade = _num(1 - GLASS_VEIL)
    shadow = max(1, round(3 * scale))
    panel = (
        f"[gs{n}]crop={pw}:{ph}:{px}:{py},gblur=sigma={_num(GLASS_BLUR * scale)}:steps=2,"
        f"eq=brightness=0.05:saturation=1.1,"
        f"lutyuv=y='val*{shade}+{_num(GLASS_VEIL * 235)}':u='128+(val-128)*{shade}':"
        f"v='128+(val-128)*{shade}',format=yuv420p[gp{n}]"
    )
    mask = _still(size, fps, f"clip(255*({depth}+0.5),0,255)", f"gm{n}", total)
    ring = _still(size, fps, f"clip(255*0.6*between({depth},0,{rim}),0,255)", f"gi{n}", total)
    lit = (
        f"color=c=white:s={size}:r={fps}:d={total},format=rgb24[gw{n}];"
        f"[gw{n}][gi{n}]alphamerge,format=rgba[gr{n}];"
        f"[gp{n}][gr{n}]overlay=x=0:y=0:eof_action=pass:format=auto,"
        f"drawtext=fontfile={font}:textfile=glass_{n:02d}.txt:expansion=none:"
        f"fontsize={max(8, round(plan.font_size * scale))}:fontcolor=white:text_align=center:"
        f"shadowcolor=black@0.55:shadowx={shadow}:shadowy={shadow}:x=(w-text_w)/2:y=(h-text_h)/2,"
        f"format=yuv420p[gt{n}]"
    )
    glass = (
        f"[gt{n}][gm{n}]alphamerge,format=yuva420p,"
        f"fade=t=in:st={_num(on)}:d={_seconds(GLASS_FADE_IN_MS)}:alpha=1,"
        f"fade=t=out:st={_num(off - GLASS_FADE_OUT_MS / 1000)}:d={_seconds(GLASS_FADE_OUT_MS)}:"
        f"alpha=1[gl{n}]"
    )
    u = f"clip((t-{_num(on)})/{_seconds(GLASS_FADE_IN_MS + 50)},0,1)"
    slide = f"{round(GLASS_SLIDE * scale)}*(1-{u}*{u}*(3-2*{u}))"
    overlay = (
        f"[gb{n}][gl{n}]overlay=x='{px}-{slide}':y={py}:eval=frame:"
        f"enable='between(t,{_num(on)},{_num(off)})':eof_action=pass:format=auto,"
        f"format=yuv420p[{out}]"
    )
    return [
        f"[{head}]split=2[gb{n}][gs{n}]",
        panel,
        mask,
        ring,
        *lit.split(";"),
        glass,
        overlay,
    ]


# ---------------------------------------------------------------------- checklist
# The dish checklist (`VideoClip.tick`, code only; spike v2 "checklist"): a block of the verified
# dish names of the video, one line each in the order the dishes first come on, a line ticked when
# its dish's clip starts. The lines are drawn by FFmpeg (`drawtext`, the name in a staged file); the
# pills, the rings and the ticks are PNG pictures this module draws with Pillow (a tick has no
# glyph in the font), one picture of the whole block per state (0 ... n lines ticked), cached by
# their parameters. An unticked line is a dense dark pill with a bright name (the spike's was too
# faint to read). It does not share the picture's numeral: it takes the first place, at the top
# or at the foot of the safe zone, that no text, numeral or panel label meets while it is up.
CHECK_FONT_SIZES = (52, 50, 48)  # biggest first; never under MIN_READABLE_SIZE (48)
CHECK_ROW = 74  # a line's height, reference px (three lines fit between the numeral's two places)
CHECK_GAP = 8
CHECK_PAD = 16  # left of the ring
CHECK_ICON = 46  # the ring / tick disc
CHECK_TEXT_GAP = 16
CHECK_PAD_RIGHT = 26
CHECK_NUMERAL_GROWTH = 1.12  # a numeral is this much bigger than at rest 0.3 s after it starts
CHECK_TOP = SAFE_ZONE.top + 8  # the block at the top starts here ...
CHECK_TICK_DELAY_MS = 400  # ... a line is ticked this long after its clip starts ...
CHECK_FADE_MS = 300  # ... the block fades in and out over this long ...
CHECK_HOLD_MS = 600  # ... and stays at least this long after the last tick
CHECK_OFF_TEXT = "0xE6E6E6"  # an unticked name: near white
CHECK_ON_TEXT = "white"
CHECK_GREEN = (46, 196, 110)


@dataclass(frozen=True)
class ChecklistRow:
    clip: int  # the clip whose start ticks the line
    name: str  # the verified dish name
    tick_ms: int  # when the line is ticked


@dataclass(frozen=True)
class ChecklistPlan:
    """The checklist: its lines, its font size, its block (reference px) and when it is up."""

    rows: tuple[ChecklistRow, ...]
    font_size: int
    rect: Rect
    on_ms: int
    off_ms: int
    # a placed checklist (`Timeline.checklist_at`): the block is this much bigger than usual
    size: float = 1.0


def checklist_tick_time(clip_start_ms: int, clip_duration_ms: int) -> int:
    """When the line of a clip's dish is ticked: CHECK_TICK_DELAY_MS into the clip (half of a
    clip that is shorter than twice that)."""
    return clip_start_ms + min(CHECK_TICK_DELAY_MS, clip_duration_ms // 2)


def fit_checklist(names: Sequence[str], measure: TextMeasure) -> tuple[int, int, int] | None:
    """`(font_size, width, height)` of the block of `names` (reference px): the biggest of
    CHECK_FONT_SIZES that leaves the longest name inside the safe width; None when even the smallest
    does not (or there is no name)."""
    if not names or any(not name.strip() for name in names):
        return None
    inner = REF_WIDTH - 2 * max(SAFE_ZONE.left, SAFE_ZONE.right)
    height = len(names) * CHECK_ROW + (len(names) - 1) * CHECK_GAP
    for size in CHECK_FONT_SIZES:
        widest = max(measure.width(name, size) for name in names)
        width = _even_up(CHECK_PAD + CHECK_ICON + CHECK_TEXT_GAP + widest + CHECK_PAD_RIGHT)
        if width <= inner:
            return size, width, height
    return None


def checklist_candidates(width: int, height: int) -> tuple[Rect, ...]:
    """Where the block may go, best first: the top of the safe zone, then its foot."""
    left = max(SAFE_ZONE.left, SAFE_ZONE.right)
    foot = REF_HEIGHT - SAFE_ZONE.bottom - height
    ys = [y for y in (CHECK_TOP, foot) if SAFE_ZONE.top <= y <= foot]
    return tuple(Rect(left, y, width, height) for y in dict.fromkeys(ys))


@dataclass(frozen=True)
class ChecklistPixels:
    """The block at a render scale, in whole pixels (the pictures and the text share these)."""

    width: int
    height: int
    row: int
    gap: int
    pad: int
    icon: int
    text_x: int  # where a name starts, from the block's left edge
    x: int
    y: int


def checklist_pixels(plan: ChecklistPlan, scale: float) -> ChecklistPixels:
    rows = len(plan.rows)
    grown = scale * plan.size  # 1.0 times: the same numbers as ever
    row, gap = max(2, round(CHECK_ROW * grown)), max(1, round(CHECK_GAP * grown))
    pad, icon = round(CHECK_PAD * grown), max(2, round(CHECK_ICON * grown))
    return ChecklistPixels(
        width=_even_up(plan.rect.w * scale),
        height=rows * row + (rows - 1) * gap,
        row=row,
        gap=gap,
        pad=pad,
        icon=icon,
        text_x=pad + icon + round(CHECK_TEXT_GAP * grown),
        x=round(plan.rect.x * scale) // 2 * 2,
        y=round(plan.rect.y * scale) // 2 * 2,
    )


@lru_cache(maxsize=64)
def checklist_png(
    rows: int, ticked: int, width: int, height: int, row: int, gap: int, pad: int, icon: int
) -> bytes:
    """The block with `ticked` of its `rows` lines ticked, as PNG bytes (RGBA, `width` x
    `height` px, no text): a dark pill per line (denser once ticked, with a green rim), a white
    ring on an unticked line, a green disc with a white tick on a ticked one. Drawn at 4x and
    scaled down for smooth edges; the same arguments give the same bytes."""
    ss = 4
    image = Image.new("RGBA", (width * ss, height * ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    for line in range(rows):
        top = line * (row + gap) * ss
        box = (0, top, width * ss - 1, top + row * ss - 1)
        radius = round(row * 0.28 * ss)
        done = line < ticked
        draw.rounded_rectangle(
            box,
            radius=radius,
            fill=(0, 0, 0, 214 if done else 188),
            outline=(*CHECK_GREEN, 235) if done else (255, 255, 255, 95),
            width=max(1, round((3 if done else 2) * row / CHECK_ROW * ss)),
        )
        cx, cy = (pad + icon / 2) * ss, top + row * ss / 2
        r = icon / 2 * ss
        if done:
            draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(*CHECK_GREEN, 255))
            points = [
                (cx - r + 2 * r * fx, cy - r + 2 * r * fy)
                for fx, fy in ((0.27, 0.52), (0.43, 0.67), (0.74, 0.34))
            ]
            thick = max(2, round(2 * r * 0.11))
            draw.line(points, fill=(255, 255, 255, 255), width=thick, joint="curve")
            for px, py in (points[0], points[-1]):  # round the ends of the stroke
                draw.ellipse(
                    (px - thick / 2, py - thick / 2, px + thick / 2, py + thick / 2),
                    fill=(255, 255, 255, 255),
                )
        else:
            ring = max(2, round(icon * 0.09 * ss))
            draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(255, 255, 255, 235), width=ring)
    image = image.resize((width, height), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def checklist_chains(
    plan: ChecklistPlan,
    scale: float,
    fps: int,
    font: str,
    inputs: Sequence[int],
    head: str,
    out: str,
) -> list[str]:
    """The chains that lay `plan`'s block over `head` (named `out`). `inputs` are the input
    numbers of the pictures `check_0.png` ... `check_<n>.png` (0 ... n lines ticked): each is
    looped over the time its state lasts, the states are joined one after the other into one
    stream (faded in and out as a whole), shifted to its place on the timeline and overlaid; the
    names (`check_<line>.txt`) are `drawtext` over them, a line's name near white until it is
    ticked and white after, fading with the block."""
    pix = checklist_pixels(plan, scale)
    marks = [plan.on_ms, *(row.tick_ms for row in plan.rows), plan.off_ms]
    chains: list[str] = []
    names: list[str] = []
    for state, (start, end) in enumerate(zip(marks, marks[1:], strict=False)):
        life = (end - start) / 1000
        chains.append(
            f"[{inputs[state]}:v:0]format=rgba,loop=loop={math.ceil(life * fps) + 2}:size=1,"
            f"trim=duration={_num(life)},fps={fps},setpts=PTS-STARTPTS[chs{state}]"
        )
        names.append(f"[chs{state}]")
    total = (plan.off_ms - plan.on_ms) / 1000
    # one stream of the states one after the other (one overlay on the picture, not one per state)
    chains.append(
        f"{''.join(names)}concat=n={len(names)}:v=1:a=0,"
        f"fade=t=in:st=0:d={_seconds(CHECK_FADE_MS)}:alpha=1,"
        f"fade=t=out:st={_num(max(total - CHECK_FADE_MS / 1000, 0))}:"
        f"d={_seconds(CHECK_FADE_MS)}:alpha=1,setpts=PTS+{_seconds(plan.on_ms)}/TB,"
        "format=rgba[chall]"
    )
    chains.append(
        f"[{head}][chall]overlay=x={pix.x}:y={pix.y}:eof_action=pass:format=auto,"
        "format=yuv420p[chv]"
    )
    current = "chv"
    on, off = plan.on_ms / 1000, plan.off_ms / 1000
    ramp = _seconds(CHECK_FADE_MS)
    fade = f"clip((t-{_num(on)})/{ramp},0,1)*clip(({_num(off)}-t)/{ramp},0,1)"
    size = max(8, round(plan.font_size * scale))
    draws: list[str] = []
    for line, row in enumerate(plan.rows):
        tick = row.tick_ms / 1000
        x = pix.x + pix.text_x
        y = f"{pix.y + line * (pix.row + pix.gap)}+({pix.row}-text_h)/2"
        for color, lo, hi in ((CHECK_OFF_TEXT, on, tick), (CHECK_ON_TEXT, tick, off)):
            draws.append(
                f"drawtext=fontfile={font}:textfile=check_{line:02d}.txt:expansion=none:"
                f"fontsize={size}:fontcolor={color}:x={x}:y='{y}':alpha='{fade}':"
                f"enable='between(t,{_num(lo)},{_num(hi)})'"
            )
    chains.append(f"[{current}]{','.join(draws)},format=yuv420p[{out}]")
    return chains
