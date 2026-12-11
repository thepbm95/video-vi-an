"""`TtsService.get_or_create`: restrained, cached, atomically stored voice-over (Spec §9.3).

Order of work for one request (nothing is spent before the cheap checks pass):
1. voice-over off (request or `tts_provider=none`)       -> `VoiceoverDisabledError`
2. text rules: 1-2 lines, speed, estimated length <= min(8000 ms, 30% of the video, request cap)
3. provider registered; every dish name verified by the approved menu AND the clip text
4. voice profile exists and is active (approved)
5. cache lookup on `(text, voice, speed, provider)` (+ the recording's hash for uploads)
6. provider call; the audio is verified, normalized to MP3 into a staging file, its real length
   is checked against the same budget, and only then is it renamed to `voiceover.mp3`;
   the `tts_assets` row is inserted last. A failure leaves no file and no row.

Nothing secret is stored: `provider_meta` has the provider name, the voice id and the
adapter's own non-secret metadata.
"""

import hashlib
import json
import os
import shutil
import uuid
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.enums import QcStatus
from vian_studio.intelligence.text import normalize_text, tokens
from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.models import TtsAsset, VoiceProfile
from vian_studio.planning.schemas import (
    MAX_VOICEOVER_LINES,
    MAX_VOICEOVER_MS,
    MAX_VOICEOVER_SHARE,
    VOICEOVER_MS_PER_WORD,
    voiceover_lines,
)
from vian_studio.sources.storage import sha256_file
from vian_studio.speech.audio import AudioProcessor, FfmpegAudioProcessor
from vian_studio.speech.gemini import build_gemini_provider
from vian_studio.speech.grounding import DishGuard
from vian_studio.speech.manual import ManualUploadProvider, resolve_upload_path
from vian_studio.speech.protocols import (
    MAX_SPEED,
    MIN_SPEED,
    InvalidAudioError,
    TtsError,
    TtsProvider,
    TtsProviderUnavailableError,
    TtsRequest,
    TtsResult,
    TtsTransientError,
    TtsValidationError,
    UnverifiedDishNameError,
    VoiceoverDisabledError,
    VoiceProfileError,
)

_CACHE_KEY_VERSION = 1
_MAX_TEXT_CHARS = 300  # same bound as the timeline's voice-over script
_ALLOWED_FORMATS = frozenset({"wav", "mp3", "m4a", "aac", "ogg", "flac", "webm"})
FINAL_NAME = "voiceover.mp3"


