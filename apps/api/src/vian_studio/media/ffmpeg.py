"""FFmpeg/FFprobe invocation: tool lookup, bounded subprocess runs, proxy and frame extraction.

Every call uses an argument list (never a shell), an explicit timeout (the child is killed when
it expires) and `-nostdin`. Tool output that ends up in an error is sanitized: input/output
paths are reduced to their file names, secrets are redacted and the text is truncated.
"""

import os
import shutil
import subprocess
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from vian_studio.config import Settings
from vian_studio.domain.errors import VianError
from vian_studio.jobs.runner import sanitize_error

DEFAULT_TIMEOUT = 120.0
PROXY_TIMEOUT = 900.0
FRAME_TIMEOUT = 60.0
PROXY_FPS = 24
PROXY_MAX_HEIGHT = 480
PROXY_AUDIO_RATE = 44100
STRIP_TIMEOUT = 300.0
_FASTSTART_SUFFIXES = frozenset({".mp4", ".m4v", ".mov"})
_MAX_OUTPUT_CHARS = 800


class MediaToolNotFoundError(VianError):
    """ffmpeg/ffprobe is not installed (or the configured override does not exist)."""


class MediaToolTimeoutError(VianError):
    """A media tool ran past its timeout and was killed (treated as transient)."""


class MediaCommandError(VianError):
    """A media tool exited non-zero; `output` is the sanitized tail of its stderr."""

    def __init__(self, tool: str, returncode: int, output: str) -> None:
        super().__init__(f"{tool} exited with code {returncode}: {output}")
        self.tool = tool
        self.returncode = returncode
        self.output = output


@dataclass(frozen=True)
class FfmpegTools:
    ffmpeg: str
    ffprobe: str


def _resolve(name: str, override: Path | None) -> str:
    if override is not None:
        if not override.is_file():
            raise MediaToolNotFoundError(f"configured {name} not found: {override.name!r}")
        return str(override)
    found = shutil.which(name)
    if found is None:
        raise MediaToolNotFoundError(f"{name} is not on PATH; install FFmpeg or set its path")
    return found


def resolve_tools(settings: Settings) -> FfmpegTools:
    return FfmpegTools(
        ffmpeg=_resolve("ffmpeg", settings.ffmpeg_path),
        ffprobe=_resolve("ffprobe", settings.ffprobe_path),
    )


# Input guard (defence in depth): every ffmpeg/ffprobe call that reads a file may use the local
# `file` protocol only (no http, tcp, concat: of a playlist or a script) and only well-known
# media containers, so a hostile upload cannot pose as a playlist/concat script that makes the
# tool open other files or hosts. `-format_whitelist` names demuxers (not extensions).
ALLOWED_INPUT_FORMATS = (
    "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts,mpeg,flv,asf,mp3,wav,flac,ogg,aac,aiff"
)
SAFE_INPUT_ARGS: tuple[str, ...] = (
    "-protocol_whitelist",
    "file",
    "-format_whitelist",
    ALLOWED_INPUT_FORMATS,
)

# The end card's map: a PNG that brand/restaurant.normalize_map wrote. `png_pipe` reads exactly
# one file (never a pattern like image2, which stays forbidden).
IMAGE_INPUT_ARGS: tuple[str, ...] = (
    "-protocol_whitelist",
    "file",
    "-format_whitelist",
    "png_pipe",
    "-f",
    "png_pipe",
)


def sanitize_output(text: str, paths: Sequence[Path] = ()) -> str:
    """Strip directories of `paths`, redact secrets and keep the last `_MAX_OUTPUT_CHARS`."""
    for path in sorted(paths, key=lambda p: len(str(p)), reverse=True):
        for variant in {str(path), path.as_posix(), str(path.resolve()), path.resolve().as_posix()}:
            text = text.replace(variant, path.name)
    text = sanitize_error(" ".join(text.split()))
    if len(text) > _MAX_OUTPUT_CHARS:
        text = "..." + text[-_MAX_OUTPUT_CHARS:]
    return text


def run_tool(
    args: Sequence[str],
    *,
    timeout: float = DEFAULT_TIMEOUT,
    paths: Sequence[Path] = (),
    cwd: Path | None = None,
    capture_stderr: bool = False,
) -> bytes:
    """Run `args`, return stdout. Raises `MediaToolTimeoutError` or `MediaCommandError`.

    `subprocess.run` kills the child when the timeout expires; `paths` are scrubbed from
    any output quoted in an error. `cwd` is the child's working directory (the renderer refers to
    its text files by bare name there). With `capture_stderr` a successful run returns the tool's
    stderr instead of stdout (the `-f null` analysis passes print their findings there).
    """
    tool = Path(args[0]).stem
    try:
        completed = subprocess.run(
            list(args),
            capture_output=True,
            timeout=timeout,
            check=False,
            stdin=subprocess.DEVNULL,
            cwd=cwd,
        )
    except subprocess.TimeoutExpired as exc:
        raise MediaToolTimeoutError(f"{tool} timed out after {timeout:g}s") from exc
    if completed.returncode != 0:
        stderr = completed.stderr.decode("utf-8", errors="replace")
        raise MediaCommandError(tool, completed.returncode, sanitize_output(stderr, paths))
    return completed.stderr if capture_stderr else completed.stdout


