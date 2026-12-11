"""0008 `feedback_events`: structured feedback rows, additive and reversible. Temp DBs only."""

import uuid
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from vian_studio.config import DEFAULT_PROJECT_ID
from vian_studio.domain.enums import JobKind
from vian_studio.models import FeedbackEvent, Job
from vian_studio.repositories import FeedbackEventRepository

REPO_ROOT = Path(__file__).resolve().parents[3]
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"

COLUMNS = {
    "id",
    "created_at",
    "updated_at",
    "project_id",
    "source",
    "kind",
    "concept_id",
    "timeline_id",
    "render_id",
    "clip_index",
    "shot_index",
    "at_ms",
    "scene_ref",
    "target_ref",
    "verdict",
    "reason_codes",
    "reason_text",
    "before",
    "after",
    "actor_id",
    "actor_name",
    "batch_id",
    "status",
    "result_timeline_id",
    "lesson_id",
}


def _config(db_path: Path) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


def _engine(db_path: Path) -> Any:
    return create_engine(f"sqlite:///{db_path.as_posix()}")


def _event(**overrides: Any) -> FeedbackEvent:
    fields: dict[str, Any] = {
        "source": "editor",
        "kind": "text_edit",
        "actor_id": "7",
        "actor_name": "Nguoi dung A",
    }
    fields.update(overrides)
    return FeedbackEvent(**fields)


@pytest.fixture
def migrated(tmp_path: Path) -> Any:
    db_path = tmp_path / "events.db"
    command.upgrade(_config(db_path), "0008")
    engine = _engine(db_path)
    try:
        yield engine
    finally:
        engine.dispose()


def test_default_project_id_is_vi_an() -> None:
    assert DEFAULT_PROJECT_ID == "vi-an"


def test_0008_adds_feedback_events_additively_and_is_reversible(tmp_path: Path) -> None:
    db_path = tmp_path / "up_down.db"
    cfg = _config(db_path)
    command.upgrade(cfg, "0007")
    engine = _engine(db_path)
    try:
        with Session(engine) as session:
            session.add(Job(kind=JobKind.SOURCE_SYNC, dedupe_key="keep", payload={}))
            session.commit()
        assert "feedback_events" not in inspect(engine).get_table_names()
    finally:
        engine.dispose()

    command.upgrade(cfg, "0008")
    engine = _engine(db_path)
    try:
        inspector = inspect(engine)
        columns = {c["name"]: c["nullable"] for c in inspector.get_columns("feedback_events")}
        assert set(columns) == COLUMNS
        for required in ("project_id", "source", "kind", "reason_codes", "actor_id", "status"):
            assert columns[required] is False, required
        for optional in (
            "concept_id",
            "timeline_id",
            "render_id",
            "clip_index",
            "shot_index",
            "at_ms",
            "scene_ref",
            "target_ref",
            "verdict",
            "reason_text",
            "before",
            "after",
            "batch_id",
            "result_timeline_id",
            "lesson_id",
        ):
            assert columns[optional] is True, optional
        indexed = {tuple(ix["column_names"]) for ix in inspector.get_indexes("feedback_events")}
        assert {
            ("project_id", "created_at"),
            ("timeline_id",),
            ("batch_id",),
            ("lesson_id",),
        } <= indexed
        # Deleting a script keeps its feedback: no foreign key on any reference column.
        assert inspector.get_foreign_keys("feedback_events") == []
        with Session(engine) as session:
            assert session.scalar(select(Job.dedupe_key)) == "keep"
    finally:
        engine.dispose()

    command.downgrade(cfg, "0007")
    engine = _engine(db_path)
    try:
        assert "feedback_events" not in inspect(engine).get_table_names()
        with Session(engine) as session:
            assert session.scalar(select(Job.dedupe_key)) == "keep"
    finally:
        engine.dispose()

    command.upgrade(cfg, "0008")
    engine = _engine(db_path)
    try:
        assert "feedback_events" in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_defaults_fill_project_status_and_reason_codes(migrated: Any) -> None:
    with Session(migrated) as session:
        session.add(_event())
        session.commit()
    with Session(migrated) as session:
        event = session.scalars(select(FeedbackEvent)).one()
        assert event.project_id == DEFAULT_PROJECT_ID
        assert event.status == "applied"
        assert event.reason_codes == []
        assert event.before is None and event.after is None
        assert event.created_at is not None and event.updated_at is not None


def test_server_defaults_apply_to_a_raw_insert(migrated: Any) -> None:
    """A row written without the ORM still gets project, status and an empty code list."""
    with migrated.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO feedback_events (id, source, kind, actor_id, actor_name) "
                "VALUES ('e1', 'review', 'whole_note', '7', 'Nguoi dung A')"
            )
        )
        row = conn.execute(
            text("SELECT project_id, status, reason_codes FROM feedback_events")
        ).one()
    assert row[0] == DEFAULT_PROJECT_ID and row[1] == "applied" and row[2] == "[]"


