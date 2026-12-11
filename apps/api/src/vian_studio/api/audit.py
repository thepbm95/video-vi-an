"""Audit trail: who approved, rejected, revised or imported what (Spec §13.7, §18)."""

import uuid
from typing import Any, Protocol

from sqlalchemy.orm import Session, sessionmaker

from vian_studio.jobs.runner import sanitize_error
from vian_studio.models import AuditEvent

_MAX_DETAIL_CHARS = 1000


class Actor(Protocol):
    """Whoever acts: the signed-in `Principal` (user id = the reviewer's `str(uuid)`)."""

    @property
    def user_id(self) -> uuid.UUID: ...

    @property
    def display_name(self) -> str: ...


def _clean(value: Any) -> Any:
    """JSON-safe copy of `value` with every string redacted and bounded."""
    if isinstance(value, str):
        return sanitize_error(value)[:_MAX_DETAIL_CHARS]
    if isinstance(value, dict):
        return {str(key)[:64]: _clean(item) for key, item in list(value.items())[:50]}
    if isinstance(value, list | tuple):
        return [_clean(item) for item in list(value)[:50]]
    if value is None or isinstance(value, bool | int | float):
        return value
    return sanitize_error(str(value))[:_MAX_DETAIL_CHARS]


class AuditService:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def record(
        self,
        actor: Actor,
        action: str,
        subject_type: str | None = None,
        subject_id: uuid.UUID | str | None = None,
        details: dict[str, Any] | None = None,
        *,
        session: Session | None = None,
    ) -> None:
        """Append an event. With `session` the row joins the caller's transaction (committed
        with the decision); otherwise it is written and committed on its own."""
        row = AuditEvent(
            actor_id=str(actor.user_id),
            actor_name=actor.display_name,
            action=action,
            subject_type=subject_type,
            subject_id=str(subject_id) if subject_id is not None else None,
            details=_clean(details or {}),
        )
        if session is not None:
            session.add(row)
            return
        with self._factory() as own:
            own.add(row)
            own.commit()
