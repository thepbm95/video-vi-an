"""Google Flow work packages (phase B, W1): prepare what staff need to make a missing shot.

Flow runs in the owner's own Chrome session, so this only PREPARES a package (prompt, the real
start and end frames from scenes of the library, the cost, the agreement) in a folder under the
data root and in `Concept.data["flow_jobs"]`; the owner makes and saves the clip. Without the
agreement to the cost nothing is written. Every package and every "Bỏ qua" is an `ai_suggestion`
feedback event.

A package is made for a missing shot of an idea (W1) or, since W3, for a PLACE in a script
(`POST /timelines/{id}/flow-jobs`): the frames are then the pictures of the two scenes beside the
place, and when the clip comes back it is put there (`flow/intake.py`). The scene names no dish.
"""

import shutil
import uuid
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.api.audit import AuditService
from vian_studio.api.auth import Principal
from vian_studio.api.dependencies import AuditDep, FactoryDep, PrincipalDep, SettingsDep
from vian_studio.api.errors import conflict, not_found
from vian_studio.api.media import resolve_asset
from vian_studio.api.queueing import queue_job
from vian_studio.api.routes.storyboard import coverage_view
from vian_studio.api.routes.timelines_edit import _editable
from vian_studio.api.schemas import JobOut
from vian_studio.api.uploads import VIDEO_TYPES, looks_like_video, store_upload
from vian_studio.config import Settings
from vian_studio.domain.enums import ConceptStatus, EvidenceStatus, JobKind, SourceOrigin
from vian_studio.feedback_events.schemas import FeedbackEventIn
from vian_studio.feedback_events.service import record_feedback_event
from vian_studio.flow.spec import (
    BALANCE_NOTE,
    COST_CREDITS,
    COST_LABEL,
    FLOW_JOBS_KEY,
    OWNER_STEPS,
    WARNINGS,
    FlowFrame,
    FlowJob,
    FlowSpecError,
    build_flow_job,
    job_data,
    write_package,
)
from vian_studio.flow.templates import SITUATIONS
from vian_studio.models import Concept, Scene, Script, Timeline
from vian_studio.models.base import utcnow
from vian_studio.planning.schemas import split_concept_data
from vian_studio.repositories import BrandSnapshotRepository
from vian_studio.sources.origin import origin_label
from vian_studio.sources.storage import INBOX_VIDEO

router = APIRouter(tags=["flow"])

OPEN_STATUSES = (ConceptStatus.PROPOSED, ConceptStatus.SHORTLISTED)
SITUATION_KEYS = tuple(situation.key for situation in SITUATIONS)


# ---------------------------------------------------------------------------------- bodies


class FlowSituationOut(BaseModel):
    key: str
    label: str
    seconds: int
    use_when: str
    risk: str


class FlowOptionsOut(BaseModel):
    """What staff pick from, and what Flow costs (the balance is not readable from Flow)."""

    situations: list[FlowSituationOut]
    cost_credits: int
    cost_label: str
    balance: str
    owner_steps: list[str]
    warnings: list[str]


class FrameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scene_id: uuid.UUID
    # 1-based; left out: the middle keyframe of the scene (the picture the storyboard shows)
    keyframe: Annotated[int, Field(ge=1)] | None = None


class FlowShotIn(BaseModel):
    """What staff choose for ONE missing shot (the agreement to the cost is given once, apart)."""

    model_config = ConfigDict(extra="forbid")

    shot_index: Annotated[int, Field(ge=0)]
    situation: str
    # A dish of the verified menu, or empty: the prompt never names a dish the menu lacks.
    dish: Annotated[str, Field(max_length=120)] | None = None
    start: FrameIn
    end: FrameIn

    @field_validator("situation")
    @classmethod
    def _known_situation(cls, value: str) -> str:
        if value not in SITUATION_KEYS:
            raise ValueError("Tình huống Flow này không có trong danh sách.")
        return value


