"""Queue a background job and audit the request in ONE transaction."""

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from vian_studio.api.audit import Actor, AuditService
from vian_studio.api.schemas import JobOut, job_out
from vian_studio.domain.enums import JobKind
from vian_studio.jobs.service import enqueue_in_session
from vian_studio.models import Timeline


def queue_job(
    factory: sessionmaker[Session],
    audit: AuditService,
    who: Actor,
    *,
    action: str,
    kind: JobKind,
    payload: dict[str, Any],
    dedupe_key: str,
    subject_type: str,
    subject_id: uuid.UUID | str | None,
    details: dict[str, Any] | None = None,
    priority: int = 100,
    unarchive_timeline_id: uuid.UUID | None = None,
    inside: Callable[[Session], None] | None = None,
) -> JobOut:
    """Enqueue (or find the active job of the same key) and write the audit row together: a
    request is either fully recorded and queued, or neither. The audit row is written for every
    call, including the one that finds an already queued job.

    `unarchive_timeline_id`: a build of an archived script takes it out of the kho, in the same
    transaction (a built script must show in the lists).

    `inside(session)` runs after the job is queued and before the commit: what a request must
    change together with the job (it runs again for a request that finds the active job)."""
    with factory() as session:
        job = enqueue_in_session(session, kind, payload, dedupe_key, priority=priority)
        if unarchive_timeline_id is not None:
            timeline = session.get(Timeline, unarchive_timeline_id)
            if timeline is not None and timeline.archived_at is not None:
                timeline.archived_at = None
        if inside is not None:
            inside(session)
        audit.record(
            who,
            action,
            subject_type,
            subject_id,
            {**(details or {}), "job_id": str(job.id)},
            session=session,
        )
        session.commit()
        session.refresh(job)
        session.expunge(job)
    return job_out(job)
