"""Audio validation and normalization on top of the existing FFmpeg tooling.

`inspect` is the gate every voice-over passes (provider output, uploads, voice samples):
the file must have an audio stream, decode completely and audibly, and its decoded length
must match what the container claims (a truncated recording does not). `normalize` writes
the one stored form: mono 44.1 kHz MP3, no source metadata, written to a temp file and
moved into place atomically so a half-written file never has the final name.
"""

import json
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from vian_studio.media.ffmpeg import (
    SAFE_INPUT_ARGS,
    FfmpegTools,
    MediaCommandError,
    MediaToolTimeoutError,
    run_tool,
)
from vian_studio.speech.protocols import InvalidAudioError, TtsTransientError

# Decoding is done at a fixed low rate: only length and audibility are measured.
_DECODE_RATE = 16_000
_BYTES_PER_SECOND = _DECODE_RATE * 2  # s16le mono
MIN_AUDIO_MS = 200
MAX_INSPECT_MS = 120_000
# A decoded clip may be this much shorter than the container claims (encoder padding).
_TRUNCATION_SLACK_MS = 120
_TRUNCATION_SLACK_RATIO = 0.04
# Peak below ~0.1% of full scale counts as silence.
_SILENCE_PEAK = 32
STORED_RATE = 44_100
STORED_BITRATE = "96k"
_TIMEOUT = 60.0


@dataclass(frozen=True)
class AudioInfo:
    duration_ms: int
    codec: str
    format_name: str
    sample_rate: int
    channels: int
    bit_rate: int | None


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _seconds(*candidates: Any) -> float:
    for raw in candidates:
        try:
            value = float(str(raw))
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    return 0.0