class FlowJobIn(FlowShotIn):
    # Flow costs turns of the account: nothing is prepared until staff agreed to that.
    confirm_cost: bool = False


class TimelineFlowJobIn(BaseModel):
    """What staff choose for a place in a video: where the clip goes and what it shows. The two
    frames are the scenes beside the place, and the scene names no dish, so neither is given."""

    model_config = ConfigDict(extra="forbid")

    # Where the new scene goes, counted as `insert_scene` counts (0 = first): it comes after the
    # scene before this number and before the one at it.
    insert_at: Annotated[int, Field(ge=0)]
    situation: str
    confirm_cost: bool = False

    @field_validator("situation")
    @classmethod
    def _known_situation(cls, value: str) -> str:
        if value not in SITUATION_KEYS:
            raise ValueError("Tình huống Flow này không có trong danh sách.")
        return value


class FlowJobsOut(BaseModel):
    concept_id: uuid.UUID
    jobs: list[FlowJob]


# ---------------------------------------------------------------------------------- helpers


def stored_jobs(data: dict[str, Any] | None) -> list[FlowJob]:
    raw = split_concept_data(data)[1].get(FLOW_JOBS_KEY)
    jobs: list[FlowJob] = []
    for item in raw if isinstance(raw, list) else []:
        try:
            jobs.append(FlowJob.model_validate(item))
        except ValidationError:
            continue
    return jobs


def _concept(session: Session, concept_id: uuid.UUID) -> Concept:
    concept = session.get(Concept, concept_id)
    if concept is None:
        raise not_found("ý tưởng")
    return concept


def _frame(
    session: Session,
    factory: sessionmaker[Session],
    settings: Settings,
    body: FrameIn,
    label: str,
) -> tuple[FlowFrame, Path]:
    scene = session.get(Scene, body.scene_id)
    count = len(scene.keyframes or []) if scene is not None else 0
    if scene is None or count < 1:
        raise conflict(
            "flow_frame_missing",
            f"Cảnh làm {label} không có ảnh khung trong kho: Thiếu ở nguồn.",
        )
    keyframe = body.keyframe if body.keyframe is not None else (count + 1) // 2
    media = (
        resolve_asset(factory, settings, f"keyframe-{scene.id}-{keyframe}")
        if keyframe <= count
        else None
    )
    if media is None:
        raise conflict(
            "flow_frame_missing",
            f"Ảnh khung làm {label} không còn trong kho: Thiếu ở nguồn.",
        )
    return FlowFrame(scene_id=scene.id, keyframe=keyframe), media.path


def _frame_dict(frame: FlowFrame) -> dict[str, Any]:
    return {"scene_id": str(frame.scene_id), "keyframe": frame.keyframe}


# ---------------------------------------------------------------------------------- routes


@router.get("/flow/options", response_model=FlowOptionsOut)
def flow_options() -> FlowOptionsOut:
    """The situations a Flow prompt can follow, the cost and the steps the owner does by hand."""
    return FlowOptionsOut(
        situations=[
            FlowSituationOut(
                key=s.key, label=s.label, seconds=s.seconds, use_when=s.use_when, risk=s.risk
            )
            for s in SITUATIONS
        ],
        cost_credits=COST_CREDITS,
        cost_label=COST_LABEL,
        balance=BALANCE_NOTE,
        owner_steps=list(OWNER_STEPS),
        warnings=list(WARNINGS),
    )


@router.get("/concepts/{concept_id}/flow-jobs", response_model=FlowJobsOut)
def list_flow_jobs(concept_id: uuid.UUID, factory: FactoryDep) -> FlowJobsOut:
    with factory() as session:
        concept = _concept(session, concept_id)
        return FlowJobsOut(concept_id=concept_id, jobs=stored_jobs(concept.data))


