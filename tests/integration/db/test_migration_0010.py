"""0010 `source_videos.origin`: what made a clip that is not real footage, additive and reversible.

Temp DBs only. The column is nullable, so every source from before 0010 reads back as real
footage; the downgrade keeps rows, foreign keys and the write-once trigger.
"""

from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from vian_studio.domain.enums import SourceOrigin, SourcePlatform
from vian_studio.models import SourceVideo

REPO_ROOT = Path(__file__).resolve().parents[3]
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"

SRC, SCN = "a" * 32, "b" * 32
INSERT_SOURCE = (
    "INSERT INTO source_videos (id, platform, file_path, hash, source_quality, import_status) "
    f"VALUES ('{SRC}', 'manual', 'source/a.mp4', 'h1', 'unknown', 'indexed')"
)
INSERT_SCENE = (
    "INSERT INTO scenes (id, source_video_id, start_ms, end_ms, keyframes) "
    f"VALUES ('{SCN}', '{SRC}', 0, 2000, '[]')"
)


def _config(db_path: Path) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


def _engine(db_path: Path) -> Any:
    return create_engine(f"sqlite:///{db_path.as_posix()}")


def _columns(engine: Any) -> set[str]:
    return {c["name"] for c in inspect(engine).get_columns("source_videos")}


def test_0010_adds_the_origin_additively_and_is_reversible(tmp_path: Path) -> None:
    db_path = tmp_path / "up_down.db"
    cfg = _config(db_path)
    command.upgrade(cfg, "0009")
    engine = _engine(db_path)
    try:
        assert "origin" not in _columns(engine)
        with engine.begin() as conn:  # raw SQL: the ORM model already has the new column
            conn.execute(text(INSERT_SOURCE))
            conn.execute(text(INSERT_SCENE))
    finally:
        engine.dispose()

    command.upgrade(cfg, "0010")
    engine = _engine(db_path)
    try:
        columns = {c["name"]: c["nullable"] for c in inspect(engine).get_columns("source_videos")}
        assert columns["origin"] is True
        with engine.connect() as conn:
            assert conn.execute(text("SELECT origin FROM source_videos")).scalar() is None
        with Session(engine) as session:
            row = session.scalars(select(SourceVideo)).one()
            assert row.origin is None  # an old clip is real footage
            row.origin = SourceOrigin.FLOW.value
            session.commit()
    finally:
        engine.dispose()

    command.downgrade(cfg, "0009")
    engine = _engine(db_path)
    try:
        assert "origin" not in _columns(engine)
        with engine.connect() as conn:  # the rows and what points at them survive
            assert conn.execute(text("SELECT hash FROM source_videos")).scalar() == "h1"
            assert conn.execute(text("SELECT source_video_id FROM scenes")).scalar() == SRC
        with engine.begin() as conn:  # the write-once trigger is still there
            with pytest.raises(IntegrityError, match="immutable"):
                conn.execute(text("UPDATE source_videos SET hash = 'other'"))
    finally:
        engine.dispose()

    command.upgrade(cfg, "0010")
    engine = _engine(db_path)
    try:
        assert "origin" in _columns(engine)
    finally:
        engine.dispose()


def test_the_origin_is_one_of_the_known_kinds_or_null() -> None:
    source = SourceVideo(platform=SourcePlatform.MANUAL, file_path="a.mp4", hash="h")
    assert source.origin is None
    source.origin = "animated"
    assert source.origin == "animated"
    source.origin = None
    with pytest.raises(ValueError, match="invented"):
        source.origin = "invented"
