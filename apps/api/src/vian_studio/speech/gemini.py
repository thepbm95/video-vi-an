"""Optional Gemini (Google AI Studio free key) text-to-speech adapter.

Registered only when `VIAN_GEMINI_API_KEY` is set; the app is fully usable without it. The key
comes from `Settings` (a `SecretStr`), travels only in the `x-goog-api-key` header and is never
stored, logged, put in a URL, an error message, `provider_meta` or a repr.

Gemini returns base64 raw PCM (`audio/L16;codec=pcm;rate=24000`); it is wrapped into a WAV
container here and the service normalizes it to MP3. The model has no speed control, so
`speed_applied` is False and the normalizer re-times the audio.

Errors: timeouts, connection failures, HTTP 429 and 5xx are retryable; 202 means "accepted but
not ready" (queued, retryable); every other failure is terminal.
"""

import base64
import binascii
import io
import re
import wave
from typing import Any

import httpx
from pydantic import SecretStr

from vian_studio.config import Settings
from vian_studio.speech.protocols import (
    TtsProviderError,
    TtsQueuedError,
    TtsRequest,
    TtsResult,
    TtsTransientError,
)

_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
_PCM_MIMES = ("audio/l16", "audio/pcm")
_PASS_THROUGH = {
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/ogg": "ogg",
}
_DEFAULT_RATE = 24_000
# Remote error text is untrusted: besides our own key, scrub anything shaped like one.
_SECRET_PATTERNS = (
    re.compile(r"(?i)((?:api[_-]?)?key=)[^&\s\"']+"),
    re.compile(r"(?i)(x-goog-api-key\W+)[^\s\"',}]+"),
    re.compile(r"()AIza[0-9A-Za-z_-]{20,}"),
)
_MAX_ERROR_CHARS = 200


class GeminiTtsProvider:
    name = "gemini"
    DEFAULT_MODEL = "gemini-2.5-flash-preview-tts"

    def __init__(
        self,
        api_key: SecretStr,
        *,
        model: str = DEFAULT_MODEL,
        timeout: float = 60.0,
        client: httpx.Client | None = None,
    ) -> None:
        key = api_key.get_secret_value().strip()
        if not key:
            raise TtsProviderError("the Gemini adapter needs an API key")
        self._key = key
        self.model = model
        self._timeout = timeout
        self._client = client or httpx.Client(timeout=timeout)

    def __repr__(self) -> str:
        return f"GeminiTtsProvider(model={self.model!r})"

    def close(self) -> None:
        self._client.close()

    # ------------------------------------------------------------------ synthesis
    def synthesize(self, request: TtsRequest) -> TtsResult:
        body = {
            "contents": [{"parts": [{"text": request.text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": request.voice}}
                },
            },
        }
        response = self._post(f"{_BASE_URL}/models/{self.model}:generateContent", body)
        self._raise_for_status(response)
        data = self._json(response)
        encoded, mime = self._inline_audio(data)
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise TtsProviderError("Gemini returned audio that is not valid base64") from exc
        if not raw:
            raise TtsProviderError("Gemini returned empty audio")
        audio, audio_format, rate = self._container(raw, mime)
        meta: dict[str, Any] = {"model": self.model, "mime_type": mime}
        if rate is not None:
            meta["sample_rate"] = rate
        return TtsResult(
            audio=audio,
            audio_format=audio_format,
            provider_voice_id=request.voice,
            speed_applied=False,
            provider_meta=meta,
        )

    def _post(self, url: str, body: dict[str, Any]) -> httpx.Response:
        failure: str | None = None
        try:
            return self._client.post(
                url,
                json=body,
                headers={"x-goog-api-key": self._key},
                timeout=self._timeout,
            )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            failure = type(exc).__name__
        # Raised outside the handler so the original exception (whose text can quote the URL
        # or headers) is neither the cause nor the context of what callers and logs see.
        raise TtsTransientError(f"Gemini request failed ({failure})")

    def _raise_for_status(self, response: httpx.Response) -> None:
        status = response.status_code
        if status == 200:
            return
        if status == 202:
            raise TtsQueuedError("Gemini accepted the request but the audio is not ready")
        if status == 429 or status >= 500:
            raise TtsTransientError(f"Gemini is busy or unavailable (HTTP {status})")
        raise TtsProviderError(
            f"Gemini rejected the request (HTTP {status}): {self._reason(response)}"
        )

    def _reason(self, response: httpx.Response) -> str:
        try:
            payload = response.json()
            message = str(payload["error"]["message"])
        except (ValueError, KeyError, TypeError):
            return "no details"
        message = message.replace(self._key, "[redacted]")
        for pattern in _SECRET_PATTERNS:
            message = pattern.sub(r"\g<1>[redacted]", message)
        return message[:_MAX_ERROR_CHARS]

    @staticmethod
    def _json(response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError as exc:
            raise TtsProviderError("Gemini returned an unreadable response") from exc
        if not isinstance(data, dict):
            raise TtsProviderError("Gemini returned an unexpected response")
        return data

    @staticmethod
    def _inline_audio(data: dict[str, Any]) -> tuple[str, str]:
        candidates = data.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            block = (data.get("promptFeedback") or {}).get("blockReason")
            detail = f" (blocked: {block})" if isinstance(block, str) else ""
            raise TtsProviderError(f"Gemini returned no audio{detail}")
        first = candidates[0] if isinstance(candidates[0], dict) else {}
        parts = (first.get("content") or {}).get("parts") or []
        for part in parts:
            inline = part.get("inlineData") if isinstance(part, dict) else None
            if isinstance(inline, dict) and isinstance(inline.get("data"), str):
                mime = inline.get("mimeType")
                return inline["data"], mime if isinstance(mime, str) else "audio/L16"
        reason = first.get("finishReason")
        detail = f" (finish reason: {reason})" if isinstance(reason, str) else ""
        raise TtsProviderError(f"Gemini returned no audio{detail}")

    @staticmethod
    def _container(raw: bytes, mime: str) -> tuple[bytes, str, int | None]:
        base, _, params = mime.partition(";")
        base = base.strip().lower()
        if base in _PCM_MIMES:
            rate = _DEFAULT_RATE
            for param in params.split(";"):
                name, _, value = param.partition("=")
                if name.strip().lower() == "rate":
                    try:
                        rate = int(value.strip())
                    except ValueError as exc:
                        raise TtsProviderError("Gemini returned an unreadable sample rate") from exc
            if len(raw) % 2:
                raise TtsProviderError("Gemini returned truncated PCM audio")
            buffer = io.BytesIO()
            with wave.open(buffer, "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(rate)
                handle.writeframes(raw)
            return buffer.getvalue(), "wav", rate
        if base in _PASS_THROUGH:
            return raw, _PASS_THROUGH[base], None
        raise TtsProviderError(f"Gemini returned unsupported audio ({base or 'unknown'})")


def build_gemini_provider(settings: Settings) -> GeminiTtsProvider | None:
    """The adapter when a key is configured, else None (the provider is simply not offered)."""
    key = settings.gemini_api_key
    if not key.get_secret_value().strip():
        return None
    return GeminiTtsProvider(
        key, model=settings.gemini_tts_model, timeout=settings.gemini_timeout_s
    )
