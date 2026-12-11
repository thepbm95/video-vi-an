"""Xác nhận món: `dish_labels`, one owner decision per clip (source_video_id) or per scene.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-11 12:00:00.000000
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamps() -> list[sa.Column[Any]]:
    return [
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "dish_labels",
        sa.Column("source_video_id", sa.Uuid(), nullable=True),
        sa.Column("scene_id", sa.Uuid(), nullable=True),
        sa.Column("dishes", sa.JSON(), nullable=False),
        sa.Column("menu_snapshot_id", sa.Uuid(), nullable=True),
        sa.Column("confirmed_by", sa.String(length=120), nullable=False),
        sa.Column("confirmed_by_id", sa.String(length=64), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(), nullable=False),
        sa.Column("overrode_text", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "(source_video_id IS NOT NULL) <> (scene_id IS NOT NULL)",
            name="ck_dish_labels_one_target",
        ),
        sa.ForeignKeyConstraint(
            ["source_video_id"],
            ["source_videos.id"],
            name=op.f("fk_dish_labels_source_video_id_source_videos"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["scene_id"],
            ["scenes.id"],
            name=op.f("fk_dish_labels_scene_id_scenes"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dish_labels")),
        sa.UniqueConstraint("source_video_id", name=op.f("uq_dish_labels_source_video_id")),
        sa.UniqueConstraint("scene_id", name=op.f("uq_dish_labels_scene_id")),
    )


def downgrade() -> None:
    op.drop_table("dish_labels")
