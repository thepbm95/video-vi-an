"""Deterministic TTS stand-ins: no network, no paid key, and (for the fakes) no FFmpeg.

- `FakeTtsProvider` answers `synthesize` with `fake_audio(duration_ms)` bytes and counts calls.
- `FakeAudioProcessor` is an `AudioProcessor` that understands only `fake_audio` bytes, so unit
  tests of the service need no media tools. Anything else is "invalid audio".
- `make_wav` writes a real sine WAV (stdlib `wave`) for tests that use the real FFmpeg toolkit.
- `ScriptedTranscriber` is a `Transcriber` returning chosen words with chosen probabilities.
"""

import io
import math
import struct
import wave
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from vian_studio.intelligence.protocols import (
    Transcript,
    TranscriptSegment,
    TranscriptWord,
)
from vian_studio.speech.audio import AudioInfo
from vian_studio.speech.protocols import InvalidAudioError, TtsRequest, TtsResult

_MAGIC = b"FAKEAUDIO:"


def fake_audio(duration_ms: int) -> bytes:
    return _MAGIC + str(duration_ms).encode("ascii")


def make_wav_bytes(
    duration_ms: int, *, sample_rate: int = 24_000, frequency: float = 440.0, amplitude: float = 0.4
) -> bytes:
    frames = sample_rate * duration_ms // 1000
    samples = (
        int(amplitude * 32767 * math.sin(2 * math.pi * frequency * i / sample_rate))
        for i in range(frames)
    )
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(b"".join(struct.pack("<h", s) for s in samples))
    return buffer.getvalue()


def make_wav(path: Path, duration_ms: int, **kwargs: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(make_wav_bytes(duration_ms, **kwargs))
    return path


class FakeTtsProvider:
    """Counts calls; `duration_ms` may be an int or a callable of the request."""

    def __init__(
        self,
        name: str = "fake",
        *,
        duration_ms: int | Callable[[TtsRequest], int] = 3_000,
        audio: bytes | None = None,
        error: BaseException | None = None,
        speed_applied: bool = False,
    ) -> None:
        self.name = name
        self.duration_ms = duration_ms
        self.audio = audio
        self.error = error
        self.speed_applied = speed_applied
        self.requests: list[TtsRequest] = []

    @property
    def calls(self) -> int:
        return len(self.requests)

    def synthesize(self, request: TtsRequest) -> TtsResult:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        if self.audio is not None:
            data = self.audio
        else:
            ms = self.duration_ms(request) if callable(self.duration_ms) else self.duration_ms
            data = fake_audio(ms)
        return TtsResult(
            audio=data,
            audio_format="wav",
            provider_voice_id=request.voice,
            speed_applied=self.speed_applied,
            provider_meta={"fake": True},
        )


class FakeAudioProcessor:
    """`AudioProcessor` for `fake_audio` bytes. `normalize` writes `fake_audio(ms / speed)`."""

    def __init__(self, *, fail_normalize: BaseException | None = None) -> None:
        self.fail_normalize = fail_normalize
        self.inspected: list[Path] = []
        self.normalized: list[tuple[Path, Path, float]] = []

    def inspect(self, path: Path) -> AudioInfo:
        self.inspected.append(path)
        data = path.read_bytes() if path.is_file() else b""
        if not data.startswith(_MAGIC):
            raise InvalidAudioError(f"{path.name}: not decodable audio")
        ms = int(data[len(_MAGIC) :].decode("ascii"))
        if ms <= 0:
            raise InvalidAudioError(f"{path.name}: empty audio")
        return AudioInfo(
            duration_ms=ms,
            codec="fake",
            format_name="fake",
            sample_rate=24_000,
            channels=1,
            bit_rate=None,
        )

    def normalize(self, source: Path, target: Path, *, speed: float = 1.0) -> AudioInfo:
        self.normalized.append((source, target, speed))
        info = self.inspect(source)
        target.write_bytes(b"partial")  # a half-written file must never survive a failure
        if self.fail_normalize is not None:
            raise self.fail_normalize
        target.write_bytes(fake_audio(round(info.duration_ms / speed)))
        return self.inspect(target)


class ScriptedTranscriber:
    """Returns `words` (text, probability) laid out 300 ms apart for any audio file."""

    model_id = "scripted-whisper"

    def __init__(self, words: Sequence[tuple[str, float]], *, language: str = "vi") -> None:
        self.words = list(words)
        self.language = language
        self.calls: list[Path] = []

    def transcribe(self, audio: Path, language: str = "vi") -> Transcript:
        self.calls.append(audio)
        parts = tuple(
            TranscriptWord(i * 300, i * 300 + 280, text, probability)
            for i, (text, probability) in enumerate(self.words)
        )
        segments = (
            (
                TranscriptSegment(
                    parts[0].start_ms, parts[-1].end_ms, " ".join(w.text for w in parts), parts
                ),
            )
            if parts
            else ()
        )
        return Transcript(language=language, model=self.model_id, segments=segments)
