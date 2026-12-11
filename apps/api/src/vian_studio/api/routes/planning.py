"""Concepts, timelines (drafts), lineage and render enqueue (Spec §16)."""

import hashlib
import json
import logging
import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from vian_studio.api.dependencies import AuditDep, FactoryDep, PrincipalDep, SettingsDep
from vian_studio.api.errors import ApiError, conflict, not_found
from vian_studio.api.lineage import Lineage, build_lineage, timeline_clips
from vian_studio.api.queueing import queue_job
from vian_studio.api.routes.storyboard import coverage_summary, storyboard_cards
from vian_studio.api.schemas import JobOut
from vian_studio.api.uploads import AUDIO_TYPES, latest_upload, locate_upload, relative_to_root
from vian_studio.domain.enums import (
    ConceptStatus,
    ContentPillar,
    JobKind,
    JobStatus,
    RenderStatus,
    TimelineValidationStatus,
)
from vian_studio.feedback_events.schemas import FeedbackEventIn
from vian_studio.feedback_events.service import record_feedback_event
from vian_studio.intelligence.eligibility import READY_SOURCE_STATUSES
from vian_studio.models import Concept, Job, RenderJob, Script, SourceVideo, Timeline
from vian_studio.models.base import utcnow
from vian_studio.domain.menu_messages import MENU_MISSING_MESSAGE
from vian_studio.planning.claim_recheck import current_blocking_indices
from vian_studio.planning.claim_review import concept_needs_review
from vian_studio.planning.claims import find_dish_mentions
from vian_studio.planning.formats import FORMATS, FormatKey, format_of
from vian_studio.planning.schemas import (
    MAX_CAPTION_CHARS,
    MAX_HOOK_WORDS,
    MAX_VOICEOVER_LINES,
    USER_IDEA_MAX_CHARS,
    VOICEOVER_MS_PER_WORD,
    Placement,
    _words,
    voiceover_lines,
)
from vian_studio.planning.scripting import put_back, scripting_job_of
from vian_studio.rendering.jobs import render_job_spec
from vian_studio.rendering.subtitles import (
    POSITION_ANCHORS,
    ApproxMeasure,
    PillowMeasure,
    TextLayouter,
    find_font,
)
from vian_studio.rendering.validator import approved_menu_terms

router = APIRouter(tags=["planning"])
logger = logging.getLogger(__name__)


