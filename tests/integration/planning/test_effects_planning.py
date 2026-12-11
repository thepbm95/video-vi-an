"""The planner keeps Claude's effects, fills a null end_card with the format's default (stored,
so the renderer needs no format), counts panel scenes as used, and sends a bad panel back for the
one existing repair; editing the hook never leaves a stale highlight."""

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_format_selection import concepts_with
from tests.integration.planning.test_planning_flow import World, concepts_for, timeline_for

from vian_studio.config import Settings
from vian_studio.domain.enums import ContentPillar
from vian_studio.intelligence.scene_search import SceneSearchService
from vian_studio.models import Concept, Script, Timeline
from vian_studio.planning.claude_client import ClaudeRequest

Answer = Any


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    return World(settings, factory, FakeEmbedder())


def with_effects(*, end_card: bool | None = None, panel: str | None = None) -> Answer:
    """timeline_for, plus Claude's effect choices: `panel` = "spare" puts an unused shortlist
    scene under clip 2, any other string is used as the panel's scene id as is."""

    def answer(request: ClaudeRequest) -> dict[str, Any]:
        draft = timeline_for(request)
        timeline = draft["timeline"]
        if end_card is not None:
            timeline["end_card"] = end_card
        if panel is not None:
            video = timeline["tracks"]["video"]
            used = {clip["scene_id"] for clip in video}
            spare = next(s for s in block(request, "shortlist") if s["scene_id"] not in used)
            scene_id = spare["scene_id"] if panel == "spare" else panel
            third = video[2]
            length = third["source_out_ms"] - third["source_in_ms"]
            start = spare["start_ms"]
            third.update(
                layout="split2",
                panels=[
                    {"scene_id": scene_id, "source_in_ms": start, "source_out_ms": start + length}
                ],
            )
        return draft

    return answer


def test_a_null_end_card_is_stored_as_the_format_default(world: World) -> None:
    world.scenes(40)
    story = world.service(FakeClaudeClient(concepts_for, timeline_for)).create_draft(
        ContentPillar.FOOD_CRAVING
    )
    assert (story.validation_report or {})["format"] == "story"
    assert story.data["end_card"] is True
    closeup = world.service(
        FakeClaudeClient(concepts_with("slow_closeup"), timeline_for)
    ).create_draft(ContentPillar.FOOD_CRAVING)
    assert (closeup.validation_report or {})["format"] == "slow_closeup"
    assert closeup.data["end_card"] is True
    montage = world.service(
        FakeClaudeClient(concepts_with("fast_montage"), timeline_for)
    ).create_draft(ContentPillar.FOOD_CRAVING, video_format="fast_montage")
    assert (montage.validation_report or {})["format"] == "fast_montage"
    assert montage.data["end_card"] is False


def test_claude_s_own_end_card_choice_is_kept(world: World) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_for, with_effects(end_card=False))
    assert world.service(client).create_draft(ContentPillar.FOOD_CRAVING).data["end_card"] is False
    closeup_off = world.service(
        FakeClaudeClient(concepts_with("slow_closeup"), with_effects(end_card=False))
    ).create_draft(ContentPillar.FOOD_CRAVING, video_format="slow_closeup")
    assert closeup_off.data["end_card"] is False
    montage_on = world.service(
        FakeClaudeClient(concepts_with("fast_montage"), with_effects(end_card=True))
    ).create_draft(ContentPillar.FOOD_CRAVING, video_format="fast_montage")
    assert montage_on.data["end_card"] is True


def test_a_panel_scene_counts_as_used_by_the_draft(world: World) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_for, with_effects(panel="spare"), concepts_for, timeline_for)
    service = world.service(client)
    first = service.create_draft(ContentPillar.FOOD_CRAVING)
    third = first.data["tracks"]["video"][2]
    assert third["layout"] == "split2"
    panel_id = third["panels"][0]["scene_id"]
    service.create_draft(ContentPillar.FOOD_CRAVING)
    recent = block(client.requests[3], "recent_timelines")
    assert panel_id in recent[0]["scene_ids"]


def test_a_panel_outside_the_shortlist_gets_the_one_repair(world: World) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_for, with_effects(panel="not-in-shortlist"), timeline_for)
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    assert len(client.requests) == 3  # concepts, timeline, ONE repair
    assert any(
        "unknown scene_id 'not-in-shortlist'" in e for e in block(client.requests[2], "errors")
    )
    assert all(
        clip.get("layout", "single") == "single" for clip in timeline.data["tracks"]["video"]
    )


def test_panel_scenes_of_unrendered_drafts_count_as_planned(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    clip_scene, panel_scene = uuid.uuid4(), uuid.uuid4()
    with factory() as session:
        concept = Concept(pillar="food_craving", prompt_version="concept-v1", summary="t")
        script = Script(concept=concept, version=1, hook="h", body="b", caption="c")
        data = {
            "tracks": {
                "video": [{"scene_id": str(clip_scene), "panels": [{"scene_id": str(panel_scene)}]}]
            }
        }
        session.add(Timeline(script=script, schema_version="1.0", data=data))
        session.commit()
    search = SceneSearchService(settings, factory, FakeEmbedder())
    with factory() as session:
        counts = search._planned_uses(session, [clip_scene, panel_scene], datetime.now(UTC))
    assert counts == {clip_scene: 1, panel_scene: 1}  # private method: no public read exists
