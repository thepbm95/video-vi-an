"""Editable, non-secret application settings stored in the `settings` table (Spec §13.6).

Only the keys below can be set through the API, each with its own validation. Secrets (API keys,
the session secret, the PIN) live in the environment / `.env`, are never accepted here and are
never returned. The channel URL override is used by the next `POST /api/sources/sync`; every
other value is read-only configuration. A stored row for any other key (for example the removed
`drafts_per_day`) is ignored.
"""

from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.ai.base import PROVIDER_LABELS, provider_is_experimental, provider_label
from vian_studio.config import Settings
from vian_studio.models import Setting

Normalizer = Callable[[Any], Any]


def _channel_url(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 200:
        raise ValueError("phải là một địa chỉ TikTok https")
    parts = urlsplit(value.strip())
    host = (parts.hostname or "").lower()
    if (
        parts.scheme != "https"
        or parts.username
        or parts.password
        or parts.port
        or host not in {"tiktok.com", "www.tiktok.com"}
        or not parts.path.startswith("/@")
    ):
        raise ValueError("phải có dạng https://www.tiktok.com/@kênh")
    return f"https://{host}{parts.path}".rstrip("/")


def _ai_provider(value: Any) -> str:
    if not isinstance(value, str) or value not in PROVIDER_LABELS:
        raise ValueError("phải là claude, codex hoặc agy")
    return value


EDITABLE: dict[str, Normalizer] = {
    "tiktok_channel_url": _channel_url,
    "ai_provider": _ai_provider,
}
# Only keys the running system actually reads belong here: the channel URL (next sync) and the AI
# provider (read when each job builds its provider, see `ai.factory.settings_with_ai_provider`).
# Pillar weights, the voice-over share and the TTS provider come from the environment only;
# accepting them here would report an override nobody applies.

SECRET_FIELDS = ("gemini_api_key",)


def validate_values(values: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """(normalized values, errors); an error names the key and says why."""
    normalized: dict[str, Any] = {}
    errors: list[dict[str, str]] = []
    for key, value in values.items():
        normalizer = EDITABLE.get(key)
        if normalizer is None:
            errors.append({"key": key, "message": "không phải thiết lập có thể chỉnh sửa"})
            continue
        try:
            normalized[key] = normalizer(value)
        except ValueError as exc:
            errors.append({"key": key, "message": str(exc)})
    return normalized, errors


def stored_overrides(factory: sessionmaker[Session]) -> dict[str, Any]:
    with factory() as session:
        return {
            row.key: row.value
            for row in session.scalars(select(Setting).order_by(Setting.key))
            if row.key in EDITABLE
        }


def effective_channel_url(factory: sessionmaker[Session], settings: Settings) -> str:
    override = stored_overrides(factory).get("tiktok_channel_url")
    return str(override) if override else settings.tiktok_channel_url


def effective_settings(settings: Settings, overrides: dict[str, Any]) -> dict[str, Any]:
    """The non-secret values in force: configuration plus the stored overrides."""
    values: dict[str, Any] = {
        "tiktok_channel_url": settings.tiktok_channel_url,
        "pillar_weight_food_craving": settings.pillar_weight_food_craving,
        "pillar_weight_brand_story": settings.pillar_weight_brand_story,
        "voiceover_draft_share": settings.voiceover_draft_share,
        "tts_provider": settings.tts_provider,
        "ai_provider": settings.ai_provider,
        "claude_provider": settings.claude_provider,
        "render_source_audio": settings.render_source_audio,
        "render_allow_silent": settings.render_allow_silent,
        "render_fps": settings.render_fps,
        "qc_min_duration_ms": settings.qc_min_duration_ms,
        "qc_max_duration_ms": settings.qc_max_duration_ms,
        "upload_max_video_bytes": settings.upload_max_video_bytes,
        "upload_max_music_bytes": settings.upload_max_music_bytes,
        "upload_max_audio_bytes": settings.tts_max_upload_bytes,
    }
    values.update(overrides)
    stored = values.get("ai_provider")
    provider = (
        stored if isinstance(stored, str) and stored in PROVIDER_LABELS else settings.ai_provider
    )
    values["ai_provider"] = provider
    values["ai_provider_label"] = provider_label(provider)
    values["ai_provider_experimental"] = provider_is_experimental(provider)
    return values


def secrets_configured(settings: Settings) -> dict[str, bool]:
    """Which secrets are set (never their values)."""
    return {name: bool(getattr(settings, name).get_secret_value()) for name in SECRET_FIELDS}