class SourceScopeIn(BaseModel):
    """Where the clips of the drafts come from (step 1 "Nguồn clip")."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["all", "new", "mixed", "pick"] = "all"
    # "Chỉ clip mới" / "Mới + cũ": clips imported in the last `days` days.
    days: Literal[7, 14, 30] = 14
    # "Tự chọn clip": the picked clips (finished analysis), 1-50.
    source_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=50)] | None = None

    @model_validator(mode="before")
    @classmethod
    def _plain_words(cls, data: Any) -> Any:
        """Vietnamese messages for the mistakes a person can make (checked before the types)."""
        if not isinstance(data, dict):
            return data
        days = data.get("days")
        if days is not None and days not in (7, 14, 30):
            raise ValueError("Số ngày tính clip mới phải là 7, 14 hoặc 30.")
        ids = data.get("source_ids")
        if data.get("mode") == "pick":
            if not isinstance(ids, list) or not 1 <= len(ids) <= 50:
                raise ValueError("Tự chọn clip: chọn từ 1 đến 50 clip.")
            if len({str(item) for item in ids}) != len(ids):
                raise ValueError("Tự chọn clip: mỗi clip chỉ được chọn một lần.")
        elif ids is not None:
            raise ValueError("Chỉ cách “Tự chọn clip” mới có danh sách clip.")
        return data

    def to_payload(self) -> dict[str, Any] | None:
        """The job payload of this choice: `None` for every clip (nothing to remember)."""
        if self.mode == "all":
            return None
        if self.mode == "pick":
            return {"mode": "pick", "source_ids": sorted(str(i) for i in self.source_ids or [])}
        return {"mode": self.mode, "days": self.days}


class GenerateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Trend content is never planned automatically (Spec §1): only the two pillars.
    pillar: Literal["food_craving", "brand_story"] | None = None
    # How many scripts to plan in this job: a run scripts one idea, so ask for several here.
    drafts: Annotated[int, Field(ge=1, le=5)] = 1
    # Plan inside one batch of clips only: those whose file name starts with this text.
    source_caption_prefix: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    # The owner's context for the batch (for example the new dish), given to Claude as data.
    campaign_note: Annotated[str, Field(max_length=1000)] | None = None
    # Kiểu video (planning/formats.py); None = "Để AI chọn". Decides the pillar when none is set.
    format: FormatKey | None = None
    # Nguồn clip; None or mode "all" = every clip.
    source_scope: SourceScopeIn | None = None
    # True (default) = today's flow: ideas, then the script (timeline) of the first idea that fits.
    # False = stop after the shortlist and ask for the storyboard of the first idea that fits.
    auto_script: bool = True
    # The owner's own idea, in their words: the planner completes it instead of inventing ideas.
    # None (absent) = today's flow; a blank or over-long text is refused.
    user_idea: Annotated[str, Field(max_length=USER_IDEA_MAX_CHARS)] | None = None

    @field_validator("user_idea")
    @classmethod
    def _idea_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        if not text:
            raise ValueError("Ý tưởng đang trống. Gõ ý tưởng, hoặc bỏ ô này để AI tự nghĩ.")
        if len(text) > USER_IDEA_MAX_CHARS:
            raise ValueError(f"Ý tưởng dài quá {USER_IDEA_MAX_CHARS} ký tự. Gõ ngắn lại.")
        return text

    @field_validator("source_caption_prefix")
    @classmethod
    def _prefix_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.strip():
            raise ValueError("source_caption_prefix must not be blank")
        return value.strip()

    @field_validator("campaign_note")
    @classmethod
    def _note_stripped(cls, value: str | None) -> str | None:
        return (value.strip() or None) if value else None


class ConceptOut(BaseModel):
    id: uuid.UUID
    pillar: ContentPillar
    summary: str
    status: ConceptStatus
    score: float | None = None
    # Kiểu video of the idea (a legacy idea reads as its pillar's format).
    format: FormatKey | None = None
    # The storyboard of the idea, when it has one: the picture of its first shot, how many shots
    # and how many seconds (the card of the storyboard step).
    cover_url: str | None = None
    shot_count: int | None = None
    duration_seconds: float | None = None
    # The library check of an idea that came with its shots: is every shot covered, how many are
    # missing (null when it was never checked).
    coverage_ok: bool | None = None
    coverage_missing: int | None = None
    created_at: datetime


class TimelineSummary(BaseModel):
    id: uuid.UUID
    script_id: uuid.UUID
    concept_id: uuid.UUID
    title: str | None = None
    hook: str | None = None
    pillar: str | None = None
    # Kiểu video (a script stored before formats reads as its pillar's format).
    format: FormatKey | None = None
    duration_ms: int
    validation_status: TimelineValidationStatus
    # Claims flagged for human review that nobody approved yet: they block the render.
    needs_claim_review: bool = False
    render_id: uuid.UUID | None = None
    render_status: RenderStatus | None = None
    # Pinned by a person (or the manager) as one of the scripts worth building first.
    featured: bool = False
    # "Cất vào kho": when the script was put away; null while it is in the lists.
    archived_at: datetime | None = None
    created_at: datetime


class FeaturedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    featured: bool


class TimelinePage(BaseModel):
    items: list[TimelineSummary]
    total: int
    limit: int
    offset: int


class EditTextIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hook: str | None = None
    caption: str | None = None
    # Script the owner reads aloud; only for a draft whose plan already has a voice-over.
    voiceover_script: str | None = None


class TimelineDetail(TimelineSummary):
    # The version of the stored script: a hand edit that moves overlays sends it back and is
    # refused when somebody saved another change since (PATCH /timelines/{id}/overlays).
    updated_at: datetime | None = None
    caption: str | None = None
    hashtags: list[str]
    data: dict[str, Any]
    validation_report: dict[str, Any] | None = None
    lineage: Lineage


class RenderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Id returned by the voice-over upload of this draft (manual provider); never a path.
    voiceover_upload_id: str | None = None


def _voiceover_problems(script: str, plan: dict[str, Any]) -> str | None:
    """Why the owner's new voice-over script does not fit the planned slot, in Vietnamese."""
    lines = voiceover_lines(script)
    if len(lines) > MAX_VOICEOVER_LINES:
        return f"Lời đọc có {len(lines)} dòng; tối đa {MAX_VOICEOVER_LINES} dòng."
    max_ms = int(plan.get("max_duration_ms") or 0)
    needed = _words(script) * VOICEOVER_MS_PER_WORD
    if needed > max_ms:
        return (
            f"Lời đọc quá dài: khoảng {needed} ms để đọc nhưng bản nháp chỉ dành {max_ms} ms; "
            "hãy rút gọn."
        )
    return None


def duration_of(data: dict[str, Any]) -> int:
    return sum(
        max(0, int(c.get("source_out_ms", 0)) - int(c.get("source_in_ms", 0)))
        for c in timeline_clips(data)
    )


def latest_render(session: Session, timeline_id: uuid.UUID) -> RenderJob | None:
    return session.scalars(
        select(RenderJob)
        .where(RenderJob.timeline_id == timeline_id)
        .order_by(RenderJob.created_at.desc(), RenderJob.id)
        .limit(1)
    ).first()


_IN_FLIGHT = (
    RenderStatus.QUEUED,
    RenderStatus.RENDERING_PREVIEW,
    RenderStatus.TECHNICAL_QC,
    RenderStatus.RENDERING_REVIEW,
    RenderStatus.EDITORIAL_QC,
)
_RENDER_JOB_KINDS = (JobKind.RENDER_PREVIEW, JobKind.RENDER_REVIEW, JobKind.EDITORIAL_QC)