def prepare_flow_job(
    session: Session,
    factory: sessionmaker[Session],
    settings: Settings,
    audit: AuditService,
    who: Principal,
    concept: Concept,
    body: FlowJobIn,
) -> FlowJob:
    """Prepare the package of one missing shot of `concept`: check it may be made, write its
    folder, add the package, the `ai_suggestion` event and the audit record to `session`. The
    caller commits (and then keeps the folder) or rolls back and calls `remove_package`."""
    if concept.status not in OPEN_STATUSES:
        raise conflict(
            "concept_not_open",
            "Ý tưởng không còn ở bước lập bảng phân cảnh "
            f"(đang ở trạng thái {concept.status.value}).",
        )
    concept_id = concept.id
    extras = split_concept_data(concept.data)[1]
    coverage = coverage_view(extras)
    if coverage is None or coverage.ok:
        raise conflict(
            "flow_nothing_missing",
            "Ý tưởng này không có cảnh thiếu để tạo bằng Flow: hãy kiểm kho trước.",
        )
    gap = next((m for m in coverage.missing if m.shot_index == body.shot_index), None)
    if gap is None:
        raise conflict("flow_shot_not_missing", "Cảnh này không nằm trong danh sách cảnh thiếu.")
    if not body.confirm_cost:
        raise conflict(
            "flow_cost_unconfirmed",
            f"Tạo bằng AI Flow tốn {COST_LABEL}: chỉ chuẩn bị gói khi bạn đồng ý dùng lượt.",
        )
    existing = stored_jobs(concept.data)
    if any(
        j.timeline_id is None and j.shot_index == body.shot_index and j.status == "waiting_owner"
        for j in existing
    ):
        raise conflict(
            "flow_job_exists",
            "Cảnh này đã có gói Flow đang chờ bạn chạy: hãy Bỏ qua gói đó nếu muốn làm lại.",
        )
    items = BrandSnapshotRepository(session).approved_menu_items()
    menu = {
        item.canonical_name: [a for a in item.aliases if isinstance(a, str)]
        for item in items
        if item.status is EvidenceStatus.VERIFIED
    }
    start, start_file = _frame(session, factory, settings, body.start, "khung đầu")
    end, end_file = _frame(session, factory, settings, body.end, "khung cuối")
    try:
        job = build_flow_job(
            job_id=uuid.uuid4(),
            concept_id=concept_id,
            shot_index=body.shot_index,
            shot_description=gap.description,
            situation=body.situation,
            dish=body.dish,
            menu=menu,
            start=start,
            end=end,
            confirm_cost=body.confirm_cost,
            created_at=utcnow(),
            created_by=who.display_name,
            place=settings.flow_place,
        )
    except FlowSpecError as exc:
        raise conflict("flow_spec_refused", str(exc)) from exc
    return _store_package(
        session,
        settings,
        audit,
        who,
        concept,
        existing,
        job,
        start_file,
        end_file,
        place={"shot_index": body.shot_index},
        audit_details={"shot": body.shot_index},
    )


def _store_package(
    session: Session,
    settings: Settings,
    audit: AuditService,
    who: Principal,
    concept: Concept,
    existing: list[FlowJob],
    job: FlowJob,
    start_file: Path,
    end_file: Path,
    *,
    place: dict[str, Any],
    audit_details: dict[str, Any],
    event_after: dict[str, Any] | None = None,
) -> FlowJob:
    """Write the folder of `job`, add the package to the idea, the `ai_suggestion` event (`place`:
    where it points: a shot, or a video and clip) and the audit record. The caller commits."""
    concept_id = concept.id
    job = write_package(settings.data_root, job, start_file, end_file)
    try:
        data = dict(concept.data or {})
        data[FLOW_JOBS_KEY] = [
            *(job_data(j) for j in existing),
            job_data(job),
        ]
        concept.data = data
        record_feedback_event(
            session,
            FeedbackEventIn(
                source="create",
                kind="ai_suggestion",
                concept_id=concept_id,
                target_ref=f"flow:{job.id}",
                verdict="hop",
                reason_codes=["flow", job.situation],
                after={
                    "job_id": str(job.id),
                    "situation": job.situation,
                    "dish": job.dish,
                    "cost_credits": job.cost_credits,
                    "cost_confirmed": True,
                    "start": _frame_dict(job.start),
                    "end": _frame_dict(job.end),
                    **(event_after or {}),
                },
                **place,
            ),
            who,
        )
        audit.record(
            who,
            "flow.prepare",
            "concept",
            concept_id,
            {"job": str(job.id), "situation": job.situation, **audit_details},
            session=session,
        )
    except BaseException:
        remove_package(settings.data_root, job)
        raise
    return job


