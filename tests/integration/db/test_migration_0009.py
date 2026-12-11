"""0009 `scenes.regions`: detected dish/fire/lid regions per scene, additive and reversible.

Temp DBs only. The column is nullable and absent (SQL NULL) until a detector writes it, so every
scene row from before 0009 reads back exactly as it did.
"""

import uuid
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session

from vian_studio.domain.enums import SourcePlatform
from vian_studio.models import Scene, SourceVideo
from vian_studio.repositories import SceneRepository

REPO_ROOT = Path(__file__).resolve().parents[3]
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"

REGIONS: dict[str, Any] = {
    "version": "owlv2-base-v1",
    "keyframe": "scenes/abc/keyframe_02.webp",
    "boxes": [
        {"label": "pot", "label_vi": "nồi", "box": [0.1, 0.2, 0.7, 0.8], "score": 0.42},
        {"label": "flame", "label_vi": "lửa", "box": [0.3, 0.8, 0.5, 0.95], "score": 0.31},
    ],
    "dish_center": [0.4, 0.5],
    "fire_center": [0.4, 0.88],
    "lid_open_ms": 1200,
}


SRC, SCN = "a" * 32, "b" * 32
INSERT_SOURCE = (
    "INSERT INTO source_videos (id, platform, file_path, hash, source_quality, import_status) "
    f"VALUES ('{SRC}', 'manual', 'source/a.mp4', 'h1', 'unknown', 'indexed')"
)
INSERT_SCENE = (
    "INSERT INTO scenes (id, source_video_id, start_ms, end_ms, keyframes, ocr) "
    f"""VALUES ('{SCN}', '{SRC}', 0, 2000, '["a.webp"]', '[{{"text": "keep"}}]')"""
)


def _config(db_path: Path) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


def _engine(db_path: Path) -> Any:
    return create_engine(f"sqlite:///{db_path.as_posix()}")


def text_of_table_sql(engine: Any) -> str:
    query = text("SELECT sql FROM sqlite_master WHERE name = 'scenes'")
    with engine.connect() as conn:
        return str(conn.execute(query).scalar())


def _source() -> SourceVideo:
    digest = uuid.uuid4().hex
    return SourceVideo(
        platform=SourcePlatform.MANUAL, file_path=f"source/{digest}.mp4", hash=digest
    )


def _scene(source_id: uuid.UUID, start: int = 0, **extra: Any) -> Scene:
    return Scene(source_video_id=source_id, start_ms=start, end_ms=start + 2000, **extra)


@pytest.fixture
def migrated(tmp_path: Path) -> Any:
    db_path = tmp_path / "regions.db"
    command.upgrade(_config(db_path), "head")  # the ORM source model has the 0010 column too
    engine = _engine(db_path)
    try:
        yield engine
    finally:
        engine.dispose()


def _add_source(session: Session) -> uuid.UUID:
    source = _source()
    session.add(source)
    session.flush()
    return source.id


def test_0009_adds_scenes_regions_additively_and_is_reversible(tmp_path: Path) -> None:
    db_path = tmp_path / "up_down.db"
    cfg = _config(db_path)
    command.upgrade(cfg, "0008")
    engine = _engine(db_path)
    try:
        assert "regions" not in {c["name"] for c in inspect(engine).get_columns("scenes")}
        with engine.begin() as conn:  # raw SQL: the ORM model already has the new column
            conn.execute(text(INSERT_SOURCE))
            conn.execute(text(INSERT_SCENE))
    finally:
        engine.dispose()

    command.upgrade(cfg, "0009")
    engine = _engine(db_path)
    try:
        columns = {c["name"]: c["nullable"] for c in inspect(engine).get_columns("scenes")}
        assert columns["regions"] is True
        with Session(engine) as session:
            scene = session.scalars(select(Scene)).one()
            assert scene.regions is None  # an old scene is untouched
            assert scene.ocr == [{"text": "keep"}] and scene.keyframes == ["a.webp"]
        with engine.connect() as conn:
            assert conn.execute(text("SELECT regions FROM scenes")).scalar() is None
    finally:
        engine.dispose()

    command.downgrade(cfg, "0008")
    engine = _engine(db_path)
    try:
        assert "regions" not in {c["name"] for c in inspect(engine).get_columns("scenes")}
        with engine.connect() as conn:  # raw SQL: the ORM model has the column again
            row = conn.execute(text("SELECT ocr, keyframes, end_ms FROM scenes")).one()
        assert (row[0], row[1], row[2]) == ('[{"text": "keep"}]', '["a.webp"]', 2000)
        indexes = {ix["name"]: ix["unique"] for ix in inspect(engine).get_indexes("scenes")}
        assert indexes.get("ix_scenes_source_video_id_start_ms") == 1  # the rebuild kept the index
        assert "ck_scenes_timecode" in text_of_table_sql(engine)
    finally:
        engine.dispose()

    command.upgrade(cfg, "0009")
    engine = _engine(db_path)
    try:
        assert "regions" in {c["name"] for c in inspect(engine).get_columns("scenes")}
    finally:
        engine.dispose()


def test_regions_round_trip_keeps_unicode_and_structure(migrated: Any) -> None:
    with Session(migrated) as session:
        source_id = _add_source(session)
        scene = _scene(source_id, regions=REGIONS)
        session.add(scene)
        session.commit()
    with Session(migrated) as session:
        assert session.scalars(select(Scene.regions)).one() == REGIONS


def test_a_scene_without_regions_is_sql_null_not_json_null(migrated: Any) -> None:
    with Session(migrated) as session:
        source_id = _add_source(session)
        session.add_all([_scene(source_id, 0, regions=None), _scene(source_id, 5000)])
        session.commit()
    with migrated.connect() as conn:
        rows = conn.execute(text("SELECT regions FROM scenes")).all()
    assert [row[0] for row in rows] == [None, None]


def test_repository_sets_clears_and_lists_by_regions(migrated: Any) -> None:
    with Session(migrated) as session:
        source_id = _add_source(session)
        with_regions = _scene(source_id, 0)
        without = _scene(source_id, 5000)
        session.add_all([with_regions, without])
        session.flush()
        repo = SceneRepository(session)
        assert [s.id for s in repo.list_without_regions(source_id)] == [with_regions.id, without.id]
        repo.set_regions(with_regions.id, REGIONS)
        session.commit()
        assert [s.id for s in repo.list_without_regions(source_id)] == [without.id]
        assert repo.require(with_regions.id).regions == REGIONS
        repo.set_regions(with_regions.id, None)
        session.commit()
        assert len(repo.list_without_regions(source_id)) == 2
        assert repo.require(with_regions.id).regions is None
