"""Báo sai: staff report a wrong script; the report becomes a lesson ("bài học") that scene
search and the planner learn from (intelligence/corrections.py). Retiring a lesson removes all
its effects. A report may also queue one rewrite of the idea ("Gửi và làm lại") or delete the
script ("Gửi và xoá kịch bản"). Errors are in Vietnamese; every mutation is audited in its own
transaction."""

import logging
import shutil
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, selectinload

from vian_studio.api.dependencies import AuditDep, FactoryDep, PrincipalDep, SettingsDep
from vian_studio.api.errors import ApiError, conflict, not_found
from vian_studio.api.lineage import claimed_dishes, scene_dishes, timeline_clips
from vian_studio.api.media import media_url
from vian_studio.api.routes.planning import render_job_active
from vian_studio.api.schemas import JobOut, job_out
from vian_studio.config import DEFAULT_PROJECT_ID, Settings, resolve_under_data_root
from vian_studio.domain.enums import (
    ConceptStatus,
    FeedbackEffect,
    FeedbackKind,
    JobKind,
    JobStatus,
    RenderStatus,
)
from vian_studio.domain.errors import UnsafePathError
from vian_studio.domain.menu_messages import MENU_MISSING_MESSAGE
from vian_studio.feedback_events.schemas import FeedbackEventIn, FeedbackEventOut
from vian_studio.feedback_events.schemas import FeedbackKind as EventKind
from vian_studio.feedback_events.service import list_feedback_events, record_feedback_event
from vian_studio.intelligence.corrections import dish_key, verified_menu
from vian_studio.jobs.service import enqueue_in_session
from vian_studio.models import (
    Concept,
    FeedbackItem,
    FeedbackScene,
    Job,
    RenderJob,
    Review,
    Scene,
    SceneUsage,
    Script,
    Timeline,
)
from vian_studio.planning.schemas import ConceptDraft, split_concept_data
from vian_studio.rendering.validator import approved_menu_terms

logger = logging.getLogger(__name__)
router = APIRouter(tags=["feedback"])

MAX_REASON_CHARS = 1000
# The body itself is bounded too: a huge reason is refused before it is even trimmed.
MAX_REASON_BODY_CHARS = 4000
SCENES_REQUIRED = frozenset({FeedbackKind.WRONG_DISH, FeedbackKind.BAD_CUT})


class FeedbackSceneIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scene_id: uuid.UUID
    # What the scene was wrongly taken for; left out, the dishes it is taken for now are used.
    wrong_dish: str | None = Field(default=None, max_length=255)
    # The right dish (a dish of the approved menu) ...
    right_dish: str | None = Field(default=None, max_length=255)
    # ... or "Không rõ".
    unknown: bool = False


class FeedbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: FeedbackKind
    # At most MAX_REASON_CHARS once the surrounding spaces are cut (checked in the handler, in
    # plain words).
    reason: str = Field(max_length=MAX_REASON_BODY_CHARS)
    scenes: list[FeedbackSceneIn] = Field(default_factory=list, max_length=40)
    # "Chỉ gửi" / "Gửi và làm lại" / "Gửi và xoá kịch bản"
    action: Literal["none", "redo", "delete"] = "none"


class FeedbackSceneOut(BaseModel):
    scene_id: uuid.UUID
    wrong_dish: str | None = None
    right_dish: str | None = None
    effect: FeedbackEffect
    keyframe_url: str | None = None


class FeedbackOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    created_by: str
    kind: FeedbackKind
    reason: str
    timeline_id: uuid.UUID | None = None
    concept_id: uuid.UUID | None = None
    # Title of the script while it still exists (None once it was deleted).
    script_title: str | None = None
    active: bool
    scenes: list[FeedbackSceneOut]


class FeedbackPage(BaseModel):
    items: list[FeedbackOut]
    total: int
    limit: int
    offset: int


class FeedbackResult(BaseModel):
    feedback: FeedbackOut
    job: JobOut | None = None  # the rewrite queued by "Gửi và làm lại"
    deleted: bool = False  # "Gửi và xoá kịch bản"


