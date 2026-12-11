"""A script job continues the idea it holds: its own SCRIPTING idea is judged by the status it had
before (planning/scripting.py), while an idea another job holds stays refused."""

import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_planning_flow import World, happy_client, timeline_for

from vian_studio.config import Settings
from vian_studio.domain.enums import ConceptStatus, ContentPillar
from vian_studio.models import Concept
from vian_studio.planning.scripting import SCRIPTING_FROM_KEY, SCRIPTING_JOB_KEY, running_job
from vian_studio.planning.service import PlanningError


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    return World(settings, factory, FakeEmbedder())


def _proposed_id(factory: sessionmaker[Session]) -> uuid.UUID:
    with factory() as session:
        return session.scalars(
            select(Concept.id).where(Concept.status == ConceptStatus.PROPOSED)
        ).first()  # type: ignore[return-value]


def _hold(factory: sessionmaker[Session], concept_id: uuid.UUID, job_id: uuid.UUID) -> None:
    with factory.begin() as session:
        concept = session.get(Concept, concept_id)
        assert concept is not None
        concept.status = ConceptStatus.SCRIPTING
        concept.data = {
            **(concept.data or {}),
            SCRIPTING_FROM_KEY: ConceptStatus.PROPOSED.value,
            SCRIPTING_JOB_KEY: str(job_id),
        }


def test_the_job_holding_an_idea_scripts_it(world: World, factory: sessionmaker[Session]) -> None:
    world.scenes(40)
    client = happy_client()
    service = world.service(client)
    service.create_draft(ContentPillar.FOOD_CRAVING)
    concept_id = _proposed_id(factory)
    job_id = uuid.uuid4()
    _hold(factory, concept_id, job_id)
    client.queue(timeline_for)

    with running_job(job_id):
        timeline = service.script_existing_concept(concept_id)

    assert timeline.data["concept_id"] == str(concept_id)
    with factory() as session:
        concept = session.get(Concept, concept_id)
        assert concept is not None and concept.status is ConceptStatus.VALIDATED
        assert SCRIPTING_JOB_KEY not in (concept.data or {})
        assert SCRIPTING_FROM_KEY not in (concept.data or {})


def test_another_job_is_refused_an_idea_that_is_held(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)
    service = world.service(happy_client())
    service.create_draft(ContentPillar.FOOD_CRAVING)
    concept_id = _proposed_id(factory)
    _hold(factory, concept_id, uuid.uuid4())

    with running_job(uuid.uuid4()), pytest.raises(PlanningError, match="scripting"):
        service.script_existing_concept(concept_id)
    with factory() as session:
        concept = session.get(Concept, concept_id)
        assert concept is not None and concept.status is ConceptStatus.SCRIPTING
