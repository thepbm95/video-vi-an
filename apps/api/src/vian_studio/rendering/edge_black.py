"""How a source file opens and ends: its black, and its dark runs (fades, outros), at each edge.

A scene that starts at 0 (or ends with the file) has no neighbouring shot, so `scene_read_bounds`
gives it no edge guard. Two kinds of edge dark are measured here, from the mean luma of each frame
(`signalstats`) in the first / last `MEASURE_S` of the file:

- HARD: a stray dark frame or two (a phone's black frame, a grey text box on black), at most
  `HARD_MAX_MS` long. The renderer cuts it and holds the nearest picture frame for the span, which
  is the only hold made here (the span is short enough for a held frame not to show).
- SOFT: a fade or an outro laid in the file (up to about a second). Never held: a frozen frame over
  a fade reads as a stall. Only measured, stored (`extracted_meta["edge_dark"]`) and warned about.

Each dark run is the run of dark frames from the file's edge, up to the first frame that is picture.
A frame is dark when its luma is below `LUMA_FLOOR`, or below the level's ceiling and below
`LUMA_SHARE` of the picture's luma. The picture's luma is a fixed reference the cut never reaches.

`blackdetect` (pure black, `pic_th`) still counts: the renderer holds the larger of it and HARD, so
it is never worse than the earlier `blackdetect`-only measure. Best effort: any trouble with a probe
means "no black" (the render is as before).
"""

import re
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from vian_studio.media.ffmpeg import (
    SAFE_INPUT_ARGS,
    MediaCommandError,
    MediaToolTimeoutError,
    run_tool,
)

if TYPE_CHECKING:
    from vian_studio.models import SourceVideo

PROBE_S = 0.5  # the HARD window: a stray frame, cut at most this long
PROBE_S_SOFT = 1.0  # the SOFT window: a fade or an outro, cut at most this long
LUMA_REF_S = 0.5  # the reference picture: the LUMA_REF_S after the window (or before, at the end)
MEASURE_S = PROBE_S_SOFT + LUMA_REF_S  # read at each edge
PROBE_MS = round(PROBE_S * 1000)
SOFT_MS = round(PROBE_S_SOFT * 1000)
MEASURE_MS = round(MEASURE_S * 1000)
REF_MS = round(LUMA_REF_S * 1000)
HARD_MAX_MS = 130  # a dark run longer than this (about 4 frames at 30 fps) is not a stray frame
LUMA_SHARE = 0.8  # a frame below this share of the picture's luma (and below the ceiling) is dark
LUMA_FLOOR = 20.0  # mean luma (0-255) below which a frame is dark whatever the picture
DARK_CEIL = 50.0  # HARD: a frame at or above this mean luma is picture whatever the picture
DARK_CEIL_SOFT = 72.0  # SOFT: the same for fades and outros
HOLD_WARN_MS = 100  # a held black longer than this is worth a render warning
PIXEL_THRESHOLD = 0.10  # as technical QC's blackdetect
PROBE_TIMEOUT = 30.0
EOF_SLACK_S = 0.1  # a black this close to the end of the file counts as ending on black
EDGE_DARK_KEY = "edge_dark"  # `extracted_meta` key the intake writes (read by T4 without ffmpeg)
EDGE_DARK_VERSION = 1
_BLACK = re.compile(r"black_start:(?P<start>[\d.]+)\s+black_end:(?P<end>[\d.]+)")
_PTS = re.compile(r"pts_time:([\d.]+)")
_YAVG = re.compile(r"lavfi\.signalstats\.YAVG=([\d.]+)")

# (ms from the start of the probed window, mean luma of the frame)
Sample = tuple[int, float]


@dataclass(frozen=True)
class EdgeReading:
    """What one edge of a file reads as. `hold_ms` is what the renderer cuts and holds."""

    hold_ms: int  # max(pure black, HARD): cut and held
    hard_ms: int  # a stray dark run (<= HARD_MAX_MS), 0 otherwise
    soft_ms: int  # a fade or outro dark run, never held
    measured: bool  # False when the luma could not be read (no key is written then)


