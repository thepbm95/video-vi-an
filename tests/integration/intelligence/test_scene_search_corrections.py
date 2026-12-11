"""Scene search follows Báo sai: a removed dish stops matching, an added one matches, a bad cut
ranks lower, and retiring the lesson gives the old result back."""

import uuid
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.feedback import add_feedback, retire_feedback
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.intelligence.test_scene_search import World

from vian_studio.config import Settings
from vian_studio.domain.enums import FeedbackEffect, FeedbackKind
from vian_studio.intelligence.scene_search import SceneFilters, SceneHit

DISH = "Bò lúc lắc"
RELABEL, DEMOTE = FeedbackEffect.RELABEL, FeedbackEffect.DEMOTE


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    return World(settings, factory, FakeEmbedder())


@pytest.fixture
def pair(world: World) -> tuple[uuid.UUID, uuid.UUID]:
    """Two look-alike scenes of one source (same picture): only `tagged` has the dish tag. The
    query words are on no concept axis of the fake embedder, so both similarities are equal and
    only the lexical part (what this feature corrects) separates them."""
    source = world.source()
    tagged = world.scene(source, "đĩa thức ăn trên bàn", tags=(DISH,))
    plain = world.scene(source, "đĩa thức ăn trên bàn")
    world.index(source)
    return tagged, plain


def hits(
    world: World, query: str, filters: SceneFilters | None = None
) -> dict[uuid.UUID, SceneHit]:
    return {hit.scene_id: hit for hit in world.search.search(query, 20, filters or SceneFilters())}


def test_a_removed_dish_no_longer_matches_the_scene(
    world: World, pair: tuple[uuid.UUID, uuid.UUID]
) -> None:
    tagged, plain = pair
    assert hits(world, "bò lúc lắc")[tagged].lexical > 0
    add_feedback(world.factory, [(tagged, DISH, None, RELABEL)])
    found = hits(world, "bò lúc lắc")
    assert found[tagged].lexical == 0
    assert found[tagged].score == pytest.approx(found[plain].score)


def test_an_added_dish_matches_like_a_trusted_tag(
    world: World, pair: tuple[uuid.UUID, uuid.UUID]
) -> None:
    tagged, plain = pair
    add_feedback(world.factory, [(tagged, DISH, None, RELABEL), (plain, None, DISH, RELABEL)])
    found = hits(world, "bò lúc lắc")
    assert found[plain].lexical > 0 and found[tagged].lexical == 0
    assert world.ids("bò lúc lắc")[0] == plain


def test_the_dish_and_tag_filters_follow_the_corrections(
    world: World, pair: tuple[uuid.UUID, uuid.UUID]
) -> None:
    tagged, plain = pair
    only = SceneFilters(dish="bò lúc lắc")
    assert set(hits(world, "đĩa", only)) == {tagged}
    add_feedback(world.factory, [(tagged, DISH, "Phở bò", RELABEL), (plain, None, DISH, RELABEL)])
    assert set(hits(world, "đĩa", only)) == {plain}
    assert set(hits(world, "đĩa", SceneFilters(dish="phở bò"))) == {tagged}
    assert set(hits(world, "đĩa", SceneFilters(tag=DISH))) == {plain}


def test_a_demoted_scene_ranks_lower_by_the_configured_amount_once(
    world: World, pair: tuple[uuid.UUID, uuid.UUID]
) -> None:
    tagged, plain = pair
    assert world.settings.search_feedback_demote == 0.3
    for _ in range(2):  # two reports still cost 0.3, not 0.6
        add_feedback(world.factory, [(plain, None, None, DEMOTE)], kind=FeedbackKind.BAD_CUT)
    found = hits(world, "đĩa thức ăn")
    assert found[tagged].score - found[plain].score == pytest.approx(0.3)


def test_retiring_the_lessons_removes_every_effect(
    world: World, pair: tuple[uuid.UUID, uuid.UUID]
) -> None:
    before = hits(world, "bò lúc lắc")
    tagged, plain = pair
    lesson = add_feedback(
        world.factory, [(tagged, DISH, None, RELABEL), (plain, None, DISH, RELABEL)]
    )
    cut = add_feedback(world.factory, [(tagged, None, None, DEMOTE)], kind=FeedbackKind.BAD_CUT)
    assert hits(world, "bò lúc lắc")[tagged].lexical == 0
    retire_feedback(world.factory, lesson)
    retire_feedback(world.factory, cut)
    after = hits(world, "bò lúc lắc")
    for scene in pair:
        assert after[scene].lexical == pytest.approx(before[scene].lexical)
        assert after[scene].score == pytest.approx(before[scene].score)