def _render_work_pending(session: Session, timeline_id: uuid.UUID, render: RenderJob) -> bool:
    """A render job for this draft that is queued or running (preview/review key on the timeline,
    editorial QC on the render)."""
    return (
        session.scalars(
            select(Job.id)
            .where(
                Job.kind.in_(_RENDER_JOB_KINDS),
                Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                Job.dedupe_key.in_((str(timeline_id), str(render.id))),
            )
            .limit(1)
        ).first()
        is not None
    )


def render_job_active(session: Session, keys: Sequence[str]) -> bool:
    """A render job (preview, review or editorial QC) queued or running under one of these dedupe
    keys: a timeline id, or a render id. Used for "đang được dựng" (delete, archive)."""
    return (
        session.scalars(
            select(Job.id)
            .where(
                Job.kind.in_(_RENDER_JOB_KINDS),
                Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                Job.dedupe_key.in_(tuple(keys)),
            )
            .limit(1)
        ).first()
        is not None
    )


def validate_render_gates(session: Session, timeline: Timeline) -> None:
    """Validate render preflight conditions: active render, concept review, and blocking claims.

    Raises ApiError (409) if any condition is not met.
    """
    data = timeline.data if isinstance(timeline.data, dict) else {}
    report = timeline.validation_report or {}
    claims = [c for c in data.get("claims") or [] if isinstance(c, dict)]
    blocked = current_blocking_indices(session, claims, report)
    render = latest_render(session, timeline.id)
    render_status = render.status if render is not None else None
    if render_status in (RenderStatus.APPROVED, RenderStatus.AWAITING_HUMAN_REVIEW):
        raise conflict(
            "render_state",
            f"Bản nháp đã có bản dựng ở trạng thái {render_status.value}; hãy quyết định trước.",
        )
    if (
        render is not None
        and render_status in _IN_FLIGHT
        and _render_work_pending(session, timeline.id, render)
    ):
        # A second request would restart the same render under its own editorial QC job.
        raise conflict(
            "render_in_progress",
            "Bản nháp này đang được dựng; chờ dựng xong (xem Tiến độ tác vụ) rồi mới dựng lại.",
        )
    if concept_needs_review(report):
        raise conflict(
            "concept_needs_review",
            "Ý tưởng đang chờ bạn xác nhận trước khi dựng.",
        )
    if blocked:
        raise conflict(
            "claims_need_review",
            f"Có {len(blocked)} mục đang chờ xác nhận (vị trí {blocked}); "
            "hãy xác nhận hoặc sửa trước khi dựng.",
        )


def _format_key(value: str | None) -> FormatKey | None:
    """`format_of` returns catalog keys only; narrow the type for the response models."""
    return cast(FormatKey | None, value)


def _check_picked_sources(factory: Any, source_ids: list[uuid.UUID]) -> None:
    """Every picked clip must exist and have finished its analysis."""
    with factory() as session:
        ready = set(
            session.scalars(
                select(SourceVideo.id).where(
                    SourceVideo.id.in_(source_ids),
                    SourceVideo.import_status.in_(READY_SOURCE_STATUSES),
                )
            )
        )
    if ready != set(source_ids):
        raise ApiError(
            422,
            "sources_not_ready",
            "Có clip không còn trong kho hoặc chưa xử lý xong. Mở lại “Tự chọn clip” và chọn lại.",
        )


FEATURED_KEY = "featured"  # in Timeline.validation_report: {"by", "by_name", "at"} while pinned


def summarize(session: Session, timeline: Timeline, script: Script) -> TimelineSummary:
    data = timeline.data if isinstance(timeline.data, dict) else {}
    render = latest_render(session, timeline.id)
    return TimelineSummary(
        id=timeline.id,
        script_id=script.id,
        concept_id=script.concept_id,
        title=data.get("title"),
        hook=data.get("hook"),
        pillar=data.get("pillar"),
        format=_format_key(format_of(timeline.validation_report, data.get("pillar"))),
        duration_ms=duration_of(data),
        validation_status=timeline.validation_status,
        needs_claim_review=bool(
            current_blocking_indices(
                session,
                [c for c in data.get("claims") or [] if isinstance(c, dict)],
                timeline.validation_report,
            )
        ),
        render_id=render.id if render else None,
        render_status=render.status if render else None,
        featured=bool((timeline.validation_report or {}).get(FEATURED_KEY)),
        archived_at=timeline.archived_at,
        created_at=timeline.created_at,
    )


