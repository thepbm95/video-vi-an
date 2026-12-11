"""Keep the full concept payload (angle, scene queries, dish focus...) on the concept row.

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-29 12:00:00.000000
"""

import sys
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("concepts", schema=None) as batch_op:
        batch_op.add_column(sa.Column("data", sa.JSON(), nullable=True))


def _foreign_keys(dbapi: Any) -> int:
    return int(dbapi.execute("PRAGMA foreign_keys").fetchone()[0])


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        with op.batch_alter_table("concepts", schema=None) as batch_op:
            batch_op.drop_column("data")
        return
    # SQLite cannot drop a column in place: the batch recreates `concepts`. With foreign keys
    # enforced (the app's engine turns them on) dropping the old table fails on child rows
    # (scripts, ...). `PRAGMA foreign_keys` is ignored inside a transaction, so work on the raw
    # connection: end any open transaction (SQLite DDL is not transactional anyway), pause
    # enforcement, recreate, check, restore, and read each switch back.
    dbapi: Any = bind.connection.driver_connection
    assert dbapi is not None
    dbapi.commit()
    was_on = _foreign_keys(dbapi) == 1
    if was_on:
        dbapi.execute("PRAGMA foreign_keys=OFF")
        if _foreign_keys(dbapi) != 0:
            raise RuntimeError("could not pause foreign key enforcement for the downgrade")
    try:
        with op.batch_alter_table("concepts", schema=None) as batch_op:
            batch_op.drop_column("data")
        dbapi.commit()
        if dbapi.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("foreign key check failed after recreating concepts")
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
