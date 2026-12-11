from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.brand import seed_snapshot
from tests.helpers.feedback import add_feedback, retire_feedback
from tests.helpers.scenes import add_scene, add_source, make_factory, make_settings

from vian_studio.config import Settings
from vian_studio.domain.enums import EvidenceStatus, FeedbackEffect, FeedbackKind
from vian_studio.intelligence.corrections import load_corrections, removed_by_scene
from vian_studio.models import MenuItem

RELABEL, DEMOTE = FeedbackEffect.RELABEL, FeedbackEffect.DEMOTE


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


def test_only_active_lessons_count_and_aliases_come_from_the_approved_menu(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    seed_snapshot(factory, [("Bò lúc lắc", ["bò lắc"]), ("Phở bò", [])])
    source = add_source(settings, factory)
    a = add_scene(settings, factory, source, start_ms=0)
    b = add_scene(settings, factory, source, start_ms=2000)
    add_feedback(factory, [(a, "Bò lúc lắc", "Phở bò", RELABEL)])
    retired = add_feedback(factory, [(b, None, None, DEMOTE)], kind=FeedbackKind.BAD_CUT)
    retire_feedback(factory, retired)
    with factory() as session:
        corrections = load_corrections(session)
        assert set(corrections) == {a}
        assert set(corrections[a].removed_terms) == {"Bò lúc lắc", "bò lắc"}
        assert corrections[a].added == ("Phở bò",)
        assert load_corrections(session, [b]) == {}
        assert load_corrections(session, []) == {}
        assert removed_by_scene(session, [str(a), str(b), "not-a-uuid"]) == {
            str(a): frozenset({"Bò lúc lắc", "bò lắc"})
        }


def test_a_later_lesson_overrides_an_earlier_one(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    scene = add_scene(settings, factory, add_source(settings, factory), start_ms=0)
    add_feedback(factory, [(scene, "Phở bò", None, RELABEL)])
    add_feedback(factory, [(scene, None, "Phở bò", RELABEL)])
    with factory() as session:
        fix = load_corrections(session, [scene])[scene]
    assert fix.added == ("Phở bò",) and fix.removed == ()


def test_only_verified_menu_items_give_aliases(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    _, ids = seed_snapshot(factory, [("Bò lúc lắc", ["bò lắc"]), ("Phở bò", ["phở tái"])])
    with factory() as session:
        item = session.get(MenuItem, ids["Phở bò"])
        assert item is not None
        item.status = EvidenceStatus.PROVISIONAL
        session.commit()
    scene = add_scene(settings, factory, add_source(settings, factory), start_ms=0)
    add_feedback(factory, [(scene, "Bò lúc lắc", None, RELABEL)])
    add_feedback(factory, [(scene, "Phở bò", None, RELABEL)])
    with factory() as session:
        fix = load_corrections(session, [scene])[scene]
    assert set(fix.removed_terms) == {"Bò lúc lắc", "bò lắc", "Phở bò"}
