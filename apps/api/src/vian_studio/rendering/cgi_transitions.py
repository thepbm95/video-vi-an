"""Seven "CGI" scene transitions and the split curtain for the custom-transition frame
(filtergraph.CUSTOM_TRANSITIONS).

whip, zoom_through, flash_hit, spin, cube_flip, light_leak, lens_warp: ported from the approved
spike (tools/spikes/cgi_transitions.py, v2); split_curtain from the Neon spike
(tools/spikes/neon_effects.py, 10, v2), retimed to open in 400 ms. Every builder is handed
`ta` (A's last lead + overlap frames,
its last frame held settle more) and `tb` (B's first frame held lead times, then B's first
overlap +
settle frames), both lead + overlap + settle = M frames of width x height yuv420p at fps,
and returns
filter chains (joined by ";") ending in `[out]` of those M frames. The three phases:
    lead-in  A already moves before the swap, overlap  the A -> B swap (hidden under the peak),
    settle   B keeps moving (overshoot, landing, shake, un-bulge) and comes to rest.

No per-pixel expression runs anywhere (FFmpeg's interpreter is far too slow for that): the
A -> B weight
of a frame comes from a tiny per-frame mask clip (geq at 16x16, scaled up) + maskedmerge,
geometry from
overlay / perspective / lenscorrection (their expressions run once per frame), light from
screen blends,
motion blur from temporal super-sampling (fps = k x fps, time-dependent filter, tmix, framestep).

Rules every builder keeps: the graph holds numbers and fixed filter names only (no text, no
file); every
label of its own starts with `out` (two transitions in one video never share one); pixel
sizes follow
width / 1080 and frame counts follow fps / 30, so the 540x960 preview and a 24 fps profile
look like the
1080x1920 at 30 fps the spike was approved at.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:  # filtergraph imports this module to fill CUSTOM_TRANSITIONS
    from vian_studio.rendering.filtergraph import CustomBuilder

SPIKE_WIDTH = 1080  # the width every pixel number below was tuned at
SPIKE_FPS = 30  # and the frame rate every frame count was tuned at
SPIN_SAMPLES = 12  # temporal super-sampling of the spin (frames averaged per output frame)


# --------------------------------------------------------------------------- the effect's geometry
@dataclass(frozen=True)
class Fx:
    """One effect's size and timing (frames) and its stream labels."""

    ta: str
    tb: str
    out: str
    lead: int
    n: int
    settle: int
    w: int
    h: int
    fps: int

    @property
    def m(self) -> int:
        """Frames of the whole effect."""
        return self.lead + self.n + self.settle

    @property
    def cut(self) -> float:
        """Frame (float) in the middle of the swap."""
        return self.lead + self.n / 2

    @property
    def s(self) -> float:
        """Scale of a pixel size tuned at 1080 px wide."""
        return self.w / SPIKE_WIDTH

    @property
    def ff(self) -> float:
        """Scale of a frame count tuned at 30 fps."""
        return self.fps / SPIKE_FPS

    @property
    def cx(self) -> float:
        return self.w / 2

    @property
    def cy(self) -> float:
        return self.h / 2

    def label(self, name: str) -> str:
        """A label of this effect's own: always starts with `out`."""
        return f"{self.out}_{name}"

    def tail(self, last: float) -> float:
        """Frames from `last` to the last frame of the effect, never 0 (a divisor)."""
        return max(self.m - 1 - last, 0.5)

    def at(self, k: int = 1, shutter: float = 1.0) -> str:
        """Frame position as an expression inside perspective (`on` = output frame number).
        Super-sampled
        at k x fps every sub-frame gets its own time spread over `shutter` frames."""
        if k == 1:
            return "on"
        return f"clip(floor(on/{k})+(mod(on,{k})+0.5)/{k}*{shutter}-{shutter / 2},0,{self.m - 1})"


# --------------------------------------------------------------------------- helpers
def smoother(q: float) -> float:
    """smootherstep of clip(q, 0, 1): slow - fast - slow."""
    q = min(max(q, 0.0), 1.0)
    return q * q * q * (q * (q * 6 - 15) + 10)


def smooth(q: float) -> float:
    q = min(max(q, 0.0), 1.0)
    return q * q * (3 - 2 * q)


