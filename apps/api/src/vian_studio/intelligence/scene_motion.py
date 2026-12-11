"""Flame and pot-lid timing from a scene's analysis proxy (stage B, R1b).

Two cheap numpy passes over a few seconds of the 108x192 proxy, no model:

- fire: the INSIDE of bright, saturated red-orange patches whose brightness jumps from one frame
  to the next (a flame flickers there). A shaken orange object or a sign only changes along its
  edge, which an erosion removes; static orange food does not jump at all. Frames that are a
  quarter orange or a quarter near-white (walls, lamps, windows), yellow-orange flicker (fried
  food), specks under ~0.6% of the frame and whip pans are refused. Hard cuts split the window
  into shots and each shot is judged alone. Result: where (centre), how strong (0..1) and when
  (first and last flickering frame, ms from the window start);
- lid: the luminance of the pot's mouth (a strip along the top of the pot box) jumps and stays
  changed for HOLD_FRAMES frames while the frame as a whole does not. A lid coming off turns a
  bright lid into dark stew, or dark stew into steam; the direction is kept so the 3D effect can
  tell them apart.

Both return None when there is no clear evidence; nothing is guessed. Pure functions over an
array of frames (n, 192, 108, 3, uint8), so they are testable without ffmpeg. The thresholds were
tuned on the 1256 scenes of the live library (see STATUS-R1b.md for the counts and the limits).
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

Frames = NDArray[np.uint8]
Mask = NDArray[np.bool_]
Point = tuple[float, float]
Box = tuple[float, float, float, float]

WIDTH, HEIGHT = 108, 192  # analysis resolution (a 576x1024 frame / ~5.3)

# --- fire
FLICKER_STEP = 35.0  # luminance levels an orange pixel must jump by between two frames
MIN_FIRE_PIXELS = 8  # flickering pixels in one frame for it to count as a fire frame
MIN_FIRE_FRAMES = 3
FIRE_FULL_FRACTION = 0.03  # share of the frame that means full strength (1.0)
MAX_CAMERA_MOTION = 30.0  # median |frame - previous frame| (0..255): beyond this it is a whip pan
CUT_LEVEL = 12.0  # mean |frame - previous frame| a cut must exceed ...
CUT_RATIO = 2.5  # ... and this many times the jumps around it
MAX_WARM_FRACTION = 0.25  # a frame that is a quarter orange is a wall or a sunset, not a flame
MAX_OVEREXPOSED = 0.25  # share of near-white pixels: a lamp or a window, not a flame
MAX_GREEN_RATIO = 0.55  # mean g/r of the flicker: flame is red-orange, fried food yellower
MIN_FLAME_PIXELS = 120  # flickering pixels in the best frame (0.6% of it): not a speck

DECODE_TIMEOUT_S = 60.0

# --- lid
HOLD_FRAMES = 3
LID_STEP = 35.0  # luminance levels (0..255) the mouth must jump by
LID_REST = 12.0  # ... while the frame as a whole moves by less than this
LID_COVERAGE = 0.7  # share of the mouth's pixels that must change the same way
# Confidence (R1c): the weakest of three scores, each 0..1. A step of LID_STEP levels (the least the
# detector accepts) scores 0.5 and twice that scores 1; a change held for HOLD_FRAMES frames scores
# 0.5 and twice that 1; the share of the mouth that changed the same way (>= LID_COVERAGE) is the
# third. Nobody has measured these against real lid openings yet (STATUS-R1b.md found none that
# the detector caught): re-measure when the library has scenes with a lid coming off.
LID_FULL_STEP = 2 * LID_STEP
LID_FULL_HOLD = 2 * HOLD_FRAMES
SOURCE_FIRE = "color+flicker"
SOURCE_LID = "pot_mouth_luma"


class ToolRunner(Protocol):
    def __call__(
        self, args: list[str], *, timeout: float, paths: tuple[Path, ...], cwd: Path | None
    ) -> bytes: ...


@dataclass(frozen=True)
class FireTrack:
    center: Point
    strength: float  # 0..1, mean over the flickering frames
    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class LidChange:
    ms: int
    direction: str  # "bright_to_dark" | "dark_to_bright"
    confidence: float | None = None  # 0..1, see LID_FULL_STEP; None = not measured


@dataclass(frozen=True)
class MotionAnalysis:
    fire: FireTrack | None
    lid: LidChange | None


def _luma(frames: Frames) -> NDArray[np.float32]:
    rgb = frames.astype(np.float32)
    return np.asarray(rgb @ np.array([0.299, 0.587, 0.114], np.float32))


def _dilate(mask: Mask, radius: int) -> Mask:
    """Boolean max filter over a (2r+1) square on the last two axes (separable)."""
    out = mask.copy()
    padded = np.pad(mask, ((0, 0), (radius, radius), (0, 0)))
    for shift in range(2 * radius + 1):
        out |= padded[:, shift : shift + mask.shape[1], :]
    padded = np.pad(out, ((0, 0), (0, 0), (radius, radius)))
    result = out.copy()
    for shift in range(2 * radius + 1):
        result |= padded[:, :, shift : shift + mask.shape[2]]
    return result


def warm_mask(frames: Frames) -> Mask:
    """Bright, saturated orange pixels (flame colour: hue 15-45 degrees, saturation >= 0.65)."""
    rgb = frames.astype(np.int16)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    span = r - b
    return (
        (r >= 235)
        & (r >= g)
        & (g >= b)
        & (span * 100 >= r * 65)
        & ((g - b) * 4 >= span)  # hue >= 15 deg: not red
        & ((g - b) * 4 <= span * 3)  # hue <= 45 deg: not yellow-white
    )


def camera_motion(luma: NDArray[np.float32]) -> float:
    """Median over time of the mean absolute change between consecutive frames."""
    if len(luma) < 2:
        return 0.0
    return float(np.median(np.abs(np.diff(luma, axis=0)).mean(axis=(1, 2))))


def shots(luma: NDArray[np.float32]) -> list[tuple[int, int]]:
    """[start, end) frame ranges between hard cuts, the cut frames themselves excluded.

    A cut is a whole-frame jump that stands out from its neighbours (at least CUT_RATIO times
    their median): flames and busy kitchens jump a lot all the time, so a fixed level would miss
    cuts there."""
    if len(luma) < 2:
        return [(0, len(luma))]
    jumps = np.abs(np.diff(luma, axis=0)).mean(axis=(1, 2))
    cuts = []
    for i, jump in enumerate(jumps):
        around = np.concatenate([jumps[max(0, i - 3) : i], jumps[i + 1 : i + 4]])
        base = float(np.median(around)) if len(around) else 0.0
        if jump > CUT_LEVEL and jump > CUT_RATIO * base:
            cuts.append(i + 1)
    edges = [0, *cuts, len(luma)]
    return [(x, y) for x, y in zip(edges[:-1], edges[1:], strict=True) if y > x]


def _erode(mask: Mask, radius: int) -> Mask:
    return ~_dilate(~mask, radius)


def detect_fire(frames: Frames, fps: float) -> FireTrack | None:
    """The strongest flickering-orange shot of the window, or None."""
    if fps <= 0:
        return None
    luma = _luma(frames)
    best: tuple[int, FireTrack] | None = None
    for start, end in shots(luma):
        found = _fire_in_shot(frames[start:end], luma[start:end], fps, start)
        if found is not None and (best is None or found[0] > best[0]):
            best = found
    return None if best is None else best[1]


def _fire_in_shot(
    frames: Frames, luma: NDArray[np.float32], fps: float, offset: int
) -> tuple[int, FireTrack] | None:
    if len(frames) < 2 * MIN_FIRE_FRAMES or camera_motion(luma) > MAX_CAMERA_MOTION:
        return None
    # the inside of an orange patch whose brightness jumps: a flame flickers there, while a
    # shaken orange object only changes along its edge (which the erosion removes)
    interior = _erode(warm_mask(frames), 1)
    jump = np.zeros_like(luma)
    jump[1:] = np.abs(luma[1:] - luma[:-1])
    jump[0] = jump[1]
    flicker = interior & (jump >= FLICKER_STEP)
    counts = flicker.sum(axis=(1, 2))
    valid = [
        int(k)
        for k in np.flatnonzero(counts >= MIN_FIRE_PIXELS)
        if float(interior[k].mean()) <= MAX_WARM_FRACTION
        and float((luma[k] > 200).mean()) <= MAX_OVEREXPOSED
    ]
    if len(valid) < MIN_FIRE_FRAMES or int(counts[valid].max()) < MIN_FLAME_PIXELS:
        return None
    hot = frames[flicker][:, :].astype(np.float32)  # the flickering pixels of every frame
    if float((hot[:, 1] / hot[:, 0]).mean()) > MAX_GREEN_RATIO:
        return None
    weights = counts[valid].astype(np.float32)
    points = np.array([_centroid(flicker[k]) for k in valid], np.float32)
    centre = (
        float((points[:, 0] * weights).sum() / weights.sum()),
        float((points[:, 1] * weights).sum() / weights.sum()),
    )
    strength = np.minimum(1.0, weights / (FIRE_FULL_FRACTION * WIDTH * HEIGHT))
    track = FireTrack(
        center=(round(centre[0], 4), round(centre[1], 4)),
        strength=round(float(strength.mean()), 3),
        start_ms=round((offset + valid[0]) / fps * 1000),
        end_ms=round((offset + valid[-1] + 1) / fps * 1000),
    )
    return int(weights.sum()), track


def _centroid(mask: Mask) -> tuple[float, float]:
    ys, xs = np.nonzero(mask)
    return (float(xs.mean()) / (WIDTH - 1), float(ys.mean()) / (HEIGHT - 1))


def _lid_confidence(strip: NDArray[np.float32], at: int, step: float, coverage: float) -> float:
    """How sure a found lid change is (0..1): the weakest of its size, how long it was held and
    how much of the mouth changed. Held = consecutive frames from `at` that stay at least half the
    step away from the level before."""
    level = float(strip[at - HOLD_FRAMES : at].mean())
    sign = 1.0 if step > 0 else -1.0
    held = 0
    for value in strip[at:]:
        if (float(value) - level) * sign < abs(step) / 2:
            break
        held += 1
    size = min(1.0, abs(step) / LID_FULL_STEP)
    hold = min(1.0, held / LID_FULL_HOLD)
    return round(min(size, hold, min(1.0, coverage)), 3)


def detect_lid_change(frames: Frames, fps: float, mouth: Box) -> LidChange | None:
    if len(frames) < 2 * HOLD_FRAMES + 1 or fps <= 0:
        return None
    x0, y0 = max(0, int(mouth[0] * WIDTH)), max(0, int(mouth[1] * HEIGHT))
    x1 = min(WIDTH, int(np.ceil(mouth[2] * WIDTH)))
    y1 = min(HEIGHT, int(np.ceil(mouth[3] * HEIGHT)))
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    luma = _luma(frames)
    if len(shots(luma)) > 1:  # the pot box was found in one shot; after a cut it may be elsewhere
        return None
    region = luma[:, y0:y1, x0:x1]
    strip = region.mean(axis=(1, 2))
    whole = luma.mean(axis=(1, 2))
    for i in range(HOLD_FRAMES, len(strip) - HOLD_FRAMES + 1):
        before, after = strip[i - HOLD_FRAMES : i], strip[i : i + HOLD_FRAMES]
        step = float(after.mean() - before.mean())
        if abs(step) < LID_STEP:
            continue
        # steady before and after: a jump, not a drift or flicker
        if float(np.ptp(before)) > abs(step) / 2 or float(np.ptp(after)) > abs(step) / 2:
            continue
        frame_step = float(whole[i : i + HOLD_FRAMES].mean() - whole[i - HOLD_FRAMES : i].mean())
        if abs(frame_step) > LID_REST:
            continue
        # the whole mouth changes, not just a corner of it (a hand, a ladle, steam wisps)
        pixel_step = region[i : i + HOLD_FRAMES].mean(axis=0) - region[i - HOLD_FRAMES : i].mean(
            axis=0
        )
        coverage = float((pixel_step * np.sign(step) >= LID_STEP / 2).mean())
        if coverage < LID_COVERAGE:
            continue
        return LidChange(
            ms=round(i / fps * 1000),
            direction="bright_to_dark" if step < 0 else "dark_to_bright",
            confidence=_lid_confidence(strip, i, step, coverage),
        )
    return None


def analyse(frames: Frames, fps: float, mouth: Box | None) -> MotionAnalysis:
    return MotionAnalysis(
        fire=detect_fire(frames, fps),
        lid=None if mouth is None else detect_lid_change(frames, fps, mouth),
    )


def mouth_strip(pot: Box) -> Box:
    """The band along the top of a pot (or wok) box, where its lid or its opening is seen:
    the top 35% of the box, inset 10% on each side."""
    width, height = pot[2] - pot[0], pot[3] - pot[1]
    return (
        round(pot[0] + 0.1 * width, 4),
        pot[1],
        round(pot[2] - 0.1 * width, 4),
        round(pot[1] + 0.35 * height, 4),
    )


def decode_window(
    runner: ToolRunner,
    ffmpeg: str,
    video: Path,
    start_s: float,
    duration_s: float,
    fps: float,
    *,
    timeout: float = DECODE_TIMEOUT_S,
) -> Frames:
    """Frames of `video` from start_s for duration_s at `fps`, scaled to 108x192 RGB."""
    args = [
        ffmpeg, "-v", "error", "-ss", f"{max(0.0, start_s):.4f}", "-i", str(video),
        "-t", f"{duration_s:.4f}",
        "-vf", f"fps={fps:g},scale={WIDTH}:{HEIGHT}:flags=area,format=rgb24",
        "-f", "rawvideo", "-",
    ]  # fmt: skip
    raw = runner(args, timeout=timeout, paths=(video,), cwd=None)
    size = WIDTH * HEIGHT * 3
    count = len(raw) // size
    return np.frombuffer(raw[: count * size], np.uint8).reshape(count, HEIGHT, WIDTH, 3)


def window_camera_motion(
    runner: ToolRunner, ffmpeg: str, video: Path, start_s: float, duration_s: float, fps: float
) -> float:
    """`camera_motion` of a window of `video` (decoded like `decode_window`): how much the
    picture moves between frames, e.g. to tell a still shot from a pan before steam is drawn
    at a fixed place over a pot (rendering, J2-fix round 3)."""
    frames = decode_window(runner, ffmpeg, video, start_s, duration_s, fps)
    return camera_motion(_luma(frames)) if len(frames) > 1 else 0.0
