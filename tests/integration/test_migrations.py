import sqlite3
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session

from vian_studio.domain.enums import JobKind
from vian_studio.models import Base, Concept, Job, Script

REPO_ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"

SPEC_TABLES = {
    "source_videos",
    "scenes",
    "scene_tags",
    "embeddings",
    "concepts",
    "scripts",
    "timelines",
    "render_jobs",
    "reviews",
    "scene_usage",
    "ai_runs",
    "brand_snapshots",
    "menu_items",
    "voice_profiles",
    "tts_assets",
    "settings",
}
EXTRA_TABLES = {
    "jobs",
    "music_assets",
    "audit_events",
    "schedule_slots",
    "feedback_items",
    "feedback_scenes",
    "dish_labels",
    "feedback_events",
}

REQUIRED_INDEXES = {
    "source_videos": {"ix_source_videos_import_status"},
    "jobs": {"ix_jobs_status_priority", "uq_jobs_active_kind_dedupe_key"},
    "scenes": {"ix_scenes_source_video_id_start_ms"},
    "reviews": {"ix_reviews_decision_created_at", "ix_reviews_render_id"},
    "render_jobs": {"ix_render_jobs_status"},
    "scene_usage": {"ix_scene_usage_scene_id_used_at", "ix_scene_usage_used_at"},
}


def _config(db_path: Path) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


def test_upgrade_head_creates_spec_tables_and_downgrade_base(tmp_path: Path) -> None:
    db_path = tmp_path / "migrate.db"
    cfg = _config(db_path)

    command.upgrade(cfg, "head")

    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert SPEC_TABLES | EXTRA_TABLES <= tables
        for table, expected in REQUIRED_INDEXES.items():
            names = {ix["name"] for ix in inspector.get_indexes(table)}
            assert expected <= names, (table, names)
        with engine.connect() as conn:
            triggers = conn.execute(
                text("SELECT name FROM sqlite_master WHERE type = 'trigger'")
            ).scalars()
            assert "trg_source_videos_immutable_media" in set(triggers)
    finally:
        engine.dispose()

    command.downgrade(cfg, "base")

    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    try:
        remaining = set(inspect(engine).get_table_names()) - {"alembic_version"}
        assert remaining == set()
    finally:
        engine.dispose()


def test_migrated_db_accepts_every_job_kind(tmp_path: Path) -> None:
    db_path = tmp_path / "kinds.db"
    command.upgrade(_config(db_path), "head")

    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    try:
        with Session(engine) as session:
            for kind in JobKind:
                session.add(Job(kind=kind, dedupe_key=f"{kind.value}:x", payload={}))
            session.commit()
            kinds = set(session.scalars(select(Job.kind)))
        assert JobKind.SOURCE_INDEX in kinds
        assert kinds == set(JobKind)
    finally:
        engine.dispose()


def test_migration_matches_models(tmp_path: Path) -> None:
    db_path = tmp_path / "drift.db"
    command.upgrade(_config(db_path), "head")

    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    try:
        with engine.connect() as conn:
            context = MigrationContext.configure(conn, opts={"compare_type": True})
            diff = compare_metadata(context, Base.metadata)
        assert diff == []
        model_tables = set(Base.metadata.tables)
        assert model_tables == SPEC_TABLES | EXTRA_TABLES
    finally:
        engine.dispose()


