"""Video formats in the planner: "Để AI chọn" offers and rotates, an explicit format is kept."""

import re
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.planning import concept_batch
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_planning_flow import World, concepts_for, timeline_for

from vian_studio.config import Settings
from vian_studio.domain.enums import ConceptStatus, ContentPillar
from vian_studio.models import Concept
from vian_studio.planning.claude_client import ClaudeRequest
from vian_studio.planning.service import NotEnoughScenesError, PlanningError


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    return World(settings, factory, FakeEmbedder())


def concepts_with(fmt: str) -> Any:
    def answer(request: ClaudeRequest) -> dict[str, Any]:
        batch = concept_batch(block(request, "request")["pillar"])
        for item in batch["concepts"]:
            item["format"] = fmt
        return batch

    return answer


def test_ai_choice_offers_the_least_recently_used_formats_and_stores_the_pick(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_for, timeline_for)
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)

    options = block(client.requests[0], "format_options")
    # no history: the pillar's preference order; top3 is not offered (no clip names 3 dishes)
    assert [o["key"] for o in options] == ["story", "slow_closeup", "kitchen"]
    report = timeline.validation_report or {}
    assert report["format"] == "story"  # Claude named none: the first offer
    assert report["format_selection"] == {
        "selected": "story",
        "explicit": False,
        "candidates": ["story", "slow_closeup", "kitchen"],
        "recent_formats": [],
    }
    assert "Kể chuyện món" in client.requests[1].prompt
    with factory() as session:
        stored = {c.data["format"] for c in session.scalars(select(Concept)) if c.data}
    assert stored == {"story"}


def test_the_next_ai_draft_gets_another_format(world: World) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_for, timeline_for, concepts_for, timeline_for)
    service = world.service(client)
    first = service.create_draft(ContentPillar.FOOD_CRAVING)
    second = service.create_draft(ContentPillar.FOOD_CRAVING)
    assert (first.validation_report or {})["format"] == "story"
    assert [o["key"] for o in block(client.requests[2], "format_options")] == [
        "slow_closeup",
        "kitchen",
        "guest_pov",
    ]
    assert (second.validation_report or {})["format"] == "slow_closeup"
    assert (second.validation_report or {})["format_selection"]["recent_formats"] == ["story"]


def test_claude_may_pick_any_offered_format(world: World) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_with("kitchen"), timeline_for)
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    assert (timeline.validation_report or {})["format"] == "kitchen"
    assert block(client.requests[1], "concept")["format"] == "kitchen"
    assert "Hậu trường bếp" in client.requests[1].prompt


def test_body_text_without_a_position_gets_the_format_position(world: World) -> None:
    world.scenes(40)

    def with_body(request: ClaudeRequest) -> dict[str, Any]:
        draft = timeline_for(request)
        draft["timeline"]["tracks"]["text"].append(
            {"text": "Bạn có biết?", "start_ms": 3000, "end_ms": 5000, "style": "body"}
        )
        return draft

    client = FakeClaudeClient(concepts_with("kitchen"), with_body)
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    body = [o for o in timeline.data["tracks"]["text"] if o["style"] == "body"]
    assert [o["position"] for o in body] == ["top"]


def test_an_explicit_format_is_planned_as_asked(world: World) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_for, timeline_for)
    timeline = world.service(client).create_draft(video_format="guest_pov")
    assert block(client.requests[0], "request")["pillar"] == "food_craving"
    assert [o["key"] for o in block(client.requests[0], "format_options")] == ["guest_pov"]
    report = timeline.validation_report or {}
    assert report["format"] == "guest_pov" and report["format_selection"]["explicit"] is True


def test_an_explicit_format_follows_the_chosen_pillar_when_it_fits(world: World) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_for, timeline_for)
    timeline = world.service(client).create_draft(ContentPillar.BRAND_STORY, video_format="kitchen")
    assert timeline.data["pillar"] == "brand_story"
    with pytest.raises(PlanningError, match="không hợp với chủ đề"):
        world.service(FakeClaudeClient()).create_draft(
            ContentPillar.BRAND_STORY, video_format="top3"
        )


def test_an_explicit_format_without_enough_footage_is_refused_before_any_claude_call(
    world: World,
) -> None:
    world.scenes(12)
    client = FakeClaudeClient()
    with pytest.raises(NotEnoughScenesError) as excinfo:
        world.service(client).create_draft(video_format="fast_montage")
    message = str(excinfo.value)
    assert "Kho clip chưa đủ cảnh để làm kiểu này (có 12, cần 16)" in message
    assert "Gợi ý kiểu khác:" in message and "Kể chuyện món" in message
    assert "fast_montage" not in message  # staff read names, never keys
    assert client.requests == []


def test_top3_needs_clips_that_name_three_dishes(world: World) -> None:
    world.scenes(20, transcript="Thịt kho tàu")
    client = FakeClaudeClient()
    expected = "ít nhất 3 món khác nhau; kho clip mới có 1 món"
    with pytest.raises(NotEnoughScenesError, match=expected):
        world.service(client).create_draft(video_format="top3")
    assert client.requests == []


