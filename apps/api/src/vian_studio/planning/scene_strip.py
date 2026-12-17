"""A scene's pace as one picture for the AI: 4 moments of it in a 2x2 grid (cut-and-join T3a).

The planner used to attach one middle keyframe per scene, which shows WHAT is on screen but not
WHEN the action happens, so the AI cut in the middle of a movement. The picture it sees now is a
strip of 4 evenly spaced moments (the middle of each quarter of the scene), read in time order:
left to right, then top to bottom, each cell marked 1-4 at its bottom-left corner.

The grid has the shape of one frame (2x2 cells of that shape) and is never larger than `long_side`
(the client's own `claude_image_max_px`), so the picture costs what the middle keyframe cost and
`claude_max_images` still counts scenes, not frames. The cells are cut from the scene's analysis
proxy (`proxies/<source>/analysis.mp4`), one file per scene and span, kept next to its keyframes
(`scenes/<scene>/strip-v1-<start>-<end>.webp`): later asks read that file. When the strip cannot
be made (no proxy, an undecodable frame) the answer is None and the caller keeps the keyframe.
"""

import io
import logging
import os
import uuid
from collections.abc import Sequence
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from vian_studio.domain.errors import VianError
from vian_studio.media.ffmpeg import FfmpegTools, extract_frame_png

__all__ = [
    "MIN_STRIP_LONG_SIDE",
    "STRIP_FRAMES",
    "compose_strip",
    "ensure_strip",
    "strip_file_name",
    "strip_times",
]

logger = logging.getLogger(__name__)

STRIP_FRAMES = 4  # a 2x2 grid
COLUMNS = 2
GAP_PX = 4
BACKGROUND = (24, 24, 24)
MARK_FILL = (0, 200, 255)  # cyan: not the yellow of the image-number tag of the agy sheets
MARK_TEXT = (0, 0, 0)
# The least long side (after the client's resize) at which a strip is worth sending: its cells are
# half of it, so below this a frame is under ~190 px and the pace cannot be read.
MIN_STRIP_LONG_SIDE = 384
STRIP_VERSION = "v1"  # in the file name: a changed layout must not read the old pictures
STRIP_QUALITY = 85


def strip_times(start_ms: int, end_ms: int) -> list[int]:
    """The 4 moments of `[start_ms, end_ms]`: the middle of each quarter, so none sits on a cut."""
    span = max(end_ms - start_ms, 0)
    return [start_ms + round(span * (2 * n + 1) / (2 * STRIP_FRAMES)) for n in range(STRIP_FRAMES)]


def strip_file_name(start_ms: int, end_ms: int) -> str:
    return f"strip-{STRIP_VERSION}-{start_ms}-{end_ms}.webp"


def _mark_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=size)
    except (OSError, TypeError):  # no FreeType: the small built-in font still shows the digit
        return ImageFont.load_default()


def compose_strip(frames: Sequence[Image.Image], *, long_side: int) -> Image.Image:
    """The 2x2 grid of `frames` (time order), at most `long_side` px on its long side and in the
    shape of one frame. `ValueError` unless there are exactly `STRIP_FRAMES` frames."""
    if len(frames) != STRIP_FRAMES:
        raise ValueError(f"a strip needs {STRIP_FRAMES} frames, got {len(frames)}")
    first = frames[0]
    rows = -(-STRIP_FRAMES // COLUMNS)
    room = long_side - (COLUMNS + 1) * GAP_PX
    scale = min(1.0, room / (COLUMNS * max(first.size)))
    cell_w = max(1, int(first.width * scale))
    cell_h = max(1, int(first.height * scale))
    sheet = Image.new(
        "RGB",
        (COLUMNS * cell_w + (COLUMNS + 1) * GAP_PX, rows * cell_h + (rows + 1) * GAP_PX),
        BACKGROUND,
    )
    draw = ImageDraw.Draw(sheet)
    font = _mark_font(max(10, min(cell_w, cell_h) // 6))
    for index, frame in enumerate(frames):
        row, column = divmod(index, COLUMNS)
        left = GAP_PX + column * (cell_w + GAP_PX)
        top = GAP_PX + row * (cell_h + GAP_PX)
        sheet.paste(
            frame.convert("RGB").resize((cell_w, cell_h), Image.Resampling.LANCZOS), (left, top)
        )
        text = str(index + 1)
        box = draw.textbbox((0, 0), text, font=font)
        pad = max(2, cell_w // 40)
        width, height = box[2] - box[0] + 2 * pad, box[3] - box[1] + 2 * pad
        bottom = top + cell_h
        draw.rectangle((left, bottom - height, left + width - 1, bottom - 1), fill=MARK_FILL)
        draw.text(
            (left + pad - box[0], bottom - height + pad - box[1]), text, font=font, fill=MARK_TEXT
        )
    return sheet


def ensure_strip(  # noqa: PLR0913
    tools: FfmpegTools,
    proxy: Path,
    scene_dir: Path,
    start_ms: int,
    end_ms: int,
    *,
    long_side: int,
) -> Path | None:
    """The strip of the scene `[start_ms, end_ms]` of `proxy`, in `scene_dir` (cut once: a kept
    file is returned as it is, even when the proxy is gone). None when it cannot be made; the
    scene's folder is not created then."""
    target = scene_dir / strip_file_name(start_ms, end_ms)
    if target.is_file():
        return target
    if not proxy.is_file():
        return None
    try:
        frames = []
        for at_ms in strip_times(start_ms, end_ms):
            png = extract_frame_png(tools, proxy, at_ms)
            if not png:
                return None
            with Image.open(io.BytesIO(png)) as opened:
                opened.load()
                frames.append(opened.convert("RGB"))
        strip = compose_strip(frames, long_side=long_side)
        scene_dir.mkdir(parents=True, exist_ok=True)
        part = scene_dir / f".strip-{uuid.uuid4().hex[:8]}.tmp.webp"
        try:
            strip.save(part, "WEBP", quality=STRIP_QUALITY)
            os.replace(part, target)
        finally:
            part.unlink(missing_ok=True)
    except (VianError, OSError, ValueError) as exc:  # no strip is no reason to fail a plan
        logger.warning("no strip for %s: %s: %s", scene_dir.name, type(exc).__name__, exc)
        return None
    return target