def parse_audio_probe(stdout: bytes, name: str) -> AudioInfo:
    """`AudioInfo` from `ffprobe -show_format -show_streams` JSON; no audio stream is invalid."""
    try:
        data = json.loads(stdout.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise InvalidAudioError(f"{name}: unreadable ffprobe output") from exc
    if not isinstance(data, dict):
        raise InvalidAudioError(f"{name}: unreadable ffprobe output")
    streams = [s for s in data.get("streams") or [] if isinstance(s, dict)]
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if audio is None:
        raise InvalidAudioError(f"{name}: no audio stream")
    fmt = data.get("format") or {}
    seconds = _seconds(fmt.get("duration"), audio.get("duration"))
    sample_rate, channels = _int(audio.get("sample_rate")), _int(audio.get("channels"))
    if seconds <= 0 or not sample_rate or not channels:
        raise InvalidAudioError(f"{name}: audio stream has no duration or format")
    return AudioInfo(
        duration_ms=round(seconds * 1000),
        codec=str(audio.get("codec_name") or "unknown"),
        format_name=str(fmt.get("format_name") or "unknown"),
        sample_rate=sample_rate,
        channels=channels,
        bit_rate=_int(fmt.get("bit_rate")),
    )


class AudioProcessor(Protocol):
    def inspect(self, path: Path) -> AudioInfo:
        """Validate `path` or raise `InvalidAudioError` (terminal) / `TtsTransientError`."""
        ...

    def normalize(self, source: Path, target: Path, *, speed: float = 1.0) -> AudioInfo:
        """Write the stored MP3 form of `source` to `target` atomically; return its info."""
        ...


class FfmpegAudioProcessor:
    def __init__(self, tools: FfmpegTools, *, timeout: float = _TIMEOUT) -> None:
        self.tools = tools
        self.timeout = timeout

    # ------------------------------------------------------------------ inspection
    def inspect(self, path: Path) -> AudioInfo:
        if not path.is_file():
            raise InvalidAudioError(f"{path.name}: audio file not found")
        if path.stat().st_size == 0:
            raise InvalidAudioError(f"{path.name}: audio file is empty")
        declared = self._probe(path)
        if declared.duration_ms > MAX_INSPECT_MS:
            raise InvalidAudioError(f"{path.name}: audio is too long to be a voice-over")
        pcm = self._decode(path, declared.duration_ms)
        decoded_ms = round(len(pcm) * 1000 / _BYTES_PER_SECOND)
        slack = max(_TRUNCATION_SLACK_MS, int(declared.duration_ms * _TRUNCATION_SLACK_RATIO))
        if decoded_ms < declared.duration_ms - slack:
            raise InvalidAudioError(
                f"{path.name}: audio is truncated (decoded {decoded_ms} ms of "
                f"{declared.duration_ms} ms)"
            )
        if decoded_ms < MIN_AUDIO_MS:
            raise InvalidAudioError(f"{path.name}: audio is too short ({decoded_ms} ms)")
        samples = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2")
        if int(np.abs(samples.astype(np.int32)).max(initial=0)) < _SILENCE_PEAK:
            raise InvalidAudioError(f"{path.name}: audio is silent")
        return AudioInfo(
            duration_ms=decoded_ms,
            codec=declared.codec,
            format_name=declared.format_name,
            sample_rate=declared.sample_rate,
            channels=declared.channels,
            bit_rate=declared.bit_rate,
        )

    def _probe(self, path: Path) -> AudioInfo:
        args = [
            self.tools.ffprobe, "-v", "error", *SAFE_INPUT_ARGS, "-print_format", "json",
            "-show_format", "-show_streams", str(path),
        ]  # fmt: skip
        try:
            stdout = run_tool(args, timeout=self.timeout, paths=(path,))
        except MediaToolTimeoutError as exc:
            raise TtsTransientError(f"{path.name}: ffprobe timed out") from exc
        except MediaCommandError as exc:
            raise InvalidAudioError(f"{path.name}: not readable audio ({exc.output})") from exc
        return parse_audio_probe(stdout, path.name)

    def _decode(self, path: Path, declared_ms: int) -> bytes:
        limit = f"{declared_ms / 1000 + 2:.3f}"
        args = [
            self.tools.ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-xerror",
            *SAFE_INPUT_ARGS, "-i", str(path), "-map", "0:a:0", "-t", limit,
            "-f", "s16le", "-ac", "1", "-ar", str(_DECODE_RATE), "-",
        ]  # fmt: skip
        try:
            return run_tool(args, timeout=self.timeout, paths=(path,))
        except MediaToolTimeoutError as exc:
            raise TtsTransientError(f"{path.name}: decoding timed out") from exc
        except MediaCommandError as exc:
            raise InvalidAudioError(f"{path.name}: audio is corrupt ({exc.output})") from exc

    # ------------------------------------------------------------------ normalization
    def normalize(self, source: Path, target: Path, *, speed: float = 1.0) -> AudioInfo:
        self.inspect(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(f".{target.stem}.{uuid.uuid4().hex}.tmp.mp3")
        args = [
            self.tools.ffmpeg,
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-y",
            *SAFE_INPUT_ARGS,
            "-i",
            str(source),
        ]
        args += ["-map", "0:a:0", "-vn"]
        if abs(speed - 1.0) > 1e-9:
            args += ["-af", f"atempo={speed:.4f}"]
        args += [
            "-ac", "1", "-ar", str(STORED_RATE), "-c:a", "libmp3lame", "-b:a", STORED_BITRATE,
            "-map_metadata", "-1", "-write_id3v2", "0", "-f", "mp3", str(temp),
        ]  # fmt: skip
        try:
            try:
                run_tool(args, timeout=self.timeout, paths=(source, temp))
            except MediaToolTimeoutError as exc:
                raise TtsTransientError(f"{source.name}: encoding timed out") from exc
            except MediaCommandError as exc:
                raise InvalidAudioError(f"{source.name}: cannot encode ({exc.output})") from exc
            info = self.inspect(temp)
            os.replace(temp, target)
            return info
        finally:
            temp.unlink(missing_ok=True)
