"""Concepts, scripts, timelines, renders, reviews and scene usage (Spec §10, §11)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from vian_studio.domain.enums import (
    ConceptStatus,
    ContentPillar,
    RenderStatus,
    ReviewDecision,
    ScriptStatus,
    TimelineValidationStatus,
)
from vian_studio.models.base import (
    Base,
    StatusTrackingMixin,
    TimestampMixin,
    UtcDateTime,
    UuidPkMixin,
    str_enum,
    utcnow,
)


class Concept(UuidPkMixin, TimestampMixin, Base):
    __tablename__ = "concepts"
    __table_args__ = (Index("ix_concepts_status", "status"),)

    pillar: Mapped[ContentPillar] = mapped_column(str_enum(ContentPillar, "ck_concepts_pillar"))
    prompt_version: Mapped[str] = mapped_column(String(64))
    summary: Mapped[str] = mapped_column(Text())
    status: Mapped[ConceptStatus] = mapped_column(
        str_enum(ConceptStatus, "ck_concepts_status"),
        default=ConceptStatus.PROPOSED,
        server_default=ConceptStatus.PROPOSED.value,
    )
    score: Mapped[float | None] = mapped_column(Float())
    # The concept exactly as Claude proposed it (angle, scene queries, dish focus, novelty note,
    # human_review...); `summary` is only the readable digest. Null on rows from before 0003.
    data: Mapped[dict[str, Any] | None] = mapped_column(JSON())

    scripts: Mapped[list["Script"]] = relationship(back_populates="concept")


class Script(UuidPkMixin, TimestampMixin, Base):
    __tablename__ = "scripts"
    __table_args__ = (UniqueConstraint("concept_id", "version"),)

    concept_id: Mapped[uuid.UUID] = mapped_column(Uuid(), ForeignKey("concepts.id"))
    version: Mapped[int] = mapped_column(Integer())
    hook: Mapped[str] = mapped_column(Text())
    body: Mapped[str] = mapped_column(Text())
    caption: Mapped[str] = mapped_column(Text())
    claims: Mapped[list[Any]] = mapped_column(JSON(), default=list)
    status: Mapped[ScriptStatus] = mapped_column(
        str_enum(ScriptStatus, "ck_scripts_status"),
        default=ScriptStatus.DRAFT,
        server_default=ScriptStatus.DRAFT.value,
    )

    concept: Mapped[Concept] = relationship(back_populates="scripts")
    timelines: Mapped[list["Timeline"]] = relationship(back_populates="script")


class Timeline(UuidPkMixin, TimestampMixin, Base):
    """Timeline JSON (Spec §10) stored verbatim in `data`."""

    __tablename__ = "timelines"

    script_id: Mapped[uuid.UUID] = mapped_column(Uuid(), ForeignKey("scripts.id"), index=True)
    schema_version: Mapped[str] = mapped_column(String(16))
    data: Mapped[dict[str, Any]] = mapped_column(JSON())
    validation_status: Mapped[TimelineValidationStatus] = mapped_column(
        str_enum(TimelineValidationStatus, "ck_timelines_validation_status"),
        default=TimelineValidationStatus.PENDING,
        server_default=TimelineValidationStatus.PENDING.value,
    )
    validation_report: Mapped[dict[str, Any] | None] = mapped_column(JSON())
    # "Cất vào kho": set while the script sits in the library (unrendered); null otherwise.
    archived_at: Mapped[datetime | None] = mapped_column(UtcDateTime())

    script: Mapped[Script] = relationship(back_populates="timelines")
    renders: Mapped[list["RenderJob"]] = relationship(back_populates="timeline")


class RenderJob(UuidPkMixin, TimestampMixin, StatusTrackingMixin, Base):
    __tablename__ = "render_jobs"
    __table_args__ = (
        Index("ix_render_jobs_status", "status"),
        Index("ix_render_jobs_timeline_id", "timeline_id"),
        CheckConstraint("progress >= 0 AND progress <= 1", name="ck_render_jobs_progress"),
        CheckConstraint("retry_count >= 0", name="ck_render_jobs_retry_count"),
    )

    timeline_id: Mapped[uuid.UUID] = mapped_column(Uuid(), ForeignKey("timelines.id"))
    status: Mapped[RenderStatus] = mapped_column(
        str_enum(RenderStatus, "ck_render_jobs_status"),
        default=RenderStatus.QUEUED,
        server_default=RenderStatus.QUEUED.value,
    )
    progress: Mapped[float] = mapped_column(Float(), default=0.0, server_default="0")
    # Relative to data_root, e.g. renders/<render_id>/draft.mp4 (Spec §12).
    output_path: Mapped[str | None] = mapped_column(String(1024))
    log_path: Mapped[str | None] = mapped_column(String(1024))
    retry_count: Mapped[int] = mapped_column(Integer(), default=0, server_default="0")
    qc_report: Mapped[dict[str, Any] | None] = mapped_column(JSON())

    timeline: Mapped[Timeline] = relationship(back_populates="renders")
    reviews: Mapped[list["Review"]] = relationship(back_populates="render")


class Review(UuidPkMixin, TimestampMixin, Base):
    __tablename__ = "reviews"
    __table_args__ = (
        Index("ix_reviews_render_id", "render_id"),
        Index("ix_reviews_decision_created_at", "decision", "created_at"),
    )

    render_id: Mapped[uuid.UUID] = mapped_column(Uuid(), ForeignKey("render_jobs.id"))
    reviewer: Mapped[str] = mapped_column(String(120))
    decision: Mapped[ReviewDecision] = mapped_column(
        str_enum(ReviewDecision, "ck_reviews_decision")
    )
    notes: Mapped[str | None] = mapped_column(Text())

    render: Mapped[RenderJob] = relationship(back_populates="reviews")


class SceneUsage(UuidPkMixin, TimestampMixin, Base):
    __tablename__ = "scene_usage"
    __table_args__ = (
        Index("ix_scene_usage_scene_id_used_at", "scene_id", "used_at"),
        Index("ix_scene_usage_used_at", "used_at"),
        Index("ix_scene_usage_render_id", "render_id"),
        CheckConstraint("duration_ms > 0", name="ck_scene_usage_duration_ms"),
    )

    scene_id: Mapped[uuid.UUID] = mapped_column(Uuid(), ForeignKey("scenes.id"))
    render_id: Mapped[uuid.UUID] = mapped_column(Uuid(), ForeignKey("render_jobs.id"))
    used_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    duration_ms: Mapped[int] = mapped_column(Integer())
