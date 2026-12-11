"""Sources: channel sync, video upload, listing, analysis and scene search (Spec §16)."""

import hashlib
import json
import uuid
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from vian_studio.api.app_settings import effective_channel_url
from vian_studio.api.dependencies import (
    AuditDep,
    FactoryDep,
    PrincipalDep,
    ResolverDep,
    SceneSearchDep,
    SettingsDep,
)
from vian_studio.api.errors import ApiError, conflict, not_found
from vian_studio.api.media import media_url
from vian_studio.api.queueing import queue_job
from vian_studio.api.schemas import JobOut
from vian_studio.api.uploads import VIDEO_TYPES, looks_like_video, store_upload
from vian_studio.config import Settings
from vian_studio.db import search_fold, search_folded
from vian_studio.domain.enums import ConceptStatus, JobKind, SourceOrigin, SourceStatus
from vian_studio.feedback_events.schemas import FeedbackEventIn
from vian_studio.feedback_events.service import record_feedback_event
from vian_studio.intelligence.eligibility import READY_SOURCE_STATUSES
from vian_studio.intelligence.scene_dishes import verified_dishes_by_scene
from vian_studio.intelligence.scene_search import SceneFilters
from vian_studio.models import Concept, FeedbackEvent, Scene, SourceVideo
from vian_studio.models.base import utcnow
from vian_studio.planning.coverage_flow import idea_needs
from vian_studio.planning.schemas import split_concept_data
from vian_studio.rendering.threejs.animated import SECONDS, AnimatedPlanError, AnimatedTemplate
from vian_studio.repositories import JobRepository
from vian_studio.sources.animated import (
    AnimatedSources,
    AnimatedUnavailableError,
    build_plan,
    caption_of,
    load_sources,
    options_of,
)
from vian_studio.sources.animated_exclusions import (
    SCENE_TEMPLATES,
    exclude_scene,
    load_exclusions,
    restore_scene,
)
from vian_studio.sources.frame_text import ocr_available
from vian_studio.sources.origin import origin_label, origin_warnings
from vian_studio.sources.storage import INBOX_VIDEO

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
    # A clip an AI or an animation made, not real footage (NULL for real footage): its label
    # ("Cảnh do AI tạo") and what staff must know before using it (all null for real footage).
    # Such a clip never names a dish.
    origin: str | None = None
    origin_label: str | None = None
    warnings: list[str] | None = None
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
    # The menu dishes this scene may be named after: only the owner's confirmation ("Xác nhận
    # món") or what the clip's own text says and a dish claim would verify. Always empty for a
    # clip an AI or an animation made. Listing a dish never claims it for a video.
    verified_dishes: list[str] = []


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
        origin=row.origin,
        origin_label=origin_label(row.origin),
        warnings=origin_warnings(row.origin) or None,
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


# ---------------------------------------------------------------------------- animated scenes (J4)

ANIMATED_OPEN = (ConceptStatus.PROPOSED, ConceptStatus.SHORTLISTED)
MAX_SHOT_INDEX = 11  # an idea and a storyboard have at most 12 shots


class AnimatedCandidateOut(BaseModel):
    dish: str
    scene_id: uuid.UUID
    thumbnail_url: str
    excluded: bool


class AnimatedTemplateOut(BaseModel):
    id: str
    label: str
    note: str
    needs_dish: bool
    available: bool
    # Why it cannot be made now ("Thiếu ở nguồn: ..."); null when available.
    reason: str | None = None
    # The dishes of the verified menu it can be made for (templates that need a dish).
    dishes: list[str] = Field(default_factory=list)
    # The real scenes a template made of library scenes may show, best first, with those the
    # owner took out ("Bỏ cảnh này"): the web lists them as cards (empty for the other templates).
    candidates: list[AnimatedCandidateOut] = Field(default_factory=list)
    # Something staff should know about this template now (for example, no frame check for text).
    warning: str | None = None


