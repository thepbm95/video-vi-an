"""Voice-over interfaces, value types and the error taxonomy (Spec §9.3, §15).

A `TtsProvider` turns a short script into audio bytes. It never touches the database, the
data root layout or the cache: `TtsService` validates the request first, calls the provider,
verifies and normalizes what came back and only then makes it an asset.

Errors are classified for the job runner: `TtsRetryableError` is a `RetryableJobError` (a
timeout, a rate limit, a queued answer) and everything else derives from `TtsTerminalError`,
a `JobError` that is never retried. Messages must never carry a key, a signed URL or a
full path.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from vian_studio.domain.errors import VianError
from vian_studio.domain.menu_messages import MENU_MISSING_MESSAGE
from vian_studio.jobs.schemas import JobError, RetryableJobError

# Spec §9.3: the hard voice-over budget, shared with the planning validator.
from vian_studio.planning.schemas import MAX_VOICEOVER_MS

MIN_SPEED = 0.5
MAX_SPEED = 1.5


class TtsError(VianError):
    """Base class of every voice-over error."""


class TtsTerminalError(TtsError, JobError):
    """Retrying cannot help: the request, the audio or the configuration must change."""


class TtsRetryableError(TtsError, RetryableJobError):
    """Transient: the same request may succeed later."""


class VoiceoverDisabledError(TtsTerminalError):
    """Voice-over is off (request or settings); no provider was called."""


class TtsValidationError(TtsTerminalError):
    """The request breaks a voice-over rule (lines, duration budget, speed, upload path...)."""


class UnverifiedDishNameError(TtsValidationError):
    """The script names a dish that is not verified by the approved menu and the clip text."""

    def __init__(self, names: tuple[str, ...], detail: str = "") -> None:
        self.names = names
        listed = ", ".join(repr(name) for name in names)
        super().__init__(
            f"dish name(s) {listed} are not verified against the approved menu and the clip "
            f"text; omit the name or have a person approve it{detail}"
        )


class BrandMenuMissingError(TtsValidationError):
    """No approved menu with dishes exists, so a dish name could not be told from any word."""

    def __init__(self) -> None:
        super().__init__(MENU_MISSING_MESSAGE)


class VoiceProfileError(TtsTerminalError):
    """The voice profile is unknown, inactive, or lacks an approved sample."""


class TtsProviderUnavailableError(TtsTerminalError):
    """The provider is not registered (not configured, no key)."""


class TtsProviderError(TtsTerminalError):
    """The provider refused the request or answered with something unusable."""


class InvalidAudioError(TtsTerminalError):
    """Audio is empty, silent, undecodable or truncated; it never becomes an asset."""


class TtsTransientError(TtsRetryableError):
    """Timeout, connection failure, rate limit or a 5xx from the provider."""


class TtsQueuedError(TtsRetryableError):
    """The provider accepted the job but the audio is not ready yet."""


@dataclass(frozen=True)
class TtsRequest:
    """One voice-over to produce. `(text, voice, speed, provider)` is the cache identity.

    `video_duration_ms` is the length of the video the voice-over belongs to (30% rule).
    `clip_texts` are the transcript/OCR texts of the clips actually shown, one per clip: a dish
    name is only allowed when one of them verifies it. `dish_names` are the dishes the plan
    declared (its `dish_name` claims). `source_audio` is the uploaded recording (manual
    provider); `source_audio_sha256` is filled in by the service.
    """

    text: str
    provider: str
    voice: str
    video_duration_ms: int
    speed: float = 1.0
    enabled: bool = True
    max_duration_ms: int = MAX_VOICEOVER_MS
    clip_texts: tuple[str, ...] = ()
    dish_names: tuple[str, ...] = ()
    source_audio: Path | None = None
    source_audio_sha256: str | None = None


@dataclass(frozen=True)
class TtsResult:
    """What a provider hands back: raw audio (not yet trusted) and non-secret metadata."""

    audio: bytes
    audio_format: str  # file extension of `audio`: "wav", "mp3", ...
    provider_voice_id: str
    # True when the provider already honoured `request.speed` (or speed is meaningless, as
    # for a recording); otherwise the normalizer re-times the audio.
    speed_applied: bool = False
    provider_meta: Mapping[str, Any] = field(default_factory=dict)


class TtsProvider(Protocol):
    name: str

    def synthesize(self, request: TtsRequest) -> TtsResult: ...
