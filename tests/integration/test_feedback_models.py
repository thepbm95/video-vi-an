"""feedback_items / feedback_scenes: a lesson owns its scene rows; deleting a scene drops them."""

import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.feedback import add_feedback
from tests.helpers.scenes import add_scene, add_source, make_factory, make_settings

from vian_studio.config import Settings
from vian_studio.domain.enums import FeedbackEffect, FeedbackKind
from vian_studio.models import FeedbackItem, FeedbackScene, Scene


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


def _scene(settings: Settings, factory: sessionmaker[Session]) -> uuid.UUID:
    return add_scene(settings, factory, add_source(settings, factory), start_ms=0)


def test_a_lesson_keeps_its_scene_rows_and_starts_active(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    scene = _scene(settings, factory)
    feedback_id = add_feedback(factory, [(scene, "Bò lúc lắc", "Phở bò", FeedbackEffect.RELABEL)])
    with factory() as session:
        item = session.get(FeedbackItem, feedback_id)
        assert item is not None and item.active is True
        assert item.kind is FeedbackKind.WRONG_DISH and item.created_by == "Nguoi dung A"
        assert [(s.scene_id, s.wrong_dish, s.right_dish, s.effect) for s in item.scenes] == [
            (scene, "Bò lúc lắc", "Phở bò", FeedbackEffect.RELABEL)
        ]


def test_deleting_a_lesson_deletes_its_scene_rows(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    scene = _scene(settings, factory)
    feedback_id = add_feedback(factory, [(scene, None, None, FeedbackEffect.DEMOTE)])
    with factory() as session:
        session.delete(session.get(FeedbackItem, feedback_id))
        session.commit()
        assert session.scalars(select(FeedbackScene)).all() == []


def test_deleting_a_scene_drops_its_rows_but_keeps_the_lesson(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    scene = _scene(settings, factory)
    feedback_id = add_feedback(factory, [(scene, "Gà", None, FeedbackEffect.RELABEL)])
    with factory() as session:
        session.delete(session.get(Scene, scene))
        session.commit()
    with factory() as session:
        assert session.get(FeedbackItem, feedback_id) is not None
        assert session.scalars(select(FeedbackScene)).all() == []


@pytest.mark.parametrize("reason", ["", "x" * 1001])
def test_a_reason_has_1_to_1000_characters(factory: sessionmaker[Session], reason: str) -> None:
    with factory() as session, pytest.raises(IntegrityError):
        session.add(FeedbackItem(created_by="Nguoi dung A", kind=FeedbackKind.OTHER, reason=reason))
        session.commit()
