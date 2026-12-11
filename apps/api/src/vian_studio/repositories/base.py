"""Thin typed repositories. They flush but never commit; callers own the transaction."""

import builtins
from enum import StrEnum
from typing import Any, ClassVar

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from vian_studio.domain.errors import NotFoundError
from vian_studio.models.base import Base, utcnow


class Repository[ModelT: Base]:
    model: ClassVar[type[Base]]

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, id_: Any) -> ModelT | None:
        obj: ModelT | None = self.session.get(self.model, id_)  # type: ignore[assignment]
        return obj

    def require(self, id_: Any) -> ModelT:
        obj = self.get(id_)
        if obj is None:
            raise NotFoundError(f"{self.model.__tablename__} {id_!r} not found")
        return obj

    def list(self, *, limit: int = 100, offset: int = 0) -> builtins.list[ModelT]:
        mapper = inspect(self.model)
        order: builtins.list[Any] = [
            mapper.columns[name] for name in ("created_at",) if name in mapper.columns
        ]
        order.extend(mapper.primary_key)
        stmt = select(self.model).order_by(*order).limit(limit).offset(offset)
        return builtins.list(self.session.scalars(stmt))

    def add(self, obj: ModelT) -> ModelT:
        self.session.add(obj)
        self.session.flush()
        return obj


class StatusRepository[ModelT: Base, StatusT: StrEnum](Repository[ModelT]):
    status_attr: ClassVar[str] = "status"

    def update_status(self, id_: Any, status: StatusT, *, error: str | None = None) -> ModelT:
        """Set the status; records `status_changed_at` and `last_error` when the model has them."""
        obj = self.require(id_)
        self._before_status_change(obj, status)
        setattr(obj, self.status_attr, status)
        if hasattr(obj, "status_changed_at"):
            obj.status_changed_at = utcnow()
        if hasattr(obj, "last_error"):
            obj.last_error = error
        self.session.flush()
        return obj

    def _before_status_change(self, obj: ModelT, status: StatusT) -> None:
        """Hook for invariants that must hold before a transition."""
