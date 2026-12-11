"""Append-only audit trail of who decided what through the API."""

from typing import Any

from sqlalchemy import JSON, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from vian_studio.models.base import Base, TimestampMixin, UuidPkMixin


class AuditEvent(UuidPkMixin, TimestampMixin, Base):
    """One decision or session event. `actor_id` is the reviewer's `str(uuid)`; `details` holds
    only non-secret context (ids, decision, a short note)."""

    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_created_at", "created_at"),
        Index("ix_audit_events_subject", "subject_type", "subject_id"),
    )

    actor_id: Mapped[str] = mapped_column(String(120))
    actor_name: Mapped[str] = mapped_column(String(120))
    action: Mapped[str] = mapped_column(String(64))
    subject_type: Mapped[str | None] = mapped_column(String(64))
    subject_id: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(JSON(), default=dict)
