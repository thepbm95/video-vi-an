"""Scene cut profile: `scenes.cut_profile`, the rhythm of a scene measured on its proxy.

A nullable JSON column (motion per frame, still / action / camera segments, good cut points,
edge luma and hue, shot size; the dict has a `version` key). NULL until the profile is measured,
so every existing scene reads back unchanged.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-16 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("scenes", schema=None) as batch_op:
        batch_op.add_column(sa.Column("cut_profile", sa.JSON(none_as_null=True), nullable=True))


def downgrade() -> None:
    # SQLite cannot drop a column in place: the batch recreates `scenes` (keeping its other
    # columns, indexes and checks; `scene_tags`/`scene_usage` keep pointing at it by name).
    with op.batch_alter_table("scenes", schema=None) as batch_op:
        batch_op.drop_column("cut_profile")
