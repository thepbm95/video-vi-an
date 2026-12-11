"""Drafts do not repeat each other: recent drafts in the prompt, overlap repair, rotation."""

import random
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.planning import concept
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_planning_flow import (
    NOW,
    World,
    concepts_for,
    timeline_for,
)

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.domain.enums import (
    AiRunStatus,
    ConceptStatus,
    ContentPillar,
    TimelineValidationStatus,
)
from vian_studio.intelligence.scene_search import SceneSearchService
from vian_studio.models import AiRun, Concept
from vian_studio.planning.claude_client import ClaudeRequest
from vian_studio.planning.schemas import ConceptDraft
from vian_studio.planning.service import (
    FALLBACK_QUERIES,
    ClaudePlanner,
    NotEnoughScenesError,
    PlanningService,
    overlap_problems,
)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    return World(settings, factory, FakeEmbedder())


def scene_ids(timeline: Any) -> list[str]:
    return [clip["scene_id"] for clip in timeline.data["tracks"]["video"]]


def reusing(first: list[str]) -> Any:
    """A careless answer: the scenes of the first draft again."""

    def answer(request: ClaudeRequest) -> dict[str, Any]:
        return timeline_for(
            request,
            scene_ids=first
            + [s["scene_id"] for s in block(request, "shortlist") if s["scene_id"] not in first],
        )

    return answer


def test_the_timeline_prompt_lists_the_latest_drafts(world: World) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_for, timeline_for, concepts_for, timeline_for)
    service = world.service(client)
    first = service.create_draft(ContentPillar.FOOD_CRAVING)
    service.create_draft(ContentPillar.FOOD_CRAVING)
    assert block(client.requests[1], "recent_timelines") == []
    [latest] = block(client.requests[3], "recent_timelines")
    assert latest["format"] == "story"
    assert latest["hook"] == first.data["hook"]
    assert latest["scene_ids"] == scene_ids(first)
    assert latest["beats"] == ["hook", "preparation", "food", "experience", "interaction"]