@router.post("/concepts/{concept_id}/flow-jobs", response_model=FlowJob)
def create_flow_job(
    concept_id: uuid.UUID,
    body: FlowJobIn,
    factory: FactoryDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> FlowJob:
    """Prepare the Flow package for one missing shot of an idea: its prompt, its two real frames,
    the cost. Only after staff agreed to the cost (`confirm_cost`); otherwise nothing is made."""
    with factory() as session:
        concept = _concept(session, concept_id)
        job = prepare_flow_job(session, factory, settings, audit, who, concept, body)
        try:
            session.commit()
        except BaseException:
            session.rollback()
            remove_package(settings.data_root, job)
            raise
    return job


# ---------------------------------------------------------------------------- a place in a video


def _nearest_keyframe(scene: Scene, at_ms: int) -> int:
    """The 1-based keyframe of `scene` closest to the moment `at_ms` of its source clip (the
    keyframes are spread from the start to the end of the scene)."""
    count = len(scene.keyframes or [])
    span = scene.end_ms - scene.start_ms
    if count <= 1 or span <= 0:
        return 1
    ratio = min(max((at_ms - scene.start_ms) / span, 0.0), 1.0)
    return round(ratio * (count - 1)) + 1


def _clips_of(timeline: Timeline) -> list[dict[str, Any]]:
    data = timeline.data if isinstance(timeline.data, dict) else {}
    video = (data.get("tracks") or {}).get("video")
    return [clip for clip in video or [] if isinstance(clip, dict)]


def _place_frame(
    session: Session,
    factory: sessionmaker[Session],
    settings: Settings,
    clip: dict[str, Any],
    edge: str,
    label: str,
) -> tuple[FlowFrame, Path]:
    """The real picture of the scene of `clip` nearest its `edge` ("out": where the clip ends,
    "in": where it starts)."""
    try:
        scene_id = uuid.UUID(str(clip["scene_id"]))
    except (KeyError, ValueError):
        raise conflict(
            "flow_frame_missing", f"Cảnh làm {label} không còn trong kho: Thiếu ở nguồn."
        ) from None
    scene = session.get(Scene, scene_id)
    at = clip.get("source_out_ms" if edge == "out" else "source_in_ms")
    keyframe = _nearest_keyframe(scene, int(at)) if scene is not None and at is not None else None
    return _frame(session, factory, settings, FrameIn(scene_id=scene_id, keyframe=keyframe), label)


def _place_event(job: FlowJob) -> dict[str, Any]:
    """Where a package's feedback events point: a clip of a video, or a missing shot."""
    if job.timeline_id is not None:
        return {"timeline_id": job.timeline_id, "clip_index": job.insert_at}
    return {"shot_index": job.shot_index}


@router.get("/timelines/{timeline_id}/flow-jobs", response_model=FlowJobsOut)
def list_timeline_flow_jobs(timeline_id: uuid.UUID, factory: FactoryDep) -> FlowJobsOut:
    """The Flow packages made for places in this script."""
    with factory() as session:
        timeline = session.get(Timeline, timeline_id)
        script = session.get(Script, timeline.script_id) if timeline is not None else None
        if timeline is None or script is None:
            raise not_found("bản nháp")
        concept = _concept(session, script.concept_id)
        jobs = [j for j in stored_jobs(concept.data) if j.timeline_id == timeline_id]
        return FlowJobsOut(concept_id=concept.id, jobs=jobs)


def prepare_timeline_flow_job(
    session: Session,
    factory: sessionmaker[Session],
    settings: Settings,
    audit: AuditService,
    who: Principal,
    timeline_id: uuid.UUID,
    body: TimelineFlowJobIn,
) -> FlowJob:
    """Prepare the package of a place in a script: its frames are the pictures of the scenes
    on both sides of the place. The caller commits (and keeps the folder) or rolls back and calls
    `remove_package`."""
    timeline, script = _editable(session, timeline_id)
    clips = _clips_of(timeline)
    if not 1 <= body.insert_at <= len(clips) - 1:
        raise conflict(
            "flow_place_needs_neighbours",
            "Cảnh AI cần nằm giữa hai cảnh có sẵn để lấy ảnh đầu và ảnh cuối thật: "
            f"video đang có {len(clips)} cảnh, hãy chọn vị trí từ 2 đến {max(len(clips), 1)}.",
        )
    if not body.confirm_cost:
        raise conflict(
            "flow_cost_unconfirmed",
            f"Tạo bằng AI Flow tốn {COST_LABEL}: chỉ chuẩn bị gói khi bạn đồng ý dùng lượt.",
        )
    concept = _concept(session, script.concept_id)
    existing = stored_jobs(concept.data)
    if any(
        j.timeline_id == timeline_id
        and j.insert_at == body.insert_at
        and j.status == "waiting_owner"
        for j in existing
    ):
        raise conflict(
            "flow_job_exists",
            "Chỗ này đã có gói Flow đang chờ bạn chạy: hãy Bỏ qua gói đó nếu muốn làm lại.",
        )
    start, start_file = _place_frame(
        session, factory, settings, clips[body.insert_at - 1], "out", "khung đầu"
    )
    end, end_file = _place_frame(
        session, factory, settings, clips[body.insert_at], "in", "khung cuối"
    )
    try:
        job = build_flow_job(
            job_id=uuid.uuid4(),
            concept_id=concept.id,
            shot_index=body.insert_at,
            shot_description=(
                f"Cảnh AI chèn vào vị trí {body.insert_at + 1} của video, giữa hai cảnh đã có"
            ),
            situation=body.situation,
            dish=None,  # a scene an AI made shows no dish of the menu
            menu={},
            start=start,
            end=end,
            confirm_cost=body.confirm_cost,
            created_at=utcnow(),
            created_by=who.display_name,
            place=settings.flow_place,
            timeline_id=timeline_id,
            insert_at=body.insert_at,
        )
    except FlowSpecError as exc:
        raise conflict("flow_spec_refused", str(exc)) from exc
    return _store_package(
        session,
        settings,
        audit,
        who,
        concept,
        existing,
        job,
        start_file,
        end_file,
        place=_place_event(job),
        audit_details={"timeline": str(timeline_id), "insert_at": body.insert_at},
        event_after={"insert_at": body.insert_at},
    )


@router.post("/timelines/{timeline_id}/flow-jobs", response_model=FlowJob)
def create_timeline_flow_job(
    timeline_id: uuid.UUID,
    body: TimelineFlowJobIn,
    factory: FactoryDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> FlowJob:
    """Prepare the Flow package for a PLACE in a script (`insert_at`): the prompt, the real pictures
    of the scenes on both sides, the cost. Only after staff agreed to the cost (`confirm_cost`);
    otherwise nothing is made. One waiting package per place. When the clip comes back
    (`.../flow-jobs/{id}/import`) and is indexed it is put in the video at that place."""
    with factory() as session:
        job = prepare_timeline_flow_job(session, factory, settings, audit, who, timeline_id, body)
        try:
            session.commit()
        except BaseException:
            session.rollback()
            remove_package(settings.data_root, job)
            raise
    return job


@router.post(
    "/concepts/{concept_id}/flow-jobs/{job_id}/import",
    response_model=JobOut,
    status_code=202,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {t: {"schema": {"type": "string", "format": "binary"}} for t in VIDEO_TYPES},
        }
    },
)
async def import_flow_clip(
    request: Request,
    concept_id: uuid.UUID,
    job_id: uuid.UUID,
    factory: FactoryDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> JobOut:
    """The clip the owner saved from Flow for a waiting package, as the raw request body
    (`Content-Type: video/mp4`...). The worker imports it as a NEW source clip: sound cut, marked
    "Cảnh do AI tạo" (never evidence of a dish), the package becomes `imported`, and the idea's
    library check runs again once the clip is indexed."""
    with factory() as session:
        concept = _concept(session, concept_id)
        job = next((j for j in stored_jobs(concept.data) if j.id == job_id), None)
    if job is None:
        raise not_found("gói Flow")
    if job.status != "waiting_owner":
        raise conflict("flow_job_not_waiting", "Gói Flow này không còn chờ clip.")
    stored = await store_upload(
        request,
        settings,
        directory=INBOX_VIDEO,
        types=VIDEO_TYPES,
        max_bytes=settings.upload_max_video_bytes,
        sniff=looks_like_video,
    )
    label = origin_label(SourceOrigin.FLOW.value)
    return queue_job(
        factory,
        audit,
        who,
        action="flow.import",
        kind=JobKind.SOURCE_IMPORT,
        payload={
            "upload": stored.relative,
            "caption": f"{label}: {job.shot_description}",
            "origin": SourceOrigin.FLOW.value,
            "origin_ref": {
                "concept_id": str(concept_id),
                "job_id": str(job_id),
                "shot_index": job.shot_index,
                **(
                    {"timeline_id": str(job.timeline_id), "insert_at": job.insert_at}
                    if job.timeline_id is not None
                    else {}
                ),
            },
        },
        dedupe_key=f"source_import:{stored.upload_id}",
        subject_type="concept",
        subject_id=concept_id,
        details={"flow_job": str(job_id), "size": stored.size},
    )


@router.post("/concepts/{concept_id}/flow-jobs/{job_id}/cancel", response_model=FlowJob)
def cancel_flow_job(
    concept_id: uuid.UUID,
    job_id: uuid.UUID,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> FlowJob:
    """ "Bỏ qua": staff will not run this package. The folder stays (nothing is deleted)."""
    with factory() as session:
        concept = _concept(session, concept_id)
        jobs = stored_jobs(concept.data)
        job = next((j for j in jobs if j.id == job_id), None)
        if job is None:
            raise not_found("gói Flow")
        if job.status != "waiting_owner":
            raise conflict("flow_job_not_waiting", "Gói Flow này không còn chờ chạy.")
        cancelled = job.model_copy(update={"status": "cancelled"})
        data = dict(concept.data or {})
        data[FLOW_JOBS_KEY] = [job_data(cancelled if j.id == job_id else j) for j in jobs]
        concept.data = data
        record_feedback_event(
            session,
            FeedbackEventIn(
                source="create",
                kind="ai_suggestion",
                concept_id=concept_id,
                target_ref=f"flow:{job.id}",
                verdict="bo",
                reason_codes=["flow", job.situation],
                before={"status": "waiting_owner"},
                after={"job_id": str(job.id), "status": "cancelled"},
                **_place_event(job),
            ),
            who,
        )
        audit.record(
            who, "flow.cancel", "concept", concept_id, {"job": str(job_id)}, session=session
        )
        session.commit()
    return cancelled


def remove_package(data_root: Path, job: FlowJob) -> None:
    if job.folder:
        shutil.rmtree(data_root / job.folder, ignore_errors=True)
