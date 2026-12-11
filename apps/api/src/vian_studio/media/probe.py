"""`ffprobe` wrapper producing a typed `MediaInfo` (Spec §8.3 step 1)."""

import json
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path
from typing import Any

from vian_studio.domain.errors import InvalidMediaError
from vian_studio.media.ffmpeg import (
    DEFAULT_TIMEOUT,
    SAFE_INPUT_ARGS,
    FfmpegTools,
    MediaCommandError,
    run_tool,
)

# r_frame_rate (lowest common rate) vs avg_frame_rate: more than 1% apart => variable rate.
_VFR_TOLERANCE = 0.01


@dataclass(frozen=True)
class MediaInfo:
    duration_ms: int
    """Container duration (the longest stream)."""
    video_duration_ms: int | None
    """Duration of the video stream itself; None when it cannot be determined. Never the
    container duration, which is the longest stream (often the audio in mkv/webm merges)."""
    audio_duration_ms: int | None
    width: int
    height: int
    fps: float
    """Average frame rate (frames / duration); robust for variable-rate files."""
    nominal_fps: float
    """ffprobe `r_frame_rate`: the base rate the timestamps can represent."""
    rotation: int
    """Display rotation in degrees, normalized to 0/90/180/270."""
    has_audio: bool
    video_codec: str
    audio_codec: str | None
    bit_rate: int | None
    # The video stream's picture format and colour tags (ffprobe; None: not set or "unknown").
    # The 3D layers read every clip as BT.709 limited (rendering/threejs/graph.py color_issue).
    pix_fmt: str | None = None
    color_range: str | None = None
    color_space: str | None = None
    color_transfer: str | None = None
    color_primaries: str | None = None

    @property
    def is_vfr(self) -> bool:
        if self.fps <= 0 or self.nominal_fps <= 0:
            return False
        return abs(self.nominal_fps - self.fps) / self.fps > _VFR_TOLERANCE

    @property
    def display_width(self) -> int:
        return self.height if self.rotation in (90, 270) else self.width

    @property
    def display_height(self) -> int:
        return self.width if self.rotation in (90, 270) else self.height


def _rate(value: Any) -> float:
    try:
        fraction = Fraction(str(value))
    except (ValueError, ZeroDivisionError):
        return 0.0
    return float(fraction)


def _rotation(stream: dict[str, Any]) -> int:
    raw: Any = None
    for side in stream.get("side_data_list") or []:
        if isinstance(side, dict) and "rotation" in side:
            raw = side["rotation"]
    if raw is None:
        raw = (stream.get("tags") or {}).get("rotate")
    try:
        degrees = round(float(raw)) if raw is not None else 0
    except (TypeError, ValueError):
        degrees = 0
    return (round(degrees / 90) * 90) % 360


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _tag(stream: dict[str, Any], name: str) -> str | None:
    """A text tag of `stream` (pix_fmt, color_*), None when absent or unknown."""
    value = stream.get(name)
    if not isinstance(value, str) or value.strip().lower() in ("", "unknown", "unspecified"):
        return None
    return value.strip()


def _duration_ms(*candidates: Any) -> int:
    for raw in candidates:
        try:
            seconds = float(str(raw))
        except (TypeError, ValueError):
            continue
        if seconds > 0:
            return round(seconds * 1000)
    return 0


def parse_probe_output(data: dict[str, Any], name: str) -> MediaInfo:
    """Build `MediaInfo` from `ffprobe -show_format -show_streams` JSON."""
    streams = [s for s in data.get("streams") or [] if isinstance(s, dict)]
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = data.get("format") or {}
    if video is None:
        raise InvalidMediaError(f"{name}: no video stream")
    width, height = _int_or_none(video.get("width")), _int_or_none(video.get("height"))
    duration_ms = _duration_ms(fmt.get("duration"), video.get("duration"))
    video_duration_ms = _duration_ms(video.get("duration")) or None
    audio_duration_ms = (_duration_ms(audio.get("duration")) or None) if audio else None
    if not width or not height or duration_ms <= 0:
        raise InvalidMediaError(f"{name}: video stream has no size or duration")
    nominal = _rate(video.get("r_frame_rate"))
    average = _rate(video.get("avg_frame_rate")) or nominal
    if average <= 0:
        raise InvalidMediaError(f"{name}: video stream has no frame rate")
    return MediaInfo(
        duration_ms=duration_ms,
        video_duration_ms=video_duration_ms,
        audio_duration_ms=audio_duration_ms,
        width=width,
        height=height,
        fps=average,
        nominal_fps=nominal or average,
        rotation=_rotation(video),
        has_audio=audio is not None,
        video_codec=str(video.get("codec_name") or "unknown"),
        audio_codec=str(audio.get("codec_name")) if audio is not None else None,
        bit_rate=_int_or_none(fmt.get("bit_rate")),
        pix_fmt=_tag(video, "pix_fmt"),
        color_range=_tag(video, "color_range"),
        color_space=_tag(video, "color_space"),
        color_transfer=_tag(video, "color_transfer"),
        color_primaries=_tag(video, "color_primaries"),
    )


class MediaProbe:
    def __init__(self, tools: FfmpegTools, *, timeout: float = DEFAULT_TIMEOUT) -> None:
        self.tools = tools
        self.timeout = timeout

    def probe(self, path: Path) -> MediaInfo:
        """Probe `path`. Unreadable/corrupt input raises `InvalidMediaError` (sanitized)."""
        if not path.is_file():
            raise InvalidMediaError(f"{path.name}: file not found")
        args = [
            self.tools.ffprobe, "-v", "error", *SAFE_INPUT_ARGS, "-print_format", "json",
            "-show_format", "-show_streams", str(path),
        ]  # fmt: skip
        try:
            stdout = run_tool(args, timeout=self.timeout, paths=(path,))
        except MediaCommandError as exc:
            raise InvalidMediaError(f"{path.name}: ffprobe failed: {exc.output}") from exc
        try:
            data = json.loads(stdout.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise InvalidMediaError(f"{path.name}: unreadable ffprobe output") from exc
        if not isinstance(data, dict):
            raise InvalidMediaError(f"{path.name}: unreadable ffprobe output")
        info = parse_probe_output(data, path.name)
        if info.video_duration_ms is None:
            # mkv/webm carry no per-stream duration: measure the video stream's packets.
            info = replace(info, video_duration_ms=self._scan_video_duration(path))
        return info

    def _scan_video_duration(self, path: Path) -> int | None:
        """End of the last video packet (max pts + duration), or None when unavailable."""
        args = [
            self.tools.ffprobe, "-v", "error", *SAFE_INPUT_ARGS, "-select_streams", "v:0",
            "-show_entries", "packet=pts_time,duration_time", "-of", "csv=p=0", str(path),
        ]  # fmt: skip
        try:
            stdout = run_tool(args, timeout=self.timeout, paths=(path,))
        except MediaCommandError:
            return None
        end = 0.0
        for line in stdout.decode("ascii", errors="replace").splitlines():
            pts, _, duration = line.strip().partition(",")
            try:
                end = max(end, float(pts) + (float(duration) if duration else 0.0))
            except ValueError:
                continue
        return round(end * 1000) or None
