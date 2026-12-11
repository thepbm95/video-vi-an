"""Review queue and the person's decision on a draft (Spec §13.4, §16)."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from vian_studio.api.dependencies import FactoryDep, PrincipalDep, ReviewsDep, SettingsDep
from vian_studio.api.errors import ApiError, not_found
from vian_studio.api.lineage import Lineage, build_lineage, timeline_clips
from vian_studio.api.media import CONTENT_TYPES, media_url
from vian_studio.config import resolve_under_data_root
from vian_studio.domain.enums import RenderStatus, ReviewDecision
from vian_studio.domain.errors import UnsafePathError
from vian_studio.models import RenderJob, Review, Scene, Timeline
from vian_studio.reviews.service import (
    RenderTextChangedError,
    ClaimsNeedReviewError,
    Decision,
    MenuMissingError,
    ReviewStateError,
    SceneReuseError,
)

router = APIRouter(tags=["reviews"])


class ReviewItem(BaseModel):
    id: uuid.UUID  # the render id: the id the decision endpoints take
    timeline_id: uuid.UUID
    status: RenderStatus
    title: str | None = None
    hook: str | None = None
    pillar: str | None = None
    preview_url: str | None = None
    review_url: str | None = None
    download_url: str | None = None
    caption_url: str | None = None
    cover_url: str | None = None
    warnings: list[str]
    updated_at: datetime


class ReviewPage(BaseModel):
    items: list[ReviewItem]
    total: int
    limit: int
    offset: int


class ReviewRecord(BaseModel):
    id: uuid.UUID
    reviewer: str
    decision: ReviewDecision
    notes: str | None = None
    created_at: datetime


class ReviewDetail(ReviewItem):
    caption: str | None = None
    hashtags: list[str]
    technical: dict[str, Any]
    editorial: dict[str, Any] | None = None
    last_error: str | None = None
    lineage: Lineage
    history: list[ReviewRecord]


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notes: str | None = None

    @field_validator("notes")
    @classmethod
    def _bounded(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        if len(text) > 2000:
            raise ValueError("notes must be at most 2000 characters")
        return text or None


class DecisionOut(BaseModel):
    render_id: uuid.UUID
    status: RenderStatus
    review_id: uuid.UUID
    job_id: uuid.UUID | None = None


def _item(render: RenderJob, timeline: Timeline) -> dict[str, Any]:
    data = timeline.data if isinstance(timeline.data, dict) else {}
    report = render.qc_report or {}
    is_approved = render.status == RenderStatus.APPROVED
    return {
        "id": render.id,
        "timeline_id": render.timeline_id,
        "status": render.status,
        "title": data.get("title"),
        "hook": data.get("hook"),
        "pillar": data.get("pillar"),
        "preview_url": media_url("render", render.id, "preview"),
        "review_url": media_url("render", render.id, "review"),
        "download_url": f"/api/reviews/{render.id}/video" if is_approved else None,
        "caption_url": f"/api/reviews/{render.id}/caption" if is_approved else None,
        "cover_url": f"/api/reviews/{render.id}/cover" if is_approved else None,
        "warnings": [str(w) for w in report.get("warnings", [])],
        "updated_at": render.updated_at,
    }


@router.get("/reviews", response_model=ReviewPage)
def list_reviews(
    factory: FactoryDep,
    status: RenderStatus = RenderStatus.AWAITING_HUMAN_REVIEW,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ReviewPage:
    """Drafts in `status` (default: waiting for a person), oldest first."""
    with factory() as session:
        rows = session.execute(
            select(RenderJob, Timeline)
            .join(Timeline, RenderJob.timeline_id == Timeline.id)
            .where(RenderJob.status == status)
            .order_by(RenderJob.status_changed_at, RenderJob.created_at, RenderJob.id)
            .limit(limit)
            .offset(offset)
        ).all()
        total = int(
            session.scalar(
                select(func.count()).select_from(RenderJob).where(RenderJob.status == status)
            )
            or 0
        )
        return ReviewPage(
            items=[ReviewItem(**_item(render, timeline)) for render, timeline in rows],
            total=total,
            limit=limit,
            offset=offset,
        )


def _history(session: Session, render_id: uuid.UUID) -> list[ReviewRecord]:
    rows = session.scalars(
        select(Review).where(Review.render_id == render_id).order_by(Review.created_at, Review.id)
    )
    return [
        ReviewRecord(
            id=r.id,
            reviewer=r.reviewer,
            decision=r.decision,
            notes=r.notes,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.get("/reviews/{render_id}", response_model=ReviewDetail)
def get_review(render_id: uuid.UUID, factory: FactoryDep) -> ReviewDetail:
    with factory() as session:
        render = session.get(RenderJob, render_id)
        if render is None:
            raise not_found("bản dựng")
        timeline = session.get(Timeline, render.timeline_id)
        assert timeline is not None
        data = timeline.data if isinstance(timeline.data, dict) else {}
        report = render.qc_report or {}
        return ReviewDetail(
            **_item(render, timeline),
            caption=data.get("caption"),
            hashtags=[str(tag) for tag in data.get("hashtags") or []],
            technical=dict(report.get("technical") or {}),
            editorial=report.get("editorial"),
            last_error=render.last_error,
            lineage=build_lineage(session, timeline),
            history=_history(session, render_id),
        )


def _decide(
    service: ReviewsDep,
    render_id: uuid.UUID,
    decision: ReviewDecision,
    who: PrincipalDep,
    body: DecisionIn,
) -> DecisionOut:
    if decision is not ReviewDecision.APPROVED and not body.notes:
        raise ApiError(422, "notes_required", "Cần ghi lý do khi từ chối hoặc yêu cầu dựng lại.")
    try:
        result: Decision = service.decide(render_id, decision, who, body.notes)
    except MenuMissingError as exc:
        raise ApiError(409, "brand_menu_missing", str(exc)) from exc
    except ClaimsNeedReviewError as exc:
        raise ApiError(409, "claims_need_review", str(exc)) from exc
    except SceneReuseError as exc:
        raise ApiError(409, "scene_reuse_conflict", str(exc)) from exc
    except RenderTextChangedError as exc:
        raise ApiError(409, "render_text_changed", str(exc)) from exc
    except ReviewStateError as exc:
        raise ApiError(409, "review_state", str(exc)) from exc
    return DecisionOut(
        render_id=result.render_id,
        status=result.status,
        review_id=result.review_id,
        job_id=result.job_id,
    )


@router.post("/reviews/{render_id}/approve", response_model=DecisionOut)
def approve(
    render_id: uuid.UUID, body: DecisionIn, service: ReviewsDep, who: PrincipalDep
) -> DecisionOut:
    return _decide(service, render_id, ReviewDecision.APPROVED, who, body)


@router.post("/reviews/{render_id}/reject", response_model=DecisionOut)
def reject(
    render_id: uuid.UUID, body: DecisionIn, service: ReviewsDep, who: PrincipalDep
) -> DecisionOut:
    return _decide(service, render_id, ReviewDecision.REJECTED, who, body)


@router.post("/reviews/{render_id}/revise", response_model=DecisionOut)
def revise(
    render_id: uuid.UUID, body: DecisionIn, service: ReviewsDep, who: PrincipalDep
) -> DecisionOut:
    return _decide(service, render_id, ReviewDecision.REVISION_REQUESTED, who, body)


@router.get("/reviews/{render_id}/video", summary="Download approved video export")
def download_video(
    render_id: uuid.UUID, factory: FactoryDep, settings: SettingsDep
) -> Response:
    with factory() as session:
        render = session.get(RenderJob, render_id)
        if render is None:
            raise not_found("bản dựng")
        if render.status is not RenderStatus.APPROVED:
            raise ApiError(409, "render_not_approved", "Chỉ tải được video khi bản dựng đã được duyệt.")

    try:
        target = resolve_under_data_root(f"exports/approved/{render_id}.mp4", settings=settings)
        if target.is_file():
            return FileResponse(target, filename=f"vian-{render_id}.mp4", media_type="video/mp4")
        source = resolve_under_data_root(f"renders/{render_id}/final.mp4", settings=settings)
        if source.is_file():
            return FileResponse(source, filename=f"vian-{render_id}.mp4", media_type="video/mp4")
    except UnsafePathError:
        raise ApiError(400, "unsafe_path", "Đường dẫn không hợp lệ.")

    raise not_found("tệp video")


@router.get("/reviews/{render_id}/caption", summary="Download approved caption text")
def download_caption(render_id: uuid.UUID, factory: FactoryDep) -> Response:
    with factory() as session:
        render = session.get(RenderJob, render_id)
        if render is None:
            raise not_found("bản dựng")
        if render.status is not RenderStatus.APPROVED:
            raise ApiError(
                409, "render_not_approved", "Chỉ tải được nội dung bài đăng khi bản dựng đã được duyệt."
            )
        timeline = session.get(Timeline, render.timeline_id)
        if timeline is None:
            raise not_found("kịch bản")
        data = timeline.data if isinstance(timeline.data, dict) else {}
        hook = data.get("hook") or ""
        caption = data.get("caption") or ""
        tags = data.get("hashtags") or []
        tag_str = " ".join(f"#{str(t).lstrip('#')}" for t in tags if t)
        parts: list[str] = []
        if hook:
            parts.append(f"Chữ mở đầu: {hook}")
        if caption:
            parts.append(f"Caption:\n{caption}")
        if tag_str:
            parts.append(f"Hashtags:\n{tag_str}")
        content = "\n\n".join(parts) + "\n"
        return Response(
            content=content,
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="vian-{render_id}-caption.txt"'},
        )


@router.get("/reviews/{render_id}/cover", summary="Download approved cover image")
def download_cover(
    render_id: uuid.UUID, factory: FactoryDep, settings: SettingsDep
) -> Response:
    with factory() as session:
        render = session.get(RenderJob, render_id)
        if render is None:
            raise not_found("bản dựng")
        if render.status is not RenderStatus.APPROVED:
            raise ApiError(409, "render_not_approved", "Chỉ tải được ảnh bìa khi bản dựng đã được duyệt.")
        timeline = session.get(Timeline, render.timeline_id)
        data = timeline.data if timeline and isinstance(timeline.data, dict) else {}
        scene_ids = [clip.get("scene_id") for clip in timeline_clips(data) if clip.get("scene_id")]
        scene = None
        if scene_ids:
            try:
                scene = session.get(Scene, uuid.UUID(str(scene_ids[0])))
            except (ValueError, TypeError):
                pass
        first_keyframe = scene.keyframes[0] if scene and scene.keyframes else None

    # Check renders/{render_id}/cover.* first
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        try:
            cover_file = resolve_under_data_root(f"renders/{render_id}/cover{ext}", settings=settings)
            if cover_file.is_file():
                ct = CONTENT_TYPES.get(ext, "image/jpeg")
                return FileResponse(cover_file, filename=f"vian-{render_id}-cover{ext}", media_type=ct)
        except UnsafePathError:
            pass

    if first_keyframe:
        try:
            kf_path = resolve_under_data_root(str(first_keyframe), settings=settings)
            if kf_path.is_file():
                ct = CONTENT_TYPES.get(kf_path.suffix.lower(), "image/jpeg")
                return FileResponse(kf_path, filename=f"vian-{render_id}-cover{kf_path.suffix}", media_type=ct)
        except UnsafePathError:
            pass

    raise not_found("ảnh bìa")

