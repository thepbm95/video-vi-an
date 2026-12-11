"""Per-scene image quality from its keyframes: blur and darkness (Spec §8.3 step 7, §15.2).

All scores are in [0, 1]. `sharpness` maps the variance of the Laplacian (on 8-bit luma) through
`v / (v + SHARPNESS_HALF_POINT)`; `blur = 1 - sharpness`. `brightness` is mean luma / 255;
`darkness = 1 - brightness`. Scores are averaged over the readable keyframes.

Severe problems block the scene (it is kept, never deleted): `blur >= severe_blur`,
`darkness >= severe_dark`, or a missing/unreadable keyframe (`corrupt`). Milder problems are
left to downstream ranking as a penalty.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, UnidentifiedImageError

from vian_studio.media.scene_detector import SceneSpan

SHARPNESS_HALF_POINT = 100.0
DEFAULT_SEVERE_BLUR = 0.95
DEFAULT_SEVERE_DARK = 0.92
REASON_BLUR = "blur"
REASON_DARK = "dark"
REASON_CORRUPT = "corrupt"


@dataclass(frozen=True)
class QualityScores:
    sharpness: float
    blur: float
    brightness: float
    darkness: float
    blocked: bool
    reasons: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "sharpness": round(self.sharpness, 4),
            "blur": round(self.blur, 4),
            "brightness": round(self.brightness, 4),
            "darkness": round(self.darkness, 4),
            "blocked": self.blocked,
            "reasons": list(self.reasons),
        }


def _clamp(value: float) -> float:
    return min(1.0, max(0.0, value))


def laplacian_variance(luma: np.ndarray[Any, np.dtype[np.float64]]) -> float:
    """Variance of the 4-neighbour Laplacian over the image interior."""
    if luma.shape[0] < 3 or luma.shape[1] < 3:
        return 0.0
    centre = luma[1:-1, 1:-1]
    lap = luma[:-2, 1:-1] + luma[2:, 1:-1] + luma[1:-1, :-2] + luma[1:-1, 2:] - 4.0 * centre
    return float(lap.var())


def frame_metrics(image: Image.Image) -> tuple[float, float]:
    """(sharpness, brightness) of one frame, both in [0, 1]."""
    luma = np.asarray(image.convert("L"), dtype=np.float64)
    variance = laplacian_variance(luma)
    sharpness = variance / (variance + SHARPNESS_HALF_POINT)
    brightness = float(luma.mean()) / 255.0 if luma.size else 0.0
    return _clamp(sharpness), _clamp(brightness)


CLIPPED_LUMA = 235  # 8-bit luma above this is clipped white (the top of video-range luma)
LUMA_SAMPLE = (
    256  # a keyframe is measured on a copy at most this wide: the numbers do not need more
)


def keyframe_luma(paths: Sequence[Path]) -> tuple[float, float] | None:
    """(mean luma 0-255, share of pixels above CLIPPED_LUMA) averaged over the readable keyframes;
    None when no keyframe can be read (the caller then knows nothing). Never raises."""
    means: list[float] = []
    shares: list[float] = []
    for path in paths:
        try:
            with Image.open(path) as image:
                small = image.convert("L")
                small.thumbnail((LUMA_SAMPLE, LUMA_SAMPLE))
        except (OSError, UnidentifiedImageError, ValueError):
            continue
        luma = np.asarray(small, dtype=np.float64)
        if luma.size:
            means.append(float(luma.mean()))
            shares.append(float((luma > CLIPPED_LUMA).mean()))
    if not means:
        return None
    return sum(means) / len(means), sum(shares) / len(shares)


class QualityAnalyzer:
    def __init__(
        self,
        *,
        severe_blur: float = DEFAULT_SEVERE_BLUR,
        severe_dark: float = DEFAULT_SEVERE_DARK,
    ) -> None:
        self.severe_blur = severe_blur
        self.severe_dark = severe_dark

    def score(self, scene: SceneSpan, keyframes: list[Path]) -> QualityScores:
        """Score `scene` from its keyframe files; never raises on unreadable images."""
        metrics: list[tuple[float, float]] = []
        corrupt = not keyframes
        for path in keyframes:
            try:
                with Image.open(path) as image:
                    metrics.append(frame_metrics(image))
            except (OSError, UnidentifiedImageError, ValueError):
                corrupt = True

        if metrics:
            sharpness = sum(m[0] for m in metrics) / len(metrics)
            brightness = sum(m[1] for m in metrics) / len(metrics)
        else:
            sharpness, brightness = 0.0, 0.0
        blur, darkness = _clamp(1.0 - sharpness), _clamp(1.0 - brightness)

        reasons: list[str] = []
        if corrupt:
            reasons.append(REASON_CORRUPT)
        if metrics and blur >= self.severe_blur:
            reasons.append(REASON_BLUR)
        if metrics and darkness >= self.severe_dark:
            reasons.append(REASON_DARK)
        return QualityScores(
            sharpness=sharpness,
            blur=blur,
            brightness=brightness,
            darkness=darkness,
            blocked=bool(reasons),
            reasons=reasons,
        )
