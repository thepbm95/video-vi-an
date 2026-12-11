"""Reading owner dish labels: the by-ref map the claim checker takes, and its query cost."""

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
from vian_studio.intelligence.dish_labels import (
    confirmation_times,
    load_owner_labels,
    owner_dishes_by_ref,
)

MENU = [("Bò lúc lắc", ["bò lắc"]), ("Phở bò", []), ("Cá kho tộ", [])]
RELABEL = FeedbackEffect.RELABEL


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    seed = make_factory(settings)
    seed_snapshot(seed, MENU)
    return seed


def test_no_labels_means_an_empty_map_and_no_menu_read(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    scene = add_scene(settings, factory, add_source(settings, factory), start_ms=0)
    with factory() as session:
        assert owner_dishes_by_ref(session, [str(scene)]) == {}
        assert not load_owner_labels(session)


def test_by_ref_map_holds_only_scenes_with_a_decision_in_force(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    clip = add_source(settings, factory)
    inherits = add_scene(settings, factory, clip, start_ms=0)
    own = add_scene(settings, factory, clip, start_ms=2000)
    not_a_dish = add_scene(settings, factory, clip, start_ms=4000)
    elsewhere = add_scene(settings, factory, add_source(settings, factory), start_ms=0)
    add_label(factory, ["bò lắc"], source=clip)
    add_label(factory, ["Phở bò"], scene=own)
    add_label(factory, [], scene=not_a_dish)
    refs = [str(inherits), str(own), str(not_a_dish), str(elsewhere), "not-a-uuid"]
    with factory() as session:
        assert owner_dishes_by_ref(session, refs) == {
            str(inherits): frozenset({"Bò lúc lắc"}),
            str(own): frozenset({"Phở bò"}),
            str(not_a_dish): frozenset(),
        }
        assert owner_dishes_by_ref(session, []) == {}
        assert owner_dishes_by_ref(session, ["not-a-uuid"]) == {}


def test_a_multi_dish_clip_row_gives_its_scenes_nothing(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    clip = add_source(settings, factory)
    scene = add_scene(settings, factory, clip, start_ms=0)
    add_label(factory, ["Phở bò", "Cá kho tộ"], source=clip)
    with factory() as session:
        assert owner_dishes_by_ref(session, [str(scene)]) == {}


def test_a_label_for_a_dish_that_left_the_menu_is_void(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    scene = add_scene(settings, factory, add_source(settings, factory), start_ms=0)
    add_label(factory, ["Món đã bỏ"], scene=scene)
    with factory() as session:
        assert owner_dishes_by_ref(session, [str(scene)]) == {}
        flagged = load_owner_labels(session).for_scene(scene, None)
        assert flagged is not None and flagged.orphaned == ("Món đã bỏ",)


def test_a_label_survives_a_new_snapshot_that_keeps_the_name(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    scene = add_scene(settings, factory, add_source(settings, factory), start_ms=0)
    add_label(factory, ["Phở bò"], scene=scene)
    seed_snapshot(factory, [("Phở bò", []), ("Gà", [])], replace_approved=True)
    with factory() as session:
        assert owner_dishes_by_ref(session, [str(scene)]) == {str(scene): frozenset({"Phở bò"})}


def test_a_newer_bao_sai_removal_suspends_and_an_older_one_does_not(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    clip = add_source(settings, factory)
    newer = add_scene(settings, factory, clip, start_ms=0)
    older = add_scene(settings, factory, clip, start_ms=2000)
    add_label(factory, ["Phở bò", "Cá kho tộ"], scene=newer)
    add_label(factory, ["Phở bò", "Cá kho tộ"], scene=older)
    add_feedback(factory, [(newer, "Phở bò", None, RELABEL)], created_at=T0 + timedelta(hours=1))
    add_feedback(factory, [(older, "Phở bò", None, RELABEL)], created_at=T0 - timedelta(hours=1))
    with factory() as session:
        assert owner_dishes_by_ref(session, [str(newer), str(older)]) == {
            str(newer): frozenset({"Cá kho tộ"}),
            str(older): frozenset({"Phở bò", "Cá kho tộ"}),
        }


def test_confirmation_times_cover_scene_and_inherited_clip_rows_only(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    clip = add_source(settings, factory)
    inherits = add_scene(settings, factory, clip, start_ms=0)
    own = add_scene(settings, factory, clip, start_ms=2000)
    empty = add_scene(settings, factory, clip, start_ms=4000)
    bare = add_scene(settings, factory, add_source(settings, factory), start_ms=0)
    add_label(factory, ["Bò lúc lắc"], source=clip, at=T0)
    add_label(factory, ["Phở bò"], scene=own, at=T0 + timedelta(hours=2))
    add_label(factory, [], scene=empty)
    with factory() as session:
        times = confirmation_times(session, [inherits, own, empty, bare])
        assert times == {
            inherits: {"bo luc lac": T0},
            own: {"pho bo": T0 + timedelta(hours=2)},
        }
        assert confirmation_times(session, []) == {}


def test_confirmation_times_skip_a_void_decision_when_the_menu_is_known(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    scene = add_scene(settings, factory, add_source(settings, factory), start_ms=0)
    add_label(factory, ["Phở bò", "Món đã bỏ"], scene=scene)
    with factory() as session:
        assert scene in confirmation_times(session, [scene])
        assert confirmation_times(session, [scene], MENU) == {}


def _statements(factory: sessionmaker[Session], run: object) -> int:
    count = 0

    def tick(*_: object) -> None:
        nonlocal count
        count += 1

    with factory() as session:
        engine = session.get_bind()
        event.listen(engine, "before_cursor_execute", tick)
        try:
            assert callable(run)
            run(session)
        finally:
            event.remove(engine, "before_cursor_execute", tick)
    return count


def test_query_count_does_not_grow_with_the_number_of_scenes(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    clip = add_source(settings, factory)
    scenes = [add_scene(settings, factory, clip, start_ms=i * 2000) for i in range(30)]
    add_label(factory, ["Phở bò"], source=clip)
    add_label(factory, ["Cá kho tộ"], scene=scenes[0])
    add_feedback(
        factory, [(scenes[1], "Phở bò", None, RELABEL)], created_at=T0 + timedelta(hours=1)
    )

    def run(refs: list[str]):  # noqa: ANN202
        return lambda session: owner_dishes_by_ref(session, refs)

    few = _statements(factory, run([str(scenes[0]), str(scenes[1])]))
    many = _statements(factory, run([str(s) for s in scenes]))
    assert many == few
    assert many <= 10
