"""Scene regions: `scenes.regions`, what a detector found on the middle keyframe.

A nullable JSON column (labelled boxes with confidence, `dish_center`, `fire_center`,
`lid_open_ms`). NULL until a detector runs, so every existing scene reads back unchanged.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-11 14:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("scenes", schema=None) as batch_op:
        batch_op.add_column(sa.Column("regions", sa.JSON(none_as_null=True), nullable=True))


def downgrade() -> None:
    # SQLite cannot drop a column in place: the batch recreates `scenes` (keeping its other
    # columns, indexes and checks; `scene_tags`/`scene_usage` keep pointing at it by name).
    with op.batch_alter_table("scenes", schema=None) as batch_op:
        batch_op.drop_column("regions")
