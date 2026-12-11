"""Manual upload: the default voice-over provider (no account, no key, no network).

The owner reads or generates the 1-2 lines in Gemini / Google AI Studio, downloads the audio
and uploads it for the draft. This adapter only *accepts* that recording: the file must sit
inside the data root, have an allowed extension, stay under the size cap and pass the media
checks (has an audio stream, decodes completely, audible, not truncated). It never edits or
deletes the upload; `TtsService` normalizes it to MP3, checks the duration budget and stores
it atomically under `tts/<asset id>/`.
"""

from pathlib import Path

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.errors import UnsafePathError
from vian_studio.sources.storage import user_path_to_relative
from vian_studio.speech.audio import AudioProcessor
from vian_studio.speech.protocols import (
    InvalidAudioError,
    TtsRequest,
    TtsResult,
    TtsValidationError,
)

MANUAL_PROVIDER = "manual"
UPLOAD_EXTENSIONS = frozenset({"wav", "mp3", "m4a", "aac", "ogg", "flac", "webm"})


def resolve_upload_path(settings: Settings, path: Path) -> Path:
    """Absolute path of `path` if it lies inside the data root, else `TtsValidationError`."""
    try:
        return resolve_under_data_root(user_path_to_relative(path, settings), settings=settings)
    except UnsafePathError as exc:
        raise TtsValidationError("the uploaded recording must be inside the data root") from exc


class ManualUploadProvider:
    name = MANUAL_PROVIDER

    def __init__(self, settings: Settings, audio: AudioProcessor) -> None:
        self.settings = settings
        self.audio = audio

    def synthesize(self, request: TtsRequest) -> TtsResult:
        if request.source_audio is None:
            raise TtsValidationError(
                "manual voice-over needs an uploaded recording (made in Gemini/AI Studio)"
            )
        path = resolve_upload_path(self.settings, request.source_audio)
        extension = path.suffix.lower().lstrip(".")
        if extension not in UPLOAD_EXTENSIONS:
            raise TtsValidationError(
                f"unsupported recording extension {path.suffix!r}; "
                f"use one of {sorted(UPLOAD_EXTENSIONS)}"
            )
        if not path.is_file():
            raise InvalidAudioError(f"{path.name}: uploaded recording not found")
        size = path.stat().st_size
        if size == 0:
            raise InvalidAudioError(f"{path.name}: uploaded recording is empty")
        if size > self.settings.tts_max_upload_bytes:
            raise TtsValidationError(
                f"{path.name}: recording is too large ({size} bytes; "
                f"limit {self.settings.tts_max_upload_bytes})"
            )
        info = self.audio.inspect(path)
        return TtsResult(
            audio=path.read_bytes(),
            audio_format=extension,
            provider_voice_id=request.voice,
            # A recording is used as made; the requested speed does not re-time it.
            speed_applied=True,
            provider_meta={
                "upload_name": path.name,
                "source_duration_ms": info.duration_ms,
                "source_codec": info.codec,
            },
        )