def test_downgrade_0003_keeps_rows_with_foreign_keys_on(tmp_path: Path) -> None:
    """Dropping `concepts.data` recreates the table (SQLite batch). With foreign keys enforced
    and child rows present (scripts -> concepts) the downgrade must neither fail nor lose rows."""
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    def enable_foreign_keys(dbapi_connection: object, _record: object) -> None:
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    db_path = tmp_path / "downgrade.db"
    cfg = _config(db_path)
    event.listen(Engine, "connect", enable_foreign_keys)
    try:
        command.upgrade(cfg, "head")
        engine = create_engine(f"sqlite:///{db_path.as_posix()}")
        try:
            with Session(engine) as session:
                assert session.execute(text("PRAGMA foreign_keys")).scalar() == 1
                concept = Concept(
                    pillar="food_craving",
                    prompt_version="concept-v1",
                    summary="keep me",
                    data={"angle": "x"},
                )
                session.add(concept)
                session.flush()
                session.add(
                    Script(concept_id=concept.id, version=1, hook="h", body="b", caption="c")
                )
                session.commit()
                concept_id = concept.id
        finally:
            engine.dispose()

        command.downgrade(cfg, "0002")

        engine = create_engine(f"sqlite:///{db_path.as_posix()}")
        try:
            with engine.connect() as conn:
                columns = {c["name"] for c in inspect(conn).get_columns("concepts")}
                assert "data" not in columns
                summaries = list(conn.execute(text("SELECT id, summary FROM concepts")))
                assert [row[1] for row in summaries] == ["keep me"]
                assert conn.execute(text("SELECT count(*) FROM scripts")).scalar() == 1
                assert list(conn.execute(text("PRAGMA foreign_key_check"))) == []
            assert concept_id is not None
        finally:
            engine.dispose()
    finally:
        event.remove(Engine, "connect", enable_foreign_keys)


def test_downgrade_0003_pauses_and_restores_foreign_keys_even_inside_a_transaction(
    tmp_path: Path,
) -> None:
    """`PRAGMA foreign_keys` is ignored inside a transaction, so the downgrade must leave it first
    (an earlier write of the same run would otherwise make the pause a silent no-op), and the
    connection must come back with enforcement on."""
    import importlib.util

    from alembic.operations import Operations
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    def enable_foreign_keys(dbapi_connection: object, _record: object) -> None:
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    db_path = tmp_path / "pragma.db"
    command.upgrade(_config(db_path), "head")
    spec = importlib.util.spec_from_file_location(
        "migration_0003", ALEMBIC_INI.parent / "alembic" / "versions" / "0003_concept_data.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    event.listen(Engine, "connect", enable_foreign_keys)
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    try:
        with engine.connect() as conn:
            with Operations.context(MigrationContext.configure(conn)):
                conn.exec_driver_sql(
                    "INSERT INTO concepts (id, pillar, prompt_version, summary, status, "
                    "created_at, updated_at) VALUES ('c1', 'food_craving', 'v', 's', 'proposed', "
                    "'2026-01-01', '2026-01-01')"
                )  # opens a transaction before the downgrade runs
                conn.exec_driver_sql(
                    "INSERT INTO scripts (id, concept_id, version, hook, body, caption, claims, "
                    "created_at, updated_at) VALUES ('s1', 'c1', 1, 'h', 'b', 'c', '[]', "
                    "'2026-01-01', '2026-01-01')"
                )  # a child row: dropping the old table with enforcement on would fail
                assert conn.in_transaction()
                module.downgrade()
            assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
            assert "data" not in {c["name"] for c in inspect(conn).get_columns("concepts")}
            assert conn.exec_driver_sql("SELECT count(*) FROM concepts").scalar() == 1
    finally:
        event.remove(Engine, "connect", enable_foreign_keys)
        engine.dispose()


class _FlakyCommit:
    """A sqlite3 connection whose Nth `commit()` (counted once armed) raises. In the downgrade:
    1 = the initial commit, 2 = alembic's batch scope (through SQLAlchemy), 3 = the commit after
    the recreate, 4 = the commit that precedes switching enforcement back on."""

    def __init__(self, raw: sqlite3.Connection, fail_on: dict[int, str]) -> None:
        self.raw = raw
        self.fail_on = fail_on
        self.armed = False
        self.calls = 0

    def commit(self) -> None:
        if self.armed:
            self.calls += 1
            if self.calls in self.fail_on:
                raise sqlite3.OperationalError(self.fail_on[self.calls])
        self.raw.commit()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.raw, name)


