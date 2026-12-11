"""Sources: channel sync, video upload, listing, analysis and scene search (Spec §16)."""

import uuid
from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from sqlalchemy import func, or_, select

from vian_studio.api.app_settings import effective_channel_url
from vian_studio.api.dependencies import (
    AuditDep,
    FactoryDep,
    PrincipalDep,
    SceneSearchDep,
    SettingsDep,
)
from vian_studio.api.errors import ApiError, conflict, not_found
from vian_studio.api.media import media_url
from vian_studio.api.queueing import queue_job
from vian_studio.api.schemas import JobOut
from vian_studio.api.uploads import VIDEO_TYPES, looks_like_video, store_upload
from vian_studio.db import search_fold, search_folded
from vian_studio.domain.enums import JobKind, SourceStatus
from vian_studio.intelligence.eligibility import READY_SOURCE_STATUSES
from vian_studio.models import Scene, SourceVideo
from vian_studio.models.base import utcnow
from vian_studio.intelligence.scene_search import SceneFilters
from vian_studio.sources.jobs import INBOX_VIDEO

router = APIRouter(tags=["sources"])

ANALYZABLE = frozenset(
    {SourceStatus.DOWNLOADED, SourceStatus.INDEXED, SourceStatus.ELIGIBLE, SourceStatus.FAILED}
)


class SourceOut(BaseModel):
    id: uuid.UUID
    platform: str
    platform_video_id: str | None = None
    url: str | None = None
    caption: str | None = None
    published_at: datetime | None = None
    duration_ms: int | None = None
    source_quality: str
    import_status: SourceStatus
    last_error: str | None = None
    scene_count: int = 0
    media_url: str | None = None
    # First keyframe of the clip's first scene (the clip picker shows it).
    thumbnail_url: str | None = None
    created_at: datetime


class SceneOut(BaseModel):
    id: uuid.UUID
    start_ms: int
    end_ms: int
    transcript: str | None = None
    crop_safe: bool | None = None
    blocked: bool = False
    keyframe_urls: list[str]


class SourceDetail(SourceOut):
    scenes: list[SceneOut]


class SourcePage(BaseModel):
    items: list[SourceOut]
    total: int
    limit: int
    offset: int


class SceneHitOut(BaseModel):
    scene_id: uuid.UUID
    source_id: uuid.UUID
    start_ms: int
    end_ms: int
    transcript: str | None = None
    score: float
    similarity: float
    lexical: float
    quality: float
    recent_uses: int
    keyframe_urls: list[str]


def _source_out(row: SourceVideo, scene_count: int, thumbnail_url: str | None = None) -> SourceOut:
    return SourceOut(
        id=row.id,
        platform=row.platform.value,
        platform_video_id=row.platform_video_id,
        url=row.url,
        caption=row.caption,
        published_at=row.published_at,
        duration_ms=row.duration_ms,
        source_quality=row.source_quality.value,
        import_status=row.import_status,
        last_error=row.last_error,
        scene_count=scene_count,
        media_url=media_url("source", row.id) if row.file_path else None,
        thumbnail_url=thumbnail_url,
        created_at=row.created_at,
    )


