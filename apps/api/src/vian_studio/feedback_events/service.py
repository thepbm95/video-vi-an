"""Write and read feedback events.

`record_feedback_event` only adds the row to the caller's session: the route commits it together
with the change it describes, so a rolled-back change leaves no event behind.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import func, literal_column, select
from sqlalchemy.orm import Session

from vian_studio.api.audit import Actor
from vian_studio.feedback_events.schemas import FeedbackEventIn, FeedbackEventOut
from vian_studio.models import FeedbackEvent

DEFAULT_LIMIT = 500


def record_feedback_event(session: Session, event: FeedbackEventIn, actor: Actor) -> FeedbackEvent:
    """Add one event to `session` (flushed so it has an id; never committed here)."""
    row = FeedbackEvent(
        **event.model_dump(),
        actor_id=str(actor.user_id),
        actor_name=actor.display_name,
    )
    session.add(row)
    session.flush()
    return row


def list_feedback_events(
    session: Session,
    project_id: str,
    *,
    timeline_id: uuid.UUID | None = None,
    kinds: Sequence[str] | None = None,
    since: datetime | None = None,
    unlessoned_only: bool = False,
    limit: int = DEFAULT_LIMIT,
) -> list[FeedbackEventOut]:
    """The newest `limit` events of the project that match, oldest first. `since` is aware.
    `unlessoned_only`: only events no lesson has taken yet (`lesson_id` is empty)."""
    stmt = select(FeedbackEvent).where(FeedbackEvent.project_id == project_id)
    if timeline_id is not None:
        stmt = stmt.where(FeedbackEvent.timeline_id == timeline_id)
    if kinds:
        stmt = stmt.where(FeedbackEvent.kind.in_(list(kinds)))
    if since is not None:
        stmt = stmt.where(FeedbackEvent.created_at >= since)
    if unlessoned_only:
        stmt = stmt.where(FeedbackEvent.lesson_id.is_(None))
    # `rowid` grows with every insert: events recorded in the same clock tick (Windows' clock is
    # coarse) stay in insertion order rather than sorting by their random UUIDs.
    stmt = stmt.order_by(
        FeedbackEvent.created_at.desc(),
        literal_column("feedback_events.rowid").desc(),
        FeedbackEvent.id.desc(),
    ).limit(limit)
    rows = list(session.scalars(stmt))
    rows.reverse()
    return [FeedbackEventOut.model_validate(row) for row in rows]


def count_unlessoned(session: Session, project_id: str) -> int:
    """How many events of the project no lesson has taken yet: what the lesson run counts to know
    that enough new feedback has come in. Every kind and status counts, the same rows as
    `list_feedback_events(..., unlessoned_only=True)` without its limit; deciding which of them
    are worth a lesson is the lesson run's job."""
    stmt = (
        select(func.count())
        .select_from(FeedbackEvent)
        .where(FeedbackEvent.project_id == project_id, FeedbackEvent.lesson_id.is_(None))
    )
    return int(session.scalar(stmt) or 0)
