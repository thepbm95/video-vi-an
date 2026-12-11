"""Seed "Báo sai" lessons directly (no API, no audit row)."""

import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy.orm import Session, sessionmaker

from vian_studio.domain.enums import FeedbackEffect, FeedbackKind
from vian_studio.models import FeedbackItem, FeedbackScene

SceneSpec = tuple[uuid.UUID, str | None, str | None, FeedbackEffect]


def add_feedback(
    factory: sessionmaker[Session],
    scenes: Sequence[SceneSpec] = (),
    *,
    kind: FeedbackKind = FeedbackKind.WRONG_DISH,
    reason: str = "Cảnh này không phải món đó",
    active: bool = True,
    created_by: str = "Nguoi dung A",
    timeline_id: uuid.UUID | None = None,
    concept_id: uuid.UUID | None = None,
    created_at: datetime | None = None,
) -> uuid.UUID:
    """One lesson; each scene is (scene id, wrong dish, right dish, effect). `created_at` (when
    given) dates the lesson and its scene rows; otherwise they are dated now."""
    with factory() as session:
        item = FeedbackItem(
            created_by=created_by,
            kind=kind,
            reason=reason,
            active=active,
            timeline_id=timeline_id,
            concept_id=concept_id,
            scenes=[
                FeedbackScene(scene_id=scene, wrong_dish=wrong, right_dish=right, effect=effect)
                for scene, wrong, right, effect in scenes
            ],
        )
        if created_at is not None:
            item.created_at = created_at
            for row in item.scenes:
                row.created_at = created_at
        session.add(item)
        session.commit()
        return item.id


def retire_feedback(factory: sessionmaker[Session], feedback_id: uuid.UUID) -> None:
    with factory() as session:
        item = session.get(FeedbackItem, feedback_id)
        assert item is not None
        item.active = False
        session.commit()
