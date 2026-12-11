"""How an idea enters and leaves `ConceptStatus.SCRIPTING`, and which job holds it.

An idea is SCRIPTING only while the script job that holds it runs or is queued to run again. While
it is SCRIPTING the idea records two things in `Concept.data`, written in the same transaction as
the status change:

- `SCRIPTING_FROM_KEY`: the status it had before the script began (put back when the job ends);
- `SCRIPTING_JOB_KEY`: the id of the job that holds it (`running_job`, set by the handler).

A job that ends for good (FAILED, CANCELLED) puts back every idea that names it. A job that will
run again (a retry, a wait, a requeue after a crash) keeps its idea SCRIPTING: the next run of that
job continues it (`effective_status`). POST /concepts/{id}/script refuses an idea whose holder is
still queued or running, and takes back an idea whose holder has ended or no longer exists.

An idea left SCRIPTING by an older build has no holder key: it is taken back when no concept job is
queued or running for it, and its status is worked out from its stored script and storyboard
approval (`restore_status`).
"""

import contextlib
import contextvars
import logging
import uuid
from collections.abc import Iterable, Iterator

from sqlalchemy import select
from sqlalchemy.orm import Session

from vian_studio.domain.enums import ConceptStatus
from vian_studio.models import Concept, Script

logger = logging.getLogger(__name__)

SCRIPTING_FROM_KEY = "scripting_from"
SCRIPTING_JOB_KEY = "scripting_job_id"
APPROVED_STORYBOARD_KEY = "storyboard_approved"

# The job the current handler runs for (set by `running_job` around a concept job).
_RUNNING_JOB: contextvars.ContextVar[uuid.UUID | None] = contextvars.ContextVar(
    "vian_running_job", default=None
)


@contextlib.contextmanager
def running_job(job_id: uuid.UUID) -> Iterator[None]:
    """Run the block as the concept job `job_id`: ideas it starts SCRIPTING name it as holder."""
    token = _RUNNING_JOB.set(job_id)
    try:
        yield
    finally:
        _RUNNING_JOB.reset(token)


def begin_scripting(concept: Concept, restore: ConceptStatus) -> None:
    """Mark `concept` SCRIPTING, remembering the status to put back and the running job that holds
    it (caller's transaction)."""
    data = {**(concept.data or {}), SCRIPTING_FROM_KEY: restore.value}
    job_id = _RUNNING_JOB.get()
    if job_id is not None:
        data[SCRIPTING_JOB_KEY] = str(job_id)
    else:
        data.pop(SCRIPTING_JOB_KEY, None)
    concept.status = ConceptStatus.SCRIPTING
    concept.data = data


def leave_scripting(concept: Concept, status: ConceptStatus) -> None:
    """Set the status an idea has after its script run and forget what it had while scripting."""
    concept.status = status
    concept.data = {
        k: v
        for k, v in (concept.data or {}).items()
        if k not in (SCRIPTING_FROM_KEY, SCRIPTING_JOB_KEY)
    }


def scripting_job_of(concept: Concept) -> uuid.UUID | None:
    """The job that holds this SCRIPTING idea, if it names one."""
    raw = (concept.data or {}).get(SCRIPTING_JOB_KEY)
    if not isinstance(raw, str):
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


def effective_status(session: Session, concept: Concept) -> ConceptStatus:
    """The status an idea has for the job running now. An idea this very job holds (the job runs
    again after a retry or a wait) counts as the status it had before its script began."""
    job_id = _RUNNING_JOB.get()
    if concept.status is ConceptStatus.SCRIPTING and job_id is not None:
        if scripting_job_of(concept) == job_id:
            return restore_status(session, concept)
    return concept.status


def restore_status(session: Session, concept: Concept) -> ConceptStatus:
    """The status `concept` had before its script started (see the module doc)."""
    raw = (concept.data or {}).get(SCRIPTING_FROM_KEY)
    if isinstance(raw, str) and raw != ConceptStatus.SCRIPTING.value:
        try:
            return ConceptStatus(raw)
        except ValueError:
            pass
    has_script = session.scalar(select(Script.id).where(Script.concept_id == concept.id).limit(1))
    if has_script is not None:
        return ConceptStatus.VALIDATED
    if (concept.data or {}).get(APPROVED_STORYBOARD_KEY):
        return ConceptStatus.SHORTLISTED
    return ConceptStatus.PROPOSED


def put_back(session: Session, concept: Concept) -> ConceptStatus | None:
    """Return `concept` to its status before its script if it is SCRIPTING. Returns that status,
    or None when the idea was not SCRIPTING (nothing changes then)."""
    if concept.status is not ConceptStatus.SCRIPTING:
        return None
    status = restore_status(session, concept)
    leave_scripting(concept, status)
    return status


def put_back_for_jobs(session: Session, job_ids: Iterable[uuid.UUID]) -> None:
    """Put back every SCRIPTING idea held by one of these jobs (they have ended for good)."""
    held = {str(job_id) for job_id in job_ids}
    if not held:
        return
    rows = session.scalars(select(Concept).where(Concept.status == ConceptStatus.SCRIPTING))
    for concept in rows:
        if (concept.data or {}).get(SCRIPTING_JOB_KEY) not in held:
            continue
        status = put_back(session, concept)
        if status is not None:
            logger.info("idea %s back to %s: its script job ended", concept.id, status.value)
