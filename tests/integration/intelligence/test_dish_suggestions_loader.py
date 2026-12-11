"""`load_dish_suggestions`: one page of clips, read from the database."""

import uuid
from pathlib import Path

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.brand import seed_snapshot
from tests.helpers.feedback import add_feedback
from tests.helpers.scenes import add_scene, add_source, make_factory, make_settings

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.domain.enums import FeedbackEffect
from vian_studio.intelligence.dish_suggestions import load_dish_suggestions
from vian_studio.models import Scene, SceneTag, SourceVideo

MENU = [("Cá kho tộ", ["cá kho làng Vũ Đại"]), ("Phở bò", []), ("Bún chả", [])]
RELABEL = FeedbackEffect.RELABEL


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    seed = make_factory(settings)
    seed_snapshot(seed, MENU)
    return seed


@pytest.fixture
def resolver(settings: Settings, factory: sessionmaker[Session]) -> EvidenceResolver:
    return EvidenceResolver(settings, factory)


def tag(factory: sessionmaker[Session], scene: uuid.UUID, text: str, confidence: float) -> None:
    with factory() as session:
        session.add(
            SceneTag(
                scene_id=scene,
                tag=text,
                confidence=confidence,
                source_model="catalog",
                analysis_version="catalog-v1",
            )
        )
        session.commit()


def caption(factory: sessionmaker[Session], source: uuid.UUID, text: str) -> None:
    with factory() as session:
        row = session.get(SourceVideo, source)
        assert row is not None
        row.caption = text
        session.commit()


def test_a_clip_gets_suggestions_from_text_catalog_staff_and_file_name(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    source = add_source(settings, factory)
    caption(factory, source, "bun-cha-01")
    a = add_scene(settings, factory, source, start_ms=0, transcript="Cá kho tộ rất ngon")
    b = add_scene(settings, factory, source, start_ms=2000)
    tag(factory, b, "Phở bò", 0.8)
    add_feedback(factory, [(b, None, "Bún chả", RELABEL)])
    with factory() as session:
        found = load_dish_suggestions(session, resolver, [source])[source]
    assert [(s.dish, s.sources[0]) for s in found] == [
        ("Cá kho tộ", "text"),
        ("Bún chả", "staff"),
        ("Phở bò", "catalog_strong"),
    ]
    assert found[1].sources == ("staff", "filename")
    assert (found[0].scenes, found[0].of) == (1, 2)
    assert found[0].snippet == "Cá kho tộ rất ngon"
    assert a is not None


def test_a_dish_staff_removed_and_an_ineligible_scene_give_nothing(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    source = add_source(settings, factory)
    removed = add_scene(settings, factory, source, start_ms=0, transcript="Cá kho tộ")
    blocked = add_scene(settings, factory, source, start_ms=2000, transcript="Phở bò")
    add_feedback(factory, [(removed, "Cá kho tộ", None, RELABEL)])
    with factory() as session:
        scene = session.get(Scene, blocked)
        assert scene is not None
        scene.quality_scores = {**(scene.quality_scores or {}), "blocked": True}
        session.commit()
    with factory() as session:
        assert load_dish_suggestions(session, resolver, [source]) == {source: []}


def test_only_the_asked_clips_are_answered_and_unknown_ones_are_empty(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    one = add_source(settings, factory)
    two = add_source(settings, factory)
    add_scene(settings, factory, one, start_ms=0, transcript="Phở bò")
    add_scene(settings, factory, two, start_ms=0, transcript="Bún chả")
    ghost = uuid.uuid4()
    with factory() as session:
        found = load_dish_suggestions(session, resolver, [one, ghost])
        assert set(found) == {one, ghost}
        assert [s.dish for s in found[one]] == ["Phở bò"] and found[ghost] == []
        assert load_dish_suggestions(session, resolver, []) == {}


def test_query_count_does_not_grow_with_the_number_of_clips(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    sources = []
    for _ in range(12):
        source = add_source(settings, factory)
        scene = add_scene(settings, factory, source, start_ms=0, transcript="xin chào")
        tag(factory, scene, "Bún chả", 0.9)
        sources.append(source)
    add_feedback(factory, [(scene, "Phở bò", None, RELABEL)])  # a Báo sai is loaded in both runs
    # (no clip text names a dish, so the resolver, which reads the menu per check, is not called)

    def statements(ids: list[uuid.UUID]) -> int:
        seen: list[str] = []

        def record(conn: object, cursor: object, statement: str, *rest: object) -> None:
            seen.append(statement)

        with factory() as session:
            engine = session.get_bind()
            event.listen(engine, "before_cursor_execute", record)
            try:
                load_dish_suggestions(session, resolver, ids)
            finally:
                event.remove(engine, "before_cursor_execute", record)
        return len(seen)

    few, many = statements(sources[-2:]), statements(sources)
    assert few == many