def canonical_text(text: str) -> str:
    """NFC, whitespace-collapsed lines joined by newlines; blank lines dropped."""
    lines = (normalize_text(line) for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def tts_cache_key(request: TtsRequest) -> str:
    """Identity of the audio: text, voice, speed, provider (and the recording for uploads)."""
    payload = {
        "v": _CACHE_KEY_VERSION,
        "text": canonical_text(request.text),
        "voice": request.voice,
        "speed": round(request.speed, 3),
        "provider": request.provider,
        "upload": request.source_audio_sha256,
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def duration_limit_ms(request: TtsRequest) -> tuple[int, str]:
    """The binding duration cap and a short name for it (Spec §9.3)."""
    share = round(MAX_VOICEOVER_SHARE * 100)
    caps = [
        (MAX_VOICEOVER_MS, f"{MAX_VOICEOVER_MS} ms hard limit"),
        (
            int(request.video_duration_ms * MAX_VOICEOVER_SHARE),
            f"{share}% of the {request.video_duration_ms} ms video",
        ),
        (request.max_duration_ms, "max_duration_ms of the request"),
    ]
    return min(caps, key=lambda cap: cap[0])


class TtsService:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        providers: Mapping[str, TtsProvider],
        audio: AudioProcessor,
        guard: DishGuard,
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.providers = dict(providers)
        self.audio = audio
        self.guard = guard

    # ------------------------------------------------------------------ public API
    def get_or_create(self, request: TtsRequest) -> TtsAsset:
        if not request.enabled or self.settings.tts_provider == "none":
            raise VoiceoverDisabledError("voice-over is disabled; no provider was called")
        text = canonical_text(request.text)
        limit, limit_name = self._check_rules(request, text)
        provider = self.providers.get(request.provider)
        if provider is None:
            raise TtsProviderUnavailableError(
                f"voice-over provider {request.provider!r} is not available "
                f"(registered: {sorted(self.providers) or 'none'})"
            )
        blocked = self.guard.unverified(text, request.dish_names, request.clip_texts)
        if blocked:
            raise UnverifiedDishNameError(blocked)
        profile_id = self._voice_profile_id(request)
        request = self._with_upload_hash(replace(request, text=text))
        key = tts_cache_key(request)

        cached = self._lookup(profile_id, key)
        if cached is not None:
            if cached.duration_ms > limit:
                raise TtsValidationError(
                    f"cached voice-over lasts {cached.duration_ms} ms, over the limit of "
                    f"{limit} ms ({limit_name})"
                )
            if resolve_under_data_root(cached.audio_path, settings=self.settings).is_file():
                return cached
        asset_id = cached.id if cached is not None else uuid.uuid4()
        return self._create(provider, request, profile_id, asset_id, key, limit, limit_name)

    # ------------------------------------------------------------------ rules
    def _check_rules(self, request: TtsRequest, text: str) -> tuple[int, str]:
        if not text:
            raise TtsValidationError("the voice-over text is empty")
        if len(text) > _MAX_TEXT_CHARS:
            raise TtsValidationError(f"the voice-over text is over {_MAX_TEXT_CHARS} characters")
        lines = voiceover_lines(text)
        if len(lines) > MAX_VOICEOVER_LINES:
            raise TtsValidationError(
                f"voice-over has {len(lines)} lines; at most {MAX_VOICEOVER_LINES} are allowed"
            )
        if not MIN_SPEED <= request.speed <= MAX_SPEED:
            raise TtsValidationError(f"speed must be between {MIN_SPEED} and {MAX_SPEED}")
        if request.video_duration_ms <= 0 or request.max_duration_ms <= 0:
            raise TtsValidationError("video duration and max duration must be positive")
        limit, name = duration_limit_ms(request)
        estimate = round(len(tokens(text)) * VOICEOVER_MS_PER_WORD / request.speed)
        if estimate > limit:
            raise TtsValidationError(
                f"voice-over needs about {estimate} ms to read but at most {limit} ms is "
                f"allowed ({name})"
            )
        return limit, name

    def _voice_profile_id(self, request: TtsRequest) -> uuid.UUID:
        stmt = select(VoiceProfile).where(
            VoiceProfile.provider == request.provider,
            VoiceProfile.provider_voice_id == request.voice,
        )
        with self.factory() as session:
            profile = session.scalars(stmt).first()
            if profile is None:
                raise VoiceProfileError(
                    f"no voice profile {request.voice!r} for provider {request.provider!r}"
                )
            if not profile.active:
                raise VoiceProfileError(f"voice profile {request.voice!r} is not approved")
            return profile.id

    def _with_upload_hash(self, request: TtsRequest) -> TtsRequest:
        if request.source_audio is None:
            return request
        path = resolve_upload_path(self.settings, request.source_audio)
        if not path.is_file():
            return request  # the provider reports the missing upload
        try:
            digest = sha256_file(path)
        except OSError as exc:
            raise TtsTransientError("cannot read the uploaded recording") from exc
        return replace(request, source_audio_sha256=digest)

    # ------------------------------------------------------------------ cache
    def _lookup(self, profile_id: uuid.UUID, key: str) -> TtsAsset | None:
        stmt = select(TtsAsset).where(
            TtsAsset.voice_profile_id == profile_id, TtsAsset.text_hash == key
        )
        with self.factory() as session:
            asset = session.scalars(stmt).first()
            if asset is not None:
                session.expunge(asset)
            return asset

    # ------------------------------------------------------------------ creation
    def _create(
        self,
        provider: TtsProvider,
        request: TtsRequest,
        profile_id: uuid.UUID,
        asset_id: uuid.UUID,
        key: str,
        limit: int,
        limit_name: str,
    ) -> TtsAsset:
        result = self._call(provider, request)
        audio_format = result.audio_format.lower().lstrip(".")
        if not result.audio:
            raise InvalidAudioError("the provider returned no audio")
        if audio_format not in _ALLOWED_FORMATS:
            raise InvalidAudioError(f"the provider returned unsupported audio ({audio_format!r})")

        relative_dir = f"tts/{asset_id}"
        directory = resolve_under_data_root(relative_dir, settings=self.settings)
        created_dir = not directory.exists()
        final = directory / FINAL_NAME
        token = uuid.uuid4().hex
        incoming = directory / f".incoming.{token}.{audio_format}"
        staged = directory / f".staged.{token}.mp3"
        placed = False
        try:
            try:
                directory.mkdir(parents=True, exist_ok=True)
                incoming.write_bytes(result.audio)
                speed = 1.0 if result.speed_applied else request.speed
                info = self.audio.normalize(incoming, staged, speed=speed)
                if info.duration_ms > limit:
                    raise TtsValidationError(
                        f"the generated voice-over lasts {info.duration_ms} ms but at most "
                        f"{limit} ms is allowed ({limit_name})"
                    )
                audio_sha = sha256_file(staged)
                os.replace(staged, final)
                placed = True
            except OSError as exc:
                raise TtsTransientError(
                    f"cannot store the voice-over ({type(exc).__name__})"
                ) from exc
            meta = self._metadata(request, result, key, audio_sha, info.sample_rate, info.channels)
            stored = self._persist(
                asset_id, profile_id, key, f"{relative_dir}/{FINAL_NAME}", info.duration_ms, meta
            )
            if stored.id != asset_id:  # a concurrent run won the unique key: drop our copy
                final.unlink(missing_ok=True)
            return stored
        except BaseException:
            if placed:
                final.unlink(missing_ok=True)
            raise
        finally:
            incoming.unlink(missing_ok=True)
            staged.unlink(missing_ok=True)
            if created_dir and directory.is_dir() and not any(directory.iterdir()):
                shutil.rmtree(directory, ignore_errors=True)

    @staticmethod
    def _call(provider: TtsProvider, request: TtsRequest) -> TtsResult:
        try:
            return provider.synthesize(request)
        except TtsError:
            raise
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise TtsTransientError(f"provider call failed ({type(exc).__name__})") from exc
        except OSError as exc:
            raise TtsTransientError(f"provider I/O failed ({type(exc).__name__})") from exc

    @staticmethod
    def _metadata(
        request: TtsRequest,
        result: TtsResult,
        key: str,
        audio_sha: str,
        sample_rate: int,
        channels: int,
    ) -> dict[str, Any]:
        adapter = json.loads(json.dumps(dict(result.provider_meta), default=str))
        return {
            "provider": request.provider,
            "voice": request.voice,
            "provider_voice_id": result.provider_voice_id,
            "speed": request.speed,
            "speed_applied_by_provider": result.speed_applied,
            "format": "mp3",
            "source_format": result.audio_format,
            "codec": "mp3",
            "sample_rate": sample_rate,
            "channels": channels,
            "audio_sha256": audio_sha,
            "cache_key": key,
            "text": request.text,
            "adapter": adapter,
        }

    def _persist(
        self,
        asset_id: uuid.UUID,
        profile_id: uuid.UUID,
        key: str,
        audio_path: str,
        duration_ms: int,
        meta: dict[str, Any],
    ) -> TtsAsset:
        with self.factory() as session:
            asset = session.get(TtsAsset, asset_id)
            if asset is None:
                asset = TtsAsset(
                    id=asset_id,
                    text_hash=key,
                    voice_profile_id=profile_id,
                    audio_path=audio_path,
                    duration_ms=duration_ms,
                    provider_meta=meta,
                )
                session.add(asset)
            else:  # the row survived but its file was lost: refresh it in place
                asset.audio_path = audio_path
                asset.duration_ms = duration_ms
                asset.provider_meta = meta
                asset.qc_status = QcStatus.PENDING
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                winner = self._lookup(profile_id, key)
                if winner is None:
                    raise
                return winner
            except OperationalError as exc:
                session.rollback()
                if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                    raise TtsTransientError("the database is busy; retry the voice-over") from None
                raise
            session.refresh(asset)
            session.expunge(asset)
            return asset


def build_tts_providers(settings: Settings, audio: AudioProcessor) -> dict[str, TtsProvider]:
    """Providers usable now: manual always; Gemini with a free key."""
    providers: dict[str, TtsProvider] = {"manual": ManualUploadProvider(settings, audio)}
    gemini = build_gemini_provider(settings)
    if gemini is not None:
        providers[gemini.name] = gemini
    return providers


def build_tts_service(settings: Settings, factory: sessionmaker[Session]) -> TtsService:
    audio = FfmpegAudioProcessor(resolve_tools(settings))
    guard = DishGuard(EvidenceResolver(settings, factory), factory)
    return TtsService(settings, factory, build_tts_providers(settings, audio), audio, guard)


def audio_file(settings: Settings, asset: TtsAsset) -> Path:
    """Absolute path of a stored voice-over (always under the data root)."""
    return resolve_under_data_root(asset.audio_path, settings=settings)
