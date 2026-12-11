"""Job status and logs. Every string returned passes through the secret redaction."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from vian_studio.api.dependencies import AuditDep, FactoryDep, PrincipalDep, SettingsDep
from vian_studio.api.errors import ApiError, not_found
from vian_studio.api.queueing import queue_job
from vian_studio.api.routes.planning import validate_render_gates
from vian_studio.api.schemas import JobOut, JobPage, JobStatusCountsOut, is_waiting, job_out
from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.enums import JobKind, JobStatus, RenderStatus, SourceStatus
from vian_studio.domain.errors import UnsafePathError
from vian_studio.jobs.runner import owner_is_dead, sanitize_error
from vian_studio.jobs.schemas import wait_group
from vian_studio.jobs.service import wait_marker, wake_waiting_in_session
from vian_studio.models import Job, RenderJob, SourceVideo, Timeline, VoiceProfile
from vian_studio.models.base import utcnow

router = APIRouter(tags=["jobs"])

LOG_TAIL_BYTES = 64 * 1024
LOG_MAX_LINES = 500


class JobLogs(BaseModel):
    job_id: uuid.UUID
    lines: list[str]
    truncated: bool


@router.get("/jobs", response_model=JobPage)
def list_jobs(
    factory: FactoryDep,
    kind: JobKind | None = None,
    status: JobStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JobPage:
    stmt = select(Job)
    count = select(func.count()).select_from(Job)
    if kind is not None:
        stmt, count = stmt.where(Job.kind == kind), count.where(Job.kind == kind)
    if status is not None:
        stmt, count = stmt.where(Job.status == status), count.where(Job.status == status)
    with factory() as session:
        rows = session.scalars(
            stmt.order_by(Job.created_at.desc(), Job.id).limit(limit).offset(offset)
        )
        return JobPage(
            items=[job_out(row) for row in rows],
            total=int(session.scalar(count) or 0),
            limit=limit,
            offset=offset,
        )


@router.get(
    "/jobs/counts",
    response_model=dict[str, JobStatusCountsOut],
    response_model_exclude_none=True,
)
def job_counts(
    factory: FactoryDep,
    kind: Annotated[list[JobKind] | None, Query()] = None,
) -> dict[str, JobStatusCountsOut]:
    """Jobs per kind and status in one grouped query. Every requested kind (all kinds when none is
    given) is present, with 0 for statuses that have no rows. Declared before `/jobs/{job_id}`.

    `failed_clips` (source_import only, one extra count) is the number of clips whose
    `import_status` is failed now. A retry that succeeded has moved its clip off "failed", so it is
    no longer counted, while `failed` (jobs) keeps every failed attempt."""
    kinds = list(dict.fromkeys(kind)) if kind else list(JobKind)
    stmt = (
        select(Job.kind, Job.status, func.count())
        .where(Job.kind.in_(kinds))
        .group_by(Job.kind, Job.status)
    )
    counts = {k.value: JobStatusCountsOut() for k in kinds}
    with factory() as session:
        for job_kind, job_status, number in session.execute(stmt):
            setattr(counts[job_kind.value], job_status.value, int(number))
        if JobKind.SOURCE_IMPORT in kinds:
            clips_failed = session.scalar(
                select(func.count())
                .select_from(SourceVideo)
                .where(SourceVideo.import_status == SourceStatus.FAILED)
            )
            counts[JobKind.SOURCE_IMPORT.value].failed_clips = int(clips_failed or 0)
    return counts


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: uuid.UUID, factory: FactoryDep) -> JobOut:
    with factory() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise not_found("tác vụ")
        return job_out(job)


def _required_id(payload: dict[str, Any], key: str, missing: str, invalid: str) -> uuid.UUID:
    """The id a retry needs from the job payload; 409 `invalid_job_payload` when absent or bad."""
    raw_id = payload.get(key)
    if not raw_id:
        raise ApiError(409, "invalid_job_payload", missing)
    try:
        return uuid.UUID(str(raw_id))
    except ValueError:
        raise ApiError(409, "invalid_job_payload", invalid)


def _optional_id(payload: dict[str, Any], key: str) -> uuid.UUID | None:
    """The id from the job payload, or None when absent or not a UUID (nothing to check)."""
    try:
        return uuid.UUID(str(payload[key])) if payload.get(key) else None
    except ValueError:
        return None


def validate_retry_gates(session: Session, job: Job) -> None:
    """Re-apply domain preflight checks for the corresponding job kind before retrying.

    Prevents bypassing render gates (concept review, claim review, active render),
    source blocks, or invalid music rights notes.
    """
    kind = job.kind
    payload = job.payload or {}

    if kind in (JobKind.RENDER_PREVIEW, JobKind.RENDER_REVIEW):
        timeline_id = _required_id(
            payload, "timeline_id", "Thiếu mã bản nháp trong tác vụ dựng.", "Mã bản nháp không hợp lệ."
        )
        timeline = session.get(Timeline, timeline_id)
        if timeline is None:
            raise not_found("bản nháp")
        validate_render_gates(session, timeline)
        render = session.scalars(
            select(RenderJob)
            .where(RenderJob.timeline_id == timeline_id)
            .order_by(RenderJob.created_at.desc(), RenderJob.id)
            .limit(1)
        ).first()
        if render is not None and render.status == RenderStatus.REVISION_REQUESTED:
            raise ApiError(
                409,
                "render_needs_new_build",
                "Bản dựng cũ đã bị đánh dấu cần dựng lại sau khi sửa văn bản; hãy bấm Dựng video thay vì thử lại tác vụ cũ.",
            )

    elif kind == JobKind.EDITORIAL_QC:
        render_id = _required_id(
            payload, "render_id", "Thiếu mã bản dựng trong tác vụ QC.", "Mã bản dựng không hợp lệ."
        )
        render = session.get(RenderJob, render_id)
        if render is None:
            raise not_found("bản dựng")
        if render.status in (RenderStatus.APPROVED, RenderStatus.REJECTED, RenderStatus.REVISION_REQUESTED):
            raise ApiError(
                409,
                "render_state",
                f"Bản dựng đã ở trạng thái {render.status.value}; không thể chạy lại kiểm duyệt.",
            )

    elif kind in (JobKind.SOURCE_ANALYZE, JobKind.SOURCE_DOWNLOAD, JobKind.SOURCE_INDEX):
        source_id = _optional_id(payload, "source_id")
        source = session.get(SourceVideo, source_id) if source_id is not None else None
        if source is not None and source.import_status == SourceStatus.BLOCKED:
            raise ApiError(409, "source_blocked", "Nguồn video này đang bị khoá.")

    elif kind == JobKind.MUSIC_IMPORT:
        rights_note = payload.get("rights_note")
        if not rights_note or not str(rights_note).strip():
            raise ApiError(409, "rights_note_missing", "Thiếu ghi chú quyền sử dụng nhạc.")

    elif kind == JobKind.EXPORT:
        render_id = _required_id(
            payload,
            "render_id",
            "Thiếu mã bản dựng trong tác vụ xuất bản.",
            "Mã bản dựng không hợp lệ.",
        )
        render = session.get(RenderJob, render_id)
        if render is None:
            raise not_found("bản dựng")
        if render.status is not RenderStatus.APPROVED:
            raise ApiError(
                409,
                "render_not_approved",
                f"Bản dựng chưa được duyệt (trạng thái hiện tại: {render.status.value}); không thể xuất bản.",
            )

    elif kind == JobKind.VOICE_SAMPLE:
        profile_id = _optional_id(payload, "profile_id")
        if profile_id is not None and session.get(VoiceProfile, profile_id) is None:
            raise not_found("giọng đọc")

    elif kind == JobKind.SOURCE_IMPORT:
        upload = payload.get("upload")
        if not upload or ".." in str(upload):
            raise ApiError(409, "invalid_job_payload", "Thiếu hoặc sai đường dẫn tệp tải lên.")


@router.post("/jobs/{job_id}/retry", response_model=JobOut, status_code=202)
def retry_job(
    job_id: uuid.UUID,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> JobOut:
    """Thử lại tác vụ bị lỗi hoặc tiến trình thực thi đã chết. Tác vụ đang chờ Claude (đổi tài
    khoản, hết lượt dùng) thì được chạy ngay: cùng tác vụ đó, không tạo bản thứ hai; mọi tác vụ
    khác đang chờ Claude cũng chạy ngay (chủ quán vừa đổi sang tài khoản còn lượt)."""
    with factory() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise not_found("tác vụ")

        if is_waiting(job):
            return _run_waiting_job_now(session, job, audit, who)

        is_dead_running = (
            job.status == JobStatus.RUNNING
            and job.worker_id is not None
            and owner_is_dead(job.worker_id, job.locked_at)
        )

        if job.status in (JobStatus.QUEUED, JobStatus.RUNNING) and not is_dead_running:
            marker = wait_marker(job.result)
            if marker is not None:
                # It waited for Claude and a worker took it meanwhile: the others still run now.
                wake_waiting_in_session(session, wait_group(str(marker.get("reason") or "")))
                session.commit()
            raise ApiError(
                409,
                "job_active",
                "Tác vụ đang chạy hoặc đã trong hàng đợi, không thể thử lại.",
            )

        if job.status != JobStatus.FAILED and not is_dead_running:
            raise ApiError(
                409,
                "invalid_job_state",
                "Chỉ có thể thử lại tác vụ ở trạng thái thất bại hoặc đã dừng đột ngột.",
            )

        validate_retry_gates(session, job)

        if is_dead_running:
            now = utcnow()
            job.status = JobStatus.FAILED
            job.last_error = "Tiến trình thực thi đã dừng đột ngột (dead worker)"
            job.worker_id = None
            job.locked_at = None
            job.heartbeat_at = None
            job.finished_at = now
            job.status_changed_at = now
            job.updated_at = now
            session.commit()

        kind = job.kind
        payload = dict(job.payload)
        dedupe_key = job.dedupe_key
        priority = job.priority

    return queue_job(
        factory,
        audit,
        who,
        action="job.retry",
        kind=kind,
        payload=payload,
        dedupe_key=dedupe_key,
        subject_type="job",
        subject_id=job_id,
        details={"original_job_id": str(job_id), "kind": kind.value},
        priority=priority,
        # A retried build of an archived script takes it out of the kho (see queue_job).
        unarchive_timeline_id=_optional_id(payload, "timeline_id")
        if kind in (JobKind.RENDER_PREVIEW, JobKind.RENDER_REVIEW)
        else None,
    )


def _run_waiting_job_now(
    session: Session, job: Job, audit: AuditDep, who: PrincipalDep
) -> JobOut:
    """Make a job waiting for Claude due now (staff switched account), and every other job
    waiting for the same thing. Fenced on `queued`, so a job the worker claimed meanwhile is left
    alone (nothing runs twice); the attempt count is not touched."""
    now = utcnow()
    marker = wait_marker(job.result) or {}
    moved = session.execute(
        update(Job)
        .where(Job.id == job.id, Job.status == JobStatus.QUEUED)
        .values(run_after=now, updated_at=now)
        .execution_options(synchronize_session=False)
    ).rowcount  # type: ignore[attr-defined]
    woken = wake_waiting_in_session(session, wait_group(str(marker.get("reason") or "")))
    if moved != 1:
        session.commit()  # the other waiting jobs still run now
        raise ApiError(409, "job_active", "Tác vụ đang chạy, không cần thử lại.")
    audit.record(
        who,
        "job.retry_now",
        "job",
        job.id,
        {"job_id": str(job.id), "kind": job.kind.value, "also_woken": woken},
        session=session,
    )
    session.commit()
    session.refresh(job)
    return job_out(job)


def _tail(settings: Settings, log_path: str | None) -> tuple[list[str], bool]:
    """Last lines of the job's log file, if it is a regular file under the data root."""
    if not log_path:
        return [], False
    try:
        path = resolve_under_data_root(log_path, settings=settings)
        if not path.is_file():
            return [], False
        size = path.stat().st_size
        with path.open("rb") as handle:
            handle.seek(max(0, size - LOG_TAIL_BYTES))
            raw = handle.read(LOG_TAIL_BYTES)
    except (UnsafePathError, OSError, ValueError):
        return [], False
    lines = raw.decode("utf-8", errors="replace").splitlines()
    truncated = size > LOG_TAIL_BYTES or len(lines) > LOG_MAX_LINES
    return [sanitize_error(line) for line in lines[-LOG_MAX_LINES:]], truncated


@router.get("/jobs/{job_id}/logs", response_model=JobLogs)
def get_job_logs(job_id: uuid.UUID, factory: FactoryDep, settings: SettingsDep) -> JobLogs:
    with factory() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise not_found("tác vụ")
        events = [f"{job.created_at.isoformat()} queued {job.kind.value}"]
        if job.started_at:
            events.append(
                f"{job.started_at.isoformat()} started (attempt {job.attempt}/{job.max_attempts})"
            )
        if job.finished_at:
            events.append(f"{job.finished_at.isoformat()} finished: {job.status.value}")
        else:
            events.append(f"status: {job.status.value}")
        if job.last_error:
            events.append(f"error: {job.last_error}")
        if job.result:
            events.append(f"result: {job.result}")
        tail, truncated = _tail(settings, job.log_path)
        lines = [sanitize_error(line) for line in events] + tail
    return JobLogs(job_id=job_id, lines=lines, truncated=truncated)
