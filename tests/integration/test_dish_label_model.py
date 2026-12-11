"""dish_labels: one owner decision per clip or per scene; the row goes with its clip or scene."""

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.scenes import add_scene, add_source, make_factory, make_settings

from vian_studio.config import Settings
from vian_studio.models import DishLabel, Scene, SourceVideo


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


def _label(**targets: Any) -> DishLabel:
    return DishLabel(
        confirmed_by="Nguoi dung A",
        confirmed_by_id="7",
        confirmed_at=datetime(2026, 11, 11, 9, 0, tzinfo=UTC),
        **targets,
    )


def _scene(settings: Settings, factory: sessionmaker[Session]) -> uuid.UUID:
    return add_scene(settings, factory, add_source(settings, factory), start_ms=0)


def test_table_has_the_planned_columns(factory: sessionmaker[Session]) -> None:
    with factory() as session:
        columns = {c["name"] for c in inspect(session.get_bind()).get_columns("dish_labels")}
    assert columns == {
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


def test_a_scene_label_keeps_its_dishes_and_defaults_overrode_text_to_false(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    scene = _scene(settings, factory)
    with factory() as session:
        session.add(_label(scene_id=scene, dishes=["Phở bò"]))
        session.commit()
    with factory() as session:
        label = session.scalars(select(DishLabel)).one()
        assert label.scene_id == scene and label.source_video_id is None
        assert label.dishes == ["Phở bò"]
        assert label.overrode_text is False
        assert label.confirmed_by == "Nguoi dung A" and label.confirmed_by_id == "7"
        assert label.confirmed_at == datetime(2026, 11, 11, 9, 0, tzinfo=UTC)


def test_empty_dishes_is_an_empty_list_not_null(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    """`[]` means "không phải món ăn": a stored decision, not a missing one."""
    scene = _scene(settings, factory)
    with factory() as session:
        session.add(_label(scene_id=scene, dishes=[]))
        session.commit()
    with factory() as session:
        dishes = session.scalars(select(DishLabel.dishes)).one()
    assert dishes == []
    assert dishes is not None


def test_a_row_naming_both_a_clip_and_a_scene_is_rejected(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    scene = _scene(settings, factory)
    source = add_source(settings, factory)
    with factory() as session, pytest.raises(IntegrityError, match="ck_dish_labels_one_target"):
        session.add(_label(source_video_id=source, scene_id=scene, dishes=["Gà"]))
        session.commit()


def test_a_row_naming_neither_a_clip_nor_a_scene_is_rejected(
    factory: sessionmaker[Session],
) -> None:
    with factory() as session, pytest.raises(IntegrityError, match="ck_dish_labels_one_target"):
        session.add(_label(dishes=["Gà"]))
        session.commit()


def test_two_labels_for_one_scene_are_rejected(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    scene = _scene(settings, factory)
    with factory() as session:
        session.add(_label(scene_id=scene, dishes=["Gà"]))
        session.commit()
    with factory() as session, pytest.raises(IntegrityError, match="dish_labels.scene_id"):
        session.add(_label(scene_id=scene, dishes=["Bò"]))
        session.commit()


def test_two_labels_for_one_clip_are_rejected(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source = add_source(settings, factory)
    with factory() as session:
        session.add(_label(source_video_id=source, dishes=["Gà"]))
        session.commit()
    with factory() as session, pytest.raises(IntegrityError, match="dish_labels.source_video_id"):
        session.add(_label(source_video_id=source, dishes=["Bò"]))
        session.commit()


def test_a_clip_label_and_a_scene_label_of_the_same_clip_can_coexist(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source = add_source(settings, factory)
    scene = add_scene(settings, factory, source, start_ms=0)
    with factory() as session:
        session.add(_label(source_video_id=source, dishes=["Gà"]))
        session.add(_label(scene_id=scene, dishes=[]))
        session.commit()
    with factory() as session:
        assert len(session.scalars(select(DishLabel)).all()) == 2


def test_deleting_a_scene_deletes_its_label(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    scene = _scene(settings, factory)
    with factory() as session:
        session.add(_label(scene_id=scene, dishes=["Gà"]))
        session.commit()
    with factory() as session:
        session.delete(session.get(Scene, scene))
        session.commit()
    with factory() as session:
        assert session.scalars(select(DishLabel)).all() == []


def test_deleting_a_clip_deletes_its_label(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source = add_source(settings, factory)
    with factory() as session:
        session.add(_label(source_video_id=source, dishes=["Gà"]))
        session.commit()
    with factory() as session:
        session.delete(session.get(SourceVideo, source))
        session.commit()
    with factory() as session:
        assert session.scalars(select(DishLabel)).all() == []
