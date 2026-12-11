"""Báo sai: lessons (feedback_items) and what they say about scenes (feedback_scenes).

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-07 12:00:00.000000
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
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
        "feedback_items",
        sa.Column("created_by", sa.String(length=120), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "wrong_dish",
                "bad_cut",
                "bad_idea",
                "other",
                name="ck_feedback_items_kind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("timeline_id", sa.Uuid(), nullable=True),
        sa.Column("concept_id", sa.Uuid(), nullable=True),
        sa.Column("active", sa.Boolean(), server_default=sa.text("1"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.CheckConstraint("length(reason) BETWEEN 1 AND 1000", name="ck_feedback_items_reason"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feedback_items")),
    )
    op.create_index(
        "ix_feedback_items_active_created_at", "feedback_items", ["active", "created_at"]
    )
    op.create_table(
        "feedback_scenes",
        sa.Column("feedback_id", sa.Uuid(), nullable=False),
        sa.Column("scene_id", sa.Uuid(), nullable=False),
        sa.Column("wrong_dish", sa.String(length=255), nullable=True),
        sa.Column("right_dish", sa.String(length=255), nullable=True),
        sa.Column(
            "effect",
            sa.Enum(
                "relabel",
                "demote",
                name="ck_feedback_scenes_effect",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["feedback_id"],
            ["feedback_items.id"],
            name=op.f("fk_feedback_scenes_feedback_id_feedback_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["scene_id"],
            ["scenes.id"],
            name=op.f("fk_feedback_scenes_scene_id_scenes"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feedback_scenes")),
    )
    op.create_index("ix_feedback_scenes_feedback_id", "feedback_scenes", ["feedback_id"])
    op.create_index("ix_feedback_scenes_scene_id", "feedback_scenes", ["scene_id"])


def downgrade() -> None:
    op.drop_table("feedback_scenes")  # indexes go with their table
    op.drop_table("feedback_items")
