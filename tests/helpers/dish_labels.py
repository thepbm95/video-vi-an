"""Seed owner dish labels directly (no API, no audit row)."""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy.orm import Session, sessionmaker

from vian_studio.models import DishLabel

T0 = datetime(2026, 11, 10, 9, 0, tzinfo=UTC)


def add_label(
    factory: sessionmaker[Session],
    dishes: Sequence[str],
    *,
    scene: uuid.UUID | None = None,
    source: uuid.UUID | None = None,
    at: datetime = T0,
    by: str = "Chủ quán",
    overrode_text: bool = False,
) -> None:
    """One owner decision for a scene OR a clip (exactly one of `scene` / `source`)."""
    with factory() as session:
        session.add(
            DishLabel(
                scene_id=scene,
                source_video_id=source,
                dishes=list(dishes),
                confirmed_by=by,
                confirmed_by_id="1",
                confirmed_at=at,
                overrode_text=overrode_text,
            )
        )
        session.commit()