@router.post("/concepts/generate", response_model=JobOut, status_code=202)
def generate_concepts(
    body: GenerateIn, factory: FactoryDep, audit: AuditDep, who: PrincipalDep
) -> JobOut:
    """Queue concept + timeline planning (Claude runs in the worker, never in the request)."""
    scope_payload = body.source_scope.to_payload() if body.source_scope else None
    if body.format is not None and body.pillar is not None:
        if body.pillar not in FORMATS[body.format].pillars:
            raise ApiError(
                422,
                "format_pillar_mismatch",
                "Kiểu video này không hợp với chủ đề đã chọn. Chọn lại chủ đề hoặc để AI chọn.",
            )
    if scope_payload is not None and scope_payload["mode"] == "pick":
        _check_picked_sources(factory, [uuid.UUID(i) for i in scope_payload["source_ids"]])
    payload: dict[str, Any] = {"pillar": body.pillar} if body.pillar else {}
    if not body.auto_script:
        payload["auto_script"] = False  # absent = true: the old payload is unchanged byte for byte
    if body.user_idea:
        payload["user_idea"] = body.user_idea
    # A storyboard run (and a typed idea) plans one idea: several drafts make no sense for it.
    if body.drafts > 1 and body.auto_script and not body.user_idea:
        payload["drafts"] = body.drafts
    if body.source_caption_prefix:
        payload["source_caption_prefix"] = body.source_caption_prefix
    if body.campaign_note:
        payload["campaign_note"] = body.campaign_note
    if body.format:
        payload["format"] = body.format
    if scope_payload is not None:
        payload["source_scope"] = scope_payload
    extras = (
        json.dumps({"format": body.format, "source_scope": scope_payload}, sort_keys=True)
        if body.format or scope_payload
        else ""
    )
    scope_key = ""
    if body.source_caption_prefix or body.campaign_note or extras:
        text = f"{body.source_caption_prefix}|{body.campaign_note}"
        if extras:
            text += f"|{extras}"
        scope_key = f":batch-{hashlib.sha256(text.encode()).hexdigest()[:16]}"
    return queue_job(
        factory,
        audit,
        who,
        action="concept.generate",
        kind=JobKind.CONCEPT_GENERATE,
        payload=payload,
        dedupe_key=f"manual:{body.pillar or 'mix'}"
        + (":storyboard" if not body.auto_script else "")
        + (f":{body.drafts}" if body.drafts > 1 and body.auto_script and not body.user_idea else "")
        + (
            f":idea-{hashlib.sha256(body.user_idea.encode()).hexdigest()[:16]}"
            if body.user_idea
            else ""
        )
        + scope_key,
        subject_type="concept",
        subject_id=None,
        details={
            "pillar": body.pillar,
            "drafts": body.drafts,
            "source_caption_prefix": body.source_caption_prefix,
            "format": body.format,
            "source_scope": scope_payload,
            **({"auto_script": False} if not body.auto_script else {}),
            **({"user_idea": body.user_idea} if body.user_idea else {}),
        },
    )


def _script_holder_active(session: Session, concept: Concept) -> bool:
    """Is the job that holds this SCRIPTING idea still queued or running? An idea that names no
    holder (an older build) counts as held by any queued or running concept job of its own."""
    holder = scripting_job_of(concept)
    if holder is not None:
        job = session.get(Job, holder)
        return job is not None and job.status in (JobStatus.QUEUED, JobStatus.RUNNING)
    return _script_job_active(session, concept.id)


def _script_job_active(session: Session, concept_id: uuid.UUID) -> bool:
    """A queued or running concept job for this idea (its script, storyboard or revision)."""
    return (
        session.scalar(
            select(Job.id)
            .where(
                Job.kind == JobKind.CONCEPT_GENERATE,
                Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                Job.dedupe_key.contains(str(concept_id)),
            )
            .limit(1)
        )
        is not None
    )


@router.post("/concepts/{concept_id}/script", response_model=JobOut, status_code=202)
def script_concept(
    concept_id: uuid.UUID, factory: FactoryDep, audit: AuditDep, who: PrincipalDep
) -> JobOut:
    """Queue the script of an idea that was proposed but never scripted (one Claude call).
    An idea left SCRIPTING with no job queued or running (its job died before it could put the
    idea back) is put back first, so it can be scripted again."""
    with factory() as session:
        concept = session.get(Concept, concept_id)
        if concept is None:
            raise not_found("ý tưởng")
        if concept.status is ConceptStatus.SCRIPTING and not _script_holder_active(
            session, concept
        ):
            back = put_back(session, concept)
            session.commit()
            if back is not None:
                logger.warning(
                    "idea %s was stuck in scripting with no job; back to %s",
                    concept_id,
                    back.value,
                )
        if concept.status is not ConceptStatus.PROPOSED:
            raise conflict(
                "concept_not_proposed",
                f"Ý tưởng đang ở trạng thái {concept.status.value}: chỉ lập kịch bản được cho ý "
                "tưởng mới đề xuất.",
            )
    return queue_job(
        factory,
        audit,
        who,
        action="concept.script",
        kind=JobKind.CONCEPT_GENERATE,
        payload={"concept_id": str(concept_id)},
        dedupe_key=f"script:{concept_id}",
        subject_type="concept",
        subject_id=concept_id,
        details={"concept_id": str(concept_id)},
    )


