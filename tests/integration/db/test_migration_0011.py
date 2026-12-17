"""0011 `scenes.cut_profile`: the rhythm of a scene, additive and reversible.

Temp DBs only. The column is nullable and SQL NULL until the profile is measured, so every scene
row from before 0011 reads back exactly as it did.
"""

import uuid
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from vian_studio.models import Scene
from vian_studio.repositories import SceneRepository

REPO_ROOT = Path(__file__).resolve().parents[3]
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"

PROFILE: dict[str, Any] = {
    "version": "cut-profile-v1",
    "fps": 10,
    "segments": [[0, 1200, "still"], [1200, 2000, "action"]],
    "good_out_ms": [150, 650, 2100],
    "shot_size": "trung",
}

SRC, SCN = "a" * 32, "b" * 32
INSERT_SOURCE = (
    "INSERT INTO source_videos (id, platform, file_path, hash, source_quality, import_status) "
    f"VALUES ('{SRC}', 'manual', 'source/a.mp4', 'h1', 'unknown', 'indexed')"
)
INSERT_SCENE = (
    "INSERT INTO scenes (id, source_video_id, start_ms, end_ms, keyframes, ocr, regions) "
    f"""VALUES ('{SCN}', '{SRC}', 0, 2000, '["a.webp"]', '[{{"text": "keep"}}]', """
    """'{"version": "r"}')"""
)


def _config(db_path: Path) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


def _engine(db_path: Path) -> Any:
    return create_engine(f"sqlite:///{db_path.as_posix()}")


def _columns(engine: Any) -> dict[str, bool]:
    return {c["name"]: c["nullable"] for c in inspect(engine).get_columns("scenes")}


def test_0011_adds_the_cut_profile_additively_and_is_reversible(tmp_path: Path) -> None:
    db_path = tmp_path / "up_down.db"
    cfg = _config(db_path)
    command.upgrade(cfg, "0010")
    engine = _engine(db_path)
    try:
        assert "cut_profile" not in _columns(engine)
        with engine.begin() as conn:  # raw SQL: the ORM model already has the new column
            conn.execute(text(INSERT_SOURCE))
            conn.execute(text(INSERT_SCENE))
    finally:
        engine.dispose()

    command.upgrade(cfg, "0011")
    engine = _engine(db_path)
    try:
        assert _columns(engine)["cut_profile"] is True
        with engine.connect() as conn:  # the old row is untouched and has no profile
            assert conn.execute(text("SELECT cut_profile FROM scenes")).scalar() is None
            assert conn.execute(text("SELECT ocr FROM scenes")).scalar() == '[{"text": "keep"}]'
        with Session(engine) as session:
            scene = session.get_one(Scene, uuid.UUID(SCN))
            assert scene.cut_profile is None and scene.regions == {"version": "r"}
            SceneRepository(session).set_cut_profile(scene.id, PROFILE)
            session.commit()
        with Session(engine) as session:
            assert session.get_one(Scene, uuid.UUID(SCN)).cut_profile == PROFILE
            SceneRepository(session).set_cut_profile(uuid.UUID(SCN), None)
            session.commit()
        with engine.connect() as conn:  # None is SQL NULL, not the JSON text "null"
            assert conn.execute(text("SELECT cut_profile IS NULL FROM scenes")).scalar() == 1
    finally:
        engine.dispose()

    command.downgrade(cfg, "0010")
    engine = _engine(db_path)
    try:
        assert "cut_profile" not in _columns(engine)
        with engine.connect() as conn:  # the rows and what points at them survive
            assert conn.execute(text("SELECT regions FROM scenes")).scalar() == '{"version": "r"}'
            assert conn.execute(text("SELECT source_video_id FROM scenes")).scalar() == SRC
    finally:
        engine.dispose()

    command.upgrade(cfg, "0011")
    engine = _engine(db_path)
    try:
        assert "cut_profile" in _columns(engine)
    finally:
        engine.dispose()
