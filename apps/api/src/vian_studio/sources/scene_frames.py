"""The sharpest picture of a scene, cut from its source clip at full size (phase B, J4).

A card of the picture carousel is shown large, so it must not be the middle of the scene by
chance: that is often a frame of camera motion. Here a few frames over the middle of the scene are
cut at the clip's own size and scored; the one with the sharpest edges (variance of the Laplacian,
on a reduced copy) and the least movement around it (the mean difference to the frames before and
after) is kept, one file per scene under the cache folder, and later asks read that file.

`pick_sharpest` is pure (frames in, index out) so it is tested without a video.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from vian_studio.media.ffmpeg import SAFE_INPUT_ARGS, FfmpegTools, run_tool

__all__ = ["best_frame", "cached_best", "motion_between", "pick_sharpest", "sharpness"]

MAX_FRAMES = 24
MAX_WINDOW_MS = 6000  # only the middle of a longer scene is looked at
FRAMES_PER_SECOND = 12.0
EDGE_MARGIN = 0.1  # the first and last tenth of a scene are near the cuts
MOTION_WEIGHT = 4.0  # a mean grey difference of this much halves a frame's score
SCORE_WIDTH = 360
CUT_TIMEOUT_S = 60.0
_VERSION = "best"  # in the file name: a changed rule must not read the old pictures


def _grey(picture: Image.Image, width: int = SCORE_WIDTH) -> np.ndarray:
    small = picture.convert("L")
    height = max(1, round(small.height * width / small.width))
    return np.asarray(small.resize((width, height), Image.Resampling.BILINEAR), dtype=np.float32)


def sharpness(picture: Image.Image) -> float:
    """Variance of the Laplacian of a reduced grey copy: high for crisp edges, low for blur."""
    grey = _grey(picture)
    lap = grey[:-2, 1:-1] + grey[2:, 1:-1] + grey[1:-1, :-2] + grey[1:-1, 2:] - 4 * grey[1:-1, 1:-1]
    return float(lap.var())


def motion_between(a: Image.Image, b: Image.Image) -> float:
    """Mean absolute grey difference of two pictures, on small blurred copies (0-255)."""
    first = _grey(a.filter(ImageFilter.GaussianBlur(2)), 90)
    second = _grey(b.filter(ImageFilter.GaussianBlur(2)), 90)
    if first.shape != second.shape:
        return 0.0
    return float(np.abs(first - second).mean())


def pick_sharpest(pictures: Sequence[Image.Image]) -> int:
    """Index of the best frame: sharp, and little movement to its neighbours."""
    if not pictures:
        raise ValueError("no frames")
    scores: list[float] = []
    for index, picture in enumerate(pictures):
        near = [
            motion_between(picture, pictures[other])
            for other in (index - 1, index + 1)
            if 0 <= other < len(pictures)
        ]
        movement = sum(near) / len(near) if near else 0.0
        scores.append(sharpness(picture) / (1.0 + movement / MOTION_WEIGHT))
    return max(range(len(scores)), key=lambda i: scores[i])


def cached_best(cache_dir: Path, scene_id: object) -> Path | None:
    found = sorted(cache_dir.glob(f"{scene_id}-{_VERSION}-*.png")) if cache_dir.is_dir() else []
    return found[0] if found else None


def best_frame(  # noqa: PLR0913
    tools: FfmpegTools,
    video: Path,
    scene_id: object,
    start_ms: int,
    end_ms: int,
    cache_dir: Path,
) -> Path:
    """The sharpest frame of `video` between `start_ms` and `end_ms`, as a PNG in `cache_dir`
    (cut once: a cached one is returned as it is). Raises `OSError`/`MediaCommandError` when the
    clip cannot be read."""
    cached = cached_best(cache_dir, scene_id)
    if cached is not None:
        return cached
    if end_ms - start_ms > MAX_WINDOW_MS:  # a long scene: its middle, so the frames stay close
        start_ms += (end_ms - start_ms - MAX_WINDOW_MS) // 2
        end_ms = start_ms + MAX_WINDOW_MS
    span = max(end_ms - start_ms, 1)
    margin = round(span * EDGE_MARGIN) if span >= 600 else 0
    first, last = start_ms + margin, max(end_ms - margin, start_ms + margin + 1)
    seconds = (last - first) / 1000
    rate = min(FRAMES_PER_SECOND, MAX_FRAMES / max(seconds, 0.001))
    cache_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".cut-", dir=cache_dir) as raw:
        work = Path(raw)
        args = [
            tools.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            *SAFE_INPUT_ARGS, "-ss", f"{first / 1000:.3f}", "-t", f"{seconds:.3f}",
            "-i", str(video), "-an", "-vf", f"fps={rate:.4f}",
            "-frames:v", str(MAX_FRAMES), str(work / "f%03d.png"),
        ]  # fmt: skip
        run_tool(args, timeout=CUT_TIMEOUT_S, paths=(video, work))
        files = sorted(work.glob("f*.png"))
        if not files:
            raise OSError("no frame could be cut from the clip")
        pictures = []
        for file in files:
            with Image.open(file) as opened:
                pictures.append(opened.convert("RGB"))
        index = pick_sharpest(pictures)
        at_ms = first + round(index * 1000 / rate)
        target = cache_dir / f"{scene_id}-{_VERSION}-{at_ms}.png"
        part = cache_dir / f".{target.name}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            shutil.copyfile(files[index], part)
            os.replace(part, target)
        finally:
            part.unlink(missing_ok=True)
    return target