def smoother_expr(q: str) -> str:
    """Expression text of smootherstep(clip(q,0,1)) for once-per-frame expressions (uses slot 9)."""
    return f"(st(9,clip({q},0,1));ld(9)*ld(9)*ld(9)*(ld(9)*(ld(9)*6-15)+10))"


def table(fn: Callable[[int], float], m: int, var: str = "n") -> str:
    """Per-frame constant as an expression: if(lt(n,.5),v0,if(lt(n,1.5),v1,...))."""
    out = f"{fn(m - 1):.3f}"
    for i in range(m - 2, -1, -1):
        out = f"if(lt({var},{i + 0.5}),{fn(i):.3f},{out})"
    return out


def mask_stream(fx: Fx, fn: Callable[[int], float], name: str) -> str:
    """Mask clip [name] (gbrp, r=g=b), one constant level per frame (fn(i) in 0..1), generated
    at 16x16 and
    scaled up: a per-frame cross-fade weight for maskedmerge. (gbrp, not yuv420p: with a yuv
    mask the
    chroma and luma weights leak into each other.)"""
    tree = "0"
    for i in range(fx.m - 1, -1, -1):
        tree = f"if(eq(N,{i}),{255 * fn(i):.2f},{tree})"
    return (
        f"color=c=black:s=16x16:r={fx.fps},format=gbrp,trim=end_frame={fx.m},"
        f"geq=r='{tree}':g='{tree}':b='{tree}',"
        f"scale={fx.w}:{fx.h}:flags=bilinear,format=gbrp[{name}]"
    )


def crossfade(fx: Fx, weight: Callable[[int], float], ta: str, tb: str, out: str) -> str:
    """[ta] / [tb] (M frames) -> [out] (gbrp) = ta * (1 - w) + tb * w, a per-frame weight w(i)."""
    return (
        f"[{ta}]format=gbrp[{out}_a];[{tb}]format=gbrp[{out}_b];"
        + mask_stream(fx, weight, f"{out}_w")
        + f";[{out}_a][{out}_b][{out}_w]maskedmerge[{out}]"
    )


def quad(fx: Fx, z: str, phi: str = "0", dx: str = "0", dy: str = "0") -> str:
    """perspective (sense=source) corners: the rotated / zoomed / shifted source, full-frame."""
    c, s = f"cos({phi})", f"sin({phi})"
    parts: list[str] = []
    for i, (px, py) in enumerate(
        ((-fx.cx, -fx.cy), (fx.cx, -fx.cy), (-fx.cx, fx.cy), (fx.cx, fx.cy))
    ):
        parts.append(f"x{i}='{fx.cx}+{dx}+({px}*{c}-({py})*{s})/({z})'")
        parts.append(f"y{i}='{fx.cy}+{dy}+({px}*{s}+({py})*{c})/({z})'")
    return ":".join(parts)


def supersampled(fx: Fx, k: int, vf: str, src: str, out: str) -> str:
    """Real motion blur: duplicate frames to k x fps, run a time-dependent filter, average k
    sub-frames,
    keep one."""
    return (
        f"[{src}]fps={fx.fps * k},{vf},tmix=frames={k},trim=start_frame={k - 1},framestep={k},"
        f"setpts=N/({fx.fps}*TB)[{out}]"
    )


def swap_weight(fx: Fx, width: float) -> Callable[[int], float]:
    """Smoothstep weight of B (0 before, 1 after), `width` frames wide around the swap middle."""
    width = max(width * fx.ff, 1.0)
    return lambda i: smooth((i - (fx.cut - width / 2)) / width)


def per_frame(fx: Fx, fn: Callable[[int], str], var: str = "N") -> str:
    """if(eq(N,0),a,if(eq(N,1),b,...,0)): a per-frame value for geq."""
    out = "0"
    for i in range(fx.m - 1, -1, -1):
        out = f"if(eq({var},{i}),{fn(i)},{out})"
    return out


