"""DB-level constraints, checked against both create_all and the migrated schema."""

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError

from vian_studio.config import Settings
from vian_studio.db import create_db_engine
from vian_studio.models import Base

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "apps" / "api" / "alembic.ini"

INSERT_SOURCE = text(
    "INSERT INTO source_videos (id, platform, platform_video_id, file_path, hash)"
    " VALUES (:id, :platform, :vid, :path, :hash)"
)


@pytest.fixture(params=["create_all", "migrated"])
def engine(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Engine]:
    url = f"sqlite:///{(tmp_path / 'schema.db').as_posix()}"
    if request.param == "migrated":
        cfg = Config(str(ALEMBIC_INI))
        cfg.set_main_option("sqlalchemy.url", url)
        command.upgrade(cfg, "head")
    eng = create_db_engine(Settings(_env_file=None, data_root=tmp_path), url=url)
    if request.param == "create_all":
        Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


def _insert_source(
    conn: Connection,
    platform: str,
    vid: str | None = None,
    path: str | None = None,
    hash_: str | None = None,
) -> str:
    source_id = uuid.uuid4().hex
    conn.execute(
        INSERT_SOURCE,
        {"id": source_id, "platform": platform, "vid": vid, "path": path, "hash": hash_},
    )
    return source_id


def test_tiktok_source_requires_platform_video_id(engine: Engine) -> None:
    with engine.connect() as conn:
        _insert_source(conn, "tiktok", vid="7300000000000000001")
        with pytest.raises(IntegrityError, match="ck_source_videos_tiktok_identity"):
            _insert_source(conn, "tiktok", vid=None)


def test_manual_source_requires_hash_and_file_path(engine: Engine) -> None:
    with engine.connect() as conn:
        _insert_source(conn, "manual", path="originals/a/source.mp4", hash_="a" * 64)
        with pytest.raises(IntegrityError, match="ck_source_videos_manual_identity"):
            _insert_source(conn, "manual", path="originals/b/source.mp4", hash_=None)
        with pytest.raises(IntegrityError, match="ck_source_videos_manual_identity"):
            _insert_source(conn, "manual", path=None, hash_="b" * 64)


def test_manual_source_identity_cannot_be_cleared(engine: Engine) -> None:
    with engine.connect() as conn:
        source_id = _insert_source(conn, "manual", path="originals/a/source.mp4", hash_="a" * 64)
        with pytest.raises(IntegrityError):
            conn.execute(
                text("UPDATE source_videos SET hash = NULL WHERE id = :id"), {"id": source_id}
            )


def test_immutability_trigger_blocks_raw_updates(engine: Engine) -> None:
    with engine.connect() as conn:
        source_id = _insert_source(
            conn, "tiktok", vid="1", path="raw/tiktok/1/source.mp4", hash_="a" * 64
        )
        for column, value in (("hash", "c" * 64), ("file_path", "raw/elsewhere.mp4")):
            with pytest.raises(IntegrityError, match="immutable"):
                conn.execute(
                    text(f"UPDATE source_videos SET {column} = :v WHERE id = :id"),
                    {"v": value, "id": source_id},
                )
        # Write-once: a discovered TikTok row may get its file exactly once.
        pending_id = _insert_source(conn, "tiktok", vid="2")
        conn.execute(
            text("UPDATE source_videos SET hash = :h, file_path = :p WHERE id = :id"),
            {"h": "d" * 64, "p": "raw/tiktok/2/source.mp4", "id": pending_id},
        )


def test_music_rights_check_blocks_raw_activation(engine: Engine) -> None:
    with engine.connect() as conn:
        music_id = uuid.uuid4().hex
        conn.execute(
            text(
                "INSERT INTO music_assets (id, title, file_path, hash, duration_ms)"
                " VALUES (:id, 'Track', 'music/a.mp3', :h, 30000)"
            ),
            {"id": music_id, "h": "9" * 64},
        )
        activate = text("UPDATE music_assets SET status = 'active' WHERE id = :id")
        with pytest.raises(IntegrityError, match="ck_music_assets_active_rights"):
            conn.execute(activate, {"id": music_id})
        conn.execute(
            text("UPDATE music_assets SET rights_note = 'Invoice 42' WHERE id = :id"),
            {"id": music_id},
        )
        with pytest.raises(IntegrityError, match="ck_music_assets_active_rights"):
            conn.execute(activate, {"id": music_id})
        conn.execute(
            text("UPDATE music_assets SET approved_by = 'User C' WHERE id = :id"), {"id": music_id}
        )
        conn.execute(activate, {"id": music_id})