class TimelineDeleted(BaseModel):
    deleted: bool = True  # "Xoá" from the library: no reason, no lesson


_ACTIVE = (JobStatus.QUEUED, JobStatus.RUNNING)

AUDIT_ACTIONS = {"none": "feedback.create", "redo": "timeline.redo", "delete": "timeline.delete"}


def _menu_names(session: Session) -> dict[str, str]:
    """dish_key of every name and alias of the approved menu's VERIFIED dishes -> canonical name
    (the same dishes `scene_dishes` shows staff)."""
    names: dict[str, str] = {}
    for canonical, aliases in verified_menu(session):
        for label in (canonical, *aliases):
            names.setdefault(dish_key(label), canonical)
    return names


def _scene_rows(session: Session, timeline: Timeline, body: FeedbackIn) -> list[FeedbackScene]:
    """The scene rows of a report, validated (raises ApiError 422 in plain words)."""
    data = timeline.data if isinstance(timeline.data, dict) else {}
    in_script = {str(clip.get("scene_id")) for clip in timeline_clips(data)}
    chosen: dict[uuid.UUID, FeedbackSceneIn] = {}
    for item in body.scenes:
        chosen.setdefault(item.scene_id, item)
    if body.kind in SCENES_REQUIRED and not chosen:
        raise ApiError(
            422, "feedback_scenes_required", "Hãy chọn ít nhất một cảnh sai trên dải cảnh."
        )
    if any(str(scene_id) not in in_script for scene_id in chosen):
        raise ApiError(
            422,
            "feedback_scene_not_in_script",
            "Có cảnh không thuộc kịch bản này. Mở lại kịch bản rồi chọn lại cảnh.",
        )
    if body.kind is FeedbackKind.BAD_IDEA or not chosen:
        return []
    scenes = list(
        session.scalars(
            select(Scene).where(Scene.id.in_(list(chosen))).options(selectinload(Scene.tags))
        )
    )
    if len(scenes) != len(chosen):
        raise ApiError(
            422, "feedback_scene_missing", "Có cảnh đã bị xoá khỏi kho nên không báo được."
        )
    if body.kind is not FeedbackKind.WRONG_DISH:
        return [FeedbackScene(scene_id=s, effect=FeedbackEffect.DEMOTE) for s in chosen]
    menu = _menu_names(session)
    # Also the dishes this script's own claims give the scene (an approved claim may be the only
    # thing naming it): removing them overrules that older approval (claim_recheck).
    current = scene_dishes(session, scenes, claimed_dishes(data))
    rows: list[FeedbackScene] = []
    labels_none: list[str | None] = [None]  # no known wrong dish: one row without it
    for scene_id, item in chosen.items():
        named = (item.right_dish or "").strip()
        if item.unknown == bool(named):
            raise ApiError(
                422,
                "feedback_dish_required",
                "Với mỗi cảnh sai món, hãy chọn món đúng hoặc “Không rõ”.",
            )
        right = menu.get(dish_key(named)) if named else None
        if named and right is None:
            raise ApiError(
                422, "feedback_dish_not_on_menu", "Món đúng phải là món trong menu đã duyệt."
            )
        given = (item.wrong_dish or "").strip()
        given = menu.get(dish_key(given), given) if given else ""  # the menu's own name
        wrongs = (
            [given]
            if given
            else [
                dish
                for dish in current.get(scene_id, [])
                if right is None or dish_key(dish) != dish_key(right)
            ]
        )
        if right is not None and any(dish_key(w) == dish_key(right) for w in wrongs):
            raise ApiError(422, "feedback_same_dish", "Món sai và món đúng đang trùng nhau.")
        rows += [
            FeedbackScene(
                scene_id=scene_id, wrong_dish=w, right_dish=right, effect=FeedbackEffect.RELABEL
            )
            for w in (wrongs or labels_none)
        ]
    return rows