@dataclass(frozen=True)
class EdgeDark:
    """The dark runs of a source's two edges, as `extracted_meta["edge_dark"]` keeps them."""

    head_hard_ms: int
    tail_hard_ms: int
    head_soft_ms: int
    tail_soft_ms: int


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


def _luma_samples(ffmpeg: str, path: Path, window: list[str], timeout: float) -> list[Sample]:
    """The mean luma of every frame of `path` in the probed window, in order; none when the
    file is missing or the probe fails."""
    if not path.is_file():
        return []
    args = [
        ffmpeg, "-nostdin", "-hide_banner", "-v", "info", *SAFE_INPUT_ARGS, *window,
        "-i", str(path), "-an", "-vf", "signalstats,metadata=mode=print", "-f", "null", "-",
    ]  # fmt: skip
    try:
        text = run_tool(args, timeout=timeout, paths=(path,), capture_stderr=True).decode(
            "utf-8", errors="replace"
        )
    except (MediaCommandError, MediaToolTimeoutError):
        return []
    return _parse_luma(text)


def _parse_luma(text: str) -> list[Sample]:
    """`(ms, YAVG)` per frame from the `metadata=mode=print` lines (a frame's `pts_time` line
    comes before its `YAVG` line). Milliseconds are rounded down, as blackdetect's are."""
    samples: list[Sample] = []
    at: float | None = None
    for line in text.splitlines():
        if (pts := _PTS.search(line)) is not None:
            at = float(pts.group(1))
        elif (yavg := _YAVG.search(line)) is not None and at is not None:
            samples.append((int(at * 1000 + 1e-3), float(yavg.group(1))))
            at = None
    return samples


def _is_dark(luma: float, picture: float, ceil: float) -> bool:
    return luma < LUMA_FLOOR or (luma < ceil and luma < LUMA_SHARE * picture)


def _picture(samples: Sequence[Sample], ref_ms: tuple[int, int]) -> float | None:
    """The median luma of the frames in `ref_ms` (a fixed reference), None when there are none."""
    values = [y for t, y in samples if ref_ms[0] <= t < ref_ms[1]]
    return statistics.median(values) if values else None


def opening_dark_ms(
    samples: Sequence[Sample], *, cut_ms: int, ref_ms: tuple[int, int], ceil: float
) -> int:
    """The dark run from the window's first frame, at most `cut_ms`: up to the first frame that is
    not dark. The cut when every frame of it is dark; 0 without a reference or frames in it."""
    picture = _picture(samples, ref_ms)
    if picture is None:
        return 0
    cut = [(t, y) for t, y in samples if t < cut_ms]
    if not cut:
        return 0
    for t, luma in cut:
        if not _is_dark(luma, picture, ceil):
            return t
    return cut_ms


def closing_dark_ms(
    samples: Sequence[Sample], *, end_ms: int, cut_ms: int, ref_ms: tuple[int, int], ceil: float
) -> int:
    """The dark run ending the window (its length `end_ms`), at most `cut_ms`: from the last frame
    that is not dark to the end. 0 when the last frame is picture; the cut when all is dark."""
    picture = _picture(samples, ref_ms)
    if picture is None:
        return 0
    cut = [i for i, (t, _) in enumerate(samples) if t >= end_ms - cut_ms]
    if not cut:
        return 0
    for i in reversed(cut):
        if not _is_dark(samples[i][1], picture, ceil):
            black_from = samples[i + 1][0] if i + 1 < len(samples) else end_ms
            return min(max(0, end_ms - black_from), cut_ms)
    return cut_ms


def head_levels(samples: Sequence[Sample]) -> tuple[int, int]:
    """(HARD, SOFT) dark run at the opening. HARD above `HARD_MAX_MS` counts as no stray frame."""
    hard = opening_dark_ms(
        samples, cut_ms=PROBE_MS, ref_ms=(PROBE_MS, SOFT_MS), ceil=DARK_CEIL
    )  # the reference: [PROBE_MS, SOFT_MS), never cut by HARD
    soft = opening_dark_ms(
        samples, cut_ms=SOFT_MS, ref_ms=(SOFT_MS, MEASURE_MS), ceil=DARK_CEIL_SOFT
    )  # the reference: [SOFT_MS, MEASURE_MS), outside the SOFT window
    return (hard if hard <= HARD_MAX_MS else 0), soft


