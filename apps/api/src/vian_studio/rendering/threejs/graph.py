"""Three.js layers in the filter graph (task J2): which 3D transition or overlay of a clip can be
drawn, where it sits, what the page is given, and the chains that read the rendered file.

A clip carries two code-only fields (planning/schemas.py `VideoClip`): `transition_3d` (an
approved scene transition, drawn into the NEXT clip instead of `transition_out`) and `overlay_3d`
(an approved overlay). Only code sets them, on a script the owner approved (J3 puts one there when
the owner takes a 3D suggestion). With `render_threejs` off the builder never reads them: the graph
is byte for byte the one without them, and so is the stored timeline (both are left out of the JSON
while None).

A render with them (rendering/service.py, `render_layers`):
  1. `FilterGraphBuilder.threejs_taps` (pure) plans the sites that fit (`plan_sites`) and, for each,
     an FFmpeg command that writes the frames the page needs FROM THE CLIPS' OWN CHAINS (same read
     window, crop, motion and look as the render), so a 3D segment continues the picture;
  2. the service runs those, the motion analysis (sparks2, steam3) and `ThreeJsStage.render`; a site
     that fails is left out with a `threejs_skipped` warning, never the render;
  3. `build` gets the files (`RenderAssets.threejs`) and reads each with `SAFE_INPUT_ARGS`. A
     transition takes the window a custom transition would draw (lead + overlap + settle, the same
     sound crossfade), so every clip keeps its planned start. An overlay is laid on the clip's
     own stream before the joins (an xfade out of the clip carries it): logo3d and carousel
     replace their frames (drawn over the clip's own frames / landing on its frame), sparks2 is
     screen-blended, steam3 is overlaid by its alpha.

Where an overlay sits in the clip's stream (frames from the clip's start, its overlap included):
never inside a 3D transition into or out of the clip (`lo`, `hi`). logo3d ends at `hi` (drawn
over the clip's last frames, so the cut or the xfade that follows still shows it), carousel starts
at `lo` and lands full-frame on the clip's frame just after it, sparks2 covers `lo`-`hi` and only
on a scene where fire was found (`SceneCues.fire`), steam3 from the lid coming off (or `lo` for a
bowl or plate) to `hi` and only over a box marked `steam_ok`. A site that does not fit is warned
about.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, NamedTuple

from vian_studio.media.probe import MediaInfo
from vian_studio.sources.frame_text import (
    SWIRL_TEXT_SHARE as SWIRL_TEXT_SHARE,
)
from vian_studio.sources.frame_text import (
    SWIRL_TEXT_WORDS as SWIRL_TEXT_WORDS,
)
from vian_studio.sources.frame_text import (
    heavy_text as heavy_text,
)

TRANSITIONS_3D: tuple[str, ...] = ("shatter", "curl", "particles", "ink-bleed", "swirl")
OVERLAYS_3D: tuple[str, ...] = ("logo3d", "carousel", "sparks2", "steam3")
SKIPPED = "threejs_skipped"  # the warning code of a 3D site left out
# The reason given for a site on a source the taps would read in the wrong colours (J2-fix).
NOT_BT709 = "Nguồn không phải BT.709"
# J2-fix (c): swirl smears text burned into a picture into stripes; not drawn on such a scene
SWIRL_OCR = "Cảnh có chữ in sẵn (Scene.ocr), xoáy làm chữ thành sọc"
STUDIO_PIX_FMT = "yuv420p"  # the studio's clips: yuv420p, limited range, BT.709 tags


class Timing3d(NamedTuple):
    """A 3D transition's window (the fields of filtergraph.CustomTransition but the builder): the
    lead-in L (A plays, B still on its first frame), the overlap N (both play; the sound
    crossfades) and the settle S (A on its last frame, B plays) the segment is rendered over."""

    overlap_ms: int
    lead_ms: int
    settle_ms: int
    min_overlap_ms: int


# The spike segments ran 90 frames with B moving from frame 20 and the swap about frames 24-70; here
# the swap is fitted to the overlap (progress-based effects) and shatter keeps its physics (the
# shards fly for ~1.8 s after A has stopped, over B).
TRANSITION_TIMING: Mapping[str, Timing3d] = {
    # shatter: the tail is cut to 0.7 s after the overlap (J2-fix round 3, K4-3d: burst to clear
    # frame in about a second; the shards shrink away over its last 8 frames, `SHATTER_LOOK`)
    "shatter": Timing3d(overlap_ms=600, lead_ms=133, settle_ms=700, min_overlap_ms=360),
    # curl: the spike's 46 frames of turning page (t0 24 - t1 70)
    "curl": Timing3d(overlap_ms=1533, lead_ms=133, settle_ms=133, min_overlap_ms=700),
    # particles: the spike's 54 frames from the first particle leaving A to the last one landing
    # on B (`particle_times`); B keeps forming over A's last frame for the settle
    "particles": Timing3d(overlap_ms=1200, lead_ms=133, settle_ms=600, min_overlap_ms=700),
    "ink-bleed": Timing3d(overlap_ms=1200, lead_ms=133, settle_ms=133, min_overlap_ms=700),
    "swirl": Timing3d(overlap_ms=1200, lead_ms=133, settle_ms=133, min_overlap_ms=700),
}
# The overlays with an approved length of their own (frames at 30 fps, threejs/effects.py).
FIXED_OVERLAY_FRAMES: Mapping[str, int] = {"logo3d": 84, "carousel": 96}
MIN_LIVE_OVERLAY_MS = 1000  # sparks2 / steam3: a shorter window is not drawn
CARDS = 4  # carousel: card1..card4.jpg, the last one is the clip's own frame it lands on
# logo3d: where the logo may stand (its centre, px up from the frame's middle at 1080x1920: the
# approved upper third first, then the band above it (often wall or sky, above a caption), then
# low, then the middle) and how far it reaches up and down; it goes to the first one no on-screen
# text meets while it is up (the text is drawn over it).
# All inside the safe zone (200 px from the top, 480 from the bottom: subtitles.SAFE_ZONE).
LOGO_HEIGHTS = (360, 620, -280, 0)
LOGO_REACH_PX = 120
# Away from the upper third (Neon, J2): the page's dark shade over the top half is left off (it is
# there to set off a logo up top) and the logo is narrower (560 px, not 820), so it covers less.
LOGO_TOP = 360
LOGO_LOW_WIDTH = 560
LOGO_FADE_MS = 300  # logo3d fades out over the clip before its cut (it never ends abruptly)
STEAM_TOP_SHARE = 0.25  # steam rises from a quarter down the box marked steam_ok (its food line)
SHATTER_IMPACT_FRAMES = 4  # the glass breaks this many frames after B starts moving
# J2-fix round 4: where the next clip's text may come up, MEASURED on rendered frames (the J2 demo
# script without text, each effect against the plain cut; dieu-phoi/giai-doan-b/STATUS-J2-fix.md):
# the first frame from which at most a third of the text box is covered by the 3D layer (A, shards,
# particles still flying), for good (Opus: the strict threshold; at half, shatter's text came up
# with shards still flying over it). Per effect: (frames after the lead, of a progress window of so
# many frames) for curl / ink-bleed / swirl (t0..t1) and particles (its span); scaled in proportion
# to the window a site has. shatter: frames after the impact (at 30 fps). K4-3d (Neon: the text
# only comes up on a clear text box): shatter and particles are measured for good at no more than
# a tenth of the text box covered (curl / ink-bleed / swirl keep a third); shatter's 30 of 43 is
# still sooner after the cut than the old 40 of 52.
SWAP_MEASURED: Mapping[str, tuple[int, int]] = {
    "curl": (29, 46),  # 33 of a 54-frame window
    "ink-bleed": (10, 30),  # 14 of 38
    "swirl": (25, 30),  # 29 of 38
    "particles": (13, 32),  # 17 of 58 (K4-3d sweep of 32 frames; strict: at most a tenth covered)
}
SHATTER_SWAP_FRAMES = 22  # 30 of 43 (impact at 8; K4-3d round 2, strict: at most a tenth covered)
# J2-fix (b): the pipeline's look of the spike pages. curl: the page turns evenly over its window
# (the spike's cubic easing left most of it still). particles (K4-3d, Neon's look): a soft diagonal
# sweep that crosses the picture in PARTICLE_LAUNCH frames with round dots lifting off its edge for
# PARTICLE_FLIGHT frames (the page draws no cell grid, so no frame is ever without a picture).
CURL_EASE = "smooth"
PARTICLE_SPAN = 32  # frames at 30 fps from the sweep's start to the last dot gone (about 1 s)
PARTICLE_LAUNCH = 22  # frames the sweep takes to cross the picture (0.73 s)
PARTICLE_FLIGHT = 10  # frames a dot lives (the page stretches it 1-1.4 times per dot)
# J2-fix (c): the incoming picture twists a third as much and shows through sooner (the
# approved strength and radius are kept)
SWIRL_OVER: Mapping[str, str] = {
    "strength": "0.38",
    "radius": "0.75",
    "inTwist": "0.35",
    "revealFrom": "0.2",
    "revealTo": "0.55",
    "inBlur": "0.15",  # round 3: the incoming picture keeps 15 % of the unwinding motion blur
}
# J2-fix round 3: shatter as in the spike reel but no shard grows past SHATTER_MAX_PX on screen
# (it shrinks instead, so none comes up close to the lens as a frosted pane), the shards fly
# toward the camera at 60 % of the speed, and they shrink away over the last 6 frames (tEnd).
SHATTER_LOOK: Mapping[str, float] = {"maxPx": 320, "zScale": 0.45}
# Round 3: thinner, shorter steam (the approved look is thin and faint): 60 % of the page's gain
# (0.36), 60 % of its rise (0.2 of the frame), 80 sprites instead of 110. K4-3d (Neon's look): gain
# 0.21 (K4-3d round 3: 0.32, Neon found it too faint), rise 0.19, 70 sprites, a narrower foot
# (effects.py spread 230) and a finer blur there.
STEAM3_LOOK: Mapping[str, float] = {"gain": 0.32, "rise": 0.19, "count": 70}
# Round 3 (swirl and burned-in text): thresholds and `heavy_text` live in `sources/frame_text.py`.
TAP_DIRS: Mapping[str, tuple[str, ...]] = {
    "transition": ("a", "b"),
    "logo3d": ("a",),
    "carousel": ("cards",),
    "sparks2": (),
    "steam3": (),
}
TAP_VIDEO = "clip.mp4"  # sparks2 / steam3: the clip's window, analysed by motion.py
MOTION_FILE = "motion.json"

SiteKind = Literal["transition", "overlay"]


@dataclass(frozen=True)
class SceneCues:
    """What a scene's regions (intelligence/regions.py) say for the 3D overlays, in the rendered
    9:16 frame and in SOURCE ms: `fire` (flames were found) and when (`fire_span_ms`, None:
    unknown); where vapour may rise (`steam_at`: x, y as 0-1 of the frame, over a box marked
    `steam_ok`; None: nowhere) and from when (`steam_from_ms`: the lid comes off; None: no lid);
    where its own text is (`text_rows`)."""

    fire: bool = False
    fire_span_ms: tuple[int, int] | None = None
    steam_at: tuple[float, float] | None = None
    steam_from_ms: int | None = None
    # the rows (top, bottom px of the 1920 high frame) of the text already burned into the scene
    # (`Scene.ocr`, rendering/source_text.py): logo3d keeps clear of them
    text_rows: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class Site:
    """One 3D layer to render. A transition: `clip` is A (joined to clip + 1), `start` A's frame
    (in A's own stream) where the segment begins, `frames` = lead + overlap + settle. An overlay:
    `clip` is its clip, `start` its first frame in the clip's stream, `frames` its length."""

    kind: SiteKind
    effect: str
    clip: int
    start: int
    frames: int
    lead: int = 0
    overlap: int = 0
    settle: int = 0
    y: int | None = None  # logo3d: the logo's height (up from the frame's middle, at 1080 wide)


@dataclass(frozen=True)
class TapPlan:
    """The FFmpeg command (an argument list, run in the site's work folder, `dirs` made first)
    that writes what the page needs for `site`, cut from the clips' own chains: frames `a/`,
    `b/` (jpeg, f0001.jpg...), cards `cards/card1-4.jpg` or the clip's window `clip.mp4`."""

    site: Site
    argv: tuple[str, ...]
    dirs: tuple[str, ...]


@dataclass(frozen=True)
class ThreeJsLayer:
    """A rendered site: the file `build` reads (mp4, or mov with alpha for steam3)."""

    site: Site
    path: Path


def frames_at(ms: int, fps: int) -> int:
    """Whole frames in `ms` at `fps` (nearest), as filtergraph counts them."""
    return (ms * fps + 500) // 1000


def overlay_frames(effect: str, fps: int) -> int | None:
    """The approved length of a fixed-length overlay at `fps` (None: as long as its window)."""
    frames = FIXED_OVERLAY_FRAMES.get(effect)
    return None if frames is None else max(1, round(frames * fps / 30))


def overlay_site(  # noqa: PLR0911, PLR0913
    effect: str,
    clip: int,
    lo: int,
    hi: int,
    fps: int,
    source_in_ms: int,
    cues: SceneCues | None,
) -> Site | str:
    """Where overlay `effect` of clip `clip` sits in its stream (frames `lo` to `hi` are free),
    or why it cannot be drawn."""
    fixed = overlay_frames(effect, fps)
    if fixed is not None:
        need = fixed + (1 if effect == "carousel" else 0)  # carousel lands on the next frame
        if hi - lo < need:
            return f"the clip has {hi - lo} free frames, it needs {need}"
        start = hi - fixed if effect == "logo3d" else lo
        return Site("overlay", effect, clip, start, fixed)
    least = frames_at(MIN_LIVE_OVERLAY_MS, fps)
    if effect == "sparks2":
        if cues is None or not cues.fire:
            return "no fire was found in the scene"
        if cues.fire_span_ms is not None:
            first = source_in_ms + lo * 1000 // fps
            last = source_in_ms + hi * 1000 // fps
            if cues.fire_span_ms[1] < first or cues.fire_span_ms[0] > last:
                return "the fire is not on screen during the clip"
        start = lo
    else:  # steam3
        if cues is None or cues.steam_at is None:
            return "no dish or opened pot where steam may rise (steam_ok)"
        start = lo
        if cues.steam_from_ms is not None:
            start = max(lo, frames_at(cues.steam_from_ms - source_in_ms, fps))
    if hi - start < least:
        return f"the clip has {max(0, hi - start)} frames for it, it needs {least}"
    return Site("overlay", effect, clip, start, hi - start)


def color_issue(info: MediaInfo) -> str | None:
    """Why a 3D site may not be cut from a source with these colours, None when it may. The taps
    read every clip as BT.709 limited (`jpeg_frames`) and the stage writes BT.709 limited back,
    so a source tagged otherwise (another matrix or transfer, full range, a jpeg pix_fmt) would
    come back in other colours than the rest of its clip. The primaries are not checked: neither
    the render nor the taps convert them, so a Display P3 clip (smpte432, 3 of the library) comes
    back as it goes in (Opus, J2-fix). An untagged source is taken as BT.709 when its picture is
    the studio's (yuv420p), as every clip of the library is."""
    found = [
        f"{name}={value}"
        for name, value in (
            ("color_space", info.color_space),
            ("color_transfer", info.color_transfer),
        )
        if value is not None and value != "bt709"
    ]
    if info.color_range is not None and info.color_range != "tv":
        found.append(f"color_range={info.color_range}")
    fmt = info.pix_fmt
    untagged = None in (info.color_space, info.color_transfer)
    if fmt is not None and (fmt.startswith("yuvj") or (untagged and fmt != STUDIO_PIX_FMT)):
        found.append(f"pix_fmt={fmt}")
    if not found:
        return None
    return f"{NOT_BT709} ({', '.join(found)})"


def logo_height(texts: Sequence[tuple[float, float]]) -> int | None:
    """The first of LOGO_HEIGHTS whose band meets none of `texts` (top and bottom px of every
    text block on screen with the logo, at 1920 high), None when every one does."""
    for y in LOGO_HEIGHTS:
        centre = 960 - y
        if all(
            bottom <= centre - LOGO_REACH_PX or top >= centre + LOGO_REACH_PX
            for top, bottom in texts
        ):
            return y
    return None


def transition_params(site: Site, fps: int) -> dict[str, Any]:
    """What the page gets for a transition site: A's frames (`/work/a`: lead + overlap, the page
    holds the last one), B's (`/work/b`: overlap + settle, held on the first one for the lead)
    and the effect's timing fitted to the window."""
    lead, n, settle = site.lead, site.overlap, site.settle
    params: dict[str, Any] = {
        "aDir": "/work/a",
        "aCount": lead + n,
        "bDir": "/work/b",
        "bCount": n + settle,
        "bOffset": lead,
    }
    if site.effect in ("curl", "ink-bleed", "swirl"):
        params.update(t0=lead, t1=lead + n)
        if site.effect == "curl":
            params["ease"] = CURL_EASE
        elif site.effect == "swirl":
            params["over"] = dict(SWIRL_OVER)
    elif site.effect == "particles":
        params["t"] = list(particle_times(site, fps))
    else:  # shatter: the physics run in frames at 30 fps
        params["tImpact"] = lead + max(1, round(SHATTER_IMPACT_FRAMES * fps / 30))
        params.update(SHATTER_LOOK)
        params["tEnd"] = site.frames
    return params


def particle_times(site: Site, fps: int) -> tuple[int, int, int, int]:
    """particles' launch window and landing window (frames of the segment): the spike's span,
    launch and flight at `fps`, squeezed into a shorter window in the same proportions."""
    span = min(max(4, round(PARTICLE_SPAN * fps / 30)), max(4, site.overlap + site.settle))
    launch = round(span * PARTICLE_LAUNCH / PARTICLE_SPAN)
    flight = round(span * PARTICLE_FLIGHT / PARTICLE_SPAN)
    lead = site.lead
    return (lead, lead + launch, lead + flight, lead + span)


def swap_frame(site: Site, fps: int) -> int:
    """The frame of a 3D transition's segment from which at most a third of the text box is still
    covered by the 3D layer (shards and particles in flight included; SWAP_MEASURED): the next
    clip's text waits for it (J2-fix a, round 4)."""
    lead = site.lead
    if site.effect in SWAP_MEASURED:  # measured, in proportion to this site's window
        after, measured = SWAP_MEASURED[site.effect]
        if site.effect == "particles":
            launch0, _, _, land1 = particle_times(site, fps)
            window = land1 - launch0
        else:
            window = site.overlap
        frame = lead - (-after * window // measured)
    else:  # shatter
        impact = lead + max(1, round(SHATTER_IMPACT_FRAMES * fps / 30))
        frame = impact + round(SHATTER_SWAP_FRAMES * fps / 30)
    return min(frame, site.frames - 1)


def overlay_params(site: Site, cues: SceneCues | None) -> dict[str, Any]:
    """What the page gets for an overlay site (files under the site's work folder)."""
    if site.effect == "logo3d":
        # no camera push-in: the clip behind the logo stays pixel-still, so the layer dissolves
        # back into the clip at its end without a ghost (LOGO_FADE_MS)
        params: dict[str, Any] = {"aDir": "/work/a", "aCount": site.frames, "push": 0}
        if site.y is not None:
            params["y"] = site.y
        if site.y is not None and site.y != LOGO_TOP:
            params.update(shade=0, width=LOGO_LOW_WIDTH)
        return params
    if site.effect == "carousel":
        return {"dir": "/work/cards"}
    if site.effect == "sparks2":
        return {"motion": f"/work/{MOTION_FILE}"}
    assert cues is not None and cues.steam_at is not None  # plan_sites only keeps such a site
    x, y = cues.steam_at
    return {
        "motion": f"/work/{MOTION_FILE}",
        "ex": round(x - 0.5, 4),
        "ey": round(y, 4),
        **STEAM3_LOOK,
    }


def page_params(site: Site, fps: int, cues: SceneCues | None) -> dict[str, Any]:
    if site.kind == "transition":
        return transition_params(site, fps)
    return overlay_params(site, cues)


# ------------------------------------------------------------------ regions -> cues
def cover_point(x: float, y: float, width: int, height: int) -> tuple[float, float] | None:
    """A point (0-1 of a `width` x `height` source frame) in the 9:16 frame the render crops it
    to (scale to cover, centre crop); None when the crop cuts it off."""
    if width <= 0 or height <= 0:
        return None
    source, target = width / height, 9 / 16
    if source > target:  # wider: the sides are cut
        share = target / source
        x = (x - (1 - share) / 2) / share
    else:  # taller: the top and bottom are cut
        share = source / target
        y = (y - (1 - share) / 2) / share
    if not (0 <= x <= 1 and 0 <= y <= 1):
        return None
    return x, y


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def scene_cues(
    regions: object, width: int, height: int, scene_start_ms: int, *, lid_given: bool = False
) -> SceneCues | None:
    """The cues of a stored `Scene.regions` value (`SceneRegions.to_json`): fire when
    `fire_center` is set (its span moved to source ms), steam over the best box marked
    `steam_ok` (a pot or wok only with its lid seen coming off: `lid_open_ms`). With `lid_given`
    (a person gave the moment the lid comes off, `VideoClip.steam_open_ms`, as for the 2D steam) a
    pot or wok the detector could not vouch for (`steam_ok: false`) carries steam too, from
    that moment (filtergraph `threejs_sites`) and not from the detector's. None: nothing."""
    if not isinstance(regions, dict):
        return None
    fire = isinstance(regions.get("fire_center"), list | tuple)
    span: tuple[int, int] | None = None
    raw_span = regions.get("fire_span_ms")
    if fire and isinstance(raw_span, list | tuple) and len(raw_span) == 2:
        first, last = (_number(v) for v in raw_span)
        if first is not None and last is not None:
            span = (scene_start_ms + int(first), scene_start_ms + int(last))
    steam_at: tuple[float, float] | None = None
    steam_from: int | None = None
    best = -1.0
    lid = _number(regions.get("lid_open_ms"))
    for item in regions.get("boxes") or ():
        if not isinstance(item, dict):
            continue
        has_lid = item.get("label") in ("pot", "wok")
        vouched = item.get("steam_ok") is True
        if not vouched and not (lid_given and has_lid and item.get("steam_ok") is False):
            continue
        box, score = item.get("box"), _number(item.get("score"))
        if not isinstance(box, list | tuple) or len(box) != 4 or score is None or score <= best:
            continue
        x0, y0, x1, y1 = (_number(v) for v in box)
        if x0 is None or y0 is None or x1 is None or y1 is None:
            continue
        if has_lid and lid is None and not (lid_given and not vouched):
            continue  # a pot may only steam once its lid is seen coming off
        point = cover_point((x0 + x1) / 2, y0 + (y1 - y0) * STEAM_TOP_SHARE, width, height)
        if point is None:
            continue
        best, steam_at = score, point
        steam_from = scene_start_ms + int(lid) if has_lid and vouched and lid is not None else None
    if not fire and steam_at is None:
        return None
    return SceneCues(fire, span, steam_at, steam_from)


# ------------------------------------------------------------------ chains of the render graph
def transition_chains(  # noqa: PLR0913
    prefix: str,
    a: str,
    b: str,
    out: str,
    start: int,
    site: Site,
    source: int,
    fps: int,
    size: tuple[int, int],
) -> list[str]:
    """`[a]` (the video so far) joined to `[b]` (the next clip, due at frame `start` of `[a]`)
    through the rendered segment of input `source`: A before (up to `start - lead`) + the
    segment (exactly `lead + overlap + settle` frames, a short file holds its last frame) + B
    from `overlap + settle` on: the length of the custom transition it replaces."""
    lead, n, settle = site.lead, site.overlap, site.settle
    total, cut = lead + n + settle, start - lead
    w, h = size
    p = prefix
    return [
        f"[{a}]trim=end_frame={cut},setpts=PTS-STARTPTS[{p}pre]",
        f"[{source}:v:0]setpts=PTS-STARTPTS,fps={fps},scale={w}:{h},setsar=1,format=yuv420p,"
        f"tpad=stop=2:stop_mode=clone,trim=end_frame={total},setpts=N/({fps}*TB)[{p}t]",
        f"[{b}]fps={fps},trim=start_frame={n + settle},setpts=PTS-STARTPTS[{p}post]",
        f"[{p}pre][{p}t][{p}post]concat=n=3:v=1:a=0,fps={fps}[{out}]",
    ]  # fmt: skip


def overlay_chains(  # noqa: PLR0913
    site: Site, mode: str, source: int, src: str, out: str, fps: int, size: tuple[int, int]
) -> list[str]:
    """The clip's stream `[src]` with overlay `site` (input `source`) on it, into `[out]`, as
    long as `[src]` (whatever its exact frame count). The layer starts at frame `start` (padded
    before with nothing) and the clip passes through once it ends. opaque (logo3d, carousel): it
    covers the frame, so its frames replace the clip's; screen (sparks2): screen-blended in RGB;
    alpha (steam3): overlaid by its alpha."""
    w, h = size
    p = f"td{site.clip}_"
    layer = (
        f"[{source}:v:0]setpts=PTS-STARTPTS,fps={fps},scale={w}:{h},setsar=1,"
        f"trim=end_frame={site.frames}"
    )
    if mode == "screen":
        to_rgb = "scale=in_color_matrix=bt709:in_range=tv,format=gbrp"
        return [
            f"[{src}]{to_rgb}[{p}m]",
            f"{layer},{to_rgb},tpad=start={site.start}:start_mode=add:color=black[{p}l]",
            f"[{p}m][{p}l]blend=all_mode=screen:eof_action=pass,"
            f"scale=out_color_matrix=bt709:out_range=tv,format=yuv420p[{out}]",
        ]
    alpha = "yuva420p" if mode == "opaque" else "rgba"
    if site.effect == "logo3d":  # the layer is the clip + the logo: fading its alpha out is a
        fade = max(1, round(LOGO_FADE_MS * fps / 1000))  # dissolve back to the clip
        alpha += f",fade=t=out:st={(site.frames - fade) / fps:.3f}:d={fade / fps:.3f}:alpha=1"
    return [
        f"{layer},format={alpha},tpad=start={site.start}:start_mode=add:color=black@0[{p}l]",
        f"[{src}][{p}l]overlay=0:0:format=auto:eof_action=pass,format=yuv420p[{out}]",
    ]


def site_warning(effect: str, clip: int, reason: str) -> str:
    return f"{SKIPPED}: clip {clip} {effect}: {reason}; drawn without it"


def tap_dirs(site: Site) -> tuple[str, ...]:
    """The folders the tap command writes frames into (created before it runs)."""
    return TAP_DIRS["transition" if site.kind == "transition" else site.effect]


def needs_motion(site: Site) -> bool:
    return site.effect in ("sparks2", "steam3")


def jpeg_frames() -> str:
    """The studio picture (yuv420p, BT.709 limited) as the full-range BT.601 jpeg frames the page
    reads (the stage encodes them back the other way: stage._OPAQUE_FILTER)."""
    return (
        "scale=in_color_matrix=bt709:in_range=tv,format=rgb24,"
        "scale=out_color_matrix=bt601:out_range=pc,format=yuvj420p"
    )