class AnimatedOptionsOut(BaseModel):
    # False when the 3D drawing is switched off on this machine (nothing can be made).
    enabled: bool
    disabled_reason: str | None = None
    seconds: list[int]
    # The label every clip made this way carries.
    label: str
    templates: list[AnimatedTemplateOut]


class AnimatedSceneIn(BaseModel):
    template: AnimatedTemplate
    seconds: Literal[2, 3, 5] = 3
    # A dish of the verified menu, for the templates that need one.
    dish: str | None = Field(default=None, max_length=120)
    # The idea whose missing shots this scene is for: its library check runs again once the
    # clip is indexed. Without it the clip only joins the library.
    concept_id: uuid.UUID | None = None
    # The ONE shot of that idea the scene is made for: a shot of the idea (`shot_index`, the number
    # the library check gives a missing shot) or a pending shot of its storyboard
    # (`board_shot_index`). The scene is attached to that shot, so the check counts the shot as
    # covered without searching for it by meaning.
    shot_index: int | None = Field(default=None, ge=0, le=MAX_SHOT_INDEX)
    board_shot_index: int | None = Field(default=None, ge=0, le=MAX_SHOT_INDEX)

    @model_validator(mode="after")
    def _one_shot_of_an_idea(self) -> "AnimatedSceneIn":
        if self.shot_index is not None and self.board_shot_index is not None:
            raise ValueError(
                "Chọn một cảnh của ý tưởng hoặc một cảnh của bảng phân cảnh, không cả hai."
            )
        if (self.shot_index is not None or self.board_shot_index is not None) and (
            self.concept_id is None
        ):
            raise ValueError("Cảnh hoạt hoạ cho một cảnh cụ thể cần nói rõ ý tưởng nào.")
        return self


ANIMATED_OFF = "Cảnh hoạt hoạ 3D đang tắt trên máy này: chưa dựng được."


def _candidates(template: str, sources: AnimatedSources) -> list[AnimatedCandidateOut]:
    if template not in SCENE_TEMPLATES:
        return []
    return [
        AnimatedCandidateOut(
            dish=name,
            scene_id=uuid.UUID(scene.scene_id),
            thumbnail_url=media_url("keyframe", uuid.UUID(scene.scene_id), scene.keyframe),
            excluded=scene.excluded,
        )
        for name, facts in sources.dishes.items()
        for scene in facts.scenes
    ]


def _template_warning(template: str, settings: Settings) -> str | None:
    if template in SCENE_TEMPLATES and not ocr_available(settings):
        return (
            "Máy chưa có phần đọc chữ nên khung ảnh bay chưa được kiểm chữ: "
            "xem kỹ rồi bấm Bỏ cảnh này nếu có chữ lạ."
        )
    return None


class AnimatedExclusionIn(BaseModel):
    scene_id: uuid.UUID


class AnimatedExclusionOut(BaseModel):
    template: str
    scene_id: uuid.UUID
    excluded: bool
    changed: bool  # False when it already was so: nothing was written
    excluded_scenes: list[uuid.UUID]  # every scene now taken out of this template


def _scene_template(template: str) -> str:
    try:
        AnimatedTemplate(template)
    except ValueError:
        raise not_found("mẫu hoạt hoạ") from None
    if template not in SCENE_TEMPLATES:
        raise conflict(
            "animated_no_scenes", "Mẫu này không dùng cảnh trong kho nên không có cảnh để bỏ."
        )
    return template


