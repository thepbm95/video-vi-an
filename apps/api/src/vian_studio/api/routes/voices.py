"""Voice profiles, listening samples and the manual voice-over recording of a draft (Spec §9.3)."""

import uuid
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from vian_studio.api.dependencies import AuditDep, FactoryDep, PrincipalDep, SettingsDep
from vian_studio.api.errors import conflict, not_found
from vian_studio.api.media import media_url
from vian_studio.api.queueing import queue_job
from vian_studio.api.routes.music import UploadOut
from vian_studio.api.schemas import JobOut
from vian_studio.api.uploads import AUDIO_TYPES, looks_like_audio, store_upload
from vian_studio.domain.enums import JobKind
from vian_studio.models import Timeline, VoiceProfile
from vian_studio.speech.audio import AudioInfo
from vian_studio.speech.jobs import INBOX_VOICE
from vian_studio.speech.protocols import VoiceProfileError
from vian_studio.speech.voices import VoiceCatalog

router = APIRouter(tags=["voices"])


class VoiceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["manual", "gemini"]
    voice: str = Field(min_length=1, max_length=128)
    display_name: str = Field(min_length=1, max_length=120)
    language: str = Field(default="vi", min_length=2, max_length=16)


class VoiceOut(BaseModel):
    id: uuid.UUID
    provider: str
    voice: str
    display_name: str
    language: str
    active: bool
    has_sample: bool
    sample_url: str | None = None


class _AudioInTheWorker:
    """Registering and activating voices never touches audio; samples are processed by the
    `voice_sample` job. This stand-in makes any accidental use in a request fail loudly."""

    def inspect(self, path: Path) -> AudioInfo:
        raise RuntimeError("audio is processed by the worker, not in a request")

    def normalize(self, source: Path, target: Path, *, speed: float = 1.0) -> AudioInfo:
        raise RuntimeError("audio is processed by the worker, not in a request")


def _catalog(settings: SettingsDep, factory: FactoryDep) -> VoiceCatalog:
    return VoiceCatalog(settings, factory, _AudioInTheWorker())


def _out(profile: VoiceProfile) -> VoiceOut:
    has_sample = bool(profile.approved_sample_path)
    return VoiceOut(
        id=profile.id,
        provider=profile.provider,
        voice=profile.provider_voice_id,
        display_name=profile.display_name,
        language=profile.language,
        active=profile.active,
        has_sample=has_sample,
        sample_url=media_url("sample", profile.id) if has_sample else None,
    )


@router.get("/voices", response_model=list[VoiceOut])
def list_voices(factory: FactoryDep) -> list[VoiceOut]:
    with factory() as session:
        rows = session.scalars(
            select(VoiceProfile).order_by(VoiceProfile.display_name, VoiceProfile.id)
        )
        return [_out(row) for row in rows]


@router.get("/voices/samples", response_model=list[VoiceOut])
def list_voice_samples(factory: FactoryDep) -> list[VoiceOut]:
    """Active voices that have a listening sample (what staff pick from)."""
    with factory() as session:
        rows = session.scalars(
            select(VoiceProfile)
            .where(VoiceProfile.active.is_(True), VoiceProfile.approved_sample_path.is_not(None))
            .order_by(VoiceProfile.display_name, VoiceProfile.id)
        )
        return [_out(row) for row in rows]


@router.post("/voices", response_model=VoiceOut)
def register_voice(
    body: VoiceIn, settings: SettingsDep, factory: FactoryDep, audit: AuditDep, who: PrincipalDep
) -> VoiceOut:
    """Get or create the (inactive) profile of a provider voice preset. No voice cloning."""
    profile = _catalog(settings, factory).register(
        body.provider,
        body.voice,
        body.display_name,
        body.language,
        on_commit=lambda session, p: audit.record(
            who,
            "voice.register",
            "voice",
            p.id,
            {"provider": body.provider, "voice": body.voice},
            session=session,
        ),
    )
    return _out(profile)