# --------------------------------------------------------------------------- 1 whip
def whip(fx: Fx) -> str:
    m, w, ff, ob = fx.m, fx.w, fx.ff, 0.07
    peak = fx.lead + fx.n + 2 * ff  # frame where the strip first reaches its overshoot peak
    bounce, rest = 5 * ff, 4 * ff

    def ease(q: float) -> float:  # slow start, then a hard rush through the middle, slow arrival
        if q <= 0:
            expo = 0.0
        elif q >= 1:
            expo = 1.0
        elif q < 0.5:
            expo = 0.5 * 2 ** (20 * q - 10)
        else:
            expo = 1 - 0.5 * 2 ** (-20 * q + 10)
        return 0.35 * smoother(q) + 0.65 * expo

    def strip(
        f: float,
    ) -> float:  # how far the A|B strip travelled left; > w = B has overshot, then bounces
        if f <= peak:
            return (1 + ob) * w * ease(f / peak)
        if f <= peak + bounce:
            return w * (1 + ob - (ob + 0.03) * smoother((f - peak) / bounce))
        if f <= peak + bounce + rest:
            return w * (0.97 + 0.03 * smoother((f - peak - bounce) / rest))
        return float(w)

    # strip layout: [mirrored B] [B] [A] slid left by strip(f); B is mirrored past its right
    # edge so the
    # overshoot sliver stays filled
    # The `n` of an overlay expression counts from 1 in the FFmpeg builds this studio runs (every
    # other filter counts from 0), so the positions are looked up at n - 1.
    xa = table(lambda i: -strip(i), m, "n-1")
    xb = table(lambda i: w - strip(i), m, "n-1")
    xm = table(lambda i: 2 * w - strip(i), m, "n-1")
    bg, bf, o1, o2 = (fx.label(n) for n in ("bg", "bf", "o1", "o2"))
    b1, b2, strip_label = fx.label("b1"), fx.label("b2"), fx.label("c")
    layout = (
        f"color=c=black:s={w}x{fx.h}:r={fx.fps},format=yuv420p,trim=end_frame={m}[{bg}];"
        f"[{fx.tb}]split=2[{b1}][{b2}];[{b1}]hflip[{bf}];"
        f"[{bg}][{bf}]overlay=x='{xm}':y=0:eval=frame[{o1}];"
        f"[{o1}][{b2}]overlay=x='{xb}':y=0:eval=frame[{o2}];"
        f"[{o2}][{fx.ta}]overlay=x='{xa}':y=0:eval=frame[{strip_label}]"
    )
    blur: list[str] = []
    for i in range(m):  # horizontal motion blur sized by the strip speed
        speed = abs(strip(min(m - 1, i + 0.5)) - strip(max(0, i - 0.5)))
        radius = round(1.5 * speed)
        if radius >= 2:
            blur.append(f"avgblur=sizeX={min(radius, 1024)}:sizeY=1:enable='eq(n,{i})'")
    return f"{layout};[{strip_label}]{','.join([*blur, 'format=yuv420p'])}[{fx.out}]"


# --------------------------------------------------------------------------- 2 zoom_through
def zoom_through(fx: Fx) -> str:
    k, shutter = 8, 2.0
    f = fx.at(k, shutter)
    # A dives in: slow push, then accelerating
    za = f"(1+2.6*pow(clip({f}/{fx.lead + 0.6 * fx.n},0,1),2.4))"
    start_b = fx.lead + 0.35 * fx.n
    # B emerges blurred, settles
    zb = f"(1+0.9*pow(1-clip(({f}-{start_b})/{fx.tail(start_b)},0,1),2.4))"
    pa = f"perspective={quad(fx, za)}:eval=frame:interpolation=linear"
    pb = f"perspective={quad(fx, zb)}:eval=frame:interpolation=linear"
    lift = (
        f"max(0,1-abs(n-{fx.cut})/{6 * fx.ff})"  # gain (not a white wash) at the swap: detail stays
    )
    za_l, zb_l, c = fx.label("za"), fx.label("zb"), fx.label("c")
    return ";".join(
        [
            supersampled(fx, k, pa, fx.ta, za_l),
            supersampled(fx, k, pb, fx.tb, zb_l),
            crossfade(fx, swap_weight(fx, 4.0), za_l, zb_l, c),
            f"[{c}]eq=contrast='1+0.28*{lift}':brightness='0.055*{lift}':eval=frame,"
            f"format=yuv420p[{fx.out}]",
        ]
    )


