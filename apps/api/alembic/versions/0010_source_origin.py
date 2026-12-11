"""Source origin: `source_videos.origin`, what made a clip that is not real footage.

A nullable short string (`flow`: made with Google Flow, `animated`: made by the studio's own
animation). NULL for every clip that exists today, so each existing source reads back unchanged.
No CHECK constraint: the app validates the value (`SourceOrigin`), so a later kind of origin
needs no table rebuild.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-11 16:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("source_videos", schema=None) as batch_op:
        batch_op.add_column(sa.Column("origin", sa.String(length=16), nullable=True))


def downgrade() -> None:
    # A plain DROP COLUMN (SQLite 3.35+), not a batch rebuild: `source_videos` is referenced by
    # many tables and carries the immutability trigger, which a copy-and-rename would lose.
    op.execute("ALTER TABLE source_videos DROP COLUMN origin")