def _thumbnails(session: Any, source_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """First keyframe of each clip's first scene that has one."""
    if not source_ids:
        return {}
    rows = session.execute(
        select(Scene.source_video_id, Scene.id, Scene.keyframes)
        .where(Scene.source_video_id.in_(source_ids))
        .order_by(Scene.source_video_id, Scene.start_ms)
    )
    found: dict[uuid.UUID, str] = {}
    for source_id, scene_id, keyframes in rows:
        if source_id not in found and keyframes:
            found[source_id] = media_url("keyframe", scene_id, 1)
    return found


def _like(text: str) -> str:
    """A LIKE pattern that finds `text` literally (no wildcards from the typed text)."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


@router.post("/sources/sync", response_model=JobOut, status_code=202)
def sync_sources(
    factory: FactoryDep, settings: SettingsDep, audit: AuditDep, who: PrincipalDep
) -> JobOut:
    """Queue a scan of the configured channel (the URL never comes from the request)."""
    url = effective_channel_url(factory, settings)
    return queue_job(
        factory,
        audit,
        who,
        action="source.sync",
        kind=JobKind.SOURCE_SYNC,
        payload={"channel_url": url},
        dedupe_key=f"source_sync:{url}",
        subject_type="channel",
        subject_id=None,
        details={"channel_url": url},
    )


@router.post(
    "/sources/import",
    response_model=JobOut,
    status_code=202,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {t: {"schema": {"type": "string", "format": "binary"}} for t in VIDEO_TYPES},
        }
    },
)
async def import_source(
    request: Request,
    factory: FactoryDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
    caption: Annotated[str | None, Query(max_length=2000)] = None,
    published_at: datetime | None = None,
    duration_ms: Annotated[int | None, Query(ge=0)] = None,
) -> JobOut:
    """Upload an original video as the raw request body (`Content-Type: video/mp4`...). It is
    stored under a generated name; the worker imports, hashes and de-duplicates it."""
    stored = await store_upload(
        request,
        settings,
        directory=INBOX_VIDEO,
        types=VIDEO_TYPES,
        max_bytes=settings.upload_max_video_bytes,
        sniff=looks_like_video,
    )
    payload: dict[str, Any] = {"upload": stored.relative}
    if caption:
        payload["caption"] = caption
    if published_at:
        payload["published_at"] = published_at.isoformat()
    if duration_ms is not None:
        payload["duration_ms"] = duration_ms
    return queue_job(
        factory,
        audit,
        who,
        action="source.import",
        kind=JobKind.SOURCE_IMPORT,
        payload=payload,
        dedupe_key=f"source_import:{stored.upload_id}",
        subject_type="upload",
        subject_id=stored.upload_id,
        details={"size": stored.size, "caption": caption},
    )


@router.get("/sources", response_model=SourcePage)
def list_sources(
    factory: FactoryDep,
    status: SourceStatus | None = None,
    # Only clips whose analysis finished and that have scenes ("Tự chọn clip").
    ready: bool = False,
    q: Annotated[str | None, Query(max_length=120)] = None,
    new_within_days: Annotated[int | None, Query(ge=1, le=365)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SourcePage:
    scenes = (
        select(Scene.source_video_id, func.count().label("n")).group_by(Scene.source_video_id)
    ).subquery()
    scene_count = func.coalesce(scenes.c.n, 0)
    filters: list[Any] = []
    if status is not None:
        filters.append(SourceVideo.import_status == status)
    if ready:
        filters += [SourceVideo.import_status.in_(READY_SOURCE_STATUSES), scene_count > 0]
    if q and q.strip():
        # Vietnamese-aware: "cá lăng" and "ca lang" find "Chả Cá Lăng" and "CÁ LĂNG" (ilike folds
        # ASCII only). "-"/"_" in a NAME are spaces ("chả cá" finds "cha-ca-lang"); typed ones,
        # like "%", stay literal ("món_mới" finds only "MÓN_MỚI").
        pattern = _like(search_fold(q.strip()) or "")
        filters.append(
            or_(
                search_folded(SourceVideo.caption).like(pattern, escape="\\"),
                search_folded(SourceVideo.caption, spaced=True).like(pattern, escape="\\"),
            )
        )
    if new_within_days is not None:
        filters.append(SourceVideo.created_at >= utcnow() - timedelta(days=new_within_days))
    joined = (
        select(SourceVideo, scene_count)
        .outerjoin(scenes, scenes.c.source_video_id == SourceVideo.id)
        .where(*filters)
    )
    count = select(func.count()).select_from(
        select(SourceVideo.id)
        .outerjoin(scenes, scenes.c.source_video_id == SourceVideo.id)
        .where(*filters)
        .subquery()
    )
    with factory() as session:
        rows = session.execute(
            joined.order_by(SourceVideo.created_at.desc(), SourceVideo.id)
            .limit(limit)
            .offset(offset)
        ).all()
        thumbs = _thumbnails(session, [row.id for row, _ in rows])
        return SourcePage(
            items=[_source_out(row, int(n), thumbs.get(row.id)) for row, n in rows],
            total=int(session.scalar(count) or 0),
            limit=limit,
            offset=offset,
        )


@router.get("/sources/{source_id}", response_model=SourceDetail)
def get_source(source_id: uuid.UUID, factory: FactoryDep) -> SourceDetail:
    with factory() as session:
        row = session.get(SourceVideo, source_id)
        if row is None:
            raise not_found("nguồn video")
        scenes = list(
            session.scalars(
                select(Scene).where(Scene.source_video_id == source_id).order_by(Scene.start_ms)
            )
        )
        thumbnail = next((media_url("keyframe", s.id, 1) for s in scenes if s.keyframes), None)
        base = _source_out(row, len(scenes), thumbnail)
        return SourceDetail(
            **base.model_dump(),
            scenes=[
                SceneOut(
                    id=scene.id,
                    start_ms=scene.start_ms,
                    end_ms=scene.end_ms,
                    transcript=scene.transcript,
                    crop_safe=scene.crop_safe,
                    blocked=bool((scene.quality_scores or {}).get("blocked")),
                    keyframe_urls=[
                        media_url("keyframe", scene.id, n + 1)
                        for n in range(len(scene.keyframes or []))
                    ],
                )
                for scene in scenes
            ],
        )


@router.post("/sources/{source_id}/analyze", response_model=JobOut, status_code=202)
def analyze_source(
    source_id: uuid.UUID, factory: FactoryDep, audit: AuditDep, who: PrincipalDep
) -> JobOut:
    with factory() as session:
        row = session.get(SourceVideo, source_id)
        if row is None:
            raise not_found("nguồn video")
        if not row.file_path or row.import_status not in ANALYZABLE:
            raise conflict(
                "source_not_analyzable",
                f"Nguồn đang ở trạng thái {row.import_status.value} hoặc chưa có tệp video.",
            )
    return queue_job(
        factory,
        audit,
        who,
        action="source.analyze",
        kind=JobKind.SOURCE_ANALYZE,
        payload={"source_id": str(source_id)},
        dedupe_key=f"source_analyze:{source_id}",
        subject_type="source",
        subject_id=source_id,
    )


@router.get("/scenes/search", response_model=list[SceneHitOut])
def search_scenes(
    search: SceneSearchDep,
    q: Annotated[str, Query(min_length=1, max_length=300)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    tag: Annotated[str | None, Query(max_length=128)] = None,
    dish: Annotated[str | None, Query(max_length=255)] = None,
    min_duration_ms: Annotated[int | None, Query(ge=0)] = None,
    max_duration_ms: Annotated[int | None, Query(ge=0)] = None,
    max_recent_uses: Annotated[int | None, Query(ge=0)] = None,
    min_quality: Annotated[float | None, Query(ge=0.0, le=1.0)] = None,
) -> list[SceneHitOut]:
    if (
        min_duration_ms is not None
        and max_duration_ms is not None
        and min_duration_ms > max_duration_ms
    ):
        raise ApiError(
            400,
            "invalid_duration_range",
            "Thời lượng tối thiểu không được lớn hơn thời lượng tối đa.",
        )

    filters = SceneFilters(
        tag=tag.strip() if tag and tag.strip() else None,
        dish=dish.strip() if dish and dish.strip() else None,
        min_duration_ms=min_duration_ms,
        max_duration_ms=max_duration_ms,
        max_recent_uses=max_recent_uses,
        min_quality=min_quality,
    )
    hits = search.search(q, limit, filters=filters)
    return [
        SceneHitOut(
            scene_id=hit.scene_id,
            source_id=hit.source_video_id,
            start_ms=hit.start_ms,
            end_ms=hit.end_ms,
            transcript=hit.transcript,
            score=hit.score,
            similarity=hit.similarity,
            lexical=hit.lexical,
            quality=hit.quality,
            recent_uses=hit.recent_uses,
            keyframe_urls=[
                media_url("keyframe", hit.scene_id, n + 1) for n in range(len(hit.keyframes))
            ],
        )
        for hit in hits
    ]