@router.get("/concepts", response_model=list[ConceptOut])
def list_concepts(
    factory: FactoryDep, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> list[ConceptOut]:
    with factory() as session:
        rows = list(
            session.scalars(
                select(Concept).order_by(Concept.created_at.desc(), Concept.id).limit(limit)
            )
        )
        cards = storyboard_cards(session, rows)
        return [
            ConceptOut(
                id=c.id,
                pillar=c.pillar,
                summary=c.summary,
                status=c.status,
                score=c.score,
                format=_format_key(format_of(c.data, c.pillar.value)),
                cover_url=cards[c.id][0] if c.id in cards else None,
                shot_count=cards[c.id][1] if c.id in cards else None,
                duration_seconds=cards[c.id][2] if c.id in cards else None,
                coverage_ok=coverage_summary(c.data)[0],
                coverage_missing=coverage_summary(c.data)[1],
                created_at=c.created_at,
            )
            for c in rows
        ]


@router.get("/timelines", response_model=TimelinePage)
def list_timelines(
    factory: FactoryDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    archived: bool = False,
) -> TimelinePage:
    """The lists show scripts in the library (not archived); `archived=true` shows the kho."""
    shelf = Timeline.archived_at.is_not(None) if archived else Timeline.archived_at.is_(None)
    with factory() as session:
        rows = session.execute(
            select(Timeline, Script)
            .join(Script, Timeline.script_id == Script.id)
            .where(shelf)
            .order_by(Timeline.created_at.desc(), Timeline.id)
            .limit(limit)
            .offset(offset)
        ).all()
        total = int(session.scalar(select(func.count()).select_from(Timeline).where(shelf)) or 0)
        return TimelinePage(
            items=[summarize(session, timeline, script) for timeline, script in rows],
            total=total,
            limit=limit,
            offset=offset,
        )


@router.put("/timelines/{timeline_id}/featured", response_model=TimelineSummary)
def set_featured(
    timeline_id: uuid.UUID,
    body: FeaturedIn,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> TimelineSummary:
    """Pin (or unpin) a script so the list shows it first. Only a marker in the report."""
    with factory() as session:
        row = session.execute(
            select(Timeline, Script)
            .join(Script, Timeline.script_id == Script.id)
            .where(Timeline.id == timeline_id)
        ).one_or_none()
        if row is None:
            raise not_found("kịch bản")
        timeline, script = row
        report = dict(timeline.validation_report or {})
        if body.featured and FEATURED_KEY not in report:
            report[FEATURED_KEY] = {
                "by": str(who.user_id),
                "by_name": who.display_name,
                "at": utcnow().isoformat(),
            }
        elif not body.featured:
            report.pop(FEATURED_KEY, None)
        if report != (timeline.validation_report or {}):
            timeline.validation_report = report
        audit.record(
            who,
            "timeline.feature" if body.featured else "timeline.unfeature",
            "timeline",
            timeline_id,
            {"featured": body.featured},
            session=session,
        )
        session.commit()
        session.refresh(timeline)
        return summarize(session, timeline, script)


@router.post("/timelines/{timeline_id}/archive", response_model=TimelineSummary)
def archive_timeline(
    timeline_id: uuid.UUID, factory: FactoryDep, audit: AuditDep, who: PrincipalDep
) -> TimelineSummary:
    """Cất vào kho: take an unrendered script out of the lists (it stays in the library and can
    be restored). A script that has a render is refused; one already archived changes nothing."""
    with factory() as session:
        row = session.execute(
            select(Timeline, Script)
            .join(Script, Timeline.script_id == Script.id)
            .where(Timeline.id == timeline_id)
        ).one_or_none()
        if row is None:
            raise not_found("kịch bản")
        timeline, script = row
        if latest_render(session, timeline.id) is not None:
            raise conflict("script_has_render", "Chỉ cất vào kho được kịch bản chưa dựng.")
        if render_job_active(session, [str(timeline.id)]):  # queued, no RenderJob row yet
            raise conflict(
                "script_rendering",
                "Video của kịch bản này đang được dựng nên không cất vào kho được.",
            )
        if timeline.archived_at is None:
            timeline.archived_at = utcnow()
            audit.record(who, "timeline.archive", "timeline", timeline_id, session=session)
            session.commit()
            session.refresh(timeline)
        return summarize(session, timeline, script)


@router.post("/timelines/{timeline_id}/unarchive", response_model=TimelineSummary)
def unarchive_timeline(
    timeline_id: uuid.UUID, factory: FactoryDep, audit: AuditDep, who: PrincipalDep
) -> TimelineSummary:
    """Lấy lại: put an archived script back in the lists. Not archived: changes nothing."""
    with factory() as session:
        row = session.execute(
            select(Timeline, Script)
            .join(Script, Timeline.script_id == Script.id)
            .where(Timeline.id == timeline_id)
        ).one_or_none()
        if row is None:
            raise not_found("kịch bản")
        timeline, script = row
        if timeline.archived_at is not None:
            timeline.archived_at = None
            audit.record(who, "timeline.unarchive", "timeline", timeline_id, session=session)
            session.commit()
            session.refresh(timeline)
        return summarize(session, timeline, script)


def _timeline_detail(
    session: Session, timeline: Timeline, script: Script, data: dict[str, Any]
) -> TimelineDetail:
    return TimelineDetail(
        **summarize(session, timeline, script).model_dump(),
        updated_at=timeline.updated_at,
        caption=data.get("caption"),
        hashtags=[str(tag) for tag in data.get("hashtags") or []],
        data=data,
        validation_report=timeline.validation_report,
        lineage=build_lineage(session, timeline),
    )


@router.get("/timelines/{timeline_id}", response_model=TimelineDetail)
def get_timeline(timeline_id: uuid.UUID, factory: FactoryDep) -> TimelineDetail:
    with factory() as session:
        timeline = session.get(Timeline, timeline_id)
        if timeline is None:
            raise not_found("bản nháp")
        script = session.get(Script, timeline.script_id)
        assert script is not None
        data = timeline.data if isinstance(timeline.data, dict) else {}
        return _timeline_detail(session, timeline, script, data)


def _overlay_placement(overlay: dict[str, Any], idx: int) -> Placement | None:
    """The stored placement of a text overlay (None when it has none); a malformed one is a 400."""
    if overlay.get("placement") is None:
        return None
    try:
        return Placement.model_validate(overlay["placement"])
    except ValidationError as exc:
        raise ApiError(
            400,
            "text_placement",
            f"Vị trí/cỡ/độ xoay của văn bản tại vị trí {idx} không hợp lệ: "
            f"{'.'.join(str(part) for part in exc.errors()[0]['loc'])}.",
        ) from exc


@router.patch("/timelines/{timeline_id}/text", response_model=TimelineDetail)
def edit_timeline_text(
    timeline_id: uuid.UUID,
    body: EditTextIn,
    factory: FactoryDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> TimelineDetail:
    """Sửa trực tiếp hook/caption của một timeline/script khi chưa được duyệt."""
    if body.hook is None and body.caption is None and body.voiceover_script is None:
        raise ApiError(
            400, "empty_edit", "Cần cung cấp chữ mở đầu, caption hoặc lời đọc để chỉnh sửa."
        )

    new_hook = body.hook.strip() if body.hook is not None else None
    new_caption = body.caption.strip() if body.caption is not None else None
    new_voiceover = (
        "\n".join(line.strip() for line in body.voiceover_script.strip().splitlines())
        if body.voiceover_script is not None
        else None
    )

    if new_hook is not None:
        if not new_hook:
            raise ApiError(400, "blank_hook", "Chữ mở đầu không được để trống.")
        if len(new_hook) > 160:
            raise ApiError(400, "hook_too_long", "Chữ mở đầu vượt quá độ dài tối đa 160 ký tự.")
        words_count = _words(new_hook)
        if words_count > MAX_HOOK_WORDS:
            raise ApiError(
                400,
                "hook_too_many_words",
                f"Chữ mở đầu có {words_count} từ; tối đa {MAX_HOOK_WORDS} từ.",
            )

    if new_caption is not None:
        if not new_caption:
            raise ApiError(400, "blank_caption", "Caption không được để trống.")
        if len(new_caption) > MAX_CAPTION_CHARS:
            raise ApiError(
                400,
                "caption_too_long",
                f"Caption vượt quá độ dài tối đa {MAX_CAPTION_CHARS} ký tự.",
            )

    if new_voiceover is not None:
        if not new_voiceover:
            raise ApiError(400, "blank_voiceover_script", "Lời đọc không được để trống.")
        if len(new_voiceover) > 300:
            raise ApiError(400, "invalid_voiceover", "Lời đọc vượt quá độ dài tối đa 300 ký tự.")

    with factory() as session:
        timeline = session.get(Timeline, timeline_id)
        if timeline is None:
            raise not_found("bản nháp")

        script = session.get(Script, timeline.script_id)
        assert script is not None

        # Kiểm tra trạng thái: Không được sửa khi đã được duyệt
        approved_render = session.scalars(
            select(RenderJob.id).where(
                RenderJob.timeline_id == timeline_id,
                RenderJob.status == RenderStatus.APPROVED,
            )
        ).first()
        if approved_render is not None:
            raise ApiError(
                409,
                "timeline_approved",
                "Bản nháp đã được duyệt đạt chuẩn; không thể sửa nội dung.",
            )

        data = dict(timeline.data) if isinstance(timeline.data, dict) else {}
        old_voiceover: dict[str, Any] = ((data.get("tracks") or {}).get("audio") or {}).get(
            "voiceover"
        ) or {}
        if new_voiceover is not None:
            if not old_voiceover.get("enabled"):
                raise ApiError(
                    409, "voiceover_not_planned", "Bản nháp này không có lời đọc để sửa."
                )
            problems = _voiceover_problems(new_voiceover, old_voiceover)
            if problems:
                raise ApiError(400, "invalid_voiceover", problems)

        # Kiểm tra tên món
        terms = approved_menu_terms(session)
        if not terms:
            raise ApiError(409, "brand_menu_missing", MENU_MISSING_MESSAGE)

        claims = [c for c in data.get("claims") or [] if isinstance(c, dict)]
        declared: set[str] = set()
        for c in claims:
            if c.get("kind") == "dish_name" and c.get("dish_name"):
                declared |= find_dish_mentions(str(c["dish_name"]), terms)

        check_hook = new_hook if new_hook is not None else data.get("hook", "")
        check_caption = new_caption if new_caption is not None else data.get("caption", "")

        checked = [("chữ mở đầu", check_hook), ("caption", check_caption)]
        if new_voiceover is not None:
            checked.append(("lời đọc", new_voiceover))
        for field_label, field_text in checked:
            undeclared = sorted(find_dish_mentions(field_text, terms) - declared)
            if undeclared:
                raise ApiError(
                    400,
                    "undeclared_dish_name",
                    f"Tên món '{undeclared[0]}' xuất hiện trong {field_label} "
                    "nhưng chưa được xác thực tương ứng.",
                )

        before = {
            "hook": data.get("hook"),
            "caption": data.get("caption"),
            "voiceover_script": old_voiceover.get("script"),
        }

        font = find_font(settings)
        layouter = TextLayouter(
            PillowMeasure(font) if font is not None else ApproxMeasure(),
            balance=settings.render_text_looks,
        )

        if new_hook is not None:
            # the new hook takes the place of the hook overlay: it is checked where that one sits
            hook_overlay: dict[str, Any] = next(
                (
                    o
                    for o in (data.get("tracks") or {}).get("text") or []
                    if o.get("style") == "hook_primary" and o.get("start_ms") == 0
                ),
                {},
            )
            hook_position = hook_overlay.get("position")
            hook_layout = layouter.layout(
                new_hook,
                "hook_primary",
                hook_position if hook_position in POSITION_ANCHORS else None,
                _overlay_placement(hook_overlay, 0),
            )
            if not hook_layout.fits:
                raise ApiError(
                    400,
                    "text_safe_zone",
                    f"Chữ mở đầu không vừa vùng an toàn trên khung hình: "
                    f"{'; '.join(hook_layout.problems)}",
                )

        if new_hook is not None:
            data["hook"] = new_hook
            script.hook = new_hook
            if "tracks" in data and isinstance(data["tracks"], dict):
                tracks = dict(data["tracks"])
                if "text" in tracks and isinstance(tracks["text"], list):
                    new_text_tracks = []
                    for overlay in tracks["text"]:
                        ov = dict(overlay)
                        if ov.get("style") == "hook_primary" and ov.get("start_ms") == 0:
                            ov["text"] = new_hook
                            phrase = ov.get("highlight_text")
                            if ov.get("animation") == "highlight" and (
                                not isinstance(phrase, str) or phrase not in new_hook
                            ):
                                # the phrase is gone: plain text again (a stale highlight
                                # would make the stored timeline invalid)
                                ov.pop("animation", None)
                                ov.pop("highlight_text", None)
                        new_text_tracks.append(ov)
                    tracks["text"] = new_text_tracks
                    data["tracks"] = tracks

        if new_caption is not None:
            data["caption"] = new_caption
            script.caption = new_caption

        if new_voiceover is not None:
            tracks = dict(data.get("tracks") or {})
            audio = dict(tracks.get("audio") or {})
            audio["voiceover"] = {**old_voiceover, "script": new_voiceover}
            tracks["audio"] = audio
            data["tracks"] = tracks

        total_duration = duration_of(data)
        for idx, overlay in enumerate((data.get("tracks") or {}).get("text") or []):
            otext = overlay.get("text", "")
            ostyle = overlay.get("style", "body")
            ostart = overlay.get("start_ms", 0)
            oend = overlay.get("end_ms", 0)
            if oend <= ostart or (total_duration > 0 and oend > total_duration):
                raise ApiError(
                    400,
                    "text_timing",
                    f"Văn bản tại vị trí {idx} có thời gian không hợp lệ ({ostart}-{oend} ms trên bản nháp {total_duration} ms).",
                )
            oposition = overlay.get("position")
            oplacement = _overlay_placement(overlay, idx)
            olayout = layouter.layout(
                otext,
                ostyle,
                oposition if oposition in POSITION_ANCHORS else None,
                oplacement,
            )
            if not olayout.fits:
                raise ApiError(
                    400,
                    "text_safe_zone",
                    f"Văn bản '{otext[:20]}' không vừa vùng an toàn: {'; '.join(olayout.problems)}",
                )

        timeline.data = data
        timeline.validation_report = {
            **(timeline.validation_report or {}),
            "text_edited_at": utcnow().isoformat(),
        }

        # Đánh dấu các bản dựng cũ cần dựng lại (không cho duyệt bản không còn khớp văn bản)
        renders = session.scalars(
            select(RenderJob).where(
                RenderJob.timeline_id == timeline_id,
                RenderJob.status.in_((RenderStatus.AWAITING_HUMAN_REVIEW, *_IN_FLIGHT)),
            )
        ).all()
        now = utcnow()
        invalidated_ids: list[str] = []
        for r in renders:
            r.status = RenderStatus.REVISION_REQUESTED
            r.last_error = "Nội dung chữ mở đầu/caption đã được chỉnh sửa; cần dựng lại bản mới."
            r.status_changed_at = now
            r.updated_at = now
            invalidated_ids.append(str(r.id))

        # What the owner changed in the wording, one text_edit per field that really changed (the
        # lessons learn from the words; an edit to the same words teaches nothing).
        changed = [
            (target, old, new)
            for target, old, new in (
                ("hook", before["hook"], new_hook),
                ("caption", before["caption"], new_caption),
                ("voiceover", before["voiceover_script"], new_voiceover),
            )
            if new is not None and new != old
        ]
        batch = uuid.uuid4() if len(changed) > 1 else None
        for number, (target, old, new) in enumerate(changed):
            row = record_feedback_event(
                session,
                FeedbackEventIn(
                    source="editor",
                    kind="text_edit",
                    concept_id=script.concept_id,
                    timeline_id=timeline_id,
                    target_ref=target,
                    before={"text": old},
                    after={"text": new},
                    batch_id=batch,
                ),
                who,
            )
            row.created_at = now + timedelta(microseconds=number)  # the clock can be coarse

        audit.record(
            who,
            action="timeline.edit_text",
            subject_type="timeline",
            subject_id=timeline_id,
            details={
                "script_id": str(timeline.script_id),
                "before": before,
                "after": {
                    "hook": data.get("hook"),
                    "caption": data.get("caption"),
                    "voiceover_script": (
                        ((data.get("tracks") or {}).get("audio") or {}).get("voiceover") or {}
                    ).get("script"),
                },
                "invalidated_renders": invalidated_ids,
            },
            session=session,
        )
        session.commit()
        session.refresh(timeline)
        session.refresh(script)

        return _timeline_detail(session, timeline, script, data)


@router.get("/timelines/{timeline_id}/lineage", response_model=Lineage)
def get_lineage(timeline_id: uuid.UUID, factory: FactoryDep) -> Lineage:
    """Draft -> clips -> scenes -> source videos (what each shot was cut from)."""
    with factory() as session:
        timeline = session.get(Timeline, timeline_id)
        if timeline is None:
            raise not_found("bản nháp")
        return build_lineage(session, timeline)


@router.post("/scripts/{script_id}/render", response_model=JobOut, status_code=202)
def render_script(
    script_id: uuid.UUID,
    body: RenderIn,
    factory: FactoryDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> JobOut:
    """Queue the render pipeline for the script's latest timeline.

    Refused up front (409) instead of failing in the worker: a flagged claim awaits a person, the
    concept awaits review, or the draft already has a render that is approved or waiting for a
    decision. The voice-over recording is chosen by upload id, never by path."""
    with factory() as session:
        timeline = session.scalars(
            select(Timeline)
            .where(Timeline.script_id == script_id)
            .order_by(Timeline.created_at.desc(), Timeline.id)
            .limit(1)
        ).first()
        if timeline is None:
            raise not_found("kịch bản")
        validate_render_gates(session, timeline)
        timeline_id = timeline.id
        data = timeline.data if isinstance(timeline.data, dict) else {}
        voiceover = (data.get("tracks") or {}).get("audio", {}).get("voiceover") or {}
    directory = f"inbox/voiceover/{timeline_id}"
    recording = None
    if body.voiceover_upload_id is not None:
        recording = locate_upload(settings, directory, body.voiceover_upload_id, AUDIO_TYPES)
        if recording is None:
            raise not_found("bản ghi âm")
    elif voiceover.get("enabled"):
        recording = latest_upload(settings, directory, AUDIO_TYPES)
    relative = relative_to_root(settings, recording) if recording is not None else None
    kind, payload, key = render_job_spec(timeline_id, voiceover_audio=relative)
    return queue_job(
        factory,
        audit,
        who,
        action="render.enqueue",
        kind=kind,
        payload=payload,
        dedupe_key=key,
        subject_type="timeline",
        subject_id=timeline_id,
        details={"script_id": str(script_id), "voiceover": relative is not None},
        unarchive_timeline_id=timeline_id,
    )
