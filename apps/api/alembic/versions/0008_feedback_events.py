"""Structured feedback: `feedback_events`, one row per decision or change about a script.

`kind`/`source`/`status` are plain strings (no CHECK enum): the application validates them.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-11 12:00:00.000000
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen on purpose: a migration records the default as it was then (config.DEFAULT_PROJECT_ID).
_PROJECT_ID = "vi-an"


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
        "feedback_events",
        sa.Column("project_id", sa.String(length=64), server_default=_PROJECT_ID, nullable=False),
        sa.Column("source", sa.String(length=24), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("concept_id", sa.Uuid(), nullable=True),
        sa.Column("timeline_id", sa.Uuid(), nullable=True),
        sa.Column("render_id", sa.Uuid(), nullable=True),
        sa.Column("clip_index", sa.Integer(), nullable=True),
        sa.Column("shot_index", sa.Integer(), nullable=True),
        sa.Column("at_ms", sa.Integer(), nullable=True),
        sa.Column("scene_ref", sa.String(length=64), nullable=True),
        sa.Column("target_ref", sa.String(length=64), nullable=True),
        sa.Column("verdict", sa.String(length=8), nullable=True),
        sa.Column("reason_codes", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("reason_text", sa.Text(), nullable=True),
        sa.Column("before", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("after", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("actor_id", sa.String(length=120), nullable=False),
        sa.Column("actor_name", sa.String(length=120), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=12), server_default="applied", nullable=False),
        sa.Column("result_timeline_id", sa.Uuid(), nullable=True),
        sa.Column("lesson_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "reason_text IS NULL OR length(reason_text) <= 1000",
            name="ck_feedback_events_reason_text",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feedback_events")),
    )
    op.create_index(
        "ix_feedback_events_project_id_created_at", "feedback_events", ["project_id", "created_at"]
    )
    op.create_index("ix_feedback_events_timeline_id", "feedback_events", ["timeline_id"])
    op.create_index("ix_feedback_events_batch_id", "feedback_events", ["batch_id"])
    op.create_index("ix_feedback_events_lesson_id", "feedback_events", ["lesson_id"])


def downgrade() -> None:
    op.drop_table("feedback_events")  # indexes go with their table
