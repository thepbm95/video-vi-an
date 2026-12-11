"""Báo sai: lessons staff record about a wrong script, and what they say about its scenes."""

import uuid

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, String, Text, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from vian_studio.domain.enums import FeedbackEffect, FeedbackKind
from vian_studio.models.base import Base, TimestampMixin, UuidPkMixin, str_enum


class FeedbackItem(UuidPkMixin, TimestampMixin, Base):
    """One report = one lesson. `timeline_id`/`concept_id` have no foreign key on purpose: deleting
    the script keeps the lesson. Retiring it sets `active=false` (history kept); every effect is
    computed from active rows only (intelligence/corrections.py)."""

    __tablename__ = "feedback_items"
    __table_args__ = (
        Index("ix_feedback_items_active_created_at", "active", "created_at"),
        CheckConstraint("length(reason) BETWEEN 1 AND 1000", name="ck_feedback_items_reason"),
    )

    created_by: Mapped[str] = mapped_column(String(120))  # display name of the session
    kind: Mapped[FeedbackKind] = mapped_column(str_enum(FeedbackKind, "ck_feedback_items_kind"))
    reason: Mapped[str] = mapped_column(Text())  # typed by a person
    timeline_id: Mapped[uuid.UUID | None] = mapped_column(Uuid())
    concept_id: Mapped[uuid.UUID | None] = mapped_column(Uuid())
    active: Mapped[bool] = mapped_column(Boolean(), default=True, server_default=text("1"))

    scenes: Mapped[list["FeedbackScene"]] = relationship(
        back_populates="feedback",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="FeedbackScene.created_at",
    )


class FeedbackScene(UuidPkMixin, TimestampMixin, Base):
    __tablename__ = "feedback_scenes"
    __table_args__ = (
        Index("ix_feedback_scenes_feedback_id", "feedback_id"),
        Index("ix_feedback_scenes_scene_id", "scene_id"),
    )

    feedback_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("feedback_items.id", ondelete="CASCADE")
    )
    # Re-analysis deletes unused scenes: their rows go with them (the lesson text stays).
    scene_id: Mapped[uuid.UUID] = mapped_column(Uuid(), ForeignKey("scenes.id", ondelete="CASCADE"))
    wrong_dish: Mapped[str | None] = mapped_column(String(255))
    right_dish: Mapped[str | None] = mapped_column(String(255))  # an approved-menu name
    effect: Mapped[FeedbackEffect] = mapped_column(
        str_enum(FeedbackEffect, "ck_feedback_scenes_effect")
    )

    feedback: Mapped[FeedbackItem] = relationship(back_populates="scenes")
