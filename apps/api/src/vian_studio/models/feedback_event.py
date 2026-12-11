"""Structured feedback: one row per thing a person decided or changed about a script.

Written in the same transaction as the change itself (feedback_events/service.py, a later task) and
read back as lessons for the project. `kind`, `source` and `status` are plain strings checked by the
application, not by the database, so a new kind needs no table rebuild.
"""

import uuid
from typing import Any

from sqlalchemy import JSON, CheckConstraint, Index, Integer, String, Text, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from vian_studio.config import DEFAULT_PROJECT_ID
from vian_studio.models.base import Base, TimestampMixin, UuidPkMixin


class FeedbackEvent(UuidPkMixin, TimestampMixin, Base):
    """The id columns (concept, timeline, render, result timeline, lesson) have no foreign key on
    purpose: deleting a script keeps what people said about it (as `feedback_items` does).
    `before`/`after` hold only the fields that changed; an absent one is SQL NULL."""

    __tablename__ = "feedback_events"
    __table_args__ = (
        Index("ix_feedback_events_project_id_created_at", "project_id", "created_at"),
        Index("ix_feedback_events_timeline_id", "timeline_id"),
        Index("ix_feedback_events_batch_id", "batch_id"),
        Index("ix_feedback_events_lesson_id", "lesson_id"),
        CheckConstraint(
            "reason_text IS NULL OR length(reason_text) <= 1000",
            name="ck_feedback_events_reason_text",
        ),
    )

    project_id: Mapped[str] = mapped_column(
        String(64), default=DEFAULT_PROJECT_ID, server_default=DEFAULT_PROJECT_ID
    )
    source: Mapped[str] = mapped_column(String(24))
    kind: Mapped[str] = mapped_column(String(32))
    concept_id: Mapped[uuid.UUID | None] = mapped_column(Uuid())
    timeline_id: Mapped[uuid.UUID | None] = mapped_column(Uuid())
    render_id: Mapped[uuid.UUID | None] = mapped_column(Uuid())
    clip_index: Mapped[int | None] = mapped_column(Integer())
    shot_index: Mapped[int | None] = mapped_column(Integer())
    at_ms: Mapped[int | None] = mapped_column(Integer())
    # A scene id as text: a scene can be re-analysed and its row replaced.
    scene_ref: Mapped[str | None] = mapped_column(String(64))
    target_ref: Mapped[str | None] = mapped_column(String(64))  # e.g. "overlay:3", "hook"
    # hop | doi | bo (a shot, scene, suggestion); approve | revise | reject (a render, a claim)
    verdict: Mapped[str | None] = mapped_column(String(8))
    reason_codes: Mapped[list[str]] = mapped_column(
        JSON(), default=list, server_default=text("'[]'")
    )
    reason_text: Mapped[str | None] = mapped_column(Text())  # typed by a person
    before: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    after: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    actor_id: Mapped[str] = mapped_column(String(120))
    actor_name: Mapped[str] = mapped_column(String(120))
    batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid())
    status: Mapped[str] = mapped_column(String(12), default="applied", server_default="applied")
    result_timeline_id: Mapped[uuid.UUID | None] = mapped_column(Uuid())
    lesson_id: Mapped[uuid.UUID | None] = mapped_column(Uuid())
