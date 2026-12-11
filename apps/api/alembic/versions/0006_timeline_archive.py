"""Kho kịch bản: `timelines.archived_at` (set while a script is "cất vào kho"; null otherwise).

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-11 12:00:00.000000
"""

import sys
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("timelines", schema=None) as batch_op:
        batch_op.add_column(sa.Column("archived_at", sa.DateTime(), nullable=True))


def _foreign_keys(dbapi: Any) -> int:
    return int(dbapi.execute("PRAGMA foreign_keys").fetchone()[0])


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        with op.batch_alter_table("timelines", schema=None) as batch_op:
            batch_op.drop_column("archived_at")
        return
    # SQLite cannot drop a column in place: the batch recreates `timelines`, which render_jobs
    # reference. With foreign keys enforced (the app's engine turns them on) dropping the old
    # table fails on child rows. Same guard as 0003: pause enforcement on the raw connection,
    # recreate, check, restore, and read each switch back.
    dbapi: Any = bind.connection.driver_connection
    assert dbapi is not None
    dbapi.commit()
    was_on = _foreign_keys(dbapi) == 1
    if was_on:
        dbapi.execute("PRAGMA foreign_keys=OFF")
        if _foreign_keys(dbapi) != 0:
            raise RuntimeError("could not pause foreign key enforcement for the downgrade")
    try:
        with op.batch_alter_table("timelines", schema=None) as batch_op:
            batch_op.drop_column("archived_at")
        dbapi.commit()
        if dbapi.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("foreign key check failed after recreating timelines")
    finally:
        if was_on:
            _restore_foreign_keys(dbapi)


def _restore_foreign_keys(dbapi: Any) -> None:
    """Commit, then switch enforcement back on whatever happened, and read it back. A failure
    here never masks an error that is already propagating."""
    in_flight = sys.exc_info()[0] is not None
    failure: Exception | None = None
    try:
        dbapi.commit()
    except Exception as exc:
        failure = exc
    dbapi.execute("PRAGMA foreign_keys=ON")
    if _foreign_keys(dbapi) != 1 and not in_flight:
        raise RuntimeError("could not restore foreign key enforcement")
    if failure is not None and not in_flight:
        raise failure