def _check_redo(session: Session, kind: FeedbackKind, concept_id: uuid.UUID | None) -> None:
    """A redo scripts the stored idea again (planning.service.redo_script): it needs the idea's
    full payload and an approved menu, and it is no answer to "Ý tưởng không hợp" (the same idea
    would come back). Checked before anything is saved."""
    if kind is FeedbackKind.BAD_IDEA:
        raise conflict(
            "redo_bad_idea",
            "Ý tưởng không hợp thì làm lại cũng ra đúng ý tưởng đó. Muốn ý tưởng khác: tạo ý "
            "tưởng mới ở bước ①.",
        )
    concept = session.get(Concept, concept_id) if concept_id is not None else None
    payload, _ = split_concept_data(concept.data if concept is not None else None)
    try:
        ConceptDraft.model_validate(payload)
    except ValueError as exc:
        raise conflict(
            "redo_unavailable",
            "Kịch bản này không làm lại được vì ý tưởng cũ thiếu dữ liệu. Hãy tạo ý tưởng mới ở "
            "bước ①.",
        ) from exc
    if not approved_menu_terms(session):
        raise ApiError(409, "brand_menu_missing", MENU_MISSING_MESSAGE)


def _redo_key(concept_id: uuid.UUID) -> str:
    """One rewrite per IDEA at a time: two overlapping redos of one idea would race on its status
    and on `Script.version` after a spent Claude call."""
    return f"redo:{concept_id}"


def _queue_redo(
    session: Session, timeline: Timeline, concept_id: uuid.UUID, rows: Sequence[FeedbackScene]
) -> Job:
    """Queue the idea's rewrite, or return the one already active. A QUEUED one also leaves out
    this report's scenes (union); a RUNNING one is left as it is. The lesson flush holds the
    SQLite write lock, so the worker cannot claim the job between this read and the update."""
    excluded = {str(row.scene_id) for row in rows}
    job = enqueue_in_session(
        session,
        JobKind.CONCEPT_GENERATE,
        {
            "redo_of_timeline_id": str(timeline.id),
            "exclude_scene_ids": sorted(excluded),
            # The rewrite still finds the idea if the reported script is deleted meanwhile.
            "concept_id": str(concept_id),
        },
        _redo_key(concept_id),
    )
    if job.status is JobStatus.QUEUED:
        payload = dict(job.payload or {})
        known = {str(s) for s in payload.get("exclude_scene_ids") or []}
        if not excluded <= known:
            payload["exclude_scene_ids"] = sorted(known | excluded)
            job.payload = payload  # reassigned: the JSON column does not track in-place edits
    return job


def _check_delete(session: Session, timeline: Timeline) -> None:
    """Never delete an approved (exported) script, or one with render, voice-over or revision
    work queued or running: "Dựng video" only queues a job keyed on the timeline (the render row
    comes later from the worker), editorial QC is keyed on the render, whatever the render rows
    say, and a "Yêu cầu sửa" (QC or reviewer) rewrite is keyed `revision:<timeline>` and reads
    the timeline when it runs."""
    renders = list(session.scalars(select(RenderJob).where(RenderJob.timeline_id == timeline.id)))
    if any(render.status is RenderStatus.APPROVED for render in renders):
        raise conflict(
            "script_approved",
            "Kịch bản này đã có video được duyệt nên không xoá được. Bạn vẫn có thể “Chỉ gửi” để "
            "hệ thống học.",
        )
    keys = [str(timeline.id), *(str(render.id) for render in renders)]
    if render_job_active(session, keys):
        raise conflict(
            "script_rendering", "Video của kịch bản này đang được dựng; chờ dựng xong rồi mới xoá."
        )
    revising = select(Job.id).where(
        Job.kind == JobKind.CONCEPT_GENERATE,
        Job.status.in_(_ACTIVE),
        Job.dedupe_key == f"revision:{timeline.id}",
    )
    if session.scalars(revising.limit(1)).first() is not None:
        raise conflict(
            "script_revision_pending",
            "Kịch bản này đang được viết lại theo “Yêu cầu sửa”; chờ viết xong rồi mới xoá.",
        )
    voice_jobs = session.execute(
        select(Job.dedupe_key, Job.payload).where(
            Job.kind == JobKind.TTS_GENERATE, Job.status.in_(_ACTIVE)
        )
    )
    if any(
        key == f"tts_preview:{timeline.id}"
        or (isinstance(payload, dict) and payload.get("timeline_id") == str(timeline.id))
        for key, payload in voice_jobs
    ):
        raise conflict(
            "script_voiceover_pending",
            "Lời đọc của kịch bản này đang được làm; chờ xong rồi mới xoá.",
        )


