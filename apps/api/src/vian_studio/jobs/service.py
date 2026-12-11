"""Queue operations on the `jobs` table.

Each method owns one short transaction (the claim is a single conditional statement), so a
worker never holds a SQLite write lock while a handler runs. Ownership-sensitive updates
(`heartbeat`, `complete`, `fail`) are fenced on `worker_id` + `status='running'`, so a worker
whose job was recovered and re-claimed elsewhere cannot overwrite the new owner's state.
"""

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from typing import Any

from sqlalchemy import Select, and_, case, func, literal_column, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.domain.enums import JobKind, JobStatus
from vian_studio.jobs.schemas import wait_group
from vian_studio.models import Job
from vian_studio.models.base import utcnow
from vian_studio.planning.scripting import put_back_for_jobs
from vian_studio.repositories import JobRepository

# `Job.result` key of a job waiting out a `WaitingJobError` (no migration: the result column is
# free while the job is queued and is overwritten when it succeeds):
# {"started_at": ISO (first wait), "retry_at": ISO (next run), "reason": exc.wait_reason}.
WAIT_RESULT_KEY = "waiting"
# `Job.result` key of a failed job whose failure came from an AI provider: its code only
# ("ai_usage_limit", "ai_login", "ai_timeout", "ai_other"), see `JobError.failure_code`.
ERROR_CODE_KEY = "error_code"
# `last_error` of a job whose worker died while it ran: requeued, or failed with no attempt left.
STALE_NOTICE = "stale running job recovered after worker stopped heartbeating"
EXHAUSTED_NOTICE = (
    "Việc đang chạy bị dừng giữa chừng (máy chủ tắt) và đã hết số lần thử lại. "
    "Ý tưởng đã về trạng thái trước đó; thử lại từ màn ý tưởng."
)


class _Keep(Enum):
    RESULT = "keep"


def wait_marker(result: object) -> dict[str, Any] | None:
    """The waiting bookkeeping in a job's `result`, if any (see `WAIT_RESULT_KEY`)."""
    marker = result.get(WAIT_RESULT_KEY) if isinstance(result, dict) else None
    return marker if isinstance(marker, dict) else None


def wake_waiting_in_session(session: Session, group: str) -> int:
    """Make every queued job waiting for `group` (e.g. "claude", see `wait_group`) due now,
    inside the caller's transaction. Fenced on `queued` with a future `run_after`: a job a worker
    claimed meanwhile is left alone, so nothing runs twice. Returns how many were woken."""
    now = utcnow()
    rows = session.execute(
        select(Job.id, Job.result).where(Job.status == JobStatus.QUEUED, Job.run_after > now)
    ).all()
    ids = [
        job_id
        for job_id, result in rows
        if (marker := wait_marker(result)) is not None
        and wait_group(str(marker.get("reason") or "")) == group
    ]
    if not ids:
        return 0
    moved = session.execute(
        update(Job)
        .where(Job.id.in_(ids), Job.status == JobStatus.QUEUED, Job.run_after > now)
        .values(run_after=now, updated_at=now)
        .execution_options(synchronize_session=False)
    )
    return int(moved.rowcount)  # type: ignore[attr-defined]


@dataclass(frozen=True)
class ObservedOwner:
    """A running job as seen when its owner was judged dead; used to fence the requeue."""

    job_id: uuid.UUID
    worker_id: str
    locked_at: datetime | None


def _begin_if_needed(session: Session) -> None:
    """Open the SQLite transaction before the first SAVEPOINT.

    The default pysqlite driver only starts a transaction at the first INSERT/UPDATE; a
    SAVEPOINT issued before that starts (and its RELEASE then COMMITS) a transaction of its own,
    which would make the job insert durable even if the caller later rolls back."""
    connection = session.connection()
    raw = connection.connection.dbapi_connection
    if getattr(raw, "in_transaction", None) is False:
        connection.exec_driver_sql("BEGIN IMMEDIATE")


def enqueue_in_session(
    session: Session, kind: JobKind, payload: dict[str, Any], dedupe_key: str, priority: int = 100
) -> Job:
    """`JobService.enqueue` inside the caller's transaction (nothing is committed here), so a
    decision and the job it triggers succeed or fail together. Returns the existing active
    job for the same `(kind, dedupe_key)` instead of adding a second."""
    _begin_if_needed(session)
    repo = JobRepository(session)
    job = repo.find_active(kind, dedupe_key)
    if job is None:
        try:
            with session.begin_nested():
                job = repo.add(
                    Job(kind=kind, dedupe_key=dedupe_key, payload=payload, priority=priority)
                )
        except IntegrityError:
            # Lost a race with another enqueuer; the winner's row is the answer.
            job = repo.find_active(kind, dedupe_key)
            if job is None:
                raise
    return job


