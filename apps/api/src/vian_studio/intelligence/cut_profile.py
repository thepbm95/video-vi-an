"""Cut profile of a scene: where its motion is, so a cut can land where an action has ended (T2).

What it writes: `scenes.cut_profile` (JSON, see `compute_cut_profile`), measured on the same
108x192 analysis proxy as `scene_motion`, sampled at FPS frames per second. The planner can then
ask "where may this shot END" and "where may it START" without watching the video (a manual
check of 62 joins found 17 cuts made in the middle of an action: pouring, stirring, a pan).

EXPERIMENTAL (blind eval, 2026-12-17): `good_out_ms` and `good_in_ms` are kept in the database but
were right only about 30 % of the time when judged blind by eye (29,8 % on the new scenes,
32,7 % on the first 40). Do NOT use them for snapping a cut and do NOT put them in a prompt: no
code does, and a test (test_nothing_reads_the_experimental_cut_points) keeps it that way. The
labels (`segments` 85 % right, `peaks_ms` 61-70 %) are better but also unproven for cutting. The
JSON says so itself: `experimental` lists the keys, `experimental_note` says why.

What it holds (all times are ms from the START of the scene):
- `camera[]`: per frame, the shift of the whole picture since the previous frame (px of the
  108x192 frame; phase correlation, FFT), the camera's motion; `residual[]`: the median change
  left over the whole frame once that shift is taken out (a zoom or a dolly);
- `motion[]`: the subject's change since the previous frame AFTER the previous frame is moved by
  the camera's shift, the 85th percentile over the measured area (the wide middle of the frame
  plus every dish box); `slow[]`: the same against the frame 0.5 s before (shifts added up), which
  sees slow motion and gentle stirring that two neighbouring frames hardly differ on;
- `segments`: [start_ms, end_ms, kind] with kind `still` / `action` / `camera` (a pan);
- `peaks_ms`: the peak of each action;
- `good_out_ms`: where a shot MAY END: just after an action has settled INTO A PAUSE (its end, and
  at least GOOD_OUT_AFTER_PEAK_MS after its last peak; never at the border with a pan, and a still
  stretch between two actions is a pause only from MIN_PAUSE_BETWEEN_ACTIONS_MS), or inside a pause;
- `good_in_ms`: where a shot MAY START: at the start of a still stretch, or at most
  GOOD_IN_LEAD_MS before an action starts (never inside an action);
- `luma_in` / `luma_out` (mean luma of the first / last EDGE_FRAMES frames, 0..255) and
  `hue_in` / `hue_out` (degrees, left out when the colour is nearly grey);
- `shot_size`: `can` (close) / `trung` (medium) / `toan` (wide), from the biggest dish box of
  `scenes.regions`; left out when the scene has no regions (nothing is guessed);
- `inner_cuts_ms`: hard cuts found inside the scene (there should be none).

`compute_cut_profile` is a pure function over an array of frames (n, 192, 108, 3, uint8), so it is
testable without ffmpeg. The thresholds are named constants. Round 1 (v1: median |change|, mean over
one dish box) was right on 37 of 113 marks judged by eye; round 2 (v2, this one) is calibrated on
those 40 scenes and still needs an eye on scenes it has not seen.

Like `regions`, the stage runs after `source_index` in the same job (indexing.py), needs no ML
extra and no flag, and never fails the job; `quet-lai-kho --only cut-profile` measures the
scenes of the library that have no profile (or one of another `CUT_PROFILE_VERSION`, or one made
before their regions existed).
"""

import colorsys
import functools
import logging
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.intelligence.eligibility import eligible_scene_clause
from vian_studio.intelligence.regions_backfill import _format_seconds
from vian_studio.intelligence.scene_motion import Frames, _luma, decode_window, shots
from vian_studio.models import Scene, SourceVideo

logger = logging.getLogger(__name__)

Box = tuple[float, float, float, float]
Series = NDArray[np.float32]

CUT_PROFILE_VERSION = "cut-profile-v2"
# The cut points were right ~30 % of the time on a blind check (2026-12-17): kept, not used.
EXPERIMENTAL_KEYS = ("good_out_ms", "good_in_ms")
EXPERIMENTAL_NOTE = (
    "experimental - blind eval 30 % (2026-12-17), do not use for snapping or prompts"
)
FPS = 10  # frames per second sampled from the proxy
MAX_PROFILE_S = 15.0  # a longer scene is profiled over its first seconds only
MIN_FRAMES = 4  # fewer frames than this: no profile