def tail_levels(samples: Sequence[Sample], end_ms: int) -> tuple[int, int]:
    """(HARD, SOFT) dark run at the ending, the window being `end_ms` long."""
    hard = closing_dark_ms(
        samples,
        end_ms=end_ms,
        cut_ms=PROBE_MS,
        ref_ms=(end_ms - SOFT_MS, end_ms - PROBE_MS),
        ceil=DARK_CEIL,
    )
    soft = closing_dark_ms(
        samples,
        end_ms=end_ms,
        cut_ms=SOFT_MS,
        ref_ms=(end_ms - MEASURE_MS, end_ms - SOFT_MS),
        ceil=DARK_CEIL_SOFT,
    )
    return (hard if hard <= HARD_MAX_MS else 0), soft


def read_head(
    ffmpeg: str, path: Path, *, pure: bool = True, timeout: float = PROBE_TIMEOUT
) -> EdgeReading:
    """The opening of `path`. `pure=False` skips the blackdetect probe (the intake's record)."""
    pure_ms = 0
    if pure:
        for start, end in _black_segments(ffmpeg, path, ["-t", f"{PROBE_S:.3f}"], timeout)[:1]:
            if start <= 0.001:  # black later on is not "the file opens on black"
                pure_ms = int(end * 1000)
    samples = _luma_samples(ffmpeg, path, ["-t", f"{MEASURE_S:.3f}"], timeout)
    if not samples:
        return EdgeReading(pure_ms, 0, 0, measured=False)
    hard, soft = head_levels(samples)
    return EdgeReading(max(pure_ms, hard), hard, soft, measured=True)


def read_tail(
    ffmpeg: str,
    path: Path,
    duration_ms: int,
    *,
    pure: bool = True,
    timeout: float = PROBE_TIMEOUT,
) -> EdgeReading:
    """The ending of `path`, a file `duration_ms` long. A pure black that stops short of the end
    counts when it stops within `EOF_SLACK_S` of it (as before)."""
    window_s = min(PROBE_S, duration_ms / 1000)
    pure_ms = 0
    if pure:
        segments = _black_segments(ffmpeg, path, ["-sseof", f"-{PROBE_S:.3f}"], timeout)
        if segments:
            start, end = segments[-1]
            if end >= window_s - EOF_SLACK_S:
                pure_ms = max(0, duration_ms - int((duration_ms / 1000 - window_s + start) * 1000))
    measure_ms = round(min(MEASURE_S, duration_ms / 1000) * 1000)
    samples = _luma_samples(ffmpeg, path, ["-sseof", f"-{MEASURE_S:.3f}"], timeout)
    if not samples:
        return EdgeReading(pure_ms, 0, 0, measured=False)
    hard, soft = tail_levels(samples, measure_ms)
    return EdgeReading(max(pure_ms, hard), hard, soft, measured=True)


def leading_black_ms(ffmpeg: str, path: Path, *, timeout: float = PROBE_TIMEOUT) -> int:
    """The end (ms, rounded down so the first non-black frame stays readable) of the black the
    file opens on, that the renderer cuts and holds (see `EdgeReading.hold_ms`); 0 when it opens
    on picture or cannot be probed."""
    return read_head(ffmpeg, path, timeout=timeout).hold_ms


def trailing_black_ms(
    ffmpeg: str, path: Path, duration_ms: int, *, timeout: float = PROBE_TIMEOUT
) -> int:
    """How long (ms, before `duration_ms`) the black the file ends on lasts, that the renderer
    cuts and holds; 0 when it ends on picture or cannot be probed."""
    return read_tail(ffmpeg, path, duration_ms, timeout=timeout).hold_ms


def measure_edge_dark(
    ffmpeg: str, path: Path, duration_ms: int, *, timeout: float = PROBE_TIMEOUT
) -> EdgeDark | None:
    """The four dark runs of `path` for the record; None when either edge cannot be read."""
    if duration_ms <= 0:
        return None
    head = read_head(ffmpeg, path, pure=False, timeout=timeout)
    tail = read_tail(ffmpeg, path, duration_ms, pure=False, timeout=timeout)
    if not (head.measured and tail.measured):
        return None
    return EdgeDark(head.hard_ms, tail.hard_ms, head.soft_ms, tail.soft_ms)