class JobService:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def enqueue(
        self, kind: JobKind, payload: dict[str, Any], dedupe_key: str, priority: int = 100
    ) -> Job:
        """Queue a job, or return the existing active (queued/running) one for the same key.

        `priority`: a LOWER number is claimed FIRST (see `claim`). Terminal jobs do not block
        re-enqueueing; the partial unique index only covers queued/running rows.
        """
        with self._factory() as session:
            job = enqueue_in_session(session, kind, payload, dedupe_key, priority)
            session.commit()
            session.refresh(job)
            session.expunge(job)
            return job

    def claim(self, worker_id: str) -> Job | None:
        """Atomically move the next due queued job to `running` for `worker_id`.

        Order: lowest `priority` number first, then oldest `created_at` (matches the
        `(status, priority, created_at)` index), then enqueue order (`rowid`).
        Jobs with a future `run_after` are skipped.
        A single `UPDATE ... WHERE id = (SELECT ...) AND status = 'queued' RETURNING id` makes
        selection and transition one atomic statement, so concurrent claimers never get the
        same job. Increments `attempt` and sets `locked_at`/`heartbeat_at`/`started_at`.
        """
        now = utcnow()
        next_id = _next_due_job_id(now)
        stmt = (
            update(Job)
            .where(Job.id == next_id.scalar_subquery(), Job.status == JobStatus.QUEUED)
            .values(
                status=JobStatus.RUNNING,
                attempt=Job.attempt + 1,
                worker_id=worker_id,
                locked_at=now,
                heartbeat_at=now,
                started_at=func.coalesce(Job.started_at, now),
                status_changed_at=now,
                updated_at=now,
            )
            .returning(Job.id)
            .execution_options(synchronize_session=False)
        )
        with self._factory() as session:
            claimed_id = session.execute(stmt).scalar_one_or_none()
            session.commit()
            if claimed_id is None:
                return None
            return _detached(session, claimed_id)

    def heartbeat(self, job_id: uuid.UUID, worker_id: str) -> bool:
        """Refresh `heartbeat_at` if `worker_id` still owns the running job."""
        now = utcnow()
        stmt = (
            update(Job)
            .where(*_owned(job_id, worker_id))
            .values(heartbeat_at=now, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        return self._execute_rowcount(stmt) == 1

    def complete(self, job_id: uuid.UUID, worker_id: str, result: dict[str, Any] | None) -> bool:
        now = utcnow()
        stmt = (
            update(Job)
            .where(*_owned(job_id, worker_id))
            .values(
                status=JobStatus.SUCCEEDED,
                result=result,
                last_error=None,
                finished_at=now,
                status_changed_at=now,
                updated_at=now,
                **_UNLOCK,
            )
            .execution_options(synchronize_session=False)
        )
        return self._execute_rowcount(stmt) == 1

    def fail(
        self,
        job_id: uuid.UUID,
        worker_id: str,
        error: str,
        *,
        retry_at: datetime | None,
        result: dict[str, Any] | None | _Keep = _Keep.RESULT,
    ) -> bool:
        """Record a failed run. With `retry_at` the job returns to `queued` (due at that time);
        without it, the job becomes terminally `failed`. `result` replaces the stored result
        (the runner drops the waiting bookkeeping that way); by default it is kept."""
        now = utcnow()
        values: dict[str, Any] = {
            "last_error": error,
            "status_changed_at": now,
            "updated_at": now,
            **_UNLOCK,
        }
        if not isinstance(result, _Keep):
            values["result"] = result
        if retry_at is None:
            values.update(status=JobStatus.FAILED, finished_at=now)
        else:
            values.update(status=JobStatus.QUEUED, run_after=retry_at)
        stmt = (
            update(Job)
            .where(*_owned(job_id, worker_id))
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        return self._execute_and_put_back(stmt) == 1

    def defer(
        self,
        job_id: uuid.UUID,
        worker_id: str,
        notice: str,
        *,
        run_after: datetime,
        result: dict[str, Any],
    ) -> bool:
        """Put a running job back in the queue until `run_after` WITHOUT using up its attempt
        (a wait for something outside the app, see `WaitingJobError`). `notice` is stored in
        `last_error` for staff; `result` keeps the wait bookkeeping."""
        now = utcnow()
        stmt = (
            update(Job)
            .where(*_owned(job_id, worker_id))
            .values(
                status=JobStatus.QUEUED,
                attempt=Job.attempt - 1,
                run_after=run_after,
                last_error=notice,
                result=result,
                status_changed_at=now,
                updated_at=now,
                **_UNLOCK,
            )
            .execution_options(synchronize_session=False)
        )
        return self._execute_and_put_back(stmt) == 1

    def wake_waiting(self, group: str) -> int:
        """`wake_waiting_in_session` in a transaction of its own."""
        with self._factory() as session:
            woken = wake_waiting_in_session(session, group)
            session.commit()
            return woken

    def release(self, job_id: uuid.UUID, worker_id: str) -> bool:
        """Give a running job back to the queue without consuming an attempt (graceful stop)."""
        now = utcnow()
        stmt = (
            update(Job)
            .where(*_owned(job_id, worker_id))
            .values(
                status=JobStatus.QUEUED,
                attempt=Job.attempt - 1,
                status_changed_at=now,
                updated_at=now,
                **_UNLOCK,
            )
            .execution_options(synchronize_session=False)
        )
        return self._execute_and_put_back(stmt) == 1

    def recover_stale(
        self,
        stale_after: timedelta,
        *,
        owner_is_dead: Callable[[str, datetime | None], bool] | None = None,
    ) -> int:
        """Return `running` jobs to `queued` when their worker is gone.

        A job is recovered if its last heartbeat is older than `stale_after`, or (when
        `owner_is_dead(worker_id, locked_at)` is given) if that predicate proves the owner dead.
        A job that has already used all `max_attempts` is marked `failed` instead of looping.
        Returns the number of jobs touched.
        """
        observed = self.observe_dead_owners(owner_is_dead) if owner_is_dead is not None else []
        return self.requeue_stale(stale_after, observed)

    def observe_dead_owners(
        self, owner_is_dead: Callable[[str, datetime | None], bool]
    ) -> list[ObservedOwner]:
        """Snapshot running jobs whose owner `owner_is_dead` judges dead (read-only)."""
        stmt = select(Job.id, Job.worker_id, Job.locked_at).where(Job.status == JobStatus.RUNNING)
        with self._factory() as session:
            rows = session.execute(stmt).all()
        return [
            ObservedOwner(job_id, worker_id, locked_at)
            for job_id, worker_id, locked_at in rows
            if worker_id is not None and owner_is_dead(worker_id, locked_at)
        ]

    def requeue_stale(self, stale_after: timedelta, observed_dead: Sequence[ObservedOwner]) -> int:
        """Requeue heartbeat-stale running jobs plus the `observed_dead` ones.

        Each observed job matches only while it is still in the observed state (same
        `worker_id` and `locked_at`), so a job re-claimed by a live worker after the snapshot
        is left alone (no TOCTOU double run).
        """
        now = utcnow()
        last_seen = func.coalesce(Job.heartbeat_at, Job.locked_at, Job.started_at)
        exhausted = Job.attempt >= Job.max_attempts
        recoverable = or_(
            last_seen.is_(None),
            last_seen <= now - stale_after,
            *(
                and_(
                    Job.id == o.job_id,
                    Job.worker_id == o.worker_id,
                    Job.locked_at.is_(None)
                    if o.locked_at is None
                    else Job.locked_at == o.locked_at,
                )
                for o in observed_dead
            ),
        )
        stmt = (
            update(Job)
            .where(Job.status == JobStatus.RUNNING, recoverable)
            .values(
                status=case((exhausted, JobStatus.FAILED), else_=JobStatus.QUEUED),
                finished_at=case((exhausted, now), else_=None),
                last_error=case((exhausted, EXHAUSTED_NOTICE), else_=STALE_NOTICE),
                status_changed_at=now,
                updated_at=now,
                **_UNLOCK,
            )
            .execution_options(synchronize_session=False)
        )
        return self._execute_and_put_back(stmt)

    def _execute_and_put_back(self, stmt: Any) -> int:
        """`_execute_rowcount` for a job that may have ended: when the job is now FAILED or
        CANCELLED, the ideas it holds go back to their status before, in the same transaction
        (planning/scripting.py). A job that is queued again keeps its ideas SCRIPTING."""
        with self._factory() as session:
            rows = session.execute(stmt.returning(Job.id, Job.status)).all()
            ended = [row.id for row in rows if row.status in _ENDED_STATUSES]
            put_back_for_jobs(session, ended)
            session.commit()
            return len(rows)

    def _execute_rowcount(self, stmt: Any) -> int:
        with self._factory() as session:
            result = session.execute(stmt)
            session.commit()
            return int(result.rowcount)  # type: ignore[attr-defined]


_ENDED_STATUSES: frozenset[JobStatus] = frozenset({JobStatus.FAILED, JobStatus.CANCELLED})
_UNLOCK: dict[str, None] = {"worker_id": None, "locked_at": None, "heartbeat_at": None}


def _owned(job_id: uuid.UUID, worker_id: str) -> tuple[Any, ...]:
    return (Job.id == job_id, Job.worker_id == worker_id, Job.status == JobStatus.RUNNING)


def _next_due_job_id(now: datetime) -> Select[Any]:
    return (
        select(Job.id)
        .where(
            Job.status == JobStatus.QUEUED,
            or_(Job.run_after.is_(None), Job.run_after <= now),
        )
        # `rowid` grows with every insert: jobs created in the same clock tick (Windows' clock is
        # coarse) are claimed in enqueue order, not by their random UUIDs.
        .order_by(Job.priority, Job.created_at, literal_column("jobs.rowid"), Job.id)
        .limit(1)
    )


def _detached(session: Session, job_id: uuid.UUID) -> Job:
    job = session.get(Job, job_id)
    assert job is not None
    session.expunge(job)
    return job
