"""Licensed music library: upload, import job, approval with a rights note (Spec §9.3, §13.6)."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select

from vian_studio.api.dependencies import AuditDep, FactoryDep, PrincipalDep, SettingsDep
from vian_studio.api.errors import conflict, not_found
from vian_studio.api.media import media_url
from vian_studio.api.queueing import queue_job
from vian_studio.api.schemas import JobOut
from vian_studio.api.uploads import (
    MUSIC_TYPES,
    locate_upload,
    looks_like_audio,
    relative_to_root,
    store_upload,
)
from vian_studio.domain.enums import JobKind, MusicAssetStatus
from vian_studio.domain.errors import MusicRightsError
from vian_studio.models import MusicAsset
from vian_studio.models.base import utcnow
from vian_studio.rendering.music_jobs import INBOX_MUSIC
from vian_studio.repositories import MusicAssetRepository

router = APIRouter(tags=["music"])
MIN_RIGHTS_CHARS = 3


class UploadOut(BaseModel):
    upload_id: str
    size: int


class MusicOut(BaseModel):
    id: uuid.UUID
    title: str
    duration_ms: int
    status: MusicAssetStatus
    rights_note: str | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    media_url: str


def _rights(value: str) -> str:
    text = " ".join(value.split())
    if len(text) < MIN_RIGHTS_CHARS:
        raise ValueError("cần ghi rõ nguồn gốc / giấy phép sử dụng nhạc")
    return text


class ImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    upload_id: str = Field(min_length=1, max_length=64)
    title: str | None = Field(default=None, max_length=255)
    rights_note: str = Field(max_length=2000)

    @field_validator("rights_note")
    @classmethod
    def _need_rights(cls, value: str) -> str:
        return _rights(value)


class ApproveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rights_note: str = Field(max_length=2000)

    @field_validator("rights_note")
    @classmethod
    def _need_rights(cls, value: str) -> str:
        return _rights(value)


def _out(asset: MusicAsset) -> MusicOut:
    return MusicOut(
        id=asset.id,
        title=asset.title,
        duration_ms=asset.duration_ms,
        status=asset.status,
        rights_note=asset.rights_note,
        approved_by=asset.approved_by,
        approved_at=asset.approved_at,
        media_url=media_url("music", asset.id),
    )


@router.post(
    "/music/uploads",
    response_model=UploadOut,
    status_code=201,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {t: {"schema": {"type": "string", "format": "binary"}} for t in MUSIC_TYPES},
        }
    },
)
async def upload_music(
    request: Request, settings: SettingsDep, audit: AuditDep, who: PrincipalDep
) -> UploadOut:
    """Store a track in the inbox (raw audio body). It becomes a library asset only through
    `POST /api/music`, which needs the licence statement."""
    stored = await store_upload(
        request,
        settings,
        directory=INBOX_MUSIC,
        types=MUSIC_TYPES,
        max_bytes=settings.upload_max_music_bytes,
        sniff=looks_like_audio,
    )
    audit.record(who, "music.upload", "upload", stored.upload_id, {"size": stored.size})
    return UploadOut(upload_id=stored.upload_id, size=stored.size)


@router.post("/music", response_model=JobOut, status_code=202)
def import_music(
    body: ImportIn, settings: SettingsDep, factory: FactoryDep, audit: AuditDep, who: PrincipalDep
) -> JobOut:
    """Queue the import of an uploaded track under the signed-in reviewer's licence statement."""
    path = locate_upload(settings, INBOX_MUSIC, body.upload_id, MUSIC_TYPES)
    if path is None:
        raise not_found("tệp nhạc đã tải lên")
    payload = {
        "upload": relative_to_root(settings, path),
        "title": body.title,
        "rights_note": body.rights_note,
        "approved_by": str(who.user_id),
    }
    return queue_job(
        factory,
        audit,
        who,
        action="music.import",
        kind=JobKind.MUSIC_IMPORT,
        payload=payload,
        dedupe_key=f"music_import:{body.upload_id}",
        subject_type="upload",
        subject_id=body.upload_id,
        details={"title": body.title, "rights_note": body.rights_note},
    )


@router.get("/music", response_model=list[MusicOut])
def list_music(
    factory: FactoryDep,
    status: MusicAssetStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[MusicOut]:
    stmt = select(MusicAsset)
    if status is not None:
        stmt = stmt.where(MusicAsset.status == status)
    with factory() as session:
        rows = session.scalars(
            stmt.order_by(MusicAsset.created_at.desc(), MusicAsset.id).limit(limit)
        )
        return [_out(row) for row in rows]


@router.post("/music/{music_id}/approve", response_model=MusicOut)
def approve_music(
    music_id: uuid.UUID, body: ApproveIn, factory: FactoryDep, audit: AuditDep, who: PrincipalDep
) -> MusicOut:
    """Activate a pending or retired track: a rights note and the reviewer are required."""
    with factory() as session:
        repo = MusicAssetRepository(session)
        asset = repo.get(music_id)
        if asset is None:
            raise not_found("bản nhạc")
        if asset.status is MusicAssetStatus.ACTIVE:
            raise conflict("music_active", "Bản nhạc này đã được duyệt.")
        asset.rights_note = body.rights_note
        asset.approved_by = str(who.user_id)
        asset.approved_at = utcnow()
        try:
            repo.update_status(music_id, MusicAssetStatus.ACTIVE)
        except MusicRightsError as exc:
            raise conflict("music_rights", str(exc)) from exc
        audit.record(
            who,
            "music.approve",
            "music",
            music_id,
            {"rights_note": body.rights_note, "title": asset.title},
            session=session,
        )
        session.commit()
        session.refresh(asset)
        return _out(asset)


@router.post("/music/{music_id}/retire", response_model=MusicOut)
def retire_music(
    music_id: uuid.UUID, factory: FactoryDep, audit: AuditDep, who: PrincipalDep
) -> MusicOut:
    with factory() as session:
        repo = MusicAssetRepository(session)
        asset = repo.get(music_id)
        if asset is None:
            raise not_found("bản nhạc")
        repo.update_status(music_id, MusicAssetStatus.RETIRED)
        audit.record(
            who, "music.retire", "music", music_id, {"title": asset.title}, session=session
        )
        session.commit()
        session.refresh(asset)
        return _out(asset)
