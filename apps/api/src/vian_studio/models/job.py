"""Durable job queue rows consumed by the SQLite-polling worker."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, CheckConstraint, Index, Integer, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from vian_studio.domain.enums import JobKind, JobStatus
from vian_studio.models.base import (
    Base,
    StatusTrackingMixin,
    TimestampMixin,
    UtcDateTime,
    UuidPkMixin,
    str_enum,
)

ACTIVE_JOB_PREDICATE = "status IN ('queued', 'running')"


class Job(UuidPkMixin, TimestampMixin, StatusTrackingMixin, Base):
    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_status_priority", "status", "priority", "created_at"),
        # Only one active (queued/running) job per (kind, dedupe_key); terminal rows may repeat.
        Index(
            "uq_jobs_active_kind_dedupe_key",
            "kind",
            "dedupe_key",
            unique=True,
            sqlite_where=text(ACTIVE_JOB_PREDICATE),
        ),
        CheckConstraint("attempt >= 0", name="ck_jobs_attempt"),
        CheckConstraint("max_attempts >= 1", name="ck_jobs_max_attempts"),
    )

    kind: Mapped[JobKind] = mapped_column(str_enum(JobKind, "ck_jobs_kind"))
    dedupe_key: Mapped[str] = mapped_column(String(255))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON(), default=dict)
    status: Mapped[JobStatus] = mapped_column(
        str_enum(JobStatus, "ck_jobs_status"),
        default=JobStatus.QUEUED,
        server_default=JobStatus.QUEUED.value,
    )
    priority: Mapped[int] = mapped_column(Integer(), default=100, server_default="100")
    attempt: Mapped[int] = mapped_column(Integer(), default=0, server_default="0")
    # 1 initial attempt + at most 2 automatic retries (Spec §14).
    max_attempts: Mapped[int] = mapped_column(Integer(), default=3, server_default="3")
    run_after: Mapped[datetime | None] = mapped_column(UtcDateTime())
    worker_id: Mapped[str | None] = mapped_column(String(128))
    locked_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    heartbeat_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON())
    log_path: Mapped[str | None] = mapped_column(String(1024))


class ScheduleSlot(UuidPkMixin, TimestampMixin, Base):
    """Legacy: the scheduler is gone and nothing writes or reads this table any more. The class
    stays only so the models keep matching migration 0004 (`test_migration_matches_models`);
    dropping the table would need a new migration."""

    __tablename__ = "schedule_slots"
    __table_args__ = (UniqueConstraint("schedule", "slot"),)

    schedule: Mapped[str] = mapped_column(String(64))
    slot: Mapped[str] = mapped_column(String(32))
    job_ids: Mapped[list[str]] = mapped_column(JSON(), default=list)