@pytest.mark.parametrize(
    ("fail_on", "expected"),
    [
        ({3: "disk full", 4: "locked"}, "disk full"),  # the original error is not masked
        ({4: "locked"}, "locked"),  # the final commit alone failing is still reported
    ],
)
def test_downgrade_0003_restores_foreign_keys_when_a_commit_fails(
    tmp_path: Path, fail_on: dict[int, str], expected: str
) -> None:
    import importlib.util

    from alembic.operations import Operations

    db_path = tmp_path / "flaky.db"
    command.upgrade(_config(db_path), "head")
    spec = importlib.util.spec_from_file_location(
        "migration_0003_flaky", ALEMBIC_INI.parent / "alembic" / "versions" / "0003_concept_data.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def creator() -> _FlakyCommit:
        raw = sqlite3.connect(db_path.as_posix(), check_same_thread=False)
        raw.execute("PRAGMA foreign_keys=ON")
        return _FlakyCommit(raw, fail_on)

    engine = create_engine("sqlite://", creator=creator)
    try:
        with engine.connect() as conn:
            flaky = conn.connection.driver_connection
            assert isinstance(flaky, _FlakyCommit)
            flaky.armed = True
            with (
                Operations.context(MigrationContext.configure(conn)),
                pytest.raises(sqlite3.OperationalError, match=expected),
            ):
                module.downgrade()
            assert flaky.raw.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        engine.dispose()


def test_0004_adds_schedule_slots_additively_and_is_reversible(tmp_path: Path) -> None:
    """0004 only adds `schedule_slots` (unique per schedule+slot); jobs survive its downgrade."""
    db_path = tmp_path / "slots.db"
    cfg = _config(db_path)
    command.upgrade(cfg, "0003")
    engine = create_db_engine_for(db_path)
    try:
        with Session(engine) as session:
            session.add(Job(kind=JobKind.SOURCE_SYNC, dedupe_key="keep", payload={}))
            session.commit()
        assert "schedule_slots" not in inspect(engine).get_table_names()
    finally:
        engine.dispose()

    command.upgrade(cfg, "0004")
    engine = create_db_engine_for(db_path)
    try:
        inspector = inspect(engine)
        assert "schedule_slots" in inspector.get_table_names()
        columns = {c["name"] for c in inspector.get_columns("schedule_slots")}
        assert {"schedule", "slot", "job_ids", "id"} <= columns
        uniques = [
            tuple(u["column_names"]) for u in inspector.get_unique_constraints("schedule_slots")
        ]
        assert ("schedule", "slot") in uniques
        with Session(engine) as session:
            assert session.scalar(select(Job.dedupe_key)) == "keep"
    finally:
        engine.dispose()

    command.downgrade(cfg, "0003")
    engine = create_db_engine_for(db_path)
    try:
        assert "schedule_slots" not in inspect(engine).get_table_names()
        with Session(engine) as session:
            assert session.scalar(select(Job.dedupe_key)) == "keep"
    finally:
        engine.dispose()


def test_0005_adds_feedback_tables_additively_and_is_reversible(tmp_path: Path) -> None:
    """0005 only adds the Báo sai tables; a lesson has no hard FK to scripts (a deleted script
    keeps its lesson) and its scene rows go with the lesson or the scene."""
    db_path = tmp_path / "feedback.db"
    cfg = _config(db_path)
    command.upgrade(cfg, "0004")
    engine = create_db_engine_for(db_path)
    try:
        with Session(engine) as session:
            session.add(Job(kind=JobKind.SOURCE_SYNC, dedupe_key="keep", payload={}))
            session.commit()
        assert "feedback_items" not in inspect(engine).get_table_names()
    finally:
        engine.dispose()

    command.upgrade(cfg, "0005")
    engine = create_db_engine_for(db_path)
    try:
        inspector = inspect(engine)
        items = {c["name"] for c in inspector.get_columns("feedback_items")}
        assert {
            "id",
            "created_at",
            "created_by",
            "kind",
            "reason",
            "timeline_id",
            "concept_id",
            "active",
        } <= items
        scenes = {c["name"] for c in inspector.get_columns("feedback_scenes")}
        assert {"id", "feedback_id", "scene_id", "wrong_dish", "right_dish", "effect"} <= scenes
        assert inspector.get_foreign_keys("feedback_items") == []
        targets = {
            fk["referred_table"]: fk["options"].get("ondelete")
            for fk in inspector.get_foreign_keys("feedback_scenes")
        }
        assert targets == {"feedback_items": "CASCADE", "scenes": "CASCADE"}
        with Session(engine) as session:
            assert session.scalar(select(Job.dedupe_key)) == "keep"
    finally:
        engine.dispose()

    command.downgrade(cfg, "0004")
    engine = create_db_engine_for(db_path)
    try:
        assert not {"feedback_items", "feedback_scenes"} & set(inspect(engine).get_table_names())
        with Session(engine) as session:
            assert session.scalar(select(Job.dedupe_key)) == "keep"
    finally:
        engine.dispose()


def test_0007_adds_dish_labels_additively_and_is_reversible(tmp_path: Path) -> None:
    """0007 only adds `dish_labels`: one owner decision per clip or per scene, deleted with its
    clip or scene. Jobs survive its upgrade and its downgrade, and the upgrade runs again."""
    db_path = tmp_path / "dish_labels.db"
    cfg = _config(db_path)
    command.upgrade(cfg, "0006")
    engine = create_db_engine_for(db_path)
    try:
        with Session(engine) as session:
            session.add(Job(kind=JobKind.SOURCE_SYNC, dedupe_key="keep", payload={}))
            session.commit()
        assert "dish_labels" not in inspect(engine).get_table_names()
    finally:
        engine.dispose()

    command.upgrade(cfg, "0007")
    engine = create_db_engine_for(db_path)
    try:
        inspector = inspect(engine)
        columns = {c["name"]: c["nullable"] for c in inspector.get_columns("dish_labels")}
        assert set(columns) == {
            "id",
            "created_at",
            "updated_at",
            "source_video_id",
            "scene_id",
            "dishes",
            "menu_snapshot_id",
            "confirmed_by",
            "confirmed_by_id",
            "confirmed_at",
            "overrode_text",
        }
        assert columns["source_video_id"] is True and columns["scene_id"] is True
        assert columns["menu_snapshot_id"] is True
        assert columns["dishes"] is False and columns["confirmed_at"] is False
        targets = {
            fk["referred_table"]: fk["options"].get("ondelete")
            for fk in inspector.get_foreign_keys("dish_labels")
        }
        assert targets == {"source_videos": "CASCADE", "scenes": "CASCADE"}
        uniques = {
            tuple(u["column_names"]) for u in inspector.get_unique_constraints("dish_labels")
        }
        assert uniques == {("source_video_id",), ("scene_id",)}
        with Session(engine) as session:
            assert session.scalar(select(Job.dedupe_key)) == "keep"
    finally:
        engine.dispose()

    command.downgrade(cfg, "0006")
    engine = create_db_engine_for(db_path)
    try:
        assert "dish_labels" not in inspect(engine).get_table_names()
        with Session(engine) as session:
            assert session.scalar(select(Job.dedupe_key)) == "keep"
    finally:
        engine.dispose()

    command.upgrade(cfg, "0007")
    engine = create_db_engine_for(db_path)
    try:
        assert "dish_labels" in inspect(engine).get_table_names()
        with Session(engine) as session:
            assert session.scalar(select(Job.dedupe_key)) == "keep"
    finally:
        engine.dispose()


def create_db_engine_for(db_path: Path) -> Any:
    return create_engine(f"sqlite:///{db_path.as_posix()}")