# --------------------------------------------------------------------------- 3 flash_hit
def flash_hit(fx: Fx) -> str:
    c, ff = fx.cut, fx.ff
    punch = 11 * ff  # frames the 1.14 -> 1.0 landing (and the shake) take
    zoom = 0.14

    def bloom(i: int) -> float:  # short and hard: 5 frames up, 2 at full strength, 8 down
        if i < c - 5 * ff:
            return 0.0
        if i < c - ff:
            return math.pow((i - (c - 5 * ff)) / (4 * ff), 1.4)
        if i <= c + ff:
            return 1.0
        return max(0.0, 1 - (i - (c + ff)) / (8 * ff)) ** 2

    def scaled_bloom(kk: float, i: int) -> float:  # the bloom of one colour channel
        return 255 * bloom(i) * kk

    hard, fw, bright = fx.label("k"), fx.label("fw"), fx.label("c")
    cut = crossfade(
        fx, lambda i: 0.0 if i < c else 1.0, fx.ta, fx.tb, hard
    )  # hard cut under the plateau
    # warm gold-white bloom, stronger in the middle, SCREEN-blended (keeps contrast, no grey fog)
    channels = ":".join(
        f"{ch}='min(255,{table(partial(scaled_bloom, kk), fx.m, 'N')}"
        f"*(1.05-0.35*hypot(X/8-1,Y/8-1)))'"
        for ch, kk in (("r", 1.0), ("g", 0.86), ("b", 0.55))
    )
    glow = (
        f"color=c=black:s=16x16:r={fx.fps},format=gbrp,trim=end_frame={fx.m},geq={channels},"
        f"scale={fx.w}:{fx.h}:flags=bilinear,format=gbrp[{fw}]"
    )
    f = fx.at()
    d = f"clip(1-({f}-{c})/{punch},0,1)"
    # push in, then the landing punch
    z = f"if(lt({f},{c}),1+{zoom}*pow(clip({f}/{c},0,1),2.2),1+{zoom}*pow({d},2))"
    shx = f"if(gt({f},{c}),{40 * fx.s:.2f}*pow({d},2)*sin({f}*{3.1 / ff:.4f}),0)"
    shy = f"if(gt({f},{c}),{28 * fx.s:.2f}*pow({d},2)*sin({f}*{4.3 / ff:.4f}+1),0)"
    return (
        f"{cut};{glow};[{hard}][{fw}]blend=all_mode=screen[{bright}];"
        f"[{bright}]perspective={quad(fx, z, '0', shx, shy)}:eval=frame:interpolation=linear,"
        f"format=yuv420p[{fx.out}]"
    )


# --------------------------------------------------------------------------- 4 spin
def spin(fx: Fx) -> str:
    k, shutter = SPIN_SAMPLES, 1.2
    f = fx.at(k, shutter)
    # a full turn, slow-fast-slow across the window
    phi = f"(PI*2*{smoother_expr(f'{f}/{fx.m - 1}')})"
    # keeps the turned frame inside the source (|cos| + H/W |sin|); the margin fades to 1.0 at
    # 0 and 360 degrees
    z = f"((abs(cos({phi}))+{fx.h / fx.w:.5f}*abs(sin({phi})))*(1+0.03*(1-cos({phi}))/2))"
    turn = f"perspective={quad(fx, z, phi)}:eval=frame:interpolation=linear"
    cy = fx.label("cy")
    return ";".join(
        [
            crossfade(fx, swap_weight(fx, 5.0), fx.ta, fx.tb, cy),
            supersampled(fx, k, turn, cy, fx.out).replace(
                f"setpts=N/({fx.fps}*TB)[{fx.out}]",
                f"setpts=N/({fx.fps}*TB),format=yuv420p[{fx.out}]",
            ),
        ]
    )