def test_an_old_idea_without_a_format_is_scripted_with_its_pillar_formula(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)
    world.service(FakeClaudeClient(concepts_for, timeline_for)).create_draft(
        ContentPillar.FOOD_CRAVING
    )
    with factory() as session:
        idea = next(
            c for c in session.scalars(select(Concept)) if c.status is ConceptStatus.PROPOSED
        )
        data = dict(idea.data or {})
        data.pop("format", None)  # an idea saved before formats existed
        idea.data = data
        session.commit()
        idea_id: uuid.UUID = idea.id
    client = FakeClaudeClient(timeline_for)
    timeline = world.service(client).script_existing_concept(idea_id)
    assert (timeline.validation_report or {})["format"] == "story"


SNAKE_KEY = re.compile(r"\b[a-z0-9]+_[a-z0-9_]+\b")


def stored_idea_with_format(world: World, factory: sessionmaker[Session], fmt: str) -> uuid.UUID:
    """A proposed food idea saved with `fmt` as its format (as if Claude had picked it)."""
    world.service(FakeClaudeClient(concepts_for, timeline_for)).create_draft(
        ContentPillar.FOOD_CRAVING
    )
    with factory() as session:
        idea = next(
            c for c in session.scalars(select(Concept)) if c.status is ConceptStatus.PROPOSED
        )
        idea.data = {**(idea.data or {}), "format": fmt}
        session.commit()
        return idea.id


def test_a_stored_top3_idea_without_three_named_dishes_is_refused_before_any_claude_call(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)
    idea_id = stored_idea_with_format(world, factory, "top3")
    client = FakeClaudeClient()
    with pytest.raises(NotEnoughScenesError) as excinfo:
        world.service(client).script_existing_concept(idea_id)
    message = str(excinfo.value)
    assert "Top 3 món" in message
    assert "ít nhất 3 món khác nhau" in message and "mới tìm được 0 món" in message
    assert "top3" not in message and SNAKE_KEY.search(message) is None
    assert client.requests == []
    with factory() as session:
        idea = session.get(Concept, idea_id)
        assert idea is not None and idea.status is ConceptStatus.PROPOSED


def test_a_stored_montage_idea_with_a_thin_shortlist_is_refused_with_a_same_pillar_hint(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(12)
    idea_id = stored_idea_with_format(world, factory, "fast_montage")
    client = FakeClaudeClient()
    with pytest.raises(NotEnoughScenesError) as excinfo:
        world.service(client).script_existing_concept(idea_id)
    message = str(excinfo.value)
    assert "Nhanh dồn dập" in message and "cần ít nhất 16" in message
    # A stored idea keeps its format: other formats mean a new idea, and the words say so.
    assert "Hoặc tạo ý tưởng mới theo kiểu:" in message and "Kể chuyện món" in message
    assert "Gợi ý kiểu khác" not in message
    assert "Không gian nhà hàng" not in message  # another pillar's format is no hint here
    assert SNAKE_KEY.search(message) is None
    assert client.requests == []


def test_a_stored_idea_whose_format_fits_is_still_scripted(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)
    idea_id = stored_idea_with_format(world, factory, "kitchen")
    client = FakeClaudeClient(timeline_for)
    timeline = world.service(client).script_existing_concept(idea_id)
    assert (timeline.validation_report or {})["format"] == "kitchen"
    assert [r.purpose for r in client.requests] == ["timeline_build"]


def test_a_pillar_taken_from_the_chosen_format_is_not_recorded_as_chosen(world: World) -> None:
    world.scenes(40)
    timeline = world.service(FakeClaudeClient(concepts_for, timeline_for)).create_draft(
        video_format="guest_pov"
    )
    selection = (timeline.validation_report or {})["pillar_selection"]
    assert selection["selected"] == "food_craving"
    assert selection["explicit"] is False and selection["from_format"] is True
    chosen = world.service(FakeClaudeClient(concepts_for, timeline_for)).create_draft(
        ContentPillar.FOOD_CRAVING, video_format="guest_pov"
    )
    selection = (chosen.validation_report or {})["pillar_selection"]
    assert selection["explicit"] is True and selection["from_format"] is False


def test_a_shortage_with_a_chosen_pillar_only_suggests_that_pillars_formats(world: World) -> None:
    world.scenes(12)
    with pytest.raises(NotEnoughScenesError) as excinfo:
        world.service(FakeClaudeClient()).create_draft(
            ContentPillar.FOOD_CRAVING, video_format="fast_montage"
        )
    message = str(excinfo.value)
    assert "Kể chuyện món" in message and "Không gian nhà hàng" not in message
    with pytest.raises(NotEnoughScenesError) as excinfo:
        world.service(FakeClaudeClient()).create_draft(video_format="fast_montage")
    assert "Không gian nhà hàng" in str(excinfo.value)  # no pillar chosen: any format helps