def test_before_after_and_reason_codes_round_trip(migrated: Any) -> None:
    timeline, concept, render, batch = (uuid.uuid4() for _ in range(4))
    before = {
        "placement": {"x": 0.5, "y": 0.25},
        "text": "Phở bò tái nạm",
        "list": [1, 2, {"a": None}],
    }
    after = {"placement": {"x": 0.5, "y": 0.75}, "text": "Phở bò tái nạm", "on": True}
    with Session(migrated) as session:
        session.add(
            _event(
                source="editor",
                kind="overlay_move",
                timeline_id=timeline,
                concept_id=concept,
                render_id=render,
                clip_index=2,
                shot_index=1,
                at_ms=4500,
                scene_ref="scene-abc",
                target_ref="overlay:3",
                verdict="doi",
                reason_codes=["qua_thap", "che_mon"],
                reason_text="Chữ che mất món ăn",
                before=before,
                after=after,
                batch_id=batch,
                status="sent",
                result_timeline_id=uuid.uuid4(),
                lesson_id=uuid.uuid4(),
            )
        )
        session.commit()
    with Session(migrated) as session:
        event = session.scalars(select(FeedbackEvent)).one()
        assert event.before == before
        assert event.after == after
        assert event.reason_codes == ["qua_thap", "che_mon"]
        assert event.reason_text == "Chữ che mất món ăn"
        assert (event.timeline_id, event.concept_id, event.render_id) == (timeline, concept, render)
        assert (event.clip_index, event.shot_index, event.at_ms) == (2, 1, 4500)
        assert event.batch_id == batch and event.status == "sent"
    with migrated.connect() as conn:
        # An absent before/after is SQL NULL, not the JSON text 'null'.
        assert conn.execute(text("SELECT count(*) FROM feedback_events")).scalar() == 1


def test_missing_before_after_are_sql_null(migrated: Any) -> None:
    with Session(migrated) as session:
        session.add(_event(before=None, after=None))
        session.commit()
    with migrated.connect() as conn:
        row = conn.execute(text("SELECT before, after FROM feedback_events")).one()
    assert row[0] is None and row[1] is None


@pytest.mark.parametrize("length", [0, 1, 1000])
def test_reason_text_up_to_1000_characters_is_accepted(migrated: Any, length: int) -> None:
    with Session(migrated) as session:
        session.add(_event(reason_text="a" * length))
        session.commit()
        assert len(session.scalars(select(FeedbackEvent.reason_text)).one() or "") == length


def test_reason_text_may_be_missing(migrated: Any) -> None:
    with Session(migrated) as session:
        session.add(_event(reason_text=None))
        session.commit()
        assert session.scalars(select(FeedbackEvent.reason_text)).one() is None


def test_reason_text_over_1000_characters_is_rejected(migrated: Any) -> None:
    with (
        Session(migrated) as session,
        pytest.raises(IntegrityError, match="ck_feedback_events_reason_text"),
    ):
        session.add(_event(reason_text="a" * 1001))
        session.commit()


def test_kind_source_and_status_are_free_strings(migrated: Any) -> None:
    """No CHECK on them: the application validates, so a new kind needs no table rebuild."""
    with Session(migrated) as session:
        session.add(_event(source="mot_nguon_moi", kind="mot_loai_moi", status="mot_trang_thai"))
        session.commit()
        event = session.scalars(select(FeedbackEvent)).one()
        assert (event.source, event.kind, event.status) == (
            "mot_nguon_moi",
            "mot_loai_moi",
            "mot_trang_thai",
        )


def test_a_row_without_actor_or_kind_is_rejected(migrated: Any) -> None:
    with Session(migrated) as session, pytest.raises(IntegrityError):
        session.add(FeedbackEvent(source="editor", kind="text_edit"))
        session.commit()


def test_repository_adds_and_lists_by_timeline_and_batch(migrated: Any) -> None:
    timeline, other, batch = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with Session(migrated) as session:
        repo = FeedbackEventRepository(session)
        first = repo.add(_event(timeline_id=timeline, batch_id=batch, at_ms=100))
        repo.add(_event(timeline_id=timeline, at_ms=200))
        repo.add(_event(timeline_id=other))
        session.commit()
        assert repo.get(first.id) is not None
        assert len(repo.list_for_timeline(timeline)) == 2
        assert [e.id for e in repo.list_for_batch(batch)] == [first.id]
        assert repo.list_for_timeline(uuid.uuid4()) == []
