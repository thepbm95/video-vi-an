"""Text in the full-size frames a carousel is about to show (phase B, J4).

The library's OCR read small keyframes, so a word on a shirt can slip through. When the carousel
is drawn its few candidate frames are read again at full size (never the whole library) and a frame
with any readable text is not used; the next scene takes its place. Without the OCR package (the
`ml` extra) or with `ocr_provider = "none"` the step is skipped and says so.
"""

import logging
import math
from collections.abc import Callable, Iterable, Mapping
from importlib.util import find_spec
from typing import Any

from PIL import Image

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.enums import SourceOrigin
from vian_studio.domain.errors import IntelligenceDependencyError, UnsafePathError
from vian_studio.intelligence.ocr import build_ocr_engine
from vian_studio.intelligence.protocols import OcrEngine, OcrSpan

__all__ = [
    "EXEMPT_TEXT_ORIGINS",
    "FRAME_TEXT_CONFIDENCE",
    "HEAVY_TEXT_NOTICE",
    "SWIRL_TEXT_SHARE",
    "SWIRL_TEXT_WORDS",
    "frame_has_text",
    "frame_ocr",
    "heavy_text",
    "keyframe_size",
    "keyframe_size_lookup",
    "ocr_available",
    "scene_has_heavy_text",
    "span_frame_size",
]

logger = logging.getLogger(__name__)

# a reading this sure, with at least two letters or digits, counts as text (lower readings are
# the noise OCR makes of textures: "Tr ,")
FRAME_TEXT_CONFIDENCE = 0.5
MIN_CHARS = 2

# Burned-in text threshold shared with swirl / candidate filtering: one read line of
# SWIRL_TEXT_WORDS words or more, or read boxes covering SWIRL_TEXT_SHARE of a keyframe or more.
SWIRL_TEXT_SHARE = 0.015
SWIRL_TEXT_WORDS = 3
EXEMPT_TEXT_ORIGINS: frozenset[str] = frozenset(
    {SourceOrigin.ANIMATED.value, SourceOrigin.FLOW.value}
)
HEAVY_TEXT_NOTICE = "AI lưu ý: cảnh có chữ in sẵn"


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _polygon_area(points: object) -> float | None:
    if not isinstance(points, list | tuple) or len(points) < 3:  # noqa: PLR2004
        return None
    xy: list[tuple[float, float]] = []
    for point in points:
        if not isinstance(point, list | tuple) or len(point) != 2:  # noqa: PLR2004
            return None
        x, y = (_number(v) for v in point)
        if x is None or y is None:
            return None
        xy.append((x, y))
    twice = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(xy, xy[1:] + xy[:1], strict=True))
    return abs(twice) / 2


def span_frame_size(
    span: Mapping[str, Any], size_of: Callable[[str], tuple[int, int] | None]
) -> tuple[int, int] | None:
    """Pixel size ``(width, height)`` of the frame ``span`` was read from.

    Uses ``span['frame_size']`` when present (dense-OCR frames extracted from video without
    writing permanent files under ``data_root``), otherwise falls back to ``size_of(keyframe)``.
    """
    raw_size = span.get("frame_size")
    if (
        isinstance(raw_size, list | tuple)
        and len(raw_size) == 2
        and all(
            isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v) and v > 0
            for v in raw_size
        )
    ):
        return (int(raw_size[0]), int(raw_size[1]))
    keyframe = span.get("keyframe")
    if not isinstance(keyframe, str):
        return None
    return size_of(keyframe)


def heavy_text(ocr: object, size_of: Callable[[str], tuple[int, int] | None]) -> bool:
    """Whether a stored `Scene.ocr` value shows enough burned-in text to block swirl or trigger the
    heavy-text rule: one read line of SWIRL_TEXT_WORDS words or more, or read boxes covering
    SWIRL_TEXT_SHARE of a keyframe or more (summed per keyframe; a keyframe of unknown size only
    counts by its words)."""
    if not isinstance(ocr, list):
        return False
    covered: dict[str, float] = {}
    for item in ocr:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        if len(text.split()) >= SWIRL_TEXT_WORDS:
            return True
        keyframe = item.get("keyframe")
        area = _polygon_area(item.get("box"))
        if not isinstance(keyframe, str) or area is None:
            continue
        size = span_frame_size(item, size_of)
        if size is None or size[0] <= 0 or size[1] <= 0:
            continue
        covered[keyframe] = covered.get(keyframe, 0.0) + area / (size[0] * size[1])
    return any(share >= SWIRL_TEXT_SHARE for share in covered.values())


def keyframe_size(relative: str, settings: Settings) -> tuple[int, int] | None:
    """The pixel size of a keyframe (relative to the data folder); None when it is unreadable."""
    try:
        path = resolve_under_data_root(relative, settings=settings)
        with Image.open(path) as picture:
            return picture.size
    except (UnsafePathError, ValueError, OSError):
        return None


def keyframe_size_lookup(
    settings: Settings, cache: dict[str, tuple[int, int] | None] | None = None
) -> Callable[[str], tuple[int, int] | None]:
    """Cached `size_of(keyframe)` lookup under `settings.data_root`."""
    sizes: dict[str, tuple[int, int] | None] = {} if cache is None else cache

    def size_of(relative: str) -> tuple[int, int] | None:
        if relative not in sizes:
            sizes[relative] = keyframe_size(relative, settings)
        return sizes[relative]

    return size_of


def scene_has_heavy_text(
    ocr: object,
    size_of: Callable[[str], tuple[int, int] | None],
    *,
    origin: str | None = None,
) -> bool:
    """True when a scene is subject to the heavy-text filter (animated and Flow are exempt)."""
    if origin is not None and str(origin) in EXEMPT_TEXT_ORIGINS:
        return False
    return heavy_text(ocr, size_of)


def frame_has_text(spans: Iterable[OcrSpan], min_confidence: float = FRAME_TEXT_CONFIDENCE) -> bool:
    """True when any span is a confident reading of at least two letters or digits."""
    for span in spans:
        chars = sum(1 for ch in span.text if ch.isalnum())
        if chars >= MIN_CHARS and span.confidence >= min_confidence:
            return True
    return False


def ocr_available(settings: Settings) -> bool:
    """The OCR can run here: it is switched on and its package is installed."""
    return settings.ocr_provider != "none" and find_spec("easyocr") is not None


def frame_ocr(settings: Settings) -> OcrEngine | None:
    """The OCR engine, or None (with a warning in the log) when there is none: the carousel is
    then drawn without the frame check."""
    if not ocr_available(settings):
        logger.warning("carousel: no OCR here, the frames are not checked for text")
        return None
    try:
        return build_ocr_engine(settings)
    except IntelligenceDependencyError as exc:
        logger.warning("carousel: OCR unavailable (%s), the frames are not checked for text", exc)
        return None
