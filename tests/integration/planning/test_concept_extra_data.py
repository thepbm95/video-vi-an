"""An idea that carries the storyboard keys (`Concept.data`) is scripted like any other: the keys
are split off before `ConceptDraft` reads the rest."""

import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_planning_flow import World, concepts_for, timeline_for

from vian_studio.config import Settings
from vian_studio.domain.enums import ConceptStatus, ContentPillar
from vian_studio.models import Concept
from vian_studio.planning.schemas import CONCEPT_EXTRA_KEYS


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    return World(settings, factory, FakeEmbedder())


EXTRAS = {
    "visual_plan": {"font_pack": "vi_an"},
    "storyboard": {"summary": "Tóm tắt", "shots": []},
    "storyboard_review": {"0": {"verdict": "keep"}},
    "storyboard_approved": True,
    "coverage": {"covered": [0], "missing": []},
    "origin": "user_idea",
    "idea": {"text": "Quay nồi kho", "shots": []},
    "flow_jobs": [],
}


def test_an_idea_with_the_storyboard_keys_is_scripted_and_keeps_them(
    world: World, factory: sessionmaker[Session]
) -> None:
    assert set(EXTRAS) == set(CONCEPT_EXTRA_KEYS)
    world.scenes(40)
    world.service(FakeClaudeClient(concepts_for, timeline_for)).create_draft(
        ContentPillar.FOOD_CRAVING
    )
    with factory() as session:
        idea = next(
            c for c in session.scalars(select(Concept)) if c.status is ConceptStatus.PROPOSED
        )
        idea.data = {**(idea.data or {}), **EXTRAS}
        session.commit()
        idea_id: uuid.UUID = idea.id
    timeline = world.service(FakeClaudeClient(timeline_for)).script_existing_concept(idea_id)
    assert timeline is not None
    with factory() as session:
        kept = session.get(Concept, idea_id)
        assert kept is not None and kept.data is not None
        assert {key: kept.data[key] for key in EXTRAS} == EXTRAS