# --- camera: the shift of the whole frame between two frames (phase correlation)
PHASE_EPS = 1e-9
PHASE_MIN_PEAK = 0.3  # a correlation peak under this (0..1) is not trusted: no shift (a pan
# reads 0.3-0.9; a ladle or hand crossing a still camera 0.05-0.35 and jumps about)
MAX_SHIFT_FRACTION = 0.5  # a shift beyond half the frame is a wrap-around artefact: no shift
CAMERA_SHIFT_LEVEL = (
    2.0  # smoothed shift (px of the 108x192 frame per frame) from which it is a pan
)
CAMERA_RESIDUAL_LEVEL = 6.0  # smoothed median |change| left after the shift: zoom, dolly

# --- subject: what still changes after the camera's shift is taken out
SMOOTH_FRAMES = 3  # moving average over the series before it is judged
WIDE_REGION: Box = (0.10, 0.12, 0.90, 0.88)  # always measured, together with every dish box
SUBJECT_PERCENTILE = 85.0  # the subject's motion = this percentile of the change over the region
ACTION_LEVEL = (
    16.0  # smoothed subject motion (0..255, p85 of the change) from which the area is "in action"
)
SLOW_LAG_FRAMES = 5  # slow signal: change over 0.5 s ...
SLOW_ACTION_LEVEL = 25.0  # ... at or over this ...
SLOW_STABLE_FRAMES = 5  # ... for this many frames in a row is a slow action (slow motion, a
# gentle stir): not still, although the change between two neighbouring frames is small
MIN_SEGMENT_FRAMES = 4  # a stretch shorter than this is merged into its neighbour (0.4 s)
PEAK_FRACTION = 0.6  # a peak must reach this share of the highest motion of its action ...
PEAK_MIN_GAP_FRAMES = 5  # ... and be this many frames from a higher one (0.5 s)
PEAK_EDGE_FRAMES = 2  # no peak in the first frames (frame 0 has no change of its own) unless the
# action starts at frame 0 and the peak is higher than the next frame

# --- where to cut
GOOD_OUT_AFTER_PEAK_MS = 150  # a shot ends at least this long after the last peak of an action
GOOD_IN_LEAD_MS = 200  # a shot starts at most this long before an action starts
STILL_OUT_MARGIN_MS = 250  # first out point of a still stretch: this far into it
STILL_OUT_END_MARGIN_MS = 100  # ... and none closer than this to the end of it
STILL_OUT_STEP_MS = 500  # out points inside a long still stretch are this far apart
MIN_STILL_OUT_MS = 400  # a still stretch shorter than this offers no out point
MIN_PAUSE_BETWEEN_ACTIONS_MS = (
    800  # a still stretch between two actions is a pause only if this long
)

# --- the edges of the scene
EDGE_FRAMES = 3  # the first / last 0.3 s
MIN_HUE_SATURATION = 0.08  # a grey picture has no hue worth comparing

# --- what is looked at
DISH_LABELS = ("bowl", "plate", "pot", "wok")
REGION_PAD = 0.15  # the dish box grows by this share of its size on every side
SHOT_CLOSE_MIN_AREA = 0.30  # share of the frame the biggest dish box covers: `can`
SHOT_MEDIUM_MIN_AREA = 0.10  # ... `trung`; under it `toan`

KIND_STILL, KIND_ACTION, KIND_CAMERA = "still", "action", "camera"
SIZE_CLOSE, SIZE_MEDIUM, SIZE_WIDE = "can", "trung", "toan"


MAX_PACE_STRETCHES = 3  # a busy scene tells its longest action stretches only (prompt size)


