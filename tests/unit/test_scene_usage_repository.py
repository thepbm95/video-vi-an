import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.scenes import add_scene, add_source, add_usage, make_factory, make_settings

from vian_studio.domain.enums import RenderStatus
from vian_studio.models import RenderJob, SceneUsage
from vian_studio.repositories import SceneUsageRepository

NOW = datetime.now(UTC)


def _scenes(tmp_path: Path, count: int) -> tuple[sessionmaker[Session], list[uuid.UUID]]:
    settings = make_settings(tmp_path)
    factory = make_factory(settings)
    source = add_source(settings, factory)
    ids = [add_scene(settings, factory, source, start_ms=i * 2000) for i in range(count)]
    return factory, ids


def _previous(factory: sessionmaker[Session]) -> frozenset[uuid.UUID]:
    with factory() as session:
        return SceneUsageRepository(session).previous_export_scene_ids()


def test_an_old_approved_export_still_counts(tmp_path: Path) -> None:
    factory, [scene] = _scenes(tmp_path, 1)
    when = NOW - timedelta(days=400)
    add_usage(factory, scene, when, status=RenderStatus.APPROVED, status_changed_at=when)
    assert _previous(factory) == {scene}


def test_with_two_approved_exports_the_newest_wins(tmp_path: Path) -> None:
    factory, [older, newer] = _scenes(tmp_path, 2)
    add_usage(
        factory,
        older,
        NOW - timedelta(days=5),
        status=RenderStatus.APPROVED,
        status_changed_at=NOW - timedelta(days=5),
    )
    add_usage(
        factory,
        newer,
        NOW - timedelta(days=1),
        status=RenderStatus.APPROVED,
        status_changed_at=NOW - timedelta(days=1),
    )
    assert _previous(factory) == {newer}


def test_updated_at_orders_exports_when_status_changed_at_is_null(tmp_path: Path) -> None:
    factory, [older, newer] = _scenes(tmp_path, 2)
    add_usage(factory, older, NOW, status=RenderStatus.APPROVED, status_changed_at=None)
    add_usage(factory, newer, NOW, status=RenderStatus.APPROVED, status_changed_at=None)
    with factory() as session:
        render_of = {u.scene_id: u.render_id for u in session.query(SceneUsage)}
        for scene, days in ((older, 3), (newer, 1)):
            session.execute(
                update(RenderJob)
                .where(RenderJob.id == render_of[scene])
                .values(updated_at=NOW - timedelta(days=days))
            )
        session.commit()
    assert _previous(factory) == {newer}