# --------------------------------------------------------------------------- 5 cube_flip
def cube_flip(fx: Fx) -> str:
    """Ray-cast a w-wide square-section box turning about the vertical axis (A front, B right face).

    Corners are projected with a pin-hole camera (perspective sense=destination): focal
    length 0.5 w for
    strong perspective, the camera pulls back mid-turn so the box fits; B overshoots 4.5 degrees and
    rocks back."""
    m, ff = fx.m, fx.ff
    h, fl = fx.w / 2, 0.5 * fx.w
    pull = 0.25 * fx.w
    rock_from, rock_len = m - 12 * ff, 10 * ff

    def alpha_py(i: float) -> float:
        rock = math.sin(math.pi * min(max((i - rock_from) / rock_len, 0), 1))
        return math.pi / 2 * (smoother(i / (m - 1)) + 0.05 * rock)

    f = fx.at()
    rock = f"0.05*sin(PI*clip(({f}-{rock_from})/{rock_len},0,1))"
    al = f"(PI/2*({smoother_expr(f'{f}/{m - 1}')}+{rock}))"
    dc = f"({h + fl}+{pull}*sin(2*ld(0)))"

    def corner(face: str, uc: float, yw: float) -> tuple[str, str]:
        if face == "A":
            x = f"(-{h}*sin(ld(0))+({uc})*cos(ld(0)))"
            z = f"(-{h}*cos(ld(0))-({uc})*sin(ld(0)))"
        else:
            x = f"({h}*cos(ld(0))+({uc})*sin(ld(0)))"
            z = f"(-{h}*sin(ld(0))+({uc})*cos(ld(0)))"
        pre = f"st(0,{al});st(1,{dc});"
        depth = f"({z}+ld(1))"
        return f"'{pre}{fx.cx}+{fl}*{x}/{depth}'", f"'{pre}{fx.cy}+{fl}*({yw})/{depth}'"

    def persp(face: str) -> str:
        parts: list[str] = []
        for i, (uc, yw) in enumerate(((-h, -fx.cy), (h, -fx.cy), (-h, fx.cy), (h, fx.cy))):
            x, y = corner(face, uc, yw)
            parts += [f"x{i}={x}", f"y{i}={y}"]
        return (
            "perspective=" + ":".join(parts) + ":sense=destination:eval=frame:interpolation=linear"
        )

    vis_a: list[int] = []
    vis_b: list[int] = []
    for i in range(m):
        a = alpha_py(i)
        distance = h + fl + pull * math.sin(2 * a)
        if math.cos(a) * distance > h + 1:
            vis_a.append(i)
        if math.sin(a) * distance > h + 1:
            vis_b.append(i)

    def enable(frames: list[int]) -> str:
        return "+".join(f"eq(n,{i})" for i in frames) or "0"

    def turned_a(i: int) -> float:  # a face darkens as it turns away
        return 1 - 0.6 * math.pow(min(max(math.sin(alpha_py(i)), 0), 1), 1.2)

    def turned_b(i: int) -> float:
        return 0.4 + 0.6 * math.pow(min(max(math.sin(alpha_py(i)), 0), 1), 1.2)

    (ta1, ta2, tb1, tb2, ga, gb, bgs, bg, pa, pb, sa, sb, k1, k2, fa, fb, l1) = (
        fx.label(name)
        for name in (
            "ta1", "ta2", "tb1", "tb2", "ga", "gb", "cbgs", "bg", "pa", "pb",
            "sa", "sb", "k1", "k2", "fa", "fb", "l1",
        )
    )  # fmt: skip
    rim = max(1, round(3 * fx.s))
    return ";".join(
        [
            f"[{fx.ta}]format=gbrp,split=2[{ta1}][{ta2}];[{fx.tb}]format=gbrp,split=2[{tb1}][{tb2}]",
            # black rim: perspective clamps to the edge pixels, so outside the face stays black
            f"[{ta1}]drawbox=0:0:iw:ih:color=black:t={rim}[{ga}];"
            f"[{tb1}]drawbox=0:0:iw:ih:color=black:t={rim}[{gb}]",
            # background: a blurred, darkened copy of the clips (A fading to B) instead of black
            crossfade(fx, lambda i: smoother(i / (m - 1)), ta2, tb2, bgs),
            f"[{bgs}]scale={fx.w // 8}:{fx.h // 8},gblur=sigma=5,"
            f"scale={fx.w}:{fx.h}:flags=bilinear,"
            f"lutrgb=r=val*0.5:g=val*0.5:b=val*0.5[{bg}]",
            f"[{ga}]{persp('A')}[{pa}];[{gb}]{persp('B')}[{pb}]",
            mask_stream(fx, lambda i: 1 - turned_a(i), sa),
            mask_stream(fx, lambda i: 1 - turned_b(i), sb),
            f"color=c=black:s={fx.w}x{fx.h}:r={fx.fps},format=gbrp,trim=end_frame={m},split=2[{k1}][{k2}]",
            f"[{pa}][{k1}][{sa}]maskedmerge[{fa}];[{pb}][{k2}][{sb}]maskedmerge[{fb}]",
            f"[{bg}][{fb}]blend=all_mode=lighten:enable='{enable(vis_b)}'[{l1}]",
            f"[{l1}][{fa}]blend=all_mode=lighten:enable='{enable(vis_a)}',format=yuv420p[{fx.out}]",
        ]
    )


