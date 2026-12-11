"""auto_script=false: the planner stops after the shortlist and asks for a storyboard instead of a
timeline (phase B, S3). auto_script=true (or absent) is today's flow, call for call."""

import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_planning_flow import World, concepts_for, timeline_for

from vian_studio.domain.enums import ConceptStatus, ContentPillar, JobKind, JobStatus
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.service import JobService
from vian_studio.models import AiRun, Concept, Job, Scene, Timeline
from vian_studio.planning.claude_client import ClaudeRequest
from vian_studio.planning.schemas import StoryboardDraft, split_concept_data
from vian_studio.planning.service import (
    NotEnoughScenesError,
    fix_storyboard_keyframes,
    make_concept_generate_handler,
)


@pytest.fixture
def world(tmp_path: Path) -> World:
    settings = make_settings(tmp_path, planning_seed=7, claude_max_images=12)
    return World(settings, make_factory(settings), FakeEmbedder())


ROLES = ("hook", "preparation", "food", "experience", "interaction")


def storyboard_for(request: ClaudeRequest, **shot_overrides: Any) -> dict[str, Any]:
    """A fake Claude that follows the storyboard prompt: five library shots from the shortlist,
    each pointing at the keyframe image of its own scene."""
    assert request.purpose == "storyboard"
    scenes = [item["scene_id"] for item in block(request, "shortlist")][: len(ROLES)]
    shots = []
    for index, (role, scene_id) in enumerate(zip(ROLES, scenes, strict=True)):
        shot: dict[str, Any] = {
            "role": role,
            "scene_id": scene_id,
            "content": f"Cảnh số {index + 1} của mâm cơm",
            "duration_ms": 3000,  # five of them make 15 s, the shortest video
            "source": "library",
        }
        if scene_id in request.image_scenes:
            shot["keyframe_n"] = request.image_scenes.index(scene_id) + 1
        shots.append({**shot, **shot_overrides})
    return {"summary": "Mâm cơm gia đình từ lúc bày đến lúc ăn", "shots": shots}


def run_job(world: World, client: FakeClaudeClient, payload: dict[str, Any], key: str = "x") -> Job:
    runner = JobRunner(world.settings, world.factory)
    runner.register(
        JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _ctx: world.service(client))
    )
    job = JobService(world.factory).enqueue(JobKind.CONCEPT_GENERATE, payload, dedupe_key=key)
    assert runner.run_once()
    with world.factory() as session:
        done = session.get(Job, job.id)
        assert done is not None
        assert done.status is JobStatus.SUCCEEDED, done.last_error
        return done


def concepts(world: World) -> list[Concept]:
    """The ideas in the order the concept call listed them (their titles are numbered)."""
    with world.factory() as session:
        rows = list(session.scalars(select(Concept)))
        session.expunge_all()
    return sorted(rows, key=lambda row: (row.data or {})["title"])


# ---- auto_script true (or absent): today's flow ------------------------------------------------


def test_default_job_is_one_concept_call_then_one_timeline_call(world: World) -> None:
    world.scenes(20)
    client = FakeClaudeClient(concepts_for, timeline_for)
    done = run_job(world, client, {"pillar": "brand_story"})
    assert [r.purpose for r in client.requests] == ["concept_generate", "timeline_build"]
    assert done.result is not None
    assert set(done.result) >= {
        "timeline_id",
        "timeline_ids",
        "drafts_planned",
        "validation_status",
    }
    assert "concept_ids" not in done.result and "storyboard_concept_id" not in done.result
    with world.factory() as session:
        assert session.get(Timeline, uuid.UUID(done.result["timeline_id"])) is not None
    assert all("storyboard" not in (c.data or {}) for c in concepts(world))


def test_explicit_auto_script_true_is_the_same_call_for_call(world: World) -> None:
    world.scenes(20)
    plain = FakeClaudeClient(concepts_for, timeline_for)
    done = run_job(world, plain, {"pillar": "brand_story"})
    explicit = FakeClaudeClient(concepts_for, timeline_for)
    again = run_job(world, explicit, {"pillar": "brand_story", "auto_script": True}, key="y")
    assert [r.purpose for r in explicit.requests] == [r.purpose for r in plain.requests]
    assert sorted(again.result or {}) == sorted(done.result or {})