def _delete_script(session: Session, timeline: Timeline) -> list[uuid.UUID]:
    """Delete the timeline, its renders (+ reviews, scene usage), its script when unused and
    archive an idea left without scripts. Returns the renders whose folders go after commit."""
    render_ids = list(
        session.scalars(select(RenderJob.id).where(RenderJob.timeline_id == timeline.id))
    )
    if render_ids:
        session.execute(delete(Review).where(Review.render_id.in_(render_ids)))
        session.execute(delete(SceneUsage).where(SceneUsage.render_id.in_(render_ids)))
        session.execute(delete(RenderJob).where(RenderJob.id.in_(render_ids)))
    script_id = timeline.script_id
    session.execute(delete(Timeline).where(Timeline.id == timeline.id))
    others = select(func.count()).select_from(Timeline).where(Timeline.script_id == script_id)
    if not session.scalar(others):
        concept_id = session.scalar(select(Script.concept_id).where(Script.id == script_id))
        session.execute(delete(Script).where(Script.id == script_id))
        left = select(func.count()).select_from(Script).where(Script.concept_id == concept_id)
        concept = session.get(Concept, concept_id) if concept_id is not None else None
        if concept is not None and not session.scalar(left):
            concept.status = ConceptStatus.ARCHIVED
    return render_ids


def _remove_own_folder(settings: Settings, parent: str, owner: uuid.UUID) -> None:
    """Remove `<parent>/<owner>/` through the data-root guard and only when the path really is
    that folder (a link pointing elsewhere is left alone). Runs after commit, so a file that
    cannot go (in use, no permission) is logged, never an error for the request."""
    try:
        root = resolve_under_data_root(parent, settings=settings)
        path = resolve_under_data_root(f"{parent}/{owner}", settings=settings)
    except UnsafePathError:
        return
    if path.parent != root or path.name != str(owner) or not path.is_dir():
        return

    def warn(_function: object, failed: str, error: BaseException) -> None:
        logger.warning("could not remove %s of %s (%s): %s", failed, owner, parent, error)

    try:
        shutil.rmtree(path, onexc=warn)
    except OSError as error:  # defensive: rmtree reports through `onexc`
        warn(None, str(path), error)


def _remove_script_files(
    settings: Settings, timeline_id: uuid.UUID, render_ids: Sequence[uuid.UUID]
) -> None:
    """`renders/<id>/` of each deleted render and the script's `inbox/voiceover/<timeline>/`."""
    for render_id in render_ids:
        _remove_own_folder(settings, "renders", render_id)
    _remove_own_folder(settings, "inbox/voiceover", timeline_id)


def _outs(session: Session, items: Sequence[FeedbackItem]) -> list[FeedbackOut]:
    scene_ids = {row.scene_id for item in items for row in item.scenes}
    with_frames = (
        {
            scene_id
            for scene_id, frames in session.execute(
                select(Scene.id, Scene.keyframes).where(Scene.id.in_(scene_ids))
            )
            if frames
        }
        if scene_ids
        else set()
    )
    timeline_ids = {item.timeline_id for item in items if item.timeline_id is not None}
    titles: dict[uuid.UUID, str | None] = (
        {
            timeline_id: data.get("title") if isinstance(data, dict) else None
            for timeline_id, data in session.execute(
                select(Timeline.id, Timeline.data).where(Timeline.id.in_(timeline_ids))
            )
        }
        if timeline_ids
        else {}
    )
    return [
        FeedbackOut(
            id=item.id,
            created_at=item.created_at,
            created_by=item.created_by,
            kind=item.kind,
            reason=item.reason,
            timeline_id=item.timeline_id,
            concept_id=item.concept_id,
            script_title=titles.get(item.timeline_id) if item.timeline_id else None,
            active=item.active,
            scenes=[
                FeedbackSceneOut(
                    scene_id=row.scene_id,
                    wrong_dish=row.wrong_dish,
                    right_dish=row.right_dish,
                    effect=row.effect,
                    keyframe_url=media_url("keyframe", row.scene_id, 1)
                    if row.scene_id in with_frames
                    else None,
                )
                for row in item.scenes
            ],
        )
        for item in items
    ]


