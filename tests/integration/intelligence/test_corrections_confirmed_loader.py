"""`load_corrections` with owner labels: older removals are overruled, newer ones kept."""

from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.brand import seed_snapshot
from tests.helpers.dish_labels import T0, add_label
from tests.helpers.feedback import add_feedback
from tests.helpers.scenes import add_scene, add_source, make_factory, make_settings

from vian_studio.config import Settings
from vian_studio.domain.enums import FeedbackEffect
from vian_studio.intelligence.corrections import load_corrections, removed_by_scene

MENU = [("Bò lúc lắc", ["bò lắc"]), ("Phở bò", [])]
RELABEL = FeedbackEffect.RELABEL
BEFORE, AFTER = T0 - timedelta(hours=1), T0 + timedelta(hours=1)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    seed = make_factory(settings)
    seed_snapshot(seed, MENU)
    return seed


def test_an_older_removal_is_overruled_and_a_newer_one_is_kept(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source = add_source(settings, factory)
    older = add_scene(settings, factory, source, start_ms=0)
    newer = add_scene(settings, factory, source, start_ms=2000)
    add_label(factory, ["Bò lúc lắc"], scene=older, at=T0)
    add_label(factory, ["Bò lúc lắc"], scene=newer, at=T0)
    add_feedback(factory, [(older, "bò lắc", None, RELABEL)], created_at=BEFORE)
    add_feedback(factory, [(newer, "bò lắc", None, RELABEL)], created_at=AFTER)
    with factory() as session:
        corrections = load_corrections(session)
        assert set(corrections) == {newer}
        assert set(corrections[newer].removed_terms) == {"Bò lúc lắc", "bò lắc"}
        assert removed_by_scene(session, [str(older), str(newer)]) == {
            str(newer): frozenset({"Bò lúc lắc", "bò lắc"})
        }
        assert load_corrections(session, [older]) == {}


def test_a_clip_default_overrules_an_older_removal_on_its_scenes(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source = add_source(settings, factory)
    scene = add_scene(settings, factory, source, start_ms=0)
    add_label(factory, ["Bò lúc lắc"], source=source, at=T0)
    add_feedback(factory, [(scene, "Bò lúc lắc", None, RELABEL)], created_at=BEFORE)
    with factory() as session:
        assert load_corrections(session) == {}


def test_a_label_that_does_not_decide_the_scene_overrules_nothing(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source = add_source(settings, factory)
    multi = add_scene(settings, factory, source, start_ms=0)
    other = add_scene(settings, factory, add_source(settings, factory), start_ms=0)
    orphaned = add_scene(settings, factory, add_source(settings, factory), start_ms=0)
    not_a_dish = add_scene(settings, factory, add_source(settings, factory), start_ms=0)
    add_label(factory, ["Bò lúc lắc", "Phở bò"], source=source, at=T0)  # not inherited
    add_label(factory, ["Phở bò"], scene=other, at=T0)  # another dish
    add_label(factory, ["Bò lúc lắc", "Món đã bỏ"], scene=orphaned, at=T0)  # void decision
    add_label(factory, [], scene=not_a_dish, at=T0)  # no dish named
    for scene in (multi, other, orphaned, not_a_dish):
        add_feedback(factory, [(scene, "Bò lúc lắc", None, RELABEL)], created_at=BEFORE)
    with factory() as session:
        assert set(load_corrections(session)) == {multi, other, orphaned, not_a_dish}


def test_owner_labels_are_only_read_when_a_lesson_removes_a_dish(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    scene = add_scene(settings, factory, add_source(settings, factory), start_ms=0)
    add_label(factory, ["Phở bò"], scene=scene)
    add_feedback(factory, [(scene, None, "Phở bò", RELABEL)])  # an addition only
    seen: list[str] = []

    def record(conn: object, cursor: object, statement: str, *rest: object) -> None:
        seen.append(statement)

    with factory() as session:
        engine = session.get_bind()
        event.listen(engine, "before_cursor_execute", record)
        try:
            assert scene in load_corrections(session)
        finally:
            event.remove(engine, "before_cursor_execute", record)
    assert not any("dish_labels" in statement for statement in seen)
