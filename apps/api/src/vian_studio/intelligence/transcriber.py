"""Faster-Whisper transcription with word timestamps and VAD (Spec §8.3 step 6).

`faster-whisper` is in the optional `ml` extra and imported only when the adapter is built.
Model, device, compute type, beam size and the VAD flag all come from `Settings`.
"""

from importlib import import_module
from pathlib import Path
from typing import Any

from vian_studio.config import Settings
from vian_studio.intelligence.protocols import (
    Transcriber,
    Transcript,
    TranscriptSegment,
    TranscriptWord,
    require_package,
)
from vian_studio.intelligence.text import normalize_text


def _ms(seconds: float | None) -> int:
    return max(0, round((seconds or 0.0) * 1000))


class FasterWhisperTranscriber:
    def __init__(
        self,
        *,
        model: str,
        device: str = "auto",
        compute_type: str = "int8",
        vad_filter: bool = True,
        beam_size: int = 5,
    ) -> None:
        whisper: Any = require_package("faster_whisper", "faster-whisper", import_module)
        self.model_id = f"faster-whisper/{model}"
        self.vad_filter = vad_filter
        self.beam_size = beam_size
        self._model = whisper.WhisperModel(model, device=device, compute_type=compute_type)

    def transcribe(self, audio: Path, language: str = "vi") -> Transcript:
        segments, info = self._model.transcribe(
            str(audio),
            language=language,
            word_timestamps=True,
            vad_filter=self.vad_filter,
            beam_size=self.beam_size,
        )
        result: list[TranscriptSegment] = []
        for segment in segments:  # a generator: decoding happens here
            words = tuple(
                TranscriptWord(
                    start_ms=_ms(word.start),
                    end_ms=max(_ms(word.end), _ms(word.start)),
                    text=normalize_text(word.word),
                    probability=float(word.probability),
                )
                for word in (segment.words or [])
                if normalize_text(word.word)
            )
            result.append(
                TranscriptSegment(
                    start_ms=_ms(segment.start),
                    end_ms=_ms(segment.end),
                    text=normalize_text(segment.text),
                    words=words,
                )
            )
        return Transcript(
            language=str(getattr(info, "language", None) or language),
            model=self.model_id,
            segments=tuple(result),
        )


def build_transcriber(settings: Settings) -> Transcriber | None:
    if settings.transcriber_provider == "none":
        return None
    return FasterWhisperTranscriber(
        model=settings.whisper_model,
        device=settings.whisper_device,
        compute_type=settings.whisper_compute_type,
        vad_filter=settings.whisper_vad_filter,
        beam_size=settings.whisper_beam_size,
    )
