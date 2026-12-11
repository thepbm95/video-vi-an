"""How long a source file opens on, and ends on, black (a phone clip often does, for a frame).

A scene that starts at 0 (or ends with the file) has no neighbouring shot, so `scene_read_bounds`
gives it no edge guard; a clip reading from there then shows the file's own black frame between
two shots (K2 gate, video 2b at 14.6 s). The renderer measures the black here (`blackdetect` on
the first / last `PROBE_S` seconds) and keeps the readable window clear of it; the nearest good
frame is held for the span. Best effort: any trouble with a probe means "no black" (the render
is as before).
"""

import re
from pathlib import Path

from vian_studio.media.ffmpeg import (
    SAFE_INPUT_ARGS,
    MediaCommandError,
    MediaToolTimeoutError,
    run_tool,
)

PROBE_S = 0.5  # a longer black than this is a deliberate opening, not a stray frame
PIXEL_THRESHOLD = 0.10  # as technical QC's blackdetect
PROBE_TIMEOUT = 30.0
EOF_SLACK_S = 0.1  # a black this close to the end of the file counts as ending on black
_BLACK = re.compile(r"black_start:(?P<start>[\d.]+)\s+black_end:(?P<end>[\d.]+)")


def _black_segments(
    ffmpeg: str, path: Path, window: list[str], timeout: float
) -> list[tuple[float, float]]:
    """The black segments (seconds, from the start of the probed window) of `path`; none when
    the file is missing or the probe fails."""
    if not path.is_file():
        return []
    args = [
        ffmpeg, "-nostdin", "-hide_banner", "-v", "info", *SAFE_INPUT_ARGS, *window,
        "-i", str(path), "-an",
        "-vf", f"blackdetect=d=0.01:pix_th={PIXEL_THRESHOLD}:pic_th=0.90", "-f", "null", "-",
    ]  # fmt: skip
    try:
        text = run_tool(args, timeout=timeout, paths=(path,), capture_stderr=True).decode(
            "utf-8", errors="replace"
        )
    except (MediaCommandError, MediaToolTimeoutError):
        return []
    return [(float(m["start"]), float(m["end"])) for m in _BLACK.finditer(text)]


def leading_black_ms(ffmpeg: str, path: Path, *, timeout: float = PROBE_TIMEOUT) -> int:
    """The end (ms, rounded down so the first non-black frame stays readable) of the black that
    starts at the very first frame of `path`; 0 when the file opens on picture or cannot be
    probed."""
    for start, end in _black_segments(ffmpeg, path, ["-t", f"{PROBE_S:.3f}"], timeout)[:1]:
        if start <= 0.001:  # black later on is not "the file opens on black"
            return int(end * 1000)
    return 0


def trailing_black_ms(
    ffmpeg: str, path: Path, duration_ms: int, *, timeout: float = PROBE_TIMEOUT
) -> int:
    """How long (ms, before `duration_ms`, the file's length) the black that ends the file
    lasts, from its start rounded down (the frame before it stays readable); 0 when the file ends
    on picture or cannot be probed. A black that stops short of the end (a last frame of picture)
    counts when it stops within `EOF_SLACK_S` of it."""
    window_s = min(PROBE_S, duration_ms / 1000)
    segments = _black_segments(ffmpeg, path, ["-sseof", f"-{PROBE_S:.3f}"], timeout)
    if not segments:
        return 0
    start, end = segments[-1]
    if end < window_s - EOF_SLACK_S:
        return 0
    return max(0, duration_ms - int((duration_ms / 1000 - window_s + start) * 1000))