def prompt_pace(profile: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """What the planner's prompt may know of a scene's pace (`ShortlistScene.nhip`, T3b): the
    stretches in action as "from-to" ms from the start of the scene (`dong`: the
    MAX_PACE_STRETCHES longest, put back in time order) and the shot size (`co`: can / trung /
    toan) when it is known. A scene with no action stretch has no pace at all, even with a known
    size. Nothing else: no peaks and no cut points (the blind check of T2: peaks 61-70 %, cut
    points 30 % right), so the AI picks its cut by looking at the strip of 4 frames. None when
    there is no profile or no action stretch."""
    if not profile:
        return None
    actions = [
        (int(first), int(end))
        for first, end, kind in profile.get("segments") or []
        if kind == KIND_ACTION
    ]
    if not actions:
        return None
    longest = sorted(actions, key=lambda span: (span[0] - span[1], span[0]))[:MAX_PACE_STRETCHES]
    pace: dict[str, Any] = {"dong": [f"{first}-{end}" for first, end in sorted(longest)]}
    size = profile.get("shot_size")
    if size in (SIZE_CLOSE, SIZE_MEDIUM, SIZE_WIDE):
        pace["co"] = size
    return pace


def _ms(frame: int) -> int:
    return round(frame * 1000 / FPS)


def _smooth(series: Series) -> Series:
    """Moving average over SMOOTH_FRAMES frames (the ends repeat their edge value)."""
    if len(series) < SMOOTH_FRAMES:
        return series
    pad = SMOOTH_FRAMES // 2
    padded = np.pad(series, (pad, SMOOTH_FRAMES - 1 - pad), mode="edge")
    kernel = np.full(SMOOTH_FRAMES, 1.0 / SMOOTH_FRAMES, np.float32)
    return np.asarray(np.convolve(padded, kernel, mode="valid"), np.float32)


# ---------------------------------------------------------------------- what is looked at


def _boxes_of(regions: Mapping[str, Any] | None, labels: Sequence[str]) -> list[Box]:
    boxes: list[Box] = []
    for item in (regions or {}).get("boxes") or []:
        try:
            if item["label"] not in labels:
                continue
            x0, y0, x1, y1 = (float(v) for v in item["box"])
        except (KeyError, TypeError, ValueError):
            continue
        if x1 > x0 and y1 > y0:
            boxes.append((x0, y0, x1, y1))
    return boxes


def _area(box: Box) -> float:
    return (box[2] - box[0]) * (box[3] - box[1])


def dish_box(regions: Mapping[str, Any] | None) -> Box | None:
    """The biggest dish, pot or wok box of a scene's regions (fractions of the frame), or None."""
    boxes = _boxes_of(regions, DISH_LABELS)
    return max(boxes, key=_area) if boxes else None


def shot_size(box: Box | None) -> str | None:
    """`can` / `trung` / `toan` from the share of the frame the biggest dish covers; None when
    there is no dish box (nothing is guessed)."""
    if box is None:
        return None
    area = _area(box)
    if area >= SHOT_CLOSE_MIN_AREA:
        return SIZE_CLOSE
    return SIZE_MEDIUM if area >= SHOT_MEDIUM_MIN_AREA else SIZE_WIDE


def measuring_mask(regions: Mapping[str, Any] | None, height: int, width: int) -> NDArray[np.bool_]:
    """Pixels where the subject's motion is measured: the union of every dish, pot or wok box of
    the scene (grown by REGION_PAD) and the wide middle of the frame (WIDE_REGION)."""
    mask = np.zeros((height, width), np.bool_)
    for box in [WIDE_REGION, *_boxes_of(regions, DISH_LABELS)]:
        pad_x, pad_y = (box[2] - box[0]) * REGION_PAD, (box[3] - box[1]) * REGION_PAD
        if box is WIDE_REGION:
            pad_x = pad_y = 0.0
        x0, x1 = max(0.0, box[0] - pad_x), min(1.0, box[2] + pad_x)
        y0, y1 = max(0.0, box[1] - pad_y), min(1.0, box[3] + pad_y)
        cols = slice(min(int(x0 * width), width - 1), max(int(np.ceil(x1 * width)), 1))
        rows = slice(min(int(y0 * height), height - 1), max(int(np.ceil(y1 * height)), 1))
        mask[rows, cols] = True
    return mask


# ---------------------------------------------------------------------- motion


@functools.cache
def _hann(height: int, width: int) -> NDArray[np.float32]:
    return np.asarray(np.outer(np.hanning(height), np.hanning(width)), np.float32)


def estimate_shifts(luma: Series) -> tuple[Series, Series]:
    """(shifts, peaks) between every frame and the one before it, by phase correlation (FFT).

    shifts[i] = (dy, dx) in pixels (sub-pixel) that the picture moved from frame i-1 to frame i;
    peaks[i] (0..1) is how sharp the correlation is. Frame 0 has neither (0). A shift is trusted
    only when the peak reaches PHASE_MIN_PEAK and it is under MAX_SHIFT_FRACTION of the frame; a
    flat or untextured picture then reads as "no shift"."""
    count, height, width = luma.shape
    shifts = np.zeros((count, 2), np.float32)
    peaks = np.zeros(count, np.float32)
    if count < 2:
        return shifts, peaks
    centred = (luma - luma.mean(axis=(1, 2), keepdims=True)) * _hann(height, width)
    spectrum = np.fft.rfft2(centred, axes=(1, 2))
    cross = spectrum[1:] * np.conj(spectrum[:-1])
    cross /= np.abs(cross) + PHASE_EPS
    corr = np.fft.irfft2(cross, s=(height, width), axes=(1, 2))
    for i in range(1, count):
        plane = corr[i - 1]
        flat = int(np.argmax(plane))
        peak = float(plane.flat[flat])
        iy, ix = divmod(flat, width)
        # parabola through the peak and its neighbours: sub-pixel position
        sub_y = _parabola(plane[(iy - 1) % height, ix], peak, plane[(iy + 1) % height, ix])
        sub_x = _parabola(plane[iy, (ix - 1) % width], peak, plane[iy, (ix + 1) % width])
        dy = (iy - height if iy > height // 2 else iy) + sub_y
        dx = (ix - width if ix > width // 2 else ix) + sub_x
        if (
            peak >= PHASE_MIN_PEAK
            and abs(dy) <= MAX_SHIFT_FRACTION * height
            and (abs(dx) <= MAX_SHIFT_FRACTION * width)
        ):
            shifts[i] = (dy, dx)
            peaks[i] = peak
    return shifts, peaks


def _parabola(before: float, centre: float, after: float) -> float:
    denominator = before - 2 * centre + after
    return (
        0.0
        if abs(denominator) < 1e-12
        else float(np.clip(0.5 * (before - after) / denominator, -0.5, 0.5))
    )


def region_statistic(values: NDArray[np.float32]) -> float:
    """One number for the change over the measured pixels (SUBJECT_PERCENTILE of it)."""
    return float(np.percentile(values, SUBJECT_PERCENTILE)) if values.size else 0.0


def _aligned_change(
    newer: NDArray[np.float32], older: NDArray[np.float32], shift: tuple[float, float]
) -> tuple[NDArray[np.float32], tuple[slice, slice]]:
    """|newer - older moved by `shift` (rounded to whole pixels)| and the rows and columns where
    the two overlap (the band the move wrapped round is left out)."""
    dy, dx = round(shift[0]), round(shift[1])
    moved = np.roll(older, (dy, dx), axis=(0, 1))
    height, width = newer.shape
    window = (slice(max(dy, 0), height + min(dy, 0)), slice(max(dx, 0), width + min(dx, 0)))
    return np.abs(newer - moved), window


@dataclass(frozen=True)
class Motion:
    """Per-frame series, each as long as the scene has frames (frame 0 repeats frame 1)."""

    subject: Series  # change over the measured region after the camera's shift
    slow: Series  # the same, against the frame SLOW_LAG_FRAMES before
    camera: Series  # size of the shift of the whole frame (px per frame)
    residual: Series  # median change over the whole frame after the shift
    cuts: list[int]  # first frame after each hard cut


def motion_series(luma: Series, mask: NDArray[np.bool_]) -> Motion:
    """The motion of a scene. The camera is the shift of the whole frame between two frames
    (phase correlation); the subject is what is still changing over the measured `mask` once the
    older frame has been moved by that shift: `subject` against the previous frame, `slow` against
    the one SLOW_LAG_FRAMES before (the shifts added up). A hard cut (scene_motion.shots) is not
    motion: its frame counts as 0 everywhere."""
    count = len(luma)
    shifts, _peaks = estimate_shifts(luma)
    cuts = [start for start, _end in shots(luma)[1:]]
    for frame in cuts:
        shifts[frame] = 0.0
    total = np.cumsum(shifts, axis=0)  # where the picture is, relative to frame 0
    subject = np.zeros(count, np.float32)
    slow = np.zeros(count, np.float32)
    residual = np.zeros(count, np.float32)
    for i in range(1, count):
        if i in cuts:
            continue
        change, window = _aligned_change(luma[i], luma[i - 1], (shifts[i, 0], shifts[i, 1]))
        crop = change[window]
        residual[i] = float(np.median(crop)) if crop.size else 0.0
        subject[i] = region_statistic(crop[mask[window]])
        lag = i - SLOW_LAG_FRAMES
        if lag >= 0 and not any(lag < c <= i for c in cuts):
            moved = total[i] - total[lag]
            long_change, long_window = _aligned_change(
                luma[i], luma[lag], (float(moved[0]), float(moved[1]))
            )
            slow[i] = region_statistic(long_change[long_window][mask[long_window]])
    camera = np.hypot(shifts[:, 0], shifts[:, 1]).astype(np.float32)
    first = min(SLOW_LAG_FRAMES, count - 1)
    slow[:first] = slow[first] if count > SLOW_LAG_FRAMES else 0.0
    for series in (subject, residual, camera):  # frame 0 has no change of its own
        series[0] = series[1]
    return Motion(subject, slow, camera, residual, cuts)


def classify_frames(motion: Motion) -> list[str]:
    """The kind of every frame from the smoothed series: a pan first (the picture shifts, or
    changes everywhere after the shift: a zoom), then an action (the measured region changes
    between neighbouring frames, or steadily over 0.5 s: a slow one), else still."""
    camera, residual = _smooth(motion.camera), _smooth(motion.residual)
    subject = _smooth(motion.subject)
    slow_on = _rolling_min(motion.slow, SLOW_STABLE_FRAMES) >= SLOW_ACTION_LEVEL
    return [
        KIND_CAMERA
        if cam >= CAMERA_SHIFT_LEVEL or res >= CAMERA_RESIDUAL_LEVEL
        else KIND_ACTION
        if sub >= ACTION_LEVEL or bool(slow)
        else KIND_STILL
        for sub, cam, res, slow in zip(subject, camera, residual, slow_on, strict=True)
    ]


def _rolling_min(series: Series, window: int) -> Series:
    """Minimum over the `window` frames centred on each frame (the ends repeat their edge)."""
    if len(series) < 1 or window < 2:
        return series
    before = window // 2
    padded = np.pad(series, (before, window - 1 - before), mode="edge")
    return np.asarray(
        np.min(np.lib.stride_tricks.sliding_window_view(padded, window), axis=1), np.float32
    )


def _runs(labels: Sequence[str]) -> list[list[Any]]:
    """[[kind, first_frame, end_frame_exclusive], ...] of the equal consecutive labels."""
    runs: list[list[Any]] = []
    for index, kind in enumerate(labels):
        if runs and runs[-1][0] == kind:
            runs[-1][2] = index + 1
        else:
            runs.append([kind, index, index + 1])
    return runs


def segment_frames(labels: Sequence[str]) -> list[tuple[int, int, str]]:
    """(first_frame, end_frame_exclusive, kind) runs, none shorter than MIN_SEGMENT_FRAMES unless
    the whole scene is: the shortest too-short run is merged into its longer neighbour (the
    previous one on a tie) until none is left."""
    runs = _runs(labels)
    while len(runs) > 1:
        short = [i for i, run in enumerate(runs) if run[2] - run[1] < MIN_SEGMENT_FRAMES]
        if not short:
            break
        i = min(short, key=lambda k: runs[k][2] - runs[k][1])
        before = runs[i - 1] if i > 0 else None
        after = runs[i + 1] if i + 1 < len(runs) else None
        if before is None or (after is not None and after[2] - after[1] > before[2] - before[1]):
            target = after
        else:
            target = before
        assert target is not None
        target[1], target[2] = min(target[1], runs[i][1]), max(target[2], runs[i][2])
        del runs[i]
        merged: list[list[Any]] = []  # equal neighbours that the merge brought together
        for run in runs:
            if merged and merged[-1][0] == run[0]:
                merged[-1][2] = run[2]
            else:
                merged.append(run)
        runs = merged
    return [(first, end, kind) for kind, first, end in runs]


def find_peaks(subject: Series, segments: Sequence[tuple[int, int, str]]) -> list[int]:
    """Frames of the peaks of every action: the local maxima that reach PEAK_FRACTION of the
    highest motion of their action, no two closer than PEAK_MIN_GAP_FRAMES (the higher wins); an
    action with none still gets its highest frame. The first PEAK_EDGE_FRAMES frames of the scene
    have no peak (frame 0 only repeats frame 1) unless the action starts at frame 0 and the peak
    is higher than the frame after it, and then it is reported on frame 1 (frame 0 only repeats
    the change of frame 1)."""
    smooth = _smooth(subject)
    peaks: list[int] = []
    for first, end, kind in segments:
        if kind != KIND_ACTION:
            continue
        part = smooth[first:end]
        top = float(part.max())
        found: list[int] = []
        for k in sorted(range(len(part)), key=lambda k: -float(part[k])):
            if float(part[k]) < PEAK_FRACTION * top:
                break
            left = float(part[k - 1]) if k > 0 else -np.inf
            right = float(part[k + 1]) if k + 1 < len(part) else -np.inf
            if float(part[k]) > left and float(part[k]) >= right:
                if first + k < PEAK_EDGE_FRAMES and not _real_start_peak(part, first, k):
                    continue
                if all(abs(k - other) >= PEAK_MIN_GAP_FRAMES for other in found):
                    found.append(k)
        if not found:
            allowed = [
                k
                for k in range(len(part))
                if first + k >= PEAK_EDGE_FRAMES or _real_start_peak(part, first, k)
            ]
            found = [max(allowed, key=lambda k: float(part[k]))] if allowed else []
        # frame 0 only repeats frame 1's change: a peak there is reported on frame 1
        peaks.extend(max(first + k, 1) for k in found)
    return sorted(peaks)


def _real_start_peak(part: Series, first: int, k: int) -> bool:
    """A peak in the first frames counts only for an action that starts at frame 0 and is higher
    than the frame after it."""
    return first == 0 and k + 1 < len(part) and float(part[k]) > float(part[k + 1])


def _is_pause(segments: Sequence[tuple[int, int, str]], index: int) -> bool:
    """Whether still stretch `index` is a real pause: one between two actions must last
    MIN_PAUSE_BETWEEN_ACTIONS_MS (a hand stopping for a moment inside the pan is not a pause)."""
    first, end, kind = segments[index]
    if kind != KIND_STILL:
        return False
    before = segments[index - 1][2] if index > 0 else None
    after = segments[index + 1][2] if index + 1 < len(segments) else None
    if before == KIND_ACTION and after == KIND_ACTION:
        return _ms(end) - _ms(first) >= MIN_PAUSE_BETWEEN_ACTIONS_MS
    return True


def good_out_points(
    segments: Sequence[tuple[int, int, str]], peaks: Sequence[int], frame_count: int
) -> list[int]:
    """EXPERIMENTAL (blind eval 30 %, 2026-12-17: do not use for snapping or prompts).

    ms (from the scene start) where a shot may end:
    - after an action, but only when the stretch that follows it is a real pause (still, and if it
      lies between two actions, at least MIN_PAUSE_BETWEEN_ACTIONS_MS long): its end or
      GOOD_OUT_AFTER_PEAK_MS after its last peak, the later. Not at the border with a pan (the
      action is not over, the camera moves on), and not for an action that runs to the end;
    - inside a real pause of at least MIN_STILL_OUT_MS: points from STILL_OUT_MARGIN_MS into it to
      STILL_OUT_END_MARGIN_MS before its end, STILL_OUT_STEP_MS apart.
    A pan offers none."""
    total_ms = _ms(frame_count)
    points: set[int] = set()
    for index, (first, end, kind) in enumerate(segments):
        start_ms, end_ms = _ms(first), _ms(end)
        if kind == KIND_ACTION and index + 1 < len(segments) and _is_pause(segments, index + 1):
            last_peak = max((p for p in peaks if first <= p < end), default=first)
            settled = max(end_ms, _ms(last_peak) + GOOD_OUT_AFTER_PEAK_MS)
            if settled <= total_ms:
                points.add(settled)
        elif (
            kind == KIND_STILL
            and end_ms - start_ms >= MIN_STILL_OUT_MS
            and _is_pause(segments, index)
        ):
            points.update(
                range(
                    start_ms + STILL_OUT_MARGIN_MS,
                    end_ms - STILL_OUT_END_MARGIN_MS + 1,
                    STILL_OUT_STEP_MS,
                )
            )
    return sorted(points)


def good_in_points(segments: Sequence[tuple[int, int, str]]) -> list[int]:
    """EXPERIMENTAL (blind eval 30 %, 2026-12-17: do not use for snapping or prompts).

    ms (from the scene start) where a shot may start: the start of every still stretch, and for
    every action the point GOOD_IN_LEAD_MS before it starts when that is inside a still stretch
    (else the start of the action itself, or 0 for an action that is already running)."""
    points: set[int] = set()
    for index, (first, _end, kind) in enumerate(segments):
        start_ms = _ms(first)
        if kind == KIND_STILL:
            points.add(start_ms)
        elif kind == KIND_ACTION:
            before = segments[index - 1] if index > 0 else None
            if before is not None and before[2] == KIND_STILL:
                points.add(max(_ms(before[0]), start_ms - GOOD_IN_LEAD_MS))
            else:
                points.add(start_ms)
    return sorted(points)


def _edge_stats(frames: Frames, luma: Series) -> dict[str, float]:
    """Mean luma and hue of the first and the last EDGE_FRAMES frames."""
    out: dict[str, float] = {}
    for name, part in (("in", slice(0, EDGE_FRAMES)), ("out", slice(-EDGE_FRAMES, None))):
        out[f"luma_{name}"] = round(float(luma[part].mean()), 1)
        r, g, b = (float(v) / 255 for v in frames[part].reshape(-1, 3).mean(axis=0))
        hue, saturation, _value = colorsys.rgb_to_hsv(r, g, b)
        if saturation >= MIN_HUE_SATURATION:
            out[f"hue_{name}"] = round(hue * 360, 1)
    return out


def compute_cut_profile(
    frames: Frames, regions: Mapping[str, Any] | None = None
) -> dict[str, Any] | None:
    """The cut profile of a scene from its proxy frames (sampled at FPS), or None when there are
    fewer than MIN_FRAMES of them. `regions` is `scenes.regions`: its biggest dish box is where
    the subject's motion is measured and decides `shot_size`; without it the middle of the frame
    is used and there is no `shot_size`."""
    if len(frames) < MIN_FRAMES:
        return None
    luma = _luma(frames)
    dish = dish_box(regions)
    motion = motion_series(luma, measuring_mask(regions, luma.shape[1], luma.shape[2]))
    segments = segment_frames(classify_frames(motion))
    peaks = find_peaks(motion.subject, segments)
    profile: dict[str, Any] = {
        "version": CUT_PROFILE_VERSION,
        "fps": FPS,
        "analysed_ms": _ms(len(frames)),
        "with_regions": dish is not None,
        "region": "dish+wide" if dish is not None else "wide",
        "motion": [round(float(v), 1) for v in motion.subject],
        "slow": [round(float(v), 1) for v in motion.slow],
        "camera": [round(float(v), 2) for v in motion.camera],
        "residual": [round(float(v), 1) for v in motion.residual],
        **_edge_stats(frames, luma),
        "segments": [[_ms(first), _ms(end), kind] for first, end, kind in segments],
        "peaks_ms": [_ms(p) for p in peaks],
        "good_out_ms": good_out_points(segments, peaks, len(frames)),
        "good_in_ms": good_in_points(segments),
        "experimental": list(EXPERIMENTAL_KEYS),
        "experimental_note": EXPERIMENTAL_NOTE,
    }
    size = shot_size(dish)
    if size is not None:
        profile["shot_size"] = size
    if motion.cuts:
        profile["inner_cuts_ms"] = [_ms(c) for c in motion.cuts]
    return profile


# ---------------------------------------------------------------------- the stage


DecodeFn = Callable[[Path, float, float], Frames]


def make_decode_fn(settings: Settings) -> DecodeFn:
    """Decode a window of the analysis proxy (start_s, duration_s) at FPS, 108x192 RGB."""

    def run(video: Path, start_s: float, duration_s: float) -> Frames:
        from vian_studio.media.ffmpeg import resolve_tools, run_tool

        ffmpeg = resolve_tools(settings).ffmpeg
        return decode_window(run_tool, ffmpeg, video, start_s, duration_s, float(FPS))

    return run


class CutProfileTarget(NamedTuple):
    """A scene to profile: where it is in its proxy, and its regions (None when it has none)."""

    scene_id: uuid.UUID
    source_id: uuid.UUID
    start_ms: int
    end_ms: int
    regions: dict[str, Any] | None


@dataclass(frozen=True)
class CutProfileResult:
    scenes: int
    profiled: int
    skipped: int  # no proxy, or too few frames
    failed: int  # the proxy could not be decoded

    def to_payload(self) -> dict[str, int]:
        return {
            "scenes": self.scenes,
            "profiled": self.profiled,
            "skipped": self.skipped,
            "failed": self.failed,
        }


def select_targets(
    factory: sessionmaker[Session],
    *,
    version: str = CUT_PROFILE_VERSION,
    source_id: uuid.UUID | None = None,
    only_missing: bool = True,
    limit: int | None = None,
) -> list[CutProfileTarget]:
    """The eligible scenes that need a profile, by source and then by start. `only_missing` (the
    default): none yet, one of another version, or one made without regions although the scene
    has them now; off: every eligible scene (a rerun after a tuning)."""
    conditions = [eligible_scene_clause()]
    if source_id is not None:
        conditions.append(Scene.source_video_id == source_id)
    if only_missing:
        measured_without_regions = and_(
            func.coalesce(func.json_extract(Scene.cut_profile, "$.with_regions"), 0) == 0,
            Scene.regions.is_not(None),
        )
        conditions.append(
            or_(
                Scene.cut_profile.is_(None),
                func.json_extract(Scene.cut_profile, "$.version") != version,
                measured_without_regions,
            )
        )
    stmt = (
        select(Scene.id, Scene.source_video_id, Scene.start_ms, Scene.end_ms, Scene.regions)
        .join(SourceVideo, Scene.source_video_id == SourceVideo.id)
        .where(*conditions)
        .order_by(Scene.source_video_id, Scene.start_ms)
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    with factory() as session:
        return [CutProfileTarget(*row) for row in session.execute(stmt)]


class CutProfileStage:
    def __init__(
        self, settings: Settings, factory: sessionmaker[Session], decode: DecodeFn | None = None
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.decode = decode or make_decode_fn(settings)

    def run_source(self, source_id: uuid.UUID) -> CutProfileResult:
        """Profile every eligible scene of the source that needs it (see `select_targets`)."""
        return self.run_targets(select_targets(self.factory, source_id=source_id))

    def run_targets(
        self,
        targets: Sequence[CutProfileTarget],
        *,
        on_scene: Callable[[int, int], None] | None = None,
    ) -> CutProfileResult:
        """Profile the given scenes, one commit per scene (an interrupted run keeps what it
        finished). A scene that cannot be decoded keeps what it had and is counted as failed."""
        profiled = skipped = failed = 0
        for done, target in enumerate(targets, start=1):
            outcome = self._profile_scene(target)
            if outcome is None:
                skipped += 1
            elif outcome:
                profiled += 1
            else:
                failed += 1
            if on_scene is not None:
                on_scene(done, len(targets))
        return CutProfileResult(len(targets), profiled, skipped, failed)

    def _profile_scene(self, target: CutProfileTarget) -> bool | None:
        """True saved, False failed, None skipped (no proxy / too few frames)."""
        proxy = resolve_under_data_root(
            f"proxies/{target.source_id}/analysis.mp4", settings=self.settings
        )
        if not proxy.is_file():
            return None
        duration_s = min((target.end_ms - target.start_ms) / 1000, MAX_PROFILE_S)
        try:
            frames = self.decode(proxy, target.start_ms / 1000, duration_s)
            profile = compute_cut_profile(frames, target.regions)
        except Exception as exc:  # one bad scene must not stop the others
            logger.warning("cut_profile: scene %s failed: %s", target.scene_id, exc)
            return False
        if profile is None:
            return None
        from vian_studio.repositories import SceneRepository

        with self.factory() as session:
            SceneRepository(session).set_cut_profile(target.scene_id, profile)
            session.commit()
        return True


CutProfileFactory = Callable[[Settings, sessionmaker[Session]], CutProfileStage]


def build_cut_profile_stage(settings: Settings, factory: sessionmaker[Session]) -> CutProfileStage:
    return CutProfileStage(settings, factory)


def run_backfill(
    settings: Settings,
    *,
    factory: sessionmaker[Session],
    source_id: uuid.UUID | None = None,
    only_missing: bool = True,
    limit: int | None = None,
    dry_run: bool = False,
    stage_factory: CutProfileFactory = build_cut_profile_stage,
    report: Callable[[str], None] = print,
) -> int:
    """Hand-run pass over the library (`quet-lai-kho --only cut-profile`): select the scenes,
    profile them one by one. Exit code: 0 done (or nothing to do), 1 stopped by an error (run it
    again), 2 cannot start (no ffmpeg). A scene whose proxy is missing or cannot be decoded is
    only counted: it does not stop the run."""
    targets = select_targets(factory, source_id=source_id, only_missing=only_missing, limit=limit)
    scope = (
        "cảnh chưa có nhịp, nhịp phiên bản cũ, hoặc đo trước khi có vùng"
        if only_missing
        else "mọi cảnh đủ điều kiện (kể cả đã đúng phiên bản)"
    )
    report(f"[Nhịp cảnh] Phiên bản: {CUT_PROFILE_VERSION}. Chọn: {scope}.")
    if dry_run:
        report(f"[Nhịp cảnh] Chạy thử: {len(targets)} cảnh sẽ được đo. Không ghi gì.")
        return 0
    if not targets:
        report("[Nhịp cảnh] Không có cảnh nào cần đo.")
        return 0
    try:
        stage = stage_factory(settings, factory)
    except Exception as exc:  # no ffmpeg: nothing can be measured
        report(f"[Nhịp cảnh] Không chạy được: {type(exc).__name__}: {exc}")
        return 2
    report(f"[Nhịp cảnh] Bắt đầu đo {len(targets)} cảnh.")
    started = time.monotonic()

    def progress(done: int, total: int) -> None:
        elapsed = time.monotonic() - started
        left = elapsed / done * (total - done)
        report(
            f"[Nhịp cảnh {done}/{total}] đã chạy {elapsed:.0f} s, "
            f"còn khoảng {_format_seconds(left)}"
        )

    try:
        result = stage.run_targets(targets, on_scene=progress)
    except Exception as exc:
        report(
            f"[Nhịp cảnh] Dừng giữa chừng: {type(exc).__name__}: {exc}. "
            "Cảnh đã xong được giữ; chạy lại lệnh để đo tiếp."
        )
        return 1
    report(
        f"[Nhịp cảnh] Xong: đo {result.profiled} cảnh, bỏ qua {result.skipped} "
        f"(thiếu proxy hoặc quá ít khung), không đọc được {result.failed}."
    )
    return 0