def _even_scale_filter(max_height: int) -> str:
    # Rotation is applied by ffmpeg's default autorotate before this filter runs, so `ih` is the
    # displayed height. Both dimensions are forced even for yuv420p/libx264.
    return f"scale=-2:'min({max_height},trunc(ih/2)*2)'"


def build_proxy(
    tools: FfmpegTools,
    source: Path,
    target: Path,
    *,
    has_audio: bool,
    duration_ms: int | None,
    fps: int = PROXY_FPS,
    max_height: int = PROXY_MAX_HEIGHT,
    timeout: float = PROXY_TIMEOUT,
) -> None:
    """Write a normalized analysis proxy to `target` (atomically; `source` is only read).

    Normalization: rotation applied (autorotate, display matrix dropped), constant `fps`,
    at most `max_height` pixels high, yuv420p H.264, and a mono AAC track. A source without
    audio gets a silent track in the proxy only. The proxy always ends with the *video*: real
    audio is padded endlessly (`apad`) and `-shortest` stops at the video end, so audio that is
    shorter or longer than the video never changes the proxy length. `duration_ms` (the source
    video duration, when known) is only an extra `-t` bound.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.stem}.{uuid.uuid4().hex}.tmp.mp4")
    args = [
        tools.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        *SAFE_INPUT_ARGS, "-i", str(source),
    ]  # fmt: skip
    if has_audio:
        # The source's own audio, padded endlessly; -shortest ends it with the video.
        audio_map = "0:a:0"
        audio_args = ["-af", "apad", "-shortest"]
    else:
        # A silent track for the proxy only; anullsrc is endless, -shortest ends it with the video.
        args += [
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=channel_layout=mono:sample_rate={PROXY_AUDIO_RATE}",
        ]
        audio_map = "1:a:0"
        audio_args = ["-shortest"]
    if duration_ms is not None:  # extra bound only; never the source of the proxy length
        audio_args += ["-t", f"{duration_ms / 1000:.3f}"]
    args += [
        "-map", "0:v:0", "-map", audio_map,
        "-vf", f"{_even_scale_filter(max_height)},fps={fps},format=yuv420p",
        "-fps_mode", "cfr", "-r", str(fps),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-g", str(fps),
        "-c:a", "aac", "-ac", "1", "-ar", str(PROXY_AUDIO_RATE), "-b:a", "64k",
        *audio_args,
        "-map_metadata", "-1", "-movflags", "+faststart",
        "-f", "mp4", str(temp),
    ]  # fmt: skip
    try:
        run_tool(args, timeout=timeout, paths=(source, temp))
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def strip_audio(
    tools: FfmpegTools, source: Path, target: Path, *, timeout: float = STRIP_TIMEOUT
) -> None:
    """Write `target`: the first video stream of `source` copied as it is (no re-encode), with
    NO audio, subtitle or data stream (a clip from Flow carries sound that cannot be turned off).

    `target` keeps the container its suffix names; it is written atomically and `source` is only
    read. The video frames are untouched, so the picture and its length do not change."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.stem}.{uuid.uuid4().hex}.tmp{target.suffix}")
    args = [
        tools.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        *SAFE_INPUT_ARGS, "-i", str(source),
        "-map", "0:v:0", "-c:v", "copy", "-an", "-sn", "-dn",
    ]  # fmt: skip
    if target.suffix.lower() in _FASTSTART_SUFFIXES:
        args += ["-movflags", "+faststart"]
    args.append(str(temp))
    try:
        run_tool(args, timeout=timeout, paths=(source, temp))
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def extract_frame_png(
    tools: FfmpegTools, video: Path, at_ms: int, *, timeout: float = FRAME_TIMEOUT
) -> bytes:
    """Decode the frame at `at_ms` and return it PNG-encoded (stdout pipe, no temp file)."""
    args = [
        tools.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
        *SAFE_INPUT_ARGS, "-ss", f"{at_ms / 1000:.3f}", "-i", str(video),
        "-frames:v", "1", "-an", "-f", "image2pipe", "-c:v", "png", "-",
    ]  # fmt: skip
    return run_tool(args, timeout=timeout, paths=(video,))