def test_a_draft_that_repeats_a_recent_one_gets_the_one_repair(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    first = scene_ids(service.create_draft(ContentPillar.FOOD_CRAVING))
    client.queue(concepts_for, reusing(first), timeline_for)
    second = service.create_draft(ContentPillar.FOOD_CRAVING)

    repair = client.requests[-1]
    assert "already used by recent draft #1" in " ".join(block(repair, "errors"))
    shared = set(scene_ids(second)) & set(first)
    assert len(shared) * 2 <= len(scene_ids(second))
    assert client.remaining == 0 and len(client.requests) == 5  # concept, timeline, repair
    report = second.validation_report or {}
    assert report["kept_attempt"] == 2 and report["repetition_warnings"] == []


def test_a_repeat_left_after_the_repair_is_a_warning_not_a_block(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    first = scene_ids(service.create_draft(ContentPillar.FOOD_CRAVING))
    client.queue(concepts_for, reusing(first), reusing(first))
    second = service.create_draft(ContentPillar.FOOD_CRAVING)

    assert second.validation_status is TimelineValidationStatus.VALID
    report = second.validation_report or {}
    assert report["kept_attempt"] == 2  # the repaired answer is valid, only still repetitive
    assert report["repetition_warnings"]
    assert any("already used by recent draft" in w for w in report["warnings"])
    assert client.remaining == 0 and len(client.requests) == 5  # one repair, never a third call
    with factory() as session:
        statuses = list(session.scalars(select(AiRun.result_status)))
    assert statuses.count(AiRunStatus.INVALID_OUTPUT) == 1


def test_ten_ai_drafts_vary_format_and_scenes(world: World) -> None:
    """Spec phần 2, criterion 1, with a fake Claude: no two drafts in a row share a format and
    no draft shares more than half of its scenes with one of the 5 before it."""
    world.scenes(60)
    client = FakeClaudeClient(*([concepts_for, timeline_for] * 10))
    service = world.service(client)
    drafts = [service.create_draft() for _ in range(10)]

    formats = [(d.validation_report or {})["format"] for d in drafts]
    assert all(a != b for a, b in zip(formats, formats[1:], strict=False)), formats
    for index, draft in enumerate(drafts):
        mine = set(scene_ids(draft))
        for earlier in drafts[max(0, index - 5) : index]:
            assert len(mine & set(scene_ids(earlier))) * 2 <= len(mine), (index, formats)
    assert client.remaining == 0 and len(client.requests) == 20  # no repair was needed


def test_the_overlap_limits_in_the_prompt_follow_the_settings(
    tmp_path: Path,
) -> None:
    settings = make_settings(
        tmp_path,
        planning_seed=7,
        claude_max_images=12,
        planning_overlap_window=3,
        planning_overlap_max=0.25,
    )
    world = World(settings, make_factory(settings), FakeEmbedder())
    world.scenes(40)
    client = FakeClaudeClient(concepts_for, timeline_for)
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    prompt = client.requests[1].prompt
    assert "25% số cảnh" in prompt and "3 kịch bản gần nhất" in prompt


def test_a_small_shortlist_skips_the_repeat_repair_and_only_warns(world: World) -> None:
    # 10 scenes: a format needs at least 8 fresh ones, but the last draft used more than 2
    world.scenes(10)
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    first = scene_ids(service.create_draft(ContentPillar.FOOD_CRAVING))
    assert len(first) > 2
    client.queue(concepts_for, reusing(first))
    second = service.create_draft(ContentPillar.FOOD_CRAVING)

    assert client.remaining == 0 and len(client.requests) == 4  # concept, timeline: no repair
    assert [r.purpose for r in client.requests].count("timeline_build") == 2
    assert second.validation_status is TimelineValidationStatus.VALID
    report = second.validation_report or {}
    assert report["kept_attempt"] == 1
    assert report["repetition_warnings"]
    assert any("already used by recent draft" in w for w in report["warnings"])


def test_a_scene_repeated_inside_a_draft_counts_once_in_the_overlap() -> None:
    def clip(scene: str) -> Any:
        return SimpleNamespace(scene_id=scene)

    clips = [clip("a"), clip("a"), clip("a"), clip("b"), clip("c")]
    draft = SimpleNamespace(
        tracks=SimpleNamespace(video=clips), scene_ids=[c.scene_id for c in clips]
    )
    recent = [{"format": "story", "scene_ids": ["a", "b"]}]
    [problem] = overlap_problems(draft, recent, window=5, max_share=0.5)  # type: ignore[arg-type]
    assert "2 of 3 scenes" in problem


class RecordingSearch:
    def __init__(self, inner: SceneSearchService) -> None:
        self.inner = inner
        self.queries: list[str] = []

    def search(self, query: str, limit: int = 20, filters: Any = None) -> Any:
        self.queries.append(query)
        return self.inner.search(query, limit, filters)


def recording_service(
    world: World, client: FakeClaudeClient
) -> tuple[PlanningService, RecordingSearch]:
    search = RecordingSearch(
        SceneSearchService(world.settings, world.factory, world.embedder, now=lambda: NOW)
    )
    service = PlanningService(
        world.settings,
        world.factory,
        ClaudePlanner(client, world.settings),
        search,  # type: ignore[arg-type]
        EvidenceResolver(world.settings, world.factory),
        rng=random.Random(7),
        now=lambda: NOW,
    )
    return service, search


def test_fallback_searches_run_only_when_the_concept_finds_too_few_scenes(world: World) -> None:
    world.scenes(40)
    service, search = recording_service(world, FakeClaudeClient(concepts_for, timeline_for))
    service.create_draft(ContentPillar.FOOD_CRAVING)
    assert search.queries  # the concept queries ran
    assert not set(search.queries) & set(FALLBACK_QUERIES["food_craving"])


def test_fallback_searches_fill_a_short_shortlist(world: World) -> None:
    world.scenes(10)
    service, search = recording_service(world, FakeClaudeClient(concepts_for, timeline_for))
    service.create_draft(ContentPillar.FOOD_CRAVING)
    assert "món ăn cận cảnh" in search.queries  # a food fallback query


def test_each_clip_leads_with_at_most_n_scenes_and_keyframes_mix_clips(tmp_path: Path) -> None:
    capped = make_settings(
        tmp_path / "capped", planning_seed=7, claude_max_images=8, planning_source_cap=3
    )
    world = World(capped, make_factory(capped), FakeEmbedder())
    world.scenes(40)  # 4 clips x 10 scenes
    client = FakeClaudeClient(concepts_for, timeline_for)
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    shortlist = block(client.requests[1], "shortlist")
    assert len(shortlist) == 40  # nothing dropped
    head = [s["source_video_id"] for s in shortlist[:12]]
    assert all(head.count(source) == 3 for source in set(head)) and len(set(head)) == 4
    by_scene = {s["scene_id"]: s["source_video_id"] for s in shortlist}
    # the scene of each image sent to Claude, in order (the listing says "ảnh N = cảnh S")
    first_images = [by_scene[scene_id] for scene_id in client.requests[1].image_scenes[:4]]
    assert len(set(first_images)) == 4


def food_draft(**overrides: Any) -> ConceptDraft:
    return ConceptDraft.model_validate(concept("food_craving", **overrides))


def fallback_ran(search: RecordingSearch) -> bool:
    ran = set(search.queries) & set(FALLBACK_QUERIES["food_craving"])
    search.queries.clear()
    return bool(ran)


def test_a_minimum_above_30_scenes_still_runs_the_fallback_searches(world: World) -> None:
    world.scenes(35)  # the concept queries find all 35 (more than the floor of 30)
    service, search = recording_service(world, FakeClaudeClient())
    draft = food_draft()
    args = (draft, ContentPillar.FOOD_CRAVING, frozenset(), set())
    service._shortlist(*args, seed_key="k", minimum=8)
    assert not fallback_ran(search)
    service._shortlist(*args, seed_key="k", minimum=40)
    assert fallback_ran(search)


def test_too_few_named_dishes_runs_the_fallback_searches(world: World) -> None:
    world.scenes(40, transcript="Cá kho tộ và Thịt kho tàu hôm nay")  # names both menu dishes
    service, search = recording_service(world, FakeClaudeClient())
    menu = service._menu()
    assert len(menu) == 2
    args = (food_draft(format="top3"), ContentPillar.FOOD_CRAVING, frozenset(), set())
    service._shortlist(*args, seed_key="k", minimum=8, min_dishes=2, menu=menu)
    assert not fallback_ran(search)  # enough scenes and both dishes named
    service._shortlist(*args, seed_key="k", minimum=8, min_dishes=3, menu=menu)
    assert fallback_ran(search)  # 40 scenes, but fewer dishes than the format needs


def test_a_top3_idea_asks_for_its_dishes_when_shortlisted(world: World) -> None:
    world.scenes(40)  # no clip text names a dish
    service, search = recording_service(world, FakeClaudeClient(concepts_for, timeline_for))
    seen: list[dict[str, Any]] = []
    real = service._shortlist

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs)
        return real(*args, **kwargs)

    service._shortlist = spy  # type: ignore[method-assign]
    service.create_draft(ContentPillar.FOOD_CRAVING)  # a new draft passes its format's need
    assert seen[-1]["min_dishes"] == 0 and len(seen[-1]["menu"]) == 2
    with world.factory() as session:
        idea = Concept(
            pillar=ContentPillar.FOOD_CRAVING,
            prompt_version="concept-v1",
            summary="s",
            data=concept("food_craving", format="top3"),
            status=ConceptStatus.PROPOSED,
        )
        session.add(idea)
        session.commit()
        idea_id = idea.id
    search.queries.clear()
    with pytest.raises(NotEnoughScenesError, match="3 món"):
        service.script_existing_concept(idea_id)
    assert seen[-1]["min_dishes"] == 3
    assert fallback_ran(search)


def test_the_same_seed_and_idea_give_the_same_shortlist_order(world: World) -> None:
    world.scenes(60)
    draft = food_draft()
    args = (draft, ContentPillar.FOOD_CRAVING, frozenset(), set())

    def order(seed_key: str) -> list[str]:
        service = world.service(FakeClaudeClient())
        return [s.scene_id for s in service._shortlist(*args, seed_key=seed_key, minimum=8)]

    first = order("idea-1")
    assert first and order("idea-1") == first
    assert order("idea-2") != first  # the seed key really drives the near-tie shuffle
