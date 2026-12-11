"""Owner-confirmed dishes: the owner looked at a picture and said which menu dish it shows.

One row is one owner decision for one target: a clip (`source_video_id`) or a scene (`scene_id`).
An empty `dishes` list is a decision too: "không phải món ăn".
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    ForeignKey,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from vian_studio.models.base import Base, TimestampMixin, UtcDateTime, UuidPkMixin


class DishLabel(UuidPkMixin, TimestampMixin, Base):
    __tablename__ = "dish_labels"
    __table_args__ = (
        CheckConstraint(
            "(source_video_id IS NOT NULL) <> (scene_id IS NOT NULL)",
            name="ck_dish_labels_one_target",
        ),
        # SQLite treats NULLs as distinct, so each unique covers only its own target kind.
        UniqueConstraint("source_video_id"),
        UniqueConstraint("scene_id"),
    )

    # Clip-level default; the clip's row goes with the clip.
    source_video_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("source_videos.id", ondelete="CASCADE")
    )
    # Scene-level override; re-analysis deletes unused scenes and their rows go with them.
    scene_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("scenes.id", ondelete="CASCADE")
    )
    # Canonical menu names as confirmed. No default on purpose: a missing list must never
    # silently become "not a dish".
    dishes: Mapped[list[str]] = mapped_column(JSON())
    # Which snapshot was on screen, for the audit. No foreign key: snapshots are superseded.
    menu_snapshot_id: Mapped[uuid.UUID | None] = mapped_column(Uuid())
    confirmed_by: Mapped[str] = mapped_column(String(120))  # display name of the session
    confirmed_by_id: Mapped[str] = mapped_column(String(64))  # str(user id)
    confirmed_at: Mapped[datetime] = mapped_column(UtcDateTime())
    overrode_text: Mapped[bool] = mapped_column(Boolean(), default=False, server_default=text("0"))