def no_first_idea(service: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The first idea finds no scenes; the others use the real shortlist."""
    real = service._shortlist

    def shortlist(draft: Any, *args: Any, **kwargs: Any) -> list[Any]:
        return [] if draft.title == "Ý tưởng 1" else real(draft, *args, **kwargs)

    monkeypatch.setattr(service, "_shortlist", shortlist)


def test_create_draft_still_archives_the_concepts_that_do_not_fit(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.scenes(20)
    service = world.service(FakeClaudeClient(concepts_for, timeline_for))
    no_first_idea(service, monkeypatch)
    service.create_draft(ContentPillar.FOOD_CRAVING)
    rows = concepts(world)
    assert [c.status for c in rows] == [
        ConceptStatus.ARCHIVED,
        ConceptStatus.VALIDATED,
        ConceptStatus.PROPOSED,
    ]


# ---- auto_script false: stop after the shortlist ----------------------------------------------


def test_false_makes_two_calls_no_timeline_and_the_idea_is_shortlisted(world: World) -> None:
    world.scenes(20)
    client = FakeClaudeClient(concepts_for, storyboard_for)
    done = run_job(world, client, {"pillar": "brand_story", "auto_script": False})

    assert [r.purpose for r in client.requests] == ["concept_generate", "storyboard"]
    with world.factory() as session:
        assert session.scalars(select(Timeline)).first() is None
        runs = {run.purpose for run in session.scalars(select(AiRun))}
    assert runs == {"concept_generate", "storyboard"}

    rows = concepts(world)
    assert [c.status for c in rows] == [
        ConceptStatus.SHORTLISTED,
        ConceptStatus.PROPOSED,
        ConceptStatus.PROPOSED,
    ]
    assert done.result is not None
    assert done.result["concept_ids"] == [str(c.id) for c in rows]
    assert done.result["storyboard_concept_id"] == str(rows[0].id)
    assert "timeline_id" not in done.result

    payload, extras = split_concept_data(rows[0].data)
    assert set(extras) == {"storyboard"}
    assert payload["title"] == "Ý tưởng 1"
    board = StoryboardDraft.model_validate(extras["storyboard"])
    assert [shot.role for shot in board.shots] == list(ROLES)
    assert all(shot.suggestions == [] for shot in board.shots)
    assert "storyboard" not in (rows[1].data or {})


def test_false_keeps_an_idea_that_does_not_fit_and_boards_the_first_that_does(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.scenes(20)
    client = FakeClaudeClient(concepts_for, storyboard_for)
    service = world.service(client)
    no_first_idea(service, monkeypatch)
    outcome = service.create_storyboard(ContentPillar.FOOD_CRAVING)

    rows = concepts(world)
    # The misfit is NOT archived: staff can still read it and ask for a storyboard later.
    assert [c.status for c in rows] == [
        ConceptStatus.PROPOSED,
        ConceptStatus.SHORTLISTED,
        ConceptStatus.PROPOSED,
    ]
    assert outcome.storyboard_concept_id == rows[1].id
    assert outcome.concept_ids == [c.id for c in rows]
    assert block(client.requests[1], "concept")["concept_id"] == str(rows[1].id)


def test_false_with_no_fitting_idea_archives_nothing_and_asks_for_no_storyboard(
    world: World,
) -> None:
    world.scenes(5)
    client = FakeClaudeClient(concepts_for)
    with pytest.raises(NotEnoughScenesError, match="tìm được đủ cảnh phù hợp"):
        world.service(client).create_storyboard(ContentPillar.FOOD_CRAVING)
    assert [r.purpose for r in client.requests] == ["concept_generate"]
    assert {c.status for c in concepts(world)} == {ConceptStatus.PROPOSED}


def test_ai_used_flag_is_reset_and_a_wrong_keyframe_is_replaced(world: World) -> None:
    world.scenes(20)

    def answer(request: ClaudeRequest) -> dict[str, Any]:
        data = storyboard_for(request)
        first, second = data["shots"][0], data["shots"][1]
        first["suggestions"] = [
            {
                "kind": "flow",
                "value": "Hơi nóng bay lên",
                "reason": "Gợi cảm giác nóng",
                "used": True,
            }
        ]
        # image of the SECOND scene named for the first shot
        first["keyframe_n"] = request.image_scenes.index(second["scene_id"]) + 1
        return data

    client = FakeClaudeClient(concepts_for, answer)
    outcome = world.service(client).create_storyboard(ContentPillar.BRAND_STORY)
    board = outcome.storyboard
    assert [item.used for item in board.shots[0].suggestions] == [False]
    # One keyframe per test scene: the middle one is number 1; the right image is kept too.
    assert board.shots[0].keyframe_n == 1
    assert "keyframe_fixed:shot_0" in board.trimmed
    assert "keyframe_fixed:shot_1" not in board.trimmed


def test_an_existing_idea_can_be_boarded_later_by_a_job_with_concept_id(world: World) -> None:
    world.scenes(20)
    first = FakeClaudeClient(concepts_for, storyboard_for)
    run_job(world, first, {"pillar": "brand_story", "auto_script": False})
    second_idea = concepts(world)[1]

    client = FakeClaudeClient(storyboard_for)
    done = run_job(
        world,
        client,
        {"auto_script": False, "concept_id": str(second_idea.id)},
    )
    assert [r.purpose for r in client.requests] == ["storyboard"]
    assert done.result is not None
    assert done.result["storyboard_concept_id"] == str(second_idea.id)
    assert done.result["concept_ids"] == [str(second_idea.id)]
    assert concepts(world)[1].status is ConceptStatus.SHORTLISTED


def test_a_dish_named_for_a_scene_that_cannot_name_it_is_repaired_once_then_flagged(
    world: World,
) -> None:
    world.scenes(20)
    calls: list[str] = []

    def dish_shot(request: ClaudeRequest) -> dict[str, Any]:
        calls.append(request.purpose)
        data = storyboard_for(request)
        data["shots"][0]["content"] = "Cá kho tộ đang sôi trong niêu"
        return data

    client = FakeClaudeClient(concepts_for, dish_shot, dish_shot)
    board = world.service(client).create_storyboard(ContentPillar.BRAND_STORY).storyboard
    assert calls == ["storyboard", "storyboard"]  # one repair
    assert any(note.startswith("dish_unverified:shot_0") for note in board.trimmed)


# ---- pure keyframe check ----------------------------------------------------------------------


def test_fix_storyboard_keyframes_maps_the_image_number_to_the_scene_middle_keyframe() -> None:
    board = StoryboardDraft.model_validate(
        {
            "summary": "Tóm tắt",
            "shots": [
                {
                    "role": "hook",
                    "scene_id": "a",
                    "keyframe_n": 1,
                    "content": "x",
                    "duration_ms": 4000,
                },
                {
                    "role": "food",
                    "scene_id": "b",
                    "keyframe_n": 1,
                    "content": "y",
                    "duration_ms": 4000,
                },
                {"role": "food", "scene_id": "c", "content": "z", "duration_ms": 4000},
                {"role": "cta", "content": "quay thêm", "duration_ms": 4000, "source": "pending"},
            ],
        }
    )
    fixed = fix_storyboard_keyframes(
        board, image_scenes=("a", "c"), keyframe_counts={"a": 3, "b": 5, "c": 1}
    )
    # a: image 1 is a's: middle of 3 keyframes = number 2; b: image 1 is not b's: middle of 5 = 3
    assert [shot.keyframe_n for shot in fixed.shots] == [2, 3, 1, None]
    assert fixed.trimmed == ["keyframe_fixed:shot_1"]


# ---- heavy burned-in text filter & fallback notice ----------------------------------------------


def _mark_heavy_ocr(world: World, scene_ids: list[uuid.UUID], *, origin: str | None = None) -> None:
    from vian_studio.domain.enums import SourceOrigin
    from vian_studio.models import Scene, SourceVideo

    with world.factory() as session:
        for row in session.scalars(select(Scene).where(Scene.id.in_(scene_ids))):
            row.ocr = [{"text": "Chữ in sẵn trên hình", "keyframe": row.keyframes[0]}]
            if origin is not None:
                src = session.get(SourceVideo, row.source_video_id)
                assert src is not None
                src.origin = SourceOrigin(origin)
        session.commit()


def test_shortlist_drops_heavy_text_scenes_when_enough_clean_scenes_exist(world: World) -> None:
    world.scenes(12)
    with world.factory() as session:
        all_ids = list(session.scalars(select(Scene.id).order_by(Scene.start_ms)))
    heavy_ids = all_ids[:4]
    clean_ids = all_ids[4:]
    _mark_heavy_ocr(world, heavy_ids)

    client = FakeClaudeClient(concepts_for, storyboard_for)
    service = world.service(client)
    from vian_studio.planning.schemas import ConceptDraft

    draft = ConceptDraft(
        title="Ý",
        pillar="brand_story",
        hook="Món ngon",
        summary="Tóm tắt",
        angle="góc",
        dish_focus=None,
        novelty_note="góc mới",
        human_review=False,
        human_review_reason=None,
        scene_queries=["món ăn"],
    )
    shortlist = service._shortlist(draft, ContentPillar.BRAND_STORY, frozenset(), set(), minimum=5)
    shortlisted = {uuid.UUID(s.scene_id) for s in shortlist}
    assert shortlisted == set(clean_ids)
    assert not (shortlisted & set(heavy_ids))
    assert all(not s.has_heavy_text for s in shortlist)


def test_shortlist_keeps_heavy_text_when_no_clean_and_attaches_notice_to_board_and_timeline(
    world: World,
) -> None:
    from vian_studio.sources.frame_text import HEAVY_TEXT_NOTICE

    world.scenes(10)
    with world.factory() as session:
        all_ids = list(session.scalars(select(Scene.id).order_by(Scene.start_ms)))
    _mark_heavy_ocr(world, all_ids)

    # Storyboard flow
    sb_client = FakeClaudeClient(concepts_for, storyboard_for)
    outcome = world.service(sb_client).create_storyboard(ContentPillar.BRAND_STORY)
    assert any(note.startswith("heavy_text:shot_") for note in outcome.storyboard.trimmed)

    # Timeline flow
    tl_client = FakeClaudeClient(concepts_for, timeline_for)
    tl = world.service(tl_client).create_draft(ContentPillar.BRAND_STORY)
    assert HEAVY_TEXT_NOTICE in (tl.validation_report or {}).get("warnings", [])
    assert HEAVY_TEXT_NOTICE in (tl.data or {}).get("editor_notes", [])


def test_shortlist_keeps_flow_and_animated_scenes_even_with_heavy_ocr(world: World) -> None:
    world.scenes(8)
    with world.factory() as session:
        all_ids = list(session.scalars(select(Scene.id).order_by(Scene.start_ms)))
    flow_ids = all_ids[:2]
    anim_ids = all_ids[2:4]
    _mark_heavy_ocr(world, flow_ids, origin="flow")
    _mark_heavy_ocr(world, anim_ids, origin="animated")

    service = world.service(FakeClaudeClient(concepts_for, storyboard_for))
    from vian_studio.planning.schemas import ConceptDraft

    draft = ConceptDraft(
        title="Ý",
        pillar="brand_story",
        hook="Món ngon",
        summary="Tóm tắt",
        angle="góc",
        dish_focus=None,
        novelty_note="góc mới",
        human_review=False,
        human_review_reason=None,
        scene_queries=["món ăn"],
    )
    shortlist = service._shortlist(draft, ContentPillar.BRAND_STORY, frozenset(), set(), minimum=5)
    assert {uuid.UUID(s.scene_id) for s in shortlist} == set(all_ids)
    assert all(not s.has_heavy_text for s in shortlist)