def _require(factory: FactoryDep, profile_id: uuid.UUID) -> None:
    with factory() as session:
        if session.get(VoiceProfile, profile_id) is None:
            raise not_found("giọng đọc")


@router.post(
    "/voices/{profile_id}/sample",
    response_model=JobOut,
    status_code=202,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {t: {"schema": {"type": "string", "format": "binary"}} for t in AUDIO_TYPES},
        }
    },
)
async def upload_voice_sample(
    profile_id: uuid.UUID,
    request: Request,
    settings: SettingsDep,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> JobOut:
    """Upload the provider's own sample of this voice (raw audio body); the worker normalizes
    it and the voice must be activated again afterwards."""
    _require(factory, profile_id)
    stored = await store_upload(
        request,
        settings,
        directory=INBOX_VOICE,
        types=AUDIO_TYPES,
        max_bytes=settings.tts_max_upload_bytes,
        sniff=looks_like_audio,
    )
    return queue_job(
        factory,
        audit,
        who,
        action="voice.sample_upload",
        kind=JobKind.VOICE_SAMPLE,
        payload={"profile_id": str(profile_id), "upload": stored.relative},
        dedupe_key=f"voice_sample:{profile_id}",
        subject_type="voice",
        subject_id=profile_id,
        details={"size": stored.size},
    )


@router.post("/voices/{profile_id}/activate", response_model=VoiceOut)
def activate_voice(
    profile_id: uuid.UUID,
    settings: SettingsDep,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> VoiceOut:
    _require(factory, profile_id)
    try:
        profile = _catalog(settings, factory).activate(
            profile_id,
            approved_by=str(who.user_id),
            on_commit=lambda session, p: audit.record(
                who,
                "voice.activate",
                "voice",
                p.id,
                {"voice": p.provider_voice_id},
                session=session,
            ),
        )
    except VoiceProfileError as exc:
        raise conflict("voice_not_ready", str(exc)) from exc
    return _out(profile)


@router.post("/voices/{profile_id}/deactivate", response_model=VoiceOut)
def deactivate_voice(
    profile_id: uuid.UUID,
    settings: SettingsDep,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> VoiceOut:
    _require(factory, profile_id)
    profile = _catalog(settings, factory).deactivate(
        profile_id,
        on_commit=lambda session, p: audit.record(
            who, "voice.deactivate", "voice", p.id, {"voice": p.provider_voice_id}, session=session
        ),
    )
    return _out(profile)


@router.post(
    "/timelines/{timeline_id}/voiceover",
    response_model=UploadOut,
    status_code=201,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {t: {"schema": {"type": "string", "format": "binary"}} for t in AUDIO_TYPES},
        }
    },
)
async def upload_voiceover(
    timeline_id: uuid.UUID,
    request: Request,
    settings: SettingsDep,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> UploadOut:
    """Upload the voice-over recording of a draft (manual provider; raw audio body). Render it
    with `POST /api/scripts/{id}/render`, which picks the recording by id."""
    with factory() as session:
        timeline = session.get(Timeline, timeline_id)
        if timeline is None:
            raise not_found("bản nháp")
        data = timeline.data if isinstance(timeline.data, dict) else {}
        voiceover = ((data.get("tracks") or {}).get("audio") or {}).get("voiceover") or {}
    if not voiceover.get("enabled"):
        raise conflict("voiceover_not_planned", "Bản nháp này không có lời đọc.")
    stored = await store_upload(
        request,
        settings,
        directory=f"inbox/voiceover/{timeline_id}",
        types=AUDIO_TYPES,
        max_bytes=settings.tts_max_upload_bytes,
        sniff=looks_like_audio,
    )
    audit.record(
        who,
        "voiceover.upload",
        "timeline",
        timeline_id,
        {"size": stored.size, "upload_id": stored.upload_id},
    )
    return UploadOut(upload_id=stored.upload_id, size=stored.size)