@router.post("/timelines/{timeline_id}/feedback", response_model=FeedbackResult, status_code=201)
def report_timeline(
    timeline_id: uuid.UUID,
    body: FeedbackIn,
    factory: FactoryDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> FeedbackResult:
    """Báo sai: save the lesson and, in the SAME transaction, queue the rewrite ("redo") or
    delete the script ("delete"); one audit row. A refused action saves nothing."""
    reason = body.reason.strip()
    if not reason:
        raise ApiError(422, "feedback_reason_required", "Hãy ghi lý do báo sai.")
    if len(reason) > MAX_REASON_CHARS:
        raise ApiError(
            422,
            "feedback_reason_too_long",
            f"Lý do dài quá {MAX_REASON_CHARS} ký tự. Hãy viết ngắn lại.",
        )
    deleted_renders: list[uuid.UUID] | None = None
    with factory() as session:
        timeline = session.get(Timeline, timeline_id)
        if timeline is None:
            raise not_found("kịch bản")
        script = session.get(Script, timeline.script_id)
        concept_id = script.concept_id if script is not None else None
        rows = _scene_rows(session, timeline, body)
        if body.action == "redo":
            _check_redo(session, body.kind, concept_id)
        elif body.action == "delete":
            _check_delete(session, timeline)
        item = FeedbackItem(
            created_by=who.display_name,
            kind=body.kind,
            reason=reason,
            timeline_id=timeline.id,
            concept_id=concept_id,
            scenes=rows,
        )
        session.add(item)
        session.flush()
        job = None
        if body.action == "redo" and concept_id is not None:  # _check_redo found the idea
            # A second redo of the same idea while one is queued/running gets that job back.
            job = _queue_redo(session, timeline, concept_id, rows)
        elif body.action == "delete":
            deleted_renders = _delete_script(session, timeline)
        # The structured copy for the project's lessons, in the same transaction.
        record_feedback_event(
            session,
            FeedbackEventIn(
                source="bao_sai",
                kind="report_wrong",
                concept_id=concept_id,
                timeline_id=timeline.id,
                reason_text=reason,
                after={
                    "feedback_item_id": str(item.id),
                    "kind": body.kind.value,
                    "action": body.action,
                    "scenes": len(rows),
                    **({"job_id": str(job.id)} if job is not None else {}),
                },
            ),
            who,
        )
        audit.record(
            who,
            AUDIT_ACTIONS[body.action],
            "timeline",
            timeline_id,
            {
                "feedback_id": str(item.id),
                "kind": body.kind.value,
                "scenes": len(rows),
                **({"job_id": str(job.id)} if job is not None else {}),
            },
            session=session,
        )
        session.commit()
        session.refresh(item)
        out = _outs(session, [item])[0]
        job_view = None
        if job is not None:
            session.refresh(job)
            job_view = job_out(job)
    if deleted_renders is not None:
        _remove_script_files(settings, timeline_id, deleted_renders)
    return FeedbackResult(feedback=out, job=job_view, deleted=body.action == "delete")


@router.post("/timelines/{timeline_id}/delete", response_model=TimelineDeleted)
def delete_timeline(
    timeline_id: uuid.UUID,
    factory: FactoryDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> TimelineDeleted:
    """Xoá in the library: the same guards and removal as "Gửi và xoá kịch bản", but no reason
    and no lesson. One audit row, in the same transaction."""
    with factory() as session:
        timeline = session.get(Timeline, timeline_id)
        if timeline is None:
            raise not_found("kịch bản")
        _check_delete(session, timeline)
        script = session.get(Script, timeline.script_id)
        renders = session.scalar(
            select(func.count()).select_from(RenderJob).where(RenderJob.timeline_id == timeline.id)
        )
        # Written first, while the video still exists: the table keeps no link to it (no foreign
        # key), so the event outlives the video it says was deleted.
        record_feedback_event(
            session,
            FeedbackEventIn(
                source="library",
                kind="timeline_delete",
                concept_id=script.concept_id if script is not None else None,
                timeline_id=timeline.id,
                before={
                    "validation_status": timeline.validation_status.value,
                    "renders": int(renders or 0),
                },
                after={"deleted": True, "via": "library"},
            ),
            who,
        )
        deleted_renders = _delete_script(session, timeline)
        audit.record(
            who,
            AUDIT_ACTIONS["delete"],
            "timeline",
            timeline_id,
            {"via": "library"},
            session=session,
        )
        session.commit()
    _remove_script_files(settings, timeline_id, deleted_renders)
    return TimelineDeleted()


@router.get("/feedback", response_model=FeedbackPage)
def list_feedback(
    factory: FactoryDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    include_retired: bool = False,
) -> FeedbackPage:
    """Lessons, newest first (Cài đặt > Bài học đã ghi)."""
    with factory() as session:
        stmt = select(FeedbackItem)
        count = select(func.count()).select_from(FeedbackItem)
        if not include_retired:
            stmt = stmt.where(FeedbackItem.active.is_(True))
            count = count.where(FeedbackItem.active.is_(True))
        items = list(
            session.scalars(
                stmt.order_by(FeedbackItem.created_at.desc(), FeedbackItem.id)
                .limit(limit)
                .offset(offset)
            )
        )
        return FeedbackPage(
            items=_outs(session, items),
            total=int(session.scalar(count) or 0),
            limit=limit,
            offset=offset,
        )


@router.get("/feedback-events", response_model=list[FeedbackEventOut])
def get_feedback_events(
    factory: FactoryDep,
    timeline_id: uuid.UUID | None = None,
    kind: Annotated[list[EventKind] | None, Query()] = None,
    since: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[FeedbackEventOut]:
    """Read-only: the structured feedback of the project, oldest first (the newest `limit` that
    match). Filter by script (`timeline_id`), kind (repeatable) and `since`."""
    if since is not None and since.tzinfo is None:
        since = since.replace(tzinfo=UTC)
    with factory() as session:
        return list_feedback_events(
            session,
            DEFAULT_PROJECT_ID,
            timeline_id=timeline_id,
            kinds=kind,
            since=since,
            limit=limit,
        )


@router.post("/feedback/{feedback_id}/retire", response_model=FeedbackOut)
def retire_feedback(
    feedback_id: uuid.UUID, factory: FactoryDep, audit: AuditDep, who: PrincipalDep
) -> FeedbackOut:
    """ "Bỏ bài học này": the lesson stays for history but has no effect any more. Retiring an
    already retired lesson changes nothing and writes no second audit row."""
    with factory() as session:
        item = session.get(FeedbackItem, feedback_id)
        if item is None:
            raise not_found("bài học")
        if item.active:
            item.active = False
            record_feedback_event(
                session,
                FeedbackEventIn(
                    source="bao_sai",
                    kind="lesson_retire",
                    concept_id=item.concept_id,
                    timeline_id=item.timeline_id,
                    target_ref=f"lesson:{item.id}",
                    before={"active": True},
                    after={"active": False},
                ),
                who,
            )
            audit.record(
                who,
                "feedback.retire",
                "feedback",
                feedback_id,
                {"was_active": True},
                session=session,
            )
            session.commit()
            session.refresh(item)
        return _outs(session, [item])[0]