def _change_exclusion(
    template: str,
    scene_id: uuid.UUID,
    *,
    exclude: bool,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> AnimatedExclusionOut:
    template = _scene_template(template)
    with factory() as session:
        row = session.get(Scene, scene_id)
        source = session.get(SourceVideo, row.source_video_id) if row is not None else None
        if row is None or source is None:
            raise not_found("cảnh")
        if source.origin is not None:
            raise conflict(
                "animated_not_real", "Đây không phải cảnh quay thật nên không nằm trong mẫu."
            )
        changed = (
            exclude_scene(session, template, scene_id)
            if exclude
            else restore_scene(session, template, scene_id)
        )
        if changed:
            record_feedback_event(
                session,
                FeedbackEventIn(
                    source="create",
                    kind="scene_exclude",
                    scene_ref=str(scene_id),
                    target_ref=f"animated:{template}",
                    verdict="bo" if exclude else "hop",
                    reason_codes=["animated", template] + ([] if exclude else ["restored"]),
                    before={"excluded": not exclude},
                    after={"excluded": exclude},
                ),
                who,
            )
            audit.record(
                who,
                "animated.exclude" if exclude else "animated.restore",
                "scene",
                scene_id,
                {"template": template},
                session=session,
            )
        session.commit()
        now = load_exclusions(session).get(template, frozenset())
    return AnimatedExclusionOut(
        template=template,
        scene_id=scene_id,
        excluded=exclude,
        changed=changed,
        excluded_scenes=sorted(uuid.UUID(i) for i in now),
    )


@router.post("/animated/templates/{template}/exclusions", response_model=AnimatedExclusionOut)
def exclude_animated_scene(
    template: str,
    body: AnimatedExclusionIn,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> AnimatedExclusionOut:
    """ "Bỏ cảnh này": take a scene out of a template made of library scenes (the picture
    carousel); it is never drawn again until restored. One feedback event, one audit row."""
    return _change_exclusion(
        template, body.scene_id, exclude=True, factory=factory, audit=audit, who=who
    )


@router.delete(
    "/animated/templates/{template}/exclusions/{scene_id}", response_model=AnimatedExclusionOut
)
def restore_animated_scene(
    template: str,
    scene_id: uuid.UUID,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> AnimatedExclusionOut:
    """Undo "Bỏ cảnh này": the scene may be drawn again."""
    return _change_exclusion(
        template, scene_id, exclude=False, factory=factory, audit=audit, who=who
    )


@router.get("/animated/templates", response_model=AnimatedOptionsOut)
def animated_templates(
    factory: FactoryDep, settings: SettingsDep, resolver: ResolverDep
) -> AnimatedOptionsOut:
    """The six animated scenes and which of them the studio can make right now (from the verified
    menu, the restaurant's saved details and the confirmed pictures of the library)."""
    with factory() as session:
        sources = load_sources(session, resolver, settings)
    return AnimatedOptionsOut(
        enabled=settings.render_threejs,
        disabled_reason=None if settings.render_threejs else ANIMATED_OFF,
        seconds=list(SECONDS),
        label=origin_label(SourceOrigin.ANIMATED.value) or "",
        templates=[
            AnimatedTemplateOut(
                id=option.id,
                label=option.label,
                note=option.note,
                needs_dish=option.needs_dish,
                available=option.available,
                reason=option.reason,
                dishes=list(option.dishes),
                candidates=_candidates(option.id, sources),
                warning=_template_warning(option.id, settings),
            )
            for option in options_of(sources)
        ],
    )


def _need_shot(concept: Concept, body: AnimatedSceneIn) -> None:
    """The shot a scene is made for must exist: one of the idea, or a pending one of its board."""
    if body.shot_index is not None:
        extras = split_concept_data(concept.data)[1]
        if body.shot_index not in {need.index for need in idea_needs(extras)}:
            raise conflict(
                "animated_shot_unknown", "Ý tưởng này không có cảnh số đó để làm cảnh hoạt hoạ."
            )
    if body.board_shot_index is not None:
        board = split_concept_data(concept.data)[1].get("storyboard")
        shots = board.get("shots") if isinstance(board, dict) else None
        index = body.board_shot_index
        pending = (
            isinstance(shots, list)
            and index < len(shots)
            and isinstance(shots[index], dict)
            and shots[index].get("source") == "pending"
        )
        if not pending:
            raise conflict(
                "animated_shot_unknown",
                "Cảnh này của bảng phân cảnh không còn thiếu: chỉ cảnh đang thiếu mới làm được "
                "cảnh hoạt hoạ.",
            )


@router.post("/animated/scenes", response_model=JobOut, status_code=202)
def make_animated_scene(
    body: AnimatedSceneIn,
    factory: FactoryDep,
    resolver: ResolverDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> JobOut:
    """Draw one animated scene and import it as a NEW source clip labelled "Cảnh hoạt hoạ do máy
    dựng" (never evidence of a dish; a job, so the request returns at once). The words are the
    menu's and the restaurant's own: a template whose source is missing is refused (409
    `animated_unavailable`, saying what is missing). With `concept_id` the idea's library check
    runs again once the clip is indexed."""
    if not settings.render_threejs:
        raise conflict("animated_disabled", ANIMATED_OFF)
    with factory() as session:
        if body.concept_id is not None:
            concept = session.get(Concept, body.concept_id)
            if concept is None:
                raise not_found("ý tưởng")
            if concept.status not in ANIMATED_OPEN:
                raise conflict(
                    "concept_not_open",
                    "Ý tưởng không còn ở bước lập bảng phân cảnh "
                    f"(đang ở trạng thái {concept.status.value}).",
                )
            _need_shot(concept, body)
        sources = load_sources(session, resolver, settings)
    try:
        plan = build_plan(body.template.value, body.seconds, body.dish, sources)
    except AnimatedUnavailableError as exc:
        raise conflict("animated_unavailable", str(exc)) from exc
    except AnimatedPlanError as exc:
        raise conflict("animated_refused", str(exc)) from exc
    ref: dict[str, Any] = {"template": plan.template.value, "seconds": plan.seconds}
    if plan.dish:
        ref["dish"] = plan.dish
    if body.concept_id is not None:
        ref["concept_id"] = str(body.concept_id)
    if body.shot_index is not None:
        ref["shot_index"] = body.shot_index
    if body.board_shot_index is not None:
        ref["board_shot_index"] = body.board_shot_index
    payload: dict[str, Any] = {
        "animated": plan.to_json(),
        "caption": caption_of(plan),
        "origin": SourceOrigin.ANIMATED.value,
        "origin_ref": ref,
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:32]
    dedupe_key = f"animated:{digest}"

    def record_decision(session: Session) -> None:
        """The owner asked for this scene: one feedback event per job. The same request while its
        job is still queued finds that job again and must not count as a second decision."""
        job = JobRepository(session).find_active(JobKind.SOURCE_IMPORT, dedupe_key)
        if job is None:
            return
        told = session.scalar(
            select(FeedbackEvent.id)
            .where(
                FeedbackEvent.kind == "animated_scene",
                FeedbackEvent.after["job_id"].as_string() == str(job.id),
            )
            .limit(1)
        )
        if told is not None:
            return
        record_feedback_event(
            session,
            FeedbackEventIn(
                source="create",
                kind="animated_scene",
                concept_id=body.concept_id,
                target_ref=f"animated:{plan.template.value}",
                verdict="hop",
                reason_codes=["animated", plan.template.value],
                after={
                    "job_id": str(job.id),
                    "template": plan.template.value,
                    "seconds": plan.seconds,
                    **({"dish": plan.dish} if plan.dish else {}),
                    **({"shot_index": body.shot_index} if body.shot_index is not None else {}),
                    **(
                        {"board_shot_index": body.board_shot_index}
                        if body.board_shot_index is not None
                        else {}
                    ),
                },
            ),
            who,
        )

    return queue_job(
        factory,
        audit,
        who,
        action="animated.create",
        kind=JobKind.SOURCE_IMPORT,
        payload=payload,
        dedupe_key=dedupe_key,
        inside=record_decision,
        subject_type="concept" if body.concept_id is not None else "animated",
        subject_id=body.concept_id,
        details={"template": plan.template.value, "seconds": plan.seconds, "dish": plan.dish},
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
    factory: FactoryDep,
    resolver: ResolverDep,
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
    with factory() as session:
        dishes = verified_dishes_by_scene(session, resolver, [hit.scene_id for hit in hits])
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
            verified_dishes=dishes.get(hit.scene_id, []),
        )
        for hit in hits
    ]