# --------------------------------------------------------------------------- 6 light_leak
def light_leak(fx: Fx) -> str:
    """Glow + reveal masks are generated at a quarter size with geq (smooth gradients, 16x
    fewer pixels),
    scaled up, then maskedmerge (A -> B behind the band) and a screen blend add the light.
    Two streaks
    (honey and pink-gold) sweep across; a slow camera push (A) / release (B) rides along via
    perspective."""
    m = fx.m
    lw, lh = max(fx.w // 4, 2), max(fx.h // 4, 2)
    orange = (1.0, 0.55, 0.18)  # honey / amber
    pink = (1.0, 0.52, 0.45)  # warm pink-gold
    up = f"(X/{lw}*0.6+Y/{lh}*0.45)"  # diagonal band coordinate (top-left to bottom-right sweep)

    def centre(i: int) -> float:
        return -0.7 + 2.65 * smoother(
            i / (m - 1)
        )  # band centre travels across the frame, slow-fast-slow

    def reveal(i: int) -> str:
        q = f"clip(({centre(i) - 0.1:.4f}-{up})/0.2+0.35,0,1)"
        return f"255*{q}*{q}*(3-2*{q})"

    def glow(i: int, ch: int) -> str:
        env = math.sin(math.pi * i / (m - 1)) ** 0.5
        d1 = f"({up}-({centre(i):.4f}))"
        d2 = f"({up}-({centre(i) - 0.3:.4f}))"
        g1 = f"exp(-{d1}*{d1}/if(gt({d1},0),0.05,0.3))*{1.0 * env * orange[ch]:.4f}"
        g2 = f"exp(-{d2}*{d2}/if(gt({d2},0),0.03,0.2))*{0.8 * env * pink[ch]:.4f}"
        # capped: no blown-out white centre
        return f"255*min({g1}+{g2}+{0.08 * env * orange[ch]:.4f},0.7)"

    g1_l, g2_l, gl_l, mk_l, mg_l, m2_l = (fx.label(n) for n in ("g1", "g2", "gl", "mk", "mg", "m2"))
    glow_clip = (
        f"color=c=black:s={lw}x{lh}:r={fx.fps},format=gbrp,trim=end_frame={m},"
        f"geq=r='{per_frame(fx, lambda i: glow(i, 0))}':g='{per_frame(fx, lambda i: glow(i, 1))}'"
        f":b='{per_frame(fx, lambda i: glow(i, 2))}',scale={fx.w}:{fx.h}:flags=bilinear[{gl_l}]"
    )
    rv = per_frame(fx, reveal)
    mask_clip = (
        f"color=c=black:s={lw}x{lh}:r={fx.fps},format=gbrp,trim=end_frame={m},"
        f"geq=r='{rv}':g='{rv}':b='{rv}',scale={fx.w}:{fx.h}:flags=bilinear[{mk_l}]"
    )
    f, c = fx.at(), fx.cut
    z = (
        f"if(lt({f},{c}),1+0.08*{smoother_expr(f'{f}/{c}')},"
        f"1+0.08*(1-{smoother_expr(f'({f}-{c})/{fx.tail(c)}')}))"
    )
    return ";".join(
        [
            f"[{fx.ta}]format=gbrp[{g1_l}];[{fx.tb}]format=gbrp[{g2_l}]",
            glow_clip,
            mask_clip,
            f"[{g1_l}][{g2_l}][{mk_l}]maskedmerge[{mg_l}];[{mg_l}][{gl_l}]blend=all_mode=screen,"
            f"format=yuv420p[{m2_l}]",
            f"[{m2_l}]perspective={quad(fx, z)}:eval=frame:interpolation=linear[{fx.out}]",
        ]
    )


# --------------------------------------------------------------------------- 7 lens_warp
def lens_warp(fx: Fx) -> str:
    m, c = fx.m, fx.cut

    def strength(
        i: int,
    ) -> (
        float
    ):  # builds slowly (lead-in), peaks at the swap, unwinds with a small pincushion rebound
        if i <= c:
            return 2.0 * math.pow(i / c, 2.2)
        q = (i - c) / fx.tail(c)
        return 2.0 * math.pow(1 - smoother(q), 1.6) - 0.22 * math.sin(math.pi * q) * (1 - q)

    f = fx.at()
    z = (
        f"if(lt({f},{c}),1+0.15*pow(clip({f}/{c},0,1),2.2),"
        f"1+0.15*pow(1-clip(({f}-{c})/{fx.tail(c)},0,1),2.2))"
    )  # push in on A, release on B
    chain: list[str] = []
    for i in range(m):
        s = strength(i)
        for part in (max(-1.0, min(1.0, s)), max(0.0, s - 1.0)):  # two stacked passes for the peak
            if abs(part) > 0.01:
                chain.append(
                    f"lenscorrection=k1={-0.95 * part:.4f}:k2={0.85 * part:.4f}:i=bilinear:"
                    f"enable='eq(n,{i})'"
                )
    mixed = fx.label("c")
    return ";".join(
        [
            crossfade(fx, swap_weight(fx, 3.0), fx.ta, fx.tb, mixed),
            f"[{mixed}]perspective={quad(fx, z)}:eval=frame:interpolation=linear,"
            f"{','.join([*chain, 'format=yuv420p'])}[{fx.out}]",
        ]
    )


# --------------------------------------------------------------------------- 8 split_curtain
CURTAIN_SHADOW_PX = 130  # width of the cast shadow on B, tuned at 1080 px wide
CURTAIN_SHADOW_ALPHA = 170  # its darkest alpha (of 255), next to the half
CURTAIN_BLUR_RATIO = 0.25  # blur sigma / px the halves travelled in the frame
CURTAIN_DEPTH = 0.06  # B starts 6 % larger and settles to 100 %


def curtain_ease(q: float) -> float:
    """Strong ease-out (quartic): most of the way in the first third, then it glides to rest."""
    q = min(max(q, 0.0), 1.0)
    return 1 - (1 - q) ** 4


def split_curtain(fx: Fx) -> str:
    """A parts in the middle and its two halves slide off to the sides (motion blur that follows
    their speed, a shadow cast on B next to each), B behind them settles from 106 to 100 %.

    The halves are still during the lead-in, open over the overlap and are gone when it ends."""
    m, w, h = fx.m, fx.w, fx.h
    left_w = (w // 2) // 2 * 2  # even (4:2:0 chroma), so the halves cut cleanly
    right_w = w - left_w
    n = max(fx.n, 1)

    def opened(i: float) -> float:
        return curtain_ease((i - fx.lead) / n)

    sw = max(round(CURTAIN_SHADOW_PX * fx.s), 2)
    # The `n` of an overlay expression counts from 1 in the FFmpeg builds this studio runs (every
    # other filter counts from 0), so the positions are looked up at n - 1.
    over = "n-1"
    # the halves: left one at -left_w * e, right one at left_w + right_w * e
    left_x = table(lambda i: -left_w * opened(i), m, over)
    right_x = table(lambda i: left_w + right_w * opened(i), m, over)
    # a shadow strip lies on B along the inner edge of each half and fades as the halves leave
    shadow_l_x = table(lambda i: left_w * (1 - opened(i)), m, over)
    shadow_r_x = table(lambda i: left_w + right_w * opened(i) - sw, m, over)
    shade = table(lambda i: (1 - opened(i)) ** 0.6, m, "N")
    blur_l: list[str] = []
    blur_r: list[str] = []
    for i in range(m):  # horizontal motion blur sized by the speed the half had this frame
        step = opened(i) - opened(i - 1)
        for blur, travel in ((blur_l, left_w), (blur_r, right_w)):
            sigma = CURTAIN_BLUR_RATIO * step * travel
            if sigma >= 0.5:
                blur.append(f"gblur=sigma={sigma:.2f}:sigmaV=0.01:steps=2:enable='eq(n,{i})'")
    zoom = table(
        lambda i: 1 + CURTAIN_DEPTH * (1 - curtain_ease((i - fx.lead) / (n + fx.settle))), m, "on"
    )
    names = ("a1", "a2", "al", "ar", "b", "sl", "sr", "o1", "o2", "o3")
    a1, a2, al, ar, b, sl, sr, o1, o2, o3 = (fx.label(name) for name in names)

    def strip(alpha: str, label: str) -> str:
        return (
            f"color=c=black:s={sw}x16:r={fx.fps},format=yuva444p,trim=end_frame={m},"
            f"geq=lum=0:cb=128:cr=128:a='{CURTAIN_SHADOW_ALPHA}*({shade})*{alpha}',"
            f"scale={sw}:{h}:flags=bilinear[{label}]"
        )

    def slide(base: str, over: str, x: str, label: str, fmt: str = "") -> str:
        return f"[{base}][{over}]overlay=x='{x}':y=0:eval=frame{fmt}[{label}]"

    return ";".join(
        [
            f"[{fx.tb}]perspective={quad(fx, f'({zoom})')}:eval=frame:interpolation=linear[{b}]",
            f"[{fx.ta}]split=2[{a1}][{a2}]",
            f"[{a1}]crop={left_w}:{h}:0:0,{','.join([*blur_l, 'format=yuv420p'])}[{al}]",
            f"[{a2}]crop={right_w}:{h}:{left_w}:0,{','.join([*blur_r, 'format=yuv420p'])}[{ar}]",
            strip(f"pow(1-X/{sw},2)", sl),
            strip(f"pow(X/{sw},2)", sr),
            # shadows first (on B), then the halves over them
            slide(b, sl, shadow_l_x, o1, ":format=auto"),
            slide(o1, sr, shadow_r_x, o2, ":format=auto"),
            slide(o2, al, left_x, o3),
            f"[{o3}][{ar}]overlay=x='{right_x}':y=0:eval=frame,format=yuv420p[{fx.out}]",
        ]
    )


# --------------------------------------------------------------------------- the table
class CgiSpec(NamedTuple):
    """The fields of filtergraph.CustomTransition (filtergraph builds one from each of these)."""

    overlap_ms: int
    lead_ms: int
    settle_ms: int
    min_overlap_ms: int
    fallback_xfade: str
    builder: CustomBuilder


def _builder(draw: Callable[[Fx], str]) -> CustomBuilder:
    """The CustomBuilder of an effect drawn from its geometry."""

    def build(
        *,
        ta: str,
        tb: str,
        out: str,
        lead: int,
        overlap: int,
        settle: int,
        width: int,
        height: int,
        fps: int,
    ) -> str:
        fx = Fx(ta, tb, out, lead, overlap, settle, width, height, fps)
        return draw(fx)

    return build


def _spec(
    draw: Callable[[Fx], str],
    *,
    overlap_ms: int,
    settle_ms: int,
    fallback_xfade: str,
    lead_ms: int = 300,
) -> CgiSpec:
    # Under 60 % of the overlap the swap is too short to read as the effect: the xfade is
    # drawn instead.
    return CgiSpec(
        overlap_ms=overlap_ms,
        lead_ms=lead_ms,
        settle_ms=settle_ms,
        min_overlap_ms=overlap_ms * 6 // 10,
        fallback_xfade=fallback_xfade,
        builder=_builder(draw),
    )


CGI_TRANSITIONS: dict[str, CgiSpec] = {
    "whip": _spec(whip, overlap_ms=500, settle_ms=400, fallback_xfade="slideleft"),
    "zoom_through": _spec(zoom_through, overlap_ms=700, settle_ms=300, fallback_xfade="zoomin"),
    "flash_hit": _spec(flash_hit, overlap_ms=600, settle_ms=400, fallback_xfade="fadewhite"),
    "spin": _spec(spin, overlap_ms=700, settle_ms=300, fallback_xfade="radial"),
    "cube_flip": _spec(cube_flip, overlap_ms=700, settle_ms=300, fallback_xfade="slideleft"),
    "light_leak": _spec(light_leak, overlap_ms=700, settle_ms=300, fallback_xfade="fade"),
    "lens_warp": _spec(lens_warp, overlap_ms=700, settle_ms=300, fallback_xfade="zoomin"),
    # the halves open in 400 ms (fast, strong ease-out); under 60 % of that it is a plain horzopen
    "split_curtain": _spec(
        split_curtain, overlap_ms=400, settle_ms=300, fallback_xfade="horzopen", lead_ms=200
    ),
}
