"""Why the AI doubts an idea: the reason arrives with the concept and is kept in the report."""

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_planning_flow import World, concepts_for, timeline_for

from vian_studio.config import Settings
from vian_studio.domain.enums import ContentPillar
from vian_studio.planning.claude_client import ClaudeRequest


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    return World(settings, factory, FakeEmbedder())


def flagged(**fields: Any) -> Any:
    def answer(request: ClaudeRequest) -> dict[str, Any]:
        batch = concepts_for(request)
        batch["concepts"][0]["human_review"] = True
        batch["concepts"][0].update(fields)
        return batch

    return answer


def report_after(world: World, concepts: Any) -> dict[str, Any]:
    world.scenes(20)
    timeline = world.service(FakeClaudeClient(concepts, timeline_for)).create_draft(
        ContentPillar.FOOD_CRAVING
    )
    return dict(timeline.validation_report or {})


def test_the_reason_the_ai_gave_is_kept_in_the_report(world: World) -> None:
    report = report_after(
        world, flagged(human_review_reason="Món này chưa có trong menu đã duyệt của nhà hàng.")
    )
    assert report["concept_human_review"] is True
    assert report["concept_review_reason"] == "Món này chưa có trong menu đã duyệt của nhà hàng."


def test_no_reason_is_not_an_error(world: World) -> None:
    report = report_after(world, flagged())
    assert report["concept_human_review"] is True
    assert report["concept_review_reason"] is None


def test_a_blank_reason_is_kept_as_no_reason(world: World) -> None:
    report = report_after(world, flagged(human_review_reason="   "))
    assert report["concept_review_reason"] is None


def test_the_reason_is_plain_one_line_text(world: World) -> None:
    report = report_after(world, flagged(human_review_reason="Dòng một\n\n  dòng\thai\x00 xong"))
    assert report["concept_review_reason"] == "Dòng một dòng hai xong"


def test_a_reason_without_the_flag_is_not_stored(world: World) -> None:
    def answer(request: ClaudeRequest) -> dict[str, Any]:
        batch = concepts_for(request)
        batch["concepts"][0]["human_review_reason"] = "Không ai hỏi lý do này."
        return batch

    report = report_after(world, answer)
    assert report["concept_human_review"] is False
    assert report["concept_review_reason"] is None