def edge_dark_meta(dark: EdgeDark) -> dict[str, int]:
    """`extracted_meta["edge_dark"]` for `dark` (version `EDGE_DARK_VERSION`)."""
    return {
        "version": EDGE_DARK_VERSION,
        "head_hard_ms": dark.head_hard_ms,
        "tail_hard_ms": dark.tail_hard_ms,
        "head_soft_ms": dark.head_soft_ms,
        "tail_soft_ms": dark.tail_soft_ms,
    }


def edge_dark_from_meta(meta: Mapping[str, Any] | None) -> EdgeDark | None:
    """The record of a `extracted_meta["edge_dark"]` value; None when it is absent, of another
    version, or malformed."""
    if not isinstance(meta, Mapping) or meta.get("version") != EDGE_DARK_VERSION:
        return None
    try:
        return EdgeDark(
            head_hard_ms=int(meta["head_hard_ms"]),
            tail_hard_ms=int(meta["tail_hard_ms"]),
            head_soft_ms=int(meta["head_soft_ms"]),
            tail_soft_ms=int(meta["tail_soft_ms"]),
        )
    except (KeyError, TypeError, ValueError):
        return None


def edge_dark_bounds(source_video: "SourceVideo") -> EdgeDark | None:
    """The dark runs recorded for a source at its intake (or by the `--only edge-dark` backfill),
    read from `extracted_meta` without ffmpeg; None when not recorded yet."""
    return edge_dark_from_meta((source_video.extracted_meta or {}).get(EDGE_DARK_KEY))


def held_warning(where: str, edge: str, black_ms: int) -> str | None:
    """The render warning for a clip whose nearest picture frame is held for `black_ms` of the
    source's black (`edge` "opening" or "ending") when that is longer than `HOLD_WARN_MS`."""
    if black_ms <= HOLD_WARN_MS:
        return None
    return (
        f"edge_black_held: {where} {edge} is black for {black_ms} ms; "
        "its nearest picture frame is held for that span"
    )


def dark_read_warning(scene_id: str, edge: str, dark_ms: int, read_ms: int) -> str | None:
    """The render warning for a SOFT dark run longer than `HARD_MAX_MS` that the clip still reads
    (`read_ms` of it, not held: the source as it is). `edge` is "opening" or "ending"."""
    if dark_ms <= HARD_MAX_MS or read_ms <= 0:
        return None
    return f"edge_dark_read: {scene_id} {edge} {dark_ms}"


def edge_use_warnings(  # noqa: PLR0913
    scene_id: str,
    where: str,
    use_in: int,
    use_out: int,
    *,
    file_end: int,
    lead: int,
    tail: int,
    soft_head: int,
    soft_tail: int,
    readable_from: int,
    readable_until: int,
) -> list[str]:
    """The render warnings for ONE use of a scene (`where` names it: "clip 3"), read from
    `use_in` to `use_out` of a source file `file_end` long, by what it really reads of the file's
    two edges, not by what the whole scene does: a clip that starts after the black of the opening
    holds nothing of it.

    `lead` / `tail`: the black the render holds at the opening / ending (0 when the scene is not at
    that edge); `soft_head` / `soft_tail`: the fade or outro run there (0 likewise);
    `readable_from` / `readable_until`: the scene's `scene_read_bounds`. A hold longer than
    `HOLD_WARN_MS` is `edge_black_held`; a fade or outro of more than `HARD_MAX_MS` that the use
    still reads is `edge_dark_read`."""
    found = [
        held_warning(where, "opening", max(0, lead - use_in) if lead else 0),
        held_warning(where, "ending", max(0, use_out - (file_end - tail)) if tail else 0),
        dark_read_warning(scene_id, "opening", soft_head, soft_head - max(use_in, readable_from)),
        dark_read_warning(
            scene_id, "ending", soft_tail, min(use_out, readable_until) - (file_end - soft_tail)
        ),
    ]
    return [message for message in found if message is not None]
